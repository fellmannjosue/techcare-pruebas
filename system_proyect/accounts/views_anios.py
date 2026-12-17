"""<--- hecho por claude code (16-dic-2026): Configuración → Años del sistema.
Ver: superusuario (el auditor también, en solo lectura). Guardar: SOLO superusuario real (ni auditor ni suplantación).
Nada se borra: un año se oculta o se cierra. Solo un año vigente a la vez (transacción)."""
import os

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core import anio_modulos, anio_sistema, auditoria, limpieza_modulos, seguridad_eventos
from core.models import AnioSistema

from .suplantar import suplantando

URL_TIPOS = {'computadora': 'inventario:inventario_computadoras', 'monitor': 'inventario:inventario_monitores',
             'televisor': 'inventario:inventario_televisores', 'impresora': 'inventario:inventario_impresoras',
             'router': 'inventario:inventario_routers', 'datashow': 'inventario:inventario_datashows'}
CLAVES_RESPALDO = ('inventario', 'servicio_tecnico')


def _puede_editar(request):
    u = request.user
    return bool(u.is_superuser and not auditoria.es_auditor(u) and not suplantando(request))


def _avance_inventario(objetivo):
    from inventario import anio as inv_anio
    filas = []
    for tipo, (_modelo, _sing, plural) in inv_anio.TIPOS.items():
        pasados = inv_anio.contar(tipo, objetivo)
        pendientes = inv_anio.pendientes_de_confirmar(tipo, objetivo).count()
        total = pasados + pendientes
        filas.append({'tipo': tipo, 'plural': plural.capitalize(), 'pasados': pasados, 'total': total,
                      'pct': round(pasados * 100 / total) if total else 0,
                      'url': f"{reverse(URL_TIPOS[tipo])}?anio={objetivo}"})
    return filas


def _ultimos_respaldos():
    por_clave = {}
    for r in limpieza_modulos.listar_respaldos():   # ya vienen del más nuevo al más viejo
        man = limpieza_modulos.leer_manifiesto(r['nombre']) or {}
        for c in man.get('modulos', []):
            if c in CLAVES_RESPALDO and c not in por_clave:
                por_clave[c] = r
    return [{'clave': c, 'titulo': limpieza_modulos.POR_CLAVE[c]['titulo'], 'respaldo': por_clave.get(c)} for c in CLAVES_RESPALDO]


def _bitacora():
    out = []
    for h in AnioSistema.history.select_related('history_user').order_by('-history_date', '-history_id')[:30]:
        out.append({'fecha': h.history_date, 'usuario': getattr(h.history_user, 'username', '—'), 'anio': h.anio,
                    'tipo': {'+': 'Alta', '~': 'Cambio', '-': 'Baja'}.get(h.history_type, h.history_type),
                    'vigente': h.vigente, 'visible': h.visible, 'cerrado': h.cerrado, 'nota': h.nota})
    return out


@login_required
def settings_anios(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    editar = _puede_editar(request)
    if editar:
        anio_sistema.sembrar(request.user)
    filas = list(AnioSistema.objects.order_by('-anio'))
    vig = next((f.anio for f in filas if f.vigente), None) or anio_sistema.calendario()
    objetivo = vig if vig > 2026 else vig + 1
    cmd = f"cd {settings.BASE_DIR} && ../venv/bin/python manage.py respaldar_modulos inventario servicio_tecnico"
    return render(request, 'accounts/settings_anios.html', {
        'active_tab': 'anios', 'can_manage_users': True, 'can_see_activity': True,
        'puede_editar': editar, 'anios': filas, 'anio_vigente': vig, 'objetivo': objetivo,
        'modulos': anio_modulos.para_plantilla(), 'avance': _avance_inventario(objetivo),
        'respaldos': _ultimos_respaldos(), 'comando_respaldo': cmd, 'bitacora': _bitacora(),
        'anio_min': anio_sistema.ANIO_MIN, 'anio_max': anio_sistema.ANIO_MAX,
        'url_guardar': reverse('settings_anios_guardar'),
    })


def _bool(v):
    return str(v).strip().lower() in ('1', 'true', 'si', 'sí', 'on')


@login_required
@require_POST
def settings_anios_guardar(request):
    if not request.user.is_superuser or not _puede_editar(request):
        return JsonResponse({'ok': False, 'error': 'Sin permiso para modificar los años.'}, status=403)
    accion = request.POST.get('accion', '')
    crudo = (request.POST.get('anio') or '').strip()
    if not (crudo.isdecimal() and len(crudo) == 4 and anio_sistema.ANIO_MIN <= int(crudo) <= anio_sistema.ANIO_MAX):
        return JsonResponse({'ok': False, 'error': 'Año no válido (2000 a 2100).'}, status=400)
    anio = int(crudo)
    ahora = timezone.now()
    detalle = {}
    with transaction.atomic():
        if accion == 'agregar':
            if AnioSistema.objects.filter(anio=anio).exists():
                return JsonResponse({'ok': False, 'error': f'El año {anio} ya existe.'}, status=400)
            obj = AnioSistema.objects.create(anio=anio, nota=(request.POST.get('nota') or '')[:200],
                                             actualizado_por=request.user, actualizado_en=ahora)
            detalle = {'cambio': 'agregar'}
        else:
            obj = AnioSistema.objects.select_for_update().filter(anio=anio).first()
            if obj is None:
                return JsonResponse({'ok': False, 'error': f'El año {anio} no está en la lista.'}, status=404)
            if accion == 'vigente':
                if not obj.vigente:
                    for otro in AnioSistema.objects.select_for_update().filter(vigente=True):
                        otro.vigente = False
                        otro.actualizado_por, otro.actualizado_en = request.user, ahora
                        otro.save()
                    obj.vigente, obj.visible = True, True   # el vigente siempre es visible
                    detalle = {'cambio': 'vigente'}
            elif accion == 'visible':
                valor = _bool(request.POST.get('valor'))
                if not valor and obj.vigente:
                    return JsonResponse({'ok': False, 'error': 'El año vigente no se puede ocultar.'}, status=400)
                obj.visible = valor
                detalle = {'cambio': 'visible', 'valor': valor}
            elif accion == 'cerrado':
                valor = _bool(request.POST.get('valor'))
                if valor and obj.vigente:
                    return JsonResponse({'ok': False, 'error': 'El año vigente no se puede cerrar: elige otro vigente primero.'}, status=400)
                obj.cerrado = valor
                detalle = {'cambio': 'cerrado', 'valor': valor}
            elif accion == 'nota':
                obj.nota = (request.POST.get('nota') or '')[:200]
                detalle = {'cambio': 'nota'}
            else:
                return JsonResponse({'ok': False, 'error': 'Acción no válida.'}, status=400)
            obj.actualizado_por, obj.actualizado_en = request.user, ahora
            obj.save()
    anio_sistema.invalidar()
    if detalle:
        seguridad_eventos.evento('anio_sistema', request, objetivo=str(anio), **detalle)
    return JsonResponse({'ok': True, 'anio': anio})
