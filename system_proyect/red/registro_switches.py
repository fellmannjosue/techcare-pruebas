"""<--- hecho por claude code (26-nov-2026): paso «Switches y enlaces» del formulario único de Infraestructura.

Los switches se registran A MANO dentro del gabinete (filas sw_*) y los enlaces entre ellos o hacia switches /
equipos ya registrados (filas ln_*). Todo llega como listas paralelas (una posición por fila) y se valida aquí.
Cada switch nuevo recibe su Device automático (un NetworkLink une dispositivos), sus puertos y su lugar en el rack.
"""
import ipaddress
import json

from .models import Device, NetworkLink, RackItem, Switch, SwitchPort, VLAN

MAX_FILAS = 48
TIPOS_ENLACE = {t for t, _ in NetworkLink.TIPOS}
MODOS_ENLACE = {m for m, _ in NetworkLink.MODOS}


# <--- hecho por claude code (26-nov-2026): equipos que se CONECTAN a los switches (servidores, NVR, router…): se crean
# como dispositivos de Red (enlazables, con IP y VLAN) y, si se indica la U, también con su lugar en el rack.
TIPOS_EQUIPO = ('servidor', 'nvr', 'router', 'mikrotik', 'access_point', 'computadora', 'ups', 'pbx',
                'fibra_conv', 'reloj', 'otro')
RACK_DE_EQUIPO = {'servidor': 'servidor', 'nvr': 'nvr', 'router': 'router', 'mikrotik': 'router',
                  'fibra_conv': 'mediaconv', 'ups': 'ups'}
COLS_EQUIPO = ['dv_key', 'dv_tipo', 'dv_nombre', 'dv_fabricante', 'dv_modelo', 'dv_ip', 'dv_u_pos', 'dv_u_alto', 'dv_obs']


class EnlaceInvalido(Exception):
    pass


def _entero(v, defecto, minimo, maximo):
    v = (v or '').strip()
    n = int(v) if v.isdecimal() else defecto
    return max(minimo, min(n, maximo))


def leer_switches(P):
    """Filas de switches nuevos. Devuelve (filas, errores). Una fila sin nombre se ignora."""
    cols = ['sw_key', 'sw_nombre', 'sw_fabricante', 'sw_modelo', 'sw_ip', 'sw_puertos', 'sw_sfp',
            'sw_poe', 'sw_adm', 'sw_u_pos', 'sw_u_alto']
    listas = [P.getlist(c) for c in cols]
    filas, errores, claves = [], [], set()
    for i, vals in enumerate(list(zip(*listas))[:MAX_FILAS], start=1):
        d = dict(zip(cols, vals))
        nombre = (d['sw_nombre'] or '').strip()[:120]
        if not nombre:
            continue
        clave = (d['sw_key'] or '').strip()[:12] or f'n{i}'
        if clave in claves:
            clave = f'{clave}_{i}'
        claves.add(clave)
        ip = (d['sw_ip'] or '').strip()
        if ip:
            try:
                ip = str(ipaddress.IPv4Address(ip))
            except ValueError:
                errores.append(f'Switch «{nombre}»: la IP «{ip}» no es válida.')
                ip = ''
        filas.append({
            'key': clave, 'nombre': nombre,
            'fabricante': (d['sw_fabricante'] or '').strip()[:80],
            'modelo': (d['sw_modelo'] or '').strip()[:80], 'ip': ip,
            'puertos': _entero(d['sw_puertos'], 24, 0, 96), 'sfp': _entero(d['sw_sfp'], 0, 0, 16),
            'poe': d['sw_poe'] == '1', 'adm': d['sw_adm'] != '0',
            'u_pos': _entero(d['sw_u_pos'], 1, 1, 60), 'u_alto': _entero(d['sw_u_alto'], 1, 1, 4),
        })
    return filas, errores


def leer_equipos(P):
    """Filas de equipos nuevos que se conectan a los switches. U inicio vacía = no va montado en el rack."""
    listas = [P.getlist(c) for c in COLS_EQUIPO]
    filas, errores, claves = [], [], set()
    for i, vals in enumerate(list(zip(*listas))[:MAX_FILAS], start=1):
        d = dict(zip(COLS_EQUIPO, vals))
        nombre = (d['dv_nombre'] or '').strip()[:120]
        if not nombre:
            continue
        clave = (d['dv_key'] or '').strip()[:12] or f'e{i}'
        if clave in claves:
            clave = f'{clave}_{i}'
        claves.add(clave)
        ip = (d['dv_ip'] or '').strip()
        if ip:
            try:
                ip = str(ipaddress.IPv4Address(ip))
            except ValueError:
                errores.append(f'Equipo «{nombre}»: la IP «{ip}» no es válida.')
                ip = ''
        u = (d['dv_u_pos'] or '').strip()
        filas.append({
            'key': clave, 'nombre': nombre,
            'tipo': d['dv_tipo'] if d['dv_tipo'] in TIPOS_EQUIPO else 'otro',
            'fabricante': (d['dv_fabricante'] or '').strip()[:80],
            'modelo': (d['dv_modelo'] or '').strip()[:80], 'ip': ip,
            'u_pos': _entero(u, 1, 1, 60) if u.isdecimal() else None,
            'u_alto': _entero(d['dv_u_alto'], 1, 1, 20),
            'obs': (d['dv_obs'] or '').strip()[:200],
        })
    return filas, errores


def leer_enlaces(P, claves_nuevas, claves_equipos=()):
    """Filas de enlaces. Extremo = 'n:<clave>' (switch nuevo del formulario), 's:<pk>' (switch existente)
    'e:<clave>' (equipo nuevo del formulario) o 'd:<pk>' (equipo existente). Devuelve (filas, errores)."""
    cols = ['ln_origen', 'ln_p_origen', 'ln_destino', 'ln_p_destino', 'ln_tipo', 'ln_modo', 'ln_vlan', 'ln_vlans']
    listas = [P.getlist(c) for c in cols]
    filas, errores = [], []
    for i, vals in enumerate(list(zip(*listas))[:MAX_FILAS], start=1):
        d = dict(zip(cols, vals))
        o, de = (d['ln_origen'] or '').strip(), (d['ln_destino'] or '').strip()
        if not o and not de:
            continue
        etiqueta = f'Enlace {i}'
        ok = True
        for ext, campo in ((o, 'origen'), (de, 'destino')):
            pref, _, val = ext.partition(':')
            valido = ((pref == 'n' and val in claves_nuevas) or (pref == 'e' and val in claves_equipos)
                      or (pref in ('s', 'd') and val.isdecimal()))
            if not valido:
                errores.append(f'{etiqueta}: elija el {campo}.'); ok = False
        if ok and o == de and (d['ln_p_origen'] or '') == (d['ln_p_destino'] or ''):
            errores.append(f'{etiqueta}: un puerto no puede conectarse consigo mismo.'); ok = False
        vlan = (d['ln_vlan'] or '').strip()
        if not ok:
            continue
        filas.append({
            'n': i, 'origen': o, 'p_origen': _entero(d['ln_p_origen'], 0, 0, 200),
            'destino': de, 'p_destino': _entero(d['ln_p_destino'], 0, 0, 200),
            'tipo': d['ln_tipo'] if d['ln_tipo'] in TIPOS_ENLACE else 'rj45',
            'modo': d['ln_modo'] if d['ln_modo'] in MODOS_ENLACE else 'simple',
            'vlan': int(vlan) if vlan.isdecimal() else None,
            'vlans': (d['ln_vlans'] or '').strip()[:120],
        })
    return filas, errores


def filas_para_reintentar(P):
    """Lo que escribió la persona, para volver a pintar las filas si el formulario regresa con errores."""
    def tabla(cols):
        return [dict(zip(cols, v)) for v in list(zip(*[P.getlist(c) for c in cols]))[:MAX_FILAS]]
    return json.dumps({
        'sw': tabla(['sw_key', 'sw_nombre', 'sw_fabricante', 'sw_modelo', 'sw_ip', 'sw_puertos', 'sw_sfp',
                     'sw_poe', 'sw_adm', 'sw_u_pos', 'sw_u_alto']),
        'dv': tabla(COLS_EQUIPO),
        'ln': tabla(['ln_origen', 'ln_p_origen', 'ln_destino', 'ln_p_destino', 'ln_tipo', 'ln_modo',
                     'ln_vlan', 'ln_vlans']),
    })


def _crear_puertos(sw, rj45, sfp, poe, usuario):
    for n in range(1, rj45 + sfp + 1):
        es_sfp = n > rj45
        SwitchPort.objects.create(switch=sw, numero=n, nombre=(f'SFP{n - rj45}' if es_sfp else f'GE{n}'),
                                  tipo='sfp' if es_sfp else 'rj45', poe_disponible=poe and not es_sfp,
                                  creado_por=usuario, modificado_por=usuario)


def _device_de_switch(sw, usuario):
    """Un enlace une dispositivos: si el switch no tiene, se le crea uno (mismo nombre, IP y lugar)."""
    if sw.device_id:
        return sw.device
    dev = Device.objects.create(nombre=sw.nombre, tipo='switch_adm' if sw.administrable else 'switch_noadm',
                                fabricante=sw.fabricante, modelo=sw.modelo, ip=sw.ip_admin,
                                ubicacion=sw.ubicacion, gabinete=sw.gabinete, estado='activo',
                                creado_por=usuario, modificado_por=usuario)
    sw.device = dev
    sw.save(update_fields=['device'])
    return dev


def _ipam_equipo(dev):
    """Deja asignada en el IPAM la IP del equipo si cae en una VLAN. Nunca rompe el guardado."""
    from .models import IPAddress
    from . import services
    if not (dev.ip and dev.vlan_id):
        return
    try:
        d = IPAddress.objects.filter(vlan_id=dev.vlan_id, direccion=dev.ip).first()
        if d and d.dispositivo_id in (None, dev.pk) and d.estado in ('libre', 'reservada', 'asignada'):
            services.asignar_ip(d, dispositivo=dev, hostname=dev.nombre[:60], descripcion=f'Rack {dev.gabinete}')
    except Exception:
        pass


def guardar(gab, filas_sw, filas_ln, usuario, auditar, filas_dv=()):
    """Crea switches y enlaces. Corre DENTRO de la transacción del formulario: si un enlace no es válido
    lanza EnlaceInvalido y no queda nada guardado. Devuelve (n_switches, n_enlaces, avisos)."""
    from . import services
    avisos = []
    nuevos = {}
    for f in filas_sw:
        dev = Device.objects.create(nombre=f['nombre'], tipo='switch_adm' if f['adm'] else 'switch_noadm',
                                    fabricante=f['fabricante'], modelo=f['modelo'], ip=f['ip'] or None,
                                    ubicacion=gab.ubicacion, gabinete=gab, estado='activo',
                                    creado_por=usuario, modificado_por=usuario)
        sw = Switch.objects.create(device=dev, nombre=f['nombre'], fabricante=f['fabricante'], modelo=f['modelo'],
                                   ip_admin=f['ip'] or None, ubicacion=gab.ubicacion, gabinete=gab,
                                   administrable=f['adm'], poe=f['poe'], cantidad_puertos=f['puertos'],
                                   cantidad_puertos_sfp=f['sfp'], estado='activo',
                                   creado_por=usuario, modificado_por=usuario)
        _crear_puertos(sw, f['puertos'], f['sfp'], f['poe'], usuario)
        u_pos = min(f['u_pos'], gab.unidades_rack) if gab.unidades_rack else f['u_pos']
        RackItem.objects.create(gabinete=gab, nombre=f['nombre'][:80], tipo='switch', u_pos=u_pos,
                                u_alto=f['u_alto'], switch=sw, device=dev, color='#1d4ed8',
                                creado_por=usuario, modificado_por=usuario)
        if f['ip'] and Device.objects.filter(ip=f['ip']).exclude(pk=dev.pk).exists():
            avisos.append(f'La IP {f["ip"]} del switch «{sw.nombre}» ya la usa otro equipo.')
        auditar('Switch', sw)
        nuevos[f['key']] = sw

    from .sync_inventario import vlan_de_ip
    equipos = {}
    for f in filas_dv:
        dev = Device.objects.create(nombre=f['nombre'], tipo=f['tipo'], fabricante=f['fabricante'],
                                    modelo=f['modelo'], ip=f['ip'] or None, vlan=vlan_de_ip(f['ip']) if f['ip'] else None,
                                    ubicacion=gab.ubicacion, gabinete=gab, estado='activo', observaciones=f['obs'],
                                    creado_por=usuario, modificado_por=usuario)
        _ipam_equipo(dev)
        if f['u_pos']:
            u_pos = min(f['u_pos'], gab.unidades_rack) if gab.unidades_rack else f['u_pos']
            RackItem.objects.create(gabinete=gab, nombre=f['nombre'][:80], tipo=RACK_DE_EQUIPO.get(f['tipo'], 'otro'),
                                    u_pos=u_pos, u_alto=f['u_alto'], device=dev, observaciones=f['obs'],
                                    creado_por=usuario, modificado_por=usuario)
        if f['ip'] and Device.objects.filter(ip=f['ip']).exclude(pk=dev.pk).exists():
            avisos.append(f'La IP {f["ip"]} del equipo «{dev.nombre}» ya la usa otro equipo.')
        auditar('Dispositivo', dev)
        equipos[f['key']] = dev

    def extremo(valor):
        pref, _, val = valor.partition(':')
        if pref == 'e':
            return None, equipos[val]
        if pref == 'n':
            sw = nuevos[val]
            return sw, _device_de_switch(sw, usuario)
        if pref == 's':
            sw = Switch.objects.filter(pk=int(val)).first()
            if not sw:
                raise EnlaceInvalido('Uno de los switches elegidos ya no existe.')
            return sw, _device_de_switch(sw, usuario)
        dev = Device.objects.filter(pk=int(val)).first()
        if not dev:
            raise EnlaceInvalido('Uno de los equipos elegidos ya no existe.')
        return getattr(dev, 'switch', None), dev

    def puerto(sw, numero, etiqueta):
        if not numero:
            return None
        if sw is None:
            raise EnlaceInvalido(f'{etiqueta}: ese equipo no es un switch, deje el puerto vacío.')
        p = sw.puertos.filter(numero=numero).first()
        if not p:
            raise EnlaceInvalido(f'{etiqueta}: el switch «{sw.nombre}» no tiene el puerto {numero}.')
        return p

    n_ln = 0
    vlans_ok = set(VLAN.objects.values_list('pk', flat=True))
    for f in filas_ln:
        etq = f'Enlace {f["n"]}'
        sw_o, dev_o = extremo(f['origen'])
        sw_d, dev_d = extremo(f['destino'])
        p_o = puerto(sw_o, f['p_origen'], etq)
        p_d = puerto(sw_d, f['p_destino'], etq)
        nombre = (f'{sw_o.nombre if sw_o else dev_o.nombre}{" " + p_o.nombre if p_o else ""} ↔ '
                  f'{sw_d.nombre if sw_d else dev_d.nombre}{" " + p_d.nombre if p_d else ""}')[:120]
        ln = NetworkLink(nombre=nombre, tipo=f['tipo'], dispositivo_origen=dev_o, puerto_origen=p_o,
                         dispositivo_destino=dev_d, puerto_destino=p_d, modo=f['modo'],
                         vlan_nativa_id=f['vlan'] if f['vlan'] in vlans_ok else None,
                         vlans_permitidas=f['vlans'], estado='activo',
                         creado_por=usuario, modificado_por=usuario)
        errores, av = services.validar_link(ln)
        if errores:
            raise EnlaceInvalido(f'{etq}: ' + ' '.join(errores))
        ln.save()
        avisos.extend(f'{etq}: {a}' for a in av)
        # cada puerto queda anotado con lo que tiene conectado
        for p, otro_dev, otro_p in ((p_o, dev_d, p_d), (p_d, dev_o, p_o)):
            if p:
                p.dispositivo_conectado = otro_dev
                p.puerto_remoto = (otro_p.nombre if otro_p else '')[:40]
                p.estado_fisico = 'up'
                p.modificado_por = usuario
                p.save()
        auditar('Enlace', ln)
        n_ln += 1
    return len(filas_sw), n_ln, avisos, len(filas_dv)
