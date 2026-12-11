# <--- hecho por claude code (11-dic-2026): pantalla de la bitácora de lecturas a SQL Server.
import datetime

from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.seguridad_eventos import evento

from .models import BASES, AlertaLectura, LecturaSQL, ReglasAlertaLectura
from .services import CACHE_REGLAS

POR_PAGINA = 50
EXCEL_MAX = 20000


def _puede_ver(user):
    return user.is_authenticated and (user.is_superuser or user.groups.filter(name='monitoreo').exists())


def _sin_permiso(request):
    messages.error(request, 'No tiene acceso a la bitácora de lecturas.')
    return redirect('settings_perfil')


def _fecha(txt):
    try:
        return datetime.date.fromisoformat((txt or '').strip())
    except ValueError:
        return None


def _inicio(dia):
    dt = datetime.datetime.combine(dia, datetime.time.min)
    return timezone.make_aware(dt) if settings.USE_TZ else dt


def _filtrar(request):
    hoy = timezone.now().date()
    g = request.GET
    f = {'q': (g.get('q') or '').strip()[:100], 'base': g.get('base') or '', 'tipo': g.get('tipo') or '',
         'desde': _fecha(g.get('desde')) or hoy - datetime.timedelta(days=6), 'hasta': _fecha(g.get('hasta')) or hoy}
    qs = LecturaSQL.objects.select_related('usuario').filter(
        fecha__gte=_inicio(f['desde']), fecha__lt=_inicio(f['hasta'] + datetime.timedelta(days=1)))
    if f['q']:
        qs = qs.filter(Q(username__icontains=f['q']) | Q(usuario__first_name__icontains=f['q'])
                       | Q(usuario__last_name__icontains=f['q']) | Q(programa__icontains=f['q'])
                       | Q(ruta__icontains=f['q']))
    if f['base'] in BASES:
        if connection.features.supports_json_field_contains:
            qs = qs.filter(bases__contains=[f['base']])
        else:  # SQLite (pruebas aisladas)
            qs = qs.filter(bases__icontains=f'"{f["base"]}"')
    if f['tipo'] in ('vista', 'descarga', 'accion'):
        qs = qs.filter(tipo=f['tipo'])
    return qs, f


def lista(request):
    if not _puede_ver(request.user):
        return _sin_permiso(request)
    qs, f = _filtrar(request)
    pagina = Paginator(qs, POR_PAGINA).get_page(request.GET.get('page'))
    sel = None
    sel_id = request.GET.get('sel') or ''
    if sel_id.isdecimal():
        sel = LecturaSQL.objects.select_related('usuario').filter(pk=int(sel_id)).first()
    hoy = timezone.now().date()
    hoy_qs = LecturaSQL.objects.filter(fecha__gte=_inicio(hoy), fecha__lt=_inicio(hoy + datetime.timedelta(days=1)))
    params = request.GET.copy()
    params.pop('sel', None)
    params.pop('page', None)
    ctx = {
        'pagina': pagina, 'f': f, 'sel': sel, 'bases': BASES.items(),
        'params': params.urlencode(),
        'acciones_hoy': hoy_qs.aggregate(n=Sum('repeticiones'))['n'] or 0,
        'descargas_hoy': hoy_qs.filter(tipo='descarga').count(),
        'usuarios_hoy': hoy_qs.exclude(usuario=None).values('usuario').distinct().count(),
        'filas_hoy': hoy_qs.aggregate(n=Sum('filas'))['n'] or 0,
        'alertas': AlertaLectura.objects.filter(revisada=False).order_by('-fecha')[:20],
        'alertas_pendientes': AlertaLectura.objects.filter(revisada=False).count(),
        'alertas_recientes': AlertaLectura.objects.filter(revisada=True).select_related('revisada_por').order_by('-fecha')[:10],
        'reglas': ReglasAlertaLectura.actuales(),
        'es_super': request.user.is_superuser,
        'hoy': hoy,
        'equipos_activo': apps.is_installed('equipos'),
    }
    return render(request, 'lecturas_sql/lista.html', ctx)


@require_POST
def alerta_revisada(request, pk):
    if not request.user.is_superuser:
        return _sin_permiso(request)
    a = get_object_or_404(AlertaLectura, pk=pk)
    if not a.revisada:
        a.revisada, a.revisada_por, a.revisada_en = True, request.user, timezone.now()
        a.save(update_fields=['revisada', 'revisada_por', 'revisada_en'])
        evento('lecturas_alerta_revisada', request, objetivo=a.username, alerta=a.pk, tipo=a.tipo)
    return redirect(request.POST.get('volver') if (request.POST.get('volver') or '').startswith('/lecturas-sql/') else 'lecturas_sql:lista')


def _entero(txt, minimo, maximo, actual):
    txt = (txt or '').strip()
    if not txt.isdecimal():
        return actual
    return max(minimo, min(maximo, int(txt)))


@require_POST
def reglas_guardar(request):
    if not request.user.is_superuser:
        return _sin_permiso(request)
    r = ReglasAlertaLectura.actuales()
    p = request.POST
    r.masiva_activa = p.get('masiva_activa') == '1'
    r.masiva_factor = _entero(p.get('masiva_factor'), 2, 100, r.masiva_factor)
    r.masiva_minimo = _entero(p.get('masiva_minimo'), 100, 10_000_000, r.masiva_minimo)
    r.horario_activa = p.get('horario_activa') == '1'
    r.horario_desde = _entero(p.get('horario_desde'), 0, 23, r.horario_desde)
    r.horario_hasta = _entero(p.get('horario_hasta'), 1, 24, r.horario_hasta)
    if r.horario_hasta <= r.horario_desde:
        r.horario_hasta = min(24, r.horario_desde + 1)
    r.primera_activa = p.get('primera_activa') == '1'
    r.descargas_activa = p.get('descargas_activa') == '1'
    r.descargas_maximo = _entero(p.get('descargas_maximo'), 1, 1000, r.descargas_maximo)
    r.save()
    cache.delete(CACHE_REGLAS)
    evento('lecturas_reglas', request, masiva=r.masiva_activa, factor=r.masiva_factor, minimo=r.masiva_minimo,
           horario=r.horario_activa, desde=r.horario_desde, hasta=r.horario_hasta, primera=r.primera_activa,
           descargas=r.descargas_activa, maximo=r.descargas_maximo)
    messages.success(request, 'Reglas de alerta guardadas.')
    return redirect('/lecturas-sql/#reglas')


def exportar_excel(request):
    if not _puede_ver(request.user):
        return _sin_permiso(request)
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from core.excel_seguro import neutralizar_formulas
    qs, f = _filtrar(request)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Lecturas SQL Server'
    ws.append(['Fecha', 'Última', 'Repeticiones', 'Usuario', 'Pantalla', 'Ruta', 'Parámetros', 'Base(s)', 'Tipo',
               'Consultas', 'Filas', 'Tiempo (ms)', 'Tablas / procedimientos', 'IP', 'Equipo'])
    for c in ws[1]:
        c.font = Font(bold=True)
    for l in qs[:EXCEL_MAX]:
        ws.append([l.fecha.strftime('%d/%m/%Y %H:%M:%S'), l.ultima.strftime('%d/%m/%Y %H:%M:%S'), l.repeticiones,
                   l.username, l.programa, l.ruta, l.parametros, l.bases_txt, l.get_tipo_display(),
                   l.consultas, l.filas, l.tiempo_ms, ', '.join(l.objetos), l.ip or '',
                   l.equipo_nombre])
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 20
    neutralizar_formulas(ws)
    resp = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="lecturas_sql_{f["desde"]}_{f["hasta"]}.xlsx"'
    wb.save(resp)
    return resp
