# accounts/restablecer.py
# <--- hecho por claude code (15-dic-2026): restablecimiento masivo de contraseñas por enlace de un solo uso.
"""Lógica del restablecimiento masivo. El correo lleva SOLO un enlace (nunca una contraseña).

- Enlace válido 7 días con su propio generador de token (no toca PASSWORD_RESET_TIMEOUT global).
- Un solo uso: el token depende del hash de la contraseña; al fijar la clave deja de servir.
- Al lanzar, la clave vieja se invalida (set_unusable_password) y se cierran las sesiones del usuario.
- La web solo ENCOLA; el envío lo hace `manage.py enviar_restablecimiento` (o «Enviar ahora» en lotes pequeños).
"""
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.contrib.sessions.models import Session
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import base36_to_int, urlsafe_base64_encode

from core.seguridad_eventos import evento

from .models import LoteRestablecimiento, RestablecimientoUsuario

DOMINIO = '@ana-hn.org'
VALIDEZ_DIAS = 7
ENVIAR_AHORA_MAX = 10
# Cuentas compartidas / de servicio: se muestran aparte («revisar a mano») y NO se envían.
CUENTAS_COMPARTIDAS = frozenset({
    'mantenimiento', 'enfermeria', 'auditoria', 'soporte', 'sistemas', 'tickets', 'info', 'admin',
    'administracion', 'direccion', 'secretaria', 'recepcion', 'contabilidad', 'prueba', 'pruebas', 'test',
})


class GeneradorTokenRestablecimiento(PasswordResetTokenGenerator):
    """Token propio: otro key_salt (no sirve en la recuperación normal ni viceversa) y caducidad de 7 días."""
    key_salt = 'accounts.restablecer.GeneradorTokenRestablecimiento'

    def check_token(self, user, token):
        if not (user and token):
            return False
        try:
            ts_b36, _ = token.split('-')
            ts = base36_to_int(ts_b36)
        except ValueError:
            return False
        for secret in [self.secret, *self.secret_fallbacks]:
            if self._make_token_with_timestamp(user, ts, secret) == token:
                break
        else:
            return False
        return (self._num_seconds(self._now()) - ts) <= VALIDEZ_DIAS * 86400


generador = GeneradorTokenRestablecimiento()


# ── Selección de usuarios ────────────────────────────────────────────────────
def es_institucional(u):
    return (u.email or '').strip().lower().endswith(DOMINIO)


def es_compartida(u):
    local = (u.email or '').strip().lower().split('@')[0]
    return local in CUENTAS_COMPARTIDAS or u.username.lower() in CUENTAS_COMPARTIDAS


def _areas_por_usuario(usuarios):
    """Área efectiva de cada usuario (la manual de la lista blanca si existe; si no, la automática por grupos)."""
    from .models import CorreoInstitucional
    from .views import _area_de_correo
    manual = {c.correo.lower(): c for c in CorreoInstitucional.objects.all()}
    res = {}
    for u in usuarios:
        c = manual.get((u.email or '').lower())
        if c is None:
            c = SimpleNamespace(correo=u.email or '', nombre=u.get_full_name(), area='')
        res[u.pk] = c.area or _area_de_correo(c, u)
    return res


def resolver_seleccion(alcance, areas=(), grupos=(), ids=(), incluir_super=False, actor=None):
    """Devuelve {'enviar','compartidas','sin_envio': listas de User, 'excluidos_super': n}.
    Solo usuarios ACTIVOS. El actor (quien lanza) nunca entra: se quedaría sin acceso."""
    usuarios = list(User.objects.filter(is_active=True).prefetch_related('groups').order_by('username'))
    if alcance == 'area':
        mapa = _areas_por_usuario(usuarios)
        usuarios = [u for u in usuarios if mapa.get(u.pk) in set(areas)]
    elif alcance == 'grupo':
        gs = set(grupos)
        usuarios = [u for u in usuarios if gs & {g.name for g in u.groups.all()}]
    elif alcance == 'manual':
        idset = {int(i) for i in ids if str(i).isdecimal()}
        usuarios = [u for u in usuarios if u.pk in idset]
    elif alcance != 'todos':
        usuarios = []
    enviar, compartidas, sin_envio, excl = [], [], [], 0
    for u in usuarios:
        if actor is not None and u.pk == actor.pk:
            continue
        if u.is_superuser and not incluir_super:
            excl += 1
            continue
        if not es_institucional(u):
            sin_envio.append(u)
        elif es_compartida(u):
            compartidas.append(u)
        else:
            enviar.append(u)
    return {'enviar': enviar, 'compartidas': compartidas, 'sin_envio': sin_envio, 'excluidos_super': excl}


# ── Lanzar un lote ───────────────────────────────────────────────────────────
def cerrar_sesiones(user_ids, conservar_session_key=None):
    """Borra las sesiones de esos usuarios (solo son sesiones, no datos). Django además las invalida solo
    al cambiar el hash de la contraseña; esto las quita de la tabla de inmediato."""
    ids = {str(i) for i in user_ids}
    borrar = []
    for s in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if s.session_key == conservar_session_key:
            continue
        try:
            if str(s.get_decoded().get('_auth_user_id')) in ids:
                borrar.append(s.session_key)
        except Exception:
            continue
    if borrar:
        Session.objects.filter(session_key__in=borrar).delete()
    return len(borrar)


def invalidar_clave(user):
    user.set_unusable_password()
    user.save(update_fields=['password'])


@transaction.atomic
def lanzar_lote(actor, seleccion, alcance_txt, incluir_super, base_url, session_key=None):
    lote = LoteRestablecimiento.objects.create(
        creado_por=actor, creado_por_nombre=actor.username, alcance=alcance_txt[:250],
        incluye_superusuarios=incluir_super, base_url=base_url[:200])
    ids = []
    for u in seleccion['enviar']:
        invalidar_clave(u)
        RestablecimientoUsuario.objects.create(
            lote=lote, usuario=u, username=u.username, correo=u.email,
            nombre=(u.get_full_name() or '')[:200])
        ids.append(u.pk)
    sesiones = cerrar_sesiones(ids, conservar_session_key=session_key)
    return lote, sesiones


# ── Envío ────────────────────────────────────────────────────────────────────
def enlace(item, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    base = (item.lote.base_url or getattr(settings, 'RESTABLECER_BASE_URL', 'https://servicios.ana-hn.org:437')).rstrip('/')
    return base + reverse('restablecer_confirm', kwargs={'uidb64': uid, 'token': generador.make_token(user)})


def construir_correo(item, user):
    ctx = {'nombre': item.nombre or item.username, 'enlace': enlace(item, user), 'dias': VALIDEZ_DIAS}
    texto = render_to_string('accounts/email/restablecer.txt', ctx)
    html = render_to_string('accounts/email/restablecer.html', ctx)
    msg = EmailMultiAlternatives('Crea tu contraseña de TechCare', texto, settings.DEFAULT_FROM_EMAIL, [item.correo])
    msg.attach_alternative(html, 'text/html')
    return msg


def enviar_item(item, simulacro=False, request=None):
    """Envía el enlace de UN item. Devuelve True si salió. No envía a quien ya completó."""
    user = item.usuario
    if user is None or item.estado == 'completado' or not user.is_active:
        return False
    if simulacro:
        return True
    item.intentos += 1
    try:
        construir_correo(item, user).send(fail_silently=False)
    except Exception as e:   # el mensaje del SMTP no lleva el enlace
        item.estado = 'error'
        item.error = (f'{type(e).__name__}: {e}')[:300]
        item.save(update_fields=['estado', 'error', 'intentos'])
        evento('restablecimiento_envio', request, objetivo=item.username, lote=item.lote_id, resultado='error')
        return False
    item.estado = 'enviado'
    item.error = ''
    item.enviado_en = timezone.now()
    item.save(update_fields=['estado', 'error', 'enviado_en', 'intentos'])
    evento('restablecimiento_envio', request, objetivo=item.username, lote=item.lote_id, resultado='ok')
    return True


def enviar_pendientes(lote=None, limite=20, reintentar=False, simulacro=False, request=None):
    """Toma hasta `limite` items pendientes (y con error si `reintentar`). Devuelve (enviados, fallidos)."""
    estados = ['pendiente'] + (['error'] if reintentar else [])
    qs = RestablecimientoUsuario.objects.filter(estado__in=estados)
    if lote is not None:
        qs = qs.filter(lote=lote)
    ok = mal = 0
    for pk in list(qs.order_by('pk').values_list('pk', flat=True)[:limite]):
        with transaction.atomic():
            item = (RestablecimientoUsuario.objects.select_for_update(skip_locked=True)
                    .select_related('lote', 'usuario').filter(pk=pk, estado__in=estados).first())
            if item is None:
                continue
            if enviar_item(item, simulacro=simulacro, request=request):
                ok += 1
            else:
                mal += 1
    return ok, mal


def reencolar(items):
    """Deja los items sin completar otra vez como pendientes y vuelve inútil el enlace anterior
    (nuevo hash de contraseña → el token viejo ya no coincide). Devuelve cuántos."""
    n = 0
    for item in items:
        if item.estado == 'completado' or item.usuario is None or not item.usuario.is_active:
            continue
        invalidar_clave(item.usuario)
        item.estado = 'pendiente'
        item.error = ''
        item.save(update_fields=['estado', 'error'])
        n += 1
    return n


def marcar_completado(user, request=None):
    """Al fijar la clave desde el enlace: cierra los restablecimientos abiertos del usuario."""
    n = 0
    for item in RestablecimientoUsuario.objects.filter(usuario=user).exclude(estado='completado'):
        item.estado = 'completado'
        item.completado_en = timezone.now()
        item.error = ''
        item.save(update_fields=['estado', 'completado_en', 'error'])
        evento('restablecimiento_completado', request, objetivo=user, lote=item.lote_id)
        n += 1
    return n
