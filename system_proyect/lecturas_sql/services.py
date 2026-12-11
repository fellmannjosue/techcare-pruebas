# <--- hecho por claude code (11-dic-2026): guarda la acción y evalúa las alertas.
import datetime
from urllib.parse import urlencode

from django.apps import apps
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Avg, F
from django.utils import timezone

from .models import AlertaLectura, LecturaSQL, ReglasAlertaLectura, ResumenLecturaDiario, nombre_base

REPETICION_SEG = 60
CACHE_REGLAS = 'lecturas_sql:reglas'
_TIPOS_DESCARGA = ('application/pdf', 'spreadsheet', 'application/zip', 'text/csv', 'octet-stream',
                   'application/vnd.ms-excel', 'wordprocessingml', 'presentationml')
PROMEDIO_DIAS = 30
DIAS_MIN_HISTORIAL = 5        # para «masiva»: sin 5 días de historial no hay promedio fiable
DIAS_MIN_SISTEMA = 7          # para «primera vez»: la primera semana todo sería «primera vez»


# Parámetros de la URL cuyo VALOR se guarda (filtros de pantalla). El resto (búsquedas, nombres,
# DNI, ids de alumno…) se guarda solo como nombre: la bitácora no debe copiar datos de menores.
PARAMS_CON_VALOR = {'area', 'parcial', 'anio', 'año', 'grado', 'seccion', 'curso', 'tab', 'mes', 'page',
                    'desde', 'hasta', 'fecha', 'modo', 'tipo', 'formato', 'xlsx', 'pdf', 'periodo', 'todos',
                    'cerrados', 'rama', 'materia_tipo'}


def parametros_seguros(request):
    pares = []
    for k in list(request.GET.keys())[:30]:
        v = request.GET.get(k, '')
        pares.append((k[:40], v[:40] if k.lower() in PARAMS_CON_VALOR else '…'))
    return urlencode(pares)[:300]


def _tipo(request, response):
    if response is not None:
        disp = (response.get('Content-Disposition') or '').lower()
        ctype = (response.get('Content-Type') or '').lower()
        if 'attachment' in disp or any(t in ctype for t in _TIPOS_DESCARGA):
            return 'descarga'
    if request.method not in ('GET', 'HEAD'):
        return 'accion'
    return 'vista'


def registrar_accion(request, response, r):
    from core.programas import programa_de_ruta
    from core.seguridad_eventos import ip_cliente
    user = getattr(request, 'user', None)
    autenticado = bool(user and user.is_authenticated)
    ahora = timezone.now()
    p = programa_de_ruta(request.path)
    rm = getattr(request, 'resolver_match', None)
    equipo = None
    if apps.is_installed('equipos'):
        try:
            from equipos.services import equipo_de_request
            equipo = equipo_de_request(request)
        except Exception:
            equipo = None
    tipo = _tipo(request, response)
    bases = sorted(r.por_base)
    objetos = {k: v for k, v in r.objetos.items()}
    params = parametros_seguros(request)

    # misma acción repetida (sondeos, recargas): se suma a la fila anterior
    previa = (LecturaSQL.objects.filter(usuario=user if autenticado else None, ruta=request.path[:300],
                                        parametros=params, tipo=tipo,
                                        ultima__gte=ahora - datetime.timedelta(seconds=REPETICION_SEG))
              .order_by('-id').first())
    if previa and sorted(previa.objetos) == sorted(objetos) and previa.bases == bases:
        LecturaSQL.objects.filter(pk=previa.pk).update(
            repeticiones=F('repeticiones') + 1, ultima=ahora, consultas=F('consultas') + r.consultas,
            filas=F('filas') + r.filas, tiempo_ms=F('tiempo_ms') + r.ms)
        lectura = previa
    else:
        lectura = LecturaSQL.objects.create(
            usuario=user if autenticado else None,
            username=(user.get_username() if autenticado else '(sin sesión)')[:150],
            fecha=ahora, ultima=ahora, metodo=request.method[:8], ruta=request.path[:300],
            parametros=params, vista=(rm.view_name if rm else '')[:150],
            programa=(p['label'] if p else 'Otras pantallas')[:120], tipo=tipo, bases=bases,
            consultas=r.consultas, filas=r.filas, tiempo_ms=r.ms, objetos=objetos,
            ip=ip_cliente(request), equipo_ref=getattr(equipo, 'pk', None),
            equipo_nombre=(str(equipo) if equipo else '')[:100],
            estado_http=getattr(response, 'status_code', 500) or 500)
    if autenticado:
        _resumir_y_alertar(user, lectura, r, tipo, ahora)
    return lectura


def _sumar_resumen(user, dia, base, filas, descarga):
    n = ResumenLecturaDiario.objects.filter(usuario=user, fecha=dia, base=base).update(
        acciones=F('acciones') + 1, filas=F('filas') + filas, descargas=F('descargas') + (1 if descarga else 0))
    if n:
        return False
    try:
        with transaction.atomic():
            ResumenLecturaDiario.objects.create(usuario=user, fecha=dia, base=base, acciones=1, filas=filas,
                                                descargas=1 if descarga else 0)
        return True
    except IntegrityError:
        return _sumar_resumen(user, dia, base, filas, descarga)


VENTANA_FUERA_HORARIO_MIN = 30   # descargas seguidas fuera de horario = una sola alerta


def _alerta(tipo, user, base, ahora, mensaje, lectura, una_por_dia=True):
    dia = ahora.date()
    if una_por_dia and AlertaLectura.objects.filter(tipo=tipo, usuario=user, base=base, dia=dia).exists():
        return None
    if not una_por_dia and AlertaLectura.objects.filter(
            tipo=tipo, usuario=user, fecha__gte=ahora - datetime.timedelta(minutes=VENTANA_FUERA_HORARIO_MIN)).exists():
        return None
    a = AlertaLectura.objects.create(tipo=tipo, usuario=user, username=user.get_username()[:150], base=base,
                                     fecha=ahora, dia=dia, mensaje=mensaje[:300], lectura=lectura)
    _avisar(a)
    return a


def _avisar(alerta):
    from django.contrib.auth import get_user_model
    from core.utils_notifications import crear_notificacion
    for su in get_user_model().objects.filter(is_superuser=True, is_active=True):
        try:
            crear_notificacion(su, f'{alerta.get_tipo_display()}: {alerta.mensaje}', 'lecturas_sql', 'warning', enviar_correo=False)
        except Exception:
            pass


def _resumir_y_alertar(user, lectura, r, tipo, ahora):
    reglas = cache.get(CACHE_REGLAS)
    if reglas is None:
        reglas = ReglasAlertaLectura.actuales()
        cache.set(CACHE_REGLAS, reglas, 60)
    hoy = ahora.date()
    nombre = user.get_full_name() or user.get_username()
    for base, datos in r.por_base.items():
        es_nueva_fila = _sumar_resumen(user, hoy, base, datos['filas'], tipo == 'descarga')
        lb = nombre_base(base)
        if reglas.primera_activa and es_nueva_fila:
            previas = ResumenLecturaDiario.objects.filter(usuario=user, base=base, fecha__lt=hoy).exists()
            primer_dia = ResumenLecturaDiario.objects.order_by('fecha').values_list('fecha', flat=True).first()
            if not previas and primer_dia and (hoy - primer_dia).days >= DIAS_MIN_SISTEMA:
                _alerta('primera_base', user, base, ahora,
                        f'{nombre} consultó «{lb}» por primera vez ({lectura.programa}).', lectura)
        hoy_res = ResumenLecturaDiario.objects.filter(usuario=user, fecha=hoy, base=base).first()
        if hoy_res is None:
            continue
        if reglas.masiva_activa and hoy_res.filas >= reglas.masiva_minimo:
            hist = ResumenLecturaDiario.objects.filter(
                usuario=user, base=base, fecha__lt=hoy, fecha__gte=hoy - datetime.timedelta(days=PROMEDIO_DIAS))
            if hist.count() >= DIAS_MIN_HISTORIAL:
                prom = hist.aggregate(p=Avg('filas'))['p'] or 0
                if prom and hoy_res.filas > prom * reglas.masiva_factor:
                    _alerta('masiva', user, base, ahora,
                            f'{nombre} leyó {hoy_res.filas:,} filas de «{lb}» hoy (su promedio es {int(prom):,}).'.replace(',', ' '),
                            lectura)
        if reglas.descargas_activa and tipo == 'descarga' and hoy_res.descargas > reglas.descargas_maximo:
            _alerta('muchas_descargas', user, base, ahora,
                    f'{nombre} lleva {hoy_res.descargas} descargas de «{lb}» hoy.', lectura)
    if reglas.horario_activa and tipo == 'descarga':
        local = timezone.localtime(ahora) if timezone.is_aware(ahora) else ahora
        if local.weekday() >= 5 or not (reglas.horario_desde <= local.hour < reglas.horario_hasta):
            _alerta('fuera_horario', user, ','.join(sorted(r.por_base)), ahora,
                    f'{nombre} descargó «{lectura.programa}» el {local:%d/%m} a las {local:%H:%M}.', lectura,
                    una_por_dia=False)
