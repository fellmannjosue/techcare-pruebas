# <--- hecho por claude code (16-dic-2026): respaldo por comando de los módulos pesados (Inventario, Servicio técnico).
"""Uso: manage.py respaldar_modulos inventario servicio_tecnico

Mismo formato y carpeta que «Guardar JSON general» de la web (core/limpieza_modulos.py). No borra ni modifica nada:
solo LEE la base de datos y COPIA los archivos de media dentro del ZIP. Al terminar verifica el ZIP con analizar().
"""
import os

from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model

from core import limpieza_modulos as lm


class Command(BaseCommand):
    help = 'Respalda módulos (por ejemplo inventario y servicio_tecnico) en un ZIP y comprueba que se pueda leer. No borra nada.'

    def add_arguments(self, parser):
        parser.add_argument('claves', nargs='+', help='Claves: ' + ', '.join(lm.POR_CLAVE))
        parser.add_argument('--usuario', default='comando', help='Nombre que queda en el manifiesto (por defecto: comando).')

    def handle(self, *args, **opts):
        malas = [c for c in opts['claves'] if c not in lm.POR_CLAVE]
        if malas:
            raise CommandError('Clave(s) desconocida(s): ' + ', '.join(malas) + '. Válidas: ' + ', '.join(lm.POR_CLAVE))
        U = get_user_model()
        usuario = U.objects.filter(username=opts['usuario']).first() or U(username=opts['usuario'])
        nombre = lm.crear_respaldo(opts['claves'], usuario, desde_comando=True)
        ruta = lm.ruta_respaldo(nombre)
        self.stdout.write(f'ZIP creado: {ruta} ({os.path.getsize(ruta) / 1048576:.1f} MB)')
        try:
            an = lm.analizar(ruta)
        except lm.Rechazo as e:
            raise CommandError(f'El ZIP se creó pero NO se pudo leer: {e}')
        man = lm.leer_manifiesto(nombre) or {}
        self.stdout.write(f"Verificación OK: {len(an['tablas'])} tablas, {sum(t['respaldo'] for t in an['tablas'])} registros, "
                          f"{man.get('archivos', 0)} archivos (faltantes en disco: {man.get('archivos_faltantes', 0)}).")
        for c in an['conflictos']:
            self.stdout.write(self.style.WARNING(f"Aviso: {c['tabla']} · {c['campo']} choca en {c['n']} registro(s)."))
        self.stdout.write('No se borró ni se modificó nada en la base de datos.')
