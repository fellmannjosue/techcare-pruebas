from django.apps import AppConfig


class InventarioConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'inventario'

    def ready(self):
        # <--- hecho por claude code (16-dic-2026): todo equipo NUEVO entra directo al año actual si es posterior a 2026
        from django.db.models.signals import post_save
        from mantenimiento import anio as anio_lib
        from . import anio as inv_anio

        def _alta(sender, instance, created, **kwargs):
            if created and not kwargs.get('raw'):
                inv_anio.registrar_alta(instance, anio_lib.anio_actual())

        for modelo in inv_anio.TIPO_POR_MODELO:
            post_save.connect(_alta, sender=modelo, weak=False, dispatch_uid=f'inv_alta_anio_{modelo.__name__}')
