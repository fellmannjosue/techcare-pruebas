# <--- hecho por claude code (11-dic-2026): bitácora de lecturas a SQL Server (por acción + alertas)
from django.apps import AppConfig


class LecturasSqlConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'lecturas_sql'
    verbose_name = 'Lecturas SQL Server'

    def ready(self):
        from .rastreo import instalar
        instalar()
