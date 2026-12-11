# <--- hecho por claude code (11-dic-2026): admin de solo lectura (nada se borra)
from django.contrib import admin

from .models import AlertaLectura, LecturaSQL, ResumenLecturaDiario


class _SoloLectura(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LecturaSQL)
class LecturaSQLAdmin(_SoloLectura):
    list_display = ('fecha', 'username', 'programa', 'tipo', 'consultas', 'filas', 'repeticiones')
    list_filter = ('tipo',)
    search_fields = ('username', 'programa', 'ruta')


@admin.register(AlertaLectura)
class AlertaLecturaAdmin(_SoloLectura):
    list_display = ('fecha', 'tipo', 'username', 'mensaje', 'revisada')
    list_filter = ('tipo', 'revisada')


@admin.register(ResumenLecturaDiario)
class ResumenLecturaDiarioAdmin(_SoloLectura):
    list_display = ('fecha', 'usuario', 'base', 'acciones', 'descargas', 'filas')
