# accounts/views_restablecer.py
# <--- hecho por claude code (15-dic-2026): Configuración → Seguridad → Restablecer contraseñas (solo superusuario real).
import hashlib
import io

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group, User
from django.contrib.auth.views import PasswordResetConfirmView
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.seguridad_eventos import evento

from . import restablecer as rs
from .models import CorreoInstitucional, LoteRestablecimiento, RestablecimientoUsuario

CONFIRMACION = 'RESTABLECER'


def _gate(request, escribir=False):
    if not (request.user.is_authenticated and request.user.is_superuser):
        raise PermissionDenied('Solo el superusuario.')
    if escribir and request.session.get('tc_suplantador_id'):
        raise PermissionDenied('No se puede restablecer contraseñas mientras se inicia sesión como otro usuario.')


def _parametros(data):
    """Lee la selección (GET o POST) y devuelve (alcance, areas, grupos, ids, incluir_super)."""
    alcance = data.get('alcance', 'todos')
    return (alcance, data.getlist('areas'), data.getlist('grupos'), data.getlist('ids'),
            data.get('incluir_super') == '1')


def _texto_alcance(alcance, areas, grupos, ids):
    if alcance == 'area':
        nombres = dict(CorreoInstitucional.AREAS)
        return 'Áreas: ' + ', '.join(nombres.get(a, a) for a in areas)
    if alcance == 'grupo':
        return 'Grupos: ' + ', '.join(grupos)
    if alcance == 'manual':
        return f'Selección manual ({len(ids)} usuarios)'
    return 'Todos los usuarios'


def _ocultos(alcance, areas, grupos, ids, incluir_super):
    out = [('alcance', alcance)]
    out += [('areas', a) for a in areas] + [('grupos', g) for g in grupos] + [('ids', i) for i in ids]
    if incluir_super:
        out.append(('incluir_super', '1'))
    return out


@login_required
def settings_restablecer(request):
    _gate(request, escribir=request.method == 'POST')
    data = request.POST if request.method == 'POST' else request.GET
    alcance, areas, grupos, ids, incluir_super = _parametros(data)

    if request.method == 'POST':
        if (data.get('confirmar') or '').strip().upper() != CONFIRMACION:
            messages.error(request, f'Escribe {CONFIRMACION} para confirmar.')
            return redirect(reverse('settings_restablecer'))
        # Candado anti doble clic: la misma selección del mismo superusuario no se lanza dos veces en 60 s.
        huella = hashlib.sha256(repr((alcance, sorted(areas), sorted(grupos), sorted(ids), incluir_super)).encode()).hexdigest()[:20]
        clave_candado = f'restablecer_lanzar:{request.user.pk}:{huella}'
        if not cache.add(clave_candado, 1, 60):
            messages.warning(request, 'Ya se acaba de lanzar un lote; revisa «Lotes anteriores» antes de repetirlo.')
            return redirect(reverse('settings_restablecer'))
        sel = rs.resolver_seleccion(alcance, areas, grupos, ids, incluir_super, actor=request.user)
        if not sel['enviar']:
            cache.delete(clave_candado)
            messages.warning(request, 'No hay usuarios elegibles en esa selección.')
            return redirect(reverse('settings_restablecer'))
        lote, sesiones = rs.lanzar_lote(
            request.user, sel, _texto_alcance(alcance, areas, grupos, ids), incluir_super,
            request.build_absolute_uri('/').rstrip('/'), session_key=request.session.session_key)
        evento('restablecimiento_lote', request, lote=lote.pk, usuarios=len(sel['enviar']),
               compartidas=len(sel['compartidas']), sin_envio=len(sel['sin_envio']),
               sesiones_cerradas=sesiones, alcance=lote.alcance, incluye_superusuarios=incluir_super)
        messages.success(request, f'Lote {lote.pk} creado con {len(sel["enviar"])} usuarios en cola. '
                                  'Se envía con el comando enviar_restablecimiento o con «Enviar ahora».')
        return redirect(reverse('settings_restablecer_lote', args=[lote.pk]))

    ctx = {
        'active_tab': 'restablecer',
        'areas_opciones': CorreoInstitucional.AREAS,
        'grupos_opciones': list(Group.objects.order_by('name').values_list('name', flat=True)),
        'usuarios_opciones': User.objects.filter(is_active=True).order_by('username'),
        'lotes': LoteRestablecimiento.objects.all()[:30],
        'alcance': alcance, 'sel_areas': areas, 'sel_grupos': grupos, 'sel_ids': set(ids),
        'incluir_super': incluir_super, 'confirmacion': CONFIRMACION,
        'dominio': rs.DOMINIO, 'dias': rs.VALIDEZ_DIAS,
    }
    if request.GET.get('previa') == '1':
        sel = rs.resolver_seleccion(alcance, areas, grupos, ids, incluir_super, actor=request.user)
        ctx['previa'] = sel
        ctx['ocultos'] = _ocultos(alcance, areas, grupos, ids, incluir_super)
        ctx['query_export'] = '&'.join(f'{k}={v}' for k, v in ctx['ocultos'])
    return render(request, 'accounts/settings_restablecer.html', ctx)


@login_required
def settings_restablecer_lote(request, pk):
    _gate(request, escribir=request.method == 'POST')
    lote = get_object_or_404(LoteRestablecimiento, pk=pk)
    if request.method == 'POST':
        accion = request.POST.get('accion')
        items = lote.items.select_related('usuario', 'lote')
        if accion == 'reenviar_usuario':
            item = get_object_or_404(items, pk=request.POST.get('item') or 0)
            rs.reencolar([item])
            item.refresh_from_db()
            ok = rs.enviar_item(item, request=request) if item.estado == 'pendiente' else False
            messages.success(request, f'Enlace nuevo enviado a {item.username}.') if ok else \
                messages.error(request, f'No se pudo enviar a {item.username} (ya completó o hubo un error).')
        elif accion == 'reenviar_no_completados':
            n = rs.reencolar(list(items.exclude(estado='completado')))
            if n and n <= rs.ENVIAR_AHORA_MAX:
                ok, mal = rs.enviar_pendientes(lote=lote, limite=rs.ENVIAR_AHORA_MAX, request=request)
                messages.success(request, f'{n} enlaces nuevos: {ok} enviados, {mal} con error.')
            else:
                messages.success(request, f'{n} usuarios quedaron en cola con enlace nuevo; los envía el comando enviar_restablecimiento.')
        elif accion == 'enviar_ahora':
            pend = items.filter(estado='pendiente').count()
            if pend > rs.ENVIAR_AHORA_MAX:
                messages.error(request, f'Son {pend} pendientes: usa el comando enviar_restablecimiento (máximo {rs.ENVIAR_AHORA_MAX} desde la web).')
            else:
                ok, mal = rs.enviar_pendientes(lote=lote, limite=rs.ENVIAR_AHORA_MAX, request=request)
                messages.success(request, f'{ok} enviados, {mal} con error.')
        return redirect(reverse('settings_restablecer_lote', args=[lote.pk]))
    return render(request, 'accounts/settings_restablecer_lote.html', {
        'active_tab': 'restablecer', 'lote': lote, 'conteos': lote.conteos(),
        'items': lote.items.select_related('usuario'), 'max_ahora': rs.ENVIAR_AHORA_MAX,
    })


@login_required
def settings_restablecer_sin_envio(request):
    """Excel con las cuentas elegidas que NO se envían (sin correo institucional / compartidas)."""
    _gate(request)
    from openpyxl import Workbook
    from core.excel_seguro import neutralizar_formulas
    alcance, areas, grupos, ids, incluir_super = _parametros(request.GET)
    sel = rs.resolver_seleccion(alcance, areas, grupos, ids, incluir_super, actor=request.user)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Sin envío'
    ws.append(['Usuario', 'Nombre', 'Correo', 'Motivo'])
    for u in sel['sin_envio']:
        ws.append([u.username, u.get_full_name(), u.email, 'Sin correo institucional'])
    for u in sel['compartidas']:
        ws.append([u.username, u.get_full_name(), u.email, 'Cuenta compartida: revisar a mano'])
    neutralizar_formulas(wb)
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="restablecer_sin_envio.xlsx"'
    return resp


class RestablecerConfirmView(PasswordResetConfirmView):
    """Pantalla pública del enlace del correo: token propio de 7 días y de un solo uso."""
    token_generator = rs.generador
    template_name = 'accounts/password_reset_confirm.html'

    def form_valid(self, form):
        resp = super().form_valid(form)
        rs.marcar_completado(self.user, self.request)
        return resp
