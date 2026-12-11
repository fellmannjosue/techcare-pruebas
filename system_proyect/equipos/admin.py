# <--- hecho por claude code (11-dic-2026): admin de solo lectura (nada se borra)
from django.contrib import admin

from .models import ActividadEquipo, Equipo, EventoEquipo


class _SoloLectura(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Equipo)
class EquipoAdmin(_SoloLectura):
    list_display = ('__str__', 'hostname', 'usuario_windows', 'version_app', 'ultima_vez', 'abierta')
    search_fields = ('alias', 'hostname', 'usuario_windows', 'ubicacion')


@admin.register(EventoEquipo)
class EventoEquipoAdmin(_SoloLectura):
    list_display = ('equipo', 'tipo', 'usuario', 'fecha')
    list_filter = ('tipo',)


@admin.register(ActividadEquipo)
class ActividadEquipoAdmin(_SoloLectura):
    list_display = ('equipo', 'usuario', 'fecha', 'programa_label', 'paginas')
    list_filter = ('programa',)
