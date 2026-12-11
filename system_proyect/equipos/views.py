# <--- hecho por claude code (11-dic-2026): monitoreo de los equipos con el .exe de TechCare.
import datetime
import ipaddress
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.cache import cache
from django.db.models import Max, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.seguridad_eventos import ip_cliente

from .models import EN_LINEA_MIN, ActividadEquipo, Equipo, EventoEquipo
from .services import limpiar_latido, registrar_latido

MAX_CUERPO = 4096
LATIDO_CADA_SEG = 20             # un mismo equipo no puede latir más seguido que esto
LATIDOS_POR_IP_MIN_PRIVADA = 600  # todas las PC de la red salen por el mismo router (192.168.10.1)
LATIDOS_POR_IP_MIN_PUBLICA = 60   # desde internet, un tope bajo
ALTAS_POR_USUARIO_DIA = 5         # equipos nuevos que una misma cuenta puede dar de alta por día
AUDITORIA_MAX = 500
AUDITORIA_POR_MODELO = 100
VENTANAS_MAX = 300
log = logging.getLogger(__name__)


def _puede_ver(user):
    return user.is_authenticated and (user.is_superuser or user.groups.filter(name='monitoreo').exists())


def _sin_permiso(request):
    messages.error(request, 'No tiene acceso al monitoreo de equipos.')
    return redirect('settings_perfil')


# ── Latido del .exe ────────────────────────────────────────────────────────────
@login_not_required
@csrf_exempt
@require_POST
def latido(request):
    """El .exe avisa que está abierto (al arrancar, cada 5 min y al cerrar).
    Público a propósito: la PC late aunque nadie haya iniciado sesión. Si hay sesión,
    se asocia el usuario. Solo acepta el .exe (User-Agent) y datos acotados y validados."""
    if 'TechCareDesktop/' not in request.META.get('HTTP_USER_AGENT', ''):
        return JsonResponse({'ok': False}, status=403)
    if len(request.body or b'') > MAX_CUERPO:
        return JsonResponse({'ok': False}, status=413)
    ip = ip_cliente(request)
    try:
        privada = ipaddress.ip_address(ip or '').is_private
    except ValueError:
        privada = False
    tope = LATIDOS_POR_IP_MIN_PRIVADA if privada else LATIDOS_POR_IP_MIN_PUBLICA
    clave_ip = f'equipos:latido:ip:{ip}'
    cache.add(clave_ip, 0, 60)
    try:
        if cache.incr(clave_ip) > tope:
            return JsonResponse({'ok': False}, status=429)
    except ValueError:
        pass
    try:
        data = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'ok': False}, status=400)
    datos, error = limpiar_latido(data)
    if error:
        return JsonResponse({'ok': False, 'error': error}, status=400)
    con_sesion = request.user.is_authenticated
    # Un equipo desconocido sin sesión no se registra ni deja nada (ni en caché).
    if not con_sesion and not Equipo.objects.filter(equipo_id=datos['equipo_id']).exists():
        return JsonResponse({'ok': True, 'registrado': False})
    # Con sesión: como mucho ALTAS_POR_USUARIO_DIA equipos nuevos al día por usuario.
    if con_sesion and not Equipo.objects.filter(equipo_id=datos['equipo_id']).exists():
        clave_alta = f'equipos:altas:{request.user.pk}'
        cache.add(clave_alta, 0, 86400)
        try:
            if cache.incr(clave_alta) > ALTAS_POR_USUARIO_DIA:
                return JsonResponse({'ok': False, 'registrado': False}, status=429)
        except ValueError:
            pass
    # Solo el latido periódico se limita por equipo; abrir y cerrar siempre pasan.
    if datos['evento'] == 'latido' and not cache.add(f"equipos:latido:{datos['equipo_id']}", 1, LATIDO_CADA_SEG):
        return JsonResponse({'ok': True, 'registrado': True, 'omitido': True})
    eq = registrar_latido(datos, ip, request.user if con_sesion else None)
    return JsonResponse({'ok': True, 'registrado': eq is not None})


# ── Pantallas ──────────────────────────────────────────────────────────────────
def _filtrar(request):
    qs = Equipo.objects.select_related('usuario_actual')
    q = (request.GET.get('q') or '').strip()[:100]
    if q:
        qs = qs.filter(Q(alias__icontains=q) | Q(hostname__icontains=q) | Q(usuario_windows__icontains=q)
                       | Q(ubicacion__icontains=q) | Q(ips_locales__icontains=q) | Q(macs__icontains=q)
                       | Q(usuario_actual__username__icontains=q) | Q(usuario_actual__email__icontains=q))
    version = (request.GET.get('version') or '').strip()[:30]
    if version:
        qs = qs.filter(version_app=version)
    estado = request.GET.get('estado') or ''
    equipos = list(qs)
    if estado == 'linea':
        equipos = [e for e in equipos if e.en_linea]
    elif estado == 'apagado':
        equipos = [e for e in equipos if not e.en_linea]
    return equipos, {'q': q, 'version': version, 'estado': estado}


def lista(request):
    if not _puede_ver(request.user):
        return _sin_permiso(request)
    equipos, filtros = _filtrar(request)
    todos = Equipo.objects.all()
    hoy = timezone.now().date()
    ctx = {
        'equipos': equipos,
        'filtros': filtros,
        'versiones': todos.exclude(version_app='').values_list('version_app', flat=True).distinct().order_by('version_app'),
        'total': todos.count(),
        'en_linea': sum(1 for e in todos if e.en_linea),
        'paginas_hoy': ActividadEquipo.objects.filter(fecha=hoy).aggregate(n=Sum('paginas'))['n'] or 0,
        'usuarios_hoy': ActividadEquipo.objects.filter(fecha=hoy).values('usuario').distinct().count(),
        'en_linea_min': EN_LINEA_MIN,
    }
    return render(request, 'equipos/lista.html', ctx)


def _ventanas_de_uso(equipo, desde):
    """Ventanas (usuario, inicio, fin) en que alguien tuvo la sesión abierta en ese equipo.
    En una PC hay UNA sesión a la vez: un login (real o implícito) cierra la anterior, y
    abrir/cerrar el programa también cierra lo que quedó colgado. La última llega hasta el
    último aviso del equipo."""
    ventanas, actual = [], None   # actual = (usuario_id, inicio, ultima_fecha_vista)
    eventos = (equipo.eventos.filter(fecha__gte=desde, tipo__in=('login', 'logout', 'cerrada', 'abierta'))
               .order_by('fecha', 'id').values_list('tipo', 'usuario_id', 'fecha'))
    for tipo, uid, fecha in eventos:
        if actual and tipo in ('login', 'logout', 'cerrada', 'abierta'):
            if tipo == 'login' and uid == actual[0]:
                continue                      # mismo usuario: sigue la misma ventana
            ventanas.append((actual[0], actual[1], fecha))
            actual = None
        if tipo == 'login' and uid:
            actual = (uid, fecha)
    if actual:
        fin = equipo.ultima_vez or timezone.now()
        ventanas.append((actual[0], actual[1], max(fin, actual[1])))
    return ventanas[-VENTANAS_MAX:]


def _auditoria(equipo, dias):
    """Cambios (simple_history) hechos por quien tenía la sesión abierta en ese equipo, según el
    horario de la sesión. Primero se juntan solo (fecha, id) de cada tabla, se ordena y recorta a
    AUDITORIA_MAX, y recién entonces se arma el detalle de esas filas."""
    from accounts.views import _audited_models, _build_audit_event
    desde = timezone.now() - datetime.timedelta(days=dias)
    ventanas = _ventanas_de_uso(equipo, desde)
    if not ventanas:
        return [], False
    cond = Q()
    for uid, ini, fin in ventanas:
        cond |= Q(history_user_id=uid, history_date__gte=ini, history_date__lte=fin)
    ligeras = []
    for m in _audited_models():
        try:
            hm = m.history.model
            for pk, fecha in (hm.objects.filter(cond).order_by('-history_date')
                              .values_list('pk', 'history_date')[:AUDITORIA_POR_MODELO]):
                ligeras.append((fecha, m, pk))
        except Exception:
            log.exception('equipos: no se pudo leer el historial de %s', m._meta.label)
    ligeras.sort(key=lambda t: t[0], reverse=True)
    recortada = len(ligeras) > AUDITORIA_MAX
    ligeras = ligeras[:AUDITORIA_MAX]
    por_modelo = {}
    for _f, m, pk in ligeras:
        por_modelo.setdefault(m, []).append(pk)
    filas = []
    for m, pks in por_modelo.items():
        hm = m.history.model
        for hr in hm.objects.filter(pk__in=pks).select_related('history_user'):
            try:
                filas.append(_build_audit_event(hr, with_table=True, model=m))
            except Exception:
                log.exception('equipos: no se pudo armar el evento de %s', m._meta.label)
    filas.sort(key=lambda e: e['fecha'], reverse=True)
    return filas, recortada


def detalle(request, pk):
    if not _puede_ver(request.user):
        return _sin_permiso(request)
    equipo = get_object_or_404(Equipo.objects.select_related('usuario_actual'), pk=pk)
    if request.method == 'POST':
        if not request.user.is_superuser:
            return _sin_permiso(request)
        equipo.alias = (request.POST.get('alias') or '').strip()[:100]
        equipo.ubicacion = (request.POST.get('ubicacion') or '').strip()[:150]
        equipo.save(update_fields=['alias', 'ubicacion'])
        messages.success(request, 'Datos del equipo guardados.')
        return redirect('equipos:detalle', pk=equipo.pk)

    dias = request.GET.get('dias') or '30'
    dias = int(dias) if dias.isdecimal() and 1 <= int(dias) <= 365 else 30
    desde = timezone.now() - datetime.timedelta(days=dias)
    actividad = (equipo.actividad.filter(fecha__gte=desde.date()).select_related('usuario')
                 .order_by('-fecha', '-paginas'))
    por_programa = (equipo.actividad.filter(fecha__gte=desde.date()).values('programa_label')
                    .annotate(paginas=Sum('paginas'), ultima=Max('ultima')).order_by('-paginas'))
    auditoria, recortada = _auditoria(equipo, dias)
    ctx = {
        'equipo': equipo,
        'dias': dias,
        'periodos': (7, 30, 90, 365),
        'eventos': equipo.eventos.filter(fecha__gte=desde).select_related('usuario')[:500],
        'actividad': actividad[:500],
        'por_programa': por_programa,
        'auditoria': auditoria,
        'auditoria_recortada': recortada,
        'auditoria_max': AUDITORIA_MAX,
        'en_linea_min': EN_LINEA_MIN,
    }
    return render(request, 'equipos/detalle.html', ctx)


def exportar_excel(request):
    if not _puede_ver(request.user):
        return _sin_permiso(request)
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from core.excel_seguro import neutralizar_formulas

    equipos, _f = _filtrar(request)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Equipos'
    cab = ['Estado', 'Equipo', 'Nombre del equipo', 'Ubicación', 'IP local', 'MAC', 'Usuario de Windows',
           'Usuario en TechCare', 'Versión del .exe', 'Sistema operativo', 'IP vista', 'Último latido', 'Primera vez']
    ws.append(cab)
    for c in ws[1]:
        c.font = Font(bold=True)
    fmt = lambda d: timezone.localtime(d).strftime('%d/%m/%Y %H:%M') if d and timezone.is_aware(d) else (d.strftime('%d/%m/%Y %H:%M') if d else '')
    for e in equipos:
        u = e.usuario_actual
        ws.append(['En línea' if e.en_linea else 'Apagado / cerrado', e.nombre, e.hostname, e.ubicacion,
                   ', '.join(e.ips_locales), ', '.join(e.macs), e.usuario_windows,
                   (u.get_full_name() or u.username) if u else '', e.version_app, e.so,
                   e.ip_vista or '', fmt(e.ultima_vez), fmt(e.primera_vez)])
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 22
    neutralizar_formulas(ws)
    resp = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = 'attachment; filename="equipos_techcare.xlsx"'
    wb.save(resp)
    return resp
