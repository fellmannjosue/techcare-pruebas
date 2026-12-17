"""<--- hecho por claude code (16-dic-2026): selector de AÑO de Servicio técnico.

Regla única (la usan el hub, las páginas por tipo y los reportes):
  * El año sale de ?anio= (por defecto, el año actual). Se filtra por la columna date de la ficha.
  * Un año distinto del actual solo muestra las fichas de ese año (2027 arranca «en blanco»: no se mueve ni se borra nada).
  * EXCEPCIÓN, pendientes vivos: un PRÉSTAMO abierto (status Pendiente o En Proceso) de un año anterior sigue visible en el
    año actual con la marca «de <año>», porque el equipo todavía está prestado. Lo mismo vale para las alertas del hub
    (pendientes_vivos): una ficha sin cerrar nunca desaparece por cambiar de año.
  * La numeración (record_id ANAMAES…) NO depende del año: sigue corrida.
"""
import datetime

from django.db.models import Q
from django.utils import timezone

ANIO_MIN = 2000
ESTADOS_ABIERTOS = ('Pendiente', 'En Proceso')


def anio_actual():
    """Año VIGENTE de core.AnioSistema (Configuración → Años del sistema); sin tabla o sin vigente, el del calendario."""
    from core import anio_sistema
    return anio_sistema.vigente() or timezone.now().date().year   # USE_TZ=False: no usar localdate()


SESION_CLAVE = 'tc_anio'


def _anio_valido(crudo, actual):
    crudo = str(crudo or '').strip()
    from core import anio_sistema
    if crudo.isdecimal() and len(crudo) == 4 and ANIO_MIN <= int(crudo) <= max(actual + 1, anio_sistema.tope()):
        return int(crudo)
    return None


def leer_anio(request):
    """<--- hecho por claude code (16-dic-2026): año GLOBAL. Prioridad: ?anio= válido (se GUARDA en la sesión) →
    sesión (tc_anio) válida → año actual. Un ?anio= raro se ignora y se cae a la sesión/actual."""
    actual = anio_actual()
    sesion = getattr(request, 'session', None)
    pedido = _anio_valido(request.GET.get('anio'), actual)
    if pedido is not None:
        if sesion is not None and sesion.get(SESION_CLAVE) != pedido:
            sesion[SESION_CLAVE] = pedido
        return pedido
    if sesion is not None:
        guardado = _anio_valido(sesion.get(SESION_CLAVE), actual)
        if guardado is not None:
            return guardado
    return actual


def guardar_anio(request, crudo):
    """Guarda el año en la sesión si es válido; devuelve el año o None (no cambia nada)."""
    valido = _anio_valido(crudo, anio_actual())
    if valido is not None:
        request.session[SESION_CLAVE] = valido
    return valido


def anios_disponibles(seleccionado=None):
    """Años con fichas (por date) + el actual (+ el elegido), de más reciente a más antiguo."""
    from core import anio_sistema
    if anio_sistema.filas():   # <--- hecho por claude code (16-dic-2026): con la tabla de años manda ella (los ocultos no salen)
        anios = set(anio_sistema.visibles()) | {anio_actual()}
        if seleccionado:
            anios.add(seleccionado)
        return sorted(anios, reverse=True)
    from .models import MaintenanceRecord
    anios = {d.year for d in MaintenanceRecord.objects.dates('date', 'year')}
    anios.add(anio_actual())
    anios.add(anio_actual() + 1)   # <--- hecho por claude code (16-dic-2026): año siguiente para ver «en blanco»
    if seleccionado:
        anios.add(seleccionado)
    return sorted(anios, reverse=True)


def rango(anio):
    return datetime.date(anio, 1, 1), datetime.date(anio + 1, 1, 1)


def q_anio(anio):
    """Q de las fichas del año; en el año actual suma los préstamos abiertos de años anteriores."""
    ini, fin = rango(anio)
    q = Q(date__gte=ini, date__lt=fin)
    if anio == anio_actual():
        q |= Q(tipo_equipo='prestamo', status__in=ESTADOS_ABIERTOS, date__lt=ini)
    return q


def filtrar(qs, anio):
    return qs.filter(q_anio(anio))


def pendientes_vivos(qs, anio):
    """Fichas sin cerrar con fecha hasta el fin de ese año (las de años anteriores NO desaparecen)."""
    return qs.exclude(status='Completado').filter(date__lt=rango(anio)[1])


def marcar_de_anio(registros, anio):
    """Pone de_anio (año de origen) a los registros arrastrados de otro año; None al resto."""
    for r in registros:
        r.de_anio = r.date.year if r.date and r.date.year != anio else None


def contexto(request, anio=None):
    """Variables para la plantilla del selector (_anio_selector.html) y los enlaces."""
    anio = anio or leer_anio(request)
    actual = anio_actual()
    return {
        'anio': anio, 'anio_actual': actual, 'anios': anios_disponibles(anio),
        'anio_qs': '' if anio == actual else f'?anio={anio}',   # para encadenar enlaces (vacío = año actual)
    }
