# <--- hecho por claude code (14-oct-2026): pantalla "Subir a Moodle" (solo superusuario).
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import services
from .models import ConexionMoodle, PublicacionMoodle

MAX_MB = 15
EXT_OK = ('.png', '.jpg', '.jpeg')


def _solo_super(request):
    if not request.user.is_authenticated or not request.user.is_superuser:
        raise PermissionDenied('Solo el superusuario.')


def _puede_ver(request):
    # <--- hecho por claude code (28-oct-2026): superusuario o los coordinadores habilitados (druiz, cvarela)
    if not services.puede_ver_pantalla(request.user):
        raise PermissionDenied('No tienes acceso a esta pantalla.')


@login_required
def index(request):
    _puede_ver(request)
    es_super = request.user.is_superuser
    con = ConexionMoodle.actual()
    estado, cursos = None, []
    if con.token:
        try:
            i = services.info(con)
            estado = {'ok': True, 'texto': f"Conectado a «{i.get('sitename')}» como {i.get('username')} · Moodle {i.get('release', '')}"}
            cursos = cache.get('moodle_upload_cursos')
            if cursos is None:
                cursos = [{'id': c['id'], 'nombre': c.get('fullname') or c.get('shortname'), 'corto': c.get('shortname', '')}
                          for c in services.cursos(con)]
                cache.set('moodle_upload_cursos', cursos, 60)
        except services.MoodleError as e:
            estado = {'ok': False, 'texto': str(e)}
    import datetime as _dt
    from django.utils import timezone
    # <--- hecho por claude code (28-oct-2026): coordinador ve SOLO sus cursos y SOLO sus publicaciones (sin Conexión)
    grupos = services.filtrar_para(services.agrupar(cursos), request.user)
    if not es_super:
        ids_ok = {c['id'] for g in grupos for c in g['cursos']}
        cursos = [c for c in cursos if c['id'] in ids_ok]
    pubs = PublicacionMoodle.objects if es_super else PublicacionMoodle.objects.filter(usuario=request.user)
    hace7 = timezone.now() - _dt.timedelta(days=7)
    tabs_ok = ('publicar', 'historial', 'conexion') if es_super else ('publicar', 'historial')
    tab = request.GET.get('tab', 'publicar')
    conexiones = list(ConexionMoodle.objects.order_by('id'))
    ahora = timezone.now()
    for c in conexiones:   # <--- hecho por claude code (15-oct-2026): días que le quedan al token
        c.tiene_token = bool(c.token_enc)
        c.dias = (c.vence - ahora).days if c.vence else None
        c.vencido = bool(c.vence and c.vence <= ahora)
        c.por_vencer = bool(c.vence and not c.vencido and (c.vence - ahora).days < AVISO_DIAS)
    activa = next((c for c in conexiones if c.pk == con.pk), con)
    token_invalido = bool(estado and not estado['ok'] and 'token' in estado['texto'].lower())
    return render(request, 'moodle_upload/index.html', {
        'es_super': es_super,
        'conexiones': conexiones, 'activa': activa, 'aviso_dias': AVISO_DIAS,
        'abrir_token': es_super and (token_invalido or activa.vencido or activa.por_vencer),
        'con': con, 'tiene_token': bool(con.token), 'estado': estado, 'cursos': cursos,
        'grupos': grupos,   # <--- hecho por claude code (15-oct-2026)
        'historial': pubs.select_related('usuario', 'agenda__grado')[:100], 'max_mb': MAX_MB,
        'tab': tab if tab in tabs_ok else 'publicar',
        'kpi_total': pubs.filter(ok=True).count(), 'kpi_semana': pubs.filter(ok=True, fecha__gte=hace7).count(),
        'kpi_agendas': pubs.filter(ok=True, agenda__isnull=False).count(), 'kpi_errores': pubs.filter(ok=False).count(),
        'ultima': pubs.filter(ok=True).first(),
    })


AVISO_DIAS = 15   # <--- hecho por claude code (15-oct-2026): con 15 días o menos para vencer, se abre la ventana del token nuevo


def _vence(texto):
    """'AAAA-MM-DD' → fin de ese día (el token sirve hasta las 23:59)."""
    import datetime as _dt
    try:
        d = _dt.date.fromisoformat((texto or '').strip())
    except ValueError:
        return None
    return _dt.datetime.combine(d, _dt.time(23, 59))


def _probar(url, token):
    """Comprueba la dirección y el token contra Moodle antes de guardarlos. Devuelve (ok, texto)."""
    import types
    try:
        i = services.info(types.SimpleNamespace(url=url, token=token))
        return True, f"«{i.get('sitename')}» como {i.get('username')}"
    except services.MoodleError as e:
        return False, str(e)


@login_required
@require_POST
def guardar_conexion(request):
    """Crea o edita una conexión guardada (nombre, dirección, token nuevo, vencimiento). Un token nuevo se prueba antes."""
    _solo_super(request)
    volver = redirect(reverse('moodle_upload:index') + '?tab=conexion')
    pk = request.POST.get('pk', '')
    con = ConexionMoodle.objects.filter(pk=pk).first() if pk.isdigit() else ConexionMoodle(activa=not ConexionMoodle.objects.exists())
    if pk.isdigit() and not con:
        messages.error(request, 'La conexión no existe.')
        return volver
    url = (request.POST.get('url') or con.url or '').strip().rstrip('/')
    if not url.startswith(('http://', 'https://')):
        messages.error(request, 'La dirección debe empezar con http:// o https://')
        return volver
    token = (request.POST.get('token') or '').strip()
    if not pk.isdigit() and not token:
        messages.error(request, 'Pega el token de la conexión nueva.')
        return volver
    if token:
        ok, texto = _probar(url, token)
        if not ok:
            messages.error(request, f'No se guardó: Moodle rechazó la dirección o el token ({texto}).')
            return volver
        con.set_token(token)
    con.nombre = (request.POST.get('nombre') or con.nombre or 'Moodle').strip()[:60]
    con.url = url
    if 'vence' in request.POST:
        con.vence = _vence(request.POST.get('vence'))
    con.actualizado_por = request.user
    con.save()
    if con.activa:
        cache.delete('moodle_upload_cursos')
    messages.success(request, f'Conexión «{con.nombre}» guardada' + (f' y verificada: {texto}.' if token else '.'))
    return volver


@login_required
@require_POST
def conectar(request, pk):
    """Cambia la conexión activa (Moodle de pruebas ↔ real) con un clic: el token ya está guardado."""
    _solo_super(request)
    con = ConexionMoodle.objects.filter(pk=pk).first()
    if not con:
        messages.error(request, 'La conexión no existe.')
    else:
        con.activar()
        cache.delete('moodle_upload_cursos')
        messages.success(request, f'Conectado a «{con.nombre}».')
    destino = request.POST.get('next') or ''
    # <--- hecho por claude code (seguridad 05-nov-2026): '/\\otro.sitio' pasaba el filtro casero (redirección abierta); validación de Django
    from django.utils.http import url_has_allowed_host_and_scheme
    seguro = destino.startswith('/') and url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()},
                                                                        require_https=request.is_secure())
    return redirect(destino if seguro else reverse('moodle_upload:index'))


MAX_PIXELES = 50_000_000  # <--- hecho por claude code (11-dic-2026): tope contra bombas de descompresión


def _validar_imagen(f):
    """Valida con PIL que el archivo sea PNG/JPEG real; devuelve (bytes, 'png'|'jpg') o lanza ValueError."""
    from io import BytesIO
    from PIL import Image
    f.seek(0)
    datos = f.read()
    f.seek(0)
    try:
        img = Image.open(BytesIO(datos))
        formato = img.format
        ancho, alto = img.size
        if ancho * alto > min(MAX_PIXELES, Image.MAX_IMAGE_PIXELS or MAX_PIXELES):
            raise ValueError('La imagen es demasiado grande en píxeles.')
        img.verify()
    except ValueError:
        raise
    except Exception:
        raise ValueError('El archivo no es una imagen válida.')
    if formato == 'PNG':
        return datos, 'png'
    if formato in ('JPEG', 'MPO'):
        return datos, 'jpg'
    raise ValueError('Solo imágenes PNG o JPG.')


def _nombre_con_ext(nombre, ext):
    """Conserva la base del nombre y fija la extensión real."""
    return os.path.splitext(os.path.basename(nombre))[0] + '.' + ext


@login_required
@require_POST
def publicar(request):
    """Publica una imagen en UN curso. Con ?ajax=1 responde JSON (la pestaña Publicar llama una vez por curso marcado)."""
    _puede_ver(request)
    ajax = request.GET.get('ajax') == '1'   # <--- hecho por claude code (15-oct-2026): selección múltiple agrupada

    def fallo(texto, status=400):
        if ajax:
            return JsonResponse({'ok': False, 'error': texto}, status=status)
        messages.error(request, texto)
        return redirect('moodle_upload:index')

    con = ConexionMoodle.actual()
    f = request.FILES.get('imagen')
    curso_id = request.POST.get('curso', '')
    alt = (request.POST.get('alt') or '').strip()[:200]
    target = request.POST.get('target', '')   # <--- 28-oct-2026: cmid de la imagen de General a reemplazar (opcional)
    target = target if target.isdigit() else '0'
    if not f or not curso_id.isdigit():
        return fallo('Elige el curso y la imagen.')
    # <--- hecho por claude code (28-oct-2026): candado del servidor — el coordinador solo publica en SUS cursos
    if not request.user.is_superuser:
        full = cache.get('moodle_upload_cursos')
        if full is None:
            try:
                full = _cursos_cache(con)
            except services.MoodleError as e:
                return fallo(str(e), status=502)
        if curso_id not in services.cursos_permitidos_ids(services.agrupar(full), request.user):
            return fallo('Ese curso no corresponde a tu coordinación.', status=403)
    if os.path.splitext(f.name)[1].lower() not in EXT_OK:
        return fallo('Solo imágenes PNG o JPG.')
    if f.size > MAX_MB * 1024 * 1024:
        return fallo(f'La imagen pesa más de {MAX_MB} MB.')
    try:
        datos, ext = _validar_imagen(f)
    except ValueError as e:
        return fallo(str(e))
    nombres = {str(c['id']): c['nombre'] for c in (cache.get('moodle_upload_cursos') or [])}
    reg = PublicacionMoodle(curso_id=int(curso_id), curso_nombre=nombres.get(curso_id, ''), archivo=f.name[:255],
                            tamano_kb=round(f.size / 1024), alt=alt, usuario=request.user)
    try:
        r = services.publicar(con, curso_id, _nombre_con_ext(f.name, ext), datos, alt, target_cmid=target)
        reg.ok, reg.creada, reg.cmid = True, bool(r.get('creado')), r.get('cmid')
        reg.mensaje = r.get('url', '')
    except services.MoodleError as e:
        reg.mensaje = str(e)
    reg.save()
    if not reg.ok:
        return fallo(f'No se publicó: {reg.mensaje}' if not ajax else reg.mensaje, status=502)
    if ajax:
        return JsonResponse({'ok': True, 'creada': reg.creada, 'curso': reg.curso_nombre or curso_id, 'url': reg.mensaje,
                             'fecha': reg.fecha.strftime('%d/%m/%Y %H:%M')})
    messages.success(request, ('Agenda CREADA' if reg.creada else 'Agenda REEMPLAZADA') +
                     f" en «{reg.curso_nombre or curso_id}». Abre el curso para verla.")
    return redirect('moodle_upload:index')


@login_required
def general_json(request):
    """<--- 28-oct-2026: imágenes que YA hay en la sección General de un curso (para elegir cuál reemplazar)."""
    if not services.puede_ver_pantalla(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso.'}, status=403)
    curso_id = request.GET.get('curso', '')
    if not curso_id.isdigit():
        return JsonResponse({'ok': False, 'error': 'Curso inválido.'}, status=400)
    con = ConexionMoodle.actual()
    if not request.user.is_superuser:   # el coordinador solo consulta SUS cursos
        full = cache.get('moodle_upload_cursos')
        if full is None:
            try:
                full = _cursos_cache(con)
            except services.MoodleError as e:
                return JsonResponse({'ok': False, 'error': str(e)}, status=502)
        if curso_id not in services.cursos_permitidos_ids(services.agrupar(full), request.user):
            return JsonResponse({'ok': False, 'error': 'Ese curso no corresponde a tu coordinación.'}, status=403)
    try:
        items = services.listar_general(con, curso_id)
    except services.MoodleError as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=502)
    return JsonResponse({'ok': True, 'items': items})


# ── Desde el Dashboard de Agendas (hecho por claude code, 14-oct-2026) ─────────────────────────────
from django.shortcuts import get_object_or_404


def _puede_publicar_agendas(user):
    from agendas.views import _es_coordinador   # misma regla que el Dashboard de Agendas
    return user.is_authenticated and _es_coordinador(user)


def _cursos_cache(con):
    cursos = cache.get('moodle_upload_cursos')
    if cursos is None:
        cursos = [{'id': c['id'], 'nombre': c.get('fullname') or c.get('shortname'), 'corto': c.get('shortname', '')}
                  for c in services.cursos(con)]
        cache.set('moodle_upload_cursos', cursos, 60)
    return cursos


@login_required
def cursos_json(request):
    if not _puede_publicar_agendas(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso.'}, status=403)
    con = ConexionMoodle.actual()
    try:
        cursos = _cursos_cache(con)
        # <--- hecho por claude code (15-oct-2026): agrupados por grado-sección + el grupo que corresponde a la agenda
        # <--- hecho por claude code (seguridad 05-nov-2026): el coordinador ve SOLO sus cursos (mismo filtro que la pestaña Publicar: filtrar_para)
        grupos = services.filtrar_para(services.agrupar(cursos), request.user)
        if not request.user.is_superuser:
            ids_ok = {c['id'] for g in grupos for c in g['cursos']}
            cursos = [c for c in cursos if c['id'] in ids_ok]
        sugerido = ''
        if (request.GET.get('agenda') or '').isdigit():
            from agendas.models import Agenda
            ag = Agenda.objects.select_related('grado').filter(pk=request.GET['agenda']).first()
            if ag and ag.grado_id:
                sugerido = services.grupo_sugerido(grupos, ag.grado.area, ag.grado.nombre)
        return JsonResponse({'ok': True, 'cursos': cursos, 'grupos': grupos, 'sugerido': sugerido})
    except services.MoodleError as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=502)


@login_required
@require_POST
def publicar_agenda(request, pk):
    if not _puede_publicar_agendas(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso.'}, status=403)
    from agendas.models import Agenda
    from agendas.views import _coordina_agenda
    agenda = get_object_or_404(Agenda.objects.select_related('grado'), pk=pk)
    # <--- hecho por claude code (seguridad 05-nov-2026): la agenda debe ser de un área que coordina (con usar_final se leía la imagen final de una agenda de OTRA área)
    if not _coordina_agenda(request.user, agenda):
        return JsonResponse({'ok': False, 'error': 'Esa agenda no es de tu coordinación.'}, status=403)
    f = request.FILES.get('imagen')
    curso_id = request.POST.get('curso', '')
    con = ConexionMoodle.actual()
    # <--- hecho por claude code (seguridad 05-nov-2026): candado del servidor (mismo filtro que 'publicar'): el coordinador solo publica en SUS cursos (filtrar_para/COORD_CURSOS); el superusuario conserva todos
    if curso_id and not request.user.is_superuser:
        try:
            permitidos = services.cursos_permitidos_ids(services.agrupar(_cursos_cache(con)), request.user)
        except services.MoodleError as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=502)
        if curso_id not in permitidos:
            return JsonResponse({'ok': False, 'error': 'Ese curso no corresponde a tu coordinación.'}, status=403)
    # <--- hecho por claude code (15-oct-2026): o la imagen final que generó el editor de diseño de Agendas
    if not f and request.POST.get('usar_final') == '1' and agenda.imagen_final:
        try:
            from django.core.files.base import ContentFile
            with agenda.imagen_final.open('rb') as fh:
                f = ContentFile(fh.read(), name=os.path.basename(agenda.imagen_final.name))
        except FileNotFoundError:
            return JsonResponse({'ok': False, 'error': 'No se encontró la imagen final; vuelve a generarla en Diseño.'}, status=400)
    if not f or not curso_id.isdigit():
        return JsonResponse({'ok': False, 'error': 'Elige el curso y la imagen.'}, status=400)
    if os.path.splitext(f.name)[1].lower() not in EXT_OK:
        return JsonResponse({'ok': False, 'error': 'Solo imágenes PNG o JPG.'}, status=400)
    if f.size > MAX_MB * 1024 * 1024:
        return JsonResponse({'ok': False, 'error': f'La imagen pesa más de {MAX_MB} MB.'}, status=400)
    try:
        nombres = {str(c['id']): c['nombre'] for c in _cursos_cache(con)}
    except services.MoodleError:
        nombres = {}
    alt = f"Agenda semanal {agenda.grado.nombre} · {agenda.semana_inicio:%d/%m} – {agenda.semana_fin:%d/%m/%Y}"
    reg = PublicacionMoodle(agenda=agenda, curso_id=int(curso_id), curso_nombre=nombres.get(curso_id, ''),
                            archivo=f.name[:255], tamano_kb=round(f.size / 1024), alt=alt[:200], usuario=request.user)
    try:
        datos, ext = _validar_imagen(f)
    except ValueError as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)
    try:
        r = services.publicar(con, curso_id, _nombre_con_ext(f.name, ext), datos, alt)
        reg.ok, reg.creada, reg.cmid, reg.mensaje = True, bool(r.get('creado')), r.get('cmid'), r.get('url', '')
    except services.MoodleError as e:
        reg.mensaje = str(e)
    reg.save()
    if not reg.ok:
        return JsonResponse({'ok': False, 'error': reg.mensaje}, status=502)
    return JsonResponse({'ok': True, 'creada': reg.creada, 'curso': reg.curso_nombre or curso_id,
                         'url': reg.mensaje, 'fecha': reg.fecha.strftime('%d/%m/%Y %H:%M')})
