# <--- hecho por claude code (11-dic-2026): monitoreo de los equipos donde está instalado el .exe de TechCare
from django.apps import AppConfig


class EquiposConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'equipos'
    verbose_name = 'Equipos (.exe)'

    def ready(self):
        from . import senales  # noqa: F401  (login/logout desde un equipo)
