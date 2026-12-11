# ─────────────────────────────────────────────────────────────
# VIEWS · RELOJ (Asistencia con Plantillas de Horario)
# ─────────────────────────────────────────────────────────────
from django.shortcuts import render, get_object_or_404, redirect
import json
from django.db import connections, transaction, models
from django.urls import reverse
from django import forms
from datetime import datetime, time, date
from django.utils import timezone
from django.http import JsonResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.core.exceptions import PermissionDenied  # <--- hecho por claude code (seguridad 05-nov-2026)
import re as _re_seg  # <--- hecho por claude code (seguridad 05-nov-2026): validación de emp_code en los IN (...) de SQL
from django.contrib import messages
from django.core.paginator import Paginator
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required, user_passes_test
from django.utils.dateparse import parse_date
from django.conf import settings
from django.views.decorators.http import require_GET
from django.http import HttpResponse
from reportlab.lib.pagesizes import landscape, letter, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from django.utils.dateparse import parse_date

# Modelos (plantillas + reglas + asignaciones + extras)
from .models import (
    ScheduleTemplate,
    ScheduleRule,
    EmployeeScheduleAssignment,
    OvertimeRequest,
    Feriado,
    SabadoEspecial,
    SabadoAsignacion,
    TiempoCompensatorio,
    PermisoEmpleado,
    ReporteNota,
    ReporteComentario,
    FeriadoAsignacion,
    CompensatorioCalculo,
    CompensatorioInstructor,
    CompensatorioInstructorTE,
    CompensatorioInstructorTomado,
    CompensatorioMensualDetalle,
    CompensatorioMensualEmpleado,
    CompensatorioMensualValor,
    CompensatorioTomadoManual,
    DiaNoLaborableANA,
    MaestroHoraEntrada,
    MaestroHoraDia,
    RazonPermiso,
    ReportePermisoMensual,
    PermisoReporte,
    TiempoExtraDia,
    VacacionConfig,
    RelojPermiso,
    RelojConfigGlobal,
)


def _reloj_can(user, modulo, accion):
    """Verifica si el usuario puede editar/eliminar en un módulo del reloj.
    Superusers siempre pueden. Staff consulta RelojPermiso."""
    if user.is_superuser:
        return True
    try:
        return bool(getattr(user.reloj_permiso, f'{modulo}_{accion}', False))
    except Exception:
        return False


def _reloj_can_ver(user, modulo):
    """Puede VISUALIZAR el módulo.
    - Superuser: siempre.
    - Toggle "Todos" (ver_todos) activo: ve TODOS los módulos.
    - Si no: ve solo los módulos con 'ver' (o editar/eliminar, que implican ver)."""
    if user.is_superuser:
        return True
    try:
        if user.reloj_permiso.ver_todos:
            return True
    except Exception:
        return False
    return (_reloj_can(user, modulo, 'ver')
            or _reloj_can(user, modulo, 'editar')
            or _reloj_can(user, modulo, 'eliminar'))


def _reloj_ver_required(modulo):
    """Decorador: bloquea el acceso por URL si el usuario no puede ver el módulo."""
    from functools import wraps as _wraps

    def deco(viewfunc):
        @_wraps(viewfunc)
        def wrapper(request, *args, **kwargs):
            if not _reloj_can_ver(request.user, modulo):
                # <--- hecho por claude code (seguridad 05-nov-2026): quien no es del Reloj recibe 403 (antes 302 al dashboard, que abría para cualquiera)
                if not _reloj_acceso(request.user):
                    raise PermissionDenied('No tiene acceso al Reloj.')
                messages.error(request, 'No tiene permiso para ver este módulo.')
                return redirect('reloj_dashboard')
            return viewfunc(request, *args, **kwargs)
        return wrapper
    return deco


# <--- hecho por claude code (seguridad 05-nov-2026): helpers de candado del Reloj (ver informe de seguridad).
_RELOJ_MODULOS = ('reporte', 'plantilla', 'asignacion', 'compensatorio', 'feriado', 'sabado',
                  'calculo_comp', 'pruebas_comp', 'comp_mensual', 'vacaciones', 'permisos',
                  'vigilancia', 'cfp', 'reportes_pdf', 'bono_ajuste')


def _reloj_acceso(user):
    """Entrada al programa Reloj. Mismo criterio que el menú (nav_reloj = superusuario o grupo
    'reloj') + quien tenga algún módulo visible en RelojPermiso (la matriz de Permisos Reloj)."""
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or user.groups.filter(name='reloj').exists():
        return True
    return any(_reloj_can_ver(user, m) for m in _RELOJ_MODULOS)


def _reloj_json_403(msg='Sin permiso'):
    """Respuesta 403 uniforme para los endpoints AJAX/JSON del Reloj."""
    return JsonResponse({'ok': False, 'success': False, 'error': msg}, status=403)


def _reloj_puede_ver_alguno(user, *modulos):
    """True si puede VER al menos uno de los módulos (endpoints compartidos por dos pantallas)."""
    return any(_reloj_can_ver(user, m) for m in modulos)


def _reloj_exigir(request, modulo, accion):
    """None si el usuario tiene el permiso RelojPermiso (accion: 'ver' | 'editar' | 'eliminar').
    Si no: JsonResponse 403 para AJAX, o PermissionDenied (página 403 del sistema)."""
    if accion == 'ver':
        ok = _reloj_can_ver(request.user, modulo)
    else:
        ok = _reloj_can(request.user, modulo, accion)
    if ok:
        return None
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return _reloj_json_403()
    raise PermissionDenied('No tiene permiso para esta acción del Reloj.')


_RE_EMP_CODE_SQL = _re_seg.compile(r'^[0-9A-Za-z_.\-]{1,20}$')


# <--- hecho por claude code (seguridad 05-nov-2026): _sql_codigos filtra los emp_code antes de armar un IN (...) hacia ZKBio (inyección SQL de segundo orden)
def _sql_codigos(codigos):
    """Lista "'a', 'b'" para un IN (...) de SQL armado
    con f-string. Solo deja pasar códigos de empleado con formato válido (letras, dígitos, . _ -):
    algunos emp_code vienen de campos de texto libre (CompensatorioCalculo, CompensatorioInstructor)
    y una comilla permitía inyección SQL de segundo orden en ZKBio. Sin códigos válidos → "''"."""
    vals = [str(c).strip() for c in codigos]
    vals = [c for c in vals if _RE_EMP_CODE_SQL.match(c)]
    return ', '.join(f"'{c}'" for c in vals) if vals else "''"


def _es_pdf(request):
    """True si la petición pide el reporte en PDF (?fmt=pdf)."""
    return request.GET.get('fmt') == 'pdf'


def _ultimo_dia_laborable(year, month):
    """Último día hábil del mes (lun–vie, saltando feriados)."""
    import calendar as _cal
    from datetime import date as _d, timedelta as _td
    try:
        feriados = set()
        for f in Feriado.objects.filter(fecha_inicio__year=year, fecha_inicio__month=month):
            d = f.fecha_inicio
            while d <= (f.fecha_fin or f.fecha_inicio):
                if d.year == year and d.month == month:
                    feriados.add(d)
                d += _td(days=1)
    except Exception:
        feriados = set()
    d = _d(year, month, _cal.monthrange(year, month)[1])
    while d.weekday() >= 5 or d in feriados:
        d -= _td(days=1)
    return d


def _permiso_mes_cerrado(fecha, user=None):
    """True si ya pasó el cierre de permisos del mes de `fecha`:
    último día hábil del mes a las 16:35. El superuser nunca se bloquea."""
    if user is not None and getattr(user, 'is_superuser', False):
        return False
    from datetime import datetime as _dt, time as _time
    from django.utils import timezone as _tz
    uld = _ultimo_dia_laborable(fecha.year, fecha.month)
    deadline = _dt.combine(uld, _time(16, 35))
    now = _tz.localtime() if _tz.is_aware(_tz.now()) else _dt.now()
    if _tz.is_aware(now):
        deadline = _tz.make_aware(deadline, now.tzinfo)
    # Permiso PROVISIONAL: si el usuario tiene una ventana vigente para registrar
    # permisos fuera de fecha, no se le bloquea (hasta que esa fecha/hora expire).
    if user is not None:
        rp = getattr(user, 'reloj_permiso', None)
        hasta = getattr(rp, 'permisos_registrar_hasta', None) if rp else None
        if hasta:
            h = hasta
            if _tz.is_aware(now) and not _tz.is_aware(h):
                h = _tz.make_aware(h, now.tzinfo)
            elif not _tz.is_aware(now) and _tz.is_aware(h):
                h = _tz.make_naive(h, h.tzinfo)
            if now < h:
                return False
    return now >= deadline


def _reporte_pdf(request, template, context, filename):
    """Renderiza `template` (HTML de impresión) con `context` y devuelve un PDF
    vía WeasyPrint. Inline (?inline=1) para vista previa, o adjunto para descargar."""
    from weasyprint import HTML as _WHTML, CSS as _WCSS
    from django.contrib.staticfiles import finders as _finders
    from django.template.loader import render_to_string as _rts
    import re as _re

    html = _rts(template, context, request=request)

    # <--- hecho por claude code: el CSS se carga DEL DISCO, no por HTTP.
    # Con solo `base_url`, WeasyPrint pedía la hoja a https://servicios…:437/static/…
    # y esa petición no llega desde el propio servidor (el nombre resuelve a la IP
    # pública). Al fallar en silencio, el PDF salía sin estilos y en A4 vertical
    # aunque el CSS dijera `landscape`.
    hojas = []
    for href in _re.findall(r'<link[^>]+href="([^"]+\.css[^"]*)"', html):
        ruta = _finders.find(href.split('?')[0].replace(settings.STATIC_URL, '', 1))
        if ruta:
            hojas.append(_WCSS(filename=ruta))

    pdf_bytes = _WHTML(string=html,
                       base_url=request.build_absolute_uri('/')).write_pdf(stylesheets=hojas)
    disp = 'inline' if request.GET.get('inline') == '1' else 'attachment'
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'{disp}; filename="{filename}"'
    resp['X-Frame-Options'] = 'SAMEORIGIN'  # permitir vista previa en iframe del mismo sitio
    return resp


@login_required
@_reloj_ver_required('reportes_pdf')
def reportes_pdf(request):
    """Página con tabs: vista previa (PDF embebido) y descarga de cada reporte."""
    import calendar as _cal
    hoy = date.today()
    mes_str = request.GET.get('mes', hoy.strftime('%Y-%m'))
    anio = request.GET.get('anio', str(hoy.year))
    fi = hoy.replace(day=1).strftime('%Y-%m-%d')
    ff = hoy.strftime('%Y-%m-%d')
    return render(request, 'reloj/reportes_pdf.html', {
        'mes_str': mes_str, 'anio': anio, 'fi': fi, 'ff': ff,
    })

# Formularios
from .forms import (
    ScheduleTemplateForm,
    ScheduleRuleForm,
    RuleBulkForm,
    EmployeeScheduleAssignmentForm,
    FeriadoForm,
    SabadoEspecialForm,
    TiempoCompensatorioForm,
    PermisoEmpleadoForm,
    CompensatorioCalculoForm,
)


def _safe_date(value: str, default: str) -> str:
    """Valida que value sea una fecha ISO válida; devuelve default si no lo es.
    Previene SQL injection en queries que usan fechas de parámetros GET."""
    try:
        from datetime import date as _d
        return _d.fromisoformat(str(value)).strftime('%Y-%m-%d')
    except (ValueError, TypeError):
        return default


# ─────────────────────────────────────────────────────────────
# Exportar PDF (placeholder)
# ─────────────────────────────────────────────────────────────

@login_required
def exportar_pdf(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): devolvía las marcas de TODO el personal con solo login; ahora exige ver Reporte o Reportes PDF (las dos pantallas que lo enlazan)
    if not _reloj_puede_ver_alguno(request.user, 'reporte', 'reportes_pdf'):
        raise PermissionDenied('No tiene permiso para el reporte de asistencia.')
    # Lee filtros GET igual que tu view de reporte
    hoy = datetime.today()
    _fi_def = hoy.replace(day=1).strftime('%Y-%m-%d')
    _ff_def = hoy.strftime('%Y-%m-%d')
    fecha_inicio = _safe_date(request.GET.get('fecha_inicio', _fi_def), _fi_def)
    fecha_fin    = _safe_date(request.GET.get('fecha_fin', _ff_def), _ff_def)
    emp_code_f = (request.GET.get('emp_code') or "").strip()

    datos = []
    columnas = []

    # Ejecuta el mismo query que tu reporte
    query = f"""
    DECLARE @fechaInicio DATE = '{fecha_inicio}';
    DECLARE @fechaFin    DATE = '{fecha_fin}';

    ;WITH fechas AS (
        SELECT @fechaInicio AS Fecha
        UNION ALL
        SELECT DATEADD(DAY, 1, Fecha)
        FROM fechas
        WHERE Fecha < @fechaFin
    ),
    marcas AS (
        SELECT
            CAST(t.emp_code AS VARCHAR(20)) AS emp_code,
            CONVERT(DATE, t.punch_time)     AS fecha,
            CONVERT(VARCHAR(5), CAST(t.punch_time AS TIME), 108) AS hora,
            t.punch_time
        FROM dbo.iclock_transaction t
        WHERE t.punch_time IS NOT NULL
    )
    SELECT 
        e.emp_code                               AS ID_Empleado,
        e.first_name + ' ' + e.last_name         AS Empleado,
        ISNULL(p.position_name, '-')             AS Cargo,
        f.Fecha,
        ISNULL((
            SELECT STRING_AGG(m2.hora, ', ') WITHIN GROUP (ORDER BY m2.punch_time)
            FROM marcas m2
            WHERE m2.emp_code = CAST(e.emp_code AS VARCHAR(20))
              AND m2.fecha    = f.Fecha
        ), '')                                   AS Marcas,
        COUNT(m.hora)                             AS Cantidad_Marcas,
        CASE WHEN COUNT(m.hora) = 0 THEN 'AUSENTE' ELSE 'PRESENTE' END AS Estado
    FROM fechas f
    CROSS JOIN dbo.personnel_employee e
    LEFT JOIN dbo.personnel_position p ON p.id = TRY_CONVERT(INT, e.position_id)
    LEFT JOIN marcas m
           ON m.emp_code = CAST(e.emp_code AS VARCHAR(20))
          AND m.fecha    = f.Fecha
    GROUP BY e.emp_code, e.first_name, e.last_name, p.position_name, f.Fecha
    ORDER BY e.last_name, e.first_name, f.Fecha
    OPTION (MAXRECURSION 0);
    """

    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute(query)
            rows = cursor.fetchall()
            columnas = [col[0] for col in cursor.description]
            for r in rows:
                row = dict(zip(columnas, r))
                if emp_code_f and str(row.get('ID_Empleado') or "").strip() != emp_code_f:
                    continue
                datos.append(row)
    except Exception as e:
        print(f"[reloj.exportar_pdf] error SQL: {e}")  # <--- hecho por claude code (seguridad 05-nov-2026): el detalle va al log, no al navegador
        return HttpResponse("Error al generar PDF: no se pudo consultar el reloj (ZKBio).")

    # Cargar comentarios del rango para incluir en PDF
    from datetime import date as date_type
    try:
        fi_d = date_type.fromisoformat(fecha_inicio)
        ff_d = date_type.fromisoformat(fecha_fin)
    except ValueError:
        fi_d = ff_d = date_type.today()

    pdf_comentarios_map = {}
    for c in ReporteComentario.objects.filter(fecha__range=(fi_d, ff_d)):
        key = (str(c.emp_code).strip(), c.fecha)
        pdf_comentarios_map.setdefault(key, []).append(c.texto)

    # ----- PDF GENERATION -----
    response = HttpResponse(content_type="application/pdf")
    _disp = 'inline' if request.GET.get('inline') == '1' else 'attachment'
    response['Content-Disposition'] = f'{_disp}; filename="reporte_asistencia.pdf"'
    response['X-Frame-Options'] = 'SAMEORIGIN'  # permitir vista previa en iframe

    from xml.sax.saxutils import escape as _xesc

    MARGIN = 22
    page_w, _ = landscape(A4)                       # A4 horizontal (más ancho para comentarios)
    avail_w = page_w - 2 * MARGIN
    doc = SimpleDocTemplate(response, pagesize=landscape(A4),
                            leftMargin=MARGIN, rightMargin=MARGIN, topMargin=22, bottomMargin=22)
    styles = getSampleStyleSheet()
    cell_style = ParagraphStyle('cell', parent=styles['Normal'], fontSize=8, leading=10)
    sub_style  = ParagraphStyle('sub', parent=styles['Normal'], fontSize=9, textColor=colors.HexColor("#555555"))
    elements = []

    # Encabezado: título + rango + quién y cuándo lo generó
    usuario = (request.user.get_full_name() or request.user.get_username()) if request.user.is_authenticated else 'Anónimo'
    generado = hoy.strftime('%d/%m/%Y %H:%M')
    elements.append(Paragraph("Reporte de Asistencia", styles["Title"]))
    elements.append(Spacer(1, 6))
    elements.append(Paragraph(f"Desde: <b>{fecha_inicio}</b> &nbsp;&nbsp;&nbsp; Hasta: <b>{fecha_fin}</b>", styles["Normal"]))
    elements.append(Paragraph(f"Generado el {generado} por {_xesc(usuario)}", sub_style))
    elements.append(Spacer(1, 8))

    pdf_columnas = columnas + ["Comentarios"]
    # Columnas que envuelven texto (Paragraph); el resto queda centrado como texto plano
    WRAP = {'Empleado', 'Cargo', 'Marcas', 'Comentarios'}
    # Pesos de ancho por columna (se escalan al 100% del papel)
    PESOS = {'ID_Empleado': 55, 'Empleado': 130, 'Cargo': 95, 'Fecha': 60,
             'Marcas': 110, 'Cantidad_Marcas': 62, 'Estado': 66, 'Comentarios': 210}
    pesos = [PESOS.get(c, 80) for c in pdf_columnas]
    factor = avail_w / sum(pesos)
    col_widths = [p * factor for p in pesos]

    data = [[Paragraph(f'<b>{_xesc(c)}</b>', ParagraphStyle('h', parent=cell_style, textColor=colors.white))
             for c in pdf_columnas]]
    marcas_col_idx = columnas.index('Marcas') if 'Marcas' in columnas else None
    for row in datos:
        emp_code_r = str(row.get('ID_Empleado') or "").strip()
        fecha_r    = row.get('Fecha')
        comentarios_txt = " | ".join(pdf_comentarios_map.get((emp_code_r, fecha_r), []))
        fila = [str(row[c]) if row.get(c) is not None else "" for c in columnas]
        if marcas_col_idx is not None and fila[marcas_col_idx]:
            raw_marks = [m.strip() for m in fila[marcas_col_idx].split(',') if m.strip()]
            fila[marcas_col_idx] = ', '.join(_dedup_marcas_hora(raw_marks))
        valores = fila + [comentarios_txt]
        celdas = []
        for c, v in zip(pdf_columnas, valores):
            if c in WRAP:
                celdas.append(Paragraph(_xesc(v or ""), cell_style))
            else:
                celdas.append(v)
        data.append(celdas)

    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#2C3E50")),
        ('TEXTCOLOR', (0,0), (-1,0), colors.white),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('FONTSIZE', (0,1), (-1,-1), 8),
        ('TOPPADDING', (0,0), (-1,0), 6),
        ('BOTTOMPADDING', (0,0), (-1,0), 6),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#34495E")),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.whitesmoke, colors.lightgrey]),
    ]))
    elements.append(table)
    doc.build(elements)
    return response
# ─────────────────────────────────────────────────────────────
# Utilidades generales
# ─────────────────────────────────────────────────────────────

def _is_ajax(request):
    """Devuelve True si la petición es AJAX (para respuestas JSON en modales)."""
    return request.headers.get('x-requested-with') == 'XMLHttpRequest'


def staff_required(view_func):
    return login_required(user_passes_test(lambda u: u.is_staff or u.is_superuser)(view_func))


FMT_HHMM = "%H:%M"  # formato estándar HH:MM

def _to_hhmm(val):
    """
    Normaliza varios tipos (None/time/datetime/str) a cadena 'HH:MM'.
    - datetime aware -> se convierte a tz local y se formatea.
    - datetime naive -> se formatea directo.
    - str -> intenta parsear a HH:MM; si no, se retorna como viene.
    """
    if val is None:
        return None

    if isinstance(val, time):
        return val.strftime(FMT_HHMM)

    if isinstance(val, datetime):
        dt = val
        try:
            if timezone.is_aware(dt):
                dt = timezone.localtime(dt)
            return dt.strftime(FMT_HHMM)
        except Exception:
            return dt.replace(tzinfo=None).strftime(FMT_HHMM)

    if isinstance(val, str):
        s = val.strip()
        if len(s) >= 5 and len(s.split(":")[0]) in (1, 2) and s[2] == ':':
            # ya parece 'HH:MM...' (y soporta 'H:MM')
            # normaliza a 5 caracteres si viene 'H:MM'
            parts = s.split(":")
            hh = parts[0].zfill(2)
            mm = parts[1][:2]
            return f"{hh}:{mm}"
        for pat in ("%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(s, pat).strftime(FMT_HHMM)
            except Exception:
                continue
        return s

    try:
        return str(val)
    except Exception:
        return None


def _parse_hhmm_to_dt(hhmm):
    """Convierte 'HH:MM' en datetime (con fecha dummy de hoy) para poder restas/comparaciones."""
    if not hhmm:
        return None
    try:
        # Asegura dos dígitos en horas
        h, m = hhmm.split(":")
        hhmm = f"{int(h):02d}:{int(m):02d}"
        return datetime.strptime(hhmm, FMT_HHMM)
    except Exception:
        return None


def _mins_between(a_dt, b_dt):
    """Retorna los minutos (int) entre dos datetime."""
    return int((b_dt - a_dt).total_seconds() // 60)


def _dedup_marcas_hora(marcas: list, ventana_minutos: int = 5) -> list:
    """Elimina marcas duplicadas que llegaron dentro de `ventana_minutos` entre sí
    (doble toque accidental del reloj ZKBio). Marcas más separadas siempre se conservan."""
    if not marcas:
        return marcas
    deduped = [marcas[0]]
    for mk in marcas[1:]:
        try:
            t_prev = datetime.strptime(deduped[-1], '%H:%M')
            t_cur  = datetime.strptime(mk, '%H:%M')
            if abs((t_cur - t_prev).total_seconds()) > ventana_minutos * 60:
                deduped.append(mk)
        except Exception:
            deduped.append(mk)
    return deduped


def _sum_sched_minutes(segments):
    """
    Suma minutos programados de una lista de segmentos [(in_hhmm, out_hhmm), ...].
    Soporta turno partido (p. ej. mañana y tarde).
    """
    total = 0
    for hh_in, hh_out in segments:
        t_in = _parse_hhmm_to_dt(hh_in)
        t_out = _parse_hhmm_to_dt(hh_out)
        if t_in and t_out and t_out > t_in:
            total += _mins_between(t_in, t_out)
    return total


def _first_in_last_out(segments):
    """
    A partir de segmentos programados, devuelve:
    - primer_inicio ('HH:MM') para comparar llegadas
    - ultimo_fin    ('HH:MM') para comparar salidas
    Si no hay datos suficientes, retorna (None, None).
    """
    starts = [_parse_hhmm_to_dt(s[0]) for s in segments if s and s[0]]
    ends   = [_parse_hhmm_to_dt(s[1]) for s in segments if s and s[1]]
    starts = [s for s in starts if s]
    ends   = [e for e in ends if e]
    if not starts or not ends:
        return (None, None)
    return (min(starts).strftime(FMT_HHMM), max(ends).strftime(FMT_HHMM))


# ─────────────────────────────────────────────────────────────
# Helpers de PLANTILLAS/ASIGNACIONES para resolver horario del día
# ─────────────────────────────────────────────────────────────

def _plantilla_para_fecha(emp_code: str, fecha: date) -> int | None:
    """
    Devuelve el ID de la plantilla vigente para un empleado en 'fecha'.
    Reglas:
      - activo=True
      - fecha_inicio <= fecha <= fecha_fin (o fecha_fin es NULL)
    Si hay varias, prioriza la de fecha_inicio más reciente.
    """
    qs = (EmployeeScheduleAssignment.objects
          .filter(emp_code=emp_code, activo=True, fecha_inicio__lte=fecha)
          .order_by("-fecha_inicio"))
    for a in qs:
        if a.fecha_fin is None or a.fecha_fin >= fecha:
            return a.template_id
    return None


def _reglas_del_dia(template_id: int, weekday: int) -> ScheduleRule | None:
    """Devuelve la regla de la plantilla para un 'weekday' (0=Lunes ... 6=Domingo)."""
    try:
        return ScheduleRule.objects.get(template_id=template_id, weekday=weekday)
    except ScheduleRule.DoesNotExist:
        return None


def _segmentos_programados(emp_code: str, fecha: date):
    """
    Resuelve los segmentos programados para 'emp_code' en la 'fecha' dada.
    Retorna lista de tuplas [(entrada_hhmm, salida_hhmm), ...].
    Si el día no se trabaja o no hay plantilla, devuelve [].
    """
    tpl_id = _plantilla_para_fecha(emp_code, fecha)
    if not tpl_id:
        return []

    rule = _reglas_del_dia(tpl_id, fecha.weekday())
    if not rule or not rule.trabaja:
        return []

    segs = []
    if rule.entrada_manana and rule.salida_manana:
        segs.append((_to_hhmm(rule.entrada_manana), _to_hhmm(rule.salida_manana)))
    if rule.entrada_tarde and rule.salida_tarde:
        segs.append((_to_hhmm(rule.entrada_tarde), _to_hhmm(rule.salida_tarde)))
    return segs


# ─────────────────────────────────────────────────────────────
# Utilidad: obtener lista de empleados desde ZKBioTime (para combos)
# ─────────────────────────────────────────────────────────────

def get_empleados_zkbiotime():
    """
    Devuelve lista [(emp_code, 'Nombre Apellido')] para llenar dropdowns.
    Fuente: ZKBioTime (SQL Server).
    """
    with connections['zkbio_sqlserver'].cursor() as cursor:
        cursor.execute("""
            SELECT emp_code, first_name + ' ' + last_name AS nombre
            FROM dbo.personnel_employee
            ORDER BY first_name, last_name
        """)
        return cursor.fetchall()


# ─────────────────────────────────────────────────────────────
# Dashboard principal
# ─────────────────────────────────────────────────────────────

@login_required
def dashboard(request):
    """Renderiza el panel principal del módulo Reloj.
    Los cards se muestran según el permiso de visualización por módulo."""
    # <--- hecho por claude code (seguridad 05-nov-2026): candado del programa (mismo criterio que el menú nav_reloj + RelojPermiso)
    if not _reloj_acceso(request.user):
        raise PermissionDenied('No tiene acceso al Reloj.')
    mods = ['reporte', 'plantilla', 'asignacion', 'compensatorio',
            'feriado', 'sabado', 'calculo_comp', 'vacaciones', 'reportes_pdf',
            'vigilancia', 'pruebas_comp']   # <--- hecho por claude code (16-sep-2026): botón Pruebas
    puede = {m: _reloj_can_ver(request.user, m) for m in mods}
    return render(request, 'reloj/dashboard.html', {'puede': puede})


# ─────────────────────────────────────────────────────────────
# Gráfica: detalle (modal) y totales (pastel)
# ─────────────────────────────────────────────────────────────

@login_required
def grafica_detalle(request):
    """
    (Modal) Devuelve JSON con filas por 'estado' entre fechas:
    - estado: 'PRESENTE' o 'AUSENTE'
    - fecha_inicio, fecha_fin: 'YYYY-MM-DD'
    Respuesta: {"success": bool, "error": str|None, "rows": [{emp_code, empleado, fecha, marcas}, ...]}
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): marcas de todo el personal con solo login → exige ver Reporte (como la pantalla Gráfica)
    if not _reloj_can_ver(request.user, 'reporte'):
        return _reloj_json_403()
    estado = (request.GET.get('estado') or 'PRESENTE').upper()
    hoy = datetime.today()
    fi_def = hoy.replace(day=1).strftime('%Y-%m-%d')
    ff_def = hoy.strftime('%Y-%m-%d')
    fecha_inicio = _safe_date(request.GET.get('fecha_inicio', fi_def), fi_def)
    fecha_fin    = _safe_date(request.GET.get('fecha_fin', ff_def), ff_def)

    rows_out, error = [], None

    if estado == 'PRESENTE':
        # Un registro por empleado/día, agregando TODAS las marcas ordenadas
        query = f"""
        DECLARE @fechaInicio DATE = '{fecha_inicio}';
        DECLARE @fechaFin    DATE = '{fecha_fin}';

        SELECT
            e.emp_code                                   AS emp_code,
            (e.first_name + ' ' + e.last_name)           AS empleado,
            CONVERT(DATE, t.punch_time)                  AS fecha,
            STRING_AGG(CONVERT(VARCHAR(5), CAST(t.punch_time AS TIME), 108), ', ')
                WITHIN GROUP (ORDER BY t.punch_time)     AS marcas
        FROM dbo.iclock_transaction t
        INNER JOIN dbo.personnel_employee e ON e.emp_code = t.emp_code
        WHERE t.punch_time >= @fechaInicio
          AND t.punch_time <  DATEADD(DAY, 1, @fechaFin)
        GROUP BY e.emp_code, e.first_name, e.last_name, CONVERT(DATE, t.punch_time)
        ORDER BY fecha, e.emp_code;
        """
        try:
            with connections['zkbio_sqlserver'].cursor() as cursor:
                cursor.execute(query)
                for emp_code, empleado, fecha, marcas in cursor.fetchall():
                    rows_out.append({
                        "emp_code": str(emp_code),
                        "empleado": empleado,
                        "fecha": fecha.strftime("%Y-%m-%d"),
                        "marcas": marcas or ""
                    })
        except Exception as e:
            error = str(e)

    else:  # AUSENTE
        # Universo de empleados × fechas MENOS los que marcaron
        query = f"""
        DECLARE @fechaInicio DATE = '{fecha_inicio}';
        DECLARE @fechaFin    DATE = '{fecha_fin}';

        ;WITH fechas AS (
            SELECT @fechaInicio AS f
            UNION ALL
            SELECT DATEADD(DAY, 1, f) FROM fechas WHERE f < @fechaFin
        ),
        presentes AS (
            SELECT DISTINCT t.emp_code, CONVERT(DATE, t.punch_time) AS fecha
            FROM dbo.iclock_transaction t
            WHERE t.punch_time >= @fechaInicio
              AND t.punch_time <  DATEADD(DAY, 1, @fechaFin)
        )
        SELECT
            e.emp_code                         AS emp_code,
            (e.first_name + ' ' + e.last_name) AS empleado,
            f.f                                AS fecha
        FROM dbo.personnel_employee e
        CROSS JOIN fechas f
        LEFT JOIN presentes p
               ON p.emp_code = e.emp_code AND p.fecha = f.f
        WHERE p.emp_code IS NULL
        ORDER BY f.f, e.emp_code
        OPTION (MAXRECURSION 0);
        """
        try:
            with connections['zkbio_sqlserver'].cursor() as cursor:
                cursor.execute(query)
                for emp_code, empleado, fecha in cursor.fetchall():
                    rows_out.append({
                        "emp_code": str(emp_code),
                        "empleado": empleado,
                        "fecha": fecha.strftime("%Y-%m-%d"),
                        "marcas": ""  # ausentes no tienen marcas
                    })
        except Exception as e:
            error = str(e)

    return JsonResponse({"success": error is None, "error": error, "rows": rows_out})


@login_required
@_reloj_ver_required('reporte')
def grafica(request):
    """
    (Vista) Renderiza la página de gráfico pastel:
    - Cuenta PRESENTE si hay al menos una marca por empleado/día en el rango,
      de lo contrario AUSENTE. Muestra totales en el pastel.
    """
    hoy = datetime.today()
    fecha_inicio_default = hoy.replace(day=1).strftime('%Y-%m-%d')
    fecha_fin_default    = hoy.strftime('%Y-%m-%d')

    fecha_inicio = _safe_date(request.GET.get('fecha_inicio', fecha_inicio_default), fecha_inicio_default)
    fecha_fin    = _safe_date(request.GET.get('fecha_fin', fecha_fin_default), fecha_fin_default)

    presentes = 0
    ausentes  = 0
    error     = None

    query = f"""
    DECLARE @fechaInicio DATE = '{fecha_inicio}';
    DECLARE @fechaFin    DATE = '{fecha_fin}';

    ;WITH fechas AS (
        SELECT @fechaInicio AS Fecha
        UNION ALL
        SELECT DATEADD(DAY, 1, Fecha)
        FROM fechas
        WHERE Fecha < @fechaFin
    ),
    estado_dia AS (
        SELECT
            e.emp_code,
            f.Fecha,
            CASE 
                WHEN EXISTS (
                    SELECT 1
                    FROM dbo.iclock_transaction t
                    WHERE t.emp_code = e.emp_code
                      AND CONVERT(DATE, t.punch_time) = f.Fecha
                )
                THEN 'PRESENTE' ELSE 'AUSENTE'
            END AS Estado
        FROM fechas f
        CROSS JOIN dbo.personnel_employee e
    )
    SELECT Estado, COUNT(*) AS Total
    FROM estado_dia
    GROUP BY Estado
    OPTION (MAXRECURSION 0);
    """

    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute(query)
            for estado, total in cursor.fetchall():
                est = (estado or '').upper()
                if est == 'PRESENTE':
                    presentes = int(total or 0)
                elif est == 'AUSENTE':
                    ausentes = int(total or 0)
    except Exception as e:
        error = f"Error al consultar la base de datos: {str(e)}"

    contexto = {
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'presentes': presentes,
        'ausentes': ausentes,
        'error': error,
    }
    return render(request, 'reloj/grafica.html', contexto)



# ─────────────────────────────────────────────────────────────
# Reporte de marcas diarias por empleado (STRING_AGG)
# ─────────────────────────────────────────────────────────────

def get_empleado_options():
    """Genera opciones para el <select> de empleado [(emp_code, "emp_code - Nombre"), ...]."""
    opciones = []
    with connections['zkbio_sqlserver'].cursor() as cursor:
        cursor.execute("""
            SELECT CAST(emp_code AS VARCHAR(20)) AS code,
                   (first_name + ' ' + last_name) AS nombre
            FROM dbo.personnel_employee
            ORDER BY first_name, last_name
        """)
        for code, nombre in cursor.fetchall():
            code = (code or "").strip()
            nombre = (nombre or "").strip()
            opciones.append((code, f"{code} - {nombre}"))
    return opciones


@login_required
@_reloj_ver_required('reporte')
def reporte(request):
    """
    Reporte principal de marcas con horario programado, chips coloreados y comentarios.
    Columnas: ID Empleado | Empleado | Horario Programado | Fecha |
              Marcas del Día | Cantidad Marcas | Comentario | Estado
    """
    hoy = datetime.today()
    fecha_inicio_default = hoy.replace(day=1).strftime('%Y-%m-%d')
    fecha_fin_default    = hoy.strftime('%Y-%m-%d')

    fecha_inicio = _safe_date(request.GET.get('fecha_inicio', fecha_inicio_default), fecha_inicio_default)
    fecha_fin    = _safe_date(request.GET.get('fecha_fin', fecha_fin_default), fecha_fin_default)
    emp_code_f   = (request.GET.get('emp_code') or "").strip()

    datos = []
    error = None

    if request.GET.get('fecha_inicio') and request.GET.get('fecha_fin'):
        # SQL simplificado: sin Cargo, solo datos base por empleado/día
        query = f"""
DECLARE @fechaInicio DATE = '{fecha_inicio}';
DECLARE @fechaFin    DATE = '{fecha_fin}';

;WITH fechas AS (
    SELECT @fechaInicio AS Fecha
    UNION ALL
    SELECT DATEADD(DAY, 1, Fecha)
    FROM fechas
    WHERE Fecha < @fechaFin
)
SELECT
    e.emp_code                        AS ID_Empleado,
    e.first_name + ' ' + e.last_name  AS Empleado,
    f.Fecha,
    MIN(t.punch_time)                  AS Hora_Entrada,
    MAX(t.punch_time)                  AS Hora_Salida,
    COUNT(t.punch_time)                AS Cantidad_Marcas,
    CASE WHEN COUNT(t.punch_time) = 0 THEN 'AUSENTE' ELSE 'PRESENTE' END AS Estado
FROM fechas f
CROSS JOIN dbo.personnel_employee e
LEFT JOIN dbo.iclock_transaction t
       ON t.emp_code = e.emp_code
      AND CONVERT(DATE, t.punch_time) = f.Fecha
GROUP BY e.emp_code, e.first_name, e.last_name, f.Fecha
ORDER BY e.last_name, e.first_name, f.Fecha
OPTION (MAXRECURSION 0);
"""
        try:
            with connections['zkbio_sqlserver'].cursor() as cursor:
                cursor.execute(query)
                rows      = cursor.fetchall()
                columnas  = [col[0] for col in cursor.description]

            # Marcas individuales por empleado/día (para chips coloreados)
            marcas_map = {}
            try:
                with connections['zkbio_sqlserver'].cursor() as cur2:
                    cur2.execute(f"""
                        SELECT
                            CAST(t.emp_code AS VARCHAR(20)) AS emp_code,
                            CONVERT(DATE, t.punch_time)     AS fecha,
                            CONVERT(VARCHAR(5), CAST(t.punch_time AS TIME), 108) AS hhmm
                        FROM dbo.iclock_transaction t
                        WHERE CONVERT(DATE, t.punch_time) BETWEEN '{fecha_inicio}' AND '{fecha_fin}'
                        ORDER BY t.emp_code, t.punch_time
                    """)
                    for emp_m, fecha_m, hhmm in cur2.fetchall():
                        marcas_map.setdefault((str(emp_m).strip(), fecha_m), []).append(hhmm)
            except Exception as ex:
                print(f"[WARN] marcas_map reporte: {ex}")

            # Notas/comentarios en bulk para el rango
            from datetime import date as date_type
            try:
                fi_d = date_type.fromisoformat(fecha_inicio)
                ff_d = date_type.fromisoformat(fecha_fin)
            except ValueError:
                fi_d = ff_d = hoy.date()

            comentarios_map = {}
            # <--- hecho por claude code (seguridad 05-nov-2026): la X de borrar solo donde comentario_delete_ajax lo permite (Reporte – Editar y ser el autor, o Reporte – Eliminar)
            _cmt_editar = _reloj_can(request.user, 'reporte', 'editar')
            _cmt_ajenos = _cmt_editar and _reloj_can(request.user, 'reporte', 'eliminar')
            for c in ReporteComentario.objects.filter(fecha__range=(fi_d, ff_d)):
                comentarios_map.setdefault((c.emp_code, c.fecha), []).append(
                    {'pk': c.pk, 'texto': c.texto,
                     'puede_borrar': _cmt_ajenos or (_cmt_editar and c.creado_por_id == request.user.pk)}
                )

            # Mapa de feriados: (emp_code, date) -> descripcion
            from datetime import timedelta as _td2
            feriados_map_r = {}
            try:
                for asig in FeriadoAsignacion.objects.filter(
                    feriado__fecha_inicio__lte=ff_d,
                    feriado__fecha_fin__gte=fi_d,
                ).select_related("feriado"):
                    d = asig.feriado.fecha_inicio
                    while d <= asig.feriado.fecha_fin:
                        if fi_d <= d <= ff_d:
                            feriados_map_r[(asig.emp_code.strip(), d)] = asig.feriado.descripcion
                        d += _td2(days=1)
            except Exception as _ex:
                print(f"[WARN] feriados_map reporte: {_ex}")

            # Mapa de sábados especiales: (emp_code, date) -> descripcion
            sabados_especiales_r = set()
            sabados_especiales_desc_r = {}
            try:
                for asig in SabadoAsignacion.objects.filter(
                    sabado__fecha__gte=fi_d,
                    sabado__fecha__lte=ff_d,
                ).select_related("sabado"):
                    key = (asig.emp_code.strip(), asig.sabado.fecha)
                    sabados_especiales_r.add(key)
                    sabados_especiales_desc_r[key] = asig.sabado.descripcion or "Sábado especial"
            except Exception as _ex:
                print(f"[WARN] sabados_especiales reporte: {_ex}")

            DEF_IN, DEF_OUT = "07:00", "16:48"

            # Diagnóstico: tipo de fecha_d (temporal)
            if rows:
                _muestra = dict(zip(columnas, rows[0]))
                _fd_muestra = _muestra.get('Fecha')
                print(f"[DIAG reporte] tipo fecha_d={type(_fd_muestra)} valor={_fd_muestra} "
                      f"total_rows={len(rows)} feriados_map_size={len(feriados_map_r)}")

            for r in rows:
                row      = dict(zip(columnas, r))
                emp_code = str(row.get('ID_Empleado') or "").strip()
                fecha_d  = row.get('Fecha')

                # Normalizar a datetime.date para comparaciones seguras
                from datetime import datetime as _dt_cls, date as _date_cls
                if isinstance(fecha_d, _dt_cls):
                    fecha_d = fecha_d.date()

                # Filtro por empleado
                if emp_code_f and emp_code != emp_code_f:
                    continue

                # Feriado asignado
                es_feriado = feriados_map_r.get((emp_code, fecha_d)) if fecha_d else None

                # Sábado especial asignado a este empleado
                es_sabado_especial = (emp_code, fecha_d) in sabados_especiales_r if fecha_d else False

                # Filtro por horario: omitir días que el empleado no trabaja
                # (excepto si marcó físicamente, es feriado asignado, o sábado especial)
                cantidad_marcas = int(row.get('Cantidad_Marcas') or 0)
                if cantidad_marcas == 0 and not es_feriado and not es_sabado_especial:
                    tpl_id = _plantilla_para_fecha(emp_code, fecha_d)
                    if tpl_id:
                        rule = _reglas_del_dia(tpl_id, fecha_d.weekday())
                        if not rule or not rule.trabaja:
                            continue
                    else:
                        # Sin plantilla → solo omitir fines de semana
                        if fecha_d.weekday() >= 5:
                            continue

                # Horario programado
                segs = _segmentos_programados(emp_code, fecha_d)
                if segs:
                    prog_first_in, prog_last_out = _first_in_last_out(segs)
                    no_programado = False
                else:
                    prog_first_in, prog_last_out = DEF_IN, DEF_OUT
                    no_programado = True

                # Colores de entrada / salida
                h_in_real  = _to_hhmm(row.get('Hora_Entrada'))
                h_out_real = _to_hhmm(row.get('Hora_Salida'))

                color_in_class  = ""
                color_out_class = ""
                try:
                    if h_in_real and prog_first_in:
                        tin_real = _parse_hhmm_to_dt(h_in_real)
                        tin_prog = _parse_hhmm_to_dt(prog_first_in)
                        color_in_class = "hora-verde" if tin_real <= tin_prog else "hora-rojo"
                    if h_out_real and prog_last_out:
                        tout_real = _parse_hhmm_to_dt(h_out_real)
                        tout_prog = _parse_hhmm_to_dt(prog_last_out)
                        if tout_real > tout_prog:
                            color_out_class = "hora-azul"
                        elif tout_real == tout_prog:
                            color_out_class = "hora-verde"
                        else:
                            color_out_class = "hora-rojo"
                except Exception:
                    pass

                # Chips coloreados — deduplicar marcas en la misma hora del reloj (mismo HH)
                key = (emp_code, fecha_d)
                marcas_list = _dedup_marcas_hora(marcas_map.get(key, []))
                marcas_coloreadas = []
                for idx, t_mark in enumerate(marcas_list):
                    cls = ""
                    if idx == 0:
                        cls = color_in_class
                    elif idx == len(marcas_list) - 1:
                        cls = color_out_class
                    marcas_coloreadas.append({'t': t_mark, 'cls': cls})

                row['No_Programado']    = no_programado
                row['Horario_Prog']     = f"{prog_first_in} → {prog_last_out}" if not no_programado else ""
                row['Marcas_Dia']       = marcas_coloreadas
                row['Cantidad_Marcas']  = len(marcas_coloreadas)
                row['Comentarios']      = comentarios_map.get((emp_code, fecha_d), [])
                row['Es_Feriado']       = bool(es_feriado)
                row['Feriado_Desc']     = es_feriado or ""
                row['Es_Sabado_Esp']    = es_sabado_especial
                row['Sabado_Esp_Desc']  = sabados_especiales_desc_r.get((emp_code, fecha_d), "") if es_sabado_especial else ""
                # Cierre de permisos: bloquea ingreso pasado el último día hábil 16:35
                row['Bloqueado']        = _permiso_mes_cerrado(fecha_d, request.user)
                # Sort key por apellido para DataTables
                nombre_e = str(row.get('Empleado') or '')
                partes_e = nombre_e.rsplit(' ', 1)
                row['Empleado_Sort'] = (partes_e[-1] + ' ' + partes_e[0]).lower() if len(partes_e) > 1 else nombre_e.lower()
                datos.append(row)

        except Exception as e:
            error = f"Error al consultar la base de datos: {str(e)}"

    # Mapa de permisos registrados → {"emp_code|YYYY-MM-DD": [PermisoReporte, ...]}
    permisos_map = {}
    if datos:
        from datetime import date as _d
        try:
            fi_p = _d.fromisoformat(fecha_inicio)
            ff_p = _d.fromisoformat(fecha_fin)
        except ValueError:
            fi_p = ff_p = date.today()
        from datetime import timedelta as _td
        for p in PermisoReporte.objects.filter(fecha__range=(fi_p, ff_p)):
            ec = (p.emp_code or '').strip()
            if emp_code_f and ec != emp_code_f:
                continue
            # Expandir el permiso a cada día del rango fecha..fecha_fin
            fin = p.fecha_fin if p.fecha_fin else p.fecha
            cur = p.fecha
            while cur <= fin:
                key = f"{ec}|{cur.isoformat()}"
                permisos_map.setdefault(key, []).append(p)
                cur += _td(days=1)

    # Serializar para JS: {emp_code|fecha: [{pk, tipo, dias, razon, comentario}, ...]}
    import json as _json
    permisos_json = {}
    for key, lista in permisos_map.items():
        permisos_json[key] = [
            {'pk': p.pk, 'tipo': p.tipo, 'dias': str(p.dias),
             'razon': p.razon, 'comentario': p.comentario,
             'fecha': p.fecha.isoformat(),
             'fecha_fin': p.fecha_fin.isoformat() if p.fecha_fin else None,
             'horas': str(p.horas) if p.horas is not None else None}
            for p in lista
        ]

    u = request.user
    can_edit_permisos   = _reloj_can(u, 'reporte', 'editar')
    can_delete_permisos = _reloj_can(u, 'reporte', 'eliminar')

    contexto = {
        'datos': datos,
        'error': error,
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'empleados_opts': get_empleado_options(),
        'emp_code_f': emp_code_f,
        'campos_permiso': CAMPOS_PERMISO,
        # <--- hecho por claude code (seguridad 05-nov-2026): la plantilla lo imprime con |safe dentro de <script>; se escapan < > & (como json_script) para que una razón/comentario con "</script>" no inyecte HTML
        'permisos_json': _json.dumps(permisos_json).replace('<', '\\u003C').replace('>', '\\u003E').replace('&', '\\u0026'),
        'can_edit_permisos':   can_edit_permisos,
        'can_delete_permisos': can_delete_permisos,
        'razones': list(RazonPermiso.objects.filter(activo=True).values_list('texto', flat=True)),
    }
    return render(request, 'reloj/reporte.html', contexto)


# ──────────────────────────────────────────────────────────────
# AJAX → Comentarios múltiples en Generar Reporte (máx. 5)
# ──────────────────────────────────────────────────────────────
@require_POST
@login_required
def comentario_add_ajax(request):
    from datetime import date as date_type
    # <--- hecho por claude code (seguridad 05-nov-2026): antes cualquier usuario con sesión comentaba; ahora Reporte – Editar (glorenzo, yzavala, ylagos lo tienen)
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return _reloj_json_403()
    emp_code  = request.POST.get('emp_code', '').strip()[:20]
    fecha_str = request.POST.get('fecha', '').strip()
    texto     = request.POST.get('texto', '').strip()[:1000]

    if not emp_code or not fecha_str or not texto:
        return JsonResponse({'ok': False, 'error': 'Datos incompletos'}, status=400)

    try:
        fecha = date_type.fromisoformat(fecha_str)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Fecha inválida'}, status=400)

    if ReporteComentario.objects.filter(emp_code=emp_code, fecha=fecha).count() >= 5:
        return JsonResponse({'ok': False, 'error': 'Máximo 5 comentarios por registro'}, status=400)

    obj = ReporteComentario.objects.create(
        emp_code=emp_code, fecha=fecha, texto=texto, creado_por=request.user
    )
    return JsonResponse({'ok': True, 'pk': obj.pk, 'texto': obj.texto})


@require_POST
@login_required
def comentario_delete_ajax(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): borraba por pk el comentario de cualquiera; ahora Reporte – Editar y ser el autor, o Reporte – Eliminar para los ajenos
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return _reloj_json_403()
    obj = get_object_or_404(ReporteComentario, pk=pk)
    if obj.creado_por_id != request.user.pk and not _reloj_can(request.user, 'reporte', 'eliminar'):
        return _reloj_json_403('Solo puede eliminar sus propios comentarios.')
    obj.delete()
    return JsonResponse({'ok': True})


@require_POST
@login_required
def reporte_nota_ajax(request):
    """Endpoint legacy — conservado para compatibilidad."""
    return JsonResponse({'ok': False, 'error': 'Usar comentario_add_ajax'}, status=410)


# ─────────────────────────────────────────────────────────────
# CRUD · Plantillas y Reglas (con creación en lote)
# ─────────────────────────────────────────────────────────────

@login_required
@_reloj_ver_required('plantilla')
def plantilla_list(request):
    """Lista de plantillas de horario (con enlace para editar y agregar reglas)."""
    plantillas = ScheduleTemplate.objects.all().order_by("nombre")
    return render(request, "reloj/plantilla_list.html", {
        "plantillas":  plantillas,
        "can_edit":    _reloj_can(request.user, 'plantilla', 'editar'),
        "can_delete":  _reloj_can(request.user, 'plantilla', 'eliminar'),
    })


@login_required
def plantilla_edit(request, pk=None):
    """
    Crear/editar una plantilla. Si existe, muestra sus reglas.
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): solo login escribía plantillas; crear/guardar = Plantilla – Editar, ver una existente = Plantilla – Ver
    _r = _reloj_exigir(request, 'plantilla', 'editar' if (request.method == 'POST' or not pk) else 'ver')
    if _r:
        return _r
    plantilla = get_object_or_404(ScheduleTemplate, pk=pk) if pk else None
    if request.method == "POST":
        form = ScheduleTemplateForm(request.POST, instance=plantilla)
        if form.is_valid():
            obj = form.save()
            messages.success(request, "Plantilla guardada.")
            return redirect("reloj_plantilla_edit", pk=obj.pk)
    else:
        form = ScheduleTemplateForm(instance=plantilla)

    reglas = ScheduleRule.objects.filter(template=plantilla).order_by("weekday") if plantilla else []
    return render(request, "reloj/plantilla_form.html", {"form": form, "plantilla": plantilla, "reglas": reglas})


@login_required
def regla_add(request, template_pk):
    """
    Crea/actualiza reglas **en lote** para varios días a la vez con checkboxes.
    - Si ya existe la regla (template, weekday), se actualiza.
    - Si no existe, se crea.
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): crea/actualiza reglas en lote → Plantilla – Editar
    _r = _reloj_exigir(request, 'plantilla', 'editar')
    if _r:
        return _r
    plantilla = get_object_or_404(ScheduleTemplate, pk=template_pk)

    if request.method == "POST":
        form = RuleBulkForm(request.POST)
        if form.is_valid():
            weekdays = form.cleaned_data["weekdays"]      # lista de ints
            trabaja  = form.cleaned_data["trabaja"]
            em = form.cleaned_data["entrada_manana"]
            sm = form.cleaned_data["salida_manana"]
            et = form.cleaned_data["entrada_tarde"]
            st = form.cleaned_data["salida_tarde"]

            creadas, actualizadas = 0, 0
            with transaction.atomic():
                for wd in weekdays:
                    obj, created = ScheduleRule.objects.update_or_create(
                        template=plantilla,
                        weekday=wd,
                        defaults={
                            "trabaja": trabaja,
                            "entrada_manana": em if trabaja else None,
                            "salida_manana": sm if trabaja else None,
                            "entrada_tarde": et if trabaja else None,
                            "salida_tarde": st if trabaja else None,
                        }
                    )
                    if created:
                        creadas += 1
                    else:
                        actualizadas += 1

            messages.success(
                request,
                f"Reglas guardadas: Creadas {creadas}, Actualizadas {actualizadas}."
            )
            return redirect("reloj_plantilla_edit", plantilla.pk)
    else:
        # Por defecto marca L-V
        form = RuleBulkForm(initial={"weekdays": [0,1,2,3,4], "trabaja": True})

    return render(request, "reloj/regla_form.html", {
        "form": form,
        "plantilla": plantilla,
        "bulk": True,   # bandera para que el template muestre checkboxes
    })


@login_required
def regla_edit(request, pk):
    """
    Edición individual de una regla existente (un solo día).
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): guardar = Plantilla – Editar; ver la regla = Plantilla – Ver
    _r = _reloj_exigir(request, 'plantilla', 'editar' if request.method == 'POST' else 'ver')
    if _r:
        return _r
    regla = get_object_or_404(ScheduleRule, pk=pk)
    if request.method == "POST":
        form = ScheduleRuleForm(request.POST, instance=regla)
        if form.is_valid():
            form.save()
            messages.success(request, "Regla actualizada.")
            return redirect("reloj_plantilla_edit", pk=regla.template.pk)
    else:
        form = ScheduleRuleForm(instance=regla)
    return render(request, "reloj/regla_form.html", {"form": form, "plantilla": regla.template, "bulk": False})


# ─────────────────────────────────────────────────────────────
# CRUD · Asignaciones (esto reemplaza “horarios por empleado”)
# Mantengo nombres horarios_list/add/edit para no romper tus URLs
# ─────────────────────────────────────────────────────────────

@login_required
@_reloj_ver_required('asignacion')
def horarios_list(request):
    """
    Lista de asignaciones de plantilla por empleado.
    (Sustituye a la antigua lista de 'EmployeeSchedule'). 
    """
    asignaciones = sorted(
        EmployeeScheduleAssignment.objects.select_related("template").order_by("-activo", "-fecha_inicio"),
        key=lambda a: (not a.activo, (a.nombre_empleado or '').rsplit(' ', 1)[-1].lower())
    )

    # Dropdown de empleados (ZKBioTime)
    empleados = get_empleados_zkbiotime()
    EMPLEADOS_CHOICES = [('', '--- Selecciona ---')] + [
        (str(e[0]), f"{e[0]} - {e[1]}") for e in empleados
    ]

    # Form para modal "crear"
    class _AsignacionCustomForm(EmployeeScheduleAssignmentForm):
        # 'nombre_empleado' lo llenamos desde la etiqueta del select
        emp_code = forms.ChoiceField(
            choices=EMPLEADOS_CHOICES,
            label="Empleado",
            widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_emp_dropdown'})
        )

    form = _AsignacionCustomForm()

    return render(request, 'reloj/horarios_list.html', {
        'asignaciones': asignaciones,
        'form':         form,
        'can_edit':     _reloj_can(request.user, 'asignacion', 'editar'),
        'can_delete':   _reloj_can(request.user, 'asignacion', 'eliminar'),
    })


@login_required
def horarios_add(request):
    """
    Alta de asignación de plantilla a empleado (modal o página completa).
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): solo login creaba asignaciones de horario → Asignación – Editar
    _r = _reloj_exigir(request, 'asignacion', 'editar')
    if _r:
        return _r
    empleados = get_empleados_zkbiotime()
    EMPLEADOS_CHOICES = [('', '--- Selecciona ---')] + [
        (str(e[0]), f"{e[0]} - {e[1]}") for e in empleados
    ]

    class _AsignacionCustomForm(EmployeeScheduleAssignmentForm):
        emp_code = forms.ChoiceField(
            choices=EMPLEADOS_CHOICES,
            label="Empleado",
            widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_emp_dropdown'})
        )

    if request.method == 'POST':
        form = _AsignacionCustomForm(request.POST)
        if form.is_valid():
            instance = form.save(commit=False)

            # Copia “nombre_empleado” desde la etiqueta del select
            emp_code_val = form.cleaned_data['emp_code']
            label = dict(form.fields['emp_code'].choices).get(emp_code_val, emp_code_val)
            instance.nombre_empleado = label.split(' - ', 1)[1].strip() if ' - ' in label else label

            instance.save()
            if _is_ajax(request):
                return JsonResponse({'success': True})
            messages.success(request, "Asignación creada.")
            return redirect('horarios_list')
        else:
            if _is_ajax(request):
                return JsonResponse({'success': False, 'errors': form.errors})
    else:
        form = _AsignacionCustomForm()

    return render(request, 'reloj/asignacion_form.html', {'form': form, 'modo': 'Agregar'})


@login_required
def horarios_edit(request, pk):
    """
    Edición de una asignación existente (modal o página completa).
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): guardar = Asignación – Editar; abrir el modal (la lista lo enlaza a quien ve) = Asignación – Ver
    _r = _reloj_exigir(request, 'asignacion', 'editar' if request.method == 'POST' else 'ver')
    if _r:
        return _r
    asignacion = get_object_or_404(EmployeeScheduleAssignment, pk=pk)

    empleados = get_empleados_zkbiotime()
    EMPLEADOS_CHOICES = [('', '--- Selecciona ---')] + [
        (str(e[0]), f"{e[0]} - {e[1]}") for e in empleados
    ]

    class _AsignacionCustomForm(EmployeeScheduleAssignmentForm):
        emp_code = forms.ChoiceField(
            choices=EMPLEADOS_CHOICES,
            label="Empleado",
            widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_emp_dropdown'})
        )

    if request.method == 'POST':
        form = _AsignacionCustomForm(request.POST, instance=asignacion)
        if form.is_valid():
            instance = form.save(commit=False)

            emp_code_val = form.cleaned_data['emp_code']
            label = dict(form.fields['emp_code'].choices).get(emp_code_val, emp_code_val)
            instance.nombre_empleado = label.split(' - ', 1)[1].strip() if ' - ' in label else label

            instance.save()
            if _is_ajax(request):
                return JsonResponse({'success': True})
            messages.success(request, "Asignación actualizada.")
            return redirect('horarios_list')
        else:
            if _is_ajax(request):
                return JsonResponse({'success': False, 'errors': form.errors})
    else:
        form = _AsignacionCustomForm(instance=asignacion)
        # Preselección del empleado actual
        form.fields['emp_code'].initial = str(asignacion.emp_code)

    # AJAX GET → retorna solo el contenido del modal (parcial)
    if _is_ajax(request):
        return render(request, 'reloj/_asignacion_edit_modal.html', {
            'form': form,
            'asignacion': asignacion,
        })

    return render(request, 'reloj/asignacion_form.html', {
        'form': form,
        'modo': 'Editar',
        'asignacion': asignacion,
    })


# ─────────────────────────────────────────────────────────────
# Test de conexión a SQL Server (útil para validar ODBC)
# ─────────────────────────────────────────────────────────────

@login_required
def test_sqlserver_connection(request):
    """
    Ejecuta una consulta mínima en ZKBioTime para validar la conexión.
    Muestra un mensaje en pantalla sobre el estado (OK / ERROR).
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): diagnóstico con datos de un empleado y el error crudo de conexión → solo superusuario
    if not request.user.is_superuser:
        raise PermissionDenied('Solo el superusuario.')
    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute("SELECT TOP 1 emp_code, first_name FROM dbo.personnel_employee")
            row = cursor.fetchone()
            msg = f"Conexión OK: {row}"
    except Exception as e:
        msg = f"ERROR de conexión: {e}"
    return render(request, 'reloj/test_sql.html', {'mensaje': msg})


# ─────────────────────────────────────────────────────────────
# Tiempo por hora (comparación real vs programado por PLANTILLA)
# ─────────────────────────────────────────────────────────────

def _fmt_mins(m: int) -> str:
    """Devuelve 'Xh Ym' o 'M min' para mostrar minutos bonitos."""
    m = int(m or 0)
    if m <= 0:
        return "0 min"
    h, mm = divmod(m, 60)
    return f"{h}h {mm}m" if h else f"{mm} min"




# ─────────────────────────────────────────────────────────────
# AUTORIZAR TIEMPO EXTRA (JSON)
# ─────────────────────────────────────────────────────────────

@staff_required
@require_POST
def overtime_authorize(request):
    """
    Autoriza/Rechaza minutos de tiempo extra.
    Espera JSON:
      { "emp_code":"0001", "fecha":"YYYY-MM-DD", "minutos": 30, "status":"APPR"|"REJC", "comentario": "opc" }
    Devuelve JSON: { success, msg }
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff (cualquier coordinador); ahora Tiempo Compensatorio – Editar. Sin pantalla que lo use hoy.
    if not _reloj_can(request.user, 'compensatorio', 'editar'):
        return _reloj_json_403()
    try:
        data = request.POST or {}
        # Soporta JSON en body
        if request.content_type.startswith("application/json"):
            import json
            data = json.loads(request.body.decode("utf-8"))
        emp_code = (data.get("emp_code") or "").strip()
        fecha = parse_date(data.get("fecha") or "")
        minutos = int(data.get("minutos") or 0)
        status = (data.get("status") or "APPR").upper()
        comentario = (data.get("comentario") or "").strip()

        if status not in ("APPR", "REJC"):
            return JsonResponse({"success": False, "msg": "Estado inválido."}, status=400)
        if not (emp_code and fecha is not None):
            return JsonResponse({"success": False, "msg": "Datos incompletos."}, status=400)
        if minutos < 0:
            minutos = 0

        ot, _ = OvertimeRequest.objects.get_or_create(emp_code=emp_code, fecha=fecha)
        ot.minutos_autorizados = minutos if status == "APPR" else 0
        ot.status = status
        ot.comentario = comentario
        ot.approved_by = request.user
        ot.approved_at = timezone.now()
        ot.save()
        return JsonResponse({"success": True, "msg": "Actualizado."})
    except Exception as e:
        print(f"[reloj.overtime_authorize] {e}")  # <--- hecho por claude code (seguridad 05-nov-2026): sin error crudo al cliente
        return JsonResponse({"success": False, "msg": "No se pudo guardar."}, status=500)


# <--- hecho por claude code (06-nov-2026, pedido del usuario): se quitó el enlace de Google Forms del compensatorio
# (compensatorio_google_hook y compensatorio_employees_list, públicos con token). Ya no se usaba: 0 registros.

# ─────────────────────────────────────────────────────────────
# CRUD · Feriados
# ─────────────────────────────────────────────────────────────

@staff_required
@_reloj_ver_required('feriado')
def feriados_list(request):
    from django.db.models import Count
    feriados = Feriado.objects.annotate(total_asignados=Count("asignaciones")).order_by("-fecha_inicio")
    return render(request, "reloj/feriados_list.html", {
        "feriados":   feriados,
        "can_edit":   _reloj_can(request.user, 'feriado', 'editar'),
        "can_delete": _reloj_can(request.user, 'feriado', 'eliminar'),
    })


@staff_required
def feriado_new(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff (cualquier coordinador) → Feriados – Editar (glorenzo, yzavala)
    _r = _reloj_exigir(request, 'feriado', 'editar')
    if _r:
        return _r
    if request.method == "POST":
        form = FeriadoForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.creado_por = request.user
            obj.save()
            messages.success(request, "Feriado creado.")
            return redirect("reloj_feriado_edit", pk=obj.pk)
    else:
        form = FeriadoForm()
    return render(request, "reloj/feriado_form.html", {"form": form, "modo": "Agregar"})


@staff_required
def feriado_edit(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): guardar = Feriados – Editar; ver = Feriados – Ver (antes bastaba is_staff)
    _r = _reloj_exigir(request, 'feriado', 'editar' if request.method == 'POST' else 'ver')
    if _r:
        return _r
    obj = get_object_or_404(Feriado, pk=pk)
    if request.method == "POST":
        form = FeriadoForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, "Feriado actualizado.")
            return redirect("reloj_feriado_edit", pk=obj.pk)
    else:
        form = FeriadoForm(instance=obj)
    asignados_codes = set(
        FeriadoAsignacion.objects.filter(feriado=obj).values_list("emp_code", flat=True)
    )
    try:
        empleados_opts = get_empleado_options()
    except Exception:
        empleados_opts = []
    # Marcar cuáles ya están asignados para los checkboxes
    empleados_check = [
        {"code": code, "label": label, "checked": code in asignados_codes}
        for code, label in empleados_opts
    ]
    return render(request, "reloj/feriado_form.html", {
        "form": form, "modo": "Editar", "obj": obj,
        "empleados_check": empleados_check,
        "total_asignados": len(asignados_codes),
    })


@staff_required
def feriado_delete(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Feriados – Eliminar
    _r = _reloj_exigir(request, 'feriado', 'eliminar')
    if _r:
        return _r
    obj = get_object_or_404(Feriado, pk=pk)
    if request.method == "POST":
        obj.delete()
        messages.success(request, "Feriado eliminado.")
        return redirect("reloj_feriados_list")
    return render(request, "reloj/confirm_delete.html", {"obj": obj, "titulo": "Eliminar feriado"})


@staff_required
@require_POST
def feriado_asignacion_bulk(request, pk):
    """Guarda la selección completa de checkboxes: agrega los nuevos, quita los desmarcados."""
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Feriados – Editar (JSON 403: lo llama fetch)
    if not _reloj_can(request.user, 'feriado', 'editar'):
        return _reloj_json_403()
    feriado = get_object_or_404(Feriado, pk=pk)
    selected = set(filter(None, (c.strip() for c in request.POST.getlist("emp_codes"))))
    existing = set(FeriadoAsignacion.objects.filter(feriado=feriado).values_list("emp_code", flat=True))

    to_add    = selected - existing
    to_remove = existing - selected

    # Quitar desmarcados
    FeriadoAsignacion.objects.filter(feriado=feriado, emp_code__in=to_remove).delete()

    # Obtener nombres de nuevos en una sola consulta
    nombres = {}
    if to_add:
        try:
            placeholders = ",".join(["%s"] * len(to_add))
            with connections["zkbio_sqlserver"].cursor() as c:
                c.execute(
                    f"SELECT CAST(emp_code AS VARCHAR(20)), first_name + ' ' + last_name "
                    f"FROM dbo.personnel_employee WHERE CAST(emp_code AS VARCHAR(20)) IN ({placeholders})",
                    list(to_add)
                )
                for code, nombre in c.fetchall():
                    nombres[(code or "").strip()] = (nombre or "").strip()
        except Exception:
            pass

    for emp_code in to_add:
        FeriadoAsignacion.objects.create(
            feriado=feriado,
            emp_code=emp_code,
            nombre_empleado=nombres.get(emp_code, ""),
            asignado_por=request.user,
        )

    return JsonResponse({
        "ok": True,
        "added": len(to_add),
        "removed": len(to_remove),
        "total": len(selected),
    })


# ─────────────────────────────────────────────────────────────
# CRUD · Sábados especiales
# ─────────────────────────────────────────────────────────────

@staff_required
@_reloj_ver_required('sabado')
def sabados_list(request):
    from django.db.models import Count
    qs = SabadoEspecial.objects.annotate(total_asignados=Count('asignaciones')).order_by("-fecha")
    paginator = Paginator(qs, 20)
    page = request.GET.get("page")
    sabados = paginator.get_page(page)
    return render(request, "reloj/sabados_list.html", {
        "sabados":    sabados,
        "can_edit":   _reloj_can(request.user, 'sabado', 'editar'),
        "can_delete": _reloj_can(request.user, 'sabado', 'eliminar'),
    })


@staff_required
def sabado_new(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Sábados – Editar
    _r = _reloj_exigir(request, 'sabado', 'editar')
    if _r:
        return _r
    if request.method == "POST":
        form = SabadoEspecialForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.creado_por = request.user
            obj.save()
            messages.success(request, "Sábado especial creado.")
            return redirect("reloj_sabados_list")
    else:
        form = SabadoEspecialForm()
    return render(request, "reloj/sabado_form.html", {"form": form, "modo": "Agregar"})


@staff_required
def sabado_edit(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): guardar = Sábados – Editar; ver = Sábados – Ver (antes bastaba is_staff)
    _r = _reloj_exigir(request, 'sabado', 'editar' if request.method == 'POST' else 'ver')
    if _r:
        return _r
    obj = get_object_or_404(SabadoEspecial, pk=pk)
    if request.method == "POST":
        form = SabadoEspecialForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, "Sábado especial actualizado.")
            return redirect("reloj_sabado_edit", pk=obj.pk)
    else:
        form = SabadoEspecialForm(instance=obj)
    asignados_codes = set(
        SabadoAsignacion.objects.filter(sabado=obj).values_list("emp_code", flat=True)
    )
    try:
        empleados_opts = get_empleado_options()
    except Exception:
        empleados_opts = []
    empleados_check = [
        {"code": code, "label": label, "checked": code in asignados_codes}
        for code, label in empleados_opts
    ]
    return render(request, "reloj/sabado_form.html", {
        "form": form, "modo": "Editar", "obj": obj,
        "empleados_check": empleados_check,
        "total_asignados": len(asignados_codes),
    })


@staff_required
def sabado_delete(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Sábados – Eliminar
    _r = _reloj_exigir(request, 'sabado', 'eliminar')
    if _r:
        return _r
    obj = get_object_or_404(SabadoEspecial, pk=pk)
    if request.method == "POST":
        obj.delete()
        messages.success(request, "Sábado especial eliminado.")
        return redirect("reloj_sabados_list")
    return render(request, "reloj/confirm_delete.html", {"obj": obj, "titulo": "Eliminar sábado especial"})


@staff_required
@require_POST
def sabado_asignacion_bulk(request, pk):
    """Guarda la selección completa de empleados para un sábado especial."""
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Sábados – Editar (JSON 403: lo llama fetch)
    if not _reloj_can(request.user, 'sabado', 'editar'):
        return _reloj_json_403()
    sabado = get_object_or_404(SabadoEspecial, pk=pk)
    selected = set(filter(None, (c.strip() for c in request.POST.getlist("emp_codes"))))
    existing = set(SabadoAsignacion.objects.filter(sabado=sabado).values_list("emp_code", flat=True))

    to_add    = selected - existing
    to_remove = existing - selected

    SabadoAsignacion.objects.filter(sabado=sabado, emp_code__in=to_remove).delete()

    nombres = {}
    if to_add:
        try:
            placeholders = ",".join(["%s"] * len(to_add))
            with connections["zkbio_sqlserver"].cursor() as c:
                c.execute(
                    f"SELECT CAST(emp_code AS VARCHAR(20)), first_name + ' ' + last_name "
                    f"FROM dbo.personnel_employee WHERE CAST(emp_code AS VARCHAR(20)) IN ({placeholders})",
                    list(to_add)
                )
                for code, nombre in c.fetchall():
                    nombres[(code or "").strip()] = (nombre or "").strip()
        except Exception:
            pass

    for emp_code in to_add:
        SabadoAsignacion.objects.create(
            sabado=sabado,
            emp_code=emp_code,
            nombre_empleado=nombres.get(emp_code, ""),
            asignado_por=request.user,
        )

    total = SabadoAsignacion.objects.filter(sabado=sabado).count()
    return JsonResponse({
        "ok": True,
        "added": len(to_add),
        "removed": len(to_remove),
        "total": total,
    })


# ─────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────
# Tiempo compensatorio · calculado desde ZKTeco (solo asistentes)
# ─────────────────────────────────────────────────────────────

_HORA_CORTE = time(15, 48)  # a partir de aquí se cuenta como compensatorio

# <--- hecho por claude code: reglas compensatorias con VIGENCIA POR FECHA.
# Cada empleado tiene tramos {desde: date, ...}. Se elige el tramo más reciente con desde <= fecha.
# Estándar asistentes: bloque mañana termina 07:00 (llegar antes cuenta igual) y bloque tarde desde 15:48.
_CAMBIO_HORARIO = date(2026, 8, 24)   # cambio de horario compensatorio (lunes)
_M_CORTE = 7 * 3600                   # 07:00 fin del bloque mañana
_T_CORTE = 15 * 3600 + 48 * 60        # 15:48 inicio del bloque tarde


def _esp(manana_max, tarde_max, desde):
    """Tramo especial mañana+tarde. La mañana empieza en (07:00 − manana_max) para dar ese máximo."""
    return {'desde': desde,
            'manana_inicio_seg': _M_CORTE - manana_max * 60,
            'manana_corte_seg':  _M_CORTE, 'manana_max_min': manana_max,
            'tarde_corte_seg':   _T_CORTE, 'tarde_max_min':  tarde_max}


_REGLAS_COMP = {
    '75': [  # Nancy Alvarado: 20+27 hasta 23/08; 20+22 desde 24/08
        _esp(20, 27, date(2000, 1, 1)),
        _esp(20, 22, _CAMBIO_HORARIO),
    ],
    '30': [  # Diego Caceres: simple (solo tarde, tope 47) hasta 23/08; 15+17 desde 24/08
        {'desde': date(2000, 1, 1), 'tope': 47},
        _esp(15, 17, _CAMBIO_HORARIO),
    ],
    '55': [  # Ana Zuniga: simple (solo tarde, tope 47) hasta 23/08; 20+47 desde 24/08
        {'desde': date(2000, 1, 1), 'tope': 47},
        _esp(20, 47, _CAMBIO_HORARIO),
    ],
    '79': [  # Gabriela Garcia: solo tarde, tope 42 hasta 23/08; tope 47 desde 24/08
        {'desde': date(2000, 1, 1), 'tope': 42},
        {'desde': _CAMBIO_HORARIO,  'tope': 47},
    ],
}


def _regla_vigente(ec, fecha=None):
    """Tramo de regla compensatoria vigente para el empleado en esa fecha (o el más reciente si fecha=None)."""
    tramos = _REGLAS_COMP.get(str(ec))
    if not tramos:
        return None
    if fecha is None:
        return tramos[-1]
    aplic = [t for t in tramos if t['desde'] <= fecha]
    return aplic[-1] if aplic else None

def _t_to_seg(t_val) -> int:
    """Convierte un valor time/timedelta a segundos desde medianoche."""
    if t_val is None:
        return 0
    if hasattr(t_val, 'seconds'):
        return t_val.seconds
    return t_val.hour * 3600 + t_val.minute * 60 + getattr(t_val, 'second', 0)

def _comp_min_dia(ec: str, primera_seg: int, ultima_seg: int, tope: int, fecha=None):
    """Retorna (total_comp_min, completo) para un empleado en un día, según la regla vigente ese día."""
    regla = _regla_vigente(ec, fecha)
    if regla and 'manana_max_min' in regla:
        # Bloque mañana + tarde. Si llegó antes del inicio, cuenta igual que el inicio.
        primera_min = (primera_seg // 60) * 60
        manana_start = max(primera_min, regla['manana_inicio_seg'])
        manana = max(0, min(regla['manana_corte_seg'] - manana_start, regla['manana_max_min'] * 60)) // 60
        tarde  = max(0, min(ultima_seg - regla['tarde_corte_seg'],    regla['tarde_max_min']  * 60)) // 60
        total  = manana + tarde
        completo = manana >= regla['manana_max_min'] and tarde >= regla['tarde_max_min']
        return total, completo
    else:
        # Solo tarde. El tope viene de la regla (con vigencia) o, si no hay, del parámetro.
        cap = regla['tope'] if (regla and 'tope' in regla) else tope
        diff = ultima_seg - (_HORA_CORTE.hour * 3600 + _HORA_CORTE.minute * 60)
        if diff <= 0:
            return 0, False
        total = min(diff // 60, cap)
        return total, total >= cap

@login_required
@_reloj_ver_required('compensatorio')
def compensatorio_list(request):
    hoy = date.today()
    _fi_def = hoy.replace(day=1).strftime("%Y-%m-%d")
    _ff_def = hoy.strftime("%Y-%m-%d")
    fecha_inicio_str = _safe_date(request.GET.get("fecha_inicio") or _fi_def, _fi_def)
    fecha_fin_str    = _safe_date(request.GET.get("fecha_fin")    or _ff_def, _ff_def)
    emp_code_f       = (request.GET.get("emp_code") or "").strip()

    # Empleados activos con "horario asistentes" o "horario instructores"
    asistentes_qs = (
        EmployeeScheduleAssignment.objects
        .filter(activo=True)
        .filter(models.Q(template__nombre__icontains="asistente") |
                models.Q(template__nombre__icontains="instructor"))
        .values_list("emp_code", "nombre_empleado")
    )
    emp_map = {code: nombre for code, nombre in asistentes_qs}  # {code: nombre}
    codigos = list(emp_map.keys())

    if emp_code_f:
        codigos = [c for c in codigos if c == emp_code_f]

    # Tope de minutos por empleado (desde CompensatorioCalculo)
    topes_emp = {
        obj.emp_code: obj.minutos_autorizados_dia
        for obj in CompensatorioCalculo.objects.filter(emp_code__in=codigos)
    }

    filas = []
    error = None

    if codigos:
        codigos_sql = _sql_codigos(codigos)  # <--- hecho por claude code (seguridad 05-nov-2026): solo códigos con formato válido en el SQL
        query = f"""
        DECLARE @fi DATE = '{fecha_inicio_str}';
        DECLARE @ff DATE = '{fecha_fin_str}';

        SELECT
            t.emp_code,
            CONVERT(DATE, t.punch_time)   AS fecha,
            STRING_AGG(
                CONVERT(VARCHAR(5), CAST(t.punch_time AS TIME), 108), ', ')
                WITHIN GROUP (ORDER BY t.punch_time) AS marcas,
            MIN(CAST(t.punch_time AS TIME)) AS primera_marca,
            MAX(CAST(t.punch_time AS TIME)) AS ultima_marca
        FROM dbo.iclock_transaction t
        WHERE t.punch_time >= @fi
          AND t.punch_time <  DATEADD(DAY, 1, @ff)
          AND t.emp_code IN ({codigos_sql})
        GROUP BY t.emp_code, CONVERT(DATE, t.punch_time)
        ORDER BY fecha DESC, t.emp_code;
        """
        try:
            with connections["zkbio_sqlserver"].cursor() as cursor:
                cursor.execute(query)
                for emp_code, fecha, marcas, primera, ultima in cursor.fetchall():
                    ec           = str(emp_code).strip()
                    primera_seg  = _t_to_seg(primera)
                    ultima_seg   = _t_to_seg(ultima)
                    tope_emp     = topes_emp.get(ec, 47)
                    total_comp_min, completo = _comp_min_dia(ec, primera_seg, ultima_seg, tope_emp, fecha)
                    tiene_comp   = total_comp_min > 0
                    horas_comp   = total_comp_min // 60
                    minutos_comp = total_comp_min % 60
                    ult_str = str(ultima)[:5] if hasattr(ultima, 'seconds') else ultima.strftime("%H:%M")
                    # Desglose mañana/tarde para empleados con horario especial (según la fecha)
                    regla_esp = _regla_vigente(ec, fecha)
                    if regla_esp and 'manana_max_min' in regla_esp:
                        primera_min    = (primera_seg // 60) * 60
                        man_inicio     = regla_esp.get('manana_inicio_seg', 0)
                        man_start      = max(primera_min, man_inicio)
                        manana_min = max(0, min(regla_esp['manana_corte_seg'] - man_start, regla_esp['manana_max_min'] * 60)) // 60
                        tarde_min  = max(0, min(ultima_seg - regla_esp['tarde_corte_seg'],  regla_esp['tarde_max_min']  * 60)) // 60
                        manana_max = regla_esp['manana_max_min']
                        tarde_max  = regla_esp['tarde_max_min']
                    else:
                        manana_min = None
                        tarde_min  = None
                        manana_max = None
                        tarde_max  = None
                    filas.append({
                        "emp_code":     emp_code,
                        "nombre":       emp_map.get(ec, ec),
                        "fecha":        fecha,
                        "marcas":       marcas or "",
                        "ultima_marca": ult_str,
                        "horas":        horas_comp,
                        "minutos":      minutos_comp,
                        "tiene_comp":   tiene_comp,
                        "completo":     completo,
                        "tope":         tope_emp,
                        "manana_min":   manana_min,
                        "tarde_min":    tarde_min,
                        "manana_max":   manana_max,
                        "tarde_max":    tarde_max,
                    })
        except Exception as exc:
            error = str(exc)

    # Totales para empleado individual
    total_min_emp = sum(
        f['horas'] * 60 + f['minutos']
        for f in filas if f['tiene_comp']
    )
    total_dias_emp = sum(1 for f in filas if f['tiene_comp'])

    # Extras por día registrados manualmente
    fi_date = date.fromisoformat(fecha_inicio_str)
    ff_date = date.fromisoformat(fecha_fin_str)
    extras_qs = TiempoExtraDia.objects.filter(
        fecha__gte=fi_date, fecha__lte=ff_date,
    )
    if emp_code_f:
        extras_qs = extras_qs.filter(emp_code=emp_code_f)
    extra_map = {(str(e.emp_code), str(e.fecha)): e for e in extras_qs}

    for f in filas:
        ec_str = str(f['emp_code'])
        fe_str = str(f['fecha'])
        ex = extra_map.get((ec_str, fe_str))
        f['extra_pk']           = ex.pk if ex else None
        f['extra_min']          = ex.minutos if ex else 0
        f['extra_razon']        = ex.razon if ex else ''
        f['extra_comentario']   = ex.comentario if ex else ''
        f['extra_autorizado_por'] = ex.autorizado_por if ex else ''

    # Suma el tiempo extra autorizado al total acumulado  <--- hecho por claude code
    total_extra_emp = sum(f['extra_min'] for f in filas)
    total_min_emp   = total_min_emp + total_extra_emp

    u = request.user
    can_edit_extra = _reloj_can(u, 'compensatorio', 'editar')

    ctx = {
        "filas":            filas,
        "emp_map":          emp_map,
        "fecha_inicio":     fecha_inicio_str,
        "fecha_fin":        fecha_fin_str,
        "emp_code_f":       emp_code_f,
        "error":            error,
        "hora_corte":       "15:48",
        "total_min_emp":    total_min_emp,
        "total_horas_emp":  total_min_emp // 60,
        "total_mins_emp":   total_min_emp % 60,
        "total_dias_emp":   total_dias_emp,
        "total_extra_emp":  total_extra_emp,
        "can_edit_extra":   can_edit_extra,
        "can_edit":         _reloj_can(u, 'compensatorio', 'editar'),
        "can_delete":       _reloj_can(u, 'compensatorio', 'eliminar'),
        "razones": list(RazonPermiso.objects.filter(activo=True).values_list('texto', flat=True)),
    }
    if _es_pdf(request):
        return _reporte_pdf(request, 'reloj/pdf/compensatorio_pdf.html', ctx, 'tiempo_compensatorio.pdf')
    return render(request, "reloj/compensatorio_list.html", ctx)


@login_required
@require_POST
def compensatorio_list_set_extra(request):
    """AJAX: guarda tiempo extra autorizado por día para un empleado."""
    u = request.user
    if not _reloj_can(u, 'compensatorio', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    try:
        body = json.loads(request.body or b'{}')
    except Exception:
        return JsonResponse({'ok': False, 'error': 'JSON inválido'}, status=400)

    emp_code       = (body.get('emp_code') or '').strip()
    fecha_str      = (body.get('fecha') or '').strip()
    minutos        = int(body.get('minutos') or 0)
    razon          = (body.get('razon') or '').strip()[:300]
    comentario     = (body.get('comentario') or '').strip()
    autorizado_por = (body.get('autorizado_por') or '').strip()[:200]

    if not emp_code or not fecha_str:
        return JsonResponse({'ok': False, 'error': 'Faltan datos'}, status=400)
    if minutos < 0:
        minutos = 0

    try:
        fecha = date.fromisoformat(fecha_str)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Fecha inválida'}, status=400)

    if razon:
        RazonPermiso.objects.get_or_create(texto=razon[:200], defaults={'activo': True})

    obj, _ = TiempoExtraDia.objects.get_or_create(
        emp_code=emp_code, fecha=fecha,
        defaults={'registrado_por': u}
    )
    obj.minutos        = minutos
    obj.razon          = razon
    obj.comentario     = comentario
    obj.autorizado_por = autorizado_por
    obj.registrado_por = u
    obj.save()

    return JsonResponse({
        'ok':            True,
        'pk':            obj.pk,
        'minutos':       minutos,
        'razon':         razon,
        'comentario':    comentario,
        'autorizado_por': autorizado_por,
    })


@staff_required
def compensatorio_authorize(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Tiempo Compensatorio – Editar (CRUD legado, sin enlaces hoy)
    _r = _reloj_exigir(request, 'compensatorio', 'editar')
    if _r:
        return _r
    obj = get_object_or_404(TiempoCompensatorio, pk=pk)
    if request.method == "POST":
        estado = request.POST.get("estado")
        minutos = int(request.POST.get("minutos_autorizados") or 0)
        comentario = (request.POST.get("comentario") or "").strip()
        obj.estado = estado
        obj.minutos_autorizados = minutos
        obj.comentario_autorizacion = comentario
        obj.autorizado_por = request.user
        obj.autorizado_en = timezone.now()
        obj.save()
        messages.success(request, "Tiempo compensatorio autorizado correctamente.")
        return redirect("reloj_compensatorio_list")
    return render(request, "reloj/compensatorio_authorize.html", {"obj": obj})



@login_required
def compensatorio_new(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): solo login creaba registros → Tiempo Compensatorio – Editar
    _r = _reloj_exigir(request, 'compensatorio', 'editar')
    if _r:
        return _r
    if request.method == "POST":
        form = TiempoCompensatorioForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.registrado_por = request.user
            obj.estado = "PEND"
            obj.save()
            messages.success(request, "Tiempo compensatorio registrado (pendiente).")
            return redirect("reloj_compensatorio_list")
    else:
        form = TiempoCompensatorioForm()
    return render(request, "reloj/compensatorio_form.html", {"form": form, "modo": "Agregar"})


@staff_required
def compensatorio_edit(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Tiempo Compensatorio – Editar
    _r = _reloj_exigir(request, 'compensatorio', 'editar')
    if _r:
        return _r
    obj = get_object_or_404(TiempoCompensatorio, pk=pk)
    if request.method == "POST":
        form = TiempoCompensatorioForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, "Registro actualizado.")
            return redirect("reloj_compensatorio_list")
    else:
        form = TiempoCompensatorioForm(instance=obj)
    return render(request, "reloj/compensatorio_form.html", {"form": form, "modo": "Editar", "obj": obj})


@staff_required
def compensatorio_delete(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Tiempo Compensatorio – Eliminar
    _r = _reloj_exigir(request, 'compensatorio', 'eliminar')
    if _r:
        return _r
    obj = get_object_or_404(TiempoCompensatorio, pk=pk)
    if request.method == "POST":
        obj.delete()
        messages.success(request, "Registro eliminado.")
        return redirect("reloj_compensatorio_list")
    return render(request, "reloj/confirm_delete.html", {"obj": obj, "titulo": "Eliminar registro de tiempo compensatorio"})


# ─────────────────────────────────────────────────────────────
# CRUD · Permisos
# ─────────────────────────────────────────────────────────────

# <--- hecho por claude code (seguridad 05-nov-2026): _puede_permiso_emp es el candado de Permisos de Empleados (ver con permisos_ver; escribir con Reporte – Editar/Eliminar)
def _puede_permiso_emp(user, accion='ver'):
    """Permisos de Empleados (PermisoEmpleado, legado).
    La matriz de Permisos Reloj solo tiene "Permisos – Ver"; para escribir se exige además el permiso del
    Reporte de Permisos (Editar / Eliminar), que es donde hoy se registran los permisos. Antes: ver/crear
    con solo login y aprobar/editar/eliminar con is_staff (cualquier coordinador)."""
    if not _reloj_can_ver(user, 'permisos'):
        return False
    if accion == 'ver':
        return True
    return _reloj_can(user, 'reporte', accion)


@login_required
@_reloj_ver_required('permisos')   # <--- hecho por claude code (seguridad 05-nov-2026): permisos_ver no se consultaba en ninguna vista
def permisos_list(request):
    qs = PermisoEmpleado.objects.all().order_by("-fecha_inicio", "emp_code")
    emp_code_f = (request.GET.get("emp_code") or "").strip()
    if emp_code_f:
        qs = qs.filter(emp_code__iexact=emp_code_f)
    paginator = Paginator(qs, 25)
    page = request.GET.get("page")
    items = paginator.get_page(page)
    return render(request, "reloj/permisos_list.html", {
        "items": items, "emp_code_f": emp_code_f,
        # <--- hecho por claude code (seguridad 05-nov-2026): los botones salían con is_staff; ahora con el mismo criterio que el servidor
        "can_edit": _puede_permiso_emp(request.user, 'editar'),
        "can_delete": _puede_permiso_emp(request.user, 'eliminar'),
    })


@login_required
def permiso_new(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): solo login creaba permisos → Permisos – Ver + Reporte – Editar
    if not _puede_permiso_emp(request.user, 'editar'):
        raise PermissionDenied('No tiene permiso para registrar permisos.')
    if request.method == "POST":
        form = PermisoEmpleadoForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.registrado_por = request.user
            obj.save()
            messages.success(request, "Permiso registrado (pendiente de aprobación).")
            return redirect("reloj_permisos_list")
    else:
        form = PermisoEmpleadoForm()
    return render(request, "reloj/permiso_form.html", {"form": form, "modo": "Agregar"})


@staff_required
def permiso_edit(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Permisos – Ver + Reporte – Editar
    if not _puede_permiso_emp(request.user, 'editar'):
        raise PermissionDenied('No tiene permiso para editar permisos.')
    obj = get_object_or_404(PermisoEmpleado, pk=pk)
    if request.method == "POST":
        form = PermisoEmpleadoForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, "Permiso actualizado.")
            return redirect("reloj_permisos_list")
    else:
        form = PermisoEmpleadoForm(instance=obj)
    return render(request, "reloj/permiso_form.html", {"form": form, "modo": "Editar", "obj": obj})


@staff_required
@require_POST
def permiso_approve(request, pk):
    """Aprobar/rechazar permiso rápido (AJAX o POST normal)."""
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Permisos – Ver + Reporte – Editar
    if not _puede_permiso_emp(request.user, 'editar'):
        if _is_ajax(request):
            return _reloj_json_403()
        raise PermissionDenied('No tiene permiso para aprobar permisos.')
    obj = get_object_or_404(PermisoEmpleado, pk=pk)
    action = (request.POST.get("action") or "").lower()
    comentario = (request.POST.get("comentario") or "").strip()
    if action not in ("aprobar", "rechazar"):
        return HttpResponseBadRequest("Acción inválida")
    obj.aprobado = (action == "aprobar")
    obj.autorizado_por = request.user
    if comentario:
        obj.comentario_autorizacion = comentario
    obj.save()
    if _is_ajax(request):
        return JsonResponse({"success": True, "aprobado": obj.aprobado})
    messages.success(request, "Permiso actualizado.")
    return redirect("reloj_permisos_list")


@staff_required
def permiso_delete(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff → Permisos – Ver + Reporte – Eliminar
    if not _puede_permiso_emp(request.user, 'eliminar'):
        raise PermissionDenied('No tiene permiso para eliminar permisos.')
    obj = get_object_or_404(PermisoEmpleado, pk=pk)
    if request.method == "POST":
        obj.delete()
        messages.success(request, "Permiso eliminado.")
        return redirect("reloj_permisos_list")
    return render(request, "reloj/confirm_delete.html", {"obj": obj, "titulo": "Eliminar permiso"})


# ─────────────────────────────────────────────────────────────
# Cálculo de tiempo compensatorio (fecha fin por empleado)
# ─────────────────────────────────────────────────────────────
import math as _math

MINUTOS_POR_DIA_COMP = 47
JORNADA_MIN = 528  # 8.8 horas


def _dias_hab_necesarios(total_min, min_dia):
    """Días hábiles para compensar total_min. min/día == 0 → sin acumulación
    diaria (solo tiempo extra) → 0 días. None/negativo → usa el default (47)."""
    if min_dia == 0 or total_min is None or total_min <= 0:
        return 0
    if min_dia is None or min_dia < 0:
        min_dia = MINUTOS_POR_DIA_COMP
    return _math.ceil(total_min / min_dia)


def _calcular_fecha_fin(fecha_inicio, dias_adeudados, feriados=None, minutos_dia=None):
    from datetime import timedelta
    feriados = feriados or set()
    minutos = float(dias_adeudados) * JORNADA_MIN
    if minutos_dia == 0:
        # sin acumulación diaria (solo tiempo extra) → sin fecha fin
        return None, int(minutos), 0
    if minutos_dia is None or minutos_dia < 0:
        minutos_dia = MINUTOS_POR_DIA_COMP
    dias_hab = _math.ceil(minutos / minutos_dia)
    fecha = fecha_inicio
    contados = 0
    while contados < dias_hab:
        fecha += timedelta(days=1)
        if fecha.weekday() < 5 and fecha not in feriados:
            contados += 1
    return fecha, int(minutos), dias_hab


def _fecha_fin_por_saldo(hoy, saldo_min, minutos_dia, feriados=None):
    """Fecha fin estimada según el Saldo deuda = Total − (Compensado + T. extra):
    minutos pendientes ÷ minutos/día → días hábiles contados desde hoy."""
    from datetime import timedelta as _td
    feriados = feriados or set()
    if saldo_min <= 0:
        return None  # ya completado
    if minutos_dia == 0:
        return None  # sin acumulación diaria (solo tiempo extra) → sin fecha fin
    md = minutos_dia if (minutos_dia and minutos_dia > 0) else MINUTOS_POR_DIA_COMP
    dias_hab = _math.ceil(saldo_min / md)
    fecha, contados = hoy, 0
    while contados < dias_hab:
        fecha += _td(days=1)
        if fecha.weekday() < 5 and fecha not in feriados:
            contados += 1
    return fecha


def _contar_dias_habiles_rango(desde, hasta, feriados=None):
    """Días hábiles lun–vie desde 'desde' (inclusive) hasta 'hasta' (exclusive)."""
    from datetime import timedelta
    feriados = feriados or set()
    count, d = 0, desde
    while d < hasta:
        if d.weekday() < 5 and d not in feriados:
            count += 1
        d += timedelta(days=1)
    return count


# Orden deseado por usuario (fragmento único del nombre en minúsculas)
_ESPECIALES_COMP = ['alvarado', 'caceres', 'banegas', 'zuniga', 'chavez',
                    'figueroa', 'liliana', 'zavala', 'espino', 'lorena',
                    'johannys', 'fellmann']
_ESPECIALES_ORDEN = _ESPECIALES_COMP

def _especial_rank(nombre):
    n = nombre.lower()
    for i, key in enumerate(_ESPECIALES_ORDEN):
        if key in n:
            return i
    return len(_ESPECIALES_ORDEN)

# ── Permiso compensatorio tomado (fuente: PermisoReporte tipo compensatorio) ──
# <--- hecho por claude code
_TIPOS_PERMISO_COMP = ('compensatorio_dias',)
_HORAS_POR_DIA_COMP = 8  # conversión días → horas cuando el permiso se registró en días
# <--- hecho por claude code: los minutos de más del receso solo cuentan como tiempo tomado a partir de junio 2026
_RECESO_TOMADO_DESDE = date(2026, 6, 1)


def _permiso_horas_val(horas, dias):
    """Horas efectivas de un permiso: usa `horas` si existe; si no, días × 8."""
    if horas:
        return float(horas)
    return round(float(dias or 0) * _HORAS_POR_DIA_COMP, 2)


# <--- hecho por claude code (pedido del usuario): para el personal ADMINISTRATIVO el
# "Tiempo tomado" NO se toma de los permisos manuales, sino de las entradas manuales
# "Días no laborables ANA" (modelo DiaNoLaborableANA) que el usuario registra a mano con las
# horas exactas de cada feriado de cierre (Semana Santa 21h, Trimestral 44h, Morazánico 17.6h,
# Cierre de Diciembre 70.4h, etc.), y SOLO las que ya pasaron (según su fecha).
# La regla aplica a TODO empleado del cálculo compensatorio que tenga días no laborables
# registrados (todos los de CompensatorioCalculo son administrativos; los instructores usan
# otro modelo). Si no tiene ninguno registrado, se conserva el cálculo anterior.
def _usa_dnl_como_tomado(dias):
    """True si el empleado usa los "Días no laborables ANA" como Tiempo tomado
    (tiene al menos una entrada registrada)."""
    return bool(dias)


def _dnl_tomado(dias, hoy=None):
    """(entries_pasadas, total_horas) de las entradas "Días no laborables ANA" (DiaNoLaborableANA)
    que YA ocurrieron (fecha <= hoy). Las de fecha futura NO se reflejan aún en Tiempo tomado.
    Una entrada sin fecha se cuenta (compatibilidad con registros viejos)."""
    hoy = hoy or date.today()
    pasadas = [d for d in dias if (d.fecha is None or d.fecha <= hoy)]
    total = round(sum(float(d.horas) for d in pasadas), 2)
    return pasadas, total


def _permiso_comp_horas(emp_codes, anio=None):
    """Σ horas de permiso compensatorio por emp_code. Si anio, filtra ese año.
    Convierte días → horas (×8) cuando el permiso se registró en días."""
    qs = PermisoReporte.objects.filter(emp_code__in=emp_codes, tipo__in=_TIPOS_PERMISO_COMP)
    if anio:
        qs = qs.filter(fecha__year=anio)
    out = {}
    for row in qs.values('emp_code', 'horas', 'dias'):
        ec = str(row['emp_code'])
        out[ec] = out.get(ec, 0) + _permiso_horas_val(row['horas'], row['dias'])
    return {k: round(v, 2) for k, v in out.items()}


def _permiso_comp_horas_por_mes(emp_codes, anio):
    """{emp_code: {mes: horas}} de permiso compensatorio en un año (días→horas ×8)."""
    qs = PermisoReporte.objects.filter(
        emp_code__in=emp_codes, tipo__in=_TIPOS_PERMISO_COMP, fecha__year=anio,
    ).values('emp_code', 'fecha', 'horas', 'dias')
    out = {}
    for row in qs:
        ec = str(row['emp_code'])
        mes = row['fecha'].month
        out.setdefault(ec, {})
        out[ec][mes] = out[ec].get(mes, 0.0) + _permiso_horas_val(row['horas'], row['dias'])
    return out


_MESES_CORTO = ['', 'Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun',
                'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']


def _compensado_real_map(emp_codes, fi, ff, tope=47, inicio_map=None):
    """Σ minutos compensatorios reales (marcas ZKBio) por emp_code en un rango.
    inicio_map: {emp_code: date} para contar solo desde la fecha de inicio de cada uno."""
    out = {}
    if not emp_codes:
        return out
    codigos_sql = _sql_codigos(emp_codes)  # <--- hecho por claude code (seguridad 05-nov-2026): emp_code de CompensatorioInstructor es texto libre
    try:
        with connections['zkbio_sqlserver'].cursor() as cur:
            cur.execute(f"""
                SELECT CAST(t.emp_code AS VARCHAR(20)),
                       CONVERT(DATE, t.punch_time),
                       MIN(CAST(t.punch_time AS TIME)),
                       MAX(CAST(t.punch_time AS TIME))
                FROM dbo.iclock_transaction t
                WHERE CONVERT(DATE, t.punch_time) BETWEEN '{fi}' AND '{ff}'
                  AND t.emp_code IN ({codigos_sql})
                GROUP BY t.emp_code, CONVERT(DATE, t.punch_time)
            """)
            for emp_code, _fecha, primera, ultima in cur.fetchall():
                ec = str(emp_code).strip()
                # Si hay fecha de inicio por empleado, ignorar marcas anteriores
                if inicio_map is not None:
                    ini = inicio_map.get(ec)
                    if ini and _fecha and _fecha < ini:
                        continue
                comp_min, _ = _comp_min_dia(ec, _t_to_seg(primera), _t_to_seg(ultima), tope, _fecha)
                if comp_min > 0:
                    out[ec] = out.get(ec, 0) + comp_min
    except Exception as ex:
        print(f"[WARN] _compensado_real_map: {ex}")
    return out


def _mensual_rows(anio):
    """Filas de la matriz mensual (tabs Horas Trabajadas / Horas Tomadas) para un año."""
    empleados = list(CompensatorioMensualEmpleado.objects.all())
    ecs = [str(e.emp_code) for e in empleados]
    valores = {
        (v.empleado_id, v.mes): v
        for v in CompensatorioMensualValor.objects.filter(empleado__in=empleados, anio=anio)
    }
    permiso_mes = _permiso_comp_horas_por_mes(ecs, anio)  # {emp: {mes: horas}}
    # Totales del detalle de comentarios (horas) por empleado/tipo
    from django.db.models import Sum as _Sum
    det_tot = {}
    for d in (CompensatorioMensualDetalle.objects.filter(empleado__in=empleados, anio=anio)
              .values('empleado_id', 'tipo').annotate(t=_Sum('horas'))):
        det_tot[(d['empleado_id'], d['tipo'])] = round(float(d['t'] or 0), 2)
    rows = []
    for e in empleados:
        trabajadas, tomadas, tomadas_permiso = [], [], []
        tot_trab = tot_tom = 0.0
        perm = permiso_mes.get(str(e.emp_code), {})
        for mes in range(1, 13):
            v = valores.get((e.pk, mes))
            t = float(v.horas_trabajadas) if v else 0.0
            perm_mes = round(perm.get(mes, 0.0), 2)
            # tomadas: override si existe, si no el permiso compensatorio del mes
            if v and v.horas_tomadas is not None:
                tm = float(v.horas_tomadas)
            else:
                tm = perm_mes
            trabajadas.append(round(t, 2))
            tomadas.append(round(tm, 2))
            tomadas_permiso.append(perm_mes)
            tot_trab += t
            tot_tom += tm
        rows.append({
            'emp': e,
            'meses': list(zip(range(1, 13), [round(x, 2) for x in trabajadas],
                              [round(x, 2) for x in tomadas], tomadas_permiso)),
            'trabajadas': trabajadas,
            'tomadas': tomadas,
            'total_trab': round(tot_trab, 2),
            'total_tom': round(tot_tom, 2),
            # Saldo del tab Horas Tomadas = trabajadas − tomadas (siempre se muestra)
            'total_saldo': round(tot_trab - tot_tom, 2),
            'comentario_trab': e.comentario_trab,
            'comentario_tom':  e.comentario_tom,
            'det_trab_total':  det_tot.get((e.pk, 'trab'), 0),
            'det_tom_total':   det_tot.get((e.pk, 'tom'), 0),
        })
    return rows


def _instructores_rows(anio, hoy, feriados=None):
    """Filas del tab Instructores (todo calculado menos tiempo extra autorizado)."""
    instructores = list(CompensatorioInstructor.objects.all())
    ecs = [str(i.emp_code) for i in instructores]
    # Cada instructor cuenta el compensado desde su fecha de inicio (o inicio de año)
    inicio_map = {str(i.emp_code): (i.fecha_inicio or date(anio, 1, 1)) for i in instructores}
    fi = min(inicio_map.values()) if inicio_map else date(anio, 1, 1)
    ff = min(hoy, date(anio, 12, 31))
    comp_map    = _compensado_real_map(ecs, fi, ff, tope=47, inicio_map=inicio_map)
    permiso_map = _permiso_comp_horas(ecs, anio)
    # Horario programado (rango de horas de la plantilla activa: "07:00 – 15:48")
    horario_map = {}
    for a in (EmployeeScheduleAssignment.objects.filter(emp_code__in=ecs, activo=True)
              .select_related('template').prefetch_related('template__reglas')):
        ec = str(a.emp_code)
        if ec in horario_map:
            continue
        regla = next((r for r in a.template.reglas.all() if r.trabaja and r.entrada_manana), None)
        if regla:
            ini = regla.entrada_manana.strftime('%H:%M')
            fin = regla.salida_tarde or regla.salida_manana
            horario_map[ec] = f"{ini} – {fin.strftime('%H:%M')}" if fin else ini
        else:
            horario_map[ec] = a.template.nombre
    # Totales de TE (minutos) y tomado manual (horas) por instructor
    from django.db.models import Sum as _SumI
    te_tot = {r['instructor_id']: int(r['t'] or 0)
              for r in CompensatorioInstructorTE.objects.values('instructor_id').annotate(t=_SumI('minutos'))}
    tom_tot = {r['instructor_id']: round(float(r['t'] or 0), 2)
               for r in CompensatorioInstructorTomado.objects.values('instructor_id').annotate(t=_SumI('horas'))}
    rows = []
    for i in instructores:
        ec = str(i.emp_code)
        comp_min  = comp_map.get(ec, 0)
        comp_hrs  = round(comp_min / 60, 2)
        te_min    = te_tot.get(i.pk, 0)
        te_hrs    = round(te_min / 60, 2)
        total_hrs = round(comp_hrs + te_hrs, 2)
        tomado_permiso = round(permiso_map.get(ec, 0), 2)
        tomado_hrs = round(tomado_permiso + tom_tot.get(i.pk, 0), 2)
        saldo_hrs = round(max(0.0, total_hrs - tomado_hrs), 2)
        rows.append({
            'i': i,
            'horario': horario_map.get(ec, '—'),
            'comp_hrs': comp_hrs,
            'te_min': te_min,
            'te_hrs': te_hrs,
            'total_hrs': total_hrs,
            'tomado_hrs': tomado_hrs,
            'tomado_permiso': tomado_permiso,
            'saldo_hrs': saldo_hrs,
            'fecha_inicio': i.fecha_inicio,
            'fecha_fin': i.fecha_fin,   # manual
        })
    return rows


def _receso_compute(desde, hasta):
    """Tiempo de receso (almuerzo) de los empleados con horario 07:00–15:48,
    en el rango [desde, hasta]. Marcas de receso = primer PAR dentro de la
    ventana de almuerzo (11:00–15:30); los ajustes manuales la reemplazan.
    Devuelve {'rows': [...], 'error': str|None}."""
    from datetime import time as _gt
    error = None
    # Plantillas con horario 07:00 → 15:48
    _tpl_ids = set(ScheduleRule.objects.filter(entrada_manana=_gt(7, 0)).filter(
        models.Q(salida_tarde=_gt(15, 48)) | models.Q(salida_manana=_gt(15, 48))
    ).values_list('template_id', flat=True))
    codes = set(EmployeeScheduleAssignment.objects.filter(
        activo=True, template_id__in=_tpl_ids).exclude(emp_code='9').values_list('emp_code', flat=True))
    # Excluir instructores (Matute, Giron, Rodríguez, Lagos…): tienen su propio control
    codes -= {str(c) for c in CompensatorioInstructor.objects.values_list('emp_code', flat=True)}
    nombres, marcas = {}, {}
    if codes:
        _in = _sql_codigos(sorted(codes))  # <--- hecho por claude code (seguridad 05-nov-2026)
        try:
            with connections['zkbio_sqlserver'].cursor() as cur:
                cur.execute(f"""
                    SELECT CAST(t.emp_code AS VARCHAR(20)),
                           (e.first_name + ' ' + e.last_name),
                           CONVERT(DATE, t.punch_time),
                           CONVERT(VARCHAR(5), CAST(t.punch_time AS TIME), 108)
                    FROM dbo.iclock_transaction t
                    INNER JOIN dbo.personnel_employee e ON e.emp_code = t.emp_code
                    WHERE CAST(t.emp_code AS VARCHAR(20)) IN ({_in})
                      AND CONVERT(DATE, t.punch_time) BETWEEN '{desde.isoformat()}' AND '{hasta.isoformat()}'
                    ORDER BY t.emp_code, t.punch_time
                """)
                for ec, nom, f, h in cur.fetchall():
                    ec = str(ec).strip()
                    nombres[ec] = nom.strip()
                    marcas.setdefault(ec, {}).setdefault(f, []).append(h)
        except Exception as e:
            error = str(e)

    def _rmin(h):
        hh, mm = map(int, h.split(':'))
        return hh * 60 + mm

    # <--- hecho por claude code: ventana de almuerzo 11:00–16:00. Se amplió (antes 15:30,
    # y aún antes 14:30) porque Julieth Flores almuerza tardísimo (regresa ~15:16–15:31) y
    # había que ajustarlo a mano. Se toman las 2 PRIMERAS marcas de la ventana, así que en
    # un día normal (con regreso de almuerzo) el par correcto gana aunque la salida del día
    # (~15:48) también caiga en la ventana. Riesgo residual: un empleado que marca salida a
    # almuerzo pero NO marca su regreso (solo 2 marcas: almuerzo-ida + salida-día) mostraría
    # un receso falso largo; ese caso igual sale en los tabs de "No marcó".
    _VENT_INI, _VENT_FIN = 11 * 60, 16 * 60
    # <--- hecho por claude code: un receso real de almuerzo no dura horas. Si el par
    # detectado supera este tope, el 2do mark es casi seguro la salida del día (el
    # empleado no marcó su regreso) → NO se parea, para no inventar un receso falso.
    _MAX_RECESO = 90  # minutos
    from .models import RecesoAjuste
    ajustes = {(a.emp_code, a.fecha): a for a in RecesoAjuste.objects.filter(
        fecha__gte=desde, fecha__lte=hasta)}

    rows = []
    for ec, nom in sorted(nombres.items(), key=lambda kv: kv[1]):
        dias_r, tot = [], 0
        for f in sorted(marcas.get(ec, {})):
            hs = marcas[ec][f]
            aj = ajustes.get((ec, f))
            manual = False
            if aj and aj.m2 and aj.m3:
                m2, m3 = aj.m2, aj.m3
                mins = max(0, _rmin(m3) - _rmin(m2))
                manual = True
            else:
                ventana = [h for h in hs if _VENT_INI <= _rmin(h) <= _VENT_FIN]
                if len(ventana) >= 2:
                    m2, m3 = ventana[0], ventana[1]
                    mins = max(0, _rmin(m3) - _rmin(m2))
                    # gap enorme = salida del día mal pareada → no contar como receso
                    if mins > _MAX_RECESO:
                        m3, mins = None, 0
                else:
                    m2 = ventana[0] if ventana else None
                    m3, mins = None, 0
            tot += mins
            extra = max(0, mins - 30) if m3 else 0   # minutos de más sobre los 30 permitidos
            dias_r.append({'fecha': f, 'm2': m2, 'm3': m3, 'minutos': mins,
                           'extra': extra, 'manual': manual, 'marcas': hs})
        if dias_r:
            extra_tot = sum(d['extra'] for d in dias_r)
            rows.append({
                'emp_code': ec, 'nombre': nom, 'dias': dias_r, 'ndias': len(dias_r),
                'total_min': tot, 'total_str': f"{tot // 60}h {tot % 60:02d}m",
                'extra_total': extra_tot,
            })
    return {'rows': rows, 'error': error}


# ══════════════════════════════════════════════════════════════════════════════
# <--- hecho por claude code: tabs "Compensatorio por vacaciones" y "Tiempo diario".
# Reparte los "días que debe compensar" (derivados de vacaciones + días no laborables ANA)
# sobre los días hábiles del periodo del año escolar (1-feb → 26-nov, configurable por año).
# ══════════════════════════════════════════════════════════════════════════════
_JORNADA_COMP_H = 8.8   # jornada real (horas/día) para convertir días → horas
# <--- hecho por claude code (11-nov-2026): pedido del usuario — las HORAS QUE DEBE COMPENSAR (tab 1 · Días a
# compensar, y de ahí la deuda de los tabs 2-3) se calculan a 8 h por día, no a 8.8.
_HORAS_DIA_DEUDA = 8.0
# <--- hecho por claude code (11-nov-2026): empleados cuyas HORAS TRABAJADAS (tab 2) se registran a mano
# (CompensatorioTrabajadasManual) en vez de salir de las marcas. Pedido del usuario: solo Santos Bentacourth.
_TRABAJADAS_MANUAL_EMP = {'8'}
# <--- hecho por claude code (16-sep-2026): botón "Pruebas" del Reloj — compensatorio DIARIO FIJO del
# horario asistente (7:00–15:48 → se queda hasta 16:35 = 47 min) que TODOS hacen para cubrir los 18
# días de cierre, en el periodo 1-feb → 30-nov; en MATRÍCULA (día siguiente al fin → 18-dic y
# 4-ene → 1-feb) todos salen a las 4:00 pm = 12 min/día. Probado antes en techcare-pruebas.
_MIN_COMP_DIA = 47
_MIN_MATRICULA_DIA = 12
_FIN_PERIODO_PRUEBAS = (11, 30)   # (mes, día) del fin del periodo de trabajo para el botón Pruebas


# <--- hecho por claude code (16-sep-2026): tramos de MATRÍCULA por año (todos salen a las 4:00 pm = 12 min).
# 2026: 30-nov → 18-dic (el 30-nov ya cuenta como matrícula, así que los 47 min corren hasta el 27-nov).
# 2027 "cambia la situación" (palabras del usuario): agregar aquí sus tramos cuando se definan;
# un año sin entrada = sin matrícula.
_MATRICULA_POR_ANIO = {
    2026: [((11, 30), (12, 18))],
}


def _matricula_tramos(anio, fin_periodo=None):
    return [(date(anio, *a), date(anio, *b)) for a, b in _MATRICULA_POR_ANIO.get(anio, [])]


def _permiso_dias_tomado(cc):
    """<--- hecho por claude code (16-sep-2026): horas de permiso compensatorio que salen de los
    3 DÍAS DE PERMISO del empleado: las entradas de PermisoReporte (compensatorio_dias) cuya fecha
    NO coincide con un feriado ANA registrado (las que coinciden, p. ej. 13/07 = 44 h trimestral,
    son feriado). Solo tiene sentido para quien tiene permisos extras. Devuelve (horas, fechas)."""
    # <--- hecho por claude code (11-nov-2026): un permiso en CUALQUIER fecha de cierre ANA es el cierre, no uno de los 3
    # días (con el año laboral, a Lidia se le quitó el Trimestral 13/07 y su permiso de 44 h contaba aquí).
    fechas_dnl = set(DiaNoLaborableANA.objects.exclude(fecha__isnull=True).values_list('fecha', flat=True))
    total, fechas = 0.0, []
    for p in PermisoReporte.objects.filter(emp_code=cc.emp_code, tipo='compensatorio_dias').order_by('fecha'):
        if p.fecha in fechas_dnl:
            continue
        total += float(_permiso_horas_val(p.horas, p.dias) or 0)
        fechas.append(p.fecha)
    return round(total, 2), fechas


def _fecha_termino_real(it, debe_h, receso_h, trab_manual, comp_dia, te_detail, perm_dia):
    """<--- hecho por claude code (20-nov-2026): día en que lo trabajado (compensado de las marcas + tiempo extra +
    permisos compensatorio, o el registro manual) llegó a lo que debe. El receso se descuenta completo al principio
    (no se sabe en qué día cae). None si el compensado se puso a mano (no hay fechas)."""
    r = it['r']; ec = str(r.emp_code)
    ev = {}
    def _add(f, h):
        if f is not None and h:
            ev[f] = ev.get(f, 0.0) + float(h)
    if trab_manual:
        for t in r.trabajadas_manual.all():
            _add(t.fecha, t.horas)
    else:
        if r.minutos_compensados_manual:          # compensado puesto a mano (>0): no tiene fechas
            return None
        if r.minutos_compensados_manual is None:  # override 0 = no cuentan las marcas
            for f, m in (comp_dia.get(ec) or {}).items():
                _add(f, m / 60.0)
        for te in te_detail.get(ec, []):
            _add(te.fecha, te.minutos / 60.0)
    for f, h in perm_dia.get(ec, []):
        _add(f, -h)   # <--- (04-dic-2026) el permiso compensatorio resta
    meta = debe_h + (0.0 if trab_manual else receso_h) - 0.005
    acum = 0.0
    for f in sorted(ev):
        acum += ev[f]
        if acum >= meta:
            return f
    return None


_MESES_CORTO = ['', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto',
                'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']


def _diario_trabajadas(it, debe_h, receso_h, trab_manual, marcas, perm_dia, termino):
    """<--- hecho por claude code (20-nov-2026, PRUEBAS): día por día lo que suma a «Horas trabajadas» (marcas del reloj,
    tiempo extra, permisos o registro manual) con el ACUMULADO. La meta es lo que debe + el receso de más (el receso se
    descuenta completo, no se sabe en qué día cae); `termino` = día en que el acumulado llegó a la meta."""
    r = it['r']; ec = str(r.emp_code)
    dias = {}
    def _d(f):
        return dias.setdefault(f, {'fecha': f, 'entrada': None, 'salida': None, 'comp_min': 0, 'te_min': 0,
                                   'perm_h': 0.0, 'manual_h': 0.0, 'razon': []})
    if trab_manual:
        for t in r.trabajadas_manual.all():
            x = _d(t.fecha); x['manual_h'] += float(t.horas)
            if getattr(t, 'razon', ''):
                x['razon'].append(t.razon)
    else:
        usa_marcas = r.minutos_compensados_manual is None
        for f, (e, sa, cm) in (marcas.get(ec) or {}).items():
            x = _d(f); x['entrada'], x['salida'] = e, sa
            x['comp_min'] = cm if usa_marcas else 0
        for t in it.get('tiempo_extra_detalle') or []:
            x = _d(t.fecha); x['te_min'] += t.minutos
            if t.razon:
                x['razon'].append(t.razon)
    for f, h in perm_dia.get(ec, []):
        x = _d(f); x['perm_h'] += h; x['razon'].append('Permiso compensatorio')
    meta = round(debe_h + (0.0 if trab_manual else receso_h), 2)
    acum = 0.0; filas = []
    for f in sorted(dias):
        x = dias[f]
        _h = x['comp_min'] / 60 + x['te_min'] / 60 - x['perm_h'] + x['manual_h']   # (04-dic-2026) el permiso resta
        x['dia_h'] = round(_h, 2)
        acum += _h   # sin redondear día a día (si no, el error se acumula)
        x['acum_h'] = round(acum, 2)
        x['falta_h'] = round(max(0.0, meta - acum), 2)
        x['es_fin'] = (termino is not None and f == termino)
        x['despues'] = (termino is not None and f > termino)
        x['razon'] = ' · '.join(x['razon'])
        x['dia_sem'] = 'LMMJVSD'[f.weekday()]
        filas.append(x)
    return {'filas': filas, 'meta_h': meta}


def _detalle_trabajadas(it, debe_h, total_h, receso_h, perm_h, trab_manual, perm_dias, comp_dia, perm_dia,
                        marcas=None, termino=None):
    """<--- hecho por claude code (20-nov-2026): desglose de «Horas trabajadas» para el tab de detalle. SOLO LECTURA:
    usa los mismos números que la columna (no recalcula nada distinto ni guarda)."""
    r = it['r']; ec = str(r.emp_code)
    meses = {}
    for f, m in (comp_dia.get(ec) or {}).items():
        k = (f.year, f.month)
        a = meses.setdefault(k, [0, 0]); a[0] += m; a[1] += 1
    comp_meses = [{'mes': f"{_MESES_CORTO[k[1]]} {k[0]}", 'h': round(v[0] / 60, 2), 'dias': v[1],
                   'prom': round(v[0] / v[1]) if v[1] else 0} for k, v in sorted(meses.items())]
    te = list(it.get('tiempo_extra_detalle') or [])
    manual = list(r.trabajadas_manual.all().order_by('fecha')) if trab_manual else []
    cuenta = round(min(total_h, debe_h), 2) if debe_h > 0 else round(total_h, 2)
    exceso = round(max(0.0, total_h - max(debe_h, 0.0)), 2)
    return {
        'manual': trab_manual, 'manual_list': manual,
        'manual_h': round(sum(float(t.horas) for t in manual), 2),
        # compensado = (Compensado + T. extra, el mismo redondeo de la columna) − T. extra → la fila suma exacto
        'comp_h': max(0.0, round(float(it.get('comp_mas_te_hrs') or 0) - sum(t.minutos for t in te) / 60, 2)),
        'comp_marcas_h': round(sum((comp_dia.get(ec) or {}).values()) / 60, 2),
        'comp_override': r.minutos_compensados_manual is not None,
        'comp_meses': comp_meses, 'comp_dias': sum(x['dias'] for x in comp_meses),
        'desde': r.fecha_inicio, 'tope': r.minutos_autorizados_dia,
        'te_list': te, 'te_h': round(sum(t.minutos for t in te) / 60, 2),
        'perm_list': [{'fecha': f, 'h': round(h, 2)} for f, h in sorted(perm_dia.get(ec, []))], 'perm_h': perm_h,
        'receso_h': 0.0 if trab_manual else receso_h,
        'total_h': round(total_h, 2), 'debe_h': round(debe_h, 2), 'cuenta_h': cuenta, 'exceso_h': exceso,
        'exceso_destino': '3 días' if perm_dias > 0 else 'de más',
        'diario': _diario_trabajadas(it, debe_h, receso_h, trab_manual, marcas or {}, perm_dia, termino),
    }


def _texto_fecha_fin(it):
    """<--- hecho por claude code (20-nov-2026, PRUEBAS): (estado, fecha) de la fecha fin, misma regla que «Termina el»."""
    if it.get('p_debe_h', 0) <= 0:
        return 'Sin deuda', None
    if it.get('p_pendiente_h') == 0:
        return 'Terminó', it.get('p_fecha_termino')
    if it.get('p_alcanza'):
        return ('Termina (en matrícula)' if it.get('p_en_matricula') else 'Termina'), it.get('p_fecha')
    return 'No alcanza · aprox.', it.get('p_fecha_aprox')


def _xlsx_detalle_trabajadas(registros_data, anio):
    """<--- hecho por claude code (20-nov-2026): Excel del tab «Detalle horas trabajadas»: resumen + compensado por
    mes + tiempo extra + permisos + registro manual. Mismos números que la pantalla."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    head_fill = PatternFill('solid', fgColor='1E40AF'); head_font = Font(bold=True, color='FFFFFF')
    tot_fill = PatternFill('solid', fgColor='DCFCE7'); fino = Side(style='thin', color='CBD5E1')
    borde = Border(left=fino, right=fino, top=fino, bottom=fino)

    def hoja(ws, titulo, cols, filas, anchos, num_cols=()):
        ws.append([titulo]); ws['A1'].font = Font(bold=True, size=13)
        ws.append([])
        ws.append(cols)
        for c in ws[3]:
            c.fill = head_fill; c.font = head_font; c.border = borde
            c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        for f in filas:
            ws.append(f)
            for i, c in enumerate(ws[ws.max_row], 1):
                c.border = borde
                if i in num_cols:
                    c.number_format = '0.00'
        for i, w in enumerate(anchos, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = 'A4'

    # <--- hecho por claude code (20-nov-2026): pedido del usuario — una hoja RESUMEN y luego UNA HOJA POR EMPLEADO
    res = []
    usados = set()
    ws = wb.active; ws.title = 'Resumen'
    detalles = []
    for it in registros_data:
        d = it.get('p_det'); r = it['r']
        if not d:
            continue
        nom, ec = r.nombre_empleado, str(r.emp_code)
        comp, te = (d['manual_h'], 0) if d['manual'] else (d['comp_h'], d['te_h'])
        dest = ('a los 3 días' if d['exceso_destino'] == '3 días' else 'de más') if d['exceso_h'] else ''
        fin_txt, fin_f = _texto_fecha_fin(it)
        res.append([nom, ec, 'Manual' if d['manual'] else ('Puesto a mano' if d['comp_override'] else 'Marcas'),
                    comp, te, d['perm_h'], d['receso_h'], d['total_h'], d['debe_h'], d['cuenta_h'], d['exceso_h'], dest,
                    fin_txt, fin_f])
        detalles.append((nom, ec, d, comp, te, dest, fin_txt, fin_f))
    hoja(ws, f'Detalle horas trabajadas {anio} — Total = Compensado + Tiempo extra − Permisos − Receso',
         ['Empleado', 'Código', 'Origen compensado', 'Compensado (h)', '+ Tiempo extra (h)', '− Permisos comp. (h)',
          '− Receso de más (h)', '= Total trabajado (h)', 'Debe (h)', 'Cuenta para la deuda (h)', 'Excedente (h)', 'Excedente va a', 'Fin', 'Fecha fin'],
         res, [26, 9, 16, 14, 14, 14, 14, 16, 11, 16, 13, 14, 20, 12], num_cols=(4, 5, 6, 7, 8, 9, 10, 11))
    for row in ws.iter_rows(min_row=4, min_col=8, max_col=8):
        for c in row:
            c.fill = tot_fill; c.font = Font(bold=True)

    sec_font = Font(bold=True, size=11, color='1E40AF')

    def tabla(w, fila, titulo, cols, filas, num_cols=(), total=None):
        w.cell(row=fila, column=1, value=titulo).font = sec_font
        fila += 1
        for i, v in enumerate(cols, 1):
            c = w.cell(row=fila, column=i, value=v)
            c.fill = head_fill; c.font = head_font; c.border = borde
            c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        fila += 1
        if not filas:
            w.cell(row=fila, column=1, value='Sin registros.').font = Font(italic=True, color='64748B')
            return fila + 2
        for f in filas:
            for i, v in enumerate(f, 1):
                c = w.cell(row=fila, column=i, value=v); c.border = borde
                if isinstance(v, date):
                    c.number_format = 'DD/MM/YYYY'
                elif i in num_cols:
                    c.number_format = '0.00'
            fila += 1
        if total:
            for i, v in total.items():
                c = w.cell(row=fila, column=i, value=v); c.font = Font(bold=True); c.fill = tot_fill; c.border = borde
                if isinstance(v, (int, float)):
                    c.number_format = '0.00'
            fila += 1
        return fila + 1

    for nom, ec, d, comp, te, dest, fin_txt, fin_f in detalles:
        base = ''.join(ch for ch in f'{nom}' if ch not in '[]:*?/\\')[:28].strip() or ec
        nombre = base; k = 2
        while nombre.lower() in usados:
            nombre = f'{base[:26]} {k}'; k += 1
        usados.add(nombre.lower())
        w = wb.create_sheet(nombre)
        w['A1'] = f'{nom} ({ec}) — Horas trabajadas {anio}'; w['A1'].font = Font(bold=True, size=13)
        w['A2'] = 'Total = Compensado + Tiempo extra − Permisos compensatorio − Receso de más'
        w['A2'].font = Font(italic=True, color='64748B')
        fila = tabla(w, 4, 'Resumen',
                     ['Concepto', 'Horas'],
                     [['Compensado (' + ('registro manual' if d['manual'] else 'puesto a mano' if d['comp_override'] else 'marcas del reloj') + ')', comp],
                      ['+ Tiempo extra autorizado', te], ['− Permisos compensatorio', d['perm_h']],
                      ['− Receso de más', -d['receso_h'] if d['receso_h'] else 0],
                      ['= Total trabajado', d['total_h']], ['Debe', d['debe_h']],
                      ['Cuenta para la deuda', d['cuenta_h']],
                      ['Excedente' + (f' ({dest})' if dest else ''), d['exceso_h']],
                      ['Fecha fin · ' + fin_txt, fin_f]], num_cols=(2,))
        if d['manual']:
            fila = tabla(w, fila, 'Horas trabajadas registradas a mano', ['Fecha', 'Horas', 'Razón'],
                         [[t.fecha, float(t.horas), getattr(t, 'razon', '') or ''] for t in d['manual_list']],
                         num_cols=(2,), total={1: 'Total', 2: d['manual_h']})
        else:
            fila = tabla(w, fila, f"Compensado por mes (marcas desde {d['desde']:%d/%m/%Y}, tope {d['tope']} min/día)",
                         ['Mes', 'Días con compensado', 'Prom. min/día', 'Horas'],
                         [[m['mes'], m['dias'], m['prom'], m['h']] for m in d['comp_meses']],
                         num_cols=(4,), total={1: 'Total marcas', 2: d['comp_dias'], 4: d['comp_marcas_h']})
            fila = tabla(w, fila, 'Tiempo extra autorizado', ['Fecha', 'Minutos', 'Horas', 'Razón', 'Comentario', 'Autorizó'],
                         [[t.fecha, t.minutos, round(t.minutos / 60, 2), t.razon or '', t.comentario or '', t.autorizado_por or '']
                          for t in d['te_list']], num_cols=(3,), total={1: 'Total', 3: d['te_h']} if d['te_list'] else None)
        fila = tabla(w, fila, 'Permisos compensatorio (sin los que caen en un cierre ANA)', ['Fecha', 'Horas'],
                     [[p['fecha'], p['h']] for p in d['perm_list']], num_cols=(2,),
                     total={1: 'Total', 2: d['perm_h']} if d['perm_list'] else None)
        dd = d.get('diario') or {'filas': [], 'meta_h': 0}
        if d['manual']:
            cols_d = ['Fecha', 'Día', 'Manual (h)', 'Permiso (h)', 'Del día (h)', 'Acumulado (h)', 'Falta (h)', 'Nota']
            filas_d = [[x['fecha'], x['dia_sem'], x['manual_h'], x['perm_h'], x['dia_h'], x['acum_h'], x['falta_h'],
                        ('COMPLETÓ AQUÍ · ' if x['es_fin'] else '') + x['razon']] for x in dd['filas']]
            nums = (3, 4, 5, 6, 7)
        else:
            cols_d = ['Fecha', 'Día', 'Entrada', 'Salida', 'Compensado (min)', 'T. extra (min)', 'Permiso (h)',
                      'Del día (h)', 'Acumulado (h)', 'Falta (h)', 'Nota']
            filas_d = [[x['fecha'], x['dia_sem'], x['entrada'].strftime('%H:%M') if x['entrada'] else '',
                        x['salida'].strftime('%H:%M') if x['salida'] and x['salida'] != x['entrada'] else '',
                        x['comp_min'], x['te_min'], x['perm_h'], x['dia_h'], x['acum_h'], x['falta_h'],
                        ('COMPLETÓ AQUÍ · ' if x['es_fin'] else '') + x['razon']] for x in dd['filas']]
            nums = (7, 8, 9, 10)
        ini_d = fila + 1
        fila = tabla(w, fila, f"Día por día (meta = {dd['meta_h']} h: lo que debe + receso de más)", cols_d, filas_d, num_cols=nums)
        for row in w.iter_rows(min_row=ini_d + 1, max_row=fila):
            nota = row[len(cols_d) - 1].value if len(row) >= len(cols_d) else None
            if isinstance(nota, str) and nota.startswith('COMPLETÓ AQUÍ'):
                for c in row[:len(cols_d)]:
                    c.fill = tot_fill; c.font = Font(bold=True)
        for col, ancho in zip('ABCDEFGHIJK', (44, 18, 14, 14, 16, 14, 12, 12, 14, 12, 40)):
            w.column_dimensions[col].width = ancho
    for w in wb.worksheets:
        for row in w.iter_rows(min_row=4):
            for c in row:
                if isinstance(c.value, date):
                    c.number_format = 'DD/MM/YYYY'
    resp = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = f'attachment; filename="detalle_horas_trabajadas_{anio}.xlsx"'
    from core.excel_seguro import neutralizar_formulas  # <--- hecho por claude code (11-dic-2026): textos '=' no son fórmulas
    neutralizar_formulas(wb)
    wb.save(resp)
    return resp


def _fecha_aprox_siguiente(anio, ff, faltan_min, feriados):
    """<--- hecho por claude code (20-nov-2026): fecha APROXIMADA para quien no alcanza en el periodo: sigue a
    47 min/día en días hábiles después de la matrícula (o del fin del periodo), saltando feriados y los cierres
    ANA registrados (p. ej. Cierre de Diciembre: desde su fecha, `dias` días hábiles)."""
    from datetime import timedelta as _td
    import math as _m
    if faltan_min <= 0:
        return None
    cierre = set()
    vistos = set()
    for f, dias in DiaNoLaborableANA.objects.exclude(fecha__isnull=True).values_list('fecha', 'dias'):
        n = int(_m.ceil(float(dias or 0)))
        if (f, n) in vistos or n <= 0:
            continue
        vistos.add((f, n))
        d, k = f, 0
        while k < n:
            if d.weekday() < 5:
                cierre.add(d); k += 1
            d += _td(days=1)
    tramos = _matricula_tramos(anio, ff)
    d = max([ff] + [b for _a, b in tramos]) + _td(days=1)
    necesarios = int(_m.ceil(faltan_min / _MIN_COMP_DIA))
    for _ in range(800):
        if d.weekday() < 5 and d not in feriados and d not in cierre:
            necesarios -= 1
            if necesarios <= 0:
                return d
        d += _td(days=1)
    return None


def _recorrer_compensatorio(inicio, ff, anio, feriados, min_necesarios):
    """Recorre los días hábiles desde `inicio` sumando 47 min/día hasta `ff` y luego 12 min/día
    en los tramos de matrícula, hasta cubrir `min_necesarios`. Devuelve fecha en que termina,
    si alcanza, si cae en matrícula, días de 47 min y el máximo compensable desde `inicio`."""
    from datetime import timedelta as _tdr
    import math as _m
    fecha, alcanza, en_mat, acum = None, min_necesarios <= 0, False, 0.0
    dias_hab = dias_mat = 0
    tramos = _matricula_tramos(anio, ff)
    if tramos and tramos[0][0] <= ff:          # la matrícula arranca dentro del periodo: los 47 min paran antes
        from datetime import timedelta as _tdc
        ff = tramos[0][0] - _tdc(days=1)
    d = inicio
    while d <= ff:
        if d.weekday() < 5 and d not in feriados:
            dias_hab += 1
            if not alcanza:
                acum += _MIN_COMP_DIA
                if acum >= min_necesarios:
                    fecha, alcanza = d, True
        d += _tdr(days=1)
    for m_fi, m_ff in tramos:
        d = max(m_fi, inicio)
        while d <= m_ff:
            if d.weekday() < 5 and d not in feriados:
                dias_mat += 1
                if not alcanza:
                    acum += _MIN_MATRICULA_DIA
                    if acum >= min_necesarios:
                        fecha, alcanza, en_mat = d, True, True
            d += _tdr(days=1)
    disponible = dias_hab * _MIN_COMP_DIA + dias_mat * _MIN_MATRICULA_DIA
    return {'fecha': fecha, 'alcanza': alcanza, 'en_matricula': en_mat,
            'dias_hab': dias_hab, 'dias_mat': dias_mat, 'disponible_min': disponible,
            'dias_47': int(_m.ceil(min_necesarios / _MIN_COMP_DIA)) if min_necesarios > 0 else 0,
            'faltan_h': round(max(0.0, min_necesarios - disponible) / 60, 2) if not alcanza else 0.0}


def _ensure_model_table(model):
    """Crea la tabla del modelo si aún no existe (respaldo idempotente)."""
    from django.db import connection
    try:
        if model._meta.db_table in connection.introspection.table_names():
            return
        with connection.schema_editor() as se:
            se.create_model(model)
    except Exception as _ex:
        print(f"[compensatorio] _ensure_model_table({model.__name__}): {_ex}")


# <--- hecho por claude code (16-nov-2026): Fase 1 · «Cálculo compensatorio 2026» = una hoja por empleado con el formato del Excel
_HOJA_EMPLEADOS = ['75', '30', '55', '79', '80', '83', '14', '56', '24', '3', '5', '6', '17', '8']   # orden de las pestañas del Excel
_HOJA_CAMPOS = ['fecha_ingreso', 'fecha_corte', 'deuda', 'saldo_ant', 'permiso_vac', 'saldo_act',
                'dias_necesita', 'dias_compensar', 'horas_compensar', 'horas_compensada',
                'disponible_extra', 'total_trabajado', 'saldo_final',
                'ex_hechas', 'ex_debe_tomar', 'ex_tomadas', 'ex_pendiente', 'ex_saldo', 'tiene_3dias',
                'cierre_corte', 'cierre_realizado', 'cierre_ss']   # <--- hecho por claude code (07-dic-2026): hoja «Cierre» (manuales; vacío = automático)
# <--- hecho por claude code (07-dic-2026): Excel «COMPENSATORIO ACTUALIZADO 2026»: día = 8.8 h y detalle 5 · 2 · 7.14 · 0 · 2.57 = 16.71 días
_HOJA_HORAS_DIA = 8.8
_HOJA_DETALLE_DEF = [('Semana trimestral', '5'), ('Semana morazánica', '2'), ('Cierre diciembre', '7.14'),
                     ('Enero año {sig}', '0'), ('Semana santa {sig}', '2.57')]


def _hoja_derecho_dias(ingreso, corte):
    """Fórmula 1 (usuario): años cumplidos entre ingreso y corte → 1=10, 2=12, 3=15, 4 o más=20 (menos de 1 año = 0)."""
    if not ingreso or not corte or corte < ingreso:
        return 0
    anios = corte.year - ingreso.year - ((corte.month, corte.day) < (ingreso.month, ingreso.day))
    if anios < 1:
        return 0
    return {1: 10, 2: 12, 3: 15}.get(anios, 20)


def _hoja_fecha(v):
    try:
        d = date.fromisoformat(str(v)[:10])
        return d if 2000 <= d.year <= 2100 else None
    except Exception:
        return None


def _tres_hoja(registros_data):
    """<--- hecho por claude code (16-nov-2026): por empleado, lo del tab 3 (horas hechas, que debe tomar = 3 días × 8, tomadas)."""
    out = {}
    for it in registros_data:
        r = it.get('r')
        if r is None:
            continue
        dias = float(it.get('p_permisos_dias') or 0)
        debe_tomar = float(it.get('p_permisos_h') or 0) if dias > 0 else 3 * _HORAS_DIA_DEUDA
        hechas = it.get('p_horas_hechas_h') if dias > 0 else max(0.0, float(it.get('p_trabajadas_total_h') or 0) - float(it.get('p_debe_h') or 0))
        out[str(r.emp_code)] = {'default': dias > 0, 'ex_hechas': round(float(hechas or 0), 2),
                                'ex_debe_tomar': round(debe_tomar, 2), 'ex_tomadas': round(float(it.get('p_perm_tomado_h') or 0), 2)}
    return out


def _hojas_compensatorio(anio, compensada=None, tres=None, total_det=None):
    """Lista de hojas (una por empleado, en el orden del Excel) con los valores guardados o los de arranque."""
    from .models import CompensatorioHoja
    nombres = {str(r.emp_code): r.nombre_empleado for r in CompensatorioCalculo.objects.all()}
    ingresos = {str(v.emp_code): v.fecha_inicio_labores for v in VacacionConfig.objects.all()}
    guardadas = {}
    try:
        guardadas = {h.emp_code: (h.datos or {}) for h in CompensatorioHoja.objects.filter(anio=anio)}
    except Exception as _ex:   # la tabla aún no existe en esta base
        print(f"[hoja compensatorio] {_ex}")
    codigos = [c for c in _HOJA_EMPLEADOS if c in nombres] + sorted(c for c in nombres if c not in _HOJA_EMPLEADOS)
    hojas = []
    for ec in codigos:
        d = dict(guardadas.get(ec, {}))
        ing = _hoja_fecha(d.get('fecha_ingreso')) or ingresos.get(ec)
        corte = _hoja_fecha(d.get('fecha_corte'))
        if not corte and ing:
            try:
                corte = ing.replace(year=anio)
            except ValueError:          # 29-feb
                corte = date(anio, 2, 28)
        detalle = d.get('detalle')
        if not isinstance(detalle, list) or not detalle:
            detalle = [{'concepto': c.format(sig=anio + 1), 'dias': dd, 'horas': f"{round(float(dd) * _HOJA_HORAS_DIA, 3):g}"} for c, dd in _HOJA_DETALLE_DEF]
        vals = {k: d.get(k, '') for k in _HOJA_CAMPOS}
        vals['fecha_ingreso'] = ing.isoformat() if ing else ''
        vals['fecha_corte'] = corte.isoformat() if corte else ''
        # <--- hecho por claude code (16-nov-2026): Horas compensada = «Horas trabajadas» del tab Control de deudas (Pruebas); con registro manual (Santos) = el total registrado
        if compensada and compensada.get(ec) is not None:
            vals['horas_compensada'] = f"{float(compensada[ec]):g}"
        # <--- hecho por claude code (16-nov-2026): Extra 3 días = datos del tab «3 · Control 3 días de permiso» (Pruebas);
        # casilla «tiene derecho» por empleado (sin elegir = activa si tiene permisos extras en el sistema)
        t3 = (tres or {}).get(ec, {})
        if vals.get('tiene_3dias') not in ('1', '0'):
            vals['tiene_3dias'] = '1' if t3.get('default') else '0'
        for _k in ('ex_hechas', 'ex_debe_tomar', 'ex_tomadas'):
            if t3.get(_k) is not None:
                vals[_k] = f"{float(t3[_k]):g}"
        sel = [i for i in (d.get('permiso_sel') or []) if isinstance(i, int)]
        # <--- hecho por claude code (07-dic-2026): hoja «Cierre»: corte por defecto 31-dic del año; derecho con ese corte
        c_corte = _hoja_fecha(d.get('cierre_corte')) or date(anio, 12, 31)
        vals['cierre_corte'] = c_corte.isoformat()
        hojas.append({'emp_code': ec, 'nombre': nombres.get(ec, ec), 'v': vals, 'permiso_sel': sel,
                      'ingreso': ing, 'corte': corte, 'cierre_corte': c_corte,
                      'derecho': _hoja_derecho_dias(ing, corte), 'detalle': detalle,
                      'cierre_derecho': _hoja_derecho_dias(ing, c_corte),
                      'cierre_total': (total_det or {}).get(ec)})
    return hojas


@login_required
@require_POST
def compensatorio_hoja_save(request):
    """Guarda una hoja completa (JSON {emp_code, anio, datos}). Solo quien edita el Cálculo Compensatorio."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso para editar.'}, status=403)
    try:
        body = json.loads(request.body or '{}')
        ec = str(body.get('emp_code', '')).strip()[:20]
        anio = int(body.get('anio'))
        datos_in = body.get('datos') or {}
        if not ec or not (2000 <= anio <= 2100) or not isinstance(datos_in, dict):
            raise ValueError
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Datos inválidos.'}, status=400)
    if not CompensatorioCalculo.objects.filter(emp_code=ec).exists():
        return JsonResponse({'ok': False, 'error': 'Empleado no encontrado.'}, status=404)
    datos = {}
    for k in _HOJA_CAMPOS:
        v = str(datos_in.get(k, '') or '').strip()[:40]
        if (k.startswith('fecha_') or k == 'cierre_corte') and v:
            f = _hoja_fecha(v)
            if not f:
                return JsonResponse({'ok': False, 'error': 'Fecha inválida (año 2000 en adelante).'}, status=400)
            v = f.isoformat()
        if k in ('cierre_realizado', 'cierre_ss') and v:   # <--- hecho por claude code (07-dic-2026): solo números (vacío = automático)
            try:
                v = f"{float(v.replace(',', '.')):g}"
            except ValueError:
                return JsonResponse({'ok': False, 'error': 'Escriba un número (o deje vacío para el valor automático).'}, status=400)
        datos[k] = v
    det = []
    for fila in (datos_in.get('detalle') or [])[:20]:
        if isinstance(fila, dict):
            det.append({'concepto': str(fila.get('concepto', '') or '').strip()[:60],
                        'dias': str(fila.get('dias', '') or '').strip()[:20],
                        'horas': str(fila.get('horas', '') or '').strip()[:20]})
    datos['detalle'] = det
    # <--- hecho por claude code (16-nov-2026): filas del detalle elegidas para «Permiso a cuenta a vacación»
    sel = []
    for i in (datos_in.get('permiso_sel') or [])[:20]:
        try:
            i = int(i)
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(det) and i not in sel:
            sel.append(i)
    datos['permiso_sel'] = sel
    from .models import CompensatorioHoja
    _ensure_model_table(CompensatorioHoja)
    try:
        CompensatorioHoja.objects.update_or_create(emp_code=ec, anio=anio, defaults={'datos': datos})
    except Exception as ex:
        return JsonResponse({'ok': False, 'error': f'No se pudo guardar: {ex}'}, status=500)
    return JsonResponse({'ok': True, 'derecho': _hoja_derecho_dias(_hoja_fecha(datos['fecha_ingreso']),
                                                                   _hoja_fecha(datos['fecha_corte']))})   # el JS recalcula también el del cierre


def _periodo_comp_anual(anio):
    """(fecha_inicio, fecha_fin) del periodo del año escolar. Default 1-feb → 26-nov."""
    default = (date(anio, 2, 1), date(anio, 11, 26))
    try:
        from .models import CompensatorioPeriodoAnual
        obj, _ = CompensatorioPeriodoAnual.objects.get_or_create(
            anio=anio, defaults={'fecha_inicio': default[0], 'fecha_fin': default[1]})
        return obj.fecha_inicio, obj.fecha_fin
    except Exception as _ex:
        print(f"[compensatorio] periodo anual fallback: {_ex}")
        return default


def _dias_de_feriado(desc, horas):
    """Días reales de un feriado ANA a partir de sus horas (respaldo si no hay campo `dias`)."""
    import unicodedata
    d = ''.join(c for c in unicodedata.normalize('NFD', (desc or '').strip().lower())
                if unicodedata.category(c) != 'Mn')
    h = float(horas or 0)
    if 'santa' in d:
        return round(h / 8.4, 2)
    if 'trimestral' in d or 'trismetral' in d:
        return round(h / 8, 2)
    return round(h / _JORNADA_COMP_H, 2)


def _dias_habiles_periodo(fi, ff, feriados):
    """Días hábiles (L-V, excluyendo feriados ANA) entre fi y ff (inclusive)."""
    from datetime import timedelta as _td
    if not fi or not ff or fi > ff:
        return 0
    n, d = 0, fi
    while d <= ff:
        if d.weekday() < 5 and d not in feriados:
            n += 1
        d += _td(days=1)
    return n


# <--- hecho por claude code (10-nov-2026): AÑO LABORAL (aniversario de ingreso → día antes del siguiente)
# en vez del año escolar. El derecho a días es el que corresponde al ARRANCAR ese año laboral y los cierres
# ANA (días no laborables) cuentan si su fecha cae dentro de él. Primero se probó con Nancy (75);
# desde el 10-nov-2026 aplica a TODOS los empleados (pedido del usuario).
_ANIO_LABORAL_TODOS = True
_ANIO_LABORAL_EMP = {'75'}   # se usa solo si _ANIO_LABORAL_TODOS es False


def _usa_anio_laboral(ec):
    return _ANIO_LABORAL_TODOS or ec in _ANIO_LABORAL_EMP


def _anio_laboral_de(ingreso, fecha):
    """(inicio, fin) del año laboral (aniversario → aniversario) que contiene `fecha`."""
    n = fecha.year - ingreso.year
    if (fecha.month, fecha.day) < (ingreso.month, ingreso.day):
        n -= 1
    return _anio_laboral(ingreso, ingreso.year + max(0, n))


def _anio_laboral(ingreso, anio):
    """(inicio, fin) del año laboral que arranca en el aniversario de `ingreso` dentro de `anio`."""
    from datetime import timedelta as _tda
    ini = _add_years(ingreso, anio - ingreso.year)
    fin = _add_years(ingreso, anio - ingreso.year + 1) - _tda(days=1)
    return ini, fin


def _compensatorio_rediseno_rows(anio, feriados, hoy):
    """Filas de los tabs "Compensatorio por vacaciones" / "Tiempo diario".
    · Saldo para gastar = Derecho a días − Vacación acumulada
    · Total días que necesita = Días que necesita (días no laborables ANA) + permisos (3 días)
    · Días que debe compensar = Total − Saldo
    · Tiempo diario = Días que debe compensar × 8.8 h ÷ días hábiles → min/día
    """
    from .models import VacacionConfig, CompensatorioVacacionManual
    fi, ff = _periodo_comp_anual(anio)
    dias_hab_full = _dias_habiles_periodo(fi, ff, feriados)

    calculos = list(CompensatorioCalculo.objects.all())
    vac_cfgs = {str(v.emp_code): v for v in VacacionConfig.objects.all()}
    try:
        acum_manual = {str(m.emp_code): float(m.acumulada)
                       for m in CompensatorioVacacionManual.objects.all()}
    except Exception:
        acum_manual = {}

    rows = []
    for cc in calculos:
        ec = str(cc.emp_code)
        vc = vac_cfgs.get(ec)
        ingreso = vc.fecha_inicio_labores if vc else None
        es_doc  = bool(vc and vc.es_docente)
        dias_fijos = vc.dias_fijos if vc else None
        derecho = _dias_vacacion(es_doc, ingreso, hoy, dias_fijos=dias_fijos) if ingreso else 0
        al_tramos = None   # año laboral (prueba): tramos por año laboral de los cierres de `anio`
        if ingreso and _usa_anio_laboral(ec):
            # <--- hecho por claude code (11-nov-2026): bug — el saldo se calculaba con el derecho del año laboral
            # de HOY y la columna mostraba el del año elegido (Ana 2027: derecho 20, saldo 15). Ahora ambos usan el
            # año laboral que arranca en `anio`.
            derecho = _dias_vacacion(es_doc, ingreso, _anio_laboral(ingreso, max(anio, ingreso.year))[0],
                                     dias_fijos=dias_fijos)
        # días usados (vacaciones) del año, para la acumulada calculada
        from django.db.models import Sum as _Sum
        usados = float(PermisoReporte.objects.filter(
            tipo='vacaciones_dias', emp_code=ec,
            fecha__gte=date(anio, 2, 1), fecha__lte=date(anio, 11, 30),
        ).aggregate(t=_Sum('dias'))['t'] or 0) + float(vc.dias_usados_manual or 0 if vc else 0)
        # Vacación acumulada: del módulo o el override manual
        _prop, acum_bruto = _vac_accrual(es_doc, ingreso, hoy, dias_fijos, derecho)
        acumulada = round(acum_bruto - usados, 3)
        acumulada_es_manual = ec in acum_manual
        if acumulada_es_manual:
            acumulada = round(acum_manual[ec], 3)
        # Saldo para gastar = Derecho − Acumulada
        saldo = round(float(derecho) - acumulada, 3)   # <--- hecho por claude code (11-nov-2026): regla del usuario: sin redondear a 2 (2.875, no 2.88)
        # Periodo efectivo del empleado y días hábiles
        emp_fi = ingreso if (ingreso and ingreso > fi) else fi
        dias_hab = _dias_habiles_periodo(emp_fi, ff, feriados)
        # Días que necesita = suma de los días no laborables ANA (usa el campo `dias`, o los deriva)
        def _dd(x):
            # <--- hecho por claude code (11-nov-2026): regla del usuario — días del cierre = HORAS ÷ 8 (no el campo `dias`)
            return float(x.horas or 0) / _HORAS_DIA_DEUDA
        _dnl = list(cc.dias_no_laborables.all())
        if ingreso and _usa_anio_laboral(ec):
            # <--- hecho por claude code (10-nov-2026): regla del usuario — los días que necesita son los
            # cierres ANA del AÑO LABORAL que arranca en `anio` (desde el aniversario hasta el día antes del
            # siguiente). Nancy 2026 = 17/04/26–16/04/27 = Trimestral + Morazánico + Diciembre + Semana Santa 2027.
            t_ini, t_fin = _anio_laboral(ingreso, max(anio, ingreso.year))
            _en = [x for x in _dnl if x.fecha is None or t_ini <= x.fecha <= t_fin]
            al_tramos = {'ini': t_ini, 'fin': t_fin, 'n': len(_en)}
            dias_necesita = round(sum(_dd(x) for x in _en), 3)
        else:
            dias_necesita = round(sum(_dd(x) for x in _dnl), 3)
        permisos_dias = round(float(cc.permisos_extras_horas or 0) / _JORNADA_COMP_H, 2)
        total_necesita = round(dias_necesita + permisos_dias, 2)
        # Días que debe compensar = Total − Saldo
        debe_compensar = round(total_necesita - float(saldo), 2)
        if al_tramos is not None and not al_tramos['n']:
            debe_compensar = 0.0   # año laboral sin cierres registrados: no hay deuda (antes salía −saldo)
        horas_totales = round(debe_compensar * _HORAS_DIA_DEUDA, 2)
        if dias_hab > 0 and debe_compensar > 0:
            min_diario = round(debe_compensar * _JORNADA_COMP_H * 60 / dias_hab, 1)
        else:
            min_diario = 0.0
        h_di = int(min_diario // 60)
        m_di = int(round(min_diario - h_di * 60))
        rows.append({
            'pk': cc.pk, 'emp_code': ec, 'nombre': cc.nombre_empleado,
            'ingreso': ingreso, 'derecho': derecho, 'acumulada': acumulada,
            'al_tramos': al_tramos,
            'acumulada_es_manual': acumulada_es_manual, 'saldo': saldo,
            'dias_necesita': dias_necesita, 'permisos_dias': permisos_dias,
            'total_necesita': total_necesita, 'debe_compensar': debe_compensar,
            'dias_hab': dias_hab, 'horas_totales': horas_totales,
            'min_diario': min_diario,
            'hhmm_diario': f"{h_di}h {m_di:02d}m" if min_diario > 0 else "—",
        })
    rows.sort(key=lambda x: (_especial_rank(x['nombre']), x['nombre'].lower()))
    return rows, fi, ff, dias_hab_full


@login_required
def compensatorio_calculo_list(request, modo_pruebas=False):
    # <--- hecho por claude code (16-sep-2026): modo_pruebas=True → botón "Pruebas" del Reloj
    # (mismos datos, permiso propio `pruebas_comp`, plantilla aparte de solo lectura).
    # <--- hecho por claude code (seguridad 05-nov-2026): quien no es del Reloj → 403 (no 302 al dashboard)
    if not _reloj_acceso(request.user):
        raise PermissionDenied('No tiene acceso al Reloj.')
    if modo_pruebas and not _reloj_can_ver(request.user, 'pruebas_comp'):
        messages.error(request, 'No tiene permiso para ver Pruebas del compensatorio.')
        return redirect('reloj_dashboard')
    # Requiere permiso de visualización del Control Compensatorio
    if not modo_pruebas and not _reloj_can_ver(request.user, 'calculo_comp'):
        messages.error(request, 'No tiene permiso para ver el Control Compensatorio.')
        return redirect('reloj_dashboard')
    from datetime import timedelta as _td
    hoy = date.today()
    _CORTE_SEG = _HORA_CORTE.hour * 3600 + _HORA_CORTE.minute * 60

    # Construir set de feriados
    feriados = set()
    for f in Feriado.objects.all():
        d = f.fecha_inicio
        while d <= f.fecha_fin:
            feriados.add(d)
            d += _td(days=1)

    todos_registros = list(CompensatorioCalculo.objects.all())

    # ── Consultar marcas reales del ZKBio para todos los empleados ──────────
    # Obtiene la última marca de cada empleado/día desde la fecha_inicio más
    # antigua hasta hoy, y suma los minutos reales de compensatorio.
    real_comp_map = {}  # {emp_code: total_min_real}
    real_comp_dia = {}  # <--- hecho por claude code (20-nov-2026): {emp_code: {fecha: min}} para saber QUÉ DÍA completó
    real_marcas_dia = {}  # <--- hecho por claude code (20-nov-2026, PRUEBAS): {emp_code: {fecha: (entrada, salida, comp_min)}} para el detalle por día
    if todos_registros:
        fechas_inicio_map = {str(r.emp_code): r.fecha_inicio for r in todos_registros}
        topes_map         = {str(r.emp_code): r.minutos_autorizados_dia for r in todos_registros}
        min_fecha         = min(fechas_inicio_map.values())
        codigos_sql       = _sql_codigos(fechas_inicio_map.keys())  # <--- hecho por claude code (seguridad 05-nov-2026): CompensatorioCalculo.emp_code no se valida contra la lista
        try:
            with connections['zkbio_sqlserver'].cursor() as cur:
                cur.execute(f"""
                    SELECT
                        CAST(t.emp_code AS VARCHAR(20)) AS emp_code,
                        CONVERT(DATE, t.punch_time)     AS fecha,
                        MIN(CAST(t.punch_time AS TIME)) AS primera,
                        MAX(CAST(t.punch_time AS TIME)) AS ultima
                    FROM dbo.iclock_transaction t
                    WHERE CONVERT(DATE, t.punch_time) BETWEEN '{min_fecha}' AND '{hoy}'
                      AND t.emp_code IN ({codigos_sql})
                    GROUP BY t.emp_code, CONVERT(DATE, t.punch_time)
                """)
                for emp_code, fecha, primera, ultima in cur.fetchall():
                    ec = str(emp_code).strip()
                    fi = fechas_inicio_map.get(ec)
                    if fi and fecha < fi:
                        continue
                    comp_min, _ = _comp_min_dia(ec, _t_to_seg(primera), _t_to_seg(ultima), topes_map.get(ec, 47), fecha)
                    real_marcas_dia.setdefault(ec, {})[fecha] = (primera, ultima, comp_min)
                    if comp_min > 0:
                        real_comp_map[ec] = real_comp_map.get(ec, 0) + comp_min
                        _dd = real_comp_dia.setdefault(ec, {}); _dd[fecha] = _dd.get(fecha, 0) + comp_min
        except Exception as _ex:
            print(f"[WARN] compensatorio_calculo real_comp_map: {_ex}")

    # ── Días no laborables ANA por calculo ──────────────────────────────────
    ids_calculos = [r.pk for r in todos_registros]
    dias_no_lab_qs = DiaNoLaborableANA.objects.filter(calculo_id__in=ids_calculos)
    dias_no_lab_map = {}  # {calculo_pk: [dia, ...]}
    for d in dias_no_lab_qs:
        dias_no_lab_map.setdefault(d.calculo_id, []).append(d)

    # ── Tiempos extra por empleado (TiempoExtraDia) ──────────────────────────
    # <--- hecho por claude code: suma todos los TiempoExtraDia por emp_code
    emp_codes_list = [str(r.emp_code) for r in todos_registros]
    te_sum_map    = {}   # {emp_code: total_minutos}
    te_detail_map = {}   # {emp_code: [lista TiempoExtraDia]}
    if emp_codes_list:
        for te in TiempoExtraDia.objects.filter(
            emp_code__in=emp_codes_list
        ).order_by('fecha'):
            ec_s = str(te.emp_code)
            te_detail_map.setdefault(ec_s, []).append(te)
            te_sum_map[ec_s] = te_sum_map.get(ec_s, 0) + te.minutos

    # ── Permiso compensatorio tomado (todas las fechas) por empleado ──────────
    permiso_comp_map = _permiso_comp_horas(emp_codes_list)  # {emp: horas}
    # Tiempo tomado manual (suma de entradas) por cálculo
    from django.db.models import Sum as _SumTM
    manual_tomado_map = {
        row['calculo_id']: round(float(row['t'] or 0), 2)
        for row in CompensatorioTomadoManual.objects.values('calculo_id').annotate(t=_SumTM('horas'))
    }

    # ── Receso: minutos de más (sobre los 30) se descuentan como Tiempo Tomado ──
    # <--- hecho por claude code: solo se cuentan a partir de _RECESO_TOMADO_DESDE (junio 2026)
    receso_extra_map = {}  # {emp_code: horas de más en receso}
    if todos_registros:
        _desde = max(min(r.fecha_inicio for r in todos_registros), _RECESO_TOMADO_DESDE)
        if _desde <= hoy:
            try:
                _rec = _receso_compute(_desde, hoy)
                receso_extra_map = {str(row['emp_code']): row['extra_total'] / 60.0
                                    for row in _rec.get('rows', [])}
            except Exception as _ex:
                print('[compensatorio] receso extra:', _ex)

    # ── Construir registros_data ─────────────────────────────────────────────
    def _min_to_h(m): return round(m / 60, 1)

    registros_data = []
    for r in todos_registros:
        ec           = str(r.emp_code)
        dias_trans   = _contar_dias_habiles_rango(r.fecha_inicio, hoy, feriados)

        # Compensado real desde marcas ZKBio (o override manual si existe)
        real_min = real_comp_map.get(ec, 0)
        minutos_compensados = r.minutos_compensados_manual if r.minutos_compensados_manual is not None else real_min

        # ── Total = Horas adeudadas (directo) + Permisos extras ──
        dias_nl        = dias_no_lab_map.get(r.pk, [])
        hrs_no_lab     = round(sum(d.total_horas for d in dias_nl), 2)   # total registrado (todas)
        # <--- hecho por claude code: para el Tiempo tomado solo cuentan las que YA pasaron
        hrs_no_lab_tomado = _dnl_tomado(dias_nl, hoy)[1]

        factor         = round(float(r.factor_horas_dia or 8.8), 1)  # solo fallback
        # Horas adeudadas: valor directo si existe; si no, días × 8 (compatibilidad)
        if r.horas_adeudadas_manual is not None:
            horas_adeudadas = round(float(r.horas_adeudadas_manual), 2)
        else:
            horas_adeudadas = round(float(r.dias_adeudados) * factor, 2)
        permisos_extras = round(float(r.permisos_extras_horas or 0), 2)
        # <--- hecho por claude code (30-sep-2026): regla del usuario — los 3 días de permiso NO entran al Total a
        # compensar de "Control adeudados" / "Adeudados 2"; viven SOLO en el tab "4 · Con 3 días de permiso".
        total_hrs      = round(horas_adeudadas, 2)
        total_min      = round(total_hrs * 60)

        # min/día == 0 → sin acumulación diaria (solo tiempo extra) → 0 días hábiles
        dias_hab_calc = _dias_hab_necesarios(total_min, r.minutos_autorizados_dia)

        # Tiempo extra autorizado (suma de TiempoExtraDia del empleado) — informativo
        tiempo_extra_min = te_sum_map.get(ec, 0)

        # <--- hecho por claude code (pedido del usuario): Tiempo tomado = permiso compensatorio
        # + tomado manual + receso, en TODOS los casos (se revirtió el tomado por días no
        # laborables ANA; esos días ahora son solo "Días que necesita" en el tab por vacaciones).
        tomado_hrs = round(permiso_comp_map.get(ec, 0) + manual_tomado_map.get(r.pk, 0)
                           + receso_extra_map.get(ec, 0), 2)
        tomado_min = round(tomado_hrs * 60)

        # Neto = Compensado + Tiempo extra ; Saldo restante = Neto − Tiempo tomado
        comp_mas_te_min = minutos_compensados + tiempo_extra_min
        neto_min        = comp_mas_te_min
        saldo_min       = max(0, neto_min - tomado_min)
        es_especial = any(k in r.nombre_empleado.lower() for k in _ESPECIALES_COMP)

        # <--- hecho por claude code: días reales = suma del campo `dias` de cada entrada
        # (cada feriado tiene su propio conteo, NO se deriva de las horas). Si alguna entrada
        # no tiene `dias` capturado, se estima con horas/8.8 como respaldo.
        dias_no_lab_display  = round(sum(
            (float(d.dias) if d.dias is not None else round(float(d.horas) / 8.8, 2))
            for d in dias_nl), 2) if dias_nl else 0
        permisos_extras_dias = round(permisos_extras / factor, 2) if factor else 0


        registros_data.append({
            'r':                r,
            'saldo':            saldo_min,
            'dias_transcurridos': dias_trans,
            'minutos_compensados': minutos_compensados,
            'es_especial':      es_especial,
            'compensado_es_manual': r.minutos_compensados_manual is not None,
            'es_manual':            r.minutos_autorizados_dia == 0,  # min/día 0 → empleado manual (solo tiempo extra)
            # días no lab ANA (referencia)
            'hrs_no_lab':            hrs_no_lab,
            'dias_no_lab_display':   dias_no_lab_display,
            # cálculo principal
            'factor':           factor,
            'horas_adeudadas':  horas_adeudadas,
            'permisos_extras':  permisos_extras,
            'permisos_extras_dias': permisos_extras_dias,
            'total_hrs':        total_hrs,
            'total_min':        total_min,
            'dias_hab_calc':    dias_hab_calc,
            # tiempo extra autorizado (múltiples entradas)
            'tiempo_extra_min':     tiempo_extra_min,
            'tiempo_extra_hrs':     _min_to_h(tiempo_extra_min),
            'tiempo_extra_detalle': te_detail_map.get(ec, []),
            # tiempo extra tomado (override o permiso compensatorio)
            'tomado_hrs':           tomado_hrs,
            'tomado_min':           tomado_min,
            'tomado_es_override':   manual_tomado_map.get(r.pk, 0) > 0,
            # Saldo deuda = Total a compensar − (Compensado + T. extra)
            'saldo_fecha_hrs':      round(total_hrs - _min_to_h(comp_mas_te_min), 2),
            # <--- hecho por claude code: excedente = horas de MÁS cuando ya no hay deuda (Comp+TE por encima del Total)
            'excedente_hrs':        round(_min_to_h(comp_mas_te_min) - total_hrs, 2) if (_min_to_h(comp_mas_te_min) - total_hrs) > 0 else 0,
            # Fecha fin estimada según el Saldo deuda (días hábiles desde hoy)
            'fecha_fin_est':        _fecha_fin_por_saldo(hoy, total_min - comp_mas_te_min,
                                                         r.minutos_autorizados_dia, feriados),
            # columnas nuevas: Compensado+T.extra y Neto
            'comp_mas_te_hrs':  _min_to_h(comp_mas_te_min),
            'comp_mas_te_min':  comp_mas_te_min,
            'neto_hrs':         _min_to_h(neto_min),
            'neto_min':         neto_min,
            # formateados
            'horas_compensados': _min_to_h(minutos_compensados),
            'horas_saldo':      _min_to_h(saldo_min),
        })

    # Especiales primero (en el orden definido), luego el resto alfabético
    registros_data.sort(key=lambda x: (
        _especial_rank(x['r'].nombre_empleado),
        x['r'].nombre_empleado.lower()
    ))

    # Especiales primero (en el orden definido), luego el resto alfabético
    u = request.user
    can_edit              = _reloj_can(u, 'calculo_comp', 'editar')
    can_delete            = _reloj_can(u, 'calculo_comp', 'eliminar')
    can_edit_compensado   = _reloj_can(u, 'calculo_comp', 'editar')
    can_edit_tiempo_extra = _reloj_can(u, 'calculo_comp', 'editar')
    # Todos los tabs usan el mismo permiso (Control Compensatorio = calculo_comp)
    can_edit_extra        = _reloj_can(u, 'calculo_comp', 'editar')
    can_delete_extra      = _reloj_can(u, 'calculo_comp', 'eliminar')

    # ── Año seleccionado (tabs 3/4/5) ──
    try:
        anio_sel = int(request.GET.get('anio') or hoy.year)
    except (TypeError, ValueError):
        anio_sel = hoy.year
    anios_set = set(CompensatorioMensualValor.objects.values_list('anio', flat=True))
    anios_set.update({hoy.year, hoy.year - 1, hoy.year + 1, anio_sel})
    anios = sorted(anios_set, reverse=True)

    # ── Datos tabs 3/4 (matriz mensual) y tab 5 (instructores) ──
    mensual_rows     = _mensual_rows(anio_sel)
    instructor_rows  = _instructores_rows(anio_sel, hoy, feriados)

    # ── Tab Gilma Lorenzo (emp 9): marcas y tiempo trabajado por RANGO de fechas ──
    from datetime import date as _gd, timedelta as _gtd
    import calendar as _gcal
    _GDIAS = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
    # Por defecto: mes actual (el usuario puede elegir quincenal o mensual)
    _def_ini = hoy.replace(day=1)
    _def_fin = hoy.replace(day=_gcal.monthrange(hoy.year, hoy.month)[1])
    _gini = _safe_date(request.GET.get('gini', _def_ini.isoformat()), _def_ini.isoformat())
    _gfin = _safe_date(request.GET.get('gfin', _def_fin.isoformat()), _def_fin.isoformat())
    _gini_d = _gd.fromisoformat(_gini)
    _gfin_d = _gd.fromisoformat(_gfin)
    if _gfin_d < _gini_d:                     # si vienen al revés, se corrigen
        _gini_d, _gfin_d = _gfin_d, _gini_d
    if (_gfin_d - _gini_d).days > 62:         # tope de seguridad (máx ~2 meses)
        _gfin_d = _gini_d + _gtd(days=62)
    gilma_marcas, gilma_error = {}, None
    try:
        with connections['zkbio_sqlserver'].cursor() as _gcur:
            _gcur.execute(f"""
                SELECT CONVERT(DATE, t.punch_time),
                       CONVERT(VARCHAR(5), CAST(t.punch_time AS TIME), 108)
                FROM dbo.iclock_transaction t
                WHERE CAST(t.emp_code AS VARCHAR(20)) = '9'
                  AND CONVERT(DATE, t.punch_time) BETWEEN '{_gini_d.isoformat()}' AND '{_gfin_d.isoformat()}'
                ORDER BY t.punch_time
            """)
            for _f, _h in _gcur.fetchall():
                gilma_marcas.setdefault(_f, []).append(_h)
    except Exception as _e:
        gilma_error = str(_e)
    gilma_dias, gilma_total_min = [], 0
    _d = _gini_d
    while _d <= _gfin_d:
        _hs = gilma_marcas.get(_d, [])
        _ent = _hs[0] if _hs else None
        _sal = _hs[-1] if len(_hs) > 1 else None
        _tmin = 0
        if _ent and _sal:
            _eh, _em = map(int, _ent.split(':')); _sh, _sm = map(int, _sal.split(':'))
            _tmin = max(0, (_sh * 60 + _sm) - (_eh * 60 + _em))
        gilma_total_min += _tmin
        gilma_dias.append({
            'dia': _GDIAS[_d.weekday()], 'fecha': _d, 'marcas': _hs,
            'entrada': _ent, 'salida': _sal,
            'trab': f"{_tmin/60:.2f} h" if (_ent and _sal) else "—",  # horas decimales
        })
        _d += _gtd(days=1)
    gilma = {
        'nombre': 'Gilma Lorenzo', 'emp_code': '9', 'dias': gilma_dias,
        'total_str': f"{gilma_total_min/60:.2f} h",  # horas decimales
        'ini': _gini_d, 'fin': _gfin_d,
        'error': gilma_error,
    }

    cfg = RelojConfigGlobal.get()
    # <--- hecho por claude code: tabs "Compensatorio por vacaciones" / "Tiempo diario"
    try:
        redis_rows, periodo_inicio, periodo_fin, periodo_dias_habiles = _compensatorio_rediseno_rows(
            anio_sel, feriados, hoy)
    except Exception as _ex:
        print(f"[compensatorio] rediseño rows fallback: {_ex}")
        redis_rows = []
        periodo_inicio, periodo_fin = date(anio_sel, 2, 1), date(anio_sel, 11, 26)
        periodo_dias_habiles = _dias_habiles_periodo(periodo_inicio, periodo_fin, feriados)
    _redis_by_pk = {r['pk']: r for r in redis_rows}
    for _it in registros_data:
        _rd = _redis_by_pk.get(_it['r'].pk)
        _it['debe_compensar_horas'] = _rd['horas_totales'] if _rd else 0
        _it['min_diario']  = _rd['min_diario'] if _rd else 0
        _it['hhmm_diario'] = _rd['hhmm_diario'] if _rd else '—'

    # <--- hecho por claude code (16-sep-2026): botón "Pruebas" — 47 min fijos, matrícula 12 min,
    # se descuenta lo ya hecho (compensado + tiempo extra) y la fecha se calcula desde HOY.
    _ff_p = date(anio_sel, *_FIN_PERIODO_PRUEBAS)
    _rec0 = _recorrer_compensatorio(periodo_inicio, _ff_p, anio_sel, feriados, 0)
    _dh_p, _mat_p = _rec0['dias_hab'], _rec0['dias_mat']   # días a 47 min (hasta antes de matrícula) y días de matrícula
    # <--- hecho por claude code (16-sep-2026): en Pruebas los 3 días de permiso NO entran en los
    # tabs 1-3 (deuda = días que necesita − saldo); van aparte en el tab 4.
    import math as _mp
    from .models import CompensatorioPermisoTomadoManual
    try:
        _perm_tom_over = {m.emp_code: m.horas for m in CompensatorioPermisoTomadoManual.objects.all()}
    except Exception:
        _perm_tom_over = {}
    # <--- hecho por claude code (16-sep-2026): "Saldo para gastar" editable en Pruebas (override)
    from .models import CompensatorioSaldoManual
    try:
        _saldo_over = {m.emp_code: float(m.saldo) for m in CompensatorioSaldoManual.objects.all()}
    except Exception:
        _saldo_over = {}
    # <--- hecho por claude code (16-nov-2026): columna «Fecha» editable del tab Vacaciones
    from .models import CompensatorioFechaCorte
    try:
        _fecha_corte = {m.emp_code: m.fecha for m in CompensatorioFechaCorte.objects.all()}
    except Exception:
        _fecha_corte = {}
    p_rows = []
    for _rd0 in redis_rows:
        _saldo_m = _saldo_over.get(str(_rd0['emp_code']))
        _saldo = round(_saldo_m, 3) if _saldo_m is not None else float(_rd0['saldo'])
        _debe_d = round(float(_rd0['dias_necesita']) - _saldo, 3)
        if _rd0.get('al_tramos') is not None and not _rd0['al_tramos']['n']:   # año laboral sin cierres
            _debe_d = 0.0
        p_rows.append({**_rd0, 'p_fecha': _fecha_corte.get(str(_rd0['emp_code'])), 'p_saldo': _saldo, 'p_saldo_manual': _saldo_m is not None, 'p_saldo_auto': _rd0['saldo'],
                       'p_debe_dias': _debe_d, 'p_debe_h': round(_debe_d * _HORAS_DIA_DEUDA, 2)})
    _p_by_pk = {x['pk']: x for x in p_rows}
    # <--- hecho por claude code (11-nov-2026): permisos «Compensatorio» ingresados por persona = los que NO caen en
    # una fecha de cierre ANA (unión de las fechas de cierre registradas a cualquier empleado).
    _fechas_cierre = set(DiaNoLaborableANA.objects.exclude(fecha__isnull=True).values_list('fecha', flat=True))
    _perm_ingresado_map = {}
    _perm_ingresado_dia = {}   # <--- hecho por claude code (20-nov-2026): {emp: [(fecha, horas)]}
    for _pp in PermisoReporte.objects.filter(tipo__in=_TIPOS_PERMISO_COMP,
                                            emp_code__in=[str(x['r'].emp_code) for x in registros_data]):
        if _pp.fecha in _fechas_cierre:
            continue
        _k = str(_pp.emp_code)
        _perm_ingresado_map[_k] = _perm_ingresado_map.get(_k, 0.0) + float(_permiso_horas_val(_pp.horas, _pp.dias) or 0)
        _perm_ingresado_dia.setdefault(_k, []).append((_pp.fecha, float(_permiso_horas_val(_pp.horas, _pp.dias) or 0)))
    for _it in registros_data:
        _rd = _p_by_pk.get(_it['r'].pk)
        _tot = float(_rd['p_debe_h']) if _rd else 0.0
        _ing = _rd['ingreso'] if _rd else None
        _emp_fi = _ing if (_ing and _ing > periodo_inicio) else periodo_inicio
        # <--- hecho por claude code (11-nov-2026): regla del usuario — el TIEMPO DE RECESO (minutos de más en el receso)
        # ya no va en el tiempo aplicado (tomado): se RESTA de las horas trabajadas.
        _receso_h = round(float(receso_extra_map.get(str(_it['r'].emp_code), 0) or 0), 2)
        _hecho = round(float(_it.get('comp_mas_te_hrs') or 0) - _receso_h, 2)
        # <--- hecho por claude code (11-nov-2026): pedido del usuario — a quien está en _TRABAJADAS_MANUAL_EMP (Santos)
        # las horas trabajadas se registran A MANO (ventana del tab 2); no salen de las marcas.
        _trab_manual = str(_it['r'].emp_code) in _TRABAJADAS_MANUAL_EMP
        if _trab_manual:
            _hecho = round(sum(float(t.horas) for t in _it['r'].trabajadas_manual.all()), 3)
        # <--- hecho por claude code (11-nov-2026): decisión del usuario — los permisos «Compensatorio» INGRESADOS al
        # empleado (los que NO caen en una fecha de cierre ANA: 13/07, 05/10…) SIGUEN en el tiempo aplicado y ADEMÁS se
        # suman a las horas trabajadas. Sin permisos así, no cambia nada.
        _perm_comp_h = round(_perm_ingresado_map.get(str(_it['r'].emp_code), 0.0), 2)
        _hecho = round(_hecho - _perm_comp_h, 3)   # <--- hecho por claude code (04-dic-2026): pedido del usuario — los permisos compensatorio se RESTAN (antes se sumaban)
        _pend = round(max(0.0, _tot - _hecho), 2)
        _termino = _fecha_termino_real(_it, _tot, _receso_h, _trab_manual, real_comp_dia, te_detail_map,
                                       _perm_ingresado_dia) if (_tot > 0 and _pend == 0) else None
        _teo = _recorrer_compensatorio(_emp_fi, _ff_p, anio_sel, feriados, max(0.0, _tot) * 60)
        _real = _recorrer_compensatorio(max(hoy, _emp_fi), _ff_p, anio_sel, feriados, _pend * 60)
        _perm_d = float(_rd['permisos_dias']) if _rd else 0.0
        _perm_h = round(_perm_d * _HORAS_DIA_DEUDA, 2)   # <--- hecho por claude code (11-nov-2026): regla del usuario: 3 días × 8 h (antes × 8.8)
        # horas ya tomadas de los 3 días (solo quien tiene permisos extras); salen del "tomado" de tabs 1-3
        _perm_tom_h, _perm_tom_f = _permiso_dias_tomado(_it['r']) if _perm_d > 0 else (0.0, [])
        _perm_tom_manual = _perm_tom_over.get(str(_it['r'].emp_code)) if _perm_d > 0 else None
        _perm_tom_auto_h = _perm_tom_h
        if _perm_tom_manual is not None:          # override (tab 4, lápiz)
            _perm_tom_h = round(float(_perm_tom_manual), 2)
        _tom_base = float(_it.get('tomado_hrs') or 0)
        _p_tomado_h = round(max(0.0, _tom_base - _perm_tom_h - _receso_h), 2)   # sin los 3 días ni el receso (el receso resta de las trabajadas)
        _it.update({
            'p_trab_manual': _trab_manual,                    # horas trabajadas registradas a mano (Santos)
            'p_perm_comp_h': _perm_comp_h,                    # permisos «Compensatorio» RESTADOS de las horas trabajadas (07-dic-2026)
            'p_receso_h': 0.0 if _trab_manual else _receso_h,  # tiempo de receso restado de las horas trabajadas
            'p_trabajadas_total_h': _hecho,                   # compensado + T. extra − receso
            'p_permisos_dias': _perm_d,                       # tab 4 (aparte): días de permiso extra
            'p_permisos_h': _perm_h,
            # <--- hecho por claude code (16-sep-2026): regla del usuario — lo hecho por encima de lo que
            # debe son HORAS HECHAS para los 3 días de permiso; "le restan por tomar" = hechas − tomado.
            'p_horas_hechas_h': round(max(0.0, _hecho - max(_tot, 0.0)), 2) if _perm_d > 0 else 0.0,
            'p_perm_tomado_h': _perm_tom_h,                  # tab 4: horas ya tomadas de los 3 días
            'p_perm_tomado_manual': _perm_tom_manual is not None,
            'p_perm_tomado_auto_h': _perm_tom_auto_h,
            'p_perm_restan_h': round(max(0.0, _hecho - max(_tot, 0.0)) - _perm_tom_h, 2) if _perm_d > 0 else 0.0,   # hechas − tomado (puede ser negativo)
            'p_perm_tomado_fechas': _perm_tom_f,
            'p_tomado_h': _p_tomado_h,                        # tab 2: tiempo tomado SIN las horas de permiso
            'p_permisos_dias47': int(_mp.ceil(_perm_h * 60 / _MIN_COMP_DIA)) if _perm_h > 0 else 0,
            'p_debe_dias': _rd['p_debe_dias'] if _rd else 0,   # tabs 1-3: sin los permisos
            'p_debe_h': round(_tot, 2),
            'p_saldo_deuda': round(_tot - _hecho, 2),        # tab 2: deuda propia de Pruebas (sin permisos)
            'p_de_mas': round(max(0.0, _hecho - _tot), 2),
            # tab 4: las horas de más (hecho − debe) son las que cubren los 3 días de permiso
            'p_perm_cubierto_h': round(min(max(0.0, _hecho - _tot), _perm_h), 2) if _perm_d > 0 else 0.0,
            'p_perm_faltan_cubrir_h': round(max(0.0, _perm_h - max(0.0, _hecho - _tot)), 2) if _perm_d > 0 else 0.0,
            'p_perm_sobran_h': round(max(0.0, max(0.0, _hecho - _tot) - _perm_h), 2) if _perm_d > 0 else 0.0,
            'p_min_diario': _MIN_COMP_DIA,
            'p_hecho_h': round(min(_hecho, _tot), 2) if _tot > 0 else round(_hecho, 2),   # tab 3: topado en lo que debe
            # <--- hecho por claude code (11-nov-2026): regla del usuario — SALDO A FAVOR = horas trabajadas (hasta lo que
            # debe, p.ej. 105) − tiempo aplicado. Antes restaba del total hecho (164.9) y daba de más.
            'p_saldo_favor': round((min(_hecho, _tot) if _tot > 0 else _hecho) - _p_tomado_h, 2),
            'p_hecho_real_h': round(_hecho, 2), 'p_pendiente_h': _pend,
            'p_dias_total': _teo['dias_47'], 'p_dias_pend': _real['dias_47'],
            'p_fecha': _real['fecha'], 'p_alcanza': _real['alcanza'],
            # <--- hecho por claude code (20-nov-2026): fecha PROGRAMADA = desde su inicio, 47 min/día, cubre lo que debe
            'p_fecha_plan': _teo['fecha'], 'p_plan_alcanza': _teo['alcanza'],
            'p_fecha_aprox': None if _real['alcanza'] else _fecha_aprox_siguiente(anio_sel, _ff_p, _real['faltan_h'] * 60, feriados),   # aprox. si no alcanza
            'p_fecha_termino': _termino,
            'p_det': _detalle_trabajadas(_it, _tot, _hecho, _receso_h, _perm_comp_h, _trab_manual, _perm_d,
                                         real_comp_dia, _perm_ingresado_dia, real_marcas_dia, _termino),   # tab «Detalle horas trabajadas» (solo lectura)
            'p_en_matricula': _real['en_matricula'], 'p_faltan_h': _real['faltan_h'],
            'p_disponible_h': round(_real['disponible_min'] / 60, 2),
        })
    _con_permisos = [x for x in registros_data if x.get('p_permisos_dias', 0) > 0]
    # <--- hecho por claude code (16-sep-2026): los 4 tabs (Vacaciones · Tiempo hecho y deuda · Cierre ·
    # Con 3 días de permiso) viven en el parcial _compensatorio_pruebas_tabs.html y se usan en AMBAS
    # pantallas: Cálculo Compensatorio (reemplazan a "Compensatorio por vacaciones" y "Tiempo diario") y Pruebas.
    _ctx_p = {
        'p_rows': p_rows, 'con_permisos': _con_permisos,
        'p_periodo_inicio': periodo_inicio, 'p_periodo_fin': _ff_p, 'p_dias_hab': _dh_p,
        'p_dias_matricula': _mat_p, 'min_dia': _MIN_COMP_DIA, 'min_matricula': _MIN_MATRICULA_DIA,
        'p_max_h': round((_dh_p * _MIN_COMP_DIA + _mat_p * _MIN_MATRICULA_DIA) / 60, 1),
        'puede_tomado': _puede_tomado_manual(request.user), 'hoy': hoy,
        # <--- hecho por claude code (02-dic-2026): BETA · hoja «Cálculo compensatorio <año>» (solo lee; guarda en su propia tabla)
        'hoja_anio': anio_sel,
        'hojas': _hojas_compensatorio(anio_sel, {str(_it['r'].emp_code): (_it.get('p_trabajadas_total_h') if _it.get('p_trab_manual') else _it.get('p_hecho_h')) for _it in registros_data if _it.get('r') is not None},
                                      _tres_hoja(registros_data)),
    }
    if request.GET.get('xlsx') == 'detalle':   # <--- hecho por claude code (20-nov-2026): Excel del tab 4 (solo lectura)
        return _xlsx_detalle_trabajadas(registros_data, anio_sel)
    if modo_pruebas:
        return render(request, 'reloj/compensatorio_pruebas.html', {
            **_ctx_p, 'registros_data': registros_data, 'anio_sel': anio_sel,
            # <--- hecho por claude code (19-nov-2026): la hoja «Cálculo compensatorio <año>» vive en Pruebas
            'hoja_anio': anio_sel,
            'hojas': _hojas_compensatorio(anio_sel, {str(_it['r'].emp_code): (_it.get('p_trabajadas_total_h') if _it.get('p_trab_manual') else _it.get('p_hecho_h')) for _it in registros_data if _it.get('r') is not None},
                                          _tres_hoja(registros_data),
                                          # <--- hecho por claude code (07-dic-2026): «Tiempo realizado» del Cierre = «= Total trabajado» del Detalle horas trabajadas
                                          {str(_it['r'].emp_code): _it['p_det']['total_h'] for _it in registros_data if _it.get('r') is not None and _it.get('p_det')}),
            'can_edit': can_edit, 'can_edit_extra': can_edit_extra, 'can_delete_extra': can_delete_extra,
        })

    ctx = {
        **_ctx_p,   # <--- hecho por claude code (16-sep-2026): 4 tabs nuevos
        "gilma": gilma,
        "registros_data": registros_data,
        # tabs "Compensatorio por vacaciones" / "Tiempo diario"
        "redis_rows":            redis_rows,
        "periodo_inicio":        periodo_inicio,
        "periodo_fin":           periodo_fin,
        "periodo_dias_habiles":  periodo_dias_habiles,
        "feriados_count": Feriado.objects.count(),
        "minutos_dia": MINUTOS_POR_DIA_COMP,
        "can_edit":              can_edit,
        "can_delete":            can_delete,
        "can_edit_compensado":   can_edit_compensado,
        "can_edit_tiempo_extra": can_edit_tiempo_extra,
        "url_set_compensado":    "reloj_compensatorio_calculo_set_compensado",
        "factor_visible":        cfg.factor_horas_visible,
        # tabs 3/4/5
        "anio_sel":        anio_sel,
        "anios":           anios,
        "meses_corto":     _MESES_CORTO[1:],
        "mensual_rows":    mensual_rows,
        "instructor_rows": instructor_rows,
        "can_edit_extra":   can_edit_extra,
        "can_delete_extra": can_delete_extra,
        # <--- hecho por claude code: el tiempo tomado manual lo gestiona el grupo reloj
        "puede_tomado":     _puede_tomado_manual(request.user),
    }
    if _es_pdf(request):
        sec = request.GET.get('sec', 'adeudados')
        if sec not in ('adeudados', 'general', 'instructores', 'gilma'):
            sec = 'adeudados'
        ctx['sec'] = sec
        return _reporte_pdf(request, 'reloj/pdf/calculo_pdf.html', ctx,
                            f'{sec}_{anio_sel}.pdf')
    return render(request, "reloj/compensatorio_calculo_list.html", ctx)


@login_required
def compensatorio_saldo_manual_save(request):
    """<--- hecho por claude code (16-sep-2026): fija a mano "Saldo para gastar" (tab 1 de Pruebas).
    saldo vacío = volver al cálculo (Derecho − Acumulada)."""
    from .models import CompensatorioSaldoManual
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST requerido'}, status=405)
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    try:
        d = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    emp = str(d.get('emp_code') or '').strip()
    if not emp:
        return JsonResponse({'ok': False, 'error': 'emp_code requerido'}, status=400)
    raw = str(d.get('saldo') if d.get('saldo') is not None else '').strip().replace(',', '.')
    if raw == '':
        CompensatorioSaldoManual.objects.filter(emp_code=emp).delete()
        return JsonResponse({'ok': True, 'manual': False})
    try:
        val = round(float(raw), 3)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Valor inválido'}, status=400)
    CompensatorioSaldoManual.objects.update_or_create(emp_code=emp, defaults={'saldo': val})
    return JsonResponse({'ok': True, 'manual': True, 'saldo': val})


@login_required
def compensatorio_fecha_corte_save(request):
    """<--- hecho por claude code (16-nov-2026): guarda la «Fecha» del tab Vacaciones (vacía = quitarla)."""
    import datetime as _dt
    from .models import CompensatorioFechaCorte
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST requerido'}, status=405)
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    try:
        d = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    emp = str(d.get('emp_code') or '').strip()[:20]
    if not emp:
        return JsonResponse({'ok': False, 'error': 'emp_code requerido'}, status=400)
    raw = str(d.get('fecha') or '').strip()
    if raw == '':
        CompensatorioFechaCorte.objects.filter(emp_code=emp).delete()
        return JsonResponse({'ok': True, 'fecha': ''})
    try:
        f = _dt.date.fromisoformat(raw)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Fecha inválida'}, status=400)
    if not (2000 <= f.year <= 2100):
        return JsonResponse({'ok': False, 'error': 'Fecha fuera de rango'}, status=400)
    CompensatorioFechaCorte.objects.update_or_create(emp_code=emp, defaults={'fecha': f})
    return JsonResponse({'ok': True, 'fecha': f.isoformat()})


@login_required
def compensatorio_permiso_tomado_save(request):
    """<--- hecho por claude code (16-sep-2026): fija a mano "Tomado de los 3 días" (tab 4 de Pruebas).
    horas vacío = volver al cálculo automático."""
    from .models import CompensatorioPermisoTomadoManual
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'POST requerido'}, status=405)
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    try:
        d = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    emp = str(d.get('emp_code') or '').strip()
    if not emp:
        return JsonResponse({'ok': False, 'error': 'emp_code requerido'}, status=400)
    raw = str(d.get('horas') if d.get('horas') is not None else '').strip().replace(',', '.')
    if raw == '':
        CompensatorioPermisoTomadoManual.objects.filter(emp_code=emp).delete()
        return JsonResponse({'ok': True, 'manual': False})
    try:
        val = round(float(raw), 2)
        if val < 0:
            raise ValueError
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Valor inválido'}, status=400)
    CompensatorioPermisoTomadoManual.objects.update_or_create(emp_code=emp, defaults={'horas': val})
    return JsonResponse({'ok': True, 'manual': True, 'horas': val})


@login_required
def compensatorio_pruebas(request):
    """<--- hecho por claude code (16-sep-2026): botón "Pruebas" del panel de Reloj."""
    return compensatorio_calculo_list(request, modo_pruebas=True)


@login_required
@require_POST
def compensatorio_periodo_save(request):
    """AJAX: guarda el rango del periodo compensatorio de un año."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    from .models import CompensatorioPeriodoAnual
    try:
        body = json.loads(request.body or b'{}')
    except Exception:
        body = {}
    try:
        anio = int(body.get('anio'))
        fi = datetime.strptime((body.get('fecha_inicio') or '').strip(), '%Y-%m-%d').date()
        ff = datetime.strptime((body.get('fecha_fin') or '').strip(), '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Fechas inválidas'})
    if fi > ff:
        return JsonResponse({'ok': False, 'error': 'El inicio debe ser anterior al fin'})
    try:
        _ensure_model_table(CompensatorioPeriodoAnual)
        CompensatorioPeriodoAnual.objects.update_or_create(
            anio=anio, defaults={'fecha_inicio': fi, 'fecha_fin': ff})
    except Exception as _ex:
        return JsonResponse({'ok': False, 'error': f'No se pudo guardar: {_ex}'}, status=200)
    return JsonResponse({'ok': True, 'anio': anio,
                         'fecha_inicio': fi.isoformat(), 'fecha_fin': ff.isoformat()})


@login_required
@require_POST
def compensatorio_vac_acumulada_save(request):
    """AJAX: guarda (o quita) el override manual de 'Vacación acumulada' de un empleado."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    from .models import CompensatorioVacacionManual
    try:
        body = json.loads(request.body or b'{}')
    except Exception:
        body = {}
    emp_code = (body.get('emp_code') or '').strip()
    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'emp_code requerido'})
    raw = body.get('acumulada')
    val = None
    if raw not in (None, ''):
        try:
            val = round(float(raw), 3)
        except (ValueError, TypeError):
            return JsonResponse({'ok': False, 'error': 'Valor inválido'})
    try:
        _ensure_model_table(CompensatorioVacacionManual)
        if val is None:
            CompensatorioVacacionManual.objects.filter(emp_code=emp_code).delete()
            return JsonResponse({'ok': True, 'emp_code': emp_code, 'manual': False})
        CompensatorioVacacionManual.objects.update_or_create(
            emp_code=emp_code, defaults={'acumulada': val})
    except Exception as _ex:
        return JsonResponse({'ok': False, 'error': f'No se pudo guardar: {_ex}'}, status=200)
    return JsonResponse({'ok': True, 'emp_code': emp_code, 'manual': True, 'acumulada': val})


@login_required
def compensatorio_calculo_new(request):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        from django.contrib import messages as _msg
        _msg.error(request, "No tiene permiso para crear registros.")
        return redirect("reloj_compensatorio_calculo_list")
    from datetime import timedelta as _td
    feriados = set()
    for f in Feriado.objects.all():
        d = f.fecha_inicio
        while d <= f.fecha_fin:
            feriados.add(d)
            d += _td(days=1)

    if request.method == "POST":
        form = CompensatorioCalculoForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            # Autocompletar nombre si viene vacío
            if not obj.nombre_empleado:
                from .models import EmployeeScheduleAssignment
                asig = EmployeeScheduleAssignment.objects.filter(
                    emp_code=obj.emp_code, activo=True
                ).first()
                obj.nombre_empleado = asig.nombre_empleado if asig else obj.emp_code
            fecha_fin, minutos, dias_hab = _calcular_fecha_fin(
                obj.fecha_inicio, obj.dias_adeudados, feriados,
                minutos_dia=obj.minutos_autorizados_dia
            )
            obj.minutos_total = minutos
            obj.dias_habiles_necesarios = dias_hab
            obj.fecha_fin = fecha_fin
            obj.save()
            messages.success(request, f"Cálculo guardado. Fecha fin: {fecha_fin.strftime('%d/%m/%Y')}")
            return redirect("reloj_compensatorio_calculo_list")
    else:
        form = CompensatorioCalculoForm()
    return render(request, "reloj/compensatorio_calculo_form.html", {
        "form": form, "modo": "Nuevo",
        "minutos_dia": MINUTOS_POR_DIA_COMP,
    })


@login_required
def compensatorio_calculo_edit(request, pk):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        from django.contrib import messages as _msg
        _msg.error(request, "No tiene permiso para editar registros.")
        return redirect("reloj_compensatorio_calculo_list")
    from datetime import timedelta as _td
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    feriados = set()
    for f in Feriado.objects.all():
        d = f.fecha_inicio
        while d <= f.fecha_fin:
            feriados.add(d)
            d += _td(days=1)

    if request.method == "POST":
        form = CompensatorioCalculoForm(request.POST, instance=obj)
        if form.is_valid():
            obj = form.save(commit=False)
            if not obj.nombre_empleado:
                from .models import EmployeeScheduleAssignment
                asig = EmployeeScheduleAssignment.objects.filter(
                    emp_code=obj.emp_code, activo=True
                ).first()
                obj.nombre_empleado = asig.nombre_empleado if asig else obj.emp_code
            fecha_fin, minutos, dias_hab = _calcular_fecha_fin(
                obj.fecha_inicio, obj.dias_adeudados, feriados,
                minutos_dia=obj.minutos_autorizados_dia
            )
            obj.minutos_total = minutos
            obj.dias_habiles_necesarios = dias_hab
            obj.fecha_fin = fecha_fin
            obj.save()
            messages.success(request, "Cálculo actualizado.")
            return redirect("reloj_compensatorio_calculo_list")
    else:
        form = CompensatorioCalculoForm(instance=obj)
    return render(request, "reloj/compensatorio_calculo_form.html", {
        "form": form, "modo": "Editar", "obj": obj,
        "minutos_dia": MINUTOS_POR_DIA_COMP,
    })


@login_required
def compensatorio_calculo_set_min_dia(request, pk):
    """AJAX: actualiza minutos_autorizados_dia y recalcula días hábiles + fecha fin."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        valor = int(request.POST.get('minutos', 0))
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})
    if valor < 0:
        return JsonResponse({'ok': False, 'error': 'No puede ser negativo'})
    # valor == 0 → sin acumulación diaria (empleado manual, solo tiempo extra)

    from datetime import timedelta as _td
    feriados = set()
    for f in Feriado.objects.all():
        d = f.fecha_inicio
        while d <= f.fecha_fin:
            feriados.add(d)
            d += _td(days=1)

    obj.minutos_autorizados_dia = valor
    fecha_fin, minutos, dias_hab = _calcular_fecha_fin(
        obj.fecha_inicio, obj.dias_adeudados, feriados, minutos_dia=valor
    )
    obj.dias_habiles_necesarios = dias_hab
    obj.fecha_fin = fecha_fin
    obj.save()

    # Recalcular saldo al día de hoy
    hoy = date.today()
    dias_trans = _contar_dias_habiles_rango(obj.fecha_inicio, hoy, feriados)
    saldo = max(0, minutos - dias_trans * valor)
    minutos_compensados = min(dias_trans * valor, minutos)

    return JsonResponse({
        'ok': True,
        'minutos_dia': valor,
        'dias_habiles': dias_hab,
        'fecha_fin': fecha_fin.strftime('%d/%m/%Y') if fecha_fin else '—',
        'saldo': saldo,
        'minutos_compensados': minutos_compensados,
    })


@login_required
def compensatorio_calculo_set_compensado(request, pk):
    """AJAX: guarda override manual de minutos compensados para empleados especiales."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    raw = request.POST.get('minutos', '')
    try:
        if raw == '':            # vacío → vuelve a automático (marcas ZKBio)
            obj.minutos_compensados_manual = None
            valor = None
        else:
            valor = int(raw)
            if valor < 0:
                raise ValueError
            obj.minutos_compensados_manual = valor
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})

    obj.save(update_fields=['minutos_compensados_manual'])
    data = _recalc_calculo(obj)
    data['ok'] = True
    data['es_manual'] = valor is not None
    data['horas_compensados'] = round((valor or 0) / 60, 1) if valor is not None else None
    return JsonResponse(data)


@login_required
def compensatorio_calculo_set_tiempo_extra(request, pk):
    """AJAX: guarda minutos de tiempo extra autorizado y recalcula días hábiles + fecha fin."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        valor = int(request.POST.get('minutos', 0))
        if valor < 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})

    obj.minutos_tiempo_extra = valor if valor > 0 else None
    obj.save(update_fields=['minutos_tiempo_extra'])

    tiempo_extra = obj.minutos_tiempo_extra or 0

    # Recalcular días hábiles y fecha fin descontando el tiempo extra
    from datetime import timedelta as _td
    import math as _math
    feriados = set()
    for f in Feriado.objects.all():
        d = f.fecha_inicio
        while d <= f.fecha_fin:
            feriados.add(d)
            d += _td(days=1)

    minutos_efectivos = max(0, obj.minutos_total - tiempo_extra)
    # min/día == 0 → sin acumulación diaria (solo tiempo extra) → 0 días hábiles
    dias_hab = _dias_hab_necesarios(minutos_efectivos, obj.minutos_autorizados_dia)

    # Contar dias_hab días hábiles desde fecha_inicio
    fecha_fin = None
    if dias_hab > 0:
        contados, d = 0, obj.fecha_inicio
        while contados < dias_hab:
            if d.weekday() < 5 and d not in feriados:
                contados += 1
            if contados < dias_hab:
                d += _td(days=1)
        fecha_fin = d

    obj.dias_habiles_necesarios = dias_hab
    obj.fecha_fin = fecha_fin
    obj.save(update_fields=['dias_habiles_necesarios', 'fecha_fin'])

    # Saldo al día de hoy
    hoy = date.today()
    dias_trans = _contar_dias_habiles_rango(obj.fecha_inicio, hoy, feriados)
    auto_comp = min(dias_trans * min_dia, obj.minutos_total)
    minutos_compensados = obj.minutos_compensados_manual if obj.minutos_compensados_manual is not None else auto_comp
    saldo = max(0, obj.minutos_total - minutos_compensados - tiempo_extra)

    return JsonResponse({
        'ok': True,
        'minutos': tiempo_extra,
        'dias_habiles': dias_hab,
        'fecha_fin': fecha_fin.strftime('%d/%m/%Y') if fecha_fin else '—',
        'saldo': saldo,
    })


@login_required
def compensatorio_calculo_get_tiempo_extra(request, pk):
    """
    AJAX GET: devuelve las entradas TiempoExtraDia del empleado en el calculo.
    <--- hecho por claude code
    """
    # <--- hecho por claude code (seguridad 05-nov-2026): solo login → ver Control Compensatorio o Pruebas (las dos pantallas que lo llaman)
    if not _reloj_puede_ver_alguno(request.user, 'calculo_comp', 'pruebas_comp'):
        return _reloj_json_403()
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    qs = TiempoExtraDia.objects.filter(emp_code=obj.emp_code).order_by('fecha')
    total_te = sum(t.minutos for t in qs)
    entries = [
        {
            'pk':      t.pk,
            'fecha':   t.fecha.strftime('%d/%m/%Y'),
            'minutos': t.minutos,
            'razon':   t.razon or '—',
        }
        for t in qs
    ]
    return JsonResponse({
        'ok':        True,
        'total_min': total_te,
        'total_hrs': round(total_te / 60, 1),
        'entries':   entries,
    })


@login_required
@require_POST
def compensatorio_calculo_add_tiempo_extra_entrada(request, pk):
    """
    AJAX: agrega (o suma a) una entrada TiempoExtraDia para el empleado del calculo.
    Permite múltiples entradas usando fechas distintas.
    Si ya existe una entrada para esa fecha, suma los minutos.
    <--- hecho por claude code
    """
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        body    = json.loads(request.body or b'{}')
        fecha   = date.fromisoformat(body.get('fecha', '').strip())
        minutos = int(body.get('minutos', 0))
        razon   = body.get('razon', '').strip()[:300]
        if minutos <= 0:
            raise ValueError('minutos <= 0')
    except Exception as e:
        return JsonResponse({'ok': False, 'error': f'Datos inválidos: {e}'})

    te, created = TiempoExtraDia.objects.get_or_create(
        emp_code=obj.emp_code,
        fecha=fecha,
        defaults={'minutos': minutos, 'razon': razon, 'registrado_por': request.user}
    )
    if not created:
        te.minutos        += minutos   # Suma al existente de esa fecha
        te.razon           = razon or te.razon
        te.registrado_por  = request.user
        te.save()

    # Total acumulado
    total_te = sum(
        t.minutos for t in TiempoExtraDia.objects.filter(emp_code=obj.emp_code)
    )
    entries = [
        {
            'pk':      t.pk,
            'fecha':   t.fecha.strftime('%d/%m/%Y'),
            'minutos': t.minutos,
            'razon':   t.razon or '—',
        }
        for t in TiempoExtraDia.objects.filter(emp_code=obj.emp_code).order_by('fecha')
    ]
    rc = _recalc_calculo(obj)
    return JsonResponse({
        'ok':        True,
        'total_min': total_te,
        'total_hrs': round(total_te / 60, 1),
        'entries':   entries,
        'comp_mas_te_hrs': rc['comp_mas_te_hrs'], 'neto_hrs': rc['neto_hrs'], 'saldo_min': rc['saldo_min'],
    })


@login_required
@require_POST
def compensatorio_calculo_del_tiempo_extra_entrada(request, te_pk):
    """
    AJAX: elimina una entrada TiempoExtraDia específica.
    <--- hecho por claude code
    """
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    te = get_object_or_404(TiempoExtraDia, pk=te_pk)
    emp_code = str(te.emp_code)
    te.delete()
    total_te = sum(
        t.minutos for t in TiempoExtraDia.objects.filter(emp_code=emp_code)
    )
    entries = [
        {
            'pk':      t.pk,
            'fecha':   t.fecha.strftime('%d/%m/%Y'),
            'minutos': t.minutos,
            'razon':   t.razon or '—',
        }
        for t in TiempoExtraDia.objects.filter(emp_code=emp_code).order_by('fecha')
    ]
    resp = {
        'ok':        True,
        'total_min': total_te,
        'total_hrs': round(total_te / 60, 1),
        'entries':   entries,
    }
    _cc = CompensatorioCalculo.objects.filter(emp_code=emp_code).first()
    if _cc:
        rc = _recalc_calculo(_cc)
        resp.update({'comp_mas_te_hrs': rc['comp_mas_te_hrs'], 'neto_hrs': rc['neto_hrs'], 'saldo_min': rc['saldo_min']})
    return JsonResponse(resp)


@login_required
@require_POST
def compensatorio_add_tiempo_extra_byemp(request, emp_code):
    """
    AJAX: agrega una entrada TiempoExtraDia directamente por emp_code.
    Usado desde compensatorio_list cuando se filtra un empleado.
    <--- hecho por claude code
    """
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    try:
        body    = json.loads(request.body or b'{}')
        fecha   = date.fromisoformat(body.get('fecha', '').strip())
        minutos = int(body.get('minutos', 0))
        razon   = body.get('razon', '').strip()[:300]
        if minutos <= 0:
            raise ValueError('minutos <= 0')
    except Exception as e:
        return JsonResponse({'ok': False, 'error': f'Datos inválidos: {e}'})

    te, created = TiempoExtraDia.objects.get_or_create(
        emp_code=emp_code,
        fecha=fecha,
        defaults={'minutos': minutos, 'razon': razon, 'registrado_por': request.user}
    )
    if not created:
        te.minutos       += minutos
        te.razon          = razon or te.razon
        te.registrado_por = request.user
        te.save()

    return JsonResponse({'ok': True, 'fecha': str(fecha), 'minutos': te.minutos})


@login_required
@require_POST
def compensatorio_set_dias_adeudados(request, pk):
    """AJAX POST: actualiza dias_adeudados y recalcula totales."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        body = json.loads(request.body or b'{}')
        valor = round(float(body.get('dias', 0)), 2)
        if valor < 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})
    obj.dias_adeudados = valor
    obj.save(update_fields=['dias_adeudados'])
    # Días adeudados es informativo; las horas adeudadas se editan aparte.
    data = _recalc_calculo(obj)
    data.update({'ok': True, 'dias': valor})
    return JsonResponse(data)


@login_required
@require_POST
def compensatorio_set_factor(request, pk):
    """AJAX POST: actualiza factor_horas_dia y recalcula totales."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        body = json.loads(request.body or b'{}')
        valor = round(float(body.get('factor', 8.8)), 1)
        if valor <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})
    obj.factor_horas_dia = valor
    obj.save(update_fields=['factor_horas_dia'])

    horas_adeudadas = round(float(obj.dias_adeudados) * valor, 2)
    permisos_extras = round(float(obj.permisos_extras_horas or 0), 2)
    total_hrs       = round(horas_adeudadas, 2)   # <--- hecho por claude code (30-sep-2026): sin los 3 días (van en el tab 4)
    total_min       = round(total_hrs * 60)
    min_dia         = obj.minutos_autorizados_dia
    dias_hab        = _dias_hab_necesarios(total_min, min_dia)

    hoy = date.today()
    from datetime import timedelta as _td
    feriados = set()
    for f in Feriado.objects.all():
        d = f.fecha_inicio
        while d <= f.fecha_fin:
            feriados.add(d)
            d += _td(days=1)
    dias_trans = _contar_dias_habiles_rango(obj.fecha_inicio, hoy, feriados)
    auto_comp  = min(dias_trans * min_dia, total_min)
    comp       = obj.minutos_compensados_manual if obj.minutos_compensados_manual is not None else auto_comp
    saldo_min  = max(0, total_min - comp)

    permisos_horas_actual = round(float(obj.permisos_extras_horas or 0), 2)
    permisos_extras_dias  = round(permisos_horas_actual / valor, 2) if valor else 0
    return JsonResponse({
        'ok': True, 'factor': valor,
        'horas_adeudadas': horas_adeudadas,
        'permisos_extras_dias': permisos_extras_dias,
        'total_hrs': total_hrs, 'total_min': total_min,
        'saldo_min': saldo_min, 'dias_hab': dias_hab,
    })


@login_required
def compensatorio_dias_no_lab_get(request, pk):
    """AJAX GET: devuelve lista de días no laborables ANA de un CompensatorioCalculo."""
    # <--- hecho por claude code (seguridad 05-nov-2026): solo login → ver Control Compensatorio o Pruebas
    if not _reloj_puede_ver_alguno(request.user, 'calculo_comp', 'pruebas_comp'):
        return _reloj_json_403()
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    hoy = date.today()
    dias = [
        # <--- hecho por claude code: fecha + flag "pendiente" (feriado aún no ocurrido) + días reales
        {'id': d.pk, 'descripcion': d.descripcion, 'horas': float(d.horas),
         'dias': round(float(d.horas) / _HORAS_DIA_DEUDA, 3),   # <--- hecho por claude code (11-nov-2026): días = horas ÷ 8
         'fecha': d.fecha.strftime('%d/%m/%Y') if d.fecha else '',
         'fecha_iso': d.fecha.isoformat() if d.fecha else '',
         'pendiente': bool(d.fecha and d.fecha > hoy)}
        for d in obj.dias_no_laborables.all()
    ]
    total_hrs  = round(sum(d['horas'] for d in dias), 2)
    # <--- hecho por claude code: total de días = suma del campo `dias` (respaldo horas/8.8)
    total_dias = round(sum(d['horas'] for d in dias) / _HORAS_DIA_DEUDA, 3)   # <--- hecho por claude code (11-nov-2026): horas ÷ 8
    # total que YA se refleja en Tiempo tomado (solo las que pasaron)
    total_tomado = _dnl_tomado(list(obj.dias_no_laborables.all()), hoy)[1]
    return JsonResponse({'ok': True, 'dias': dias, 'total_hrs': total_hrs,
                         'total_dias': total_dias, 'total_tomado': total_tomado})


@login_required
@require_POST
def compensatorio_dias_no_lab_add(request, pk):
    """AJAX POST: agrega un día no laborable ANA."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        body = json.loads(request.body or b'{}')
    except Exception:
        body = {}
    descripcion = body.get('descripcion', '').strip()
    horas_str   = body.get('horas', '8.8')
    try:
        horas = round(float(horas_str), 2)
        if horas <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor de horas inválido'})
    # <--- hecho por claude code: fecha del feriado (para saber si ya pasó)
    fecha_str = (body.get('fecha') or '').strip()
    fecha_val = None
    if fecha_str:
        try:
            fecha_val = datetime.strptime(fecha_str, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            return JsonResponse({'ok': False, 'error': 'Fecha inválida'})
    # <--- hecho por claude code: días reales del feriado (opcional; si no, se estima con horas/8.8)
    dias_val = None
    dias_raw = body.get('dias')
    if dias_raw not in (None, ''):
        try:
            dias_val = round(float(dias_raw), 3)
            if dias_val < 0:
                raise ValueError
        except (ValueError, TypeError):
            return JsonResponse({'ok': False, 'error': 'Días inválidos'})
    dia = DiaNoLaborableANA.objects.create(calculo=obj, descripcion=descripcion,
                                           horas=horas, fecha=fecha_val, dias=dias_val)
    dias = list(obj.dias_no_laborables.all())
    total_hrs = round(sum(float(d.horas) for d in dias), 2)
    return JsonResponse({
        'ok':          True,
        'id':          dia.pk,
        'descripcion': dia.descripcion,
        'horas':       float(dia.horas),
        'total_hrs':   total_hrs,
        'count':       len(dias),
    })


@login_required
@require_POST
def compensatorio_dias_no_lab_delete(request, dia_pk):
    """AJAX POST: elimina un día no laborable ANA específico."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    dia = get_object_or_404(DiaNoLaborableANA, pk=dia_pk)
    calculo_pk = dia.calculo_id
    dia.delete()
    dias = list(DiaNoLaborableANA.objects.filter(calculo_id=calculo_pk))
    total_hrs = round(sum(d.total_horas for d in dias), 2)
    return JsonResponse({'ok': True, 'total_hrs': total_hrs, 'count': len(dias)})


@login_required
@require_POST
def compensatorio_set_permisos_extras(request, pk):
    """AJAX POST: guarda permisos_extras (en días) y recalcula saldo."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        body = json.loads(request.body or b'{}')
        horas_val = round(float(body.get('horas', 0)), 2)
        if horas_val < 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})

    factor = round(float(obj.factor_horas_dia or 8.8), 1)
    obj.permisos_extras_horas = horas_val if horas_val > 0 else None
    obj.save(update_fields=['permisos_extras_horas'])

    data = _recalc_calculo(obj)
    data['ok'] = True
    data['permisos_extras_dias'] = round(horas_val / factor, 2) if factor else 0
    return JsonResponse(data)


# ── Recálculo central de un CompensatorioCalculo (tabs 1-2) ──────────────────
# <--- hecho por claude code
def _recalc_calculo(obj, feriados=None):
    from datetime import timedelta as _td
    factor = float(obj.factor_horas_dia or 8.8)
    if obj.horas_adeudadas_manual is not None:
        horas_adeudadas = round(float(obj.horas_adeudadas_manual), 2)
    else:
        horas_adeudadas = round(float(obj.dias_adeudados) * factor, 2)
    permisos  = round(float(obj.permisos_extras_horas or 0), 2)
    total_hrs = round(horas_adeudadas, 2)   # <--- hecho por claude code (30-sep-2026): sin los 3 días (van en el tab 4)
    total_min = round(total_hrs * 60)
    min_dia   = obj.minutos_autorizados_dia
    dias_hab  = _dias_hab_necesarios(total_min, min_dia)

    if feriados is None:
        feriados = set()
        for f in Feriado.objects.all():
            d = f.fecha_inicio
            while d <= f.fecha_fin:
                feriados.add(d)
                d += _td(days=1)
    dias_trans = _contar_dias_habiles_rango(obj.fecha_inicio, date.today(), feriados)
    auto_comp  = min(dias_trans * min_dia, total_min)
    comp       = obj.minutos_compensados_manual if obj.minutos_compensados_manual is not None else auto_comp

    # Tiempo extra autorizado (suma de TiempoExtraDia)
    te_min = sum(t.minutos for t in TiempoExtraDia.objects.filter(emp_code=str(obj.emp_code)))

    # Tiempo tomado = permiso compensatorio + entradas manuales
    from django.db.models import Sum as _SumTM2
    manual_h = obj.tomados_manual.aggregate(t=_SumTM2('horas'))['t'] or 0
    permiso_h = _permiso_comp_horas([str(obj.emp_code)]).get(str(obj.emp_code), 0)
    # <--- hecho por claude code (pedido del usuario): tomado = permiso + manual + receso (siempre)
    _receso_hrs = _receso_tomado_emp(obj)[2]
    tomado_hrs = round(float(permiso_h) + float(manual_h) + _receso_hrs, 2)
    tomado_min = round(tomado_hrs * 60)

    # Neto = Compensado + Tiempo extra ; Saldo = Neto − Tiempo tomado
    comp_mas_te_min = comp + te_min
    neto_min        = comp_mas_te_min
    saldo_min       = max(0, neto_min - tomado_min)
    _h = lambda m: round(m / 60, 1)
    return {
        'horas_adeudadas': horas_adeudadas,
        'total_hrs': total_hrs, 'total_min': total_min,
        'dias_hab': dias_hab, 'saldo_min': saldo_min,
        'tomado_hrs': tomado_hrs,
        'comp_mas_te_hrs': _h(comp_mas_te_min), 'neto_hrs': _h(neto_min),
    }


# <--- hecho por claude code: el tiempo tomado manual lo gestiona el grupo `reloj` (no solo superuser)
# ── <--- hecho por claude code (11-nov-2026): HORAS TRABAJADAS MANUALES (solo _TRABAJADAS_MANUAL_EMP) ──
def _trabajadas_payload(obj):
    filas = [{'pk': t.pk, 'fecha': t.fecha.strftime('%d/%m/%Y'), 'fecha_iso': t.fecha.isoformat(),
              'horas': float(t.horas), 'razon': t.razon or '', 'por': t.registrado_por or ''}
             for t in obj.trabajadas_manual.all()]
    return {'ok': True, 'filas': filas, 'total': round(sum(f['horas'] for f in filas), 3)}


def _trabajadas_datos(request):
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        body = {}
    fecha = parse_date(str(body.get('fecha') or ''))
    try:
        horas = round(float(str(body.get('horas') or '').replace(',', '.')), 3)
    except ValueError:
        horas = None
    razon = str(body.get('razon') or '').strip()[:300]
    if not fecha:
        return None, 'Fecha requerida.'
    if horas is None or horas <= 0 or horas > 999:
        return None, 'Horas inválidas (mayor que 0).'
    return {'fecha': fecha, 'horas': horas, 'razon': razon}, None


@login_required
def compensatorio_trabajadas_list(request, pk):
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    if not _reloj_can_ver(request.user, 'calculo_comp'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    return JsonResponse(_trabajadas_payload(obj))


@login_required
@require_POST
def compensatorio_trabajadas_add(request, pk):
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    if not _puede_tomado_manual(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso (grupo reloj)'}, status=403)
    if str(obj.emp_code) not in _TRABAJADAS_MANUAL_EMP:
        return JsonResponse({'ok': False, 'error': 'Este empleado no lleva horas trabajadas manuales.'}, status=400)
    datos, err = _trabajadas_datos(request)
    if err:
        return JsonResponse({'ok': False, 'error': err}, status=400)
    from .models import CompensatorioTrabajadasManual
    CompensatorioTrabajadasManual.objects.create(
        calculo=obj, registrado_por=request.user.get_full_name() or request.user.username, **datos)
    return JsonResponse(_trabajadas_payload(obj))


@login_required
@require_POST
def compensatorio_trabajadas_edit(request, tm_pk):
    from .models import CompensatorioTrabajadasManual
    t = get_object_or_404(CompensatorioTrabajadasManual, pk=tm_pk)
    if not _puede_tomado_manual(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso (grupo reloj)'}, status=403)
    datos, err = _trabajadas_datos(request)
    if err:
        return JsonResponse({'ok': False, 'error': err}, status=400)
    for k, v in datos.items():
        setattr(t, k, v)
    t.save()
    return JsonResponse(_trabajadas_payload(t.calculo))


@login_required
@require_POST
def compensatorio_trabajadas_del(request, tm_pk):
    from .models import CompensatorioTrabajadasManual
    t = get_object_or_404(CompensatorioTrabajadasManual, pk=tm_pk)
    if not _puede_tomado_manual(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso (grupo reloj)'}, status=403)
    obj = t.calculo
    t.delete()
    return JsonResponse(_trabajadas_payload(obj))


def _puede_tomado_manual(user):
    return user.is_superuser or user.groups.filter(name='reloj').exists()


def _tomado_manual_payload(obj):
    manual = [
        {'pk': t.pk, 'fecha': t.fecha.strftime('%d/%m/%Y'), 'fecha_iso': t.fecha.isoformat(),
         'horas': round(float(t.horas), 2), 'razon': t.razon or '—', 'razon_raw': t.razon or ''}
        for t in obj.tomados_manual.all()
    ]
    total_manual = round(sum(m['horas'] for m in manual), 2)
    return manual, total_manual


# <--- hecho por claude code: receso (minutos de más sobre los 30) por MES de un empleado.
# Cuenta como tiempo tomado extra. Se usa tanto en la rama normal como en la de días no laborables.
def _receso_tomado_emp(obj):
    """(receso_list, receso_min, receso_hrs) del empleado. Solo desde _RECESO_TOMADO_DESDE."""
    receso_por_mes = {}
    _hoy = date.today()
    _desde = max(obj.fecha_inicio, _RECESO_TOMADO_DESDE)
    if _desde <= _hoy:
        try:
            _rec = _receso_compute(_desde, _hoy)
            for row in _rec.get('rows', []):
                if str(row['emp_code']) == str(obj.emp_code):
                    for d in row['dias']:
                        if d.get('extra', 0) > 0:
                            mk = d['fecha'].strftime('%Y-%m')
                            receso_por_mes[mk] = receso_por_mes.get(mk, 0) + d['extra']
                    break
        except Exception as _ex:
            print('[tomado] receso extra:', _ex)
    _MESES_ES = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio',
                 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
    receso = [{'mes': f'{_MESES_ES[int(mk[5:7]) - 1]} {mk[:4]}', 'minutos': v}
              for mk, v in sorted(receso_por_mes.items())]
    receso_min = sum(receso_por_mes.values())
    receso_hrs = round(receso_min / 60, 2)
    return receso, receso_min, receso_hrs


@login_required
def compensatorio_calculo_get_tomado(request, pk):
    """AJAX GET: detalle del permiso compensatorio + tomado manual de un empleado."""
    # <--- hecho por claude code (seguridad 05-nov-2026): permisos (fecha/razón) de un empleado con solo login → ver Control Compensatorio o Pruebas
    if not _reloj_puede_ver_alguno(request.user, 'calculo_comp', 'pruebas_comp'):
        return _reloj_json_403()
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    # <--- hecho por claude code (pedido del usuario): el detalle SIEMPRE es permiso compensatorio
    # + tomado manual + receso (se quitó la rama de días no laborables ANA como tomado).
    qs = PermisoReporte.objects.filter(
        emp_code=obj.emp_code, tipo__in=_TIPOS_PERMISO_COMP
    ).order_by('fecha')
    entries = [
        {'fecha': p.fecha.strftime('%d/%m/%Y'),
         'horas': _permiso_horas_val(p.horas, p.dias),
         'razon': p.razon or '—'}
        for p in qs
    ]
    # <--- hecho por claude code (16-sep-2026): desde la pantalla Pruebas (?pruebas=1) las horas de permiso
    # tomadas de los 3 DÍAS (fechas que no son feriado ANA) no se muestran aquí: van en su tab 4.
    if request.GET.get('pruebas') == '1' and float(obj.permisos_extras_horas or 0) > 0:
        _f_dnl = {d.fecha.strftime('%d/%m/%Y') for d in obj.dias_no_laborables.all() if d.fecha}
        entries = [e for e in entries if e['fecha'] in _f_dnl]
    total_permiso = round(sum(e['horas'] for e in entries), 2)
    manual, total_manual = _tomado_manual_payload(obj)
    # <--- hecho por claude code: receso (minutos de más) como tiempo tomado extra
    receso, receso_min, receso_hrs = _receso_tomado_emp(obj)
    # <--- hecho por claude code (11-nov-2026): en Pruebas el receso NO es tiempo aplicado: se resta de las horas
    # trabajadas (tab 2, «i»), así que aquí no se muestra ni se suma.
    sin_receso = request.GET.get('pruebas') == '1'
    if sin_receso:
        receso, receso_min, receso_hrs = [], 0, 0
    return JsonResponse({
        'ok': True, 'entries': entries, 'total_permiso': total_permiso, 'sin_receso': sin_receso,
        'manual': manual, 'total_manual': total_manual,
        'receso': receso, 'receso_min': receso_min, 'receso_hrs': receso_hrs,
        'total_tomado': round(total_permiso + total_manual + receso_hrs, 2),
    })


@login_required
@require_POST
def compensatorio_tomado_manual_add(request, pk):
    """AJAX: agrega una entrada de tiempo tomado manual y recalcula."""
    if not _puede_tomado_manual(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso (grupo reloj)'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    body = json.loads(request.body or b'{}')
    try:
        fecha = date.fromisoformat((body.get('fecha') or '').strip())
        horas = round(float(body.get('horas') or 0), 2)
        razon = (body.get('razon') or '').strip()[:300]
        if horas <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    CompensatorioTomadoManual.objects.create(calculo=obj, fecha=fecha, horas=horas, razon=razon)
    manual, total_manual = _tomado_manual_payload(obj)
    rc = _recalc_calculo(obj)
    return JsonResponse({'ok': True, 'manual': manual, 'total_manual': total_manual,
                         'tomado_hrs': rc['tomado_hrs'], 'neto_hrs': rc['neto_hrs'], 'saldo_min': rc['saldo_min']})


@login_required
@require_POST
def compensatorio_tomado_manual_del(request, tm_pk):
    """AJAX: elimina una entrada de tiempo tomado manual y recalcula."""
    if not _puede_tomado_manual(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso (grupo reloj)'}, status=403)
    tm = get_object_or_404(CompensatorioTomadoManual, pk=tm_pk)
    obj = tm.calculo
    tm.delete()
    manual, total_manual = _tomado_manual_payload(obj)
    rc = _recalc_calculo(obj)
    return JsonResponse({'ok': True, 'manual': manual, 'total_manual': total_manual,
                         'tomado_hrs': rc['tomado_hrs'], 'neto_hrs': rc['neto_hrs'], 'saldo_min': rc['saldo_min']})


@login_required
@require_POST
def compensatorio_set_horas_adeudadas(request, pk):
    """AJAX: guarda horas_adeudadas directo (reemplaza días × factor) y recalcula."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        body = json.loads(request.body or b'{}')
        valor = round(float(body.get('horas', 0)), 2)
        if valor < 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})
    obj.horas_adeudadas_manual = valor
    obj.save(update_fields=['horas_adeudadas_manual'])
    data = _recalc_calculo(obj)
    data['ok'] = True
    return JsonResponse(data)


@login_required
@require_POST
def compensatorio_tomado_manual_edit(request, tm_pk):
    """<--- hecho por claude code: EDITA una entrada de tiempo tomado manual (grupo reloj) y recalcula."""
    if not _puede_tomado_manual(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso (grupo reloj)'}, status=403)
    t = get_object_or_404(CompensatorioTomadoManual, pk=tm_pk)
    body = json.loads(request.body or b'{}')
    try:
        t.fecha = date.fromisoformat((body.get('fecha') or '').strip())
        t.horas = round(float(body.get('horas') or 0), 2)
        t.razon = (body.get('razon') or '').strip()[:300]
        if t.horas <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    t.save(update_fields=['fecha', 'horas', 'razon'])
    obj = t.calculo
    manual, total_manual = _tomado_manual_payload(obj)
    rc = _recalc_calculo(obj)
    return JsonResponse({'ok': True, 'manual': manual, 'total_manual': total_manual,
                         'tomado_hrs': rc['tomado_hrs'], 'neto_hrs': rc['neto_hrs'], 'saldo_min': rc['saldo_min']})


@login_required
@require_POST
def compensatorio_set_tomado(request, pk):
    """AJAX: guarda override de tiempo extra tomado (h). Vacío → vuelve al permiso."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    try:
        body = json.loads(request.body or b'{}')
        raw = body.get('horas', None)
        if raw in (None, ''):
            obj.horas_tiempo_extra_tomado_manual = None
        else:
            v = round(float(raw), 2)
            if v < 0:
                raise ValueError
            obj.horas_tiempo_extra_tomado_manual = v
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})
    obj.save(update_fields=['horas_tiempo_extra_tomado_manual'])
    data = _recalc_calculo(obj)
    data['ok'] = True
    data['es_override'] = obj.horas_tiempo_extra_tomado_manual is not None
    return JsonResponse(data)


# ── Buscador de empleados ZKBio (para "Agregar empleado" tabs 3/4/5) ──────────
@login_required
def compensatorio_emp_buscar(request):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    q = (request.GET.get('q') or '').strip()
    empleados = []
    try:
        with connections['zkbio_sqlserver'].cursor() as cur:
            cur.execute("""
                SELECT TOP 50 CAST(e.emp_code AS VARCHAR(20)) AS emp_code,
                       e.first_name + ' ' + ISNULL(e.last_name,'') AS nombre
                FROM dbo.personnel_employee e
                WHERE (%s = '' OR e.first_name + ' ' + ISNULL(e.last_name,'') LIKE %s
                       OR CAST(e.emp_code AS VARCHAR(20)) LIKE %s)
                ORDER BY e.first_name, e.last_name
            """, [q, f'%{q}%', f'%{q}%'])
            for code, nombre in cur.fetchall():
                empleados.append({'emp_code': (code or '').strip(), 'nombre': (nombre or '').strip()})
    except Exception as ex:
        return JsonResponse({'ok': False, 'error': str(ex)})
    return JsonResponse({'ok': True, 'empleados': empleados})


# ── Tabs 3/4: matriz mensual ──────────────────────────────────────────────────
@login_required
@require_POST
def compensatorio_mensual_add(request):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    body = json.loads(request.body or b'{}')
    emp_code = (body.get('emp_code') or '').strip()
    nombre   = (body.get('nombre') or '').strip()
    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'Falta empleado'}, status=400)
    obj, created = CompensatorioMensualEmpleado.objects.get_or_create(
        emp_code=emp_code, defaults={'nombre_empleado': nombre or emp_code})
    return JsonResponse({'ok': True, 'created': created})


@login_required
@require_POST
def compensatorio_mensual_cell(request):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    body = json.loads(request.body or b'{}')
    try:
        emp_id = int(body.get('empleado_id'))
        anio   = int(body.get('anio'))
        mes    = int(body.get('mes'))
        campo  = (body.get('campo') or '').strip()  # 'trabajadas' | 'tomadas'
        raw    = body.get('valor', '')
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    if campo not in ('trabajadas', 'tomadas') or not (1 <= mes <= 12):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    emp = get_object_or_404(CompensatorioMensualEmpleado, pk=emp_id)
    val, _ = CompensatorioMensualValor.objects.get_or_create(empleado=emp, anio=anio, mes=mes)
    if campo == 'trabajadas':
        val.horas_trabajadas = round(float(raw or 0), 2)
    else:  # tomadas (override; vacío → null = vuelve al permiso)
        val.horas_tomadas = None if raw in (None, '') else round(float(raw), 2)
    val.save()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def compensatorio_mensual_comentario(request):
    """AJAX: guarda el comentario por empleado (trab/tom) en la matriz mensual."""
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    body = json.loads(request.body or b'{}')
    try:
        emp_id = int(body.get('empleado_id'))
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    campo = (body.get('campo') or '').strip()  # 'trab' | 'tom'
    texto = (body.get('texto') or '').strip()
    emp = get_object_or_404(CompensatorioMensualEmpleado, pk=emp_id)
    if campo == 'trab':
        emp.comentario_trab = texto
        emp.save(update_fields=['comentario_trab'])
    elif campo == 'tom':
        emp.comentario_tom = texto
        emp.save(update_fields=['comentario_tom'])
    else:
        return JsonResponse({'ok': False, 'error': 'Campo inválido'}, status=400)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def compensatorio_mensual_delete(request, pk):
    if not _reloj_can(request.user, 'calculo_comp', 'eliminar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    get_object_or_404(CompensatorioMensualEmpleado, pk=pk).delete()
    return JsonResponse({'ok': True})


# ── Detalle de comentarios con horas (modal estilo tiempo extra) ──────────────
def _detalle_payload(emp, anio, tipo):
    qs = CompensatorioMensualDetalle.objects.filter(empleado=emp, anio=anio, tipo=tipo).order_by('fecha', 'pk')
    entries = [
        {'pk': d.pk, 'fecha': d.fecha.strftime('%d/%m/%Y'),
         'horas': round(float(d.horas), 2), 'comentario': d.comentario or '—'}
        for d in qs
    ]
    total = round(sum(e['horas'] for e in entries), 2)
    return entries, total


@login_required
def compensatorio_mensual_detalle_get(request):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    try:
        emp = get_object_or_404(CompensatorioMensualEmpleado, pk=int(request.GET.get('empleado_id')))
        anio = int(request.GET.get('anio'))
        tipo = (request.GET.get('tipo') or '').strip()
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    if tipo not in ('trab', 'tom'):
        return JsonResponse({'ok': False, 'error': 'Tipo inválido'}, status=400)
    entries, total = _detalle_payload(emp, anio, tipo)
    return JsonResponse({'ok': True, 'entries': entries, 'total': total})


@login_required
@require_POST
def compensatorio_mensual_detalle_add(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    body = json.loads(request.body or b'{}')
    try:
        emp = get_object_or_404(CompensatorioMensualEmpleado, pk=int(body.get('empleado_id')))
        anio  = int(body.get('anio'))
        tipo  = (body.get('tipo') or '').strip()
        fecha = date.fromisoformat((body.get('fecha') or '').strip())
        horas = round(float(body.get('horas') or 0), 2)
        comentario = (body.get('comentario') or '').strip()[:300]
        if tipo not in ('trab', 'tom') or horas <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    CompensatorioMensualDetalle.objects.create(
        empleado=emp, anio=anio, tipo=tipo, fecha=fecha, horas=horas, comentario=comentario)
    entries, total = _detalle_payload(emp, anio, tipo)
    return JsonResponse({'ok': True, 'entries': entries, 'total': total})


@login_required
@require_POST
def compensatorio_mensual_detalle_delete(request, pk):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    d = get_object_or_404(CompensatorioMensualDetalle, pk=pk)
    emp, anio, tipo = d.empleado, d.anio, d.tipo
    d.delete()
    entries, total = _detalle_payload(emp, anio, tipo)
    return JsonResponse({'ok': True, 'entries': entries, 'total': total})


# ── Tab 5: instructores ─────────────────────────────────────────────────────
@login_required
@require_POST
def compensatorio_instructor_add(request):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    body = json.loads(request.body or b'{}')
    emp_code = (body.get('emp_code') or '').strip()
    nombre   = (body.get('nombre') or '').strip()
    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'Falta empleado'}, status=400)
    obj, created = CompensatorioInstructor.objects.get_or_create(
        emp_code=emp_code, defaults={'nombre_empleado': nombre or emp_code})
    return JsonResponse({'ok': True, 'created': created})


@login_required
@require_POST
def compensatorio_instructor_set(request, pk):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = get_object_or_404(CompensatorioInstructor, pk=pk)
    body = json.loads(request.body or b'{}')
    campo = (body.get('campo') or '').strip()  # 'fecha_inicio' | 'fecha_fin'
    raw   = body.get('valor', '')
    try:
        if campo == 'fecha_inicio':
            obj.fecha_inicio = date.fromisoformat(raw) if raw else None
            obj.save(update_fields=['fecha_inicio'])
        elif campo == 'fecha_fin':
            obj.fecha_fin = date.fromisoformat(raw) if raw else None
            obj.save(update_fields=['fecha_fin'])
        else:
            return JsonResponse({'ok': False, 'error': 'Campo inválido'}, status=400)
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'}, status=400)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def compensatorio_instructor_delete(request, pk):
    if not _reloj_can(request.user, 'calculo_comp', 'eliminar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    get_object_or_404(CompensatorioInstructor, pk=pk).delete()
    return JsonResponse({'ok': True})


# ── Instructor: Tiempo extra (entradas Fecha+Minutos+Comentario) ──────────────
def _inst_te_payload(inst):
    qs = inst.te_entradas.all().order_by('fecha', 'pk')
    entries = [{'pk': t.pk, 'fecha': t.fecha.strftime('%d/%m/%Y'),
                'minutos': t.minutos, 'comentario': t.comentario or '—'} for t in qs]
    total_min = sum(e['minutos'] for e in entries)
    return entries, total_min


@login_required
def compensatorio_instructor_te_get(request, pk):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    inst = get_object_or_404(CompensatorioInstructor, pk=pk)
    entries, total_min = _inst_te_payload(inst)
    return JsonResponse({'ok': True, 'entries': entries, 'total_min': total_min,
                         'total_hrs': round(total_min / 60, 2)})


@login_required
@require_POST
def compensatorio_instructor_te_add(request, pk):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    inst = get_object_or_404(CompensatorioInstructor, pk=pk)
    body = json.loads(request.body or b'{}')
    try:
        fecha = date.fromisoformat((body.get('fecha') or '').strip())
        minutos = int(round(float(body.get('minutos') or 0)))
        comentario = (body.get('comentario') or '').strip()[:300]
        if minutos <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    CompensatorioInstructorTE.objects.create(instructor=inst, fecha=fecha, minutos=minutos, comentario=comentario)
    entries, total_min = _inst_te_payload(inst)
    return JsonResponse({'ok': True, 'entries': entries, 'total_min': total_min, 'total_hrs': round(total_min / 60, 2)})


@login_required
@require_POST
def compensatorio_instructor_te_del(request, te_pk):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    t = get_object_or_404(CompensatorioInstructorTE, pk=te_pk)
    inst = t.instructor
    t.delete()
    entries, total_min = _inst_te_payload(inst)
    return JsonResponse({'ok': True, 'entries': entries, 'total_min': total_min, 'total_hrs': round(total_min / 60, 2)})


# ── Instructor: Permiso tomado manual (solo superuser) ────────────────────────
def _inst_tomado_payload(inst, anio):
    permiso = round(_permiso_comp_horas([str(inst.emp_code)], anio).get(str(inst.emp_code), 0), 2)
    manual = [{'pk': t.pk, 'fecha': t.fecha.strftime('%d/%m/%Y'),
               'horas': round(float(t.horas), 2), 'razon': t.razon or '—'}
              for t in inst.tomados_manual.all().order_by('fecha', 'pk')]
    total_manual = round(sum(m['horas'] for m in manual), 2)
    return permiso, manual, total_manual


@login_required
def compensatorio_instructor_tomado_get(request, pk):
    if not _reloj_can(request.user, 'calculo_comp', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    inst = get_object_or_404(CompensatorioInstructor, pk=pk)
    try:
        anio = int(request.GET.get('anio') or date.today().year)
    except (ValueError, TypeError):
        anio = date.today().year
    permiso, manual, total_manual = _inst_tomado_payload(inst, anio)
    return JsonResponse({'ok': True, 'permiso': permiso, 'manual': manual,
                         'total_manual': total_manual, 'total_tomado': round(permiso + total_manual, 2)})


@login_required
@require_POST
def compensatorio_instructor_tomado_add(request, pk):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    inst = get_object_or_404(CompensatorioInstructor, pk=pk)
    body = json.loads(request.body or b'{}')
    try:
        anio = int(body.get('anio') or date.today().year)
        fecha = date.fromisoformat((body.get('fecha') or '').strip())
        horas = round(float(body.get('horas') or 0), 2)
        razon = (body.get('razon') or '').strip()[:300]
        if horas <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'}, status=400)
    CompensatorioInstructorTomado.objects.create(instructor=inst, fecha=fecha, horas=horas, razon=razon)
    permiso, manual, total_manual = _inst_tomado_payload(inst, anio)
    return JsonResponse({'ok': True, 'permiso': permiso, 'manual': manual,
                         'total_manual': total_manual, 'total_tomado': round(permiso + total_manual, 2)})


@login_required
@require_POST
def compensatorio_instructor_tomado_del(request, tm_pk):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    t = get_object_or_404(CompensatorioInstructorTomado, pk=tm_pk)
    inst = t.instructor
    anio = t.fecha.year
    t.delete()
    permiso, manual, total_manual = _inst_tomado_payload(inst, anio)
    return JsonResponse({'ok': True, 'permiso': permiso, 'manual': manual,
                         'total_manual': total_manual, 'total_tomado': round(permiso + total_manual, 2)})



@login_required
def compensatorio_calculo_delete(request, pk):
    if not request.user.is_superuser:
        messages.error(request, "No tiene permiso para eliminar registros.")
        return redirect("reloj_compensatorio_calculo_list")
    obj = get_object_or_404(CompensatorioCalculo, pk=pk)
    if request.method == "POST":
        obj.delete()
        messages.success(request, "Registro eliminado.")
        return redirect("reloj_compensatorio_calculo_list")
    return render(request, "reloj/confirm_delete.html", {
        "obj": obj, "titulo": "Eliminar cálculo compensatorio"
    })


# ─────────────────────────────────────────────────────────────
# Reporte de Permisos Mensual
# ─────────────────────────────────────────────────────────────

_CARGOS_EXCLUIDOS_TARDE = ('hora', 'vigilante')

# date.weekday() (0=Lunes .. 6=Domingo) → código usado en dias_laborables
_WEEKDAY_COD = {0: 'L', 1: 'M', 2: 'X', 3: 'J', 4: 'V', 5: 'S', 6: 'D'}
_DIAS_LABORABLES_DEFAULT = {'L', 'M', 'X', 'J', 'V'}


def _parse_dias_laborables(valor: str) -> set:
    """Convierte 'L,M,X,J,V' → {'L','M','X','J','V'}. Vacío → default L-V."""
    if not valor:
        return set(_DIAS_LABORABLES_DEFAULT)
    cods = {c.strip().upper() for c in valor.split(',') if c.strip()}
    return cods or set(_DIAS_LABORABLES_DEFAULT)


CAMPOS_PERMISO = [
    ('compensatorio_dias', 'Compensatorio', '#D0CECE'),
    ('ausencias_dias',     'No Pagado',     '#00FFFF'),
    ('otro_pagado_dias',   'Otro Pagado',   '#D0CECE'),
    ('vacaciones_dias',    'Vacaciones',    '#92D050'),
    ('enfermedad_dias',         'Enfermedad',                        '#FF33CC'),
    ('enfermedad_incapacidad',  'Enfermedad/Incapacidad',            '#FF33CC'),
    ('enfermedad_maternidad',   'Enfermedad/Incapacidad Maternidad', '#FF66CC'),
    ('enfermedad_citamedica',   'Enfermedad/Cita médica',            '#FF99DD'),
    ('enfermedad_consulta',     'Enfermedad/Consulta médica',        '#FFBBEE'),
    ('pct25_dias',         '25%',           '#FFFFB7'),
    ('pct50_dias',         '50%',           '#FFFF65'),
    ('pct75_dias',         '75%',           '#FFFF05'),
    ('pct100_dias',        '100%',          '#EFDC25'),
]


_TARDE_REGLAS_DEFAULT = [
    {'min': 11, 'max': 30, 'horas': 0.5},
    {'min': 31, 'max': 60, 'horas': 1.0},
]


def _rebaja_por_dia(minutos: int, reglas=None) -> float:
    """Horas rebajadas según los minutos de tardanza (total del mes).

    Dentro de los tramos configurados se toma el más alto cuyo 'min' se alcanza
    (11–30 → 0.5 h, 31–60 → 1 h).

    <--- hecho por claude code: pasado el último tramo ya NO se queda plano en 1 h:
    se rebaja UNA HORA POR CADA 60 MINUTOS COMPLETOS y los minutos sueltos no
    suman (334 min → 5 h, no 6). Antes cualquier acumulado, por grande que fuera,
    rebajaba lo mismo que 31 minutos.
    """
    reglas = reglas or _TARDE_REGLAS_DEFAULT
    try:
        minutos = int(minutos or 0)
    except (TypeError, ValueError):
        return 0.0

    ordenadas = sorted(
        [r for r in reglas if str(r.get('min', '')).strip() != ''],
        key=lambda x: int(x.get('min', 0)))

    horas = 0.0
    for rg in ordenadas:
        try:
            if minutos >= int(rg.get('min', 0)):
                horas = float(rg.get('horas', 0))
        except (TypeError, ValueError):
            continue

    # Por encima del último tramo: 1 hora por cada 60 minutos cumplidos.
    if ordenadas:
        try:
            tope = int(ordenadas[-1].get('max') or 0)
        except (TypeError, ValueError):
            tope = 0
        if tope and minutos > tope:
            # max() para que nunca rebaje menos que el propio tramo
            horas = max(horas, float(minutos // 60))
    return horas


# <--- hecho por claude code: crea la fila mensual COPIANDO la jornada del mes anterior
# (horas diarias, días laborables y comentario de horario). Antes cada mes nuevo volvía
# al default 8.0 y había que reconfigurarlo a mano; y un permiso por horas registrado
# con el divisor equivocado calculaba mal los días.
def _mensual_get_or_create(emp_code, mes, nombre=''):
    obj, created = ReportePermisoMensual.objects.get_or_create(
        emp_code=emp_code, mes=mes,
        defaults={'nombre_empleado': nombre or emp_code})
    if created:
        prev = (ReportePermisoMensual.objects
                .filter(emp_code=emp_code, mes__lt=mes)
                .order_by('-mes').first())
        if prev:
            obj.horas_diarias_laboradas = prev.horas_diarias_laboradas
            obj.dias_laborables = prev.dias_laborables
            obj.horario_comentario = prev.horario_comentario
            obj.save(update_fields=['horas_diarias_laboradas', 'dias_laborables', 'horario_comentario'])
    return obj


@login_required
@_reloj_ver_required('reporte')
def permiso_reporte_list(request):
    import calendar as _cal
    from datetime import date as _date

    hoy = _date.today()
    mes_str = request.GET.get('mes', hoy.strftime('%Y-%m'))
    try:
        year, month = map(int, mes_str.split('-'))
        mes_inicio = _date(year, month, 1)
    except Exception:
        mes_inicio = hoy.replace(day=1)
        mes_str = mes_inicio.strftime('%Y-%m')

    ultimo_dia = _cal.monthrange(mes_inicio.year, mes_inicio.month)[1]
    mes_fin = _date(mes_inicio.year, mes_inicio.month, ultimo_dia)

    # Maestros por hora (tabla de horas variable) — excluye a Gilma Lorenzo (9)
    from django.db.models import Sum as _SumMH
    from reloj.models import EmployeeScheduleAssignment as _ESA
    maestro_hora_codes = set(
        _ESA.objects
        .filter(activo=True, template__nombre__icontains='maestro por hora')
        .exclude(emp_code='9')
        .values_list('emp_code', flat=True)
    )
    mh_totales = {
        str(r['emp_code']): round(float(r['t'] or 0), 2)
        for r in MaestroHoraDia.objects.filter(
            emp_code__in=maestro_hora_codes
        ).values('emp_code').annotate(t=_SumMH('horas'))
    }
    # Total del MES: suma de las horas de cada día laborable que cae en el mes
    from datetime import timedelta as _td2
    _mh_dias = {}  # {emp: {weekday: horas}}
    for d in MaestroHoraDia.objects.filter(emp_code__in=maestro_hora_codes):
        _mh_dias.setdefault(str(d.emp_code), {})[d.weekday] = float(d.horas)
    mh_total_mes = {}
    for ec_m, wd_h in _mh_dias.items():
        tot, dd = 0.0, mes_inicio
        while dd <= mes_fin:
            tot += wd_h.get(dd.weekday(), 0)  # solo días con horas (laborables)
            dd += _td2(days=1)
        mh_total_mes[ec_m] = round(tot, 2)

    # <--- hecho por claude code: SÁBADOS ESPECIALES. Solo para maestros por hora:
    # suma las horas de cada sábado especial del mes al que estén ASIGNADOS.
    mh_sabados = {ec: 0.0 for ec in maestro_hora_codes}
    if maestro_hora_codes:
        _sabs = {s.id: float(s.horas or 0)
                 for s in SabadoEspecial.objects.filter(fecha__gte=mes_inicio, fecha__lte=mes_fin)}
        if _sabs:
            for a in SabadoAsignacion.objects.filter(sabado_id__in=_sabs.keys(),
                                                     emp_code__in=maestro_hora_codes):
                ec_s = str(a.emp_code)
                mh_sabados[ec_s] = round(mh_sabados.get(ec_s, 0.0) + _sabs.get(a.sabado_id, 0.0), 2)
            for ec_s, h_s in mh_sabados.items():
                if h_s and ec_s in mh_total_mes:
                    mh_total_mes[ec_s] = round(mh_total_mes[ec_s] + h_s, 2)

    # Restar las horas de los permisos NO PAGADO del total mensual del maestro por hora
    if maestro_hora_codes:
        _np = (PermisoReporte.objects
               .filter(emp_code__in=maestro_hora_codes, tipo='ausencias_dias',
                       fecha__gte=mes_inicio, fecha__lte=mes_fin)
               .values('emp_code').annotate(h=_SumMH('horas')))
        for r in _np:
            ec_np = str(r['emp_code'])
            if ec_np in mh_total_mes:
                mh_total_mes[ec_np] = round(max(0.0, mh_total_mes[ec_np] - float(r['h'] or 0)), 2)

    # Reglas configurables de rebaja por tardanza
    _tarde_reglas = RelojConfigGlobal.get().tarde_reglas or _TARDE_REGLAS_DEFAULT

    empleados = []
    # {emp_code: [minutos_tarde_por_dia, ...]}
    tarde_por_dia_map: dict = {}
    error_sql = None

    # Días laborables configurados por empleado para este mes (controla qué
    # marcas tardías cuentan: una marca en un día no laborable se ignora).
    dias_lab_map = {
        r.emp_code: _parse_dias_laborables(r.dias_laborables)
        for r in ReportePermisoMensual.objects.filter(mes=mes_inicio)
    }

    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute("""
                SELECT
                    CAST(e.emp_code AS VARCHAR(20))         AS emp_code,
                    e.first_name + ' ' + ISNULL(e.last_name,'') AS nombre,
                    ISNULL(p.position_name, '')              AS cargo
                FROM dbo.personnel_employee e
                LEFT JOIN dbo.personnel_position p
                       ON p.id = TRY_CONVERT(INT, e.position_id)
                ORDER BY e.last_name, e.first_name
            """)
            for code, nombre, cargo in cursor.fetchall():
                empleados.append({
                    'emp_code': (code or '').strip(),
                    'nombre':   (nombre or '').strip(),
                    'cargo':    (cargo or '').strip(),
                })

        # Empleados con plantillas excluidas (asistentes especiales y maestros por hora)
        from reloj.models import EmployeeScheduleAssignment
        excluir_codes = set(
            EmployeeScheduleAssignment.objects.filter(activo=True).filter(
                models.Q(template__nombre__icontains='horario especial asistentes') |
                models.Q(template__nombre__icontains='maestro')
            ).values_list('emp_code', flat=True)
        )

        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute(f"""
                SELECT
                    CAST(e.emp_code AS VARCHAR(20))             AS emp_code,
                    ISNULL(p.position_name, '')                  AS cargo,
                    CONVERT(DATE, t.punch_time)                  AS fecha,
                    DATEDIFF(MINUTE,'07:00:00',
                        MIN(CAST(t.punch_time AS TIME)))          AS minutos_tarde
                FROM dbo.personnel_employee e
                LEFT JOIN dbo.personnel_position p
                       ON p.id = TRY_CONVERT(INT, e.position_id)
                INNER JOIN dbo.iclock_transaction t
                        ON t.emp_code = e.emp_code
                       AND CONVERT(DATE, t.punch_time) BETWEEN '{mes_inicio}' AND '{mes_fin}'
                GROUP BY e.emp_code, p.position_name, CONVERT(DATE, t.punch_time)
                HAVING MIN(CAST(t.punch_time AS TIME)) >= '07:01:00'
                   AND MIN(CAST(t.punch_time AS TIME)) <= '08:00:00'
                ORDER BY e.emp_code, CONVERT(DATE, t.punch_time)
            """)
            for code, cargo, _fecha, mins in cursor.fetchall():
                ec = (code or '').strip()
                cargo_l = (cargo or '').lower()
                if any(exc in cargo_l for exc in _CARGOS_EXCLUIDOS_TARDE):
                    continue
                if ec in excluir_codes:
                    continue
                # Solo contar la tardanza si el día es laborable para el empleado.
                dias_lab = dias_lab_map.get(ec, _DIAS_LABORABLES_DEFAULT)
                if _fecha is not None and _WEEKDAY_COD.get(_fecha.weekday()) not in dias_lab:
                    continue
                tarde_por_dia_map.setdefault(ec, []).append(int(mins or 0))

    except Exception as exc:
        error_sql = str(exc)

    # ── Marca de ENTRADA (primera marca) por empleado/día del mes (para el bono) ──
    entrada_por_dia_map = {}
    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute(f"""
                SELECT CAST(e.emp_code AS VARCHAR(20)),
                       CONVERT(DATE, t.punch_time),
                       CONVERT(VARCHAR(5), MIN(CAST(t.punch_time AS TIME)), 108)
                FROM dbo.personnel_employee e
                INNER JOIN dbo.iclock_transaction t
                        ON t.emp_code = e.emp_code
                       AND CONVERT(DATE, t.punch_time) BETWEEN '{mes_inicio}' AND '{mes_fin}'
                GROUP BY e.emp_code, CONVERT(DATE, t.punch_time)
                ORDER BY e.emp_code, CONVERT(DATE, t.punch_time)
            """)
            for code, _f, hhmm in cursor.fetchall():
                ec = (code or '').strip()
                entrada_por_dia_map.setdefault(ec, []).append((_f, hhmm))
    except Exception:
        pass

    # ── Entrada NOCTURNA de vigilantes (primera marca >= 17:00) para el bono ──
    vigil_codes = {e['emp_code'] for e in empleados if 'vigilan' in (e['cargo'] or '').lower()}
    vigil_entrada_map = {}
    if vigil_codes:
        _vin = _sql_codigos(vigil_codes)  # <--- hecho por claude code (seguridad 05-nov-2026)
        try:
            with connections['zkbio_sqlserver'].cursor() as cursor:
                cursor.execute(f"""
                    SELECT CAST(t.emp_code AS VARCHAR(20)),
                           CONVERT(DATE, t.punch_time),
                           CONVERT(VARCHAR(5), MIN(CAST(t.punch_time AS TIME)), 108)
                    FROM dbo.iclock_transaction t
                    WHERE CAST(t.emp_code AS VARCHAR(20)) IN ({_vin})
                      AND CONVERT(DATE, t.punch_time) BETWEEN '{mes_inicio}' AND '{mes_fin}'
                      AND CAST(t.punch_time AS TIME) >= '17:00:00'
                    GROUP BY t.emp_code, CONVERT(DATE, t.punch_time)
                    ORDER BY t.emp_code, CONVERT(DATE, t.punch_time)
                """)
                for code, _f, hhmm in cursor.fetchall():
                    vigil_entrada_map.setdefault(str(code).strip(), []).append((_f, hhmm))
        except Exception:
            pass

    registros_db = {
        r.emp_code: r
        for r in ReportePermisoMensual.objects.filter(mes=mes_inicio)
    }

    # Sumar horas por emp_code+tipo para mostrar en la tabla principal
    from django.db.models import Sum as _Sum
    from decimal import Decimal as _Dec
    _SUBTIPO_PARENT = {'enfermedad_incapacidad': 'enfermedad_dias',
                       'enfermedad_maternidad':  'enfermedad_dias',
                       'enfermedad_citamedica':  'enfermedad_dias',
                       'enfermedad_consulta':    'enfermedad_dias'}
    horas_agg: dict = {}
    for item in (PermisoReporte.objects
                 .filter(fecha__range=(mes_inicio, mes_fin), horas__isnull=False)
                 .values('emp_code', 'tipo')
                 .annotate(total_h=_Sum('horas'))):
        ec = (item['emp_code'] or '').strip()
        tipo = _SUBTIPO_PARENT.get(item['tipo'], item['tipo'])
        horas_agg.setdefault(ec, {})
        horas_agg[ec][tipo] = horas_agg[ec].get(tipo, _Dec('0')) + item['total_h']

    rows = []
    for emp in empleados:
        ec = emp['emp_code']
        if str(ec) == '9':   # Gilma Lorenzo (Administración) — fuera de permisos
            continue
        cargo_l = emp['cargo'].lower()
        excluido = any(exc in cargo_l for exc in _CARGOS_EXCLUIDOS_TARDE) or ec in excluir_codes
        lista_mins = tarde_por_dia_map.get(ec, [])

        minutos_tarde = sum(lista_mins) if not excluido else None
        # La rebaja se calcula sobre el TOTAL del mes (no por día): 11–30 → 0.5h, 31–60 → 1h.
        horas_rebaja = _rebaja_por_dia(sum(lista_mins), _tarde_reglas) if not excluido else None

        nombre = emp['nombre']
        partes = nombre.rsplit(' ', 1)
        nombre_sort = (partes[-1] + ' ' + partes[0]).lower() if len(partes) > 1 else nombre.lower()

        rows.append({
            'emp_code':     ec,
            'nombre':       nombre,
            'nombre_sort':  nombre_sort,
            'cargo':        emp['cargo'],
            'r':            registros_db.get(ec),
            'horas_map':    horas_agg.get(ec, {}),
            'minutos_tarde':  minutos_tarde,
            'horas_rebaja':   horas_rebaja,
            'excluido_tarde': excluido,
            'es_maestro_hora': ec in maestro_hora_codes,
            'mh_total':        mh_totales.get(ec, 0),
            'mh_total_mes':    mh_total_mes.get(ec, 0),
            'mh_sabados':      mh_sabados.get(ec, 0),   # <--- hecho por claude code
            'grupo': ('maestro' if ec in maestro_hora_codes
                      else 'vigilante' if 'vigilan' in cargo_l  # 'Vigilancia' → sección Vigilancia (abajo)
                      else 'general'),
        })

    _DIAS_SEMANA = [('L','Lun'),('M','Mar'),('X','Mié'),('J','Jue'),('V','Vie'),('S','Sáb'),('D','Dom')]
    rows_general   = [r for r in rows if r['grupo'] == 'general']
    rows_maestro   = [r for r in rows if r['grupo'] == 'maestro']
    rows_vigilante = [r for r in rows if r['grupo'] == 'vigilante']

    # Sub-tabs del tab general según las horas diarias laboradas (8.0 vs 8.8)
    def _hdl(row):
        reg = row.get('r')
        try:
            return float(reg.horas_diarias_laboradas) if reg else 8.0
        except Exception:
            return 8.0
    rows_general_88 = [r for r in rows_general if _hdl(r) == 8.8]
    rows_general_80 = [r for r in rows_general if _hdl(r) != 8.8]

    # ── Tab Tiempo receso (mensual): marcas de almuerzo de empleados 07:00–15:48 ──
    receso = _receso_compute(mes_inicio, mes_fin)
    receso['mes'] = mes_inicio

    # ── Tab Bono por Asistencia: cálculo automático según reglas ──
    from .models import BonoConfig, BonoReglaExtra, BonoHorarioEmpleado
    bcfg = BonoConfig.get()
    reglas_extra = list(BonoReglaExtra.objects.filter(activa=True))
    # Horarios especiales por empleado/día (maestros por hora): {(emp, weekday): min}
    _horario_esp = {}
    for he in BonoHorarioEmpleado.objects.filter(activa=True):
        _horario_esp[(str(he.emp_code), he.weekday)] = he.hora.hour * 60 + he.hora.minute
    CAMPOS_PERMISO_MAP = {c: l for c, l, _ in CAMPOS_PERMISO}
    # No Pagado (ausencias) y Compensatorio NUNCA hacen perder el bono.
    _BONO_NO_PIERDE = {'ausencias_dias', 'compensatorio_dias'}
    # Tipos de permiso elegibles para reglas extra (excluye los que nunca pierden)
    _CAMPOS_BONO = ['otro_pagado_dias', 'vacaciones_dias', 'enfermedad_dias',
                    'pct25_dias', 'pct50_dias', 'pct75_dias', 'pct100_dias']

    def _hm(hhmm):
        try:
            h, m = hhmm.split(':'); return int(h) * 60 + int(m)
        except Exception:
            return None
    _lim_min = bcfg.hora_limite.hour * 60 + bcfg.hora_limite.minute
    _extra_horas = [(r.hora.hour * 60 + r.hora.minute) for r in reglas_extra if r.tipo == 'hora' and r.hora]
    _extra_permisos = [r.permiso_tipo for r in reglas_extra if r.tipo == 'permiso' and r.permiso_tipo]
    _hora_activa = bcfg.regla_hora_activa or bool(_extra_horas)
    _base_cands = ([_lim_min] if bcfg.regla_hora_activa else []) + _extra_horas
    _base_lim = min(_base_cands) if _base_cands else None
    # <--- hecho por claude code: tope DURO de entrada (07:00). Una marca >= a esta hora
    # hace perder el bono de inmediato (sin tolerancia). Solo con la regla de hora activa
    # y solo sobre el límite global (no toca horarios especiales ni vigilancia).
    _hard_lim = (bcfg.hora_perdida_auto.hour * 60 + bcfg.hora_perdida_auto.minute) if bcfg.regla_hora_activa else None

    _lim_vig1 = bcfg.hora_vigilancia.hour * 60 + bcfg.hora_vigilancia.minute      # turno 19:00
    _lim_vig2 = bcfg.hora_vigilancia_2.hour * 60 + bcfg.hora_vigilancia_2.minute  # turno 00:00
    _SPLIT_VIG = 21 * 60  # entradas antes de 21:00 = turno tarde; después = turno noche
    _intentos_tarde = bcfg.intentos_tarde or 0  # entradas tarde toleradas; pierde al siguiente

    # ── Días sin la marca de entrada o de salida ──
    # <--- hecho por claude code: MISMO criterio que los tabs "No marcó entrada/salida":
    # se compara la primera/última marca del día contra el horario asignado. No sirve
    # contar marcas (un día normal son 2 y con receso son 4). Esta regla NO tolera nada.
    marca_falta_map = {}
    if bcfg.regla_marca_faltante:
        _tope_mf = min(mes_fin, hoy)
        try:
            with connections['zkbio_sqlserver'].cursor() as cursor:
                cursor.execute(f"""
                    SELECT CAST(emp_code AS VARCHAR(20)),
                           CONVERT(DATE, punch_time),
                           MIN(CONVERT(VARCHAR(5), CAST(punch_time AS TIME), 108)),
                           MAX(CONVERT(VARCHAR(5), CAST(punch_time AS TIME), 108))
                    FROM dbo.iclock_transaction
                    WHERE punch_time >= '{mes_inicio}'
                      AND punch_time < DATEADD(DAY, 1, '{_tope_mf}')
                    GROUP BY CAST(emp_code AS VARCHAR(20)), CONVERT(DATE, punch_time)
                    ORDER BY CONVERT(DATE, punch_time)
                """)
                _cache_hor = {}
                for code, _f, _prim, _ult in cursor.fetchall():
                    ec = (code or '').strip()
                    ent, sal = _horario_del_dia(ec, _f, _cache_hor)
                    if not ent or not sal:          # ese día no trabaja / sin horario
                        continue
                    mp, mu = _hm(_prim), _hm(_ult)
                    if mp is None or mu is None:
                        continue
                    lim_e = (ent.hour * 60 + ent.minute) + TOLERANCIA_MARCA_MIN
                    lim_s = (sal.hour * 60 + sal.minute) - TOLERANCIA_MARCA_MIN
                    if mp > lim_e:
                        marca_falta_map.setdefault(ec, []).append(
                            {'fecha': _f.strftime('%Y-%m-%d'), 'hora': _prim, 'falta': 'entrada'})
                    if mu < lim_s and _f < hoy:
                        marca_falta_map.setdefault(ec, []).append(
                            {'fecha': _f.strftime('%Y-%m-%d'), 'hora': _ult, 'falta': 'salida'})
        except Exception:
            pass

    # Otro Pagado REAL (excluye Compensatorio): el compensatorio NO hace perder el bono,
    # pero el otro pagado normal sí. (Compensatorio se suma a otro_pagado_dias en el
    # mensual, así que lo recalculamos directo desde PermisoReporte por tipo.)
    _otro_real_map = {}
    for _p in (PermisoReporte.objects
               .filter(tipo='otro_pagado_dias', fecha__gte=mes_inicio, fecha__lte=mes_fin)
               .values('emp_code').annotate(d=_SumMH('dias'))):
        _otro_real_map[str(_p['emp_code'])] = float(_p['d'] or 0)

    # <--- hecho por claude code (pedido 01-sep-2026): un día CUBIERTO por un permiso
    # registrado NO se evalúa por marcas (tarde / tope 07:00 / falta de marca): el permiso
    # justifica la entrada de ese día. Que el bono se pierda o no lo deciden las reglas POR
    # TIPO de permiso (Compensatorio y No Pagado están exentos; Vacaciones solo pierde si
    # hay una regla extra activa para ese tipo).
    from datetime import timedelta as _td_bono
    _permiso_dia_map = {}
    for _p in PermisoReporte.objects.filter(fecha__lte=mes_fin,
                                            fecha__gte=mes_inicio - _td_bono(days=45)):
        _fin_p = min(_p.fecha_fin or _p.fecha, mes_fin)
        _d = max(_p.fecha, mes_inicio) if _fin_p >= mes_inicio else None
        while _d is not None and _d <= _fin_p:
            _permiso_dia_map.setdefault(str(_p.emp_code), set()).add(_d.strftime('%Y-%m-%d'))
            _d += _td_bono(days=1)

    def _fkey_bono(f):
        return f.strftime('%Y-%m-%d') if hasattr(f, 'strftime') else str(f)

    # <--- hecho por claude code: "permiso especial" por empleado (autorizado por Dirección):
    # exime las reglas de MARCAS de entrada y/o salida. Las reglas por tipo de permiso siguen.
    from .models import BonoExencionEmpleado
    _exencion_map = {str(e.emp_code): e for e in BonoExencionEmpleado.objects.filter(activa=True)}

    bono_rows = []
    for row in rows:
        ec = row['emp_code']
        _exc = _exencion_map.get(str(ec))
        es_mh = ec in maestro_hora_codes
        es_vig = 'vigilan' in (row['cargo'] or '').lower()
        r = row['r']
        dias_perdida = []   # <--- hecho por claude code: entradas >= tope duro (07:00)
        if es_vig:
            # Vigilantes: turno nocturno; se usa la entrada de la noche (>=17:00)
            marcas = vigil_entrada_map.get(ec, [])
            marcas_fmt = [{'fecha': f, 'hora': hh} for f, hh in marcas]
            dias_tarde = []
            if bcfg.regla_vigilancia and not (_exc and _exc.exento_entrada):
                for f, hh in marcas:
                    m = _hm(hh)
                    if m is None:
                        continue
                    if _fkey_bono(f) in _permiso_dia_map.get(str(ec), ()):  # día con permiso
                        continue
                    # turno según hora: antes de 21:00 = 19:00 (lím 18:45); si no = 00:00 (lím 23:45)
                    limit_v = _lim_vig1 if m < _SPLIT_VIG else _lim_vig2
                    if m > limit_v:
                        dias_tarde.append({'fecha': f, 'hora': hh})
        else:
            marcas = entrada_por_dia_map.get(ec, [])
            marcas_fmt = [{'fecha': f, 'hora': hh} for f, hh in marcas]
            # Días tardíos: entrada después de la hora límite del día.
            # Maestros por hora: solo se evalúan los días con horario especial definido.
            dias_tarde = []
            if _hora_activa and not (_exc and _exc.exento_entrada):
                for f, hh in marcas:
                    m = _hm(hh)
                    if m is None:
                        continue
                    if _fkey_bono(f) in _permiso_dia_map.get(str(ec), ()):  # día con permiso
                        continue
                    wd = f.weekday()
                    if (ec, wd) in _horario_esp:
                        limit_day = _horario_esp[(ec, wd)]; hard_day = None
                    elif es_mh:
                        limit_day = None; hard_day = None  # maestro por hora sin horario especial ese día
                    else:
                        limit_day = _base_lim; hard_day = _hard_lim
                    # La marca EXACTA a la hora límite (p. ej. 06:59) ya cuenta como
                    # intento tarde. Se toleran `intentos_tarde`; al siguiente, pierde.
                    # PERO una marca >= al tope duro (07:00) pierde de inmediato.
                    if limit_day is not None and m >= limit_day:
                        if hard_day is not None and m >= hard_day:
                            dias_perdida.append({'fecha': f, 'hora': hh})
                        else:
                            dias_tarde.append({'fecha': f, 'hora': hh})
        # Tipos de permiso que afectan el bono
        tipos = []
        otro = _otro_real_map.get(str(ec), 0.0)  # otro pagado SIN compensatorio
        enf = float(r.enfermedad_dias) if r else 0
        if bcfg.regla_otro_pagado and otro > 0:
            tipos.append('Otro Pagado')
        if bcfg.regla_enfermedad and enf > 0:
            tipos.append('Enfermedad')
        # Reglas extra por tipo de permiso
        for pt in _extra_permisos:
            if pt in _BONO_NO_PIERDE or pt in ('otro_pagado_dias', 'enfermedad_dias'):
                continue  # No Pagado y Compensatorio nunca pierden; otros dos ya contados
            val = float(getattr(r, pt, 0) or 0) if r else 0
            if val > 0:
                tipos.append(CAMPOS_PERMISO_MAP.get(pt, pt))
        # <--- hecho por claude code: falta de marca — pierde de inmediato, sin tolerancia
        marcas_falta = [x for x in marca_falta_map.get(ec, [])
                        if x['fecha'] not in _permiso_dia_map.get(str(ec), ())
                        and not (_exc and _exc.exento_entrada and x['falta'] == 'entrada')
                        and not (_exc and _exc.exento_salida and x['falta'] == 'salida')]
        if marcas_falta:
            tipos.append('Falta de marca')
        # <--- hecho por claude code: entrada >= tope duro (07:00) → pierde sin tolerancia
        if dias_perdida:
            tipos.append('Entrada ≥ ' + bcfg.hora_perdida_auto.strftime('%H:%M'))
        # dias_tarde solo se llena cuando la regla aplicable está activa.
        # Se toleran `intentos_tarde` entradas tardías; pierde a partir de la siguiente.
        # Cualquier entrada >= tope duro (dias_perdida vía `tipos`) también pierde.
        pierde_auto = bool(tipos) or (len(dias_tarde) > _intentos_tarde)
        override = (r.bono_override if r else '') or ''
        if override == 'si':
            pierde = True
        elif override == 'no':
            pierde = False
        else:
            pierde = pierde_auto
        bono_rows.append({
            'emp_code': row['emp_code'], 'nombre': row['nombre'], 'nombre_sort': row['nombre_sort'],
            'cargo': row['cargo'], 'marcas': marcas_fmt, 'n_marcas': len(marcas_fmt),
            'dias_tarde': dias_tarde, 'n_tarde': len(dias_tarde), 'tipos': tipos,
            'dias_perdida': dias_perdida, 'n_perdida': len(dias_perdida),
            # <--- hecho por claude code: días sin la marca de entrada o de salida
            'marcas_falta': marcas_falta, 'n_falta': len(marcas_falta),
            'pierde': pierde, 'pierde_auto': pierde_auto, 'override': override,
            'exencion': (_exc.nota or 'Permiso especial') if _exc else '',
        })

    # Catálogo de tipos de permiso para el modal "agregar regla"
    bono_tipos_permiso = [(c, CAMPOS_PERMISO_MAP[c]) for c in _CAMPOS_BONO]
    reglas_extra_ctx = [{
        'id': r.pk, 'tipo': r.tipo,
        'detalle': (dict(CAMPOS_PERMISO_MAP).get(r.permiso_tipo, r.permiso_tipo) if r.tipo == 'permiso'
                    else (r.hora.strftime('%H:%M') if r.hora else '')),
        'activa': r.activa,
    } for r in BonoReglaExtra.objects.all()]

    cfg = RelojConfigGlobal.get()
    ctx = {
        'rows':            rows,
        'rows_general':    rows_general,
        'rows_general_80': rows_general_80,
        'rows_general_88': rows_general_88,
        'rows_maestro':    rows_maestro,
        'rows_vigilante':  rows_vigilante,
        'receso':          receso,
        'mes':             mes_inicio,
        'mes_str':         mes_str,
        # <--- hecho por claude code: rango inicial del filtro de los tabs de marcas faltantes
        'mf_desde':        mes_inicio.isoformat(),
        'mf_hasta':        min(mes_fin, hoy).isoformat() if mes_fin >= mes_inicio else hoy.isoformat(),
        'campos_permiso':  CAMPOS_PERMISO,
        'puede_bono_override': _puede_bono_override(request.user),   # <--- hecho por claude code (01-oct-2026)
        # <--- hecho por claude code: para el modal de permiso en el tab de ausentes
        'razones': list(RazonPermiso.objects.filter(activo=True).values_list('texto', flat=True)),
        'error_sql':       error_sql,
        'can_delete':      _reloj_can(request.user, 'reporte', 'eliminar'),
        'dias_semana':     _DIAS_SEMANA,
        'dias_full':       [(c, l, i) for i, (c, l) in enumerate(_DIAS_SEMANA)],
        'horas_diarias_visible': cfg.horas_diarias_visible,
        'tarde_reglas':    _tarde_reglas,
        'maestro_hora_codes':    maestro_hora_codes,
        'mh_sabados':            mh_sabados,   # <--- hecho por claude code
        'bono_rows':       bono_rows,
        'bono_cfg':        bcfg,
        'bono_reglas_extra': reglas_extra_ctx,
        'bono_tipos_permiso': bono_tipos_permiso,
        'bono_horarios_esp': list(BonoHorarioEmpleado.objects.filter(activa=True)),
        'bono_exenciones':   list(BonoExencionEmpleado.objects.filter(activa=True)),
    }
    if _es_pdf(request):
        _sec = request.GET.get('sec')
        # sec=receso → PDF del tiempo de receso mensual
        if _sec == 'receso':
            ctx['sec'] = 'receso'
            ctx['receso_mes'] = mes_inicio
            return _reporte_pdf(request, 'reloj/pdf/calculo_pdf.html', ctx,
                                f'receso_mensual_{mes_str}.pdf')
        # sec=bono → lista de empleados que conservan el bono (solo nombres)
        if _sec == 'bono':
            ctx['bono_conservan'] = [b for b in bono_rows if not b['pierde']]
            # <--- hecho por claude code: mes SIGUIENTE para el subtítulo del PDF.
            # El bono se gana en el mes de la lista (mes seleccionado) y se paga al mes
            # siguiente → "de {mes seleccionado} para {mes siguiente}". Auto según el mes.
            from datetime import timedelta as _td
            ctx['mes_siguiente'] = (mes_inicio + _td(days=32)).replace(day=1)
            return _reporte_pdf(request, 'reloj/pdf/bono_pdf.html', ctx,
                                f'bono_asistencia_{mes_str}.pdf')
        # Reporte único agrupado: General (alfabético) → Maestros por hora → Vigilancia
        ctx['rows'] = rows_general + rows_maestro + rows_vigilante
        return _reporte_pdf(request, 'reloj/pdf/permiso_reporte_pdf.html', ctx,
                            f'permiso_mensual_{mes_str}.pdf')
    return render(request, 'reloj/permiso_reporte.html', ctx)


# ── Bono por Asistencia: reglas + override ──  <--- hecho por claude code
@login_required
@require_POST
def bono_reglas_save(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    from .models import BonoConfig
    body = json.loads(request.body or b'{}')
    cfg = BonoConfig.get()
    hora = (body.get('hora_limite') or '').strip()
    if hora:
        try:
            hh, mm = hora.split(':')
            cfg.hora_limite = time(int(hh), int(mm))
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Hora inválida'}, status=400)
    # <--- hecho por claude code: tope duro (07:00) — entrada que pierde el bono auto.
    hpa = (body.get('hora_perdida_auto') or '').strip()
    if hpa:
        try:
            hh, mm = hpa.split(':')
            cfg.hora_perdida_auto = time(int(hh), int(mm))
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Hora de pérdida inválida'}, status=400)
    cfg.regla_otro_pagado = bool(body.get('regla_otro_pagado'))
    cfg.regla_enfermedad = bool(body.get('regla_enfermedad'))
    cfg.regla_hora_activa = bool(body.get('regla_hora_activa'))
    cfg.regla_vigilancia = bool(body.get('regla_vigilancia'))
    # <--- hecho por claude code: regla de falta de marca
    cfg.regla_marca_faltante = bool(body.get('regla_marca_faltante'))
    for campo, attr in (('hora_vigilancia', 'hora_vigilancia'), ('hora_vigilancia_2', 'hora_vigilancia_2')):
        hv = (body.get(campo) or '').strip()
        if hv:
            try:
                hh, mm = hv.split(':')
                setattr(cfg, attr, time(int(hh), int(mm)))
            except ValueError:
                return JsonResponse({'ok': False, 'error': 'Hora vigilancia inválida'}, status=400)
    cfg.save()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def bono_regla_extra_add(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    from .models import BonoReglaExtra, ReportePermisoMensual  # noqa
    body = json.loads(request.body or b'{}')
    tipo = body.get('tipo')
    if tipo == 'permiso':
        pt = (body.get('permiso_tipo') or '').strip()
        if not pt:
            return JsonResponse({'ok': False, 'error': 'Falta el tipo de permiso'}, status=400)
        label = dict((c, l) for c, l, _ in CAMPOS_PERMISO).get(pt, pt)
        BonoReglaExtra.objects.create(tipo='permiso', permiso_tipo=pt,
                                      descripcion=f"Permiso: {label}")
    elif tipo == 'hora':
        hora = (body.get('hora') or '').strip()
        try:
            hh, mm = hora.split(':')
            t = time(int(hh), int(mm))
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Hora inválida'}, status=400)
        BonoReglaExtra.objects.create(tipo='hora', hora=t,
                                      descripcion=f"Entrada máx {hora}")
    else:
        return JsonResponse({'ok': False, 'error': 'Tipo inválido'}, status=400)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def bono_regla_extra_delete(request, pk):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    from .models import BonoReglaExtra
    BonoReglaExtra.objects.filter(pk=pk).delete()
    return JsonResponse({'ok': True})


def _puede_bono_override(user):
    """<--- hecho por claude code (01-oct-2026): superusuario o permiso Reloj "Bono – Ajuste manual"."""
    if user.is_superuser:
        return True
    perm = getattr(user, 'reloj_permiso', None)
    return bool(perm and perm.bono_ajuste_ver)


@login_required
@require_POST
def bono_override_set(request):
    """Override manual sobre el bono de un empleado/mes (superusuario o permiso bono_ajuste_ver)."""
    if not _puede_bono_override(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso para el ajuste manual del bono'}, status=403)
    from .models import ReportePermisoMensual
    body = json.loads(request.body or b'{}')
    emp = (body.get('emp_code') or '').strip()
    nombre = (body.get('nombre') or '').strip()
    mes_str = (body.get('mes') or '').strip()
    valor = (body.get('valor') or '').strip()
    if valor not in ('', 'si', 'no'):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'}, status=400)
    try:
        y, m = map(int, mes_str.split('-')[:2]); mes = date(y, m, 1)
    except (ValueError, AttributeError):
        return JsonResponse({'ok': False, 'error': 'Mes inválido'}, status=400)
    obj = _mensual_get_or_create(emp, mes, nombre)
    obj.bono_override = valor
    obj.save(update_fields=['bono_override'])
    return JsonResponse({'ok': True})


# ── Maestros por hora: tabla de horas (sin fecha) por mes ─────────────────────
def _mh_parse_mes(s):
    from datetime import date as _d
    y, m = map(int, (s or '').split('-'))
    return _d(y, m, 1)


def _mh_payload(emp_code, mes):
    qs = MaestroHoraEntrada.objects.filter(emp_code=emp_code, mes=mes).order_by('pk')
    entries = [{'pk': e.pk, 'horas': round(float(e.horas), 2), 'comentario': e.comentario or ''} for e in qs]
    total = round(sum(e['horas'] for e in entries), 2)
    return entries, total


@login_required
@require_POST
def receso_ajuste_set(request):
    """Ajuste manual del receso de un día (excepciones). Solo superuser."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo el superusuario puede ajustar el receso'}, status=403)
    from .models import RecesoAjuste
    body = json.loads(request.body or b'{}')
    emp_code = (body.get('emp_code') or '').strip()
    fecha_str = (body.get('fecha') or '').strip()
    m2 = (body.get('m2') or '').strip()[:5]
    m3 = (body.get('m3') or '').strip()[:5]
    try:
        fecha = date.fromisoformat(fecha_str)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Fecha inválida'}, status=400)
    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'Falta empleado'}, status=400)
    if not m2 or not m3:
        # Restaurar automático
        RecesoAjuste.objects.filter(emp_code=emp_code, fecha=fecha).delete()
        return JsonResponse({'ok': True, 'manual': False})
    import re as _re
    if not (_re.match(r'^\d{1,2}:\d{2}$', m2) and _re.match(r'^\d{1,2}:\d{2}$', m3)):
        return JsonResponse({'ok': False, 'error': 'Formato de hora inválido (HH:MM)'}, status=400)
    RecesoAjuste.objects.update_or_create(
        emp_code=emp_code, fecha=fecha, defaults={'m2': m2, 'm3': m3})
    return JsonResponse({'ok': True, 'manual': True})


# ── Horas por día de la semana (maestros por hora) ───────────────────────────
def _mh_dia_payload(emp_code):
    horas = {d.weekday: round(float(d.horas), 2)
             for d in MaestroHoraDia.objects.filter(emp_code=emp_code)}
    dias = {str(w): horas.get(w, 0) for w in range(7)}
    total = round(sum(horas.values()), 2)  # suma simple de las horas configuradas
    return dias, total


def _mh_total(emp_code):
    """Suma simple de las horas por día configuradas de un maestro por hora."""
    from django.db.models import Sum as _S
    return round(float(MaestroHoraDia.objects.filter(emp_code=emp_code)
                       .aggregate(t=_S('horas'))['t'] or 0), 2)


def _mh_horas_para_fecha(emp_code, fecha):
    """Horas que el maestro trabaja en el día de la semana de `fecha` (0 si no)."""
    d = MaestroHoraDia.objects.filter(emp_code=emp_code, weekday=fecha.weekday()).first()
    return round(float(d.horas), 2) if d else 0.0


def _es_maestro_hora(emp_code):
    """True si el emp_code es maestro por hora (plantilla, excluye Gilma/9)."""
    if str(emp_code) == '9':
        return False
    from reloj.models import EmployeeScheduleAssignment as _ESA
    return _ESA.objects.filter(
        emp_code=emp_code, activo=True,
        template__nombre__icontains='maestro por hora').exists()


@login_required
def maestro_dia_get(request):
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    emp_code = (request.GET.get('emp_code') or '').strip()
    dias, total = _mh_dia_payload(emp_code)
    return JsonResponse({'ok': True, 'dias': dias, 'total': total})


@login_required
@require_POST
def maestro_dia_set(request):
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    body = json.loads(request.body or b'{}')
    emp_code = (body.get('emp_code') or '').strip()
    horas_map = body.get('horas') or {}
    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'Falta empleado'}, status=400)
    for w in range(7):
        raw = horas_map.get(str(w), horas_map.get(w))
        try:
            h = round(float(raw), 2) if raw not in (None, '') else 0
        except (ValueError, TypeError):
            h = 0
        if h > 0:
            MaestroHoraDia.objects.update_or_create(
                emp_code=emp_code, weekday=w, defaults={'horas': h})
        else:
            MaestroHoraDia.objects.filter(emp_code=emp_code, weekday=w).delete()
    dias, total = _mh_dia_payload(emp_code)
    # Total del mes (suma de días laborables que caen en el mes indicado)
    total_mes = None
    try:
        mes = _mh_parse_mes(body.get('mes'))
        import calendar as _cal
        from datetime import timedelta as _td
        ud = _cal.monthrange(mes.year, mes.month)[1]
        wd_h = {int(k): float(v) for k, v in dias.items()}
        tot, dd = 0.0, mes
        while dd.day <= ud and dd.month == mes.month:
            tot += wd_h.get(dd.weekday(), 0)
            dd += _td(days=1)
        total_mes = round(tot, 2)
    except Exception:
        pass
    return JsonResponse({'ok': True, 'dias': dias, 'total': total, 'total_mes': total_mes})


@require_POST
@login_required
def permiso_rebaja_toggle(request):
    """AJAX: activa/desactiva horas_rebaja para un empleado en un mes."""
    from datetime import date as _d
    # <--- hecho por claude code (seguridad 05-nov-2026): cualquier usuario con sesión activaba la REBAJA salarial → Reporte – Editar
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return _reloj_json_403()
    emp_code = request.POST.get('emp_code', '').strip()
    mes_str  = request.POST.get('mes', '').strip()
    activa   = request.POST.get('activa') == '1'
    if not emp_code or not mes_str:
        return JsonResponse({'ok': False, 'error': 'Datos incompletos'})
    try:
        year, month = map(int, mes_str.split('-'))
        mes = _d(year, month, 1)
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Mes inválido'})
    # <--- hecho por claude code (seguridad 05-nov-2026): respeta el cierre del mes (como los permisos)
    if _permiso_mes_cerrado(mes, request.user):
        return JsonResponse({'ok': False, 'error': 'Este mes ya está cerrado (último día hábil a las 4:35 PM).'})
    obj = _mensual_get_or_create(emp_code, mes)
    obj.rebaja_activa = activa
    obj.save(update_fields=['rebaja_activa'])
    return JsonResponse({'ok': True, 'activa': activa})


@login_required
def permiso_reporte_set_campo(request):
    """AJAX: guarda el valor de un campo de permiso para un empleado/mes."""
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    # <--- hecho por claude code (seguridad 05-nov-2026): cualquier usuario con sesión cambiaba permisos/ausencias y pierde_bono → Reporte – Editar
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return _reloj_json_403()

    from datetime import date as _date

    emp_code  = (request.POST.get('emp_code') or '').strip()
    mes_str   = (request.POST.get('mes') or '').strip()
    campo     = (request.POST.get('campo') or '').strip()
    valor_str = (request.POST.get('valor') or '0').strip().replace(',', '.')

    campos_validos = {c[0] for c in CAMPOS_PERMISO} | {'pierde_bono'}
    if campo not in campos_validos:
        return JsonResponse({'ok': False, 'error': 'Campo inválido'})

    try:
        year, month = map(int, mes_str.split('-'))
        mes = _date(year, month, 1)
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Mes inválido'})
    # <--- hecho por claude code (seguridad 05-nov-2026): mismo cierre de mes que permiso_reporte_save (antes se saltaba por aquí)
    if _permiso_mes_cerrado(mes, request.user):
        return JsonResponse({'ok': False, 'error': 'Los permisos de este mes ya están cerrados (último día hábil a las 4:35 PM).'})

    try:
        if campo == 'pierde_bono':
            valor = valor_str.lower() in ('1', 'true', 'on', 'yes')
        else:
            valor = float(valor_str)
            if valor < 0:
                return JsonResponse({'ok': False, 'error': 'Valor debe ser >= 0'})
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})

    # Nombre desde SQL o registro existente
    nombre = ''
    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute("""
                SELECT e.first_name + ' ' + ISNULL(e.last_name,'')
                FROM dbo.personnel_employee e
                WHERE CAST(e.emp_code AS VARCHAR(20)) = %s
            """, [emp_code])
            row = cursor.fetchone()
            if row:
                nombre = (row[0] or '').strip()
    except Exception:
        pass

    obj = _mensual_get_or_create(emp_code, mes, nombre)
    if nombre and not obj.nombre_empleado:
        obj.nombre_empleado = nombre

    setattr(obj, campo, valor)
    obj.save()

    return JsonResponse({'ok': True, 'campo': campo, 'valor': str(valor)})


_ENFERMEDAD_SUBTYPES = {'enfermedad_incapacidad', 'enfermedad_maternidad',
                        'enfermedad_citamedica',  'enfermedad_consulta'}
_OTRO_PAGADO_SUBTYPES = {'compensatorio_dias'}

def _sync_permiso_mensual(emp_code, fecha, tipo, nombre=''):
    """Recalcula el total mensual para emp_code/mes/tipo desde PermisoReporte y guarda."""
    from datetime import date as _d
    from django.db.models import Sum
    mes = _d(fecha.year, fecha.month, 1)

    # Los subtipos de enfermedad suman al campo enfermedad_dias del mensual
    # Los subtipos de otro_pagado suman al campo otro_pagado_dias del mensual
    if tipo in _ENFERMEDAD_SUBTYPES:
        campo_mensual = 'enfermedad_dias'
    elif tipo in _OTRO_PAGADO_SUBTYPES:
        campo_mensual = 'otro_pagado_dias'
    else:
        campo_mensual = tipo

    if tipo in _ENFERMEDAD_SUBTYPES:
        total = PermisoReporte.objects.filter(
            emp_code=emp_code, fecha__year=fecha.year,
            fecha__month=fecha.month, tipo__in=_ENFERMEDAD_SUBTYPES | {'enfermedad_dias'},
        ).aggregate(t=Sum('dias'))['t'] or 0
    elif tipo in _OTRO_PAGADO_SUBTYPES:
        total = PermisoReporte.objects.filter(
            emp_code=emp_code, fecha__year=fecha.year,
            fecha__month=fecha.month, tipo__in=_OTRO_PAGADO_SUBTYPES | {'otro_pagado_dias'},
        ).aggregate(t=Sum('dias'))['t'] or 0
    else:
        total = PermisoReporte.objects.filter(
            emp_code=emp_code, fecha__year=fecha.year,
            fecha__month=fecha.month, tipo=tipo,
        ).aggregate(t=Sum('dias'))['t'] or 0

    obj = _mensual_get_or_create(emp_code, mes, nombre)
    setattr(obj, campo_mensual, total)
    obj.save()


@require_POST
@login_required
def permiso_reporte_save(request):
    """AJAX: crea o actualiza un PermisoReporte y sincroniza el resumen mensual."""
    from datetime import date as _d
    # <--- hecho por claude code (seguridad 05-nov-2026): cualquier usuario con sesión registraba/editaba permisos de cualquier emp_code → Reporte – Editar
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return _reloj_json_403()

    pk_str       = request.POST.get('pk', '').strip()
    emp_code     = request.POST.get('emp_code', '').strip()
    nombre       = request.POST.get('nombre', '').strip()
    fecha_str    = request.POST.get('fecha', '').strip()
    fecha_fin_str= request.POST.get('fecha_fin', '').strip()
    tipo         = request.POST.get('tipo', '').strip()
    dias_str     = request.POST.get('dias', '1').strip().replace(',', '.')
    horas_str    = request.POST.get('horas', '').strip().replace(',', '.')
    razon        = request.POST.get('razon', '').strip()
    comentario   = request.POST.get('comentario', '').strip()

    if not emp_code or not fecha_str or not tipo:
        return JsonResponse({'ok': False, 'error': 'Campos requeridos faltantes'})

    if tipo not in {c[0] for c in CAMPOS_PERMISO}:
        return JsonResponse({'ok': False, 'error': 'Tipo de permiso inválido'})

    try:
        fecha     = _d.fromisoformat(fecha_str)
        fecha_fin = _d.fromisoformat(fecha_fin_str) if fecha_fin_str else fecha
        if fecha_fin < fecha:
            fecha_fin = fecha
        # Cierre de mes: no se permiten permisos pasado el último día hábil 16:35
        if _permiso_mes_cerrado(fecha, request.user):
            return JsonResponse({'ok': False, 'error': 'Los permisos de este mes ya están cerrados (último día hábil a las 4:35 PM).'})
        horas = float(horas_str) if horas_str else None
        if dias_str:
            dias = float(dias_str)
        elif horas is not None:
            # Usar horas_diarias_laboradas del empleado para ese mes
            _mes_1 = fecha.replace(day=1)
            _cfg_emp = ReportePermisoMensual.objects.filter(
                emp_code=emp_code, mes=_mes_1
            ).values_list('horas_diarias_laboradas', flat=True).first()
            if _cfg_emp is None:
                # <--- hecho por claude code: mes sin fila aún → usar la jornada más reciente
                _cfg_emp = (ReportePermisoMensual.objects
                            .filter(emp_code=emp_code, mes__lt=_mes_1)
                            .order_by('-mes')
                            .values_list('horas_diarias_laboradas', flat=True).first())
            _divisor = float(_cfg_emp or 8.0)
            dias = round(horas / _divisor, 4)
        else:
            dias = 1.0
        # Maestros por hora:
        #  • Si el usuario escribió horas → permiso PARCIAL: respeta esas horas y
        #    calcula los días como fracción del día de ese maestro (horas/horas_del_día).
        #  • Si NO escribió horas → toma automáticamente el/los día(s) completo(s)
        #    según el horario configurado del rango fecha→fecha_fin.
        if _es_maestro_hora(emp_code):
            from datetime import timedelta as _td
            if horas is not None and horas > 0:
                hd_dia = _mh_horas_para_fecha(emp_code, fecha)
                dias = round(horas / hd_dia, 4) if hd_dia > 0 else 0.0
            else:
                total_h, ndias = 0.0, 0
                _d2 = fecha
                while _d2 <= fecha_fin:
                    hd = _mh_horas_para_fecha(emp_code, _d2)
                    if hd > 0:
                        total_h += hd
                        ndias += 1
                    _d2 += _td(days=1)
                if total_h > 0:
                    horas = round(total_h, 2)
                    dias = ndias
        # <--- hecho por claude code (26-nov-2026): DOCENTES → las vacaciones cuentan sábado y domingo (días calendario).
        # Solo con rango de fechas y sin horas escritas; los maestros por hora siguen con su horario.
        if (tipo == 'vacaciones_dias' and fecha_fin > fecha and not horas_str
                and not _es_maestro_hora(emp_code)
                and VacacionConfig.objects.filter(emp_code=emp_code, es_docente=True).exists()):
            dias = float((fecha_fin - fecha).days + 1)
        if dias < 0:
            return JsonResponse({'ok': False, 'error': 'Días debe ser >= 0'})
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Datos inválidos'})

    # Catálogo de razones: agrega la razón si es nueva
    if razon:
        RazonPermiso.objects.get_or_create(texto=razon[:200], defaults={'activo': True})

    if pk_str:
        try:
            obj = PermisoReporte.objects.get(pk=int(pk_str))
            # <--- hecho por claude code (seguridad 05-nov-2026): el resumen se sincroniza con el empleado DEL permiso, no con el emp_code que mande el navegador
            emp_code  = (obj.emp_code or emp_code)
            old_tipo  = obj.tipo
            old_fecha = obj.fecha
            obj.fecha = fecha; obj.fecha_fin = fecha_fin
            obj.tipo = tipo; obj.dias = dias; obj.horas = horas
            obj.razon = razon; obj.comentario = comentario
            obj.save()
            if old_tipo != tipo or old_fecha != fecha:
                _sync_permiso_mensual(emp_code, old_fecha, old_tipo, nombre)
        except (PermisoReporte.DoesNotExist, ValueError):
            return JsonResponse({'ok': False, 'error': 'Permiso no encontrado'})
    else:
        obj, _ = PermisoReporte.objects.update_or_create(
            emp_code=emp_code, fecha=fecha, tipo=tipo,
            defaults={'nombre_empleado': nombre, 'dias': dias, 'horas': horas,
                      'fecha_fin': fecha_fin,
                      'razon': razon, 'comentario': comentario,
                      'registrado_por': request.user},
        )

    _sync_permiso_mensual(emp_code, fecha, tipo, nombre)
    return JsonResponse({'ok': True, 'pk': obj.pk, 'dias': str(obj.dias),
                         'horas': str(obj.horas) if obj.horas is not None else None,
                         'tipo': tipo, 'razon': razon,
                         'fecha': obj.fecha.isoformat(),
                         'fecha_fin': obj.fecha_fin.isoformat() if obj.fecha_fin else None})


@require_POST
@login_required
def permiso_reporte_delete(request, pk):
    """AJAX: elimina un PermisoReporte y recalcula el resumen mensual."""
    u = request.user
    if not _reloj_can(u, 'reporte', 'eliminar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    try:
        obj = PermisoReporte.objects.get(pk=pk)
        emp_code = obj.emp_code
        fecha    = obj.fecha
        tipo     = obj.tipo
        nombre   = obj.nombre_empleado
        obj.delete()
        _sync_permiso_mensual(emp_code, fecha, tipo, nombre)
        return JsonResponse({'ok': True})
    except PermisoReporte.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Permiso no encontrado'})


@login_required
def permiso_list_mes(request):
    """AJAX GET: devuelve todos los PermisoReporte de un empleado en un mes."""
    from datetime import date as _date
    import calendar as _cal
    # <--- hecho por claude code (seguridad 05-nov-2026): permisos (fechas, razones) de cualquier emp_code con solo login → ver Reporte
    if not _reloj_can_ver(request.user, 'reporte'):
        return _reloj_json_403()

    emp_code = (request.GET.get('emp_code') or '').strip()
    mes_str  = (request.GET.get('mes') or '').strip()
    tipo_f   = (request.GET.get('tipo') or '').strip()

    try:
        year, month = map(int, mes_str.split('-'))
        mes_inicio  = _date(year, month, 1)
        ultimo_dia  = _cal.monthrange(year, month)[1]
        mes_fin     = _date(year, month, ultimo_dia)
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Mes inválido'})

    tipo_labels = {c[0]: c[1] for c in CAMPOS_PERMISO}

    qs = PermisoReporte.objects.filter(emp_code=emp_code, fecha__range=(mes_inicio, mes_fin))
    if tipo_f and tipo_f in tipo_labels:
        # enfermedad_dias agrupa también los subtipos incapacidad/cita médica
        if tipo_f == 'enfermedad_dias':
            qs = qs.filter(tipo__in=['enfermedad_dias', 'enfermedad_incapacidad',
                                     'enfermedad_maternidad', 'enfermedad_citamedica',
                                     'enfermedad_consulta'])
        elif tipo_f == 'otro_pagado_dias':
            qs = qs.filter(tipo__in=['otro_pagado_dias', 'compensatorio_dias'])
        else:
            qs = qs.filter(tipo=tipo_f)
    qs = qs.order_by('fecha', 'tipo')

    permisos = [
        {
            'pk':       p.pk,
            'fecha':    p.fecha.strftime('%d/%m/%Y'),
            'fecha_fin': p.fecha_fin.strftime('%d/%m/%Y') if p.fecha_fin else None,
            'fecha_iso': p.fecha.isoformat(),
            'tipo':     p.tipo,
            'label':    tipo_labels.get(p.tipo, p.tipo),
            'dias':     str(p.dias),
            'horas':    str(p.horas) if p.horas is not None else None,
            'razon':    p.razon or '',
        }
        for p in qs
    ]
    return JsonResponse({'ok': True, 'permisos': permisos})



# ─────────────────────────────────────────────────────────────
# VACACIONES
# ─────────────────────────────────────────────────────────────

def _years_of_service(fecha_inicio, hoy):
    years = hoy.year - fecha_inicio.year
    if (hoy.month, hoy.day) < (fecha_inicio.month, fecha_inicio.day):
        years -= 1
    return max(0, years)


def _dias_vacacion(es_docente, fecha_inicio, hoy, dias_fijos=None):
    # Caso especial: días fijos configurados manualmente (ignora todo lo demás)
    if dias_fijos is not None:
        return dias_fijos
    if not fecha_inicio:
        return 0
    years = _years_of_service(fecha_inicio, hoy)
    if years < 1:
        return 0
    if es_docente:
        return 60
    if years == 1:
        return 10
    if years == 2:
        return 12
    if years == 3:
        return 15
    return 20


def _dias_disponibles_calc(es_docente, dias_corresponden, dias_usados, hoy, es_caso_especial=False):
    """Días disponibles reales para docentes:
    - Los 5 días del año escolar (Feb-Nov) siempre se descuentan del total, aunque no se usen.
    - Feb-Nov: disponibles = max(0, 5 - usados)  [solo pueden tomar hasta 5 en este período]
    - Dic-Ene: disponibles = max(0, corresponden - max(5, usados))  [60 - al menos 5]
    - Caso especial (dias_fijos) y no docentes: corresponden - usados normalmente.
    """
    usados = float(dias_usados)
    corresponden = float(dias_corresponden)
    # Sin tope en 0: si se sobrepasa, se muestra el saldo en negativo.
    if es_docente and not es_caso_especial:
        if hoy.month not in (12, 1):
            return round(5.0 - usados, 2)
        else:
            return round(corresponden - max(5.0, usados), 2)
    return round(corresponden - usados, 2)


# <--- hecho por claude code: vacaciones proporcional (año actual) y acumulada (histórica)
def _dias360(d1, d2):
    """Días entre d1 y d2 con base 30 días/mes (método 30E/360).
    Todo día 31 se trata como 30, así ningún mes aporta más de 30 días."""
    dd1 = min(d1.day, 30)
    dd2 = min(d2.day, 30)
    return (d2.year - d1.year) * 360 + (d2.month - d1.month) * 30 + (dd2 - dd1)


def _tasa_vac_anual(k, es_docente, dias_fijos):
    """Días de vacación que se ganan en el año de servicio k (1-indexado)."""
    if dias_fijos is not None:
        return float(dias_fijos)
    if es_docente:
        return 60.0
    if k == 1:
        return 10.0
    if k == 2:
        return 12.0
    if k == 3:
        return 15.0
    return 20.0  # 4º año en adelante


def _add_years(d, n):
    try:
        return d.replace(year=d.year + n)
    except ValueError:  # 29 de febrero → 28
        return d.replace(year=d.year + n, day=28)


def _pos_escolar(d):
    """Posición de la fecha d dentro del año escolar (0 el 1 feb … 300 el 30 nov), 30 días/mes."""
    if d.month < 2:
        return 0
    if d.month > 11:
        return 300
    return min(300, (d.month - 2) * 30 + min(d.day, 30))


def _dias_escolar_docente(hoy, fecha_inicio=None):
    """Días transcurridos del año escolar del docente (1 feb → 30 nov), 30 días/mes, tope 300.
    Si el docente ingresó dentro de este mismo año escolar, cuenta desde su ingreso."""
    p_ini = 0
    if fecha_inicio and fecha_inicio.year == hoy.year and fecha_inicio.month >= 2:
        p_ini = _pos_escolar(fecha_inicio)
    return max(0, _pos_escolar(hoy) - p_ini)


def _vac_accrual(es_docente, fecha_inicio, hoy, dias_fijos, dias_corresponden):
    """Vacaciones con base 30 días/mes.
    Devuelve (proporcional_del_año_actual, acumulado_años_completos).
    - proporcional: solo lo ganado en el año en curso (se reinicia cada ciclo).
    - acumulado: suma de los años YA COMPLETOS (lo "viejo"); NO incluye el proporcional del año en curso.
    - No docente / caso especial: base 360 días/año, tasa por antigüedad (10/12/15/20 · fijos).
    - Docente: 60 días sobre el año escolar 1 feb → 30 nov = 300 días (30 días/mes).
    """
    if not fecha_inicio:
        return 0.0, float(dias_corresponden or 0)
    años = _years_of_service(fecha_inicio, hoy)
    completado = sum(_tasa_vac_anual(k, es_docente, dias_fijos) for k in range(1, años + 1))
    if es_docente and dias_fijos is None:
        # <--- hecho por claude code: docente = 60 días ÷ 300 (1 feb → 30 nov, 30 días/mes)
        proporcional = round(_dias_escolar_docente(hoy, fecha_inicio) / 300.0 * 60.0, 2)
    else:
        aniversario = _add_years(fecha_inicio, años)
        dias_periodo = max(0, min(_dias360(aniversario, hoy), 360))  # 30 días/mes, tope 360
        tasa_actual = _tasa_vac_anual(años + 1, es_docente, dias_fijos)
        proporcional = round(dias_periodo / 360.0 * tasa_actual, 2)
    return proporcional, round(float(completado), 2)


@login_required
@_reloj_ver_required('vacaciones')
def vacaciones_list(request):
    from django.db.models import Sum as _Sum
    hoy   = date.today()
    # <--- hecho por claude code: el año era fijo (siempre el actual) y no había forma
    # de consultar el anterior. Ahora se puede pasar ?anio=YYYY desde la pantalla.
    try:
        año = int(request.GET.get('anio') or hoy.year)
    except (TypeError, ValueError):
        año = hoy.year
    if not (2000 <= año <= hoy.year + 1):
        año = hoy.year
    fi    = date(año, 2, 1)
    ff    = date(año, 11, 30)

    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute("""
                SELECT CAST(emp_code AS VARCHAR(20)), first_name, last_name
                FROM dbo.personnel_employee
                ORDER BY last_name, first_name
            """)
            empleados_rows = cursor.fetchall()
    except Exception:
        empleados_rows = []

    configs = {str(c.emp_code): c for c in VacacionConfig.objects.all()}

    permisos_map = {
        str(p['emp_code']): float(p['dias_usados'] or 0)
        for p in PermisoReporte.objects.filter(
            tipo='vacaciones_dias',
            fecha__gte=fi,
            fecha__lte=ff,
        ).values('emp_code').annotate(dias_usados=_Sum('dias'))
    }

    filas = []
    for ec, fn, ln in empleados_rows:
        ec     = str(ec).strip()
        if ec == '9':   # Gilma Lorenzo (Administración) — fuera de vacaciones
            continue
        nombre = f"{fn} {ln}".strip()
        cfg    = configs.get(ec)
        años   = None
        dias_corresponden = 0
        if cfg and cfg.fecha_inicio_labores:
            años = _years_of_service(cfg.fecha_inicio_labores, hoy)
            dias_corresponden = _dias_vacacion(
                cfg.es_docente, cfg.fecha_inicio_labores, hoy,
                dias_fijos=cfg.dias_fijos,
            )
        # PermisoReporte sum + ajuste manual (aditivo para que permiso_reporte sincronice)
        dias_usados = permisos_map.get(ec, 0) + float(cfg.dias_usados_manual or 0 if cfg else 0)
        es_caso_especial = bool(cfg and cfg.dias_fijos is not None)
        dias_disponibles = _dias_disponibles_calc(
            bool(cfg and cfg.es_docente), dias_corresponden, dias_usados, hoy, es_caso_especial,
        )
        # Clasificación para tabs: caso_especial (días fijos) · docente (BL/Colegio) · no_docente
        if es_caso_especial:
            grupo = 'caso_especial'
        elif cfg and cfg.es_docente:
            grupo = 'docente_bl' if cfg.grupo_docente == 'bl' else 'docente_colegio'
        else:
            grupo = 'no_docente'   # incluye no docentes y sin configurar
        # <--- hecho por claude code: proporcional (año actual) + acumulada (histórica − usados)
        proporcional, acumulado_bruto = _vac_accrual(
            bool(cfg and cfg.es_docente),
            cfg.fecha_inicio_labores if cfg else None,
            hoy, cfg.dias_fijos if cfg else None, dias_corresponden,
        )
        acumulada = round(acumulado_bruto - dias_usados, 2)
        filas.append({
            'emp_code':         ec,
            'nombre':           nombre,
            'cfg':              cfg,
            'años':             años,
            'dias_corresponden':dias_corresponden,
            'dias_usados':      dias_usados,
            'dias_disponibles': dias_disponibles,
            'proporcional':     proporcional,
            'acumulada':        acumulada,
            'grupo':            grupo,
        })

    filas_no_docente     = [f for f in filas if f['grupo'] == 'no_docente']
    filas_caso_especial  = [f for f in filas if f['grupo'] == 'caso_especial']
    filas_docente_bl     = [f for f in filas if f['grupo'] == 'docente_bl']
    filas_docente_colegio= [f for f in filas if f['grupo'] == 'docente_colegio']

    ctx = {
        'filas':              filas,
        'filas_no_docente':   filas_no_docente,
        'filas_caso_especial':filas_caso_especial,
        'filas_docente_bl':   filas_docente_bl,
        'filas_docente_colegio': filas_docente_colegio,
        'periodo_inicio': fi,
        'periodo_fin':    ff,
        'hoy':            hoy,
        'can_edit':       _reloj_can(request.user, 'vacaciones', 'editar'),
        'anio_sel':       año,   # <--- hecho por claude code: para el filtro de la pantalla
    }
    if _es_pdf(request):
        return _reporte_pdf(request, 'reloj/pdf/vacaciones_pdf.html', ctx, f'vacaciones_{año}.pdf')
    return render(request, 'reloj/vacaciones_list.html', ctx)


@login_required
@require_POST
def vacacion_config_save(request):
    if not _reloj_can(request.user, 'vacaciones', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)

    try:
        body = json.loads(request.body or b'{}')
    except Exception:
        body = {}

    emp_code   = body.get('emp_code', '').strip()
    nombre     = body.get('nombre', '').strip()
    es_docente = bool(body.get('es_docente', False))
    fecha_str  = body.get('fecha_inicio', '').strip()
    dias_fijos_raw = body.get('dias_fijos', None)
    grupo_docente  = (body.get('grupo_docente') or '').strip()
    if grupo_docente not in ('bl', 'colegio'):
        grupo_docente = ''
    if not es_docente:
        grupo_docente = ''   # BL/Colegio solo aplica a docentes

    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'emp_code requerido'})

    fecha_inicio = None
    if fecha_str:
        try:
            fecha_inicio = date.fromisoformat(fecha_str)
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Fecha inválida'})

    dias_fijos = None
    if dias_fijos_raw not in (None, '', 0, '0'):
        try:
            dias_fijos = int(dias_fijos_raw)
            if dias_fijos <= 0:
                dias_fijos = None
        except (TypeError, ValueError):
            dias_fijos = None

    VacacionConfig.objects.update_or_create(
        emp_code=emp_code,
        defaults={
            'nombre_empleado':      nombre,
            'es_docente':           es_docente,
            'grupo_docente':        grupo_docente,
            'fecha_inicio_labores': fecha_inicio,
            'dias_fijos':           dias_fijos,
            'registrado_por':       request.user,
        }
    )

    hoy              = date.today()
    años             = _years_of_service(fecha_inicio, hoy) if fecha_inicio else None
    dias_corresponden= _dias_vacacion(es_docente, fecha_inicio, hoy, dias_fijos=dias_fijos)

    return JsonResponse({
        'ok':               True,
        'años':             años,
        'dias_corresponden': dias_corresponden,
        'dias_fijos':       dias_fijos,
        'es_docente':       es_docente,
        'grupo_docente':    grupo_docente,
        'fecha_inicio':     fecha_str,
    })


@login_required
def vacacion_balance(request):
    """AJAX GET: devuelve balance de vacaciones de un empleado para el período activo."""
    from django.db.models import Sum as _Sum
    # <--- hecho por claude code (seguridad 05-nov-2026): solo login → ver Reporte (Generar Reporte / Reporte de Permisos lo usan) o Vacaciones
    if not _reloj_puede_ver_alguno(request.user, 'reporte', 'vacaciones'):
        return _reloj_json_403()
    emp_code = (request.GET.get('emp_code') or '').strip()
    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'emp_code requerido'})

    hoy = date.today()
    año = hoy.year
    fi  = date(año, 2, 1)
    ff  = date(año, 11, 30)

    try:
        cfg = VacacionConfig.objects.get(emp_code=emp_code)
        tiene_config      = True
        dias_corresponden = _dias_vacacion(cfg.es_docente, cfg.fecha_inicio_labores, hoy)
    except VacacionConfig.DoesNotExist:
        tiene_config      = False
        dias_corresponden = 0

    usados_raw = PermisoReporte.objects.filter(
        tipo='vacaciones_dias', emp_code=emp_code,
        fecha__gte=fi, fecha__lte=ff,
    ).aggregate(t=_Sum('dias'))['t'] or 0
    # Aditivo: suma PermisoReporte + ajuste manual del lápiz
    ajuste_manual    = float(cfg.dias_usados_manual or 0) if tiene_config and cfg.dias_usados_manual else 0
    dias_usados      = float(usados_raw) + ajuste_manual
    es_docente_bal   = tiene_config and cfg.es_docente
    es_caso_esp_bal  = tiene_config and cfg.dias_fijos is not None
    dias_disponibles = _dias_disponibles_calc(es_docente_bal, dias_corresponden, dias_usados, hoy, es_caso_esp_bal)

    return JsonResponse({
        'ok':               True,
        'tiene_config':     tiene_config,
        'es_docente':       bool(es_docente_bal),   # <--- hecho por claude code (26-nov-2026): el JS cuenta sábado y domingo
        'dias_corresponden': dias_corresponden,
        'dias_usados':      dias_usados,
        'dias_disponibles': dias_disponibles,
        'periodo':          f"{fi.strftime('%d/%m/%Y')} — {ff.strftime('%d/%m/%Y')}",
    })


# ─────────────────────────────────────────────────────────────
# Importar fechas de inicio (solo staff)
# ─────────────────────────────────────────────────────────────
_MESES_ES = {
    'ene':1,'feb':2,'mar':3,'abr':4,'may':5,'jun':6,
    'jul':7,'ago':8,'sep':9,'oct':10,'nov':11,'dic':12,
}

def _parse_fecha_es(s):
    """Convierte '01-feb-18' → date(2018, 2, 1)."""
    try:
        partes = s.strip().lower().split('-')
        dia  = int(partes[0])
        mes  = _MESES_ES[partes[1]]
        año  = int(partes[2])
        if año < 100:
            año += 2000
        return date(año, mes, dia)
    except Exception:
        return None

def _norm(s):
    """Normaliza texto: minúsculas, sin tildes."""
    import unicodedata
    s = s.lower().strip()
    s = unicodedata.normalize('NFD', s)
    return ''.join(c for c in s if unicodedata.category(c) != 'Mn')


@login_required
@require_POST
def vacacion_editar_dias_usados(request):
    if not _reloj_can(request.user, 'vacaciones', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    try:
        body = json.loads(request.body or b'{}')
    except Exception:
        body = {}
    emp_code  = body.get('emp_code', '').strip()
    dias_str  = body.get('dias_usados', '')
    nombre    = body.get('nombre', '').strip()
    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'emp_code requerido'})
    try:
        dias = round(float(dias_str), 2)
        if dias < 0:
            raise ValueError
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})
    cfg, _ = VacacionConfig.objects.get_or_create(
        emp_code=emp_code,
        defaults={'nombre_empleado': nombre, 'registrado_por': request.user},
    )
    cfg.dias_usados_manual = dias
    cfg.save(update_fields=['dias_usados_manual'])
    hoy = date.today()
    año = hoy.year
    fi  = date(año, 2, 1)
    ff  = date(año, 11, 30)
    from django.db.models import Sum as _Sum
    permisos_sum = float(
        PermisoReporte.objects.filter(
            tipo='vacaciones_dias', emp_code=emp_code,
            fecha__gte=fi, fecha__lte=ff,
        ).aggregate(t=_Sum('dias'))['t'] or 0
    )
    dias_corresponden = _dias_vacacion(cfg.es_docente, cfg.fecha_inicio_labores, hoy, dias_fijos=cfg.dias_fijos)
    total_usados     = round(permisos_sum + dias, 2)
    dias_disponibles = _dias_disponibles_calc(
        cfg.es_docente, dias_corresponden, total_usados, hoy, es_caso_especial=cfg.dias_fijos is not None,
    )
    # <--- hecho por claude code: recalcular proporcional (año actual) y acumulada (histórica − usados)
    proporcional, acumulado_bruto = _vac_accrual(
        cfg.es_docente, cfg.fecha_inicio_labores, hoy, cfg.dias_fijos, dias_corresponden,
    )
    acumulada = round(acumulado_bruto - total_usados, 2)
    return JsonResponse({
        'ok': True,
        'dias_usados':       total_usados,
        'dias_disponibles':  dias_disponibles,
        'dias_corresponden': dias_corresponden,
        'proporcional':      proporcional,
        'acumulada':         acumulada,
    })


@login_required
def vacaciones_importar(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): bastaba is_staff (cualquier coordinador sobrescribía fechas de ingreso) → Vacaciones – Editar (glorenzo, ylagos)
    if not _reloj_can(request.user, 'vacaciones', 'editar'):
        raise PermissionDenied('No tiene permiso para importar vacaciones.')

    resultados = None

    if request.method == 'POST':
        texto = request.POST.get('datos', '').strip()
        lineas = [l.strip() for l in texto.splitlines() if l.strip()]

        # Cargar todos los empleados de ZKBio
        try:
            with connections['zkbio_sqlserver'].cursor() as cursor:
                cursor.execute("""
                    SELECT CAST(emp_code AS VARCHAR(20)), first_name, last_name
                    FROM dbo.personnel_employee
                """)
                zkbio_rows = cursor.fetchall()
        except Exception as e:
            return render(request, 'reloj/vacaciones_importar.html', {
                'error_sql': str(e), 'resultados': None
            })

        # Mapa: (norm_last, norm_first_parcial) → (emp_code, nombre_completo)
        zkbio_map = {}
        for ec, fn, ln in zkbio_rows:
            ec = str(ec).strip()
            norm_ln = _norm(ln or '')
            norm_fn = _norm(fn or '')
            # índice por primer token del last_name + primer token del first_name
            clave1 = (norm_ln, norm_fn)                               # exacto
            clave2 = (norm_ln, norm_fn.split()[0] if norm_fn else '')  # solo primer nombre
            for k in (clave1, clave2):
                if k not in zkbio_map:
                    zkbio_map[k] = (ec, f"{fn} {ln}".strip())

        resultados = []
        importados = 0

        for linea in lineas:
            tokens = linea.split()
            if len(tokens) < 3:
                resultados.append({'linea': linea, 'estado': 'error', 'msg': 'Formato inválido'})
                continue

            # Último token = fecha
            fecha_str = tokens[-1]
            fecha = _parse_fecha_es(fecha_str)
            if not fecha:
                resultados.append({'linea': linea, 'estado': 'error', 'msg': f'Fecha inválida: {fecha_str}'})
                continue

            # tokens[0]=ap1, tokens[1]=ap2, tokens[2:-1]=nombres
            ap1    = _norm(tokens[0])
            ap2    = _norm(tokens[1]) if len(tokens) > 2 else ''
            nombres= tokens[2:-1]
            n1     = _norm(nombres[0]) if nombres else ''
            n2     = _norm(nombres[1]) if len(nombres) > 1 else ''

            apellidos_norm = f"{ap1} {ap2}".strip()
            nombres_norm   = f"{n1} {n2}".strip()

            match = (
                zkbio_map.get((apellidos_norm, nombres_norm)) or
                zkbio_map.get((apellidos_norm, n1)) or
                zkbio_map.get((ap1, nombres_norm)) or
                zkbio_map.get((ap1, n1))
            )

            if not match:
                resultados.append({'linea': linea, 'estado': 'no_match',
                                   'msg': 'No se encontró en ZKBio'})
                continue

            emp_code, nombre_completo = match
            VacacionConfig.objects.update_or_create(
                emp_code=emp_code,
                defaults={
                    'nombre_empleado':      nombre_completo,
                    'fecha_inicio_labores': fecha,
                    'registrado_por':       request.user,
                }
            )
            importados += 1
            resultados.append({
                'linea':  linea,
                'estado': 'ok',
                'msg':    f'{nombre_completo} → {fecha.strftime("%d/%m/%Y")}',
            })

        return render(request, 'reloj/vacaciones_importar.html', {
            'resultados': resultados,
            'importados': importados,
            'total':      len(lineas),
        })

    return render(request, 'reloj/vacaciones_importar.html', {'resultados': None})


# ──────────────────────────────────────────────────────────────────────────────
# VIGILANCIA  (modo construcción)
# ──────────────────────────────────────────────────────────────────────────────
@login_required
def vigilancia_list(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): is_staff no es rol (cualquier coordinador veía las marcas de los vigilantes) → Vigilancia – Ver, como la tarjeta del dashboard
    if not _reloj_can_ver(request.user, 'vigilancia'):
        raise PermissionDenied

    from datetime import date as _date, timedelta as _td
    HORAS_DIA_MIN = 5 * 60 + 12  # 5h 12min fijos por día trabajado
    _DIAS = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']

    # Rango de fechas (Desde / Hasta). Por defecto, la semana actual (lunes–domingo).
    hoy = _date.today()
    _lun_def = hoy - _td(days=hoy.weekday())
    _dom_def = _lun_def + _td(days=6)
    fi = _safe_date(request.GET.get('fecha_inicio', _lun_def.isoformat()), _lun_def.isoformat())
    ff = _safe_date(request.GET.get('fecha_fin', _dom_def.isoformat()), _dom_def.isoformat())
    fi_d = _date.fromisoformat(fi)
    ff_d = _date.fromisoformat(ff)
    if ff_d < fi_d:
        ff_d = fi_d
    # Tope de seguridad: máximo 92 días
    if (ff_d - fi_d).days > 92:
        ff_d = fi_d + _td(days=92)
    n_dias = (ff_d - fi_d).days + 1
    lunes, domingo = fi_d, ff_d  # nombres reutilizados abajo en el SQL

    def _ampm(hhmm):
        try:
            h, m = map(int, hhmm.split(':'))
        except Exception:
            return hhmm
        suf = 'AM' if h < 12 else 'PM'
        return f"{h % 12 or 12}:{m:02d} {suf}"

    # ── Grupos de vigilancia ──
    NOCTURNA_CODES = ['57', '58']      # Gustavo Romero, Pastor Ortiz → jornada fija 5h 12m/día
    DIURNA_CODES   = ['8']             # Santos Bentacourth → según marcas, dentro de sus ventanas
    # Ventanas de Santos (minutos desde medianoche): 6:30–7:00 y 12:00–1:00
    SANTOS_WINDOWS = [(6 * 60 + 30, 7 * 60), (12 * 60, 13 * 60)]
    TODOS_CODES    = NOCTURNA_CODES + DIURNA_CODES
    codes_sql      = ', '.join(f"'{c}'" for c in TODOS_CODES)

    def _fmt_hm(m):
        return f"{m // 60}h {m % 60:02d}m"

    def _fmt_h(m):
        # Horas decimales (todo se trabaja en horas): minutos ÷ 60
        return f"{m / 60:.2f} h"

    def _min_marcas(marcas_hhmm):
        vals = []
        for h in marcas_hhmm:
            try:
                hh, mm = map(int, h.split(':'))
                vals.append(hh * 60 + mm)
            except Exception:
                pass
        return vals

    def _horas_ventanas(marcas_hhmm, ventanas):
        """Minutos reales dentro de las ventanas = solape de [1ª marca, última] con cada ventana."""
        vals = _min_marcas(marcas_hhmm)
        if len(vals) < 2:
            return 0
        lo, hi = min(vals), max(vals)
        return sum(max(0, min(hi, we) - max(lo, ws)) for ws, we in ventanas)

    emp_nombre, marcas_map, error_sql = {}, {}, None
    try:
        with connections['zkbio_sqlserver'].cursor() as cur:
            cur.execute(f"""
                SELECT CAST(e.emp_code AS VARCHAR(20)), (e.first_name + ' ' + e.last_name)
                FROM dbo.personnel_employee e
                WHERE CAST(e.emp_code AS VARCHAR(20)) IN ({codes_sql})
            """)
            for ec, nom in cur.fetchall():
                emp_nombre[str(ec).strip()] = (nom or '').strip()
            cur.execute(f"""
                SELECT CAST(t.emp_code AS VARCHAR(20)) AS emp_code,
                       CONVERT(DATE, t.punch_time)     AS fecha,
                       CONVERT(VARCHAR(5), CAST(t.punch_time AS TIME), 108) AS hora
                FROM dbo.iclock_transaction t
                WHERE CAST(t.emp_code AS VARCHAR(20)) IN ({codes_sql})
                  AND CONVERT(DATE, t.punch_time) BETWEEN '{lunes.isoformat()}' AND '{domingo.isoformat()}'
                ORDER BY t.punch_time
            """)
            for ec, fecha, hora in cur.fetchall():
                marcas_map.setdefault(str(ec).strip(), {}).setdefault(fecha, []).append(hora)
    except Exception as e:
        error_sql = str(e)

    def _guardia(ec, modo):
        dias_marcas = marcas_map.get(ec, {})
        dias, total_min = [], 0
        for i in range(n_dias):
            d = fi_d + _td(days=i)
            horas = dias_marcas.get(d, [])
            if modo == 'nocturna':
                hm = HORAS_DIA_MIN if horas else 0
            else:  # diurna: según marcas dentro de ventanas
                hm = _horas_ventanas(horas, SANTOS_WINDOWS)
            total_min += hm
            dias.append({
                'dia': _DIAS[d.weekday()], 'fecha': d,
                'marcas': [_ampm(h) for h in horas],
                'trabajado': bool(horas),
                'horas_str': _fmt_h(hm) if hm else '—',
            })
        dias_trab = sum(1 for x in dias if x['trabajado'])
        return {
            'emp_code': ec, 'nombre': emp_nombre.get(ec, ec), 'dias': dias,
            'dias_trab': dias_trab, 'total_str': _fmt_h(total_min), 'total_min': total_min,
        }

    grupos = [
        {'key': 'diurna', 'label': 'Vigilancia Diurna',
         'jornada': 'Según marcas · ventanas 6:30–7:00 y 12:00–1:00 (máx 1h 30m/día)',
         'guardias': [_guardia(c, 'diurna') for c in DIURNA_CODES if c in emp_nombre]},
        {'key': 'nocturna', 'label': 'Vigilancia Nocturna',
         'jornada': f'Jornada fija: {_fmt_h(HORAS_DIA_MIN)} por día',
         'guardias': [_guardia(c, 'nocturna') for c in NOCTURNA_CODES if c in emp_nombre]},
    ]

    return render(request, 'reloj/vigilancia_list.html', {
        'grupos': grupos,
        'fecha_inicio': fi_d.isoformat(),
        'fecha_fin': ff_d.isoformat(),
        'error_sql': error_sql,
    })


# ──────────────────────────────────────────────────────────────────────────────
# INSTRUCTORES CFP  (modo construcción)
# ──────────────────────────────────────────────────────────────────────────────
@login_required
def cfp_list(request):
    # <--- hecho por claude code (seguridad 05-nov-2026): is_staff no es rol → quien entra al Reloj (mismo criterio que el menú, que la enlaza) o Instructores CFP – Ver. Página "en construcción", sin datos.
    if not (_reloj_acceso(request.user) or _reloj_can_ver(request.user, 'cfp')):
        raise PermissionDenied
    return render(request, 'reloj/cfp_list.html', {})


# ──────────────────────────────────────────────────────────────────────────────
# AJAX: guardar Horas Diarias Laboradas en ReportePermisoMensual
# ──────────────────────────────────────────────────────────────────────────────
@login_required
@require_POST
def permiso_reporte_set_horas_diarias(request):
    from datetime import date as _date
    # <--- hecho por claude code (seguridad 05-nov-2026): cualquier usuario con sesión cambiaba la jornada (divisor horas→días) → Reporte – Editar
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return _reloj_json_403()
    emp_code  = (request.POST.get('emp_code') or '').strip()
    mes_str   = (request.POST.get('mes') or '').strip()
    valor_str = (request.POST.get('valor') or '8.0').strip().replace(',', '.')

    try:
        valor = float(valor_str)
        if valor <= 0:
            return JsonResponse({'ok': False, 'error': 'Valor debe ser > 0'})
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Valor inválido'})

    try:
        year, month = map(int, mes_str.split('-'))
        mes = _date(year, month, 1)
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Mes inválido'})

    dias_str   = (request.POST.get('dias') or 'L,M,X,J,V').strip()
    comentario = (request.POST.get('comentario') or '').strip()[:200]

    obj = _mensual_get_or_create(emp_code, mes)
    from decimal import Decimal
    obj.horas_diarias_laboradas = Decimal(str(round(valor, 1)))
    obj.dias_laborables  = dias_str
    obj.horario_comentario = comentario
    obj.save(update_fields=['horas_diarias_laboradas', 'dias_laborables', 'horario_comentario', 'actualizado_en'])
    return JsonResponse({'ok': True, 'valor': float(obj.horas_diarias_laboradas), 'dias': dias_str})


# ──────────────────────────────────────────────────────────────────────────────
# AJAX: comentario GLOBAL del empleado en el mes
# <--- hecho por claude code: uno por empleado y mes, no atado a un tipo de permiso
# ──────────────────────────────────────────────────────────────────────────────
@login_required
@require_POST
def permiso_reporte_set_comentario(request):
    if not _reloj_can(request.user, 'reporte', 'editar'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso para editar'}, status=403)

    from datetime import date as _date
    emp_code = (request.POST.get('emp_code') or '').strip()
    mes_str  = (request.POST.get('mes') or '').strip()
    texto    = (request.POST.get('comentario') or '').strip()[:2000]

    if not emp_code:
        return JsonResponse({'ok': False, 'error': 'Empleado inválido'}, status=400)
    try:
        year, month = map(int, mes_str.split('-'))
        mes = _date(year, month, 1)
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Mes inválido'}, status=400)

    nombre = (request.POST.get('nombre') or '').strip()
    obj, _ = ReportePermisoMensual.objects.get_or_create(
        emp_code=emp_code, mes=mes,
        defaults={'nombre_empleado': nombre or emp_code},
    )
    obj.comentario = texto
    obj.save(update_fields=['comentario', 'actualizado_en'])
    return JsonResponse({'ok': True, 'comentario': texto, 'tiene': bool(texto)})


# ──────────────────────────────────────────────────────────────────────────────
# AJAX: superuser toggle visibilidad columna Factor H/Día
# ──────────────────────────────────────────────────────────────────────────────
@login_required
@require_POST
def toggle_factor_visible(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    cfg = RelojConfigGlobal.get()
    cfg.factor_horas_visible = not cfg.factor_horas_visible
    cfg.save()
    return JsonResponse({'ok': True, 'visible': cfg.factor_horas_visible})

# ──────────────────────────────────────────────────────────────────────────────
# AJAX: superuser toggle visibilidad columna Horas Diarias Lab.
# ──────────────────────────────────────────────────────────────────────────────
@login_required
@require_POST
def toggle_horas_diarias_visible(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    cfg = RelojConfigGlobal.get()
    cfg.horas_diarias_visible = not cfg.horas_diarias_visible
    cfg.save()
    return JsonResponse({'ok': True, 'visible': cfg.horas_diarias_visible})


@login_required
@require_POST
def set_tarde_reglas(request):
    """Guarda las reglas configurables de rebaja por tardanza (solo superuser)."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuario'}, status=403)
    import json as _json
    try:
        reglas = _json.loads(request.body).get('reglas', [])
    except Exception:
        reglas = []
    limpias = []
    for r in reglas:
        try:
            mn = int(r.get('min'))
            mx = int(r.get('max')) if r.get('max') not in (None, '') else None
            hh = float(r.get('horas'))
        except (TypeError, ValueError):
            continue
        limpias.append({'min': mn, 'max': mx, 'horas': hh})
    cfg = RelojConfigGlobal.get()
    cfg.tarde_reglas = limpias or _TARDE_REGLAS_DEFAULT
    cfg.save(update_fields=['tarde_reglas'])
    return JsonResponse({'ok': True, 'reglas': cfg.tarde_reglas})


# ─────────────────────────────────────────────────────────────────────────────
# Tab "Ausentes sin permiso" (reporte mensual de permisos)
# <--- hecho por claude code: días laborables sin marca y sin permiso registrado,
# para que el encargado sepa a quién falta cargarle el permiso. Carga por AJAX
# al abrir el tab (no recarga la página principal, que ya es pesada).
# ─────────────────────────────────────────────────────────────────────────────
@login_required
def permiso_ausentes(request):
    import calendar as _cal
    from datetime import date as _date, timedelta as _td

    if not _reloj_can(request.user, 'reporte', 'ver'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)

    hoy = _date.today()
    mes_str = request.GET.get('mes', hoy.strftime('%Y-%m'))
    try:
        year, month = map(int, mes_str.split('-'))
        mes_inicio = _date(year, month, 1)
    except Exception:
        mes_inicio = hoy.replace(day=1)
    ultimo = _cal.monthrange(mes_inicio.year, mes_inicio.month)[1]
    mes_fin = _date(mes_inicio.year, mes_inicio.month, ultimo)
    # No listar días futuros: solo hasta hoy (o fin de mes si el mes ya pasó)
    tope = min(mes_fin, hoy)
    if tope < mes_inicio:
        return JsonResponse({'ok': True, 'mes': mes_str, 'empleados': [], 'total_dias': 0})

    # Días laborables por empleado (default L-V)
    dias_lab_map = {
        r.emp_code: _parse_dias_laborables(r.dias_laborables)
        for r in ReportePermisoMensual.objects.filter(mes=mes_inicio)
    }

    # Feriados del mes → set de fechas
    feriados = set()
    for f in Feriado.objects.filter(fecha_inicio__lte=mes_fin, fecha_fin__gte=mes_inicio):
        d = max(f.fecha_inicio, mes_inicio)
        while d <= min(f.fecha_fin, mes_fin):
            feriados.add(d)
            d += _td(days=1)

    # Permisos ya registrados → set de (emp_code, fecha)
    con_permiso = set()
    for p in PermisoReporte.objects.filter(fecha__lte=tope,
                                           fecha__gte=mes_inicio - _td(days=45)):
        ec = (p.emp_code or '').strip()
        fin = p.fecha_fin or p.fecha
        d = p.fecha
        while d <= fin:
            if mes_inicio <= d <= mes_fin:
                con_permiso.add((ec, d))
            d += _td(days=1)

    # Ausentes desde SQL Server (universo empleados × días MENOS los que marcaron)
    error = None
    ausentes = {}   # emp_code -> {'nombre','cargo','fechas':[]}
    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            cursor.execute(f"""
                DECLARE @fi DATE = '{mes_inicio}';
                DECLARE @ff DATE = '{tope}';
                ;WITH fechas AS (
                    SELECT @fi AS f UNION ALL SELECT DATEADD(DAY,1,f) FROM fechas WHERE f < @ff
                ),
                presentes AS (
                    SELECT DISTINCT t.emp_code, CONVERT(DATE, t.punch_time) AS fecha
                    FROM dbo.iclock_transaction t
                    WHERE t.punch_time >= @fi AND t.punch_time < DATEADD(DAY,1,@ff)
                )
                SELECT CAST(e.emp_code AS VARCHAR(20)) AS emp_code,
                       (e.first_name + ' ' + ISNULL(e.last_name,'')) AS nombre,
                       ISNULL(pos.position_name,'') AS cargo,
                       f.f AS fecha
                FROM dbo.personnel_employee e
                LEFT JOIN dbo.personnel_position pos ON pos.id = TRY_CONVERT(INT, e.position_id)
                CROSS JOIN fechas f
                LEFT JOIN presentes p ON p.emp_code = e.emp_code AND p.fecha = f.f
                WHERE p.emp_code IS NULL
                ORDER BY e.last_name, e.first_name, f.f
                OPTION (MAXRECURSION 0);
            """)
            for emp_code, nombre, cargo, fecha in cursor.fetchall():
                ec = (emp_code or '').strip()
                # solo días laborables del empleado
                if _WEEKDAY_COD.get(fecha.weekday()) not in dias_lab_map.get(ec, _DIAS_LABORABLES_DEFAULT):
                    continue
                if fecha in feriados:
                    continue
                if (ec, fecha) in con_permiso:
                    continue
                reg = ausentes.setdefault(ec, {'emp_code': ec,
                                               'nombre': (nombre or '').strip(),
                                               'cargo': (cargo or '').strip(),
                                               'fechas': []})
                reg['fechas'].append(fecha.strftime('%Y-%m-%d'))
    except Exception as e:
        error = f"Error al consultar la base de datos: {e}"
        return JsonResponse({'ok': False, 'error': error}, status=200)

    lista = sorted(ausentes.values(), key=lambda x: x['nombre'].split(' ')[-1].lower())
    return JsonResponse({
        'ok': True, 'mes': mes_str,
        'empleados': lista,
        'total_empleados': len(lista),
        'total_dias': sum(len(e['fechas']) for e in lista),
    })


# <--- hecho por claude code: tabs "No marcó entrada" / "No marcó salida"
# Margen contra el horario asignado. Una salida 20 min antes es salida anticipada
# normal; que la última marca del día sea HORAS antes de su hora significa que no
# marcó. Con los datos de julio hay un corte claro: 763 días caen dentro de 15 min
# de su hora y solo 37 se pasan de 1 h.
TOLERANCIA_MARCA_MIN = 60


def _horario_del_dia(emp_code, fecha, cache):
    """(entrada, salida) del empleado ese día según su plantilla asignada.

    Devuelve (None, None) si ese día no trabaja o no tiene horario. El resultado
    se cachea por (emp_code, weekday) porque se consulta para muchos días.
    """
    clave = (emp_code, fecha.weekday())
    if clave in cache:
        return cache[clave]
    regla = None
    asig = (EmployeeScheduleAssignment.objects
            .filter(emp_code=emp_code, activo=True, fecha_inicio__lte=fecha)
            .filter(models.Q(fecha_fin__isnull=True) | models.Q(fecha_fin__gte=fecha))
            .order_by('-fecha_inicio').first())
    if asig:
        regla = ScheduleRule.objects.filter(template=asig.template,
                                            weekday=fecha.weekday()).first()
    if not regla or not regla.trabaja:
        cache[clave] = (None, None)
        return cache[clave]
    entrada = regla.entrada_manana
    salida  = regla.salida_tarde or regla.salida_manana
    cache[clave] = (entrada, salida)
    return cache[clave]


@login_required
def permiso_marcas_faltantes(request):
    """Días en los que faltó la marca de entrada o la de salida.

    Los relojes no distinguen entrada de salida (el 96% de las marcas llegan con
    punch_state '0'), así que se compara contra el HORARIO ASIGNADO del empleado:

      · falta la ENTRADA  → la PRIMERA marca del día es mucho después de su hora
                             de entrada (más de TOLERANCIA_MARCA_MIN).
      · falta la SALIDA   → la ÚLTIMA marca del día es mucho antes de su hora de
                             salida (más de TOLERANCIA_MARCA_MIN).

    OJO: no sirve mirar "días con una sola marca". Un día normal son 2 marcas
    (entrada y salida) y hay días de 4 (con receso); alguien puede marcar dos veces
    por la mañana y no marcar nunca la salida.
    """
    from datetime import date as _date, timedelta as _td

    if not _reloj_can(request.user, 'reporte', 'ver'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)

    hoy = _date.today()
    def _fecha(param, defecto):
        try:
            return _date.fromisoformat(request.GET.get(param) or '')
        except ValueError:
            return defecto

    desde = _fecha('desde', hoy.replace(day=1))
    hasta = _fecha('hasta', hoy)
    if hasta < desde:
        desde, hasta = hasta, desde
    if (hasta - desde).days > 366:               # tope de seguridad
        hasta = desde + _td(days=366)

    # Feriados del rango → set de fechas
    feriados = set()
    for f in Feriado.objects.filter(fecha_inicio__lte=hasta, fecha_fin__gte=desde):
        d = max(f.fecha_inicio, desde)
        while d <= min(f.fecha_fin, hasta):
            feriados.add(d)
            d += _td(days=1)

    # <--- hecho por claude code: días CUBIERTOS por un permiso registrado NO se reportan
    # (igual que "Ausentes sin permiso"): al cargar el permiso la incidencia desaparece y a
    # fin de mes solo quedan los que no marcaron SIN justificación.
    con_permiso = set()
    for p in PermisoReporte.objects.filter(fecha__lte=hasta,
                                           fecha__gte=desde - _td(days=45)):
        ec_p = str(p.emp_code).strip()
        d = max(p.fecha, desde)
        fin_p = min(p.fecha_fin or p.fecha, hasta)
        while d <= fin_p:
            con_permiso.add((ec_p, d))
            d += _td(days=1)

    empleados = {}
    try:
        with connections['zkbio_sqlserver'].cursor() as cursor:
            # Universo COMPLETO de empleados (aparecen todos, tengan o no incidencias)
            cursor.execute("""
                SELECT CAST(e.emp_code AS VARCHAR(20)),
                       (e.first_name + ' ' + ISNULL(e.last_name,'')),
                       ISNULL(pos.position_name,'')
                FROM dbo.personnel_employee e
                LEFT JOIN dbo.personnel_position pos ON pos.id = TRY_CONVERT(INT, e.position_id)
                ORDER BY e.last_name, e.first_name
            """)
            for emp_code, nombre, cargo in cursor.fetchall():
                ec = (emp_code or '').strip()
                empleados[ec] = {'emp_code': ec, 'nombre': (nombre or '').strip(),
                                 'cargo': (cargo or '').strip(),
                                 'sin_entrada': [], 'sin_salida': []}

            # Primera y última marca de CADA día trabajado del rango
            cursor.execute(f"""
                SELECT CAST(emp_code AS VARCHAR(20)) AS emp_code,
                       CONVERT(DATE, punch_time) AS fecha,
                       COUNT(*) AS n,
                       MIN(CONVERT(VARCHAR(5), CAST(punch_time AS TIME), 108)) AS primera,
                       MAX(CONVERT(VARCHAR(5), CAST(punch_time AS TIME), 108)) AS ultima
                FROM dbo.iclock_transaction
                WHERE punch_time >= '{desde}' AND punch_time < DATEADD(DAY, 1, '{hasta}')
                GROUP BY CAST(emp_code AS VARCHAR(20)), CONVERT(DATE, punch_time)
                ORDER BY fecha
            """)
            filas = cursor.fetchall()
    except Exception as e:
        return JsonResponse({'ok': False, 'error': f'Error al consultar la base de datos: {e}'},
                            status=200)

    def _min(hhmm):
        try:
            h, m = hhmm.split(':')
            return int(h) * 60 + int(m)
        except (AttributeError, ValueError):
            return None

    cache_horario = {}
    for emp_code, fecha, n_marcas, primera, ultima in filas:
        ec = (emp_code or '').strip()
        reg = empleados.get(ec)
        if reg is None or fecha in feriados:
            continue
        if (ec, fecha) in con_permiso:   # día justificado con permiso
            continue
        entrada, salida = _horario_del_dia(ec, fecha, cache_horario)
        if not entrada or not salida:            # ese día no trabaja o sin horario
            continue
        m_prim, m_ult = _min(primera), _min(ultima)
        if m_prim is None or m_ult is None:
            continue
        lim_entrada = (entrada.hour * 60 + entrada.minute) + TOLERANCIA_MARCA_MIN
        lim_salida  = (salida.hour  * 60 + salida.minute)  - TOLERANCIA_MARCA_MIN

        if m_prim > lim_entrada:
            reg['sin_entrada'].append({'fecha': fecha.strftime('%Y-%m-%d'), 'hora': primera,
                                       'marcas': n_marcas,
                                       'esperada': entrada.strftime('%H:%M')})
        # La salida solo se puede exigir si el día ya terminó.
        if m_ult < lim_salida and fecha < hoy:
            reg['sin_salida'].append({'fecha': fecha.strftime('%Y-%m-%d'), 'hora': ultima,
                                      'marcas': n_marcas,
                                      'esperada': salida.strftime('%H:%M')})

    lista = sorted(empleados.values(), key=lambda x: (x['nombre'] or '').lower())
    return JsonResponse({
        'ok': True,
        'desde': desde.isoformat(), 'hasta': hasta.isoformat(),
        'hoy_excluido_salida': desde <= hoy <= hasta,
        'empleados': lista,
        'total_empleados': len(lista),
        'total_sin_entrada': sum(len(e['sin_entrada']) for e in lista),
        'total_sin_salida':  sum(len(e['sin_salida'])  for e in lista),
    })
