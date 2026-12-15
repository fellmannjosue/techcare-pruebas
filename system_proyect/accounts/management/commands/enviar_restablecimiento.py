# accounts/management/commands/enviar_restablecimiento.py
# <--- hecho por claude code (15-dic-2026): envía por correo los enlaces de restablecimiento en cola (cron cada minuto).
from django.core.management.base import BaseCommand

from accounts import restablecer as rs
from accounts.models import LoteRestablecimiento


class Command(BaseCommand):
    help = ('Envía los enlaces de restablecimiento pendientes, hasta --max por corrida (20 por defecto; '
            'con cron cada minuto = 20/min). No envía contraseñas, solo el enlace de un solo uso.')

    def add_arguments(self, parser):
        parser.add_argument('--lote', type=int, default=None, help='ID del lote (por defecto, todos los pendientes)')
        parser.add_argument('--max', type=int, default=20, dest='maximo', help='Máximo de correos por corrida')
        parser.add_argument('--reintentar', action='store_true', help='Incluye los que quedaron con error')
        parser.add_argument('--simulacro', action='store_true', help='No envía nada: solo cuenta lo que enviaría')

    def handle(self, *args, **o):
        lote = None
        if o['lote']:
            lote = LoteRestablecimiento.objects.filter(pk=o['lote']).first()
            if lote is None:
                self.stderr.write(f'No existe el lote {o["lote"]}.')
                return
        ok, mal = rs.enviar_pendientes(lote=lote, limite=o['maximo'], reintentar=o['reintentar'],
                                       simulacro=o['simulacro'])
        etiqueta = 'Simulacro: se enviarían' if o['simulacro'] else 'Enviados'
        self.stdout.write(f'{etiqueta}: {ok} · con error: {mal}')
