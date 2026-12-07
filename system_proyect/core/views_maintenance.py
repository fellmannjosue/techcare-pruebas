import json
import datetime as dt
from threading import Thread

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST, require_GET
from django.core.mail import EmailMultiAlternatives
from django.conf import settings

User = get_user_model()

_AREA_GROUPS = {
    'bilingue': ('maestros_bilingue',),
    'colegio':  ('maestros_colegio',),
}
_AREA_LABELS = {
    'bilingue': 'Bilingüe',
    'colegio':  'Colegio',
    'all':      'Todas las áreas',
    'staff':    'Staff',
}


def destinatarios(config):
    """<--- hecho por claude code (01-dic-2026): correos de quienes REALMENTE quedan bloqueados (misma regla del middleware).
    Antes se avisaba a toda el área aunque se hubieran elegido solo algunos usuarios."""
    from core.middleware import _audiencia_afectada
    qs = User.objects.filter(is_active=True, is_superuser=False).exclude(email='')
    return [u.email for u in qs if _audiencia_afectada(u, config)]


def _html_correo(icono, titulo, color, parrafos_html):
    year = dt.datetime.now().year
    cuerpo = ''.join(
        f'<p style="font-size:14px;color:#495057;margin:0 0 10px;">{p}</p>'
        for p in parrafos_html
    )
    return f"""<!DOCTYPE html>
<html lang="es">
<head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f0f4f8;font-family:Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f4f8;padding:32px 0;">
  <tr><td align="center">
    <table width="520" cellpadding="0" cellspacing="0"
           style="background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,.10);">
      <tr>
        <td style="background:linear-gradient(135deg,{color},{color}bb);padding:24px 36px;text-align:center;">
          <p style="margin:0 0 2px;font-size:22px;font-weight:700;color:#fff;letter-spacing:-.5px;">TechCare</p>
          <p style="margin:0;font-size:11px;color:rgba(255,255,255,.75);">Soporte Técnico – Asociación Nuevo Amanecer</p>
        </td>
      </tr>
      <tr>
        <td style="padding:28px 36px 8px;text-align:center;">
          <p style="margin:0;font-size:36px;">{icono}</p>
          <p style="margin:8px 0 0;font-size:20px;font-weight:700;color:#1a1a2e;">{titulo}</p>
        </td>
      </tr>
      <tr><td style="padding:20px 36px;">{cuerpo}</td></tr>
      <tr>
        <td style="background:#f8f9fa;padding:14px 36px;border-top:1px solid #e9ecef;text-align:center;">
          <p style="margin:0;font-size:11px;color:#adb5bd;">© {year} Asociación Nuevo Amanecer</p>
        </td>
      </tr>
    </table>
  </td></tr>
</table>
</body>
</html>"""


def _enviar_async(correos, asunto, html, texto):
    lista = list(correos)

    def _send():
        for email in lista:
            try:
                msg = EmailMultiAlternatives(asunto, texto, settings.DEFAULT_FROM_EMAIL, [email])
                msg.attach_alternative(html, 'text/html')
                msg.send(fail_silently=True)
            except Exception:
                pass

    Thread(target=_send, daemon=True).start()


def enviar_correo_inicio(area, mensaje, end_time_str, correos):
    area_label = _AREA_LABELS.get(area, area)
    fin_info = ''
    fin_texto = ''
    if end_time_str:
        try:
            end_dt = dt.datetime.fromisoformat(end_time_str)
            fin_info = f'<strong>Duración estimada:</strong> hasta las {end_dt.strftime("%H:%M")} del {end_dt.strftime("%d/%m/%Y")}.'
            fin_texto = f'\nDuración estimada: hasta las {end_dt.strftime("%H:%M")} del {end_dt.strftime("%d/%m/%Y")}.'
        except ValueError:
            pass

    parrafos = [
        f'El sistema TechCare (<strong>{area_label}</strong>) estará temporalmente en mantenimiento.',
        mensaje,
    ]
    if fin_info:
        parrafos.append(fin_info)
    parrafos.append('Recibirás otro correo cuando el sistema esté disponible nuevamente.')

    html  = _html_correo('🔧', 'Sistema en Mantenimiento', '#f59f00', parrafos)
    texto = (
        f'El sistema TechCare ({area_label}) estará en mantenimiento.\n\n'
        f'{mensaje}{fin_texto}\n\n'
        'Recibirás otro correo cuando el sistema esté disponible nuevamente.'
    )
    _enviar_async(correos, '[TechCare] Sistema en mantenimiento', html, texto)


def enviar_correo_fin(area, correos):
    area_label = _AREA_LABELS.get(area, area)
    parrafos = [
        f'El sistema TechCare (<strong>{area_label}</strong>) ya está disponible nuevamente.',
        'Ya puedes ingresar con normalidad. Gracias por tu paciencia.',
    ]
    html  = _html_correo('✅', 'Sistema Restaurado', '#2f9e44', parrafos)
    texto = (
        f'El sistema TechCare ({area_label}) ha vuelto a estar disponible.\n\n'
        'Ya puedes ingresar con normalidad. Gracias por tu paciencia.'
    )
    _enviar_async(correos, '[TechCare] Sistema disponible nuevamente', html, texto)


# ── CAMBIO DE ESTADO ───────────────────────────────────────────────────────────
# <--- hecho por claude code (01-dic-2026): activar y desactivar son acciones EXPLÍCITAS (antes un solo botón invertía el
# estado a ciegas: «Activar» con la página desactualizada lo apagaba) y un candado evita dos cambios a la vez.
_LLAVE_CAMBIO = 'tc_mantenimiento_cambio'
AREAS = ('all', 'bilingue', 'colegio', 'staff')


def _estado(config):
    crudo = getattr(config, 'MAINTENANCE_BLOCKED_USERS', '') or ''
    return {
        'ok':            True,
        'activo':        bool(config.MAINTENANCE_MODE),
        'area':          getattr(config, 'MAINTENANCE_AREA', 'all'),
        'end_time':      getattr(config, 'MAINTENANCE_END_TIME', ''),
        'message':       getattr(config, 'MAINTENANCE_MESSAGE', ''),
        'blocked_users': [e.strip() for e in crudo.split(',') if e.strip()],
    }


def leer_fin(valor):
    """Fecha de fin como datetime naive (hora de Honduras), o None si está vacía o no es válida."""
    try:
        fin = dt.datetime.fromisoformat((valor or '').strip())
    except (ValueError, TypeError, AttributeError):
        return None
    return fin if fin.tzinfo is None else None


def _apagar(config):
    """Apaga el mantenimiento y devuelve al bloqueo por formulario el área y los usuarios que tenía antes."""
    area, correos = getattr(config, 'MAINTENANCE_AREA', 'all'), destinatarios(config)
    previa = None
    try:
        previa = json.loads(getattr(config, 'MAINTENANCE_AUDIENCIA_PREVIA', '') or 'null')
    except ValueError:
        pass
    config.MAINTENANCE_MODE     = False
    config.MAINTENANCE_END_TIME = ''
    if isinstance(previa, dict):
        config.MAINTENANCE_AREA          = previa.get('area') if previa.get('area') in AREAS else 'all'
        config.MAINTENANCE_BLOCKED_USERS = str(previa.get('usuarios') or '')
    config.MAINTENANCE_AUDIENCIA_PREVIA = ''
    enviar_correo_fin(area, correos)


def apagar_si_vencio(config):
    """Lo llama el middleware. True si el mantenimiento ya terminó (lo apaga UNA sola petición, con un solo correo)."""
    from django.core.cache import cache
    fin = leer_fin(getattr(config, 'MAINTENANCE_END_TIME', ''))
    if fin is None or dt.datetime.now() < fin:
        return False
    if cache.add(_LLAVE_CAMBIO, 1, 30):
        try:
            # se vuelve a leer dentro del candado: otra petición pudo apagarlo o activarlo con otra fecha
            fin = leer_fin(getattr(config, 'MAINTENANCE_END_TIME', ''))
            if config.MAINTENANCE_MODE and fin is not None and dt.datetime.now() >= fin:
                _apagar(config)
        finally:
            cache.delete(_LLAVE_CAMBIO)
    return True


# ── VISTAS ─────────────────────────────────────────────────────────────────────

def _cuerpo(request):
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _error(mensaje, status=400, **extra):
    return JsonResponse({'ok': False, 'error': mensaje, **extra}, status=status)


@login_required
@require_POST
def toggle_mantenimiento(request):
    if not request.user.is_superuser:
        return _error('Sin permisos', 403)

    from constance import config
    from django.core.cache import cache
    from core.seguridad_eventos import evento

    body = _cuerpo(request)
    if body is None:
        return _error('Los datos enviados no son válidos.')
    accion = body.get('accion')
    if accion not in ('activar', 'desactivar'):
        return _error('La página está desactualizada. Recárgala con Ctrl+F5. No se cambió nada.', 409)

    if not cache.add(_LLAVE_CAMBIO, 1, 30):
        return _error('Ya se está aplicando un cambio. Espera unos segundos.', 409)
    try:
        if (accion == 'activar') == bool(config.MAINTENANCE_MODE):
            return JsonResponse({**_estado(config), 'sin_cambios': True})   # ya estaba así: ni cambia ni manda correos

        if accion == 'desactivar':
            _apagar(config)
            evento('mantenimiento_desactivado', request)
            return JsonResponse(_estado(config))

        area, usuarios = body.get('area'), body.get('blocked_users')
        mensaje, end_time = body.get('message') or '', body.get('end_time') or ''
        if area not in AREAS:
            return _error('Elige un área válida.')
        if (not isinstance(usuarios, list) or not all(isinstance(e, str) for e in usuarios)
                or not isinstance(mensaje, str) or not isinstance(end_time, str)):
            return _error('Los datos enviados no son válidos.')
        end_time = end_time.strip()
        if end_time:
            fin = leer_fin(end_time)
            if fin is None:
                return _error('La fecha de fin no es válida.')
            if fin <= dt.datetime.now():
                return _error('La fecha de fin ya pasó. Elige una fecha futura.')
        usuarios = sorted({e.strip().lower() for e in usuarios if e.strip()})

        config.MAINTENANCE_AUDIENCIA_PREVIA = json.dumps({
            'area': getattr(config, 'MAINTENANCE_AREA', 'all'),
            'usuarios': getattr(config, 'MAINTENANCE_BLOCKED_USERS', '') or ''})
        config.MAINTENANCE_AREA          = area
        config.MAINTENANCE_MESSAGE       = mensaje.strip() or config.MAINTENANCE_MESSAGE
        config.MAINTENANCE_END_TIME      = end_time
        config.MAINTENANCE_BLOCKED_USERS = ','.join(usuarios)
        config.MAINTENANCE_MODE          = True
        enviar_correo_inicio(area, config.MAINTENANCE_MESSAGE, end_time, destinatarios(config))
        evento('mantenimiento_activado', request, area=area, usuarios=len(usuarios) or 'todos', fin=end_time)
        return JsonResponse(_estado(config))
    finally:
        cache.delete(_LLAVE_CAMBIO)


@login_required
@require_GET
def estado_mantenimiento(request):
    if not request.user.is_superuser:
        return _error('Sin permisos', 403)
    from constance import config
    resp = JsonResponse(_estado(config))
    resp['Cache-Control'] = 'no-store'
    return resp


# ── BLOQUEO POR FORMULARIO ─────────────────────────────────────────────────────
# <--- hecho por claude code: estados por módulo (normal | lectura | bloqueado)

@login_required
@require_GET
def modulos_estado(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    from constance import config
    from core.maintenance_modules import modulos_para_ui
    mods = [{'key': m['key'], 'label': m['label'], 'estado': m['estado']}
            for m in modulos_para_ui(config)]
    return JsonResponse({'ok': True, 'modulos': mods})


@login_required
@require_POST
def modulos_guardar(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    from constance import config
    from core.maintenance_modules import guardar_estados
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'JSON inválido'}, status=400)

    # <--- hecho por claude code: el bloqueo por formulario también persiste su AUDIENCIA
    # (área + usuarios). Antes esos campos solo se guardaban al activar el mantenimiento
    # general, así que elegir un docente aquí no tenía ningún efecto.
    # <--- hecho por claude code (01-dic-2026): con el mantenimiento general ACTIVO no se toca su área ni sus usuarios
    activo = bool(config.MAINTENANCE_MODE)
    if 'area' in body and not activo:
        area = str(body.get('area') or 'all').strip()
        if area in {'all', 'staff', 'bilingue', 'colegio'}:
            config.MAINTENANCE_AREA = area
    if 'blocked_users' in body and not activo:
        correos = body.get('blocked_users') or []
        config.MAINTENANCE_BLOCKED_USERS = ','.join(
            e.strip().lower() for e in correos if str(e).strip()
        )

    estados = guardar_estados(config, body.get('modulos') or {})
    blocked_raw = getattr(config, 'MAINTENANCE_BLOCKED_USERS', '')
    return JsonResponse({
        'ok': True,
        'modulos': estados,
        'audiencia_fija': activo,
        'area': getattr(config, 'MAINTENANCE_AREA', 'all'),
        'blocked_users': [e for e in blocked_raw.split(',') if e.strip()],
    })
