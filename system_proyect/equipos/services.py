# <--- hecho por claude code (11-dic-2026): lógica del monitoreo de equipos (.exe).
import ipaddress
import re
import uuid

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from .models import ActividadEquipo, Equipo, EventoEquipo

ENCABEZADO = 'HTTP_X_TECHCARE_EQUIPO'
MAX_LISTA = 8
_MAC = re.compile(r'^[0-9a-f]{2}(:[0-9a-f]{2}){5}$')
_TEXTO_OK = re.compile(r'[^\w .,@()\-+/#:]', re.UNICODE)


def _texto(v, largo):
    if not isinstance(v, str):
        return ''
    return _TEXTO_OK.sub('', v).strip()[:largo]


def _uuid(v):
    try:
        return uuid.UUID(str(v))
    except (ValueError, TypeError, AttributeError):
        return None


def _ips(lista):
    out = []
    for v in (lista if isinstance(lista, list) else [])[:MAX_LISTA * 2]:
        try:
            ip = ipaddress.ip_address(str(v).strip())
        except ValueError:
            continue
        if not (ip.is_loopback or ip.is_link_local or ip.is_unspecified) and str(ip) not in out:
            out.append(str(ip))
        if len(out) >= MAX_LISTA:
            break
    return out


def _macs(lista):
    out = []
    for v in (lista if isinstance(lista, list) else [])[:MAX_LISTA * 2]:
        m = str(v).strip().lower().replace('-', ':')
        if _MAC.match(m) and m != '00:00:00:00:00:00' and m not in out:
            out.append(m)
        if len(out) >= MAX_LISTA:
            break
    return out


def limpiar_latido(data):
    """Valida lo que manda el .exe. Devuelve (dict limpio, None) o (None, motivo)."""
    if not isinstance(data, dict):
        return None, 'formato'
    eid = _uuid(data.get('equipo_id'))
    if eid is None:
        return None, 'equipo_id'
    evento = data.get('evento') or 'latido'
    if evento not in ('abierta', 'latido', 'cerrada'):
        return None, 'evento'
    return {
        'equipo_id': eid,
        'evento': evento,
        'hostname': _texto(data.get('hostname'), 100),
        'usuario_windows': _texto(data.get('usuario_windows'), 100),
        'so': _texto(data.get('so'), 100),
        'version_app': _texto(data.get('version_app'), 30),
        'ips_locales': _ips(data.get('ips')),
        'macs': _macs(data.get('macs')),
    }, None


def _evento(equipo, tipo, usuario=None, **detalle):
    EventoEquipo.objects.create(equipo=equipo, tipo=tipo,
                                usuario=usuario if (usuario and usuario.is_authenticated) else None,
                                detalle=detalle)


@transaction.atomic
def registrar_latido(datos, ip_vista, usuario=None):
    """Guarda el estado del equipo y registra SOLO lo que cambió.
    Un equipo NUEVO solo se da de alta con sesión iniciada (el latido es público: sin esta
    regla cualquiera podría crear equipos falsos, y nada se borra). Devuelve el equipo o None."""
    ahora = timezone.now()
    con_sesion = usuario is not None and usuario.is_authenticated
    equipo = Equipo.objects.select_for_update().filter(equipo_id=datos['equipo_id']).first()
    nuevo = False
    if equipo is None:
        if not con_sesion:
            return None
        try:
            with transaction.atomic():
                equipo = Equipo.objects.create(
                    equipo_id=datos['equipo_id'],
                    **{k: datos[k] for k in ('hostname', 'usuario_windows', 'so', 'version_app', 'ips_locales', 'macs')})
            nuevo = True
        except IntegrityError:   # dos latidos simultáneos del mismo equipo nuevo
            equipo = Equipo.objects.select_for_update().get(equipo_id=datos['equipo_id'])
    if nuevo:
        _evento(equipo, 'registro', usuario, hostname=datos['hostname'], ips=datos['ips_locales'])
    else:
        if datos['ips_locales'] and datos['ips_locales'] != equipo.ips_locales:
            _evento(equipo, 'cambio_ip', usuario, antes=equipo.ips_locales, ahora=datos['ips_locales'])
        if datos['version_app'] and datos['version_app'] != equipo.version_app:
            _evento(equipo, 'cambio_version', usuario, antes=equipo.version_app, ahora=datos['version_app'])
        if datos['usuario_windows'] and datos['usuario_windows'] != equipo.usuario_windows:
            _evento(equipo, 'cambio_usuario_windows', usuario,
                    antes=equipo.usuario_windows, ahora=datos['usuario_windows'])
        for k in ('hostname', 'usuario_windows', 'so', 'version_app', 'ips_locales', 'macs'):
            if datos[k]:
                setattr(equipo, k, datos[k])

    estaba_activo = equipo.en_linea
    if datos['evento'] == 'cerrada':
        if equipo.abierta or nuevo:
            _evento(equipo, 'cerrada', usuario)
        equipo.abierta = False
    else:
        if not estaba_activo:
            _evento(equipo, 'abierta', usuario)
        equipo.abierta = True
        # Sesión que sigue viva al reabrir el .exe (cookie de días) o usuario distinto: no hubo
        # login en esta PC, así que se deja un login IMPLÍCITO para que la auditoría la cubra.
        if con_sesion and (equipo.usuario_actual_id != usuario.pk or not estaba_activo or nuevo):
            _evento(equipo, 'login', usuario, implicito=True)

    if con_sesion and equipo.usuario_actual_id != usuario.pk:
        equipo.usuario_actual = usuario
        equipo.usuario_actual_desde = ahora
    equipo.ultima_vez = ahora
    equipo.ip_vista = ip_vista
    equipo.save()
    return equipo


def equipo_de_request(request):
    """Equipo conocido que identifica la petición (encabezado del .exe), o None."""
    if hasattr(request, '_tc_equipo'):
        return request._tc_equipo
    eq = None
    eid = _uuid(request.META.get(ENCABEZADO, ''))
    if eid is not None:
        eq = Equipo.objects.filter(equipo_id=eid).first()
    request._tc_equipo = eq
    return eq


def registrar_sesion(request, usuario, tipo):
    """login/logout hechos desde un equipo con el .exe."""
    eq = equipo_de_request(request)
    if eq is None:
        return
    _evento(eq, tipo, usuario)
    if tipo == 'login':
        Equipo.objects.filter(pk=eq.pk).update(usuario_actual=usuario, usuario_actual_desde=timezone.now())
    elif eq.usuario_actual_id == getattr(usuario, 'pk', None):
        Equipo.objects.filter(pk=eq.pk).update(usuario_actual=None, usuario_actual_desde=None)


def contar_pagina(equipo, usuario, ruta):
    """+1 página vista en el programa de esa ruta (un contador por día/usuario/programa)."""
    from core.programas import programa_de_ruta
    p = programa_de_ruta(ruta)
    clave, label = (p['key'], p['label']) if p else ('otros', 'Otras pantallas')
    ahora = timezone.now()
    hoy = ahora.date()
    n = ActividadEquipo.objects.filter(equipo=equipo, usuario=usuario, fecha=hoy, programa=clave).update(
        paginas=F('paginas') + 1, ultima=ahora)
    if n:
        return
    try:
        with transaction.atomic():
            ActividadEquipo.objects.create(equipo=equipo, usuario=usuario, fecha=hoy, programa=clave,
                                           programa_label=label, paginas=1, primera=ahora, ultima=ahora)
    except IntegrityError:
        ActividadEquipo.objects.filter(equipo=equipo, usuario=usuario, fecha=hoy, programa=clave).update(
            paginas=F('paginas') + 1, ultima=ahora)
