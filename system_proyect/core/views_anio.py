# <--- hecho por claude code (16-dic-2026): año GLOBAL del sistema (Servicio técnico, Inventario). Solo toca la sesión, no la BD.
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from mantenimiento import anio as anio_lib


@login_required
@require_POST
def cambiar_anio(request):
    valido = anio_lib.guardar_anio(request, request.POST.get('anio'))
    if valido is None:
        return JsonResponse({'ok': False, 'error': 'Año no válido.'}, status=400)
    return JsonResponse({'ok': True, 'anio': valido})
