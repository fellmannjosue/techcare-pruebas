# <--- hecho por claude code: ANA Network Manager (módulo de Red) — Fase 1
from django.apps import AppConfig


class RedConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'red'
    verbose_name = 'ANA Network Manager'

    def ready(self):
        # <--- hecho por claude code (26-nov-2026): inventario (computadoras, televisores, routers) ↔ Red · Dispositivos
        from . import sync_inventario
        sync_inventario.conectar_senales()
