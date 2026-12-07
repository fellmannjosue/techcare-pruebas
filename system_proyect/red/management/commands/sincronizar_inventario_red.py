"""<--- hecho por claude code (26-nov-2026): pasa TODO el inventario (computadoras, televisores, routers) a Red · Dispositivos.
Se corre una vez (después, las señales lo mantienen al día). --verificar: solo cuenta, no escribe nada."""
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = 'Sincroniza el inventario (computadoras, televisores, routers) con Red · Dispositivos.'

    def add_arguments(self, parser):
        parser.add_argument('--verificar', action='store_true', help='Simula y deshace: no guarda nada.')

    def handle(self, *args, **o):
        from red import sync_inventario

        class _Simulacion(Exception):
            pass

        res = None
        try:
            with transaction.atomic():
                res = sync_inventario.sincronizar_todo()
                if o['verificar']:
                    raise _Simulacion
        except _Simulacion:
            self.stdout.write('(simulación: no se guardó nada)')
        for origen, r in res.items():
            self.stdout.write(f"{origen}: {r['total']} en inventario · {r['en_red']} en Red · {r['sin_ip']} sin IP válida")
            for ip, n in sorted(r['ip_repetidas'].items()):
                self.stdout.write(f'   IP repetida {ip} ({n} equipos)')
