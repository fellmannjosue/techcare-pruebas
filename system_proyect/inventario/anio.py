"""<--- hecho por claude code (16-dic-2026): inventario de equipos por AÑO («Confirmar equipos»).

Regla única (la usan el hub de Servicio técnico, las 6 páginas de inventario y sus Excel/PDF):
  * ANIO_BASE = 2026: todo equipo existente cuenta en 2026 SIN fila (salvo los dados de alta en un año posterior).
  * Para un año > ANIO_BASE solo cuentan los equipos con fila InventarioAnual de ese año: los «pasados» a mano
    (botón «Pasar a <año>») o los dados de alta ese año (es_alta=True, entran directo).
  * Un equipo dado de alta en un año posterior NO aparece en 2026 ni en años anteriores.
  * Nada se borra ni se mueve: es el mismo registro y el mismo Asset ID, así que Red, DataShow (reservas) y
    Mantenimiento siguen enlazados igual. El año se lee con mantenimiento.anio para que sea el mismo en todo el sistema.
"""
from django.db import transaction

from mantenimiento import anio as anio_lib
from .models import Computadora, DataShow, Impresora, InventarioAnual, Monitor, Router, Televisor

ANIO_BASE = 2026

# tipo -> (modelo, etiqueta singular, etiqueta plural)
TIPOS = {
    'computadora': (Computadora, 'computadora', 'computadoras'),
    'monitor': (Monitor, 'monitor', 'monitores'),
    'televisor': (Televisor, 'televisor', 'televisores'),
    'impresora': (Impresora, 'impresora', 'impresoras'),
    'router': (Router, 'router', 'routers'),
    'datashow': (DataShow, 'DataShow', 'DataShows'),
}
TIPO_POR_MODELO = {v[0]: k for k, v in TIPOS.items()}


def tabla_lista():
    """False si la tabla InventarioAnual aún no existe (código desplegado antes de migrar): el sitio sigue como antes."""
    from django.core.cache import cache
    ok = cache.get('tc_inv_anual_tabla')
    if ok is None:
        try:
            InventarioAnual.objects.exists()
            ok = True
        except Exception:
            ok = False
        cache.set('tc_inv_anual_tabla', ok, 600 if ok else 30)
    return ok


def _filas(tipo, anio):
    return InventarioAnual.objects.filter(tipo=tipo, anio=anio)


def _altas_posteriores(tipo, anio):
    """ids dados de alta en un año posterior a `anio` (no existían todavía)."""
    return InventarioAnual.objects.filter(tipo=tipo, es_alta=True, anio__gt=anio).values('objeto_id')


def filtrar(qs, tipo, anio):
    """Equipos que cuentan en `anio` (qs es el queryset del modelo de ese tipo)."""
    if not tabla_lista():
        return qs if anio <= ANIO_BASE else qs.none()
    if anio <= ANIO_BASE:
        return qs.exclude(pk__in=_altas_posteriores(tipo, anio))
    return qs.filter(pk__in=_filas(tipo, anio).values('objeto_id'))


def contar(tipo, anio):
    return filtrar(TIPOS[tipo][0].objects.all(), tipo, anio).count()


def pendientes_de_confirmar(tipo, anio):
    """Equipos aún sin pasar a `anio` (vacío si anio <= ANIO_BASE). Sin los dados de alta en años posteriores."""
    if anio <= ANIO_BASE or not tabla_lista():
        return TIPOS[tipo][0].objects.none()
    return (TIPOS[tipo][0].objects.exclude(pk__in=_filas(tipo, anio).values('objeto_id'))
            .exclude(pk__in=_altas_posteriores(tipo, anio)).order_by('asset_id'))


def confirmar(tipo, ids, anio, usuario=None):
    """Pasa los equipos `ids` a `anio`. Idempotente: no duplica. Devuelve cuántos se pasaron de verdad."""
    if anio <= ANIO_BASE or tipo not in TIPOS:
        return 0
    validos = pendientes_de_confirmar(tipo, anio).filter(pk__in=ids).values_list('pk', flat=True)
    n = 0
    with transaction.atomic():
        for pk in validos:
            _, creado = InventarioAnual.objects.get_or_create(
                tipo=tipo, objeto_id=pk, anio=anio,
                defaults={'confirmado_por': usuario if getattr(usuario, 'pk', None) else None})
            n += int(creado)
    return n


def registrar_alta(obj, anio, usuario=None):
    """El equipo nuevo entra directo al `anio` si es posterior a ANIO_BASE (si no, no hace falta fila)."""
    tipo = TIPO_POR_MODELO.get(type(obj))
    if not tipo or anio <= ANIO_BASE or not tabla_lista():
        return False
    _, creado = InventarioAnual.objects.get_or_create(
        tipo=tipo, objeto_id=obj.pk, anio=anio,
        defaults={'es_alta': True, 'confirmado_por': usuario if getattr(usuario, 'pk', None) else None})
    return creado


def contexto(request, tipo):
    """Variables para el selector de año y el panel «Pendientes» de una página de inventario."""
    ctx = anio_lib.contexto(request)
    anio = ctx['anio']
    pend = list(pendientes_de_confirmar(tipo, anio)) if anio > ANIO_BASE else []
    ctx.update({
        'inv_tipo': tipo, 'inv_etiqueta': TIPOS[tipo][2], 'inv_anio_nuevo': anio > ANIO_BASE,
        'inv_pendientes': pend, 'inv_pendientes_n': len(pend),
        'inv_qs': ctx['anio_qs'],   # '' o '?anio=AAAA' para encadenar enlaces (exportar)
    })
    return ctx
