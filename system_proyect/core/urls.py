from django.urls import path
from .views_maintenance import (toggle_mantenimiento, estado_mantenimiento,
                                modulos_estado, modulos_guardar)
from .views_version import marcar_version_vista, novedades_json   # <--- hecho por claude code

# Notificaciones
from .views_notifications import (
    notificaciones_usuario,
    marcar_notificaciones_leidas
)

# Resúmenes para el dashboard
from .views_summary import (
    summary_tickets,
    summary_coordinacion_bl,
    summary_coordinacion_col,
)

from .views_anio import cambiar_anio   # <--- hecho por claude code (16-dic-2026): año global

urlpatterns = [
    path("anio/", cambiar_anio, name="cambiar_anio"),   # <--- hecho por claude code (16-dic-2026): POST, guarda el año en la sesión

    # ============================
    # 🔔 NOTIFICACIONES
    # ============================
    path("api/notificaciones/", notificaciones_usuario, name="api_notificaciones"),
    path("api/notificaciones/marcar/", marcar_notificaciones_leidas, name="api_notificaciones_marcar"),

    # ============================
    # 📊 SUMMARY PARA EL DASHBOARD
    # ============================
    path("api/summary/tickets/", summary_tickets, name="summary_tickets"),
    path("api/summary/coordinacion_bl/", summary_coordinacion_bl, name="summary_coordinacion_bl"),
    path("api/summary/coordinacion_col/", summary_coordinacion_col, name="summary_coordinacion_col"),

    # ============================
    # 🔧 MODO MANTENIMIENTO
    # ============================
    path("api/mantenimiento/toggle/", toggle_mantenimiento, name="toggle_mantenimiento"),
    path("api/mantenimiento/estado/", estado_mantenimiento, name="estado_mantenimiento"),
    # <--- hecho por claude code: bloqueo por formulario
    path("api/mantenimiento/modulos/", modulos_estado, name="modulos_estado"),
    path("api/mantenimiento/modulos/guardar/", modulos_guardar, name="modulos_guardar"),

    # ============================
    # 🆕 VERSIÓN / NOVEDADES   <--- hecho por claude code
    # ============================
    path("api/version/visto/", marcar_version_vista, name="marcar_version_vista"),
    path("api/novedades/", novedades_json, name="novedades_json"),   # <--- hecho por claude code (09-nov-2026): para la app .exe (público)
]
