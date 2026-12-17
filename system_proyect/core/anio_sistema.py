"""<--- hecho por claude code (16-dic-2026): años del sistema (tabla core.AnioSistema) con caché de 60 s.

Regla: si la tabla está vacía o falla, todo se comporta como antes (año del calendario). La siembra (2026 vigente + 2027)
solo ocurre desde la pantalla «Años del sistema» (nunca en una petición cualquiera: el auditor corre en rollback)."""
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

CLAVE_CACHE = 'tc_anios_sistema_v1'
TTL = 60
ANIO_MIN, ANIO_MAX = 2000, 2100


def invalidar():
    cache.delete(CLAVE_CACHE)


def filas():
    """Lista de dicts anio/vigente/visible/cerrado (de mayor a menor año); [] si no hay tabla o está vacía."""
    datos = cache.get(CLAVE_CACHE)
    if datos is None:
        try:
            from core.models import AnioSistema
            datos = list(AnioSistema.objects.order_by('-anio').values('anio', 'vigente', 'visible', 'cerrado'))
        except Exception:   # tabla aún sin migrar: se recuerda 60 s para no fallar una consulta por petición
            datos = []
        cache.set(CLAVE_CACHE, datos, TTL)
    return datos


def vigente():
    for f in filas():
        if f['vigente']:
            return f['anio']
    return None


def visibles():
    return [f['anio'] for f in filas() if f['visible']]


def tope():
    """Mayor año guardado en la tabla (0 si no hay): ?anio= lo acepta aunque supere al calendario + 1."""
    return max([f['anio'] for f in filas()] or [0])


def anio_cerrado(anio):
    """True si ese año está marcado como cerrado (solo lectura). Hoy NO bloquea nada: queda listo para conectarse."""
    return any(f['anio'] == anio and f['cerrado'] for f in filas())


def sembrar(usuario=None):
    """Si la tabla está vacía crea 2026 (vigente, visible) y 2027 (visible). Devuelve True si sembró."""
    from core.models import AnioSistema
    with transaction.atomic():
        if AnioSistema.objects.select_for_update().exists():
            return False
        u = usuario if getattr(usuario, 'pk', None) else None
        AnioSistema.objects.create(anio=2026, vigente=True, visible=True, actualizado_por=u)
        AnioSistema.objects.create(anio=2027, vigente=False, visible=True, actualizado_por=u)
    invalidar()
    return True


def calendario():
    return timezone.now().date().year   # USE_TZ=False: no usar localdate()
