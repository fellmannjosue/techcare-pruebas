# <--- hecho por claude code (11-dic-2026): login/logout hechos desde un equipo con el .exe.
# Receptores a nivel de módulo (no dentro de una función): así no los descarta el weakref.
import logging

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

log = logging.getLogger(__name__)


@receiver(user_logged_in, dispatch_uid='equipos_login')
def _login(sender, request, user, **kwargs):
    if request is None:
        return
    try:
        from .services import registrar_sesion
        registrar_sesion(request, user, 'login')
    except Exception:   # el monitoreo nunca debe impedir entrar
        log.exception('equipos: no se pudo registrar el login')


@receiver(user_logged_out, dispatch_uid='equipos_logout')
def _logout(sender, request, user, **kwargs):
    if request is None or user is None:
        return
    try:
        from .services import registrar_sesion
        registrar_sesion(request, user, 'logout')
    except Exception:
        log.exception('equipos: no se pudo registrar el logout')
