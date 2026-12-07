"""<--- hecho por claude code (26-nov-2026): Inventario ↔ Red · Dispositivos.

Las computadoras, televisores y routers del INVENTARIO aparecen solos en Red → Dispositivos cuando tienen una IP
válida, para administrar las VLAN. La IP se sincroniza en los DOS sentidos:
  · inventario → Red: al guardar el equipo en el inventario se crea/actualiza su dispositivo (nombre, modelo, serie,
    IP, VLAN que contiene esa IP, responsable) y su dirección queda «asignada» en el IPAM si cae en una VLAN.
  · Red → inventario: si la IP del dispositivo cambia en Red (edición o migración de VLAN), se escribe en el equipo.
Una guarda (atributo _tc_sync en la instancia) evita que un lado vuelva a disparar al otro.
"""
import ipaddress
import logging

log = logging.getLogger(__name__)

IP_INVALIDAS = {'0.0.0.0', '255.255.255.255', '127.0.0.1'}


def _modelos():
    from inventario.models import Computadora, Router, Televisor
    return {
        'computadora': {'modelo': Computadora, 'campo_ip': 'ip', 'tipo': 'computadora'},
        'televisor': {'modelo': Televisor, 'campo_ip': 'ip', 'tipo': 'televisor'},
        'router': {'modelo': Router, 'campo_ip': 'ip_uso', 'tipo': 'router'},
    }


def ip_valida(ip):
    """Solo IPv4 reales: vacía, 0.0.0.0, loopback, etc. no cuentan como IP del equipo."""
    try:
        a = ipaddress.IPv4Address(str(ip or '').strip())
    except ValueError:
        return None
    if str(a) in IP_INVALIDAS or a.is_unspecified or a.is_loopback or a.is_multicast:
        return None
    return str(a)


def vlan_de_ip(ip):
    """La VLAN cuya subred contiene la IP (o None: p. ej. la red actual 192.168.12.x aún sin VLAN)."""
    from .models import VLAN
    if not ip:
        return None
    a = ipaddress.IPv4Address(ip)
    for v in VLAN.objects.all():
        r = v.red
        if r and a in r:
            return v
    return None


def _datos(origen, obj):
    """Campos del dispositivo a partir del equipo del inventario."""
    if origen == 'computadora':
        nombre = f'{obj.asset_id} · {obj.asignado_a}' if obj.asignado_a else obj.asset_id
        return {'nombre': nombre[:120], 'modelo': (obj.modelo or '')[:80], 'numero_serie': (obj.serie or '')[:80],
                'responsable': (obj.asignado_a or '')[:120], 'codigo_interno': obj.asset_id[:40]}
    if origen == 'televisor':
        nombre = f'{obj.asset_id} · {obj.grado}' if obj.grado else obj.asset_id
        return {'nombre': nombre[:120], 'modelo': (obj.modelo or '')[:80], 'numero_serie': (obj.serie or '')[:80],
                'codigo_interno': obj.asset_id[:40]}
    nombre = f'{obj.asset_id} · {obj.nombre_router}' if obj.nombre_router else obj.asset_id
    return {'nombre': nombre[:120], 'modelo': (obj.modelo or '')[:80], 'numero_serie': (obj.serie or '')[:80],
            'codigo_interno': obj.asset_id[:40]}


def _ipam(dev, ip_anterior=None):
    """Deja la dirección del IPAM asignada a este dispositivo y libera la que tenía antes. Nunca rompe el guardado."""
    from .models import IPAddress
    from . import services
    try:
        # libera TODA dirección que el IPAM tenga a nombre de este dispositivo y que ya no sea la suya
        for viejo in IPAddress.objects.filter(dispositivo=dev, estado='asignada').exclude(direccion=dev.ip or ''):
            services.liberar_ip(viejo)
        if dev.ip and dev.vlan_id:
            nueva = IPAddress.objects.filter(vlan_id=dev.vlan_id, direccion=dev.ip).first()
            if nueva and (nueva.dispositivo_id in (None, dev.pk)) and nueva.estado in ('libre', 'asignada', 'reservada'):
                services.asignar_ip(nueva, dispositivo=dev, hostname=dev.nombre[:60],
                                    responsable=dev.responsable, descripcion=f'Inventario {dev.codigo_interno}')
    except Exception as e:                                  # fuera de rango asignable, ocupada por otro, etc.
        log.info('sync inventario→IPAM %s %s: %s', dev.codigo_interno, dev.ip, e)


def desde_inventario(origen, obj):
    """Inventario → Red. Crea o actualiza el dispositivo; si el equipo no tiene IP válida y ya existía, se le quita la IP."""
    from .models import Device
    if getattr(obj, '_tc_sync', False):
        return None
    cfg = _modelos()[origen]
    ip = ip_valida(getattr(obj, cfg['campo_ip'], None))
    dev = Device.objects.filter(origen_inventario=origen, origen_id=obj.pk).first()
    if dev is None and not ip:
        return None
    nuevo = dev is None
    if nuevo:
        dev = Device(origen_inventario=origen, origen_id=obj.pk, tipo=cfg['tipo'], estado='activo')
    ip_anterior = dev.ip
    for k, v in _datos(origen, obj).items():
        setattr(dev, k, v)
    dev.ip = ip
    dev.vlan = vlan_de_ip(ip)
    if not nuevo and not ip:
        dev.estado = 'desconectado'
    elif dev.estado == 'desconectado':
        dev.estado = 'activo'
    dev._tc_sync = True
    dev.save()
    _ipam(dev, ip_anterior)
    return dev


def desde_red(dev):
    """Red → inventario: escribe la IP del dispositivo en el equipo (solo si es una IP válida y cambió)."""
    if getattr(dev, '_tc_sync', False) or not dev.origen_inventario or not dev.origen_id:
        return
    ip = ip_valida(dev.ip)
    if not ip:
        return                                  # el inventario exige IP: vaciarla en Red no la borra allá
    cfg = _modelos().get(dev.origen_inventario)
    if not cfg:
        return
    obj = cfg['modelo'].objects.filter(pk=dev.origen_id).first()
    if obj is None or getattr(obj, cfg['campo_ip']) == ip:
        return
    setattr(obj, cfg['campo_ip'], ip)
    obj._tc_sync = True
    obj.save()
    _ipam(dev, None)
    log.info('sync Red→inventario %s %s → %s', dev.origen_inventario, obj.pk, ip)


def baja_en_inventario(origen, obj):
    """El equipo se borró del inventario: su dispositivo queda «retirado» y sin IP (no se borra: puede tener enlaces)."""
    from .models import Device
    dev = Device.objects.filter(origen_inventario=origen, origen_id=obj.pk).first()
    if not dev:
        return
    ip_anterior = dev.ip
    dev.ip, dev.vlan, dev.estado = None, None, 'retirado'
    dev._tc_sync = True
    dev.save()
    _ipam(dev, ip_anterior)


def conectar_senales():
    from django.db.models.signals import post_delete, post_save
    from .models import Device

    for origen, cfg in _modelos().items():
        def _guardado(sender, instance, origen=origen, **kw):
            try:
                desde_inventario(origen, instance)
            except Exception:
                log.exception('sync inventario→Red falló (%s %s)', origen, instance.pk)

        def _borrado(sender, instance, origen=origen, **kw):
            try:
                baja_en_inventario(origen, instance)
            except Exception:
                log.exception('baja inventario→Red falló (%s %s)', origen, instance.pk)

        # weak=False: son funciones internas (ver AGENTS.md: si no, Python las descarta y la señal nunca corre)
        post_save.connect(_guardado, sender=cfg['modelo'], weak=False, dispatch_uid=f'tc_sync_inv_red_{origen}')
        post_delete.connect(_borrado, sender=cfg['modelo'], weak=False, dispatch_uid=f'tc_baja_inv_red_{origen}')

    def _dev_guardado(sender, instance, **kw):
        try:
            desde_red(instance)
        except Exception:
            log.exception('sync Red→inventario falló (dispositivo %s)', instance.pk)

    post_save.connect(_dev_guardado, sender=Device, weak=False, dispatch_uid='tc_sync_red_inv')


def sincronizar_todo():
    """Pasa todo el inventario a Red (comando sincronizar_inventario_red). Devuelve el resumen."""
    from collections import Counter
    res = {}
    for origen, cfg in _modelos().items():
        objs = list(cfg['modelo'].objects.all())
        ips = Counter(ip_valida(getattr(o, cfg['campo_ip'])) for o in objs)
        creados = sin_ip = 0
        for o in objs:
            if desde_inventario(origen, o) is None:
                sin_ip += 1
            else:
                creados += 1
        res[origen] = {'total': len(objs), 'en_red': creados, 'sin_ip': sin_ip,
                       'ip_repetidas': {ip: n for ip, n in ips.items() if ip and n > 1}}
    return res
