"""<--- hecho por claude code (13-nov-2026): Configuración → Sistema → Respaldo y limpieza de módulos.

Paso 1 «Guardar JSON general»: arma un ZIP con el JSON de cada tabla de los módulos elegidos (datos + catálogos +
historial) y los archivos subidos (fotos, PDFs, evidencias). Se guarda en el servidor y se descarga.
Paso 2 «Limpiar BD»: borra SOLO las tablas de datos (y su historial) de los módulos de un respaldo existente.
Candados: superusuario real, contraseña, frase «BORRAR TODO», respaldo de menos de RESPALDO_HORAS y sin datos nuevos
desde el respaldo, y todo en una transacción que se deshace si el borrado en cascada toca otra tabla.
El Reloj, el Inventario, los usuarios y la configuración NO están en el registro: nunca se tocan.
"""
import io
import json
import os
import re
import zipfile
from datetime import datetime, timedelta

from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.db import models, transaction
from django.db.models import Max

DIRECTORIO = '/home/admin2/backups/limpieza_modulos'
RESPALDO_HORAS = 12
FRASE = 'BORRAR TODO'
NOMBRE_RE = re.compile(r'^respaldo_\d{8}_\d{6}\.zip$')

# clave → título, ícono, tablas que se BORRAN, tablas que se CONSERVAN (solo van en el respaldo como referencia)
MODULOS = [
    {'clave': 'conducta', 'titulo': 'Coordinación Bilingüe y Colegio · conducta', 'icono': 'ti-clipboard-text', 'color': '#2563eb',
     'nota': 'Reportes conductuales, informativos, Progress Report, evidencias, tutorías y reforzamiento.',
     'borrar': ['conducta.ReporteConductual', 'conducta.ReporteInformativo', 'conducta.ProgressReport',
                'conducta.EvidenciaReporte', 'conducta.ConvocatoriaTutoria', 'conducta.ConvocatoriaAsignatura',
                'conducta.ConvocatoriaMarca', 'conducta.ConvocatoriaFirma', 'conducta.ReforzamientoMarca'],
     'conservar': ['conducta.IncisoConductual', 'conducta.MateriaDocenteBilingue', 'conducta.MateriaDocenteColegio',
                   'conducta.ConfiguracionCoordinador', 'conducta.ConfiguracionNotificacion',
                   'conducta.PeriodoEscolarConducta', 'conducta.VentanaProgressReport', 'conducta.TutoriaHorario',
                   'conducta.TutoriaGrupoMaestro', 'conducta.ReforzamientoConfig', 'conducta.ReforzamientoDocenteGrado']},
    {'clave': 'notas', 'titulo': 'Coordinación · Notas mitad de parcial', 'icono': 'ti-notes', 'color': '#7048e8', 'opcional': True,
     'nota': 'Comentarios de los maestros, revisiones, cierres y maestro guía. Las asignaciones de maestros se conservan.',
     'borrar': ['notas_parcial.NotaComentario', 'notas_parcial.RevisionFinalizada', 'notas_parcial.CierreNotas',
                'notas_parcial.MaestroGuia'],
     'conservar': ['notas_parcial.AsignacionMaestro']},
    {'clave': 'agendas', 'titulo': 'Coordinación · Agendas', 'icono': 'ti-calendar-week', 'color': '#e8590c', 'opcional': True,
     'nota': 'Agendas semanales y sus imágenes. Los grados y el bloqueo se conservan.',
     'borrar': ['agendas.Agenda', 'agendas.ImagenAgenda'],
     'conservar': ['agendas.GradoAgenda', 'agendas.AgendaBloqueoConfig']},
    {'clave': 'enfermeria', 'titulo': 'Enfermería', 'icono': 'ti-first-aid-kit', 'color': '#d63939',
     'nota': 'Atenciones médicas y uso de medicamentos. Médicos, proveedores, responsables, presentaciones e inventario de medicamentos se conservan.',
     'borrar': ['enfermeria.AtencionMedica', 'enfermeria.UsoMedicamento'],
     'conservar': ['enfermeria.Grado', 'enfermeria.Medico', 'enfermeria.Proveedor', 'enfermeria.Responsable',
                   'enfermeria.Presentacion', 'enfermeria.InventarioMedicamento']},
    {'clave': 'salidas', 'titulo': 'Salidas al baño', 'icono': 'ti-door-exit', 'color': '#1098ad',
     'nota': 'Salidas registradas y sus avisos. Los períodos y las clases de los maestros se conservan.',
     'borrar': ['salidas_bano.SalidaBano', 'salidas_bano.NotificacionSalida'],
     'conservar': ['salidas_bano.PeriodoEscolar', 'salidas_bano.MaestroClase']},
]
# <--- hecho por claude code (16-dic-2026): módulos SOLO RESPALDO (Inventario y Servicio técnico). Se exportan y se restauran,
# pero NUNCA se limpian: borrar=[] y todo va en «conservar». `servicio` (viejo) sigue en RETIRADOS: no reutilizar esa clave.
# Dependencias que NO se respaldan aquí: datashow (FK a inventario.DataShow) y red (sync con inventario).
def _todos_los_modelos(app):
    return sorted(m._meta.label for m in apps.get_app_config(app).get_models())


MODULOS_SOLO_RESPALDO = [
    {'clave': 'inventario', 'titulo': 'Inventario (solo respaldo)', 'icono': 'ti-device-desktop', 'color': '#0ca678', 'opcional': True,
     'solo_respaldo': True, 'borrar': [], 'conservar': _todos_los_modelos('inventario'),
     'nota': 'Computadoras, monitores, televisores, impresoras, routers, DataShow, inventario general y todos sus catálogos, con historial y fotos. Nunca se limpia.'},
    {'clave': 'servicio_tecnico', 'titulo': 'Servicio técnico · fichas de mantenimiento (solo respaldo)', 'icono': 'ti-tools', 'color': '#f08c00',
     'opcional': True, 'solo_respaldo': True, 'borrar': [], 'conservar': _todos_los_modelos('mantenimiento'),
     'nota': 'Fichas de mantenimiento (control, entrega, recogida, préstamo, reparación…), fotos, PDFs firmados y catálogos, con historial. Nunca se limpia.'},
]
MODULOS += MODULOS_SOLO_RESPALDO
POR_CLAVE = {m['clave']: m for m in MODULOS}


def es_solo_respaldo(clave):
    return bool(POR_CLAVE.get(clave, {}).get('solo_respaldo'))
# <--- hecho por claude code (23-nov-2026): módulos retirados de la limpieza; sus respaldos se listan, pero ya no pueden borrar
RETIRADOS = {'servicio': 'Servicio técnico · fichas de mantenimiento (retirado)'}


def _modelo(label):
    return apps.get_model(label)


def _historial(model):
    h = getattr(model, 'history', None)
    return getattr(h, 'model', None)


def _label(model):
    return model._meta.label


def tablas_borrar(clave):
    """Modelos que se borran: los de datos + su historial (simple_history)."""
    out = []
    for lb in POR_CLAVE[clave]['borrar']:
        m = _modelo(lb)
        out.append(m)
        h = _historial(m)
        if h is not None:
            out.append(h)
    return out


def _intermedias(labels):
    """<--- hecho por claude code (30-nov-2026): tablas intermedias automáticas de los campos «muchos a muchos» DECLARADOS
    en los modelos que se borran (p. ej. los incisos marcados en cada reporte). Son parte del registro y el respaldo ya
    las guarda dentro de su JSON. No incluye las de otros modelos que apunten a estos ni las que tienen modelo propio."""
    return {_label(f.remote_field.through) for lb in labels for f in _modelo(lb)._meta.many_to_many
            if f.remote_field.through._meta.auto_created}


def tablas_respaldo(clave):
    out = list(tablas_borrar(clave))
    for lb in POR_CLAVE[clave]['conservar']:
        m = _modelo(lb)
        out.append(m)
        h = _historial(m)
        if h is not None:
            out.append(h)
    return out


def resumen():
    """Para la pantalla: por módulo, conteo de cada tabla que se borra y de las que se conservan."""
    filas = []
    for m in MODULOS:
        borrar = [{'label': lb, 'nombre': _modelo(lb)._meta.verbose_name_plural, 'n': _modelo(lb).objects.count()} for lb in m['borrar']]
        hist = sum(h.objects.count() for h in (_historial(_modelo(lb)) for lb in m['borrar']) if h is not None)
        conservar = [{'nombre': _modelo(lb)._meta.verbose_name_plural, 'n': _modelo(lb).objects.count()} for lb in m['conservar']]
        filas.append(dict(m, tablas_borrar=borrar, total_borrar=sum(b['n'] for b in borrar), historial=hist,
                          tablas_conservar=conservar, solo_respaldo=bool(m.get('solo_respaldo')),
                          total_conservar=sum(c['n'] for c in conservar)))
    return filas


def _archivos(model, qs):
    campos = [f.name for f in model._meta.fields if isinstance(f, models.FileField)]
    if not campos:
        return set()
    out = set()
    for vals in qs.values_list(*campos):
        for v in vals:
            if v:
                out.add(str(v))
    return out


def _huella(model):
    """Conteo + mayor pk (pk entero) o la lista de pks (UUID u otro): sirve para saber si entró algo después del respaldo."""
    qs = model._default_manager.all()
    if isinstance(model._meta.pk, (models.AutoField, models.BigAutoField, models.IntegerField)):
        return {'n': qs.count(), 'max_pk': qs.aggregate(mx=Max('pk'))['mx']}
    pks = [str(p) for p in qs.values_list('pk', flat=True)]
    return {'n': len(pks), 'pks': pks}


def _hay_nuevos(ahora, info):
    if 'pks' in ahora:
        return bool(set(ahora['pks']) - set(info.get('pks', [])))
    if ahora['max_pk'] is None:
        return False
    return info.get('max_pk') is None or ahora['max_pk'] > info['max_pk']


def crear_respaldo(claves, usuario, desde_comando=False):
    """Paso 1. Devuelve el nombre del ZIP guardado en DIRECTORIO.
    Los módulos solo-respaldo (pesados) únicamente se crean desde `manage.py respaldar_modulos`."""
    claves = [c for c in claves if c in POR_CLAVE]
    if not claves:
        raise ValueError('Elige al menos un módulo.')
    pesados = [c for c in claves if es_solo_respaldo(c)]
    if pesados and not desde_comando:
        raise ValueError('Inventario y Servicio técnico se respaldan por comando: manage.py respaldar_modulos ' + ' '.join(pesados))
    os.makedirs(DIRECTORIO, exist_ok=True)
    ahora = datetime.now()
    nombre = ahora.strftime('respaldo_%Y%m%d_%H%M%S.zip')
    ruta = os.path.join(DIRECTORIO, nombre)
    tmp = ruta + '.parcial'
    manifiesto = {'fecha': ahora.isoformat(timespec='seconds'), 'usuario': usuario.get_username(),
                  'modulos': claves, 'solo_respaldo': [c for c in claves if es_solo_respaldo(c)], 'tablas': {}, 'borrar': [], 'archivos': 0, 'archivos_faltantes': 0}
    media = set()
    try:
        with zipfile.ZipFile(tmp, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            for c in claves:
                for model in tablas_respaldo(c):
                    lb = _label(model)
                    if lb in manifiesto['tablas']:
                        continue
                    qs = model._default_manager.all().order_by('pk')
                    manifiesto['tablas'][lb] = _huella(model)
                    with z.open(f'datos/{lb}.json', 'w') as fh:

                        txt = io.TextIOWrapper(fh, encoding='utf-8')
                        serializers.serialize('json', qs.iterator(chunk_size=2000), stream=txt, indent=1)
                        txt.flush()
                        txt.detach()
                    if not lb.split('.')[1].startswith('Historical'):
                        media |= _archivos(model, qs)
                for model in tablas_borrar(c):
                    manifiesto['borrar'].append(_label(model))
            raiz = str(settings.MEDIA_ROOT)
            for rel in sorted(media):
                p = os.path.normpath(os.path.join(raiz, rel))
                if not p.startswith(raiz + os.sep) or not os.path.isfile(p):
                    manifiesto['archivos_faltantes'] += 1
                    continue
                z.write(p, f'media/{rel}', compress_type=zipfile.ZIP_STORED)
                manifiesto['archivos'] += 1
            z.writestr('manifiesto.json', json.dumps(manifiesto, ensure_ascii=False, indent=1))
            z.writestr('LEEME.txt', (
                'Respaldo de TechCare antes de limpiar módulos.\n\n'
                'datos/   un JSON por tabla (formato de Django: manage.py loaddata).\n'
                'media/   fotos, PDFs y evidencias de esos registros (copiar dentro de system_proyect/media/).\n\n'
                'Restaurar (desde system_proyect/, TODOS los JSON en un solo comando):\n'
                '  ../venv/bin/python manage.py loaddata datos/*.json\n'
                '  sudo -u www-data cp -rn media/* /home/admin2/techcare_project/system_proyect/media/\n'))
        os.replace(tmp, ruta)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    with open(ruta[:-4] + '.json', 'w', encoding='utf-8') as f:   # manifiesto suelto para listar sin abrir el ZIP
        json.dump(manifiesto, f, ensure_ascii=False)
    for p in (ruta, ruta[:-4] + '.json'):   # admin2 y www-data (grupo) pueden leer y actualizar
        try:
            os.chmod(p, 0o664)
        except OSError:
            pass
    return nombre


def listar_respaldos():
    if not os.path.isdir(DIRECTORIO):
        return []
    out = []
    for n in sorted(os.listdir(DIRECTORIO), reverse=True):
        if not NOMBRE_RE.match(n):
            continue
        man = leer_manifiesto(n) or {}
        ruta = os.path.join(DIRECTORIO, n)
        fecha = datetime.fromisoformat(man['fecha']) if man.get('fecha') else None
        out.append({'nombre': n, 'mb': round(os.path.getsize(ruta) / 1048576, 1), 'fecha': fecha,
                    'usuario': man.get('usuario', ''), 'limpiado': man.get('limpiado'), 'solo_respaldo': bool(man.get('solo_respaldo')),
                    'subido': man.get('subido'), 'restaurado': (man.get('restaurado') or [None])[-1],   # <--- hecho por claude code (07-dic-2026)
                    'modulos': [POR_CLAVE[c]['titulo'] if c in POR_CLAVE else RETIRADOS.get(c, c) for c in man.get('modulos', [])],
                    'vigente': bool(fecha and datetime.now() - fecha <= timedelta(hours=RESPALDO_HORAS) and not man.get('limpiado')
                                    and not man.get('subido') and not man.get('solo_respaldo')
                                    and all(c in POR_CLAVE for c in man.get('modulos', [])))})
    return out


def ruta_respaldo(nombre):
    if not NOMBRE_RE.match(nombre or ''):
        return None
    p = os.path.join(DIRECTORIO, nombre)
    return p if os.path.isfile(p) else None


def leer_manifiesto(nombre):
    p = ruta_respaldo(nombre)
    if not p:
        return None
    try:
        with open(p[:-4] + '.json', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


class Rechazo(Exception):
    pass


def limpiar(nombre):
    """Paso 2. Borra las tablas de datos del respaldo `nombre`. Devuelve {label: borrados}."""
    man = leer_manifiesto(nombre)
    if not man:
        raise Rechazo('No se encontró el respaldo.')
    # <--- hecho por claude code (16-dic-2026): Inventario y Servicio técnico NUNCA se limpian, ni en un respaldo mixto
    if man.get('solo_respaldo') or any(es_solo_respaldo(c) for c in man.get('modulos', [])):
        raise Rechazo('Este respaldo incluye Inventario o Servicio técnico, que son solo respaldo: no se pueden limpiar. No se borró nada.')
    if not man.get('borrar'):
        raise Rechazo('Este respaldo no tiene nada que limpiar.')
    if man.get('limpiado'):
        raise Rechazo('Ese respaldo ya se usó para limpiar. Guarda un JSON general nuevo.')
    if man.get('subido'):   # <--- hecho por claude code (07-dic-2026): un ZIP subido solo sirve para restaurar
        raise Rechazo('Un respaldo subido solo sirve para restaurar. Para limpiar, guarda un JSON general nuevo.')
    fecha = datetime.fromisoformat(man['fecha'])
    if datetime.now() - fecha > timedelta(hours=RESPALDO_HORAS):
        raise Rechazo(f'El respaldo tiene más de {RESPALDO_HORAS} horas. Guarda un JSON general nuevo antes de limpiar.')
    borrar = man['borrar']
    autorizadas = {_label(t) for c in POR_CLAVE for t in tablas_borrar(c)}   # <--- hecho por claude code (23-nov-2026)
    if set(borrar) - autorizadas:
        raise Rechazo('Ese respaldo incluye un módulo que ya no se puede limpiar. No se borró nada.')
    # ¿Hay datos nuevos que no están en el respaldo?
    for lb in borrar:
        model = _modelo(lb)
        info = man['tablas'].get(lb) or {}
        ahora = _huella(model)
        if ahora['n'] > info.get('n', 0) or _hay_nuevos(ahora, info):
            raise Rechazo(f'Hay registros nuevos en «{model._meta.verbose_name_plural}» desde el respaldo. Guarda un JSON general nuevo.')
    permitidos = set(borrar) | _intermedias(borrar)
    total = {}
    with transaction.atomic():
        base = [lb for lb in borrar if not lb.split('.')[1].startswith('Historical')]
        hist = [lb for lb in borrar if lb.split('.')[1].startswith('Historical')]
        for lb in base + hist:   # el historial al final: al borrar se crean filas «-» que también se van
            _n, detalle = _modelo(lb)._default_manager.all().delete()
            for k, v in detalle.items():
                total[k] = total.get(k, 0) + v
        ajenas = {k: v for k, v in total.items() if v and k not in permitidos}
        if ajenas:
            raise Rechazo('Se canceló sin borrar nada: el borrado en cascada alcanzaba otras tablas (' +
                          ', '.join(f'{k}: {v}' for k, v in ajenas.items()) + ').')
    man['limpiado'] = datetime.now().isoformat(timespec='seconds')
    man['borrados'] = total
    with open(ruta_respaldo(nombre)[:-4] + '.json', 'w', encoding='utf-8') as f:
        json.dump(man, f, ensure_ascii=False)
    return total


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# <--- hecho por claude code (07-dic-2026): Paso 3 «Restaurar» (pedido del usuario). Vuelve a meter en la BD lo que
# trae un respaldo (uno guardado en el servidor o un ZIP subido). Reglas:
#   · Solo tablas de los módulos de la limpieza (las de `tablas_respaldo`). Un ZIP con cualquier otra tabla (usuarios,
#     grupos, permisos…) se rechaza ENTERO sin tocar nada.
#   · Solo se AGREGAN los registros que faltan (por llave primaria). Lo que ya existe no se pisa ni se duplica.
#   · Todo en una transacción: si un registro choca con otro, no se restaura nada.
#   · Las fotos/PDFs vuelven a media/ solo si el archivo no existe (nunca se reemplaza uno).
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
FRASE_RESTAURAR = 'RESTAURAR'
MAX_DESCOMPRIMIDO = 8 * 1024 ** 3                 # 8 GB: tope contra un ZIP «bomba»
_EXT_PROHIBIDAS = {'.php', '.phtml', '.phar', '.py', '.pyc', '.sh', '.cgi', '.pl', '.exe', '.bat', '.js', '.html', '.htm',
                   '.svg', '.xml', '.htaccess'}


def _labels_permitidos():
    return {_label(t) for c in POR_CLAVE for t in tablas_respaldo(c)}


def _abrir_zip(ruta):
    """Abre y valida el ZIP: manifiesto, tablas permitidas y tamaño. Devuelve (zipfile, manifiesto, {label: nombre_en_zip})."""
    try:
        z = zipfile.ZipFile(ruta)
    except (zipfile.BadZipFile, OSError):
        raise Rechazo('El archivo no es un ZIP de respaldo válido.')
    try:
        nombres = z.namelist()
        if 'manifiesto.json' not in nombres:
            raise Rechazo('El ZIP no trae manifiesto.json: no es un respaldo de TechCare.')
        try:
            man = json.loads(z.read('manifiesto.json').decode('utf-8'))
        except Exception:
            raise Rechazo('El manifiesto del respaldo está dañado.')
        if sum(i.file_size for i in z.infolist()) > MAX_DESCOMPRIMIDO:
            raise Rechazo('El respaldo es demasiado grande para restaurarlo desde aquí.')
        datos = {}
        for n in nombres:
            if n.startswith('datos/') and n.endswith('.json'):
                datos[n[len('datos/'):-len('.json')]] = n
        if not datos:
            raise Rechazo('El respaldo no trae datos.')
        ajenas = sorted(set(datos) - _labels_permitidos())
        retirados = [RETIRADOS[c] for c in man.get('modulos', []) if c in RETIRADOS] if isinstance(man, dict) else []
        if ajenas and retirados:
            raise Rechazo('Este respaldo incluye ' + ', '.join(retirados) + ', que ya no forma parte de la limpieza: '
                          'no se puede restaurar desde aquí. No se restauró nada.')
        if ajenas:
            raise Rechazo('El respaldo trae tablas que no son de los módulos de limpieza (' + ', '.join(ajenas[:5]) +
                          (', …' if len(ajenas) > 5 else '') + '). No se restauró nada.')
        return z, man, datos
    except Exception:
        z.close()
        raise


def _leer_objetos(z, nombre):
    """Lista de dicts del JSON de una tabla (formato de serialización de Django), validada."""
    try:
        objs = json.loads(z.read(nombre).decode('utf-8'))
    except Exception:
        raise Rechazo(f'El archivo {nombre} del respaldo está dañado.')
    lb = nombre[len('datos/'):-len('.json')]
    if not isinstance(objs, list) or any(not isinstance(o, dict) or (o.get('model') or '').lower() != lb.lower() for o in objs):
        raise Rechazo(f'El archivo {nombre} trae registros de otra tabla. No se restauró nada.')
    return objs


def _pks_existentes(model, pks):
    pk = model._meta.pk
    out = set()
    lista = [pk.to_python(p) for p in pks]
    for i in range(0, len(lista), 1000):
        out |= {str(p) for p in model._default_manager.filter(pk__in=lista[i:i + 1000]).values_list('pk', flat=True)}
    return out


def _ruta_media(rel):
    """Ruta absoluta dentro de MEDIA_ROOT o None si el nombre intenta salirse o es de un tipo prohibido."""
    raiz = os.path.realpath(str(settings.MEDIA_ROOT))
    if not rel or rel.startswith('/') or '\\' in rel or '\x00' in rel:
        return None
    p = os.path.realpath(os.path.join(raiz, rel))
    if not p.startswith(raiz + os.sep) or os.path.splitext(p)[1].lower() in _EXT_PROHIBIDAS or os.path.basename(p).startswith('.'):
        return None
    return p


def _orden(labels):
    """Tablas de datos primero (los catálogos que se conservan antes que lo que los usa), el historial al final."""
    base = [lb for lb in labels if not lb.split('.')[1].startswith('Historical')]
    hist = [lb for lb in labels if lb.split('.')[1].startswith('Historical')]
    return base + hist


def _conflictos_unicos(model, objs, existen):
    """<--- hecho por claude code (16-dic-2026): registros del ZIP con pk faltante cuyo valor de un campo único natural
    (asset_id, record_id, codigo, token_firma…) ya lo tiene OTRO registro: la restauración fallaría. Se avisa antes."""
    if model.__name__.startswith('Historical'):
        return []
    nuevos = [o for o in objs if str(o.get('pk')) not in existen]
    out = []
    for f in model._meta.concrete_fields:
        if not f.unique or f.primary_key or not nuevos:
            continue
        vals = {}
        for o in nuevos:
            v = (o.get('fields') or {}).get(f.name)
            if v not in (None, ''):
                try:
                    vals[str(f.to_python(v))] = str(o.get('pk'))
                except Exception:
                    continue
        choques = []
        claves = list(vals)
        for i in range(0, len(claves), 500):
            qs = model._default_manager.filter(**{f.name + '__in': claves[i:i + 500]})
            for pk, val in qs.values_list('pk', f.name):
                if vals.get(str(val)) is not None and vals[str(val)] != str(pk):
                    choques.append(str(val))
        if choques:
            out.append({'campo': f.name, 'n': len(choques), 'ejemplos': choques[:5]})
    return out


def analizar(ruta):
    """Qué haría la restauración, sin tocar nada: por tabla, cuántos registros trae, cuántos ya existen y cuántos se agregan."""
    z, man, datos = _abrir_zip(ruta)
    with z:
        tablas = []
        for lb in _orden(sorted(datos)):
            model = _modelo(lb)
            objs = _leer_objetos(z, datos[lb])
            pks = [str(o.get('pk')) for o in objs]
            existen = _pks_existentes(model, pks)
            tablas.append({'label': lb, 'nombre': str(model._meta.verbose_name_plural), 'respaldo': len(pks),
                           'existen': len(existen), 'agregar': len(pks) - len(existen),
                           'conflictos': _conflictos_unicos(model, objs, existen)})
        arch = [i for i in z.infolist() if i.filename.startswith('media/') and not i.is_dir()]
        a_copiar = existentes = invalidos = 0
        for i in arch:
            p = _ruta_media(i.filename[len('media/'):])
            if p is None:
                invalidos += 1
            elif os.path.exists(p):
                existentes += 1
            else:
                a_copiar += 1
    return {'fecha': man.get('fecha'), 'usuario': man.get('usuario', ''), 'tablas': tablas,
            'conflictos': [dict(c, tabla=t['nombre']) for t in tablas for c in t['conflictos']],
            'agregar': sum(t['agregar'] for t in tablas), 'existen': sum(t['existen'] for t in tablas),
            'archivos': {'copiar': a_copiar, 'existen': existentes, 'invalidos': invalidos},
            'modulos': [POR_CLAVE[c]['titulo'] if c in POR_CLAVE else RETIRADOS.get(c, c) for c in man.get('modulos', [])]}


def restaurar(ruta):
    """Paso 3. Agrega lo que falta del respaldo. Devuelve {'tablas': {label: agregados}, 'archivos': copiados}."""
    from django.core.serializers.base import DeserializationError
    from django.db import IntegrityError, connection
    z, man, datos = _abrir_zip(ruta)
    agregados = {}
    with z:
        try:
            with transaction.atomic():
                with connection.constraint_checks_disabled():   # igual que loaddata: las llaves se revisan al final
                    for lb in _orden(sorted(datos)):
                        model = _modelo(lb)
                        objs = _leer_objetos(z, datos[lb])
                        existen = _pks_existentes(model, [str(o.get('pk')) for o in objs])
                        nuevos = [o for o in objs if str(o.get('pk')) not in existen]
                        if not nuevos:
                            continue
                        for d in serializers.deserialize('json', json.dumps(nuevos), ignorenonexistent=True):
                            d.save()   # raw: sin señales de negocio ni historial nuevo (el historial viene en el respaldo)
                        agregados[lb] = len(nuevos)
                tablas = [_modelo(lb)._meta.db_table for lb in agregados]
                tablas += [f.remote_field.through._meta.db_table for lb in agregados
                           for f in _modelo(lb)._meta.many_to_many if f.remote_field.through._meta.auto_created]
                if tablas:
                    connection.check_constraints(table_names=tablas)
        except IntegrityError as e:
            raise Rechazo(f'No se restauró nada: un registro del respaldo choca con los datos actuales ({e}).')
        except DeserializationError as e:
            raise Rechazo(f'No se restauró nada: el respaldo tiene un registro que no se pudo leer ({e}).')
        # Archivos: después de la BD (si la BD falla no se copia nada). Nunca se reemplaza un archivo existente.
        copiados = 0
        for i in z.infolist():
            if not i.filename.startswith('media/') or i.is_dir():
                continue
            p = _ruta_media(i.filename[len('media/'):])
            if p is None or os.path.exists(p):
                continue
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with z.open(i) as src, open(p, 'xb') as dst:
                while True:
                    bloque = src.read(1024 * 1024)
                    if not bloque:
                        break
                    dst.write(bloque)
            copiados += 1
    return {'tablas': agregados, 'archivos': copiados}


def guardar_subido(archivo, usuario):
    """Guarda un ZIP subido como respaldo del servidor (marcado «subido»: sirve para restaurar, nunca para limpiar)."""
    os.makedirs(DIRECTORIO, exist_ok=True)
    ahora = datetime.now()
    nombre = ahora.strftime('respaldo_%Y%m%d_%H%M%S.zip')
    ruta = os.path.join(DIRECTORIO, nombre)
    if os.path.exists(ruta):
        raise Rechazo('Espera un segundo y vuelve a subirlo.')
    tmp = ruta + '.parcial'
    try:
        with open(tmp, 'wb') as f:
            for trozo in archivo.chunks():
                f.write(trozo)
        z, man, _datos = _abrir_zip(tmp)
        z.close()
        os.replace(tmp, ruta)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    man.pop('limpiado', None)
    man.update({'subido': ahora.isoformat(timespec='seconds'), 'subido_por': usuario.get_username(),
                'archivo_original': os.path.basename(getattr(archivo, 'name', '') or '')[:200]})
    with open(ruta[:-4] + '.json', 'w', encoding='utf-8') as f:
        json.dump(man, f, ensure_ascii=False)
    for p in (ruta, ruta[:-4] + '.json'):
        try:
            os.chmod(p, 0o664)
        except OSError:
            pass
    return nombre


def anotar_restauracion(nombre, usuario, resultado):
    man = leer_manifiesto(nombre)
    if not man:
        return
    man.setdefault('restaurado', []).append({'fecha': datetime.now().isoformat(timespec='seconds'),
                                             'usuario': usuario.get_username(),
                                             'agregados': sum(resultado['tablas'].values()),
                                             'archivos': resultado['archivos']})
    with open(ruta_respaldo(nombre)[:-4] + '.json', 'w', encoding='utf-8') as f:
        json.dump(man, f, ensure_ascii=False)
