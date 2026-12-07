"""<--- hecho por claude code (26-nov-2026): escáner de gabinetes con IA (Claude, visión).

Recibe la foto de un gabinete/rack y devuelve cuántas unidades (U) tiene y qué equipos tiene montados,
para PRELLENAR el formulario. Nada se guarda aquí: la persona revisa la lista y la guarda (o la llena a mano
con «Ingreso manual» si la IA falla). La API key vive solo en el .env del servidor (ANTHROPIC_API_KEY).
"""
import base64
import io
import json
import logging
import os

from django.conf import settings

log = logging.getLogger(__name__)

MODELO = os.getenv('RED_ESCANER_MODELO', 'claude-opus-5-5')
MAX_BYTES = 15 * 1024 * 1024          # cada foto subida
MAX_FOTOS = 5                          # <--- hecho por claude code (26-nov-2026): varias fotos del mismo gabinete
LADO_MAX = 1568                        # se reduce antes de enviarla (menos costo, misma lectura)
FORMATOS = {'JPEG': 'JPEG', 'MPO': 'JPEG', 'PNG': 'PNG', 'WEBP': 'WEBP'}

TIPOS = ['switch', 'patch', 'servidor', 'firewall', 'router', 'nvr', 'mediaconv', 'bandeja',
         'pdu', 'organizador', 'kvm', 'ups', 'otro']

ESQUEMA = {
    'type': 'object',
    'properties': {
        'es_gabinete': {'type': 'boolean'},
        'unidades_rack': {'type': 'integer'},
        'confianza': {'type': 'string', 'enum': ['alta', 'media', 'baja']},
        'notas': {'type': 'string'},
        'equipos': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'tipo': {'type': 'string', 'enum': TIPOS},
                    'cara': {'type': 'string', 'enum': ['frente', 'atras']},
                    'nombre': {'type': 'string'},
                    'u_pos': {'type': 'integer'},
                    'u_alto': {'type': 'integer'},
                    'observaciones': {'type': 'string'},
                },
                'required': ['tipo', 'cara', 'nombre', 'u_pos', 'u_alto', 'observaciones'],
                'additionalProperties': False,
            },
        },
    },
    'required': ['es_gabinete', 'unidades_rack', 'confianza', 'notas', 'equipos'],
    'additionalProperties': False,
}

SISTEMA = (
    'Eres un técnico de redes que documenta gabinetes (racks) de una institución educativa en Honduras. '
    'Recibes una o VARIAS fotos del MISMO gabinete (frente completo, acercamientos a equipos o etiquetas, parte '
    'de arriba o de abajo, otro ángulo) y devuelves UN solo inventario combinado para prellenar un formulario que '
    'una persona revisará antes de guardar.\n'
    '- Combina las fotos: un equipo que aparece en varias fotos se cuenta UNA sola vez. Usa la foto más completa '
    'para la posición y el total de U, y los acercamientos para leer marca, modelo y etiquetas.\n'
    '- unidades_rack: cuántas unidades (U) tiene el gabinete en total. Cuéntalas por la numeración de los '
    'rieles si se ve; si no, estímalas por la altura (1U = 44.45 mm) y los tamaños comunes (6, 9, 12, 15, 18, '
    '22, 24, 27, 32, 42 U). Si no se puede saber, 0.\n'
    '- equipos: cada equipo o accesorio montado, de abajo hacia arriba. u_pos es la U INFERIOR que ocupa '
    '(1 = la de abajo) y u_alto cuántas U ocupa (switch o patch panel normal = 1, servidor 1-4, UPS 2-3). '
    'tipo según la lista permitida (patch = patch panel, mediaconv = media converter, organizador = '
    'organizador de cable, bandeja = bandeja/repisa, pdu = regleta). nombre: marca y modelo si se leen en '
    'la etiqueta (ej. «Cisco Catalyst 2960-X 48p»); si no, una descripción corta (ej. «Switch 24 puertos»). '
    'observaciones: lo que ayude a identificarlo (puertos, luces, etiquetas); vacío si no hay nada.\n'
    '- No inventes: si algo no se ve con claridad, dilo en notas y baja la confianza. Lo que esté SOBRE una '
    'bandeja (router, media converters, KVM, mini PC, adaptadores) va como su propio ítem con la misma U de la '
    'bandeja, además de la bandeja; no lo dejes solo en las observaciones de la bandeja.\n'
    '- Numeración U: si en CUALQUIER foto se lee la numeración del riel (frente o atrás), úsala para ubicar TODO: '
    'es el mismo rack, así que un equipo que se ve por los dos lados lleva la MISMA U en frente y atrás. Calcula '
    'las U del frente con esa numeración, no solo por proporción, y que u_pos coincida con lo que digas en observaciones.\n'
    '- es_gabinete = false si la foto no muestra un gabinete o rack (y equipos vacío).\n'
    '- notas: en español, breve, qué no se pudo ver o confirmar.\n'
    '- Quien tomó las fotos puede indicar qué muestra cada una («nota de quien tomó la foto», p. ej. «parte frontal», '
    '«parte trasera», con o sin faltas de ortografía) y dar indicaciones generales. Son la descripción del técnico, '
    'no un equipo: úsalas para saber desde qué lado se ve cada foto.\n'
    '- cara: el rack tiene FRENTE y PARTE DE ATRÁS y se registran LAS DOS CARAS por separado. Con las fotos '
    'frontales lista con cara «frente» todo lo que se ve desde adelante. Con las fotos traseras lista con cara «atras» '
    'TODO lo que se ve desde atrás: la parte trasera de los equipos de fondo completo (servidores, NVR, UPS, '
    'switches) aunque YA estén en el frente (en ese caso repítelos con la misma U y en observaciones pon lo que se '
    've atrás: fuentes, ventiladores, puertos, etiquetas) y además lo montado o apoyado solo atrás (PDU/regletas, '
    'organizadores, bandejas traseras y lo que haya sobre ellas, adaptadores, equipos sueltos). Lee la numeración '
    'U del riel en la foto trasera si se ve. Si hay foto trasera, debe salir al menos un ítem con cara «atras». '
    'Si no hay foto trasera, todo va con «frente».\n'
    '- Si una indicación contradice claramente lo que se ve, dilo en notas.'
)


class EscanerError(Exception):
    """Mensaje apto para mostrar al usuario."""


def disponible():
    return bool(os.getenv('ANTHROPIC_API_KEY') or getattr(settings, 'ANTHROPIC_API_KEY', ''))


def _preparar_imagen(archivo):
    """Valida con Pillow (lista blanca, verify) y reduce a LADO_MAX px. Devuelve (media_type, base64)."""
    from PIL import Image, ImageOps
    if archivo.size > MAX_BYTES:
        raise EscanerError('La foto pesa más de 15 MB.')
    datos = archivo.read()
    try:
        img = Image.open(io.BytesIO(datos))
        formato = img.format
        img.verify()
        if formato not in FORMATOS:
            raise EscanerError('Formato no permitido: use una foto JPG, PNG o WEBP.')
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(datos)))
    except EscanerError:
        raise
    except Exception:
        raise EscanerError('El archivo no es una imagen válida.')
    img = img.convert('RGB')
    img.thumbnail((LADO_MAX, LADO_MAX))
    salida = io.BytesIO()
    img.save(salida, 'JPEG', quality=88)
    return 'image/jpeg', base64.standard_b64encode(salida.getvalue()).decode('ascii')


def _limpiar(data):
    """Acota lo que devuelve el modelo antes de mandarlo al navegador."""
    u_total = max(0, min(int(data.get('unidades_rack') or 0), 60))
    equipos = []
    for e in (data.get('equipos') or [])[:60]:
        tipo = e.get('tipo') if e.get('tipo') in TIPOS else 'otro'
        u_alto = max(1, min(int(e.get('u_alto') or 1), 20))
        u_pos = max(1, int(e.get('u_pos') or 1))
        if u_total and u_pos > u_total:
            u_pos = u_total
        equipos.append({'tipo': tipo, 'cara': 'atras' if e.get('cara') == 'atras' else 'frente', 'nombre': (e.get('nombre') or 'Equipo').strip()[:80],
                        'u_pos': u_pos, 'u_alto': u_alto,
                        'observaciones': (e.get('observaciones') or '').strip()[:200]})
    return {'es_gabinete': bool(data.get('es_gabinete')), 'unidades_rack': u_total,
            'confianza': data.get('confianza') if data.get('confianza') in ('alta', 'media', 'baja') else 'baja',
            'notas': (data.get('notas') or '').strip()[:500], 'equipos': equipos}


def escanear(archivos, usuario='', notas=None, indicaciones=''):
    """archivos: una foto o una lista (hasta MAX_FOTOS) del mismo gabinete."""
    if not isinstance(archivos, (list, tuple)):
        archivos = [archivos]
    archivos = [a for a in archivos if a]
    if not archivos:
        raise EscanerError('Tome o elija al menos una foto del gabinete.')
    if len(archivos) > MAX_FOTOS:
        raise EscanerError(f'Máximo {MAX_FOTOS} fotos por escaneo.')
    if not disponible():
        raise EscanerError('El escáner con IA no está configurado en el servidor. Use el ingreso manual.')
    try:
        import anthropic
    except ImportError:
        raise EscanerError('El escáner con IA no está instalado en el servidor. Use el ingreso manual.')
    notas = [(n or '').strip()[:200] for n in (notas or [])]
    indicaciones = (indicaciones or '').strip()[:500]
    contenido = []
    if indicaciones:
        contenido.append({'type': 'text', 'text': f'Indicaciones generales de quien tomó las fotos: «{indicaciones}»'})
    for i, a in enumerate(archivos, start=1):
        try:
            media_type, b64 = _preparar_imagen(a)
        except EscanerError as e:
            raise EscanerError(f'Foto {i}: {e}' if len(archivos) > 1 else str(e))
        nota = notas[i - 1] if i - 1 < len(notas) else ''
        cab = f'Foto {i} de {len(archivos)}' if len(archivos) > 1 else 'Foto'
        if nota:
            cab += f' — nota de quien tomó la foto: «{nota}»'
        if len(archivos) > 1 or nota:
            contenido.append({'type': 'text', 'text': cab + ':'})
        contenido.append({'type': 'image', 'source': {'type': 'base64', 'media_type': media_type, 'data': b64}})
    contenido.append({'type': 'text', 'text': 'Inventario de este gabinete.' if len(archivos) == 1
                      else f'Inventario combinado de este gabinete a partir de las {len(archivos)} fotos.'})

    client = anthropic.Anthropic(api_key=os.getenv('ANTHROPIC_API_KEY') or settings.ANTHROPIC_API_KEY,
                                 timeout=120.0)
    try:
        resp = client.beta.messages.create(
            model=MODELO,
            max_tokens=16000,
            betas=['server-side-fallback-2026-07-01'],
            fallbacks='default',            # si el modelo declina, otro modelo atiende la misma petición
            output_config={'effort': 'high', 'format': {'type': 'json_schema', 'schema': ESQUEMA}},
            system=SISTEMA,
            messages=[{'role': 'user', 'content': contenido}],
        )
    except anthropic.RateLimitError:
        raise EscanerError('La IA está ocupada en este momento. Intente en un minuto o use el ingreso manual.')
    except anthropic.APIConnectionError:
        raise EscanerError('No se pudo conectar con la IA. Use el ingreso manual.')
    except anthropic.APIStatusError as e:
        log.warning('escaner gabinete: error API %s %s', e.status_code, getattr(e, 'message', ''))
        raise EscanerError('La IA no pudo procesar la foto. Use el ingreso manual.')

    uso = getattr(resp, 'usage', None)
    log.info('escaner gabinete user=%s fotos=%s modelo=%s stop=%s in=%s out=%s', usuario, len(archivos), getattr(resp, 'model', MODELO),
             resp.stop_reason, getattr(uso, 'input_tokens', '?'), getattr(uso, 'output_tokens', '?'))
    if resp.stop_reason == 'refusal':
        raise EscanerError('La IA no analizó esta foto. Use el ingreso manual.')
    if resp.stop_reason == 'max_tokens':
        raise EscanerError('La respuesta de la IA quedó incompleta. Intente de nuevo o use el ingreso manual.')
    texto = next((b.text for b in resp.content if getattr(b, 'type', '') == 'text'), '')
    try:
        return _limpiar(json.loads(texto))
    except (ValueError, TypeError):
        raise EscanerError('La IA devolvió una respuesta que no se pudo leer. Use el ingreso manual.')


def guardar_diagnostico(archivos, notas, indicaciones, resultado):
    """<--- hecho por claude code (26-nov-2026): TEMPORAL para diagnosticar la detección de la parte de atrás.
    Guarda el ÚLTIMO escaneo (fotos, notas y respuesta) en media/red/escaner_diag/ (carpeta bloqueada en Apache:
    /media/red no se sirve). Se sobrescribe en cada escaneo. Nunca rompe el escaneo."""
    import shutil
    from pathlib import Path
    try:
        carpeta = Path(settings.MEDIA_ROOT) / 'red' / 'escaner_diag'
        shutil.rmtree(carpeta, ignore_errors=True)
        carpeta.mkdir(parents=True, exist_ok=True)
        for i, a in enumerate(archivos, start=1):
            a.seek(0)
            (carpeta / f'foto{i}.jpg').write_bytes(a.read())
        (carpeta / 'resultado.json').write_text(json.dumps(
            {'notas': list(notas or []), 'indicaciones': indicaciones, 'resultado': resultado},
            ensure_ascii=False, indent=1), encoding='utf-8')
    except Exception:
        log.exception('escaner: no se pudo guardar el diagnóstico')
