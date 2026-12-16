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
    return timezone.now().date().year   # USE_TZ=False: no usar localdate()


def leer_anio(request):
    """Año pedido en ?anio=; si falta o es raro (no dígitos, fuera de rango), el actual."""
    crudo = (request.GET.get('anio') or '').strip()
    actual = anio_actual()
    if crudo.isdecimal() and len(crudo) == 4 and ANIO_MIN <= int(crudo) <= actual + 1:
        return int(crudo)
    return actual


def anios_disponibles(seleccionado=None):
    """Años con fichas (por date) + el actual (+ el elegido), de más reciente a más antiguo."""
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
