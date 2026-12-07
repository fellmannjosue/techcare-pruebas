from django.apps import AppConfig


def _es_prueba(ip, agente):
    """<--- hecho por claude code (24-nov-2026): un navegador o la app SIEMPRE manda su agente; sin agente, o desde el
    propio servidor (127.0.0.1), es una prueba interna (test client / scripts) y no debe contar como acceso real."""
    return not agente or (ip or '').startswith('127.') or ip == '::1'


def _ip_publica(ip):
    import ipaddress
    try:
        return ipaddress.ip_address(ip).is_global
    except (ValueError, TypeError):
        return False


def _avisar_superusuarios(acceso, user):
    """<--- hecho por claude code (24-nov-2026): aviso en la campana cuando entra la cuenta de auditoría o cuando un
    usuario entra desde una IP pública que nunca había usado. Nunca rompe el login."""
    try:
        from django.contrib.auth import get_user_model
        from core.utils_notifications import crear_notificacion
        from .models import RegistroAcceso
        motivos = []
        if user.groups.filter(name='auditoria').exists():
            motivos.append('es la cuenta de auditoría')
        if _ip_publica(acceso.ip) and not RegistroAcceso.objects.filter(
                usuario=user, ip=acceso.ip, es_prueba=False).exclude(pk=acceso.pk).exists():
            motivos.append(f'IP de internet que nunca había usado ({acceso.ip})')
        if not motivos:
            return
        nombre = user.get_full_name() or user.get_username()
        msg = f'Inicio de sesión de {nombre} ({user.get_username()}) a las {acceso.fecha_hora:%H:%M}: {" · ".join(motivos)}.'
        extra = {'url': f'/accounts/settings/actividad/?usuario={user.get_username()}#accesos'}
        for su in get_user_model().objects.filter(is_superuser=True, is_active=True):
            crear_notificacion(su, msg, 'seguridad', tipo='alerta', extra=extra, enviar_correo=False)
    except Exception:
        pass


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_logged_out
        from django.dispatch import receiver
        from django.utils import timezone
        from .models import RegistroAcceso

        # <--- hecho por claude code (09-nov-2026): weak=False — al ser una función interna de ready(), con la referencia
        # débil por defecto Python la descartaba y la señal NUNCA registraba nada (solo registraba la vista de login).
        @receiver(user_logged_in, weak=False, dispatch_uid='tc_registro_acceso')
        def registrar_acceso(sender, request, user, **kwargs):
            # <--- hecho por claude code (09-nov-2026): IP = REMOTE_ADDR (sin proxy, X-Forwarded-For lo inventa el cliente).
            # Al "Iniciar sesión como" / "Volver" no se registra un acceso: queda en la bitácora Suplantacion.
            if request is None or getattr(request, '_tc_suplantacion', False):
                return
            from core.seguridad_eventos import ip_cliente
            ip = ip_cliente(request)
            agente = request.META.get('HTTP_USER_AGENT', '')[:500]
            acceso = RegistroAcceso.objects.create(
                usuario=user,
                username=user.get_username(),
                ip=ip or None,
                agente=agente,
                es_prueba=_es_prueba(ip, agente),
            )
            # <--- hecho por claude code (24-nov-2026): la sesión recuerda su acceso para anotar la salida y la actividad
            if hasattr(request, 'session'):
                request.session['tc_acceso_id'] = acceso.pk
            if not acceso.es_prueba:
                _avisar_superusuarios(acceso, user)

        @receiver(user_logged_out, weak=False, dispatch_uid='tc_registro_salida')
        def registrar_salida(sender, request, user, **kwargs):
            # <--- hecho por claude code (24-nov-2026): hora de salida y cómo salió (botón o aviso de inactividad)
            if request is None or not hasattr(request, 'session'):
                return
            pk = request.session.get('tc_acceso_id')
            if not pk:
                return
            cierre = 'inactividad' if request.GET.get('inactive') else 'logout'
            RegistroAcceso.objects.filter(pk=pk, salida__isnull=True).update(salida=timezone.now(), cierre=cierre)
