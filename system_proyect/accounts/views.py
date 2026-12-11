from django.contrib.auth.decorators import login_not_required  # <--- hecho por claude code (seguridad 05-nov-2026): candado global de sesión
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.http import JsonResponse, HttpResponse
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.contrib.auth.models import User, Group
from django.core.mail import send_mail, EmailMultiAlternatives
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError   # <--- hecho por claude code (seguridad 05-nov-2026): PermissionDenied se usaba sin importar (500 en vez de 403)
from django.contrib.auth.password_validation import validate_password   # <--- hecho por claude code (seguridad 05-nov-2026): aplicar AUTH_PASSWORD_VALIDATORS
from django.utils.http import url_has_allowed_host_and_scheme   # <--- hecho por claude code (seguridad 05-nov-2026): ?next= del login solo al propio sitio
import datetime

# ⬅️ Nuevo sistema de notificaciones globales
from core.utils_notifications import crear_notificacion

from .forms import MaestroRegisterForm
from .models import RegistroAcceso, PerfilUsuario, CoordPermiso
from tickets.models import Ticket
from reloj.models import RelojPermiso


# =====================================================
# 🔐 LOGIN GENERAL DEL SISTEMA
# =====================================================
# ── Bloqueo de login por intentos fallidos (hecho por claude code) ───────────
# 3 intentos → bloqueo temporal 1 min (cache) · 5 intentos → bloqueo total (perfil)
_LOGIN_MAX_TEMP  = 3      # intentos para el bloqueo temporal
_LOGIN_TEMP_SECS = 60     # duración del bloqueo temporal (1 min)
_LOGIN_MAX_TOTAL = 5      # intentos para el bloqueo total
# <--- hecho por claude code (09-nov-2026, ISO 27001 · autenticación segura): límite POR IP, además del de la cuenta.
# Frena el password spraying (pocas claves contra muchos usuarios) y la fuerza bruta contra el superusuario,
# que sigue exento del bloqueo de cuenta (si se bloqueara no habría quién desbloquee). Solo retrasa: no bloquea cuentas.
_LOGIN_MAX_IP     = 20         # fallos desde una misma IP…
_LOGIN_IP_VENTANA = 15 * 60    # …dentro de 15 min → esa IP espera
_LOGIN_IP_LOCK    = 15 * 60    # 15 min sin poder intentar


def _ip_login(request):
    from core.seguridad_eventos import ip_cliente
    return ip_cliente(request) or 'sin-ip'


def _ip_es_publica(request):
    """El límite por IP solo aplica a IPs PÚBLICAS: dentro de la red de ANA casi todo llega por la
    misma IP del gateway (93 % de los accesos medidos el 09-nov-2026) y un límite ahí bloquearía a
    toda la institución por los errores de unos pocos."""
    import ipaddress
    try:
        ip = ipaddress.ip_address(_ip_login(request))
        return not (ip.is_private or ip.is_loopback)
    except ValueError:
        return False


def _ip_lock_left(request):
    import time
    if not _ip_es_publica(request):
        return 0
    from django.core.cache import cache
    ts = cache.get('login_iplock:' + _ip_login(request))
    left = int(ts - time.time()) if ts else 0
    return left if left > 0 else 0


def _registrar_fallo_ip(request):
    import time
    if not _ip_es_publica(request):
        return 0
    from django.core.cache import cache
    ip = _ip_login(request)
    n = (cache.get('login_ipfails:' + ip, 0) or 0) + 1
    cache.set('login_ipfails:' + ip, n, _LOGIN_IP_VENTANA)
    if n >= _LOGIN_MAX_IP:
        cache.set('login_iplock:' + ip, time.time() + _LOGIN_IP_LOCK, _LOGIN_IP_LOCK)
        from core.seguridad_eventos import evento
        evento('bloqueo_ip_login', request, fallos=n)
        return _LOGIN_IP_LOCK
    return 0


def _login_key(username):
    return (username or '').strip().lower()


def _registrar_intento(request, username, motivo):
    """<--- hecho por claude code (24-nov-2026): guarda el intento rechazado en accounts.IntentoFallido (nunca la
    contraseña). Con la IP bloqueada se guarda como mucho uno por minuto, para que un ataque no llene la tabla."""
    try:
        from django.core.cache import cache
        from core.seguridad_eventos import ip_cliente
        from .models import IntentoFallido
        ip = ip_cliente(request)
        if motivo == 'bloqueo_ip':
            if cache.get('login_intento_ipb:' + str(ip)):
                return
            cache.set('login_intento_ipb:' + str(ip), 1, 60)
        username = (username or '').strip()[:150]
        IntentoFallido.objects.create(
            username=username,
            usuario=User.objects.filter(username__iexact=username).first() if username else None,
            motivo=motivo, ip=ip or None,
            agente=request.META.get('HTTP_USER_AGENT', '')[:500],
        )
    except Exception:
        pass


def _resolver_username(ident):
    """<--- hecho por claude code: permite iniciar sesión con el USERNAME real o con el CORREO.
    Ej.: el admin (username 'admin', correo jfellmann@ana-hn.org) entra por 'Acceso admin' con
    'admin' o en modo normal con 'jfellmann' (el form arma jfellmann@ana-hn.org → resuelve a 'admin').
    Se resuelve ANTES de todo para que el bloqueo y la exención de superusuario usen el username real."""
    ident = (ident or '').strip()
    if not ident:
        return ident
    # 1) coincide un username exacto → tal cual (prioridad al username)
    if User.objects.filter(username__iexact=ident).exists():
        return ident
    # 2) coincide un correo único → devolver ese username real
    qs = User.objects.filter(email__iexact=ident)
    if qs.count() == 1:
        return qs.first().username
    return ident


def _es_superusuario(username):
    """<--- hecho por claude code: el superusuario NUNCA se bloquea por intentos fallidos.
    Si se bloqueara, no quedaría nadie que pueda desbloquear a los demás."""
    u = User.objects.filter(username__iexact=(username or '').strip()).first()
    return bool(u and u.is_superuser)


def _perfil_bloqueado(username):
    """(User|None, bloqueado_bool) según perfil.login_bloqueado del usuario real."""
    u = User.objects.filter(username__iexact=(username or '').strip()).first()
    if u:
        if u.is_superuser:
            return u, False   # <--- hecho por claude code: exento del bloqueo
        try:
            return u, bool(u.perfil.login_bloqueado)
        except Exception:
            return u, False
    return None, False


def _login_temp_lock_left(key):
    """Segundos restantes del bloqueo temporal (0 si no hay)."""
    import time
    from django.core.cache import cache
    ts = cache.get('login_lock:' + key)
    if not ts:
        return 0
    left = int(ts - time.time())
    return left if left > 0 else 0


def _registrar_fallo_login(username, key):
    """Suma un intento fallido y devuelve {intentos, temp_secs, total}."""
    import time
    from django.core.cache import cache
    from django.utils import timezone as _tz
    n = (cache.get('login_fails:' + key, 0) or 0) + 1
    cache.set('login_fails:' + key, n, 15 * 60)   # ventana de 15 min
    # <--- hecho por claude code (09-nov-2026, ISO 27001): el superusuario NUNCA recibe el bloqueo TOTAL
    # (no quedaría quién desbloquee), pero sí el TEMPORAL de 1 min cada 3 fallos. Antes no tenía ningún
    # límite: fuerza bruta ilimitada contra la cuenta más privilegiada.
    if _es_superusuario(username):
        estado = {'intentos': n, 'temp_secs': 0, 'total': False}
        if n % _LOGIN_MAX_TEMP == 0:
            cache.set('login_lock:' + key, time.time() + _LOGIN_TEMP_SECS, _LOGIN_TEMP_SECS)
            estado['temp_secs'] = _LOGIN_TEMP_SECS
        return estado
    estado = {'intentos': n, 'temp_secs': 0, 'total': False}
    if n >= _LOGIN_MAX_TOTAL:
        estado['total'] = True
        u = User.objects.filter(username__iexact=(username or '').strip()).first()
        if u:
            try:
                p = u.perfil
                p.login_bloqueado = True
                p.login_bloqueado_en = _tz.now()
                p.save(update_fields=['login_bloqueado', 'login_bloqueado_en'])
            except Exception:
                pass
    elif n == _LOGIN_MAX_TEMP:   # solo en el 3er intento se aplica el bloqueo de 1 min
        cache.set('login_lock:' + key, time.time() + _LOGIN_TEMP_SECS, _LOGIN_TEMP_SECS)
        estado['temp_secs'] = _LOGIN_TEMP_SECS
    return estado


def _reset_login_fails(key):
    from django.core.cache import cache
    cache.delete('login_fails:' + key)
    cache.delete('login_lock:' + key)


@login_not_required  # <--- hecho por claude code (seguridad 05-nov-2026): pública a propósito; el resto del sistema exige sesión (LoginRequiredMiddleware)
def login_view(request):
    """
    Login unificado para todos los usuarios.
    - Maestros → dashboard maestro
    - Técnicos → dashboard tickets
    - Superuser → menú principal
    """
    # <--- hecho por claude code: si ya está autenticado, redirigir al home correcto
    # (evita que el botón "atrás" del navegador muestre el login cuando ya está logueado)
    if request.user.is_authenticated:
        next_url = request.GET.get('next', '')
        # <--- hecho por claude code (seguridad 05-nov-2026): antes '//otro-sitio.com' empezaba con '/' y redirigía fuera (open redirect)
        if (next_url and next_url.startswith('/') and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure())):
            return redirect(next_url)
        return redirect('menu')

    year = datetime.datetime.now().year
    if request.method == 'POST':
        # <--- hecho por claude code: resolver username real (por username o correo) antes de todo,
        # para que el login normal por correo funcione y el superusuario quede exento del bloqueo.
        username = _resolver_username(request.POST.get('username', ''))   # <--- hecho por claude code (seguridad 05-nov-2026): .get (un POST sin el campo daba 500)
        password = request.POST.get('password', '')
        is_maestro = request.POST.get('is_maestro') == 'on'
        key = _login_key(username)

        # <--- hecho por claude code (09-nov-2026): primero el límite por IP (aplica a todos, también al superusuario)
        _ip_left = _ip_lock_left(request)
        if _ip_left > 0:
            _registrar_intento(request, username, 'bloqueo_ip')
            return render(request, 'accounts/login.html',
                          {'year': year, 'bloqueo_temp': _ip_left})

        # Bloqueo total (persistente) o temporal (cache) antes de autenticar
        _u_block, _is_blocked = _perfil_bloqueado(username)
        if _is_blocked:
            _registrar_intento(request, username, 'cuenta_bloqueada')
            return render(request, 'accounts/login.html',
                          {'year': year, 'bloqueo_total': True, 'bloqueo_username': username})
        # <--- hecho por claude code (09-nov-2026): el bloqueo temporal ahora también aplica al superusuario
        _lock_left = _login_temp_lock_left(key)
        if _lock_left > 0:
            _registrar_intento(request, username, 'bloqueo_temporal')
            return render(request, 'accounts/login.html',
                          {'year': year, 'bloqueo_temp': _lock_left})

        user = authenticate(request, username=username, password=password)

        if user:
            _reset_login_fails(key)
            def _registrar_acceso(u):
                # <--- hecho por claude code (09-nov-2026): el acceso ya lo registra la señal user_logged_in
                # (accounts/apps.py); antes se creaban DOS filas por cada login. Se deja la función vacía
                # para no tocar las llamadas.
                return None

            # <--- hecho por claude code: cookie de bienvenida universal (funciona en cualquier página destino)
            def _welcome_redirect(url_name, *args, **kwargs):
                resp = redirect(url_name, *args, **kwargs)
                nombre = user.get_full_name() or user.username
                resp.set_cookie('tc_welcome', nombre, max_age=30, httponly=False, samesite='Lax')
                return resp

            # Superuser: checkbox false → menú, checkbox true → dashboard maestro
            if user.is_superuser:
                login(request, user)
                _registrar_acceso(user)
                # <--- hecho por claude code (04-dic-2026): enlace «Crear usuario» del login → tras entrar va directo a crear
                if request.POST.get('next') == reverse('settings_usuario_crear'):
                    return _welcome_redirect('settings_usuario_crear')
                return _welcome_redirect('dashboard_maestro' if is_maestro else 'menu')

            # Staff: redirección según usuario/grupo
            if user.is_staff:
                login(request, user)
                _registrar_acceso(user)
                # Multi-rol → Panel General (reemplaza la antigua "selección de rol")
                from .panel_roles import es_multi_panel
                if es_multi_panel(user):
                    return _welcome_redirect('panel_general')
                if user.groups.filter(name='reloj').exists():
                    return _welcome_redirect('reloj_dashboard')
                # <--- hecho por claude code: Enfermería → su dashboard (antes caía al
                # dashboard_coordinador bilingüe y daba 403 aunque el login sí ocurría)
                if user.groups.filter(name='enfermeria').exists():
                    return _welcome_redirect('enfermeria:enfermeria_dashboard')
                # Cualquier usuario del área Administración → solo tickets
                if user.groups.filter(name='administracion').exists():
                    return _welcome_redirect('dashboard_administracion')
                # Coord-maestros: el checkbox determina el modo de agendas
                try:
                    _es_coord_maestro = user.perfil.es_coord_maestro
                except Exception:
                    _es_coord_maestro = False
                if _es_coord_maestro:
                    request.session['agenda_modo_maestro'] = is_maestro
                # Coordinadores con restricción de progress — siempre van al dashboard coordinador
                if user.groups.filter(name__in=['coord_progress_bl', 'coordinador_bilingue', 'coordinador_colegio']).exists():
                    if user.groups.filter(name__in=['coordinadores_colegio', 'coordinador_colegio', 'coordinadores']).exists():
                        return _welcome_redirect('dashboard_coordinador', area='colegio')
                    return _welcome_redirect('dashboard_coordinador', area='bilingue')
                if is_maestro:
                    return _welcome_redirect('dashboard_maestro')
                if user.groups.filter(name__in=['coordinadores_colegio', 'coordinador_colegio', 'coordinadores']).exists():
                    return _welcome_redirect('dashboard_coordinador', area='colegio')
                return _welcome_redirect('dashboard_coordinador', area='bilingue')

            # Construir lista de roles a partir de los grupos del usuario (case-insensitive)
            roles_disponibles = [
                _GRUPO_A_ROL[g.name.lower()]
                for g in user.groups.all()
                if g.name.lower() in _GRUPO_A_ROL
            ]
            # El rol maestro solo aparece si tiene el grupo asignado — el checkbox no lo otorga

            if not roles_disponibles:
                _registrar_intento(request, username, 'sin_rol')
                messages.error(request, 'checkbox_hint')
                return render(request, 'accounts/login.html', {'year': year})

            login(request, user)
            _registrar_acceso(user)

            if len(roles_disponibles) == 1:
                return _welcome_redirect(roles_disponibles[0]['url'])
            return _welcome_redirect('seleccion_rol')

        # ── Fallo de autenticación: contar intento y (des)bloquear ──
        _u_fallo = User.objects.filter(username__iexact=username).first() if username else None
        _registrar_intento(request, username, 'usuario' if _u_fallo is None else ('inactivo' if not _u_fallo.is_active else 'clave'))
        _ip_secs = _registrar_fallo_ip(request)
        estado = _registrar_fallo_login(username, key)
        if estado['total'] or estado['temp_secs']:
            from core.seguridad_eventos import evento
            evento('bloqueo_cuenta_login', request, objetivo=username,
                   tipo='total' if estado['total'] else 'temporal')
        if _ip_secs and not estado['total']:
            return render(request, 'accounts/login.html',
                          {'year': year, 'bloqueo_temp': _ip_secs})
        if estado['total']:
            return render(request, 'accounts/login.html',
                          {'year': year, 'bloqueo_total': True, 'bloqueo_username': username})
        if estado['temp_secs']:
            return render(request, 'accounts/login.html',
                          {'year': year, 'bloqueo_temp': estado['temp_secs']})
        restantes = max(0, _LOGIN_MAX_TEMP - estado['intentos'])
        msg = 'Credenciales inválidas.'
        if restantes:
            msg += f' Te queda{"n" if restantes != 1 else ""} {restantes} intento{"s" if restantes != 1 else ""} antes del bloqueo temporal.'
        messages.error(request, msg)

    return render(request, 'accounts/login.html', {'year': year})


# =====================================================
# 🎭 SELECCIÓN DE ROL (usuarios con múltiples roles)
# =====================================================

# Mapeo grupo → tarjeta de rol (para cualquier usuario)
_GRUPO_A_ROL = {
    'maestros_bilingue':    {'titulo': 'Maestro – Bilingüe',    'subtitulo': 'Registrar y ver mis reportes del área BL',           'icon': 'ti-school',          'clase': 'icon-bl',    'url': '/accounts/aplicar-rol/maestro_bl/'},
    'maestros_colegio':     {'titulo': 'Maestro – Colegio',     'subtitulo': 'Registrar y ver mis reportes del área Colegio',      'icon': 'ti-building-school', 'clase': 'icon-col',   'url': '/accounts/aplicar-rol/maestro_col/'},
    'coordinador_bilingue': {'titulo': 'Coordinador Bilingüe',  'subtitulo': 'Ver reportes del área BL · gestionar incidencias',   'icon': 'ti-users-group',     'clase': 'icon-coord', 'url': '/accounts/aplicar-rol/coordinador/'},
    'coordinador_colegio':  {'titulo': 'Coordinador Colegio',   'subtitulo': 'Ver reportes del área Colegio · gestionar incidencias','icon': 'ti-users-group',    'clase': 'icon-coord', 'url': '/accounts/aplicar-rol/coordinador_col/'},
    'administracion':       {'titulo': 'Administración',        'subtitulo': 'Gestión de tickets y solicitudes',                   'icon': 'ti-layout-dashboard','clase': 'icon-admin', 'url': '/tickets/dashboard_administracion/'},
    'tecnicos':             {'titulo': 'Soporte Técnico',       'subtitulo': 'Gestión de tickets técnicos',                       'icon': 'ti-tools',           'clase': 'icon-tech',  'url': '/tickets/dashboard/'},
    'enfermeria':           {'titulo': 'Enfermería',            'subtitulo': 'Atención médica y control de medicamentos',          'icon': 'ti-first-aid-kit',   'clase': 'icon-enf',   'url': '/enfermeria/'},
    'inventario':           {'titulo': 'Control y Servicio Técnico', 'subtitulo': 'Inventario de equipos y fichas de mantenimiento', 'icon': 'ti-headset',    'clase': 'icon-inv',   'url': '/servicio-tecnico/'},
    'reloj':                {'titulo': 'Control de Reloj',      'subtitulo': 'Gestión de asistencia y horarios',                  'icon': 'ti-clock',           'clase': 'icon-reloj', 'url': '/reloj/'},
    # <--- hecho por claude code: sin esta entrada, un instructor CFP sin otro grupo
    # no podía iniciar sesión ('no tienes rol asignado').
    'instructores':         {'titulo': 'Instructor CFP',        'subtitulo': 'Registrar notas de mis cursos del CFP',              'icon': 'ti-list-numbers',    'clase': 'icon-cfp',   'url': '/cfp/notas/'},
    # <--- hecho por claude code (02-oct-2026): usuarios NO staff de Mantenimiento Mecánico entran directo al módulo (sin esto el login los rechazaba)
    'mantenimiento_mecanico':         {'titulo': 'Mantenimiento Mecánico', 'subtitulo': 'Registrar entregas de combustibles y aceites', 'icon': 'ti-engine', 'clase': 'icon-admin', 'url': '/mantenimiento-mecanico/'},
    'mantenimiento_mecanico_lectura': {'titulo': 'Mantenimiento Mecánico · Auditoría', 'subtitulo': 'Ver y comentar las entregas', 'icon': 'ti-engine', 'clase': 'icon-admin', 'url': '/mantenimiento-mecanico/'},
    # <--- hecho por claude code (12-oct-2026): Mantenimiento de vehículos (ventana aparte)
    'vehiculos_registro':    {'titulo': 'Mantenimiento de vehículos', 'subtitulo': 'Registrar km y mantenimientos', 'icon': 'ti-car', 'clase': 'icon-admin', 'url': '/mantenimiento-mecanico/'},
    'vehiculos_kilometraje': {'titulo': 'Mantenimiento de vehículos', 'subtitulo': 'Registrar kilometraje', 'icon': 'ti-car', 'clase': 'icon-admin', 'url': '/mantenimiento-mecanico/'},
    # <--- hecho por claude code (10-nov-2026): rol Auditoría (ve como superusuario en solo lectura) → Panel Principal
    'auditoria':             {'titulo': 'Auditoría', 'subtitulo': 'Ver todo TechCare en solo lectura', 'icon': 'ti-eye-check', 'clase': 'icon-admin', 'url': '/accounts/menu/'},
    'vehiculos_auditoria':   {'titulo': 'Mantenimiento de vehículos · Auditoría', 'subtitulo': 'Ver y comentar', 'icon': 'ti-car', 'clase': 'icon-admin', 'url': '/mantenimiento-mecanico/'},
}

_ROLES_POR_USUARIO = {
    'druiz@ana-hn.org': [
        {'titulo': 'Coordinador Bilingüe',  'subtitulo': 'Ver reportes del área BL · gestionar incidencias',  'icon': 'ti-users-group',     'clase': 'icon-coord', 'url': '/accounts/aplicar-rol/coordinador/'},
        {'titulo': 'Maestro – Bilingüe',    'subtitulo': 'Registrar y ver mis reportes del área BL',          'icon': 'ti-school',          'clase': 'icon-bl',    'url': '/accounts/aplicar-rol/maestro_bl/'},
        {'titulo': 'Maestro – Colegio',     'subtitulo': 'Registrar y ver mis reportes del área Colegio',     'icon': 'ti-building-school', 'clase': 'icon-col',   'url': '/accounts/aplicar-rol/maestro_col/'},
    ],
    'admin2@ana-hn.org': [
        {'titulo': 'Maestro – Bilingüe',    'subtitulo': 'Registrar y ver mis reportes del área BL',          'icon': 'ti-school',          'clase': 'icon-bl',    'url': '/accounts/aplicar-rol/maestro_bl/'},
        {'titulo': 'Maestro – Colegio',     'subtitulo': 'Registrar y ver mis reportes del área Colegio',     'icon': 'ti-building-school', 'clase': 'icon-col',   'url': '/accounts/aplicar-rol/maestro_col/'},
    ],
    'glorenzo@ana-hn.org': [
        {'titulo': 'Control de Reloj',      'subtitulo': 'Gestión de asistencia y horarios',                  'icon': 'ti-clock',           'clase': 'icon-reloj', 'url': '/reloj/'},
        {'titulo': 'Control y Servicio Técnico', 'subtitulo': 'Inventario de equipos y fichas de mantenimiento', 'icon': 'ti-headset',    'clase': 'icon-inv',   'url': '/servicio-tecnico/'},
    ],
}

_ROLES_MAESTRO_DUAL = [
    {'titulo': 'Maestro – Bilingüe', 'subtitulo': 'Registrar y ver mis reportes del área BL',      'icon': 'ti-school',          'clase': 'icon-bl',  'url': '/accounts/aplicar-rol/maestro_bl/'},
    {'titulo': 'Maestro – Colegio',  'subtitulo': 'Registrar y ver mis reportes del área Colegio', 'icon': 'ti-building-school', 'clase': 'icon-col', 'url': '/accounts/aplicar-rol/maestro_col/'},
]

@login_required
def seleccion_rol(request):
    # Ventana retirada: el Panel General reemplaza la selección de rol.
    # Multi-rol → panel general; el resto → su inicio normal.
    from .panel_roles import es_multi_panel
    if es_multi_panel(request.user):
        return redirect('panel_general')
    return redirect('menu')


@login_required
def aplicar_rol(request, rol):
    """Setea la sesión de agendas según el rol elegido y redirige."""
    if rol == 'coordinador':
        request.session['agenda_modo_maestro'] = False
        request.session.pop('agenda_area_maestro', None)
        return redirect('dashboard_coordinador', area='bilingue')
    elif rol == 'maestro_bl':
        request.session['agenda_modo_maestro'] = True
        request.session['agenda_area_maestro'] = 'bilingue'
        return redirect('dashboard_maestro')
    elif rol == 'maestro_col':
        request.session['agenda_modo_maestro'] = True
        request.session['agenda_area_maestro'] = 'colegio'
        return redirect('dashboard_maestro')
    return redirect('seleccion_rol')


# =====================================================
# 📝 REGISTRO DE MAESTROS / ADMIN / STAFF
# =====================================================
# <--- hecho por claude code (seguridad): la lista de correos institucionales para el
# buscador "¿Cuál es mi correo?" ahora viene del SERVIDOR (lista blanca), no del JS fijo.
# Solo devuelve los que están habilitados y AÚN no tienen cuenta.
# <--- hecho por claude code (seguridad): PANEL DE SEGURIDAD (solo superusuario).
# Interruptores de registro y 2FA + gestión de la lista blanca de correos, en una
# sola pantalla del panel, en vez de tener que entrar al admin de Django.
def _solo_superuser(user):
    return user.is_authenticated and user.is_superuser


# <--- hecho por claude code (17-nov-2026): área automática de un correo de la lista blanca según los grupos de su cuenta.
_GRUPOS_AREA = [   # orden = prioridad (el primero que coincida manda); Dirección y Pruebas se eligen a mano
    ('coord_bl',  {'coordinador_bilingue', 'coord_notas_parcial_bl', 'coord_progress_bl'}),
    ('coord_col', {'coordinador_colegio', 'coordinador_col', 'coord_notas_parcial_col'}),
    ('bl',        {'maestros_bilingue', 'maestros_notas_parcial_bl', 'ingreso notas bilingue'}),
    ('col',       {'maestros_colegio', 'maestros_notas_parcial_col', 'control baños col', 'ingreso notas colegio'}),
    ('cfp',       {'director_cfp', 'instructores', 'instructores_cfp', 'control baños cfp', 'control baño coord cfp', 'contabilidad_cfp'}),
    ('admin',     {'administracion'}),
]


def _area_de_correo(c, usuario):
    import re as _re
    if _re.search(r'prueba|test|demo', f'{c.correo} {c.nombre}', _re.I):
        return 'pruebas'
    if usuario is None:
        return 'otros'
    grupos = {g.name for g in usuario.groups.all()}
    for area, gs in _GRUPOS_AREA:
        if grupos & gs:
            return area
    if usuario.is_superuser:
        return 'admin'
    return 'otros'


@login_required
def panel_seguridad(request):
    from django.core.exceptions import PermissionDenied
    from constance import config
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        raise PermissionDenied('Solo el superusuario.')
    registrados = set(User.objects.values_list('email', flat=True))
    correos = list(CorreoInstitucional.objects.all())
    # <--- hecho por claude code (17-nov-2026): clasificación por área (manual o automática por grupos)
    usuarios = {u.email.lower(): u for u in User.objects.prefetch_related('groups') if u.email}
    conteo = {k: 0 for k, _ in CorreoInstitucional.AREAS}
    for c in correos:
        c.ya_registrado = c.correo in registrados
        c.area_auto = _area_de_correo(c, usuarios.get(c.correo.lower()))
        c.area_ef = c.area or c.area_auto
        conteo[c.area_ef] = conteo.get(c.area_ef, 0) + 1
    from core.programas import programas_para_ui
    return render(request, 'accounts/panel_seguridad.html', {
        'registro_activo': config.REGISTRO_USUARIOS_ACTIVO,
        'dosfa_activo':    config.DOSFA_ACTIVO,
        'correos':         correos,
        'areas_correo':    [(k, n, conteo.get(k, 0)) for k, n in CorreoInstitucional.AREAS],
        'programas':       programas_para_ui(config),   # <--- hecho por claude code (10-sep-2026)
    })


@login_required
@require_POST
def seguridad_toggle(request):
    from django.http import JsonResponse
    from constance import config
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    clave = request.POST.get('clave')
    valor = request.POST.get('valor') == 'true'
    if clave not in ('REGISTRO_USUARIOS_ACTIVO', 'DOSFA_ACTIVO'):
        return JsonResponse({'ok': False, 'error': 'Interruptor inválido'}, status=400)
    setattr(config, clave, valor)
    return JsonResponse({'ok': True, 'clave': clave, 'valor': valor})


@login_required
@require_POST
def seguridad_programa_toggle(request):
    """<--- hecho por claude code (10-sep-2026): ocultar/mostrar un programa para TODOS los usuarios.

    visible=false → el programa desaparece de los menús de todos y sus rutas se bloquean
    (middleware); el superusuario lo sigue viendo con la etiqueta "Oculto".
    """
    from django.http import JsonResponse
    from constance import config
    from core.programas import POR_KEY, ocultos, guardar_ocultos
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    clave = request.POST.get('clave')
    if clave not in POR_KEY:
        return JsonResponse({'ok': False, 'error': 'Programa inválido'}, status=400)
    visible = request.POST.get('visible') == 'true'
    actual = ocultos(config)
    (actual.discard if visible else actual.add)(clave)
    actual = guardar_ocultos(config, actual)
    return JsonResponse({'ok': True, 'clave': clave, 'visible': visible,
                         'label': POR_KEY[clave]['label'], 'ocultos': sorted(actual)})


@login_required
@require_POST
def seguridad_correo_add(request):
    from django.http import JsonResponse
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    correo = (request.POST.get('correo') or '').strip().lower()
    nombre = (request.POST.get('nombre') or '').strip()[:120]
    if not correo.endswith('@ana-hn.org'):
        return JsonResponse({'ok': False, 'error': 'Debe ser un correo @ana-hn.org'}, status=400)
    obj, creado = CorreoInstitucional.objects.get_or_create(
        correo=correo, defaults={'nombre': nombre, 'activo': True})
    if not creado:
        return JsonResponse({'ok': False, 'error': 'Ese correo ya está en la lista'}, status=200)
    return JsonResponse({'ok': True, 'id': obj.id, 'correo': obj.correo, 'nombre': obj.nombre})


@login_required
@require_POST
def seguridad_correo_toggle(request):
    from django.http import JsonResponse
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = CorreoInstitucional.objects.filter(pk=request.POST.get('id')).first()
    if not obj:
        return JsonResponse({'ok': False, 'error': 'No existe'}, status=404)
    obj.activo = not obj.activo
    obj.save(update_fields=['activo'])
    return JsonResponse({'ok': True, 'activo': obj.activo})


# <--- hecho por claude code (17-nov-2026): habilitar/deshabilitar de una vez todos los correos visibles (ids) del panel.
@login_required
@require_POST
def seguridad_correo_masivo(request):
    from django.http import JsonResponse
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    ids = [i for i in request.POST.getlist('ids') if str(i).isdecimal()]
    activo = request.POST.get('activo') == '1'
    n = CorreoInstitucional.objects.filter(pk__in=ids).update(activo=activo)
    try:
        from core.seguridad_eventos import evento
        evento('lista_blanca_masivo', request, objetivo=f'{n} correos', activo=activo)
    except Exception:
        pass
    return JsonResponse({'ok': True, 'activo': activo, 'n': n})


# <--- hecho por claude code (17-nov-2026): cambiar el área de un correo (vacío = volver al automático).
@login_required
@require_POST
def seguridad_correo_area(request):
    from django.http import JsonResponse
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    obj = CorreoInstitucional.objects.filter(pk=request.POST.get('id')).first()
    if not obj:
        return JsonResponse({'ok': False, 'error': 'No existe'}, status=404)
    area = (request.POST.get('area') or '').strip()
    if area and area not in dict(CorreoInstitucional.AREAS):
        return JsonResponse({'ok': False, 'error': 'Área inválida'}, status=400)
    obj.area = area
    obj.save(update_fields=['area'])
    u = User.objects.filter(email__iexact=obj.correo).prefetch_related('groups').first()
    return JsonResponse({'ok': True, 'area': area or _area_de_correo(obj, u)})


# <--- hecho por claude code (seguridad): exportar la lista blanca (csv | json | xlsx).
@login_required
def seguridad_correos_export(request, fmt):
    from django.http import HttpResponse, JsonResponse, Http404
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    filas = list(CorreoInstitucional.objects.order_by('correo')
                 .values('correo', 'nombre', 'activo'))

    if fmt == 'json':
        resp = JsonResponse(filas, safe=False, json_dumps_params={'ensure_ascii': False, 'indent': 2})
        resp['Content-Disposition'] = 'attachment; filename="correos_permitidos.json"'
        return resp

    if fmt == 'csv':
        import csv, io
        from core.excel_seguro import texto_csv
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['correo', 'nombre', 'activo'])
        for f in filas:
            w.writerow([texto_csv(f['correo']), texto_csv(f['nombre']), '1' if f['activo'] else '0'])   # <--- hecho por claude code (11-dic-2026): sin inyección de fórmulas en el CSV
        # BOM para que Excel abra bien los acentos
        resp = HttpResponse('\ufeff' + buf.getvalue(), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = 'attachment; filename="correos_permitidos.csv"'
        return resp

    if fmt == 'xlsx':
        import io
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active; ws.title = 'Correos'
        ws.append(['correo', 'nombre', 'activo'])
        for f in filas:
            ws.append([f['correo'], f['nombre'], 1 if f['activo'] else 0])
        from core.excel_seguro import neutralizar_formulas  # <--- hecho por claude code (11-dic-2026): correos/nombres '=' no son fórmulas
        neutralizar_formulas(wb)
        buf = io.BytesIO(); wb.save(buf); buf.seek(0)
        resp = HttpResponse(buf.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        resp['Content-Disposition'] = 'attachment; filename="correos_permitidos.xlsx"'
        return resp

    raise Http404


# Importar la lista blanca desde csv | json | xlsx.
@login_required
@require_POST
def seguridad_correos_import(request):
    from django.http import JsonResponse
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)

    archivo = request.FILES.get('archivo')
    reemplazar = request.POST.get('reemplazar') == 'true'
    if not archivo:
        return JsonResponse({'ok': False, 'error': 'No se recibió ningún archivo'}, status=400)

    nombre = (archivo.name or '').lower()
    registros = []   # cada uno: {'correo':..., 'nombre':..., 'activo':bool}

    def _norm(correo, nombre_v, activo_v):
        correo = (str(correo or '')).strip().lower()
        nombre_v = (str(nombre_v or '')).strip()[:120]
        av = str(activo_v).strip().lower()
        activo = av not in ('0', 'false', 'no', 'deshabilitado', '')
        return correo, nombre_v, activo

    try:
        if nombre.endswith('.json'):
            import json as _json
            data = _json.loads(archivo.read().decode('utf-8'))
            for it in data:
                c, n, a = _norm(it.get('correo'), it.get('nombre'), it.get('activo', True))
                if c:
                    registros.append((c, n, a))
        elif nombre.endswith('.csv'):
            import csv, io
            texto = archivo.read().decode('utf-8-sig')
            for row in csv.DictReader(io.StringIO(texto)):
                # tolera cabeceras en mayúsculas/espacios
                low = { (k or '').strip().lower(): v for k, v in row.items() }
                c, n, a = _norm(low.get('correo'), low.get('nombre'), low.get('activo', '1'))
                if c:
                    registros.append((c, n, a))
        elif nombre.endswith('.xlsx'):
            from openpyxl import load_workbook
            wb = load_workbook(archivo, read_only=True, data_only=True)
            ws = wb.active
            filas = list(ws.iter_rows(values_only=True))
            if not filas:
                return JsonResponse({'ok': False, 'error': 'El archivo está vacío'}, status=400)
            cab = [str(x or '').strip().lower() for x in filas[0]]
            def idx(nombre_col, defecto=None):
                return cab.index(nombre_col) if nombre_col in cab else defecto
            i_c, i_n, i_a = idx('correo', 0), idx('nombre', 1), idx('activo', 2)
            for r in filas[1:]:
                correo = r[i_c] if i_c is not None and i_c < len(r) else None
                nom    = r[i_n] if i_n is not None and i_n < len(r) else ''
                act    = r[i_a] if i_a is not None and i_a < len(r) else '1'
                c, n, a = _norm(correo, nom, act)
                if c:
                    registros.append((c, n, a))
        else:
            return JsonResponse({'ok': False, 'error': 'Formato no soportado. Usa CSV, JSON o XLSX.'}, status=400)
    except Exception as e:
        return JsonResponse({'ok': False, 'error': f'No se pudo leer el archivo: {e}'}, status=200)

    # Validación: todos deben ser @ana-hn.org
    malos = [c for c, _, _ in registros if not c.endswith('@ana-hn.org')]
    if malos:
        return JsonResponse({'ok': False,
            'error': f'Hay {len(malos)} correo(s) que no son @ana-hn.org (ej: {malos[0]}). Corrige el archivo.'}, status=200)
    if not registros:
        return JsonResponse({'ok': False, 'error': 'El archivo no tiene correos válidos.'}, status=200)

    creados = actualizados = 0
    vistos = set()
    for correo, nom, activo in registros:
        if correo in vistos:
            continue
        vistos.add(correo)
        obj, creado = CorreoInstitucional.objects.update_or_create(
            correo=correo, defaults={'nombre': nom, 'activo': activo})
        creados += creado
        actualizados += (0 if creado else 1)

    eliminados = 0
    if reemplazar:
        # los que NO vengan en el archivo se quitan (modo "reemplazar toda la lista")
        borrar = CorreoInstitucional.objects.exclude(correo__in=vistos)
        eliminados = borrar.count()
        borrar.delete()

    return JsonResponse({'ok': True, 'creados': creados, 'actualizados': actualizados,
                         'eliminados': eliminados, 'total': len(vistos)})


@login_required
@require_POST
def seguridad_correo_del(request):
    from django.http import JsonResponse
    from .models import CorreoInstitucional
    if not _solo_superuser(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    n, _ = CorreoInstitucional.objects.filter(pk=request.POST.get('id')).delete()
    return JsonResponse({'ok': bool(n)})


# <--- hecho por claude code (seguridad): pantalla de verificación 2FA por correo.
@login_required
def verificar_2fa(request):
    from datetime import timedelta
    import random
    from django.utils import timezone
    from django.core.mail import send_mail
    from django.conf import settings as _st
    from .models import Verificacion2FA
    from .dosfa import dosfa_activo, necesita_verificar, CODIGO_VIGENCIA_MIN, MAX_INTENTOS

    # Si el 2FA está apagado o ya no le toca, no hay nada que verificar
    if not dosfa_activo() or not necesita_verificar(request.user):
        return redirect(request.session.pop('dosfa_next', None) or 'menu')

    v, _ = Verificacion2FA.objects.get_or_create(usuario=request.user)
    correo = request.user.email

    def _enviar_codigo(reiniciar_intentos=True):
        import secrets as _secrets   # <--- hecho por claude code (seguridad 05-nov-2026): código con generador criptográfico (random es predecible)
        codigo = f'{_secrets.randbelow(1000000):06d}'
        v.codigo = codigo
        v.codigo_expira = timezone.now() + timedelta(minutes=CODIGO_VIGENCIA_MIN)
        if reiniciar_intentos:   # <--- hecho por claude code (11-dic-2026): un reenvío no devuelve intentos mientras queden disponibles
            v.intentos = 0
        v.save(update_fields=['codigo', 'codigo_expira', 'intentos'])
        try:
            # <--- hecho por claude code (10-nov-2026): correo HTML con el mismo estilo que la pantalla (+ texto plano de respaldo)
            from django.template.loader import render_to_string
            from core.seguridad_eventos import ip_cliente
            _ctx = {'codigo': codigo, 'minutos': CODIGO_VIGENCIA_MIN,
                    'nombre': request.user.first_name or '',
                    'cuando': timezone.localtime(timezone.now()).strftime('%d/%m/%Y a las %H:%M') if _st.USE_TZ else timezone.now().strftime('%d/%m/%Y a las %H:%M'),
                    'ip': ip_cliente(request)}
            try:   # la IP interna (casi siempre el gateway 192.168.10.1) no le dice nada a quien lee el correo
                import ipaddress as _ipa
                if _ipa.ip_address(_ctx['ip']).is_private:
                    _ctx['ip'] = ''
            except Exception:
                _ctx['ip'] = ''
            send_mail(
                f'{codigo} es tu código de verificación — TechCare',
                f'Verificación en dos pasos — TechCare\n\n'
                f'Tu código de verificación es: {codigo}\n'
                f'Caduca en {CODIGO_VIGENCIA_MIN} minutos y solo sirve una vez.\n\n'
                f'¿No fuiste tú? Ignora este correo y avisa a Soporte con un ticket. '
                f'Solicitado el {_ctx["cuando"]}' + (f' desde la dirección {_ctx["ip"]}' if _ctx['ip'] else '') + '.\n\n'
                f'Soporte de TechCare nunca te pedirá este código ni tu contraseña.',
                _st.DEFAULT_FROM_EMAIL, [correo], fail_silently=False,
                html_message=render_to_string('accounts/email/codigo_2fa.html', _ctx))
            return True
        except Exception as e:
            print('[2FA] no se pudo enviar el código:', e)
            return False

    if request.method == 'POST':
        if request.POST.get('reenviar'):
            # <--- hecho por claude code (11-dic-2026): enfriamiento de 30 s entre envíos (sin sesión: se deduce de la caducidad)
            if v.codigo_expira:
                faltan = 30 - int((timezone.now() - (v.codigo_expira - timedelta(minutes=CODIGO_VIGENCIA_MIN))).total_seconds())
                if faltan > 0:
                    try:
                        from core.seguridad_eventos import evento
                        evento('dosfa_reenvio_bloqueado', request, espera_s=faltan)
                    except Exception:
                        pass
                    messages.warning(request, f'Espera {faltan} s para pedir otro código.')
                    return render(request, 'accounts/verificar_2fa.html', {'correo': correo})
            # quien agotó los intentos (o dejó caducar el código) arranca de cero; los demás conservan su contador
            caducado = not v.codigo_expira or timezone.now() > v.codigo_expira
            ok = _enviar_codigo(reiniciar_intentos=(v.intentos >= MAX_INTENTOS or caducado))
            messages.info(request, 'Te enviamos un código nuevo.' if ok
                          else 'No se pudo enviar el correo. Intenta de nuevo.')
            return render(request, 'accounts/verificar_2fa.html', {'correo': correo})

        ingresado = (request.POST.get('codigo') or '').strip()
        if v.intentos >= MAX_INTENTOS:
            messages.error(request, 'Demasiados intentos. Pide un código nuevo.')
        elif not v.codigo or not v.codigo_expira or timezone.now() > v.codigo_expira:
            messages.error(request, 'El código caducó. Pide uno nuevo.')
        elif __import__('hmac').compare_digest(ingresado.encode(), v.codigo.encode()):   # <--- hecho por claude code (seguridad 05-nov-2026): comparación en tiempo constante
            v.ultima_verificacion = timezone.now()
            v.codigo = ''
            v.codigo_expira = None
            v.intentos = 0
            v.save(update_fields=['ultima_verificacion', 'codigo', 'codigo_expira', 'intentos'])
            destino = request.session.pop('dosfa_next', None) or 'menu'
            return redirect(destino)
        else:
            v.intentos += 1
            v.save(update_fields=['intentos'])
            messages.error(request, f'Código incorrecto. Intento {v.intentos} de {MAX_INTENTOS}.')
        return render(request, 'accounts/verificar_2fa.html', {'correo': correo})

    # GET: manda el código la primera vez que se abre
    if not v.codigo or not v.codigo_expira or timezone.now() > v.codigo_expira:
        _enviar_codigo()
    return render(request, 'accounts/verificar_2fa.html', {'correo': correo})


@login_required
def correos_disponibles_json(request):
    from django.http import JsonResponse
    from .models import CorreoInstitucional
    if not _can_manage(request.user):
        return JsonResponse({'correos': []}, status=403)
    registrados = set(User.objects.values_list('email', flat=True))
    correos = [c.correo for c in CorreoInstitucional.objects.filter(activo=True)
               if c.correo not in registrados]
    return JsonResponse({'correos': sorted(correos)})


def _grupo_de_registro(area, cargo):
    """(grupo, is_staff) que recibe la cuenta creada por el registro, según área y cargo."""
    if area == 'bilingue':
        return ('maestros_bilingue', False) if cargo == 'docente' else ('coordinador_bilingue', True)
    if area == 'colegio':
        if cargo == 'docente':
            return 'maestros_colegio', False
        if cargo == 'instructor_cfp':
            return 'instructores', False   # solo ve Notas CFP + Tickets
        return 'coordinador_colegio', True
    return 'administracion', True


_REG_PUBLICO_LIMITE = 10          # <--- hecho por claude code (04-dic-2026): intentos de registro sin sesión por IP
_REG_PUBLICO_VENTANA = 60 * 60    # en una hora


@login_not_required  # <--- hecho por claude code (04-dic-2026): registro abierto desde el login (pedido del usuario), solo lista blanca y solo cuentas sin staff
def register_maestro(request):
    """
    Registro completo con envío de correo y asignación de grupos.
    Sin sesión (desde el login): solo correos de la lista blanca, solo cuentas de docente/instructor
    (grupos delegables, sin staff), con límite de intentos por IP y sin mandar la contraseña por correo.
    """
    publico = not request.user.is_authenticated
    # <--- hecho por claude code (seguridad): antes esta vista era PÚBLICA y creaba
    # cuentas con is_staff=True para coordinadores. Ahora: solo un administrador
    # (superusuario o staff con puede_ver_usuarios) y solo si el registro está activo.
    from django.core.exceptions import PermissionDenied
    from constance import config
    if not publico and not _can_manage(request.user):
        raise PermissionDenied('Solo un administrador puede crear usuarios.')
    if not config.REGISTRO_USUARIOS_ACTIVO:
        return render(request, 'accounts/register.html',   # <--- hecho por claude code (07-dic-2026): el aviso lo pinta la plantilla (antes salía dos veces)
                      {'form': MaestroRegisterForm(), 'registro_desactivado': True, 'publico': publico})

    if request.method == 'POST':
        form = MaestroRegisterForm(request.POST)
        if publico:
            from django.core.cache import cache
            from core.seguridad_eventos import ip_cliente, evento
            _clave = 'reg_publico_ip:' + (ip_cliente(request) or '')
            _n = (cache.get(_clave, 0) or 0) + 1
            cache.set(_clave, _n, _REG_PUBLICO_VENTANA)
            if _n > _REG_PUBLICO_LIMITE:
                evento('registro_publico_limitado', request)
                messages.error(request, 'Demasiados intentos de registro. Intenta de nuevo en una hora.')
                return render(request, 'accounts/register.html', {
                    'form': form, 'year': datetime.datetime.now().year, 'publico': publico})

        grupo_reg, staff_reg = None, False
        if form.is_valid():
            # <--- hecho por claude code (seguridad 05-nov-2026): grupo y staff se calculan ANTES de crear la cuenta; el gestor delegado solo crea cuentas SIN staff y con grupo delegable (bilingüe + instructor_cfp le daba coordinador_bilingue staff)
            grupo_reg, staff_reg = _grupo_de_registro(form.cleaned_data['area'], form.cleaned_data.get('cargo'))
            if (publico or not request.user.is_superuser) and (staff_reg or grupo_reg not in _GRUPOS_DELEGABLES):
                campo_err = 'area' if form.cleaned_data['area'] == 'administracion' else 'cargo'   # <--- hecho por claude code (seguridad 05-nov-2026): con Administración el select de cargo está oculto (registro.js) y el error no se veía
                form.add_error(campo_err, 'Las cuentas de coordinación o administración las crea un administrador.' if publico
                               else 'Solo el superusuario puede crear cuentas de coordinación o administración.')

        if form.is_valid():
            first_name = form.cleaned_data['first_name']
            last_name = form.cleaned_data['last_name']
            email = form.cleaned_data['email']
            password = form.cleaned_data['password']

            # Crear usuario
            user = User.objects.create_user(
                username=email,
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name
            )

            # Asignar grupo (y staff) según área y cargo: _grupo_de_registro
            user.is_staff = staff_reg
            group, _ = Group.objects.get_or_create(name=grupo_reg)
            user.groups.add(group)
            user.save()
            if publico:
                from core.seguridad_eventos import evento
                evento('registro_publico', request, objetivo=user, grupo=grupo_reg)
                password = '(la que elegiste al registrarte)'   # <--- hecho por claude code (04-dic-2026): sin sesión no se manda la contraseña por correo

            # Enviar correo
            try:
                nombre_completo = f"{first_name} {last_name}".strip()
                texto_plano = (
                    f'Hola {nombre_completo},\n\n'
                    f'Se ha creado una cuenta para ti en el Sistema TechCare.\n\n'
                    f'Usuario    : {email}\n'
                    f'Contraseña : {password}\n\n'
                    f'Accede al sistema en:\n'
                    f'https://servicios.ana-hn.org:437\n\n'
                    f'Por seguridad, cambia tu contraseña en el primer inicio de sesión.'
                )
                html_bienvenida = f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f0f4f8;font-family:Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f4f8;padding:32px 0;">
  <tr><td align="center">
    <table width="560" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:12px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,0.10);">
      <tr>
        <td style="background:linear-gradient(135deg,#1864ab,#228be6);padding:32px 40px;text-align:center;">
          <p style="margin:0;font-size:26px;font-weight:700;color:#ffffff;letter-spacing:-0.5px;">TechCare</p>
          <p style="margin:6px 0 0;font-size:13px;color:rgba(255,255,255,0.75);">Asociación Nuevo Amanecer</p>
        </td>
      </tr>
      <tr>
        <td style="padding:36px 40px 24px;">
          <p style="margin:0 0 8px;font-size:20px;font-weight:700;color:#1a1a2e;">¡Bienvenido/a, {nombre_completo}!</p>
          <p style="margin:0 0 24px;font-size:14px;color:#6c757d;">Tu cuenta en el Sistema TechCare ha sido creada exitosamente.</p>
          <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8f9fa;border-radius:8px;padding:20px;margin-bottom:24px;">
            <tr>
              <td style="padding:6px 0;">
                <span style="font-size:12px;color:#6c757d;text-transform:uppercase;letter-spacing:0.5px;">Usuario</span><br>
                <span style="font-size:15px;font-weight:600;color:#1a1a2e;">{email}</span>
              </td>
            </tr>
            <tr><td style="border-top:1px solid #e9ecef;padding-top:12px;margin-top:12px;">
              <span style="font-size:12px;color:#6c757d;text-transform:uppercase;letter-spacing:0.5px;">Contraseña</span><br>
              <span style="font-size:15px;font-weight:600;color:#1a1a2e;font-family:monospace;">{password}</span>
            </td></tr>
          </table>
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr><td align="center">
              <a href="https://servicios.ana-hn.org:437"
                 style="display:inline-block;background:#228be6;color:#ffffff;text-decoration:none;padding:13px 36px;border-radius:8px;font-size:15px;font-weight:600;">
                Acceder al sistema
              </a>
            </td></tr>
          </table>
        </td>
      </tr>
      <tr>
        <td style="background:#f8f9fa;padding:16px 40px;border-top:1px solid #e9ecef;text-align:center;">
          <p style="margin:0;font-size:12px;color:#adb5bd;">
            Por seguridad, cambia tu contraseña en el primer inicio de sesión.<br>
            © {datetime.datetime.now().year} Soporte Técnico – Asociación Nuevo Amanecer
          </p>
        </td>
      </tr>
    </table>
  </td></tr>
</table>
</body></html>"""
                msg = EmailMultiAlternatives(
                    'Bienvenido al Sistema TechCare',
                    texto_plano,
                    settings.DEFAULT_FROM_EMAIL,
                    [email],
                )
                msg.attach_alternative(html_bienvenida, "text/html")
                msg.send(fail_silently=False)
            except Exception as e:
                messages.warning(request, f"Cuenta creada, pero no se envió el correo: {e}")

            messages.success(request, "¡Registro exitoso!")
            return redirect('login')

    else:
        form = MaestroRegisterForm()

    year = datetime.datetime.now().year
    return render(request, 'accounts/register.html', {   # <--- hecho por claude code (04-dic-2026): todos_usuarios no lo usaba la plantilla (y sin sesión expondría correos)
        'form': form,
        'year': year,
        'publico': publico,
    })


# =====================================================
# 🖥 MENU PRINCIPAL
# =====================================================
@login_required
def menu_view(request):
    """
    Panel principal de TechCare, con tarjetas estadísticas
    y visibilidad por módulos.
    Superusers y administración ven el panel completo.
    Coordinadores, maestros y técnicos son redirigidos a su dashboard.
    """
    user = request.user

    # ── Redirigir a usuarios que tienen su propio dashboard ──────────────────
    if not user.is_superuser:
        # Staff multi-rol → dashboard general (todos sus botones en un solo lugar)
        from .panel_roles import es_multi_panel
        if es_multi_panel(user):
            return redirect('panel_general')

        # Solo Progress → progress report directo
        if user.groups.filter(name='solo_progress').exists():
            return redirect('progress_report_bilingue')

        # <--- hecho por claude code (06-nov-2026): solo Mantenimiento Mecánico → su hub es el Panel Principal
        from .panel_roles import solo_mant_mecanico
        if solo_mant_mecanico(user):
            return redirect('mantenimiento_mecanico:index')

        # Técnicos → tickets
        if user.groups.filter(name='tecnicos').exists():
            return redirect('technician_dashboard')  # <--- hecho por claude code (seguridad 05-nov-2026): 'tickets_dashboard' no existe (NoReverseMatch = 500)

        # Reloj → dashboard reloj
        if user.groups.filter(name='reloj').exists() and not user.groups.filter(
            name__in=['administracion', 'coordinador_bilingue', 'coordinadores_colegio',
                      'coordinador_colegio', 'coordinadores', 'maestros_bilingue', 'maestros_colegio']
        ).exists():
            return redirect('reloj_dashboard')

        # Administración → su dashboard
        # <--- hecho por claude code: 'instructores' excluido; su inicio sigue siendo el Panel Principal (Tickets + CFP)
        if user.groups.filter(name='administracion').exists() and not user.groups.filter(
            name__in=['coordinador_bilingue', 'coordinadores_colegio', 'coordinador_colegio',
                      'coordinadores', 'maestros_bilingue', 'maestros_colegio', 'instructores']
        ).exists():
            return redirect('dashboard_administracion')

        # Staff (coordinadores) en modo maestro → dashboard maestro
        if user.is_staff and request.session.get('agenda_modo_maestro'):
            return redirect('dashboard_maestro')

        # Staff (coordinadores) en modo coordinador
        if user.is_staff:
            if user.groups.filter(name__in=['coordinadores_colegio', 'coordinador_colegio', 'coordinadores']).exists():
                return redirect('dashboard_coordinador', area='colegio')
            if user.groups.filter(name__in=['coordinador_bilingue', 'coordinador_bl', 'coord_progress_bl']).exists():
                return redirect('dashboard_coordinador', area='bilingue')

        # Maestros regulares
        in_mbl  = user.groups.filter(name='maestros_bilingue').exists()
        in_mcol = user.groups.filter(name='maestros_colegio').exists()
        if in_mbl or in_mcol:
            # maestro en ambas áreas → panel general (con toggle); si no, su dashboard
            if in_mbl and in_mcol:
                return redirect('panel_general')
            return redirect('dashboard_maestro')
    # ─────────────────────────────────────────────────────────────────────────

    year = datetime.datetime.now().year

    # =====================================================
    # 🔥 TICKETS (todos los NO resueltos)
    # =====================================================
    # <--- hecho por claude code: el técnico ve el total; un usuario normal solo sus propios tickets
    _qs_tk = Ticket.objects.exclude(status__iexact="Resuelto")
    if not (user.is_superuser or user.has_perm('tickets.view_ticket')):
        _qs_tk = _qs_tk.filter(usuario=user)
    tickets_pendientes = _qs_tk.count()

    # =====================================================
    # 🔥 REPORTES DE CONDUCTA — BILINGÜE
    # =====================================================
    try:
        from conducta.models import ReporteInformativo, ReporteConductual, ProgressReport

        reportes_bl = (
            ReporteInformativo.objects.filter(area='bilingue', estado='enviado').count() +
            ReporteConductual.objects.filter(area='bilingue', estado='enviado').count() +
            ProgressReport.objects.filter(estado='enviado').count()
        )
    except:
        reportes_bl = 0

    # =====================================================
    # 🔥 REPORTES DE CONDUCTA — COLEGIO
    # =====================================================
    try:
        from conducta.models import ReporteInformativo, ReporteConductual

        reportes_col = (
            ReporteInformativo.objects.filter(area='colegio', estado='enviado').count() +
            ReporteConductual.objects.filter(area='colegio', estado='enviado').count()
        )
    except:
        reportes_col = 0

    # =====================================================
    # 🔥 RELOJ (compensatorios / permisos)
    # =====================================================
    try:
        from reloj.models import Solicitud
        reloj_pendientes = Solicitud.objects.exclude(estado__iexact="Aprobado").count()
    except:
        reloj_pendientes = 0

    # =====================================================
    # 🔰 ROLES Y PERMISOS
    # =====================================================
    is_admin            = user.is_superuser
    is_administracion   = user.groups.filter(name='administracion').exists()
    is_group_enfermeria = user.groups.filter(name='enfermeria').exists()
    is_group_inventario = user.groups.filter(name='inventario').exists()
    is_group_reloj      = user.groups.filter(name='reloj').exists()

    is_coord_bilingue   = user.groups.filter(name='coordinador_bilingue').exists()
    is_coord_colegio    = user.groups.filter(name='coordinador_colegio').exists()
    is_maestro_bilingue = user.groups.filter(name='maestros_bilingue').exists()
    is_maestro_colegio  = user.groups.filter(name='maestros_colegio').exists()

    # =====================================================
    # 🔐 PERMISOS
    # =====================================================
    can_view_inventory   = user.has_perm('inventario.view_inventariomedicamento')
    can_view_maintenance = user.has_perm('mantenimiento.view_mantenimiento')
    can_view_tickets     = user.has_perm('tickets.view_ticket')
    can_view_sponsors    = user.has_perm('sponsors.view_sponsor')

    # =====================================================
    # 🚫 BLOQUEO DE TARJETAS PARA USUARIOS ESPECÍFICOS
    # =====================================================
    # admin2 y admin3 NO deben ver ninguna tarjeta
    blocked_users = ["admin2", "admin3"]
    show_cards = user.username not in blocked_users

    # =====================================================
    # CONTEXTO FINAL PARA EL HTML
    # =====================================================
    todos_usuarios = User.objects.filter(is_active=True).exclude(email='').order_by('first_name', 'last_name')

    from core.maintenance_modules import usuarios_para_lista
    context = {
        'year': year,
        'todos_usuarios': todos_usuarios,
        'mant_usuarios': usuarios_para_lista(todos_usuarios),   # <--- hecho por claude code (01-dic-2026): lista del Modo Mantenimiento

        # ---------- Tarjetas del dashboard ----------
        'tickets_pendientes': tickets_pendientes,
        'reportes_bl': reportes_bl,
        'reportes_col': reportes_col,
        'reloj_pendientes': reloj_pendientes,

        # ---------- Mostrar/ocultar TODAS las tarjetas ----------
        'show_cards': show_cards,

        # ---------- Visibilidad según rol ----------
        'is_administracion': is_administracion,

        'show_inventory':   is_admin or can_view_inventory or is_group_inventario,
        'show_maintenance': is_admin or can_view_maintenance,
        'show_servicio':    is_admin or can_view_inventory or is_group_inventario or can_view_maintenance,   # <--- hecho por claude code (28-sep-2026)
        'show_datashow':    is_admin or user.groups.filter(name='datashow').exists(),   # <--- hecho por claude code (03-nov-2026): solo el grupo "datashow" (Config → Acceso a DataShow)
        'show_mant_mecanico': is_admin or user.groups.filter(name__in=['mantenimiento_mecanico', 'mantenimiento_mecanico_lectura', 'vehiculos_registro', 'vehiculos_kilometraje', 'vehiculos_auditoria']).exists(),   # <--- hecho por claude code (12-oct-2026): combustibles ∪ vehículos (un solo módulo)
        'show_vehiculos':     is_admin or user.groups.filter(name__in=['vehiculos_registro', 'vehiculos_kilometraje', 'vehiculos_auditoria']).exists(),   # <--- hecho por claude code (12-oct-2026)
        'show_camaras_inv': is_admin or can_view_inventory or can_view_maintenance or is_group_inventario,
        # <--- hecho por claude code: 'instructores' ya no da tickets por sí solo; se les puso el grupo 'administracion'
        'show_tickets':     is_admin or can_view_tickets or is_administracion,
        # <--- hecho por claude code: solo técnicos/admin van al panel de gestión; el resto al panel de usuario
        'tickets_url':      reverse('technician_dashboard') if (is_admin or can_view_tickets) else reverse('dashboard_administracion'),
        'tickets_sub':      'Gestión de solicitudes' if (is_admin or can_view_tickets) else 'Generar y consultar mis tickets',
        'show_sponsors':    is_admin or can_view_sponsors,
        'show_cfp':         user.is_superuser or user.groups.filter(name__in=['director_cfp', 'instructores']).exists(),
        'show_enfermeria':  is_admin or is_group_enfermeria or is_coord_bilingue,
        'show_reloj':       is_admin or is_group_reloj,
        # <--- hecho por claude code: Monitoreo (auditoría/actividad) para el grupo 'monitoreo'
        'show_monitoreo':   is_admin or user.groups.filter(name='monitoreo').exists(),

        'show_coordinador_bilingue': is_admin or is_coord_bilingue,
        'show_coordinador_colegio':  is_admin or is_coord_colegio,
        'show_agendas':        is_admin or is_coord_bilingue or is_coord_colegio or is_maestro_bilingue or is_maestro_colegio,
        'show_directorio':     is_admin or is_coord_bilingue or is_coord_colegio,
        'show_calculadoras':   is_admin or user.groups.filter(name='calculadoras_tiempo').exists(),  # <--- hecho por claude code (30-sep-2026): + grupo calculadoras_tiempo

        # <--- hecho por claude code: 'atencion_padres' y 'camaras' eliminadas (no se usaban)
        'show_salidas_bano':    user.is_superuser or user.groups.filter(
                                    name__in=['control baño coord', 'control baños col']
                                ).exists(),
        # <--- hecho por claude code: Salidas Baño CFP con sus propios grupos
        'show_salidas_bano_cfp': user.is_superuser or user.groups.filter(
                                    name__in=['control baño coord cfp', 'control baños cfp']
                                ).exists(),
    }

    # <--- hecho por claude code (10-sep-2026): programas ocultos a todos (Configuración → Seguridad)
    from constance import config as _cfg_prog
    from core.programas import ocultos as _prog_ocultos, aplicar_ocultos as _aplicar_ocultos
    _aplicar_ocultos(context, _prog_ocultos(_cfg_prog))

    # <--- hecho por claude code: pasar show_welcome al contexto antes de limpiar la sesión
    show_welcome = request.session.pop('show_welcome', False)
    context['show_welcome'] = show_welcome
    context['welcome_name']  = request.user.get_full_name() or request.user.username

    # Superusuario: Panel Principal (Django). <--- hecho por claude code: el redirect al
    # prototipo SPA Next (/portal/app/) se retiró el 26-ago-2026; ese portal ya no existe.
    if user.is_superuser:
        return render(request, 'accounts/panel_super.html', {
            # <--- hecho por claude code (30-sep-2026): diseño Horizon Split — cuadrícula de módulos
            # con categoría (Soporte / Académico / Administración) para las pestañas de filtro
            'grupos_panel': _grupos_super_panel_cat(),
            'saludo': _saludo_hora(),
            'fecha_larga': _fecha_larga_es(),
            'tickets_pendientes': tickets_pendientes,
            'reportes_bl': reportes_bl,
            'reportes_col': reportes_col,
            'show_welcome': show_welcome,
            'welcome_name': context['welcome_name'],
            # <--- hecho por claude code: datos reales para las gráficas de actividad
            **_datos_actividad_panel(),
        })

    return render(request, 'accounts/menu.html', context)


# <--- hecho por claude code: panel del superusuario por 6 grupos
GRUPOS_SUPER = [
    {'key': 'soporte', 'titulo': 'Soporte y TI', 'icon': 'ti-headset', 'color': '#00BFFF',
     'desc': 'Tickets, inventario y mantenimiento',
     'cards': [
        {'t': 'Sistema de Tickets', 's': 'Gestión de solicitudes', 'i': 'ti-ticket', 'c': '#206bc4', 'url': 'technician_dashboard'},
        # <--- hecho por claude code (28-sep-2026): Inventario + Mantenimiento se unen en un solo hub
        {'t': 'Control y Servicio Técnico', 's': 'Inventario de equipos y fichas de mantenimiento', 'i': 'ti-headset', 'c': '#0ca678', 'url': 'servicio_tecnico:hub'},
        {'t': 'Inventario y Mant. de Cámaras', 's': 'Cámaras, NVRs, gabinetes', 'i': 'ti-camera', 'c': '#4263eb', 'url': 'inventario_camaras:hub'},
        # <--- hecho por claude code (03-nov-2026): reserva de DataShow (el usuario agenda, Soporte autoriza)
        {'t': 'Solicitud de DataShow', 's': 'Calendario de reservas · autoriza Soporte', 'i': 'ti-calendar-plus', 'c': '#ae3ec9', 'url': 'datashow:index'},
     ]},
    # <--- hecho por claude code (22-oct-2026): Inventario General y Préstamo de equipo salieron de Control y Servicio Técnico a grupos propios
    {'key': 'inventario_general', 'titulo': 'Inventario General', 'icon': 'ti-package', 'color': '#0ca678',
     'desc': 'Mobiliario y otros bienes',
     'cards': [
        {'t': 'Inventario General', 's': 'Mobiliario y otros bienes', 'i': 'ti-package', 'c': '#0ca678', 'url': 'inventario:inventario_general'},
     ]},
    {'key': 'prestamo_equipo', 'titulo': 'Préstamo de equipo', 'icon': 'ti-transfer-out', 'color': '#7048e8',
     'desc': 'Solicitudes de préstamo (sincroniza con inventario)',
     'cards': [
        {'t': 'Préstamos de equipo', 's': 'Solicitud con 4 firmas', 'i': 'ti-transfer-out', 'c': '#7048e8', 'url': 'mantenimiento:fichas', 'args': {'tipo': 'prestamos'}},
     ]},
    # <--- hecho por claude code: Gestión de Desarrollo en grupo propio (sacado de Soporte y TI)
    {'key': 'desarrollo', 'titulo': 'Gestión de Desarrollo', 'icon': 'ti-clipboard-list', 'color': '#ae3ec9',
     'desc': 'Requerimientos y proyectos',
     'cards': [
        {'t': 'Gestión de Desarrollo', 's': 'Requerimientos y proyectos', 'i': 'ti-clipboard-list', 'c': '#ae3ec9', 'url': 'desarrollo:dashboard'},
     ]},
    {'key': 'academico', 'titulo': 'Académico', 'icon': 'ti-school', 'color': '#228B22',
     'desc': 'Coordinación, agendas, tutorías y período',
     'cards': [
        {'t': 'Coordinador BL', 's': 'Bilingüe', 'i': 'ti-chalkboard', 'c': '#0ca678', 'url': 'dashboard_coordinador', 'args': {'area': 'bilingue'}},
        {'t': 'Coordinador Colegio', 's': 'Colegio', 'i': 'ti-user-cog', 'c': '#f08c00', 'url': 'dashboard_coordinador', 'args': {'area': 'colegio'}},
        {'t': 'Agendas', 's': 'Agendas semanales', 'i': 'ti-calendar-week', 'c': '#7048e8', 'url': 'agendas:form_agenda'},
        {'t': 'Upload Moodle', 's': 'Agendas, avisos, temarios, horarios de exámenes', 'i': 'ti-cloud-upload', 'c': '#f98012', 'url': 'moodle_upload:index'},   # <--- hecho por claude code (15-oct-2026; renombrado 28-oct-2026)
        {'t': 'Directorio', 's': 'Teléfonos de alumnos', 'i': 'ti-address-book', 'c': '#2fb344', 'url': 'directorio_telefonos'},
        # <--- hecho por claude code: Enfermería, Notas Mitad de Parcial y Ruteo pasaron a grupos propios (columna 2)
        # <--- hecho por claude code: Tutorías y Período Escolar salen del dashboard coordinador y pasan a apps propias
        # <--- hecho por claude code: Período Escolar abre la pestaña de configuración de parciales (?app=periodo)
        {'t': 'Período Escolar', 's': 'Parciales de todo el sistema', 'i': 'ti-calendar-stats', 'c': '#2f9e44', 'url': 'periodo_escolar'},   # <--- hecho por claude code (06-nov-2026): pantalla propia del Período Escolar general
     ]},
    # <--- hecho por claude code (06-nov-2026): Tutorías sale de Académico a su propio grupo con Reforzamiento (TC-PRY-0005)
    {'key': 'tutorias_refuerzo', 'titulo': 'Tutorías y Reforzamiento', 'icon': 'ti-school', 'color': '#e8590c',
     'desc': 'Convocatorias a tutoría y a reforzamiento',
     'cards': [
        {'t': 'Panel del módulo', 's': 'Tutorías y reforzamiento', 'i': 'ti-layout-grid', 'c': '#e8590c', 'url': 'tutorias_reforzamiento_hub'},
        {'t': 'Tutorías', 's': 'Convocatorias y cartas', 'i': 'ti-school', 'c': '#e8590c', 'url': 'convocatorias_coordinador'},
        {'t': 'Convocatoria a reforzamiento', 's': 'Recuperación · cartas a padres', 'i': 'ti-file-certificate', 'c': '#7048e8', 'url': 'reforzamiento'},
     ]},
    # <--- hecho por claude code: 3 grupos propios extraídos de Académico (columna 2 del panel)
    {'key': 'notas_mitad_parcial', 'titulo': 'Notas Mitad de Parcial', 'icon': 'ti-file-certificate', 'color': '#206bc4',
     'desc': 'Revisión y asignaciones',
     'cards': [
        {'t': 'Notas Mitad de Parcial', 's': 'Revisión / Asignaciones', 'i': 'ti-file-certificate', 'c': '#206bc4', 'url': 'notas_parcial_index'},
     ]},
    {'key': 'enfermeria', 'titulo': 'Enfermería', 'icon': 'ti-stethoscope', 'color': '#d63939',
     'desc': 'Panel de enfermería',
     'cards': [
        {'t': 'Enfermería', 's': 'Panel de enfermería', 'i': 'ti-stethoscope', 'c': '#d63939', 'url': 'enfermeria:enfermeria_dashboard'},
     ]},
    {'key': 'ruteo', 'titulo': 'Ruteo', 'icon': 'ti-route', 'color': '#4263eb',
     'desc': 'Ruteo de reportes Bilingüe',
     'cards': [
        {'t': 'Ruteo Reportes BL', 's': 'Grupos, coordinadores y alumnado', 'i': 'ti-route', 'c': '#4263eb', 'url': 'routing_bl_config'},
     ]},
    # <--- hecho por claude code: Ingresos de Notas en grupo propio (solo 2 usuarias)
    {'key': 'ingresos_notas', 'titulo': 'Ingresos de Notas', 'icon': 'ti-list-numbers', 'color': '#6366f1',
     'desc': 'Notas, asistencias y hábitos por área',
     'cards': [
        {'t': 'Ingresos de Notas', 's': 'Notas, asistencias y hábitos por área', 'i': 'ti-list-numbers', 'c': '#6366f1', 'url': 'ingresos_notas:panel'},
     ]},
    # <--- hecho por claude code: grupo propio para salidas (baño y, próximamente, permisos)
    {'key': 'salidas', 'titulo': 'Salidas', 'icon': 'ti-door-exit', 'color': '#DC143C',
     'desc': 'Salidas al baño y con permisos',
     'cards': [
        {'t': 'Salidas al baño · Colegio', 's': 'Colegio y Bachillerato', 'i': 'ti-door-exit', 'c': '#0ca678', 'url': 'salidas_bano:index'},
        # <--- hecho por claude code: misma pantalla, participantes de CFP por curso
        {'t': 'Salidas al baño · CFP', 's': 'Centro de Formación Profesional', 'i': 'ti-door-exit', 'c': '#f76707', 'url': 'salidas_bano:index_cfp'},
     ]},
    {'key': 'reloj', 'titulo': 'Reloj', 'icon': 'ti-clock', 'color': '#FF8C00',
     'desc': 'Control de asistencia',
     'cards': [
        {'t': 'Reloj', 's': 'Control de asistencia', 'i': 'ti-clock', 'c': '#f76707', 'url': 'reloj_dashboard'},
     ]},
    # <--- hecho por claude code: Sponsors en su propio grupo (antes iba con Reloj)
    {'key': 'sponsors', 'titulo': 'Sponsors', 'icon': 'ti-heart-handshake', 'color': '#FF00FF',
     'desc': 'Gestión de patrocinadores',
     'cards': [
        {'t': 'Sponsors', 's': 'Gestión de patrocinadores', 'i': 'ti-heart-handshake', 'c': '#d6336c', 'url': 'sponsors:ficha'},
     ]},
    # <--- hecho por claude code: Calculadoras en su propio grupo (antes iba con Reloj)
    {'key': 'calculadoras', 'titulo': 'Calculadoras', 'icon': 'ti-calculator', 'color': '#000080',
     'desc': 'Herramientas de cálculo',
     'cards': [
        {'t': 'Calculadoras', 's': 'Herramientas de cálculo', 'i': 'ti-calculator', 'c': '#1098ad', 'url': 'calculadoras_dashboard'},
     ]},
    {'key': 'cfp', 'titulo': 'CFP', 'icon': 'ti-school', 'color': '#2fb344',
     'desc': 'Centro de Formación Profesional',
     'cards': [
        {'t': 'Contabilidad CFP', 's': 'Talleres y cursos del CFP', 'i': 'ti-calculator', 'c': '#2fb344', 'url': 'cfp:dashboard'},
        {'t': 'Notas CFP', 's': 'Registro de notas por curso', 'i': 'ti-list-numbers', 'c': '#206bc4', 'url': 'cfp:notas_cursos'},
     ]},
    {'key': 'monitoreo', 'titulo': 'Monitoreo', 'icon': 'ti-chart-histogram', 'color': '#C0C0C0',
     'desc': 'Auditoría y actividad del sistema',
     'cards': [
        {'t': 'Auditoría', 's': 'Cambios del sistema', 'i': 'ti-shield-check', 'c': '#206bc4', 'url': 'settings_auditoria'},
        {'t': 'Actividad', 's': 'Logs de actividad', 'i': 'ti-activity', 'c': '#0ca678', 'url': 'settings_actividad'},
        # <--- hecho por claude code (11-dic-2026): equipos donde está instalado el .exe
        {'t': 'Equipos (.exe)', 's': 'PCs con TechCare: estado, actividad y auditoría', 'i': 'ti-devices', 'c': '#d6336c', 'url': 'equipos:lista'},
        # <--- hecho por claude code (11-dic-2026): quién lee de SQL Server
        {'t': 'Lecturas SQL Server', 's': 'Quién lee del Académico y del Reloj · alertas', 'i': 'ti-database-search', 'c': '#1971c2', 'url': 'lecturas_sql:lista'},
     ]},
    {'key': 'permisos', 'titulo': 'Permisos', 'icon': 'ti-shield-lock', 'color': '#EE82EE',
     'desc': 'Accesos, coordinadores y desbloqueo de login',
     'cards': [
        {'t': 'Permisos Reloj', 's': 'Acceso por usuario', 'i': 'ti-clock-cog', 'c': '#f76707', 'url': 'settings_reloj_permisos'},
        {'t': 'Permisos Coordinadores', 's': 'Acceso coordinadores', 'i': 'ti-users-group', 'c': '#7048e8', 'url': 'settings_coord_permisos'},
        {'t': 'Desbloqueo de accesos', 's': 'Cuentas bloqueadas por login', 'i': 'ti-lock-open', 'c': '#2fb344', 'url': 'settings_desbloqueos'},
     ]},
    {'key': 'config', 'titulo': 'Configuración', 'icon': 'ti-settings', 'color': '#32CD32',
     'desc': 'Configuración de correos',
     'cards': [
        {'t': 'Correos', 's': 'Configuración de correos', 'i': 'ti-mail', 'c': '#d63939', 'url': 'settings_correos'},
     ]},
    # <--- hecho por claude code (01-oct-2026): Mantenimiento Mecánico en GRUPO PROPIO (pedido del usuario; antes iba dentro de Soporte y TI y del hub de Servicio Técnico)
    # <--- hecho por claude code (12-oct-2026): vehículos UNIDO aquí (pedido del usuario): un solo sub-dashboard /mantenimiento-mecanico/
    {'key': 'mantenimiento_mecanico', 'titulo': 'Mantenimiento Mecánico', 'icon': 'ti-engine', 'color': '#f76707',
     'desc': 'Combustibles, aceites y mantenimiento de vehículos',
     'cards': [
        {'t': 'Panel del módulo',  's': 'Saldos y estado de la flota',    'i': 'ti-layout-dashboard', 'c': '#f76707', 'url': 'mantenimiento_mecanico:index'},
        {'t': 'Gasolina',          's': 'Compra en galones · entregas',   'i': 'ti-gas-station',    'c': '#f76707', 'url': 'mantenimiento_mecanico:pagina', 'args': {'clave': 'gasolina'}},
        {'t': 'Diésel',            's': 'Tanque · entregas con km',       'i': 'ti-truck',          'c': '#206bc4', 'url': 'mantenimiento_mecanico:pagina', 'args': {'clave': 'diesel'}},
        {'t': 'Aceite 40',         's': 'Barril · entregas',              'i': 'ti-droplet',        'c': '#a16207', 'url': 'mantenimiento_mecanico:pagina', 'args': {'clave': 'aceite-40'}},
        {'t': 'Aceite 50',         's': 'Barril · entregas',              'i': 'ti-droplet',        'c': '#ae3ec9', 'url': 'mantenimiento_mecanico:pagina', 'args': {'clave': 'aceite-50'}},
        {'t': 'Aceite hidráulico', 's': 'Barril · entregas',              'i': 'ti-droplet-half-2', 'c': '#0ca678', 'url': 'mantenimiento_mecanico:pagina', 'args': {'clave': 'aceite-hidraulico'}},
        {'t': 'Coolant',           's': 'Barril · entregas',              'i': 'ti-snowflake',      'c': '#1098ad', 'url': 'mantenimiento_mecanico:pagina', 'args': {'clave': 'coolant'}},   # <--- hecho por claude code (01-oct-2026)
        {'t': 'Flota de vehículos', 's': 'Km, próximo mantenimiento y lo que falta', 'i': 'ti-car', 'c': '#206bc4', 'url': 'vehiculos:flota'},
        {'t': 'Hojas de la flota', 's': 'Tareas para imprimir (PDF)', 'i': 'ti-printer', 'c': '#475569', 'url': 'vehiculos:hojas'},
     ]},
    # <--- hecho por claude code: ANA Network Manager (IPAM/red) — superadmin
    {'key': 'red', 'titulo': 'Red (ANA Network Manager)', 'icon': 'ti-network', 'color': '#0ca678',
     'desc': 'IPAM, VLAN, dispositivos y documentación de red',
     'cards': [
        # <--- hecho por claude code: todo el módulo se navega DESDE el Dashboard de Red
        {'t': 'Dashboard de Red', 's': 'VLANs, IPAM, dispositivos, switches, enlaces y auditoría', 'i': 'ti-network', 'c': '#0ca678', 'url': 'red:dashboard'},
     ]},
    {'key': 'construccion', 'titulo': 'Modo Mantenimiento', 'icon': 'ti-tool', 'color': '#FFD700',
     'desc': 'Bloquear el sistema temporalmente',
     'cards': [
        {'t': 'Modo Mantenimiento', 's': 'Bloquear el sistema temporalmente', 'i': 'ti-tool', 'c': '#f59f00', 'url': 'mantenimiento_modo'},
     ]},
]


# <--- hecho por claude code: resuelve los href de cada tarjeta para el panel acordeón
def _reverse_seguro(name, args=None, query=None):
    if not name:
        return ''
    try:
        base = reverse(name, kwargs=args) if args else reverse(name)
        return base + ('?' + query if query else '')  # <--- hecho por claude code: soporte de query (?app=…)
    except Exception:
        return ''


def _grupos_super_con_hrefs():
    # <--- hecho por claude code (10-sep-2026): las tarjetas de programas ocultos llevan 'oculto'
    # (el superusuario las sigue viendo, con etiqueta, para poder revisarlas).
    from constance import config as _cfg
    from core.programas import programa_de_ruta, ocultos
    _oc = ocultos(_cfg)
    def _card(c):
        href = _reverse_seguro(c.get('url'), c.get('args'), c.get('query'))
        prog = programa_de_ruta(href) if href else None
        return {**c, 'href': href, 'oculto': bool(prog and prog['key'] in _oc)}
    # <--- hecho por claude code (09-nov-2026): fuera las tarjetas de programas que el CANAL (Web/.exe/APK) no tiene
    from core.canales import OCULTOS_ACTUAL
    _oc_canal = OCULTOS_ACTUAL.get()
    def _visible(c):
        prog = programa_de_ruta(c['href']) if c.get('href') else None
        return not (prog and prog['key'] in _oc_canal)
    out = []
    for g in GRUPOS_SUPER:
        cards = [c for c in (_card(c) for c in g['cards']) if _visible(c)]
        if cards:
            out.append({**g, 'cards': cards})
    return out


# <--- hecho por claude code: estos módulos quedan SOLO en el sidebar (no en el Panel Principal)
_PANEL_KEYS_SOLO_SIDEBAR = {'calculadoras', 'monitoreo', 'permisos', 'config', 'construccion'}


def _grupos_super_panel():
    """Grupos que se muestran en el Panel Principal (operativos; los administrativos van al sidebar)."""
    return [g for g in _grupos_super_con_hrefs() if g['key'] not in _PANEL_KEYS_SOLO_SIDEBAR]


# <--- hecho por claude code: distribución del Panel Principal en 2 columnas
_PANEL_COL1 = ['soporte', 'inventario_general', 'prestamo_equipo', 'desarrollo', 'reloj', 'sponsors', 'mantenimiento_mecanico', 'red']   # <--- hecho por claude code (22-oct-2026): 2 grupos nuevos
_PANEL_COL2 = ['academico', 'tutorias_refuerzo', 'notas_mitad_parcial', 'enfermeria', 'ruteo', 'ingresos_notas', 'salidas', 'cfp']


def _grupos_super_panel_columnas():
    """Devuelve (columna1, columna2) del Panel Principal según la distribución fijada."""
    by_key = {g['key']: g for g in _grupos_super_con_hrefs()}
    col1 = [by_key[k] for k in _PANEL_COL1 if k in by_key]
    col2 = [by_key[k] for k in _PANEL_COL2 if k in by_key]
    return col1, col2


# <--- hecho por claude code (30-sep-2026): categoría de cada grupo para las pestañas del panel Horizon
_PANEL_CAT = {
    'soporte': 'soporte', 'desarrollo': 'soporte', 'red': 'soporte',
    'inventario_general': 'soporte', 'prestamo_equipo': 'soporte',   # <--- hecho por claude code (22-oct-2026)
    'academico': 'academico', 'tutorias_refuerzo': 'academico', 'notas_mitad_parcial': 'notas', 'enfermeria': 'academico',
    'ruteo': 'academico', 'ingresos_notas': 'notas', 'salidas': 'academico',   # <--- hecho por claude code (02-nov-2026): categoría propia "Notas"
    'reloj': 'admin', 'sponsors': 'admin',
    'cfp': 'cfp',   # <--- hecho por claude code (02-nov-2026): CFP como categoría propia (pedido del usuario)
    'mantenimiento_mecanico': 'mantenimiento',   # <--- hecho por claude code (30-oct-2026): categoría propia "Mantenimiento"
}


def _grupos_super_panel_cat():
    """Grupos del Panel Principal en el orden de las columnas antiguas, con su categoría."""
    orden = _PANEL_COL1 + _PANEL_COL2
    by_key = {g['key']: g for g in _grupos_super_con_hrefs()}
    grupos = [{**by_key[k], 'cat': _PANEL_CAT.get(k, 'admin')} for k in orden if k in by_key]
    for g in grupos:
        if g['key'] == 'mantenimiento_mecanico':
            g['cards'] = _cards_con_saldo_mecanico(g['cards'])
    return grupos


def _cards_con_saldo_mecanico(cards):
    """<--- hecho por claude code (01-oct-2026): en las tarjetas de Mantenimiento Mecánico el subtítulo
    es el saldo actual de cada insumo y se marca `bajo` (badge rojo). Nunca rompe el panel."""
    try:
        from mantenimiento_mecanico.models import Insumo
        from mantenimiento_mecanico import services as _mms
        por_clave = {i.clave: i for i in Insumo.objects.filter(activo=True)}
        out = []
        for c in cards:
            ins = por_clave.get((c.get('args') or {}).get('clave'))
            if ins:
                r = _mms.resumen(ins)
                extra = (f" · {r['pct']} % del tanque" if r['pct'] is not None
                         else (f" · ≈ {r['barriles']} barriles" if r['barriles'] is not None else ''))
                c = {**c, 's': f"Saldo {r['saldo']:.1f} gal{extra}", 'bajo': r['bajo']}
            out.append(c)
        return out
    except Exception:
        return cards


def _saludo_hora():
    h = datetime.datetime.now().hour
    return 'Buenos días' if h < 12 else ('Buenas tardes' if h < 18 else 'Buenas noches')


def _fecha_larga_es():
    dias = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
    meses = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio',
             'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
    d = datetime.date.today()
    return f'{dias[d.weekday()]} {d.day} de {meses[d.month - 1]} de {d.year}'


def _datos_actividad_panel():
    """Datos reales de accesos (RegistroAcceso) para las gráficas del Panel Principal."""
    import json
    from django.db.models import Count
    from django.db.models.functions import TruncDate

    today   = datetime.date.today()
    hace_14 = today - datetime.timedelta(days=13)

    # Accesos por día — últimos 14 días
    por_dia = (
        RegistroAcceso.objects.reales()
        .filter(fecha_hora__date__gte=hace_14)
        .annotate(dia=TruncDate('fecha_hora'))
        .values('dia').annotate(total=Count('id')).order_by('dia')
    )
    dmap = {i['dia']: i['total'] for i in por_dia}
    acc_labels, acc_data = [], []
    for i in range(14):
        d = hace_14 + datetime.timedelta(days=i)
        acc_labels.append(d.strftime('%d/%m'))
        acc_data.append(dmap.get(d, 0))

    # Top 8 usuarios más activos — últimos 30 días
    hace_30 = today - datetime.timedelta(days=29)
    top = list(
        RegistroAcceso.objects.reales()
        .filter(fecha_hora__date__gte=hace_30)
        .values('username').annotate(total=Count('id')).order_by('-total')[:8]
    )

    return {
        'acc_labels_json': json.dumps(acc_labels),
        'acc_data_json':   json.dumps(acc_data),
        'top_labels_json': json.dumps([(t['username'] or '—') for t in top]),
        'top_data_json':   json.dumps([t['total'] for t in top]),
        'accesos_hoy':     RegistroAcceso.objects.reales().filter(fecha_hora__date=today).count(),
        'accesos_14d':     sum(acc_data),
    }


@login_required
def panel_grupo(request, grupo):
    """Vista de un grupo del panel del superusuario (estilo Panel General)."""
    if not request.user.is_superuser:
        return redirect('menu')
    g = next((x for x in GRUPOS_SUPER if x['key'] == grupo), None)
    if not g:
        from django.http import Http404
        raise Http404('Grupo no encontrado')

    def _u(name, args=None, query=None):
        if not name:
            return ''
        try:
            base = reverse(name, kwargs=args) if args else reverse(name)
            return base + ('?' + query if query else '')  # <--- hecho por claude code: soporte de query
        except Exception:
            return ''
    cards = [{**c, 'href': _u(c.get('url'), c.get('args'), c.get('query'))} for c in g['cards']]
    return render(request, 'accounts/panel_grupo.html', {
        'titulo': g['titulo'], 'icon': g['icon'], 'desc': g.get('desc', ''),
        'cards': cards, 'wip': g.get('wip', False),
    })


# ── Modo Mantenimiento (página propia, grupo "En construcción") ──────────────
@login_required
def mantenimiento_modo(request):
    if not request.user.is_superuser:
        return redirect('menu')
    todos_usuarios = User.objects.filter(is_active=True).exclude(email='').order_by('first_name', 'last_name')
    # <--- hecho por claude code: módulos bloqueables (normal | lectura | bloqueado)
    from constance import config as _cfg
    from core.maintenance_modules import modulos_para_ui, usuarios_para_lista, ESTADO_LABELS
    return render(request, 'accounts/mantenimiento_modo.html', {
        'mant_usuarios': usuarios_para_lista(todos_usuarios),   # <--- hecho por claude code (01-dic-2026): sin las cuentas exentas
        'mant_modulos': modulos_para_ui(_cfg),
        'mant_estados': ESTADO_LABELS,
    })


# ── Desbloqueo de accesos (cuentas bloqueadas por intentos de login) ─────────
@login_required
def settings_desbloqueos(request):
    if not request.user.is_superuser:
        return redirect('menu')
    perfiles = (PerfilUsuario.objects
                .filter(login_bloqueado=True).select_related('usuario')
                .order_by('-login_bloqueado_en'))
    bloqueados = [{
        'user_id': p.usuario_id,
        'nombre':  p.usuario.get_full_name() or p.usuario.username,
        'email':   p.usuario.email or p.usuario.username,
        'fecha':   p.login_bloqueado_en,
    } for p in perfiles]
    return render(request, 'accounts/settings_desbloqueos.html', {
        'active_tab': 'desbloqueos',
        'bloqueados': bloqueados,
        'can_manage_users': request.user.is_superuser,
        'can_see_activity': request.user.is_superuser,
    })


@login_required
def desbloquear_usuario(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    try:
        p = PerfilUsuario.objects.select_related('usuario').get(usuario_id=request.POST.get('user_id'))
    except PerfilUsuario.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'No encontrado'}, status=404)
    p.login_bloqueado = False
    p.login_bloqueado_en = None
    p.save(update_fields=['login_bloqueado', 'login_bloqueado_en'])
    _reset_login_fails(_login_key(p.usuario.username))   # limpia contadores de cache
    return JsonResponse({'ok': True})


@login_required
def panel_general(request):
    """Dashboard general para staff multi-rol: todos los botones en un solo lugar,
    visibles según el grupo. El toggle Bilingüe/Colegio solo aparece para quien
    es maestro en ambas áreas (maestros_bilingue Y maestros_colegio)."""
    from .panel_roles import maestro_dos_areas, _g, _GRUPOS_COORD_BL, _GRUPOS_COORD_COL
    user = request.user
    ctx = {
        'show_tickets':     user.is_superuser or _g(user, 'administracion') or user.has_perm('tickets.view_ticket'),
        'show_coord_bl':    _g(user, *_GRUPOS_COORD_BL),
        'show_coord_col':   _g(user, *_GRUPOS_COORD_COL),
        'show_maestro_bl':  _g(user, 'maestros_bilingue'),
        'show_maestro_col': _g(user, 'maestros_colegio'),
        'show_enfermeria':  _g(user, *_GRUPOS_COORD_BL),
        # <--- hecho por claude code (28-oct-2026): Upload Moodle también como tarjeta del panel (druiz/cvarela/superuser)
        'show_moodle_upload': __import__('moodle_upload.services', fromlist=['puede_ver_pantalla']).puede_ver_pantalla(user),
        'show_reloj':       user.is_superuser or _g(user, 'reloj'),
        # <--- hecho por claude code (12-oct-2026): Control y Servicio Técnico también en el Panel (estaba solo en el sidebar)
        'show_servicio':    user.is_superuser or _g(user, 'inventario', 'mantenimiento') or user.has_perm('inventario.view_item') or user.has_perm('mantenimiento.view_maintenancerecord'),
        'show_datashow':    user.is_superuser or _g(user, 'datashow'),   # <--- hecho por claude code (03-nov-2026): solo el grupo "datashow"
        # <--- hecho por claude code (12-oct-2026): CFP y Gestión de Desarrollo también como tarjeta (estaban solo en el sidebar)
        'show_cfp':         user.is_superuser or _g(user, 'director_cfp', 'instructores', 'contabilidad_cfp'),
        'solo_conta_cfp':   _g(user, 'contabilidad_cfp') and not _g(user, 'director_cfp', 'instructores'),
        'show_desarrollo':  user.is_superuser or _g(user, 'desarrollo_admin', 'desarrollo_dev', 'desarrollo_solicitante'),
        'show_calc_tiempo': _g(user, 'calculadoras_tiempo'),   # <--- hecho por claude code (30-sep-2026): calculadoras de tiempo
        'show_mant_mecanico': user.is_superuser or _g(user, 'mantenimiento_mecanico', 'mantenimiento_mecanico_lectura', 'vehiculos_registro', 'vehiculos_kilometraje', 'vehiculos_auditoria'),   # <--- hecho por claude code (12-oct-2026): combustibles ∪ vehículos
        'show_vehiculos':     user.is_superuser or _g(user, 'vehiculos_registro', 'vehiculos_kilometraje', 'vehiculos_auditoria'),   # <--- hecho por claude code (12-oct-2026)
        'toggle_area':      maestro_dos_areas(user),
        'welcome_name':     user.get_full_name() or user.username,
        # <--- hecho por claude code: una tarjeta de Notas Mitad de Parcial por cada área
        # en la que da clase (Bilingüe / Colegio). Quien además coordina ve la suya
        # aparte, para poder llenar su propio comentario como docente.
        'notas_ambitos':    [a for a in (
                                {'key': 'bilingue', 'label': 'Bilingüe',
                                 'ok': _g(user, 'maestros_bilingue')},
                                {'key': 'colegio',  'label': 'Colegio',
                                 'ok': _g(user, 'maestros_colegio')},
                             ) if a['ok']],
    }
    # <--- hecho por claude code (03-nov-2026): coord+maestro de DOBLE área (druiz) → su
    # "Panel Principal" es SU vista de coordinación: deja SOLO las tarjetas del Coordinador BL.
    # Tickets, Maestro, Notas y Gestión de Desarrollo se acceden desde la barra superior
    # (en la barra, el grupo de maestro sale combinado como "Maestros COL/BL").
    try:
        _ecm = user.perfil.es_coord_maestro
    except Exception:
        _ecm = False
    solo_coord_bl = bool(_ecm and _g(user, 'maestros_bilingue') and _g(user, 'maestros_colegio')
                         and _g(user, *_GRUPOS_COORD_BL))
    if solo_coord_bl:
        ctx['show_tickets']     = False
        ctx['show_maestro_bl']  = False
        ctx['show_maestro_col'] = False
        ctx['show_desarrollo']  = False
        ctx['toggle_area']      = False
        ctx['notas_ambitos']    = []
    ctx['solo_coord_bl'] = solo_coord_bl
    # <--- hecho por claude code (10-sep-2026): programas ocultos a todos (Configuración → Seguridad)
    from constance import config as _cfg_prog
    from core.programas import ocultos as _prog_ocultos, aplicar_ocultos as _aplicar_ocultos
    _aplicar_ocultos(ctx, _prog_ocultos(_cfg_prog))
    return render(request, 'accounts/dashboard_general.html', ctx)




# =====================================================
# 📧 REENVÍO DE CORREO DE BIENVENIDA (solo superuser)
# =====================================================
@login_required
def usuarios_lista_json(request):
    """Devuelve lista de usuarios activos con email como JSON (solo superuser)."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False}, status=403)
    usuarios = (
        User.objects.filter(is_active=True).exclude(email='')
        .order_by('first_name', 'last_name')
        .values('email', 'first_name', 'last_name', 'username')
    )
    data = [
        {
            'email': u['email'],
            'nombre': f"{u['first_name']} {u['last_name']}".strip() or u['username'],
        }
        for u in usuarios
    ]
    return JsonResponse({'ok': True, 'usuarios': data})


@login_required
@require_POST   # <--- hecho por claude code (seguridad 05-nov-2026): con GET el modo caía en 'todos' y bastaba un enlace/imagen para mandar correo a TODOS (CSRF)
def reenviar_bienvenida(request):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)

    modo = request.POST.get('modo', 'todos')  # 'todos' o 'uno'
    email_destino = request.POST.get('email', '').strip()
    mensaje_extra = request.POST.get('mensaje_extra', '').strip()

    SITE_URL = 'https://servicios.ana-hn.org:437'

    if modo == 'uno':
        usuarios = User.objects.filter(email=email_destino, is_active=True)
    else:
        usuarios = User.objects.filter(is_active=True).exclude(email='')

    enviados = 0
    errores = []
    anio = datetime.datetime.now().year
    for u in usuarios:
        if not u.email:
            continue
        nombre = u.get_full_name() or u.username
        texto_plano = (
            f'Hola {nombre},\n\n'
            f'Este es un recordatorio de tu acceso al Sistema TechCare.\n\n'
            f'Usuario : {u.email}\n\n'
            + (f'{mensaje_extra}\n\n' if mensaje_extra else '')
            + f'Accede en: {SITE_URL}'
        )
        bloque_mensaje_extra = ""
        if mensaje_extra:
            import html as _html_esc   # <--- hecho por claude code (seguridad 05-nov-2026): el texto libre va escapado en el HTML del correo
            lineas_html = "".join(
                f'<span style="font-size:14px;color:#1a1a2e;">{_html_esc.escape(linea)}</span><br>'
                for linea in mensaje_extra.splitlines()
            )
            bloque_mensaje_extra = f"""
          <table width="100%" cellpadding="0" cellspacing="0"
                 style="background:#fff8e1;border-left:4px solid #f59f00;border-radius:4px;padding:16px 20px;margin-bottom:24px;">
            <tr><td>
              <span style="font-size:12px;color:#f59f00;text-transform:uppercase;letter-spacing:.5px;font-weight:700;">
                Mensaje del administrador
              </span><br><br>
              {lineas_html}
            </td></tr>
          </table>"""
        html_recordatorio = f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f0f4f8;font-family:Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f4f8;padding:32px 0;">
  <tr><td align="center">
    <table width="560" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:12px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,.10);">
      <tr>
        <td style="background:linear-gradient(135deg,#1864ab,#228be6);padding:32px 40px;text-align:center;">
          <p style="margin:0;font-size:26px;font-weight:700;color:#fff;letter-spacing:-.5px;">TechCare</p>
          <p style="margin:6px 0 0;font-size:13px;color:rgba(255,255,255,.75);">Asociación Nuevo Amanecer</p>
        </td>
      </tr>
      <tr>
        <td style="padding:36px 40px 24px;">
          <p style="margin:0 0 8px;font-size:20px;font-weight:700;color:#1a1a2e;">Hola, {nombre}</p>
          <p style="margin:0 0 24px;font-size:14px;color:#6c757d;">Este es un recordatorio de tu acceso al Sistema TechCare.</p>
          <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8f9fa;border-radius:8px;padding:20px;margin-bottom:24px;">
            <tr>
              <td style="padding:6px 0;">
                <span style="font-size:12px;color:#6c757d;text-transform:uppercase;letter-spacing:.5px;">Usuario</span><br>
                <span style="font-size:15px;font-weight:600;color:#1a1a2e;">{u.email}</span>
              </td>
            </tr>
          </table>
          {bloque_mensaje_extra}
          <p style="margin:0 0 20px;font-size:13px;color:#6c757d;">
            Si no recuerdas tu contraseña, usa el enlace <strong>"¿Olvidaste tu contraseña?"</strong> en la página de inicio de sesión o contacta al administrador.
          </p>
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr><td align="center">
              <a href="{SITE_URL}"
                 style="display:inline-block;background:#228be6;color:#fff;text-decoration:none;padding:13px 36px;border-radius:8px;font-size:15px;font-weight:600;">
                Acceder al sistema
              </a>
            </td></tr>
          </table>
        </td>
      </tr>
      <tr>
        <td style="background:#f8f9fa;padding:16px 40px;border-top:1px solid #e9ecef;text-align:center;">
          <p style="margin:0;font-size:12px;color:#adb5bd;">
            © {anio} Soporte Técnico – Asociación Nuevo Amanecer
          </p>
        </td>
      </tr>
    </table>
  </td></tr>
</table>
</body></html>"""
        try:
            msg = EmailMultiAlternatives(
                'Recordatorio de acceso – Sistema TechCare',
                texto_plano,
                settings.DEFAULT_FROM_EMAIL,
                [u.email],
            )
            msg.attach_alternative(html_recordatorio, "text/html")
            msg.send(fail_silently=False)
            enviados += 1
        except Exception:
            errores.append(u.email)

    return JsonResponse({'ok': True, 'enviados': enviados, 'errores': errores})


# =====================================================
# 🔔 NOTIFICACIONES AVANZADAS PARA EL MENÚ
# =====================================================
@login_required
def notify_tickets(request):
    """
    Devuelve tickets pendientes para la campana del menú.
    Se conecta con ticket_notify.js
    """
    abiertos = Ticket.objects.filter(status="pendiente").count()
    recientes = Ticket.objects.filter(status="pendiente").order_by('-id')[:5]

    return JsonResponse({
        "total": abiertos,
        "tickets": [
            {
                "id": t.id,
                "ticket_id": t.ticket_id,
                "name": t.name,
                "fecha": t.created_at.strftime("%d/%m/%Y %H:%M") if t.created_at else ""
            }
            for t in recientes
        ]
    })


# =====================================================
# 🔚 LOGOUT GENERAL
# =====================================================
def logout_view(request):
    inactive = request.GET.get('inactive')
    logout(request)
    messages.info(request, 'Sesión cerrada por inactividad.' if inactive else 'Sesión cerrada correctamente.')
    return redirect('login')


# =====================================================
# 🔚 LOGOUT PARA MAESTROS
# =====================================================
def maestro_logout(request):
    inactive = request.GET.get('inactive')
    logout(request)
    messages.info(request, 'Sesión cerrada por inactividad.' if inactive else 'Sesión cerrada correctamente.')
    return redirect('login')


# =====================================================
# ⚙ ACCOUNT SETTINGS — helpers
# =====================================================
def _settings_ctx(request, tab):
    perfil = getattr(request.user, 'perfil', None)
    can_manage = (
        request.user.is_superuser or
        (request.user.is_staff and perfil is not None and perfil.puede_ver_usuarios)
    )
    return {
        'active_tab':       tab,
        'can_manage_users': can_manage,
        'can_see_activity': request.user.is_superuser,
    }


# <--- hecho por claude code (seguridad 05-nov-2026): avatar solo imagen real re-codificada a PNG con nombre propio (antes un .html/.svg servido desde /media/ era XSS almacenado)
_AVATAR_MAX_BYTES = 2 * 1024 * 1024        # lo que ya promete la pantalla: "Máximo 2 MB"
_AVATAR_MAX_PIXELES = 25_000_000           # evita bombas de descompresión (25 MP)


def _avatar_seguro(archivo, uid):
    """(ContentFile, None) con la imagen re-codificada a PNG, o (None, 'mensaje') si no es una imagen válida."""
    import io
    import secrets
    from django.core.files.base import ContentFile
    from PIL import Image
    if not archivo or getattr(archivo, 'size', 0) <= 0:
        return None, 'No se recibió ninguna imagen.'
    if archivo.size > _AVATAR_MAX_BYTES:
        return None, 'La imagen supera los 2 MB.'
    try:
        archivo.seek(0)
        img = Image.open(archivo)
        img.verify()
        archivo.seek(0)
        img = Image.open(archivo)
        if img.format not in ('JPEG', 'PNG', 'GIF', 'WEBP'):
            return None, 'Formato no permitido. Usa JPG, PNG o GIF.'
        if img.size[0] * img.size[1] > _AVATAR_MAX_PIXELES:
            return None, 'La imagen es demasiado grande.'
        img.load()
        img.thumbnail((512, 512))
        img = img.convert('RGBA' if ('A' in img.getbands() or 'transparency' in img.info) else 'RGB')
        buf = io.BytesIO()
        img.save(buf, format='PNG', optimize=True)
    except Exception:
        return None, 'El archivo no es una imagen válida (JPG, PNG o GIF).'
    return ContentFile(buf.getvalue(), name=f'u{uid}_{secrets.token_hex(6)}.png'), None


def _errores_clave(password, user=None):
    """<--- hecho por claude code (seguridad 05-nov-2026): mensajes de AUTH_PASSWORD_VALIDATORS (lista vacía = contraseña aceptable)."""
    try:
        validate_password(password, user=user)
        return []
    except ValidationError as e:
        return list(e.messages)


# ── 1. Mi Perfil ──────────────────────────────────────────────
@login_required
def settings_perfil(request):
    user = request.user
    perfil, _ = PerfilUsuario.objects.get_or_create(usuario=user)

    if request.method == 'POST':
        action = request.POST.get('action', 'perfil')

        if action == 'perfil':
            # <--- hecho por claude code (seguridad 05-nov-2026): el formulario del avatar manda action=perfil SIN nombre/apellido y los dejaba vacíos
            if 'first_name' in request.POST:
                user.first_name = request.POST.get('first_name', '').strip()
            if 'last_name' in request.POST:
                user.last_name  = request.POST.get('last_name', '').strip()
            email = request.POST.get('email', '').strip()
            if email and email != user.email:
                # <--- hecho por claude code (seguridad 05-nov-2026): el correo es la identidad de acceso y la llave de permisos por correo (coordinadores, agendas, notas, mantenimiento): solo lo cambia el superusuario
                if not user.is_superuser:
                    messages.error(request, 'El correo solo lo puede cambiar el administrador del sistema.')
                    return redirect('settings_perfil')
                from django.db.models import Q
                if User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exclude(pk=user.pk).exists():   # <--- hecho por claude code (seguridad 05-nov-2026): tampoco el usuario de otra cuenta (el login por correo resolvería a esa)
                    messages.error(request, 'Ese correo ya está en uso por otro usuario.')
                    return redirect('settings_perfil')
                user.email = email
            nuevo_avatar = None
            if 'avatar' in request.FILES:
                nuevo_avatar, err_avatar = _avatar_seguro(request.FILES['avatar'], user.pk)
                if err_avatar:
                    messages.error(request, err_avatar)
                    return redirect('settings_perfil')
            user.save()
            if nuevo_avatar is not None:
                if perfil.avatar:
                    perfil.avatar.delete(save=False)
                perfil.avatar = nuevo_avatar
                perfil.save()
            messages.success(request, 'Perfil actualizado correctamente.')

        elif action == 'delete_avatar':
            if perfil.avatar:
                perfil.avatar.delete(save=False)
                perfil.avatar = None
                perfil.save()
            messages.success(request, 'Avatar eliminado.')

        elif action == 'password':
            old_pw  = request.POST.get('old_password', '')
            new_pw  = request.POST.get('new_password', '')
            confirm = request.POST.get('confirm_password', '')
            errores_pw = _errores_clave(new_pw, user) if new_pw == confirm else []   # <--- hecho por claude code (seguridad 05-nov-2026): AUTH_PASSWORD_VALIDATORS (antes solo largo >= 8)
            if not user.check_password(old_pw):
                messages.error(request, 'Contraseña actual incorrecta.')
            elif new_pw != confirm:
                messages.error(request, 'Las contraseñas nuevas no coinciden.')
            elif errores_pw:
                for m in errores_pw:
                    messages.error(request, m)
            else:
                from django.contrib.auth import update_session_auth_hash
                user.set_password(new_pw)
                user.save()
                update_session_auth_hash(request, user)
                messages.success(request, 'Contraseña actualizada correctamente.')

        return redirect('settings_perfil')

    ctx = _settings_ctx(request, 'perfil')
    ctx['perfil'] = perfil
    return render(request, 'accounts/settings_perfil.html', ctx)


# ── 2. Mis Notificaciones ─────────────────────────────────────
@login_required
def settings_notificaciones(request):
    from core.models import Notificacion
    notificaciones = Notificacion.objects.filter(
        destinatario=request.user
    ).order_by('-fecha')

    ctx = _settings_ctx(request, 'notificaciones')
    ctx['notificaciones'] = notificaciones
    return render(request, 'accounts/settings_notificaciones.html', ctx)


# ── 3. Usuarios (staff) ───────────────────────────────────────
def _can_manage(user):
    perfil = getattr(user, 'perfil', None)
    return user.is_superuser or (user.is_staff and perfil is not None and perfil.puede_ver_usuarios)


# <--- hecho por claude code (seguridad 05-nov-2026): el GESTOR DELEGADO (staff con puede_ver_usuarios) solo pone/quita estos grupos; claves ajenas, correo, staff, activo, eliminar y el CRUD de grupos son del superusuario
_GRUPOS_DELEGABLES = frozenset({
    'maestros_bilingue', 'maestros_colegio',
    'maestros_notas_parcial_bl', 'maestros_notas_parcial_col',
    'instructores', 'instructores_cfp',
})


def _ids_validos(valores):
    """Solo ids numéricos (un valor raro en el POST ya no revienta la consulta)."""
    return [int(v) for v in valores if str(v).strip().isdigit()]


def _grupos_asignables(user):
    """Grupos que este usuario puede poner o quitar a otros."""
    qs = Group.objects.all()
    return qs if user.is_superuser else qs.filter(name__in=_GRUPOS_DELEGABLES)


def _puede_editar_cuenta(actor, objetivo):
    """El superusuario edita todas; el gestor delegado solo cuentas comunes (ni staff ni superusuario) y nunca la suya."""
    if actor.is_superuser:
        return True
    return (_can_manage(actor) and objetivo.pk != actor.pk
            and not objetivo.is_superuser and not objetivo.is_staff)


def _aplicar_grupos(actor, objetivo, ids_pedidos, reemplazar=True):
    """Asigna grupos respetando lo que el actor puede tocar: los grupos que no son suyos se conservan tal cual."""
    permitidos = _grupos_asignables(actor)
    pedidos = set(permitidos.filter(pk__in=_ids_validos(ids_pedidos)).values_list('pk', flat=True))
    if actor.is_superuser:
        if reemplazar:
            objetivo.groups.set(pedidos)
        else:
            objetivo.groups.add(*pedidos)
        return
    ids_permitidos = set(permitidos.values_list('pk', flat=True))
    actuales = set(objetivo.groups.values_list('pk', flat=True))
    objetivo.groups.set(((actuales - ids_permitidos) | pedidos) if reemplazar else (actuales | pedidos))


@login_required   # <--- hecho por claude code (seguridad 05-nov-2026): faltaba (el anónimo rebotaba por otra vía)
def settings_usuarios(request):
    if not _can_manage(request.user):
        messages.error(request, 'No tienes permisos para acceder a esta sección.')
        return redirect('settings_perfil')

    from django.db.models import Q, Subquery, OuterRef

    q            = request.GET.get('q', '').strip()
    grupo_filtro = request.GET.get('grupo', '').strip()

    def _qs(base):
        return base.prefetch_related('groups').order_by('first_name', 'last_name', 'username')

    def _filter(qs):
        if q:
            qs = qs.filter(
                Q(username__icontains=q) | Q(first_name__icontains=q) |
                Q(last_name__icontains=q) | Q(email__icontains=q)
            )
        return qs

    superusers  = _filter(_qs(User.objects.filter(is_superuser=True)))

    reg_base = User.objects.filter(is_staff=False, is_superuser=False)
    if grupo_filtro:
        reg_base = reg_base.filter(groups__name=grupo_filtro)
    reg_users = _filter(_qs(reg_base))

    staff_base = User.objects.filter(is_staff=True, is_superuser=False)
    if grupo_filtro:
        staff_base = staff_base.filter(groups__name=grupo_filtro)
    staff_users = _filter(
        _qs(staff_base).annotate(
            puede_ver=Subquery(
                PerfilUsuario.objects.filter(usuario_id=OuterRef('pk')).values('puede_ver_usuarios')[:1]
            )
        )
    )

    todos_grupos = Group.objects.all().order_by('name')

    ctx = _settings_ctx(request, 'usuarios')
    ctx.update({
        'superusers':    superusers,
        'staff_users':   staff_users,
        'reg_users':     reg_users,
        'q':             q,
        'grupo_filtro':  grupo_filtro,
        'todos_grupos':  todos_grupos,
        'grupos_asignables': _grupos_asignables(request.user).order_by('name'),   # <--- hecho por claude code (seguridad 05-nov-2026): el modal "Asignar grupos" ofrece solo lo que el servidor acepta
    })
    return render(request, 'accounts/settings_usuarios.html', ctx)


def _enviar_credenciales_correo(destinatario, nombre_completo, usuario_login, password):
    """<--- hecho por claude code: correo de bienvenida con credenciales. Devuelve (ok, error)."""
    texto_plano = (
        f'Hola {nombre_completo},\n\n'
        f'Se ha creado una cuenta para ti en el Sistema TechCare.\n\n'
        f'Usuario    : {usuario_login}\n'
        f'Contraseña : {password}\n\n'
        f'Accede al sistema en:\n'
        f'https://servicios.ana-hn.org:437\n\n'
        f'Por seguridad, cambia tu contraseña en el primer inicio de sesión.'
    )
    html_bienvenida = f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f0f4f8;font-family:Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f0f4f8;padding:32px 0;">
  <tr><td align="center">
    <table width="560" cellpadding="0" cellspacing="0" style="background:#ffffff;border-radius:12px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,0.10);">
      <tr>
        <td style="background:linear-gradient(135deg,#1864ab,#228be6);padding:32px 40px;text-align:center;">
          <p style="margin:0;font-size:26px;font-weight:700;color:#ffffff;letter-spacing:-0.5px;">TechCare</p>
          <p style="margin:6px 0 0;font-size:13px;color:rgba(255,255,255,0.75);">Asociación Nuevo Amanecer</p>
        </td>
      </tr>
      <tr>
        <td style="padding:36px 40px 24px;">
          <p style="margin:0 0 8px;font-size:20px;font-weight:700;color:#1a1a2e;">¡Bienvenido/a, {nombre_completo}!</p>
          <p style="margin:0 0 24px;font-size:14px;color:#6c757d;">Tu cuenta en el Sistema TechCare ha sido creada exitosamente.</p>
          <table width="100%" cellpadding="0" cellspacing="0" style="background:#f8f9fa;border-radius:8px;padding:20px;margin-bottom:24px;">
            <tr>
              <td style="padding:6px 0;">
                <span style="font-size:12px;color:#6c757d;text-transform:uppercase;letter-spacing:0.5px;">Usuario</span><br>
                <span style="font-size:15px;font-weight:600;color:#1a1a2e;">{usuario_login}</span>
              </td>
            </tr>
            <tr><td style="border-top:1px solid #e9ecef;padding-top:12px;margin-top:12px;">
              <span style="font-size:12px;color:#6c757d;text-transform:uppercase;letter-spacing:0.5px;">Contraseña</span><br>
              <span style="font-size:15px;font-weight:600;color:#1a1a2e;font-family:monospace;">{password}</span>
            </td></tr>
          </table>
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr><td align="center">
              <a href="https://servicios.ana-hn.org:437"
                 style="display:inline-block;background:#228be6;color:#ffffff;text-decoration:none;padding:13px 36px;border-radius:8px;font-size:15px;font-weight:600;">
                Acceder al sistema
              </a>
            </td></tr>
          </table>
        </td>
      </tr>
      <tr>
        <td style="background:#f8f9fa;padding:16px 40px;border-top:1px solid #e9ecef;text-align:center;">
          <p style="margin:0;font-size:12px;color:#adb5bd;">
            Por seguridad, cambia tu contraseña en el primer inicio de sesión.<br>
            © {datetime.datetime.now().year} Soporte Técnico – Asociación Nuevo Amanecer
          </p>
        </td>
      </tr>
    </table>
  </td></tr>
</table>
</body></html>"""
    try:
        msg = EmailMultiAlternatives('Bienvenido al Sistema TechCare', texto_plano,
                                     settings.DEFAULT_FROM_EMAIL, [destinatario])
        msg.attach_alternative(html_bienvenida, "text/html")
        msg.send(fail_silently=False)
        return True, None
    except Exception as e:
        return False, str(e)


# <--- hecho por claude code: descripción legible de cada grupo (para el tooltip del formulario de usuario)
_GRUPO_DESCRIPCIONES = {
    'administracion': 'Panel de Administración: gestión de tickets/solicitudes (ve solo sus tickets).',
    'contabilidad_cfp': 'Contabilidad del CFP (Centro de Formación Profesional).',
    'control baño coord': 'Registro de Salidas al Baño — coordinación.',
    'control baño coord cfp': 'Salidas al Baño — coordinación CFP.',
    'control baños cfp': 'Salidas al Baño — CFP.',
    'control baños col': 'Salidas al Baño — Colegio / Bachillerato.',
    'coord_notas_parcial_bl': 'Coordinación de Notas Mitad de Parcial — Bilingüe (revisión / asignaciones).',
    'coord_notas_parcial_col': 'Coordinación de Notas Mitad de Parcial — Colegio.',
    'coord_progress_bl': 'Coordinación de Progress Reports — Bilingüe.',
    'coord_revision': 'Revisión de reportes (coordinación).',
    'coordinador_bilingue': 'Coordinador de reportes conductuales/académicos — Bilingüe (C1–C4).',
    'coordinador_colegio': 'Coordinador de reportes — Colegio.',
    'desarrollo_admin': 'Gestión de Desarrollo: administra requerimientos y proyectos (acceso total).',
    'desarrollo_dev': 'Gestión de Desarrollo: desarrollador (ve y trabaja los requerimientos).',
    'desarrollo_solicitante': 'Gestión de Desarrollo: crea requerimientos y ve su historial.',
    'director_cfp': 'Director del CFP: define jornada/horas y ve todo el programa.',
    'enfermeria': 'Panel de Enfermería: atenciones médicas y control de medicamentos.',
    'Finanzas': 'Módulo de Finanzas.',
    'ingreso notas': 'Ingreso de Notas al sistema académico (paraguas — ambas áreas).',
    'ingreso notas bilingue': 'Ingreso de Notas — área Bilingüe.',
    'ingreso notas colegio': 'Ingreso de Notas — área Colegio.',
    'instructores': 'Instructores.',
    'instructores_cfp': 'Instructores del CFP (llenan las notas de sus cursos).',
    'inventario': 'Inventario de activos de TI (computadoras, TVs, impresoras, routers, etc.).',
    'maestros_bilingue': 'Maestros — Bilingüe (crean reportes y agendas).',
    'maestros_colegio': 'Maestros — Colegio.',
    'maestros_notas_parcial_bl': 'Maestros de Notas Mitad de Parcial — Bilingüe.',
    'maestros_notas_parcial_col': 'Maestros de Notas Mitad de Parcial — Colegio.',
    'reloj': 'Control de asistencia (reloj): marcas, permisos y reportes.',
    'monitoreo': 'Monitoreo: acceso a la Auditoría y Actividad del sistema (solo lectura).',
}

def _grupos_con_desc(qs=None):
    """Grupos ordenados, cada uno con su .descripcion (para los checkboxes + tooltip)."""
    grupos = list((qs if qs is not None else Group.objects.all()).order_by('name'))   # <--- hecho por claude code (seguridad 05-nov-2026): el gestor delegado solo ve los grupos que puede asignar
    for g in grupos:
        g.descripcion = _GRUPO_DESCRIPCIONES.get(g.name, 'Grupo de acceso del sistema.')
    return grupos


@login_required
def settings_usuario_crear(request):
    if not _can_manage(request.user):
        return redirect('settings_perfil')

    # <--- hecho por claude code: el toggle "Crear usuarios nuevos" también gobierna
    # este flujo (antes solo afectaba a register_maestro). Apagado = nadie crea, ni admin.
    from constance import config
    if not config.REGISTRO_USUARIOS_ACTIVO:
        messages.warning(request, 'La creación de usuarios está desactivada. Actívala en Configuración → Seguridad.')
        return redirect('settings_usuarios')

    es_super = request.user.is_superuser
    grupos = _grupos_con_desc(_grupos_asignables(request.user))   # <--- hecho por claude code (seguridad 05-nov-2026)

    if request.method == 'POST':
        username   = request.POST.get('username', '').strip()
        # <--- hecho por claude code: el login normal arma "{usuario}@ana-hn.org", así que
        # el username SIEMPRE debe llevar el dominio institucional (evita que no puedan entrar).
        if username and '@' not in username:
            username = f'{username}@ana-hn.org'
        first_name = request.POST.get('first_name', '').strip()
        last_name  = request.POST.get('last_name', '').strip()
        email      = request.POST.get('email', '').strip()
        password   = request.POST.get('password', '')
        is_staff   = es_super and request.POST.get('is_staff') == 'on'   # <--- hecho por claude code (seguridad 05-nov-2026): staff solo lo da el superusuario
        is_active  = request.POST.get('is_active', 'on') == 'on'
        group_ids  = request.POST.getlist('groups')
        errores_pw = _errores_clave(password, User(username=username, email=email, first_name=first_name, last_name=last_name)) if password else []   # <--- hecho por claude code (seguridad 05-nov-2026)
        from django.db.models import Q
        from .models import CorreoInstitucional

        if not username or not password:
            messages.error(request, 'El usuario y la contraseña son obligatorios.')
        elif User.objects.filter(username__iexact=username).exists():
            messages.error(request, f'El usuario "{username}" ya existe.')
        # <--- hecho por claude code (seguridad 05-nov-2026): el correo es identidad y llave de permisos: ni duplicado ni cruzado con el usuario de otra cuenta (el login por correo cambiaba de dueño)
        elif User.objects.filter(email__iexact=username).exists():
            messages.error(request, f'"{username}" es el correo de otra cuenta: usa otro nombre de usuario.')
        elif email and User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
            messages.error(request, 'Ese correo ya lo usa otra cuenta.')
        # <--- hecho por claude code (seguridad 05-nov-2026): el gestor delegado solo crea la cuenta de un correo de la lista blanca, con ese mismo correo como usuario (igual que el registro)
        elif not es_super and (not email or username.lower() != email.lower()):
            messages.error(request, 'El usuario debe ser el mismo correo institucional de la persona.')
        elif not es_super and not CorreoInstitucional.objects.filter(correo__iexact=email, activo=True).exists():
            messages.error(request, 'Ese correo no está en la lista de correos institucionales autorizados. '
                                    'Solicita al administrador que lo agregue.')
        elif errores_pw:
            for m in errores_pw:
                messages.error(request, m)
        else:
            u = User.objects.create_user(
                username=username, email=email, password=password,
                first_name=first_name, last_name=last_name,
                is_staff=is_staff, is_active=is_active,
            )
            if group_ids:
                _aplicar_grupos(request.user, u, group_ids)   # <--- hecho por claude code (seguridad 05-nov-2026): el gestor delegado solo asigna los grupos permitidos
            # <--- hecho por claude code: enviar credenciales por correo si se marcó y hay email
            enviar = request.POST.get('enviar_correo') == 'on'
            if enviar and email:
                nombre = f"{first_name} {last_name}".strip() or username
                ok, err = _enviar_credenciales_correo(email, nombre, username, password)
                if ok:
                    messages.success(request, f'Usuario "{username}" creado. Se envió el correo con las credenciales a {email}.')
                else:
                    messages.warning(request, f'Usuario "{username}" creado, pero NO se envió el correo: {err}')
            elif enviar and not email:
                messages.warning(request, f'Usuario "{username}" creado, pero no se envió correo: falta el email.')
            else:
                messages.success(request, f'Usuario "{username}" creado correctamente.')
            return redirect('settings_usuarios')

    ctx = _settings_ctx(request, 'usuarios')
    ctx.update({'grupos': grupos, 'modo': 'crear'})
    return render(request, 'accounts/settings_usuario_form.html', ctx)


@login_required
def settings_usuario_editar(request, pk):
    if not _can_manage(request.user):
        return redirect('settings_perfil')

    u      = get_object_or_404(User, pk=pk)
    es_super = request.user.is_superuser
    # <--- hecho por claude code (seguridad 05-nov-2026): el gestor delegado ya no edita superusuarios, staff ni su propia cuenta (para eso está Mi perfil)
    if not _puede_editar_cuenta(request.user, u):
        messages.error(request, 'Esa cuenta solo la puede editar el superusuario.' if u.pk != request.user.pk
                       else 'Tu propia cuenta se edita desde Mi perfil.')
        return redirect('settings_usuarios')
    grupos = _grupos_con_desc(_grupos_asignables(request.user))

    if request.method == 'POST':
        es_yo  = (u.pk == request.user.pk)
        new_pw = request.POST.get('password', '').strip()
        # <--- hecho por claude code (seguridad 05-nov-2026): la contraseña AJENA solo la cambia el superusuario y pasa por AUTH_PASSWORD_VALIDATORS
        if new_pw and not es_super:
            messages.error(request, 'La contraseña de otro usuario solo la puede cambiar el superusuario.')
            return redirect('settings_usuario_editar', pk=pk)
        if new_pw:
            errores_pw = _errores_clave(new_pw, u)
            if errores_pw:
                for m in errores_pw:
                    messages.error(request, m)
                return redirect('settings_usuario_editar', pk=pk)
        u.first_name = request.POST.get('first_name', '').strip()
        u.last_name  = request.POST.get('last_name', '').strip()
        if es_super:
            # <--- hecho por claude code (seguridad 05-nov-2026): correo, staff, activo y superusuario solo los cambia el superusuario
            email = request.POST.get('email', '').strip()
            if email and email != u.email:
                from django.db.models import Q
                if not User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exclude(pk=pk).exists():   # <--- hecho por claude code (seguridad 05-nov-2026): tampoco el usuario de otra cuenta
                    u.email = email
                else:
                    messages.warning(request, 'Ese correo ya lo usa otra cuenta: se conservó el anterior.')
            # <--- hecho por claude code (seguridad 05-nov-2026): en su propia cuenta el superusuario conserva superusuario/staff/activo (hoy es el único: quitárselo dejaba el sistema sin administrador)
            if not es_yo:
                u.is_staff     = request.POST.get('is_staff') == 'on'
                u.is_active    = request.POST.get('is_active') == 'on'
                u.is_superuser = request.POST.get('is_superuser') == 'on'
            if new_pw:
                u.set_password(new_pw)
        _aplicar_grupos(request.user, u, request.POST.getlist('groups'))
        u.save()
        # Actualizar permiso puede_ver_usuarios (solo superuser puede otorgarlo)
        # <--- hecho por claude code (seguridad 05-nov-2026): solo si el formulario lo manda (este formulario no lo trae y cada guardado lo apagaba; se cambia con el botón de la lista)
        if es_super and 'puede_ver_usuarios' in request.POST:
            perfil_u, _ = PerfilUsuario.objects.get_or_create(usuario=u)
            perfil_u.puede_ver_usuarios = request.POST.get('puede_ver_usuarios') == 'on'
            perfil_u.save()
        messages.success(request, f'Usuario "{u.username}" actualizado.')
        return redirect('settings_usuarios')

    perfil_u, _ = PerfilUsuario.objects.get_or_create(usuario=u)
    ctx = _settings_ctx(request, 'usuarios')
    ctx.update({'edit_user': u, 'grupos': grupos, 'modo': 'editar', 'perfil_edit': perfil_u,
                # <--- hecho por claude code (seguridad 05-nov-2026): grupos del usuario que el gestor delegado no puede tocar (se muestran sin casilla y se conservan)
                'grupos_fijos': [] if es_super else list(u.groups.exclude(name__in=_GRUPOS_DELEGABLES)
                                                         .order_by('name').values_list('name', flat=True))})
    return render(request, 'accounts/settings_usuario_form.html', ctx)


@login_required
def settings_usuario_eliminar(request, pk):
    # <--- hecho por claude code (seguridad 05-nov-2026): borrar cuentas es solo del superusuario y nunca a otro superusuario (el gestor delegado borraba a cualquiera)
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo el superusuario puede eliminar usuarios.'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    u = get_object_or_404(User, pk=pk)
    if u == request.user:
        return JsonResponse({'ok': False, 'error': 'No puedes eliminarte a ti mismo.'})
    if u.is_superuser:
        return JsonResponse({'ok': False, 'error': 'No se puede eliminar a un superusuario: quítale primero ese rol.'}, status=403)
    nombre = u.get_full_name() or u.username
    u.delete()
    return JsonResponse({'ok': True, 'nombre': nombre})


@login_required
def settings_usuario_toggle_perms(request, pk):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo superusuarios pueden cambiar este permiso.'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    u = get_object_or_404(User, pk=pk)
    if not u.is_staff or u.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo aplica a usuarios staff.'})
    perfil, _ = PerfilUsuario.objects.get_or_create(usuario=u)
    perfil.puede_ver_usuarios = not perfil.puede_ver_usuarios
    perfil.save()
    return JsonResponse({'ok': True, 'puede_ver': perfil.puede_ver_usuarios})


# ── 4. Grupos (staff) ─────────────────────────────────────────
@login_required
def settings_grupos(request):
    if not _can_manage(request.user):
        return redirect('settings_perfil')

    grupos = Group.objects.prefetch_related('user_set').order_by('name')
    ctx = _settings_ctx(request, 'grupos')
    ctx['grupos'] = grupos
    return render(request, 'accounts/settings_grupos.html', ctx)


# <--- hecho por claude code (seguridad 05-nov-2026): crear/renombrar/borrar grupos es solo del superusuario
def _solo_super_grupos(request):
    """Los roles del sistema son grupos POR NOMBRE: renombrar o borrar uno (y recrearlo con ese nombre) era escalar privilegios."""
    if request.user.is_superuser:
        return None
    if _can_manage(request.user):
        messages.error(request, 'Solo el superusuario puede crear, renombrar o eliminar grupos.')
        return redirect('settings_grupos')
    return redirect('settings_perfil')


@login_required
def settings_grupo_crear(request):
    corte = _solo_super_grupos(request)
    if corte is not None:
        return corte

    if request.method == 'POST':
        nombre = request.POST.get('name', '').strip()
        if not nombre:
            messages.error(request, 'El nombre del grupo es obligatorio.')
        elif Group.objects.filter(name=nombre).exists():
            messages.error(request, f'El grupo "{nombre}" ya existe.')
        else:
            Group.objects.create(name=nombre)
            messages.success(request, f'Grupo "{nombre}" creado correctamente.')
            return redirect('settings_grupos')

    ctx = _settings_ctx(request, 'grupos')
    ctx['modo'] = 'crear'
    return render(request, 'accounts/settings_grupo_form.html', ctx)


@login_required
def settings_grupo_editar(request, pk):
    corte = _solo_super_grupos(request)   # <--- hecho por claude code (seguridad 05-nov-2026)
    if corte is not None:
        return corte

    g = get_object_or_404(Group, pk=pk)

    if request.method == 'POST':
        nombre = request.POST.get('name', '').strip()
        if not nombre:
            messages.error(request, 'El nombre es obligatorio.')
        elif Group.objects.filter(name=nombre).exclude(pk=pk).exists():
            messages.error(request, f'El grupo "{nombre}" ya existe.')
        else:
            g.name = nombre
            g.save()
            messages.success(request, f'Grupo actualizado a "{nombre}".')
            return redirect('settings_grupos')

    ctx = _settings_ctx(request, 'grupos')
    ctx.update({'edit_group': g, 'modo': 'editar'})
    return render(request, 'accounts/settings_grupo_form.html', ctx)


@login_required
def settings_grupo_eliminar(request, pk):
    if not request.user.is_superuser:   # <--- hecho por claude code (seguridad 05-nov-2026): borrar grupos solo el superusuario
        return JsonResponse({'ok': False, 'error': 'Solo el superusuario puede eliminar grupos.'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    g = get_object_or_404(Group, pk=pk)
    nombre = g.name
    g.delete()
    return JsonResponse({'ok': True, 'nombre': nombre})


@login_required
def settings_usuarios_asignar_grupos(request):
    if not _can_manage(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    user_pks  = _ids_validos(request.POST.getlist('user_pks'))
    group_pks = _ids_validos(request.POST.getlist('group_pks'))
    modo      = request.POST.get('modo', 'agregar')
    if not user_pks or not group_pks:
        return JsonResponse({'ok': False, 'error': 'Selecciona al menos un usuario y un grupo.'})
    users = User.objects.filter(pk__in=user_pks)
    # <--- hecho por claude code (seguridad 05-nov-2026): el gestor delegado solo asigna grupos permitidos a cuentas comunes (ni staff, ni superusuario, ni la suya)
    if not request.user.is_superuser:
        users = users.filter(is_superuser=False, is_staff=False).exclude(pk=request.user.pk)
        if not _grupos_asignables(request.user).filter(pk__in=group_pks).exists():
            return JsonResponse({'ok': False, 'error': 'Esos grupos solo los puede asignar el superusuario.'}, status=403)
    users = list(users)
    for u in users:
        _aplicar_grupos(request.user, u, group_pks, reemplazar=(modo == 'reemplazar'))
    return JsonResponse({'ok': True, 'count': len(users)})


@login_required
def settings_grupo_usuarios(request, pk):
    if not _can_manage(request.user):
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    g = get_object_or_404(Group, pk=pk)
    usuarios = list(
        g.user_set.values('id', 'username', 'first_name', 'last_name', 'is_active')
        .order_by('username')
    )
    return JsonResponse({'ok': True, 'nombre': g.name, 'usuarios': usuarios})


# ── 5. Actividad (superuser) ──────────────────────────────────
@login_required
def settings_actividad(request):
    # <--- hecho por claude code: además del superusuario, el grupo 'monitoreo' puede ver la actividad
    if not (request.user.is_superuser or request.user.groups.filter(name='monitoreo').exists()):
        messages.error(request, 'No tiene acceso a la actividad del sistema.')
        return redirect('settings_perfil')

    from core.models import Notificacion
    from django.db.models import Count
    from django.db.models.functions import TruncDate
    import json

    today   = datetime.date.today()
    hace_30 = today - datetime.timedelta(days=29)

    # Logins por día – últimos 30 días
    logins_dia = (
        RegistroAcceso.objects.reales()
        .filter(fecha_hora__date__gte=hace_30)
        .annotate(dia=TruncDate('fecha_hora'))
        .values('dia')
        .annotate(total=Count('id'))
        .order_by('dia')
    )
    dia_map     = {item['dia']: item['total'] for item in logins_dia}
    dias_labels, dias_data = [], []
    for i in range(30):
        d = hace_30 + datetime.timedelta(days=i)
        dias_labels.append(d.strftime('%d/%m'))
        dias_data.append(dia_map.get(d, 0))

    # Top 10 usuarios por accesos
    top_usuarios = list(
        RegistroAcceso.objects.reales()
        .filter(fecha_hora__date__gte=hace_30)
        .values('username')
        .annotate(total=Count('id'))
        .order_by('-total')[:10]
    )

    total_users      = User.objects.count()
    active_users     = User.objects.filter(is_active=True).count()
    staff_users      = User.objects.filter(is_staff=True, is_superuser=False).count()
    super_users      = User.objects.filter(is_superuser=True).count()
    total_logins     = RegistroAcceso.objects.reales().count()
    logins_hoy       = RegistroAcceso.objects.reales().filter(fecha_hora__date=today).count()
    total_notifs     = Notificacion.objects.count()
    notifs_no_leidas = Notificacion.objects.filter(leida=False).count()
    # <--- hecho por claude code (23-nov-2026): filtro de accesos por usuario y fechas + cuántas veces entró
    from django.db.models import Max, Min
    from django.utils.dateparse import parse_date

    def _fecha_get(nombre):
        try:
            return parse_date((request.GET.get(nombre) or '').strip())
        except ValueError:
            return None

    usuarios_acceso = list(
        RegistroAcceso.objects.reales().order_by().values('username')
        .annotate(total=Count('id')).order_by('username')
    )
    f_usuario = (request.GET.get('usuario') or '').strip()
    if f_usuario not in {u['username'] for u in usuarios_acceso}:
        f_usuario = ''
    f_desde, f_hasta = _fecha_get('desde'), _fecha_get('hasta')

    # <--- hecho por claude code (24-nov-2026): las pruebas internas no cuentan; se ven solo con ?pruebas=1
    ver_pruebas = request.GET.get('pruebas') == '1'
    pruebas_n = RegistroAcceso.objects.filter(es_prueba=True).count()
    accesos_qs = RegistroAcceso.objects.all() if ver_pruebas else RegistroAcceso.objects.reales()
    if f_usuario:
        accesos_qs = accesos_qs.filter(username=f_usuario)
    if f_desde:
        accesos_qs = accesos_qs.filter(fecha_hora__date__gte=f_desde)
    if f_hasta:
        accesos_qs = accesos_qs.filter(fecha_hora__date__lte=f_hasta)
    filtro_activo = bool(f_usuario or f_desde or f_hasta or ver_pruebas)
    limite_accesos = 500 if filtro_activo else 50
    accesos_recientes = accesos_qs.select_related('usuario').order_by('-fecha_hora')[:limite_accesos]
    resumen_accesos = None
    if filtro_activo:
        resumen_accesos = accesos_qs.order_by().aggregate(
            total=Count('id'), primera=Min('fecha_hora'), ultima=Max('fecha_hora'),
            ips=Count('ip', distinct=True),
        )
        resumen_accesos['dias'] = (
            accesos_qs.order_by().annotate(dia=TruncDate('fecha_hora')).values('dia').distinct().count()
        )

    # <--- hecho por claude code (24-nov-2026): intentos fallidos con los mismos filtros (usuario y fechas)
    from .models import IntentoFallido
    fallidos_qs = IntentoFallido.objects.all()
    if f_usuario:
        fallidos_qs = fallidos_qs.filter(username__iexact=f_usuario)
    if f_desde:
        fallidos_qs = fallidos_qs.filter(fecha_hora__date__gte=f_desde)
    if f_hasta:
        fallidos_qs = fallidos_qs.filter(fecha_hora__date__lte=f_hasta)
    fallidos = fallidos_qs.select_related('usuario').order_by('-fecha_hora')[:limite_accesos]
    hace_24h = datetime.datetime.now() - datetime.timedelta(hours=24)
    resumen_fallidos = fallidos_qs.order_by().aggregate(
        total=Count('id'), ips=Count('ip', distinct=True),
        usuarios=Count('username', distinct=True),
    )
    resumen_fallidos['ult_24h'] = IntentoFallido.objects.filter(fecha_hora__gte=hace_24h).count()
    resumen_fallidos['inexistentes'] = fallidos_qs.filter(motivo='usuario').count()

    ctx = _settings_ctx(request, 'actividad')
    ctx.update({
        'dias_labels_json': json.dumps(dias_labels),
        'dias_data_json':   json.dumps(dias_data),
        'top_usuarios':     top_usuarios,
        'top_labels_json':  json.dumps([u['username'] for u in top_usuarios]),
        'top_data_json':    json.dumps([u['total']    for u in top_usuarios]),
        'total_users':       total_users,
        'active_users':      active_users,
        'staff_users':       staff_users,
        'super_users':       super_users,
        'total_logins':      total_logins,
        'logins_hoy':        logins_hoy,
        'total_notifs':      total_notifs,
        'notifs_no_leidas':  notifs_no_leidas,
        'accesos_recientes': accesos_recientes,
        'usuarios_acceso':   usuarios_acceso,
        'f_usuario':         f_usuario,
        'f_desde':           f_desde.isoformat() if f_desde else '',
        'f_hasta':           f_hasta.isoformat() if f_hasta else '',
        'filtro_activo':     filtro_activo,
        'limite_accesos':    limite_accesos,
        'resumen_accesos':   resumen_accesos,
        'ver_pruebas':       ver_pruebas,
        'pruebas_n':         pruebas_n,
        'fallidos':          fallidos,
        'resumen_fallidos':  resumen_fallidos,
    })
    return render(request, 'accounts/settings_actividad.html', ctx)


# ── 6. Config. Coordinadores (superuser) ────────────────────
@login_required
def settings_coordinadores(request):
    if not request.user.is_superuser:
        return redirect('settings_perfil')
    from conducta.models import ConfiguracionCoordinador

    if request.method == 'POST':
        pk      = request.POST.get('pk') or None
        area    = request.POST.get('area', '').strip()
        codigo  = request.POST.get('codigo', '').strip()
        nombre  = request.POST.get('nombre', '').strip()
        uid     = request.POST.get('usuario_id') or None
        activo  = request.POST.get('activo') == 'on'
        if not nombre:
            messages.error(request, 'El nombre es obligatorio.')
        elif pk:
            obj = get_object_or_404(ConfiguracionCoordinador, pk=pk)
            obj.area = area; obj.codigo = codigo; obj.nombre = nombre
            obj.usuario_id = uid; obj.activo = activo
            obj.save()
            messages.success(request, f'Coordinador "{nombre}" actualizado.')
        else:
            ConfiguracionCoordinador.objects.create(
                area=area, codigo=codigo, nombre=nombre, usuario_id=uid, activo=activo)
            messages.success(request, f'Coordinador "{nombre}" creado.')
        return redirect('settings_coordinadores')

    ctx = _settings_ctx(request, 'coordinadores')
    ctx.update({
        'coordinadores': ConfiguracionCoordinador.objects.select_related('usuario').order_by('area', 'codigo'),
        'todos_usuarios': User.objects.filter(is_active=True).exclude(email='').order_by('first_name', 'last_name'),
    })
    return render(request, 'accounts/settings_coordinadores.html', ctx)


@login_required
def settings_coordinador_eliminar(request, pk):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    from conducta.models import ConfiguracionCoordinador
    obj = get_object_or_404(ConfiguracionCoordinador, pk=pk)
    nombre = obj.nombre
    obj.delete()
    return JsonResponse({'ok': True, 'nombre': nombre})


# ── 7. Config. Notificaciones Conducta (superuser) ───────────
@login_required
def settings_notificaciones_conducta(request):
    if not request.user.is_superuser:
        return redirect('settings_perfil')
    from conducta.models import ConfiguracionNotificacion, ConfiguracionCoordinador

    if request.method == 'POST':
        pk   = request.POST.get('pk') or None
        area = request.POST.get('area', '').strip()
        cid  = request.POST.get('coordinador_id') or None
        data = {
            'area': area, 'coordinador_id': cid,
            'recibe_conductual':             request.POST.get('recibe_conductual') == 'on',
            'recibe_informativo_academico':  request.POST.get('recibe_informativo_academico') == 'on',
            'recibe_informativo_conductual': request.POST.get('recibe_informativo_conductual') == 'on',
            'recibe_progress':               request.POST.get('recibe_progress') == 'on',
            'activo':                        request.POST.get('activo') == 'on',
        }
        try:
            if pk:
                obj = get_object_or_404(ConfiguracionNotificacion, pk=pk)
                for k, v in data.items():
                    setattr(obj, k, v)
                obj.save()
                messages.success(request, 'Regla actualizada correctamente.')
            else:
                ConfiguracionNotificacion.objects.create(**data)
                messages.success(request, 'Regla creada correctamente.')
        except Exception as e:
            messages.error(request, f'Error: {e}')
        return redirect('settings_notificaciones_conducta')

    ctx = _settings_ctx(request, 'notificaciones_conducta')
    ctx.update({
        'reglas':        ConfiguracionNotificacion.objects.select_related('coordinador__usuario').order_by('area', 'coordinador__nombre'),
        'coordinadores': ConfiguracionCoordinador.objects.filter(activo=True).order_by('area', 'codigo', 'nombre'),
    })
    return render(request, 'accounts/settings_notificaciones_conducta.html', ctx)


@login_required
def settings_notificacion_eliminar(request, pk):
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    from conducta.models import ConfiguracionNotificacion
    obj = get_object_or_404(ConfiguracionNotificacion, pk=pk)
    nombre = str(obj)
    obj.delete()
    return JsonResponse({'ok': True, 'nombre': nombre})


# ── 8. Config. Roles coord-maestro (superuser) ───────────────
@login_required
def settings_roles(request):
    if not request.user.is_superuser:
        return redirect('settings_perfil')

    if request.method == 'POST':
        accion = request.POST.get('accion', '')
        uid    = request.POST.get('user_id') or None
        if not uid:
            messages.error(request, 'Usuario no especificado.')
            return redirect('settings_roles')
        target = get_object_or_404(User, pk=uid)
        perfil, _ = PerfilUsuario.objects.get_or_create(usuario=target)

        if accion == 'toggle_coord_maestro':
            perfil.es_coord_maestro = not perfil.es_coord_maestro
            perfil.save()
            estado = 'activado' if perfil.es_coord_maestro else 'desactivado'
            messages.success(request, f'Modo coord-maestro {estado} para {target.get_full_name() or target.username}.')

        elif accion == 'toggle_staff':
            if target == request.user:
                messages.error(request, 'No puedes modificar tu propio estado staff.')
            else:
                target.is_staff = not target.is_staff
                target.save()
                estado = 'activado' if target.is_staff else 'desactivado'
                messages.success(request, f'Staff {estado} para {target.get_full_name() or target.username}.')

        elif accion == 'set_grupos':
            grupo_ids = request.POST.getlist('grupos')
            target.groups.set(Group.objects.filter(pk__in=grupo_ids))
            messages.success(request, f'Grupos actualizados para {target.get_full_name() or target.username}.')

        return redirect('settings_roles')

    ctx = _settings_ctx(request, 'roles')
    usuarios = (User.objects
                .prefetch_related('groups', 'perfil')
                .filter(is_active=True)
                .exclude(is_superuser=True)
                .order_by('first_name', 'last_name', 'username'))
    ctx.update({
        'usuarios_roles': usuarios,
        'todos_grupos':   Group.objects.order_by('name'),
    })
    return render(request, 'accounts/settings_roles.html', ctx)


# ── Acceso a DataShow (superuser) ─────────────────────────────
# <--- hecho por claude code (03-nov-2026): ventana para asignar el grupo "datashow"
# (Solicitud de DataShow) a ciertos usuarios con checkboxes.
@login_required
def settings_datashow(request):
    if not request.user.is_superuser:
        return redirect('settings_perfil')

    grupo, _ = Group.objects.get_or_create(name='datashow')

    if request.method == 'POST':
        ids = request.POST.getlist('usuarios')
        seleccionados = (User.objects
                         .filter(pk__in=ids, is_active=True)
                         .exclude(is_superuser=True))
        grupo.user_set.set(seleccionados)
        messages.success(
            request,
            f'Acceso a Solicitud de DataShow actualizado: {grupo.user_set.count()} usuario(s).'
        )
        return redirect('settings_datashow')

    asignados = set(grupo.user_set.values_list('id', flat=True))
    usuarios = (User.objects
                .filter(is_active=True)
                .exclude(is_superuser=True)
                .order_by('first_name', 'last_name', 'username'))
    ctx = _settings_ctx(request, 'datashow')
    ctx.update({
        'ds_usuarios':  usuarios,
        'ds_asignados': asignados,
        'ds_total':     len(asignados),
    })
    return render(request, 'accounts/settings_datashow.html', ctx)


@login_required
def settings_offline(request):
    """<--- hecho por claude code (13-nov-2026): Configuración → Sistema → Modo sin conexión (beta). Interruptor y
    lista de páginas guardadas EN ESTE NAVEGADOR (la lista la da el service worker; el servidor no las conoce)."""
    if not request.user.is_superuser or getattr(request, 'tc_auditoria', False):
        return redirect('settings_perfil')
    from constance import config
    if request.method == 'POST':
        nuevo = request.POST.get('activo') == '1'
        config.OFFLINE_BETA = nuevo
        try:
            from core.seguridad_eventos import evento
            evento('offline_beta', request, activo=nuevo)
        except Exception:
            pass
        messages.success(request, 'Modo sin conexión (beta) ' + ('ACTIVADO.' if nuevo else 'DESACTIVADO: las copias guardadas se borran solas al abrir la siguiente página.'))
        return redirect('settings_offline')
    ctx = _settings_ctx(request, 'offline')
    ctx['offline_activo'] = bool(config.OFFLINE_BETA)
    return render(request, 'accounts/settings_offline.html', ctx)


def settings_limpieza(request):
    """<--- hecho por claude code (13-nov-2026): Configuración → Sistema → Respaldo y limpieza de módulos (core/limpieza_modulos.py).
    Paso 1 guarda el JSON general (ZIP) y lo descarga; paso 2 limpia la BD de esos módulos con contraseña + frase."""
    if not request.user.is_superuser or getattr(request, 'tc_auditoria', False) or request.session.get('tc_suplantador_id'):
        return redirect('settings_perfil')
    from core import limpieza_modulos as lm
    from core.seguridad_eventos import evento
    if request.method == 'POST':
        accion = request.POST.get('accion')
        if accion == 'respaldo':
            claves = request.POST.getlist('modulos')
            try:
                nombre = lm.crear_respaldo(claves, request.user)
            except ValueError as e:
                messages.error(request, str(e))
                return redirect('settings_limpieza')
            evento('limpieza_respaldo', request, modulos=claves, archivo=nombre)
            messages.success(request, f'JSON general guardado ({nombre}). Se descarga solo; también queda en el servidor.')
            return redirect(f"{reverse('settings_limpieza')}?listo={nombre}")
        if accion == 'limpiar':
            nombre = request.POST.get('respaldo', '')
            if (request.POST.get('frase') or '').strip() != lm.FRASE:
                messages.error(request, f'Escribe exactamente «{lm.FRASE}» para confirmar.')
            elif not request.user.check_password(request.POST.get('password') or ''):
                evento('limpieza_rechazo', request, motivo='contraseña', archivo=nombre)
                messages.error(request, 'La contraseña no es correcta. No se borró nada.')
            else:
                try:
                    total = lm.limpiar(nombre)
                except lm.Rechazo as e:
                    evento('limpieza_rechazo', request, motivo=str(e), archivo=nombre)
                    messages.error(request, str(e))
                else:
                    n = sum(total.values())
                    evento('limpieza_bd', request, archivo=nombre, borrados=total)
                    messages.success(request, f'Base de datos limpia: se borraron {n:,} registros. El respaldo {nombre} los conserva.'.replace(',', '.'))
        # <--- hecho por claude code (07-dic-2026): paso 3 · subir un ZIP y restaurar (core/limpieza_modulos.restaurar)
        if accion == 'subir':
            archivo = request.FILES.get('zip')
            if not archivo or not (archivo.name or '').lower().endswith('.zip'):
                messages.error(request, 'Elige el archivo .zip del respaldo.')
                return redirect('settings_limpieza')
            try:
                nombre = lm.guardar_subido(archivo, request.user)
            except lm.Rechazo as e:
                evento('limpieza_rechazo', request, motivo=str(e), archivo=(archivo.name or '')[:120])
                messages.error(request, str(e))
                return redirect('settings_limpieza')
            evento('limpieza_subida', request, archivo=nombre, original=(archivo.name or '')[:120])
            messages.success(request, f'Respaldo subido como {nombre}. Revisa con «Restaurar» qué se agregaría antes de confirmar.')
            return redirect(f"{reverse('settings_limpieza')}?subido={nombre}")
        if accion == 'restaurar':
            nombre = request.POST.get('respaldo', '')
            ruta = lm.ruta_respaldo(nombre)
            if not ruta:
                messages.error(request, 'No se encontró el respaldo.')
            elif (request.POST.get('frase') or '').strip() != lm.FRASE_RESTAURAR:
                messages.error(request, f'Escribe exactamente «{lm.FRASE_RESTAURAR}» para confirmar.')
            elif not request.user.check_password(request.POST.get('password') or ''):
                evento('limpieza_rechazo', request, motivo='contraseña (restaurar)', archivo=nombre)
                messages.error(request, 'La contraseña no es correcta. No se restauró nada.')
            else:
                try:
                    res = lm.restaurar(ruta)
                except lm.Rechazo as e:
                    evento('limpieza_rechazo', request, motivo=str(e)[:300], archivo=nombre)
                    messages.error(request, str(e))
                else:
                    lm.anotar_restauracion(nombre, request.user, res)
                    n = sum(res['tablas'].values())
                    evento('limpieza_restaurar', request, archivo=nombre, agregados=res['tablas'], archivos=res['archivos'])
                    if n or res['archivos']:
                        messages.success(request, f'Restaurado: {n:,} registros agregados y {res["archivos"]:,} archivos copiados. Lo que ya existía no se tocó.'.replace(',', '.'))
                    else:
                        messages.info(request, 'No había nada que restaurar: todos los registros y archivos del respaldo ya existen.')
        return redirect('settings_limpieza')
    ctx = _settings_ctx(request, 'limpieza')
    listo = request.GET.get('listo', '')
    subido = request.GET.get('subido', '')
    ctx.update(modulos=lm.resumen(), respaldos=lm.listar_respaldos(), frase=lm.FRASE, horas=lm.RESPALDO_HORAS,
               frase_restaurar=lm.FRASE_RESTAURAR,
               listo=listo if lm.ruta_respaldo(listo) else '', subido=subido if lm.ruta_respaldo(subido) else '')
    return render(request, 'accounts/settings_limpieza.html', ctx)


def settings_limpieza_analizar(request):
    """<--- hecho por claude code (07-dic-2026): JSON con lo que haría «Restaurar» (sin tocar nada), para la ventana de confirmación."""
    if not request.user.is_superuser or getattr(request, 'tc_auditoria', False) or request.session.get('tc_suplantador_id'):
        return JsonResponse({'ok': False, 'error': 'Sin permiso.'}, status=403)
    from core import limpieza_modulos as lm
    ruta = lm.ruta_respaldo(request.GET.get('f', ''))
    if not ruta:
        return JsonResponse({'ok': False, 'error': 'No se encontró el respaldo.'}, status=404)
    try:
        return JsonResponse({'ok': True, **lm.analizar(ruta)})
    except lm.Rechazo as e:
        return JsonResponse({'ok': False, 'error': str(e)})


def settings_limpieza_descargar(request):
    """<--- hecho por claude code (13-nov-2026): descarga un ZIP de respaldo (nombre validado con lista blanca)."""
    if (not request.user.is_superuser or request.session.get('tc_suplantador_id')
            or getattr(request, 'tc_auditoria', False)):  # <--- hecho por claude code (11-dic-2026): el auditor no descarga respaldos
        return redirect('settings_perfil')
    import os
    from django.http import FileResponse, Http404
    from core import limpieza_modulos as lm
    p = lm.ruta_respaldo(request.GET.get('f', ''))
    if not p:
        raise Http404
    try:
        from core.seguridad_eventos import evento
        evento('limpieza_descarga', request, archivo=os.path.basename(p))
    except Exception:
        pass
    return FileResponse(open(p, 'rb'), as_attachment=True, filename=os.path.basename(p))


def _es_campo_bool(obj, campo):
    """<--- hecho por claude code (seguridad 05-nov-2026): True solo si `campo` es una casilla BooleanField del modelo."""
    try:
        return obj._meta.get_field(campo).get_internal_type() == 'BooleanField'
    except Exception:
        return False


@login_required
def settings_reloj_permisos(request):
    if not request.user.is_superuser:
        return redirect('settings_perfil')

    EMAILS_RELOJ = ['glorenzo@ana-hn.org', 'yzavala@ana-hn.org', 'ylagos@ana-hn.org']  # <--- hecho por claude code: + Yeny Lagos
    usuarios = list(
        User.objects.filter(email__in=EMAILS_RELOJ, is_active=True).order_by('first_name', 'last_name')
    )

    for u in usuarios:
        RelojPermiso.objects.get_or_create(user=u)

    # has_edit=True: módulo tiene Ver+Editar+Eliminar. False: solo Ver.
    MODULOS = [
        ('reporte',       'Generar Reporte',        'ti-table',         True),
        ('plantilla',     'Plantilla de Horario',   'ti-stack',         True),
        ('asignacion',    'Asignación de Horario',  'ti-calendar-user', True),
        ('compensatorio', 'Tiempo Compensatorio',   'ti-clock-check',   True),
        ('feriado',       'Feriados',               'ti-calendar',      True),
        ('sabado',        'Sábados Especiales',     'ti-calendar-week', True),
        ('calculo_comp',  'Control Compensatorio',  'ti-calculator',    True),
        ('vacaciones',    'Vacaciones',             'ti-beach',         True),
        ('permisos',      'Permisos Emp.',          'ti-license',       False),
        ('reportes_pdf',  'Reportes PDF',           'ti-file-download', False),
        ('vigilancia',    'Vigilancia',             'ti-shield',        False),
        ('pruebas_comp',  'Pruebas Comp.',          'ti-flask',         False),   # <--- hecho por claude code (16-sep-2026)
        ('bono_ajuste',   'Bono · Ajuste manual',   'ti-award',         False),   # <--- hecho por claude code (01-oct-2026)
    ]

    if request.method == 'POST' and request.headers.get('x-requested-with') == 'XMLHttpRequest':
        import json as _json
        body    = _json.loads(request.body or b'{}')
        user_id = int(body.get('user_id', 0))
        campo   = body.get('campo', '')
        valor   = bool(body.get('valor', False))
        try:
            u   = User.objects.get(pk=user_id, email__in=EMAILS_RELOJ)
            obj = RelojPermiso.objects.get(user=u)
            # Permiso PROVISIONAL para registrar permisos: guarda fecha/hora límite (o la limpia)
            if campo == 'permisos_registrar_hasta':
                raw = (body.get('valor') or '').strip()
                if raw:
                    from datetime import datetime as _dt
                    try:
                        obj.permisos_registrar_hasta = _dt.strptime(raw, '%Y-%m-%dT%H:%M')
                    except ValueError:
                        return JsonResponse({'ok': False, 'error': 'Fecha inválida'}, status=400)
                else:
                    obj.permisos_registrar_hasta = None
                obj.save(update_fields=['permisos_registrar_hasta'])
                prh = obj.permisos_registrar_hasta
                return JsonResponse({'ok': True,
                                     'hasta': prh.strftime('%Y-%m-%dT%H:%M') if prh else '',
                                     'hasta_ms': int(prh.timestamp() * 1000) if prh else 0})
            if _es_campo_bool(obj, campo):   # <--- hecho por claude code (seguridad 05-nov-2026): antes hasattr() aceptaba 'user_id' y movía el permiso a otra cuenta
                setattr(obj, campo, valor)
                obj.save(update_fields=[campo])
                return JsonResponse({'ok': True})
        except Exception:
            pass
        return JsonResponse({'ok': False}, status=400)

    # Construir matrix transpuesta: usuario-centric
    _AVATAR_COLORS = ['blue','teal','green','orange','red','purple','cyan','pink']
    modulos_info = [
        {'key': k, 'label': l, 'icon': i, 'has_edit': he}
        for k, l, i, he in MODULOS
    ]

    matrix_usuarios = []
    for idx, u in enumerate(usuarios):
        try:
            perms = u.reloj_permiso
        except Exception:
            continue
        nombre = u.get_full_name() or u.username
        partes = nombre.split()
        initials = (partes[0][0] + partes[-1][0]).upper() if len(partes) >= 2 else nombre[:2].upper()
        celdas = []
        for mod_key, mod_label, mod_icon, has_edit in MODULOS:
            celdas.append({
                'key':      mod_key,
                'label':    mod_label,
                'icon':     mod_icon,
                'has_edit': has_edit,
                'ver':      getattr(perms, f'{mod_key}_ver',     False),
                'editar':   getattr(perms, f'{mod_key}_editar',  False) if has_edit else None,
                'eliminar': getattr(perms, f'{mod_key}_eliminar',False) if has_edit else None,
            })
        _prh = perms.permisos_registrar_hasta
        matrix_usuarios.append({
            'user':     u,
            'initials': initials,
            'color':    _AVATAR_COLORS[idx % len(_AVATAR_COLORS)],
            'ver_todos': perms.ver_todos,
            'celdas':   celdas,
            # Permiso provisional para registrar permisos fuera de fecha
            'permisos_hasta':    _prh.strftime('%Y-%m-%dT%H:%M') if _prh else '',
            'permisos_hasta_ms': int(_prh.timestamp() * 1000) if _prh else 0,
        })

    return render(request, 'accounts/settings_reloj_permisos.html', {
        'active_tab':       'reloj_permisos',
        'nav_home_url':     '/',
        'can_manage_users': request.user.is_superuser,
        'can_see_activity': request.user.is_superuser,
        'modulos':          modulos_info,
        'matrix_usuarios':  matrix_usuarios,
    })


@login_required
def settings_coord_permisos(request):
    """Panel de permisos Editar/Eliminar para coordinadores BL y Colegio."""
    from django.utils import timezone as _tz
    import datetime as _dt

    _DURACION_ELIMINAR = _dt.timedelta(hours=24)

    if not request.user.is_superuser:
        return redirect('settings_perfil')

    COORD_GRUPOS = [
        'coordinadores_colegio', 'coordinador_colegio', 'coordinadores', 'coordinador_col',
        'coordinador_bilingue',  'coordinador_bl',      'coord_progress_bl',
        'control baño coord',
    ]

    usuarios = list(
        User.objects.filter(groups__name__in=COORD_GRUPOS, is_active=True)
            .exclude(is_superuser=True)
            .distinct()
            .order_by('first_name', 'last_name')
    )

    for u in usuarios:
        CoordPermiso.objects.get_or_create(user=u)

    MODULOS = [
        ('notas',      'Notas Mitad de Parcial',    'ti-file-certificate'),
        ('salidas',    'Salidas Baño',               'ti-door-exit'),
        ('agenda',     'Agenda',                     'ti-calendar-week'),
        ('dashboard',  'Dashboard Coordinador',      'ti-layout-dashboard'),
    ]

    # Auto-expirar permisos de eliminación vencidos
    ahora = _tz.now()
    for u in usuarios:
        try:
            obj = u.coord_permiso
            changed_fields = []
            for mod_key, _, _ in MODULOS:
                hasta = getattr(obj, f'{mod_key}_eliminar_hasta', None)
                if hasta and hasta < ahora:
                    setattr(obj, f'{mod_key}_eliminar', False)
                    setattr(obj, f'{mod_key}_eliminar_hasta', None)
                    changed_fields += [f'{mod_key}_eliminar', f'{mod_key}_eliminar_hasta']
            if changed_fields:
                obj.save(update_fields=changed_fields)
        except Exception:
            pass

    ids_permitidos = {u.pk for u in usuarios}

    if request.method == 'POST' and request.headers.get('x-requested-with') == 'XMLHttpRequest':
        import json as _json
        body    = _json.loads(request.body or b'{}')
        user_id = int(body.get('user_id', 0))
        campo   = body.get('campo', '')
        valor   = bool(body.get('valor', False))
        try:
            if user_id not in ids_permitidos:
                return JsonResponse({'ok': False, 'error': 'Sin permiso'}, status=403)
            u   = User.objects.get(pk=user_id)
            obj = CoordPermiso.objects.get(user=u)
            if not _es_campo_bool(obj, campo):   # <--- hecho por claude code (seguridad 05-nov-2026): solo casillas booleanas (antes cualquier atributo, p. ej. 'user_id')
                return JsonResponse({'ok': False}, status=400)
            setattr(obj, campo, valor)
            hasta_iso = None
            if campo.endswith('_eliminar'):
                mod       = campo[:-len('_eliminar')]
                hasta_fld = f'{mod}_eliminar_hasta'
                if hasattr(obj, hasta_fld):
                    nueva_hasta = None
                    if valor:
                        # Fecha+hora elegida por el usuario; si no llega o es inválida, +24h
                        hasta_str = (body.get('hasta') or '').strip()
                        try:
                            nueva_hasta = _dt.datetime.fromisoformat(hasta_str) if hasta_str else None
                        except ValueError:
                            nueva_hasta = None
                        if nueva_hasta is None:
                            nueva_hasta = _tz.now() + _DURACION_ELIMINAR
                    setattr(obj, hasta_fld, nueva_hasta)
                    obj.save(update_fields=[campo, hasta_fld])
                    hasta_iso = nueva_hasta.isoformat() if nueva_hasta else None
                else:
                    obj.save(update_fields=[campo])
            else:
                obj.save(update_fields=[campo])
            return JsonResponse({'ok': True, 'hasta': hasta_iso})
        except Exception:
            pass
        return JsonResponse({'ok': False}, status=400)

    # Construir matrix transpuesta: usuario-centric (filas=usuarios, columnas=módulos)
    _AVATAR_COLORS = ['blue','teal','green','orange','red','purple','cyan','pink','yellow','indigo']
    modulos_info = [{'key': k, 'label': l, 'icon': i} for k, l, i in MODULOS]

    matrix_usuarios = []
    for idx, u in enumerate(usuarios):
        try:
            perms = u.coord_permiso
        except Exception:
            continue
        nombre = u.get_full_name() or u.username
        partes = nombre.split()
        initials = (partes[0][0] + partes[-1][0]).upper() if len(partes) >= 2 else nombre[:2].upper()
        celdas = []
        for mod_key, _, _ in MODULOS:
            hasta     = getattr(perms, f'{mod_key}_eliminar_hasta', None)
            hasta_iso = hasta.isoformat() if hasta else ''
            celdas.append({
                'key':            mod_key,
                'editar':         getattr(perms, f'{mod_key}_editar',   False),
                'eliminar':       getattr(perms, f'{mod_key}_eliminar', False),
                'eliminar_hasta': hasta_iso,
                'eliminar_hasta_local': hasta.strftime('%Y-%m-%dT%H:%M') if hasta else '',
            })
        matrix_usuarios.append({
            'user':     u,
            'initials': initials,
            'color':    _AVATAR_COLORS[idx % len(_AVATAR_COLORS)],
            'celdas':   celdas,
        })

    return render(request, 'accounts/settings_coord_permisos.html', {
        'active_tab':       'coord_permisos',
        'nav_home_url':     '/',
        'can_manage_users': True,
        'can_see_activity': True,
        'modulos':          modulos_info,
        'matrix_usuarios':  matrix_usuarios,
    })


@login_not_required  # <--- hecho por claude code (seguridad 05-nov-2026): pública a propósito; el resto del sistema exige sesión (LoginRequiredMiddleware)
def pwa_service_worker(request):
    sw = """
// <--- hecho por claude code (12-nov-2026): + MODO SIN CONEXIÓN (beta, solo superusuario). Solo se guardan las páginas
// cuya respuesta trae X-TC-Offline: 1 (core/offline_beta.py). Para los demás usuarios todo sigue igual.
const CACHE = 'techcare-v4';
const OFFLINE_URL = '/offline/';
const BETA_PAG = 'tc-beta-paginas';
const BETA_EST = 'tc-beta-estaticos';
const MAX_PAG = 250;
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.add(OFFLINE_URL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => ![CACHE, BETA_PAG, BETA_EST].includes(k)).map(k => caches.delete(k))))
      .then(() => clients.claim())
  );
});
const betaActivo = () => caches.has(BETA_PAG);
async function purgar() { await caches.delete(BETA_PAG); await caches.delete(BETA_EST); }
async function recortar() {
  const c = await caches.open(BETA_PAG); const k = await c.keys();
  for (let i = 0; i < k.length - MAX_PAG; i++) await c.delete(k[i]);
}
async function navegar(req) {
  const url = new URL(req.url);
  try {
    const r = await fetch(req);
    if (url.origin === self.location.origin && r.ok && (r.headers.get('content-type') || '').includes('text/html')) {
      if (r.headers.get('X-TC-Offline') === '1') {
        const c = await caches.open(BETA_PAG); await c.put(req.url, r.clone()); recortar();
      } else if (url.pathname !== OFFLINE_URL && await betaActivo()) {
        await purgar();   // otra sesión/usuario en este navegador: no dejar copias del superusuario
      }
    }
    return r;
  } catch (err) {
    if (await betaActivo()) {
      const c = await caches.open(BETA_PAG);
      const r = await c.match(req.url);
      if (r) return r;
    }
    return (await caches.match(OFFLINE_URL)) || Response.error();
  }
}
async function recurso(req) {   // estáticos propios y CDN (CSS/JS/fuentes) mientras el modo beta esté activo
  try {
    const r = await fetch(req);
    if (r && (r.ok || r.type === 'opaque')) { const c = await caches.open(BETA_EST); c.put(req, r.clone()); }
    return r;
  } catch (err) {
    const r = await caches.match(req);
    return r || Response.error();
  }
}
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  if (req.mode === 'navigate') { e.respondWith(navegar(req)); return; }
  const url = new URL(req.url);
  const propio = url.origin === self.location.origin;
  const estatico = (propio && url.pathname.startsWith('/static/')) ||
                   (!propio && ['style', 'script', 'font'].includes(req.destination));
  if (estatico) {
    e.respondWith(betaActivo().then(b => b ? recurso(req)
      : (propio ? fetch(req).catch(() => caches.match(req).then(r => r || Response.error())) : fetch(req))));
    return;
  }
  // <--- hecho por claude code (09-nov-2026): sin red y sin copia en caché, caches.match da undefined y respondWith reventaba
  if (!propio) return;
  e.respondWith(fetch(req).catch(() => caches.match(req).then(r => r || Response.error())));
});
self.addEventListener('message', e => {
  if (!e.data || !e.ports || !e.ports[0]) return;
  if (e.data.tipo === 'tc-beta-estado') {
    caches.open(BETA_PAG).then(c => c.keys()).then(k => e.ports[0].postMessage({ paginas: k.length }));
  } else if (e.data.tipo === 'tc-beta-borrar') {
    purgar().then(() => e.ports[0].postMessage({ ok: true }));
  } else if (e.data.tipo === 'tc-beta-lista') {   // <--- hecho por claude code (13-nov-2026): para Configuración → Modo sin conexión
    caches.open(BETA_PAG).then(async c => {
      const out = [];
      for (const req of await c.keys()) {
        const r = await c.match(req); let titulo = '';
        try { const m = (await r.clone().text()).match(new RegExp('<title[^>]*>([^<]*)</title>', 'i')); titulo = m ? m[1].trim() : ''; } catch (x) {}
        out.push({ url: req.url, fecha: r.headers.get('date') || '', titulo: titulo, kb: Math.round(((await r.clone().blob()).size) / 1024) });
      }
      e.ports[0].postMessage({ paginas: out });
    });
  } else if (e.data.tipo === 'tc-beta-quitar') {
    caches.open(BETA_PAG).then(c => c.delete(e.data.url)).then(ok => e.ports[0].postMessage({ ok: ok }));
  }
});
"""
    return HttpResponse(sw.strip(), content_type='application/javascript',
                        headers={'Service-Worker-Allowed': '/'})


@login_not_required  # <--- hecho por claude code (seguridad 05-nov-2026): pública a propósito; el resto del sistema exige sesión (LoginRequiredMiddleware)
def pwa_offline(request):
    """Página mostrada por el service worker cuando no hay conexión."""
    return render(request, 'accounts/offline.html')


# ── Visor de Logs del Sistema ────────────────────────────────────────────────
import subprocess as _subprocess
import re as _re

_LOG_FILES = {
    'apache_error':   '/var/log/apache2/servicios_ana_error.log',
    'apache_access':  '/var/log/apache2/servicios_ana_access.log',
    'apache_general': '/var/log/apache2/error.log',
}

def _leer_log(path, lineas=300):
    try:
        result = _subprocess.run(
            ['tail', '-n', str(lineas), path],
            capture_output=True, text=True, timeout=5
        )
        return result.stdout.strip().splitlines()
    except Exception as e:
        return [f'[ERROR leyendo log: {e}]']


@login_required
def settings_codigo(request):
    """<--- hecho por claude code (16-oct-2026): Configuración → Código del sistema. Líneas por app (views, models,
    forms, admin, otros .py, HTML, CSS, JS) de la más grande a la más pequeña y peso en disco. Solo superusuario."""
    if not request.user.is_superuser:
        messages.error(request, 'Solo superusuarios pueden ver el código del sistema.')
        return redirect('settings_perfil')
    from core.codigo import CATEGORIAS, estadisticas, peso
    import datetime as _dt
    filas, totales = estadisticas()
    for f in filas:
        f['peso'] = peso(f['bytes'])
        f['ultima_dt'] = _dt.datetime.fromtimestamp(f['ultima']) if f['ultima'] else None
    totales['peso'] = peso(totales['bytes'])
    ctx = _settings_ctx(request, 'codigo')
    ctx.update({'filas': filas, 'totales': totales, 'categorias': CATEGORIAS,
                'tot_partes': [(c, etq, color, totales['lineas'][c],
                                round(totales['lineas'][c] * 100 / totales['total'], 1) if totales['total'] else 0)
                               for c, etq, color in CATEGORIAS]})
    return render(request, 'accounts/settings_codigo.html', ctx)


@login_required
def settings_logs(request):
    if not request.user.is_superuser:
        messages.error(request, 'Solo superusuarios pueden ver los logs del sistema.')
        return redirect('settings_perfil')

    from django.contrib.admin.models import LogEntry

    # Django LogEntry — últimas 200 entradas
    django_logs = (
        LogEntry.objects
        .select_related('user', 'content_type')
        .order_by('-action_time')[:200]
    )

    # Accesos recientes
    accesos = RegistroAcceso.objects.select_related('usuario').order_by('-fecha_hora')[:100]

    ctx = _settings_ctx(request, 'logs')
    ctx.update({
        'django_logs':  django_logs,
        'accesos':      accesos,
        'log_files':    list(_LOG_FILES.keys()),
    })
    return render(request, 'accounts/settings_logs.html', ctx)


@login_required
def settings_logs_api(request):
    """API endpoint para cargar líneas de un archivo de log vía AJAX."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)

    log_key = request.GET.get('log', 'apache_error')
    try:   # <--- hecho por claude code (seguridad 05-nov-2026): un valor no numérico daba 500
        lineas = max(1, min(int(request.GET.get('lineas', 300)), 1000))
    except (TypeError, ValueError):
        lineas = 300
    filtro  = request.GET.get('q', '').strip().lower()

    path = _LOG_FILES.get(log_key)
    if not path:
        return JsonResponse({'ok': False, 'error': 'Log no encontrado'}, status=404)

    lines = _leer_log(path, lineas)

    # Invertir para mostrar más recientes arriba
    lines = list(reversed(lines))

    if filtro:
        lines = [l for l in lines if filtro in l.lower()]

    # Detectar nivel para colorear en frontend
    def _nivel(line):
        ll = line.lower()
        if 'error' in ll or 'critical' in ll or 'crit' in ll:
            return 'error'
        if 'warn' in ll or 'notice' in ll:
            return 'warning'
        if '200' in ll or 'info' in ll:
            return 'info'
        return 'default'

    data = [{'text': l, 'nivel': _nivel(l)} for l in lines]
    return JsonResponse({'ok': True, 'lines': data, 'total': len(data)})


# ── Auditoría (django-simple-history: usuario + qué cambió) ──────────────────
# <--- hecho por claude code: visor de auditoría sobre los modelos Historical*
_AUDIT_TIPO = {'+': ('Creó', 'green', 'ti-plus'),
               '~': ('Editó', 'yellow', 'ti-pencil'),
               '-': ('Eliminó', 'red', 'ti-trash')}
_AUDIT_OP_GET = {'creo': '+', 'edito': '~', 'elimino': '-'}


def _audited_models():
    """Devuelve los modelos registrados en django-simple-history, ordenados."""
    from django.apps import apps
    out = []
    for m in apps.get_models():
        mgr = getattr(m, 'history', None)
        if mgr is not None and hasattr(mgr, 'model'):
            out.append(m)
    out.sort(key=lambda m: (m._meta.app_label, m._meta.object_name))
    return out


def _audit_model_key(m):
    return f'{m._meta.app_label}.{m._meta.object_name}'


# <--- hecho por claude code (30-sep-2026): el selector de la auditoría se agrupa por PROGRAMA (los mismos grupos
# del panel principal). Elegir un programa ("grupo:<key>") muestra la actividad de TODAS sus tablas.
_AUDIT_GRUPOS = [
    ('soporte',      'Soporte y TI',                 ('tickets', 'inventario', 'mantenimiento', 'inventario_camaras', 'servicio_tecnico')),
    ('desarrollo',   'Gestión de Desarrollo',        ('desarrollo',)),
    ('reloj',        'Reloj',                        ('reloj',)),
    ('sponsors',     'Sponsors',                     ('sponsors',)),
    ('red',          'Red (ANA Network Manager)',    ('red',)),
    ('academico',    'Académico (Conducta y Agendas)', ('conducta', 'agendas')),
    ('notas',        'Notas Mitad de Parcial',       ('notas_parcial',)),
    ('enfermeria',   'Enfermería',                   ('enfermeria',)),
    ('ingresos',     'Ingresos de Notas',            ('ingresos_notas',)),
    ('salidas',      'Salidas al baño',              ('salidas_bano',)),
    ('cfp',          'CFP (Contabilidad y Notas)',   ('cfp',)),
    ('cuentas',      'Cuentas y accesos',            ('accounts',)),
    ('sistema',      'Sistema',                      ('core', 'calculadoras')),
]


def _audit_grupos(modelos):
    """[{key, label, modelos:[m…]}] solo con los programas que tienen tablas auditadas."""
    por_app = {}
    for m in modelos:
        por_app.setdefault(m._meta.app_label, []).append(m)
    out, usadas = [], set()
    for key, label, apps_ in _AUDIT_GRUPOS:
        ms = [m for a in apps_ for m in por_app.get(a, [])]
        usadas.update(apps_)
        if ms:
            out.append({'key': key, 'label': label, 'modelos': ms})
    resto = [m for a, ms in por_app.items() if a not in usadas for m in ms]
    if resto:
        out.append({'key': 'otros', 'label': 'Otros', 'modelos': resto})
    return out


def _fmt_val(v):
    if v is None or v == '':
        return '—'
    s = str(v)
    return (s[:120] + '…') if len(s) > 120 else s


# <--- hecho por claude code (seguridad 05-nov-2026): la auditoría (la ve también 'monitoreo') ya no muestra claves de router, tokens ni cifrados: dice QUÉ campo cambió, no el valor
_AUDIT_CAMPOS_OCULTOS = _re.compile(r'(password|passwd|contrasen|token|secret|_enc$|^clave_router$)', _re.I)


def _build_audit_event(hr, with_table=False, model=None):
    """Convierte un registro Historical* en un evento legible para la tabla."""
    tipo, color, icon = _AUDIT_TIPO.get(hr.history_type, ('?', 'secondary', 'ti-help'))
    cambios = []
    sin_baseline = False
    if hr.history_type == '~':
        try:
            prev = hr.prev_record
            if prev is not None:
                for c in hr.diff_against(prev).changes:
                    oculto = bool(_AUDIT_CAMPOS_OCULTOS.search(c.field or ''))
                    cambios.append({'campo': c.field,
                                    'old': '(oculto)' if oculto else _fmt_val(c.old),
                                    'new': '(oculto)' if oculto else _fmt_val(c.new)})
            else:
                sin_baseline = True
        except Exception:
            pass
    try:
        registro = str(hr.instance)
    except Exception:
        registro = f'#{getattr(hr, "id", "?")}'
    u = hr.history_user
    ev = {
        'fecha':   hr.history_date,
        'usuario': (u.get_full_name() or u.username) if u else None,
        'tipo':    tipo, 'color': color, 'icon': icon,
        'es_edicion': hr.history_type == '~',
        'sin_baseline': sin_baseline,
        'registro': registro,
        'cambios':  cambios,
    }
    if with_table and model is not None:
        ev['tabla'] = model._meta.verbose_name.title()
    return ev


@login_required
def settings_auditoria(request):
    """Auditoría completa vía django-simple-history: quién creó/editó/eliminó
    cada registro, cuándo y qué cambió (valor anterior → nuevo). Solo superuser."""
    # <--- hecho por claude code: además del superusuario, el grupo 'monitoreo' puede ver la auditoría
    if not (request.user.is_superuser or request.user.groups.filter(name='monitoreo').exists()):
        messages.error(request, 'No tiene acceso a la auditoría del sistema.')
        return redirect('settings_perfil')

    from django.core.paginator import Paginator
    from django.db.models import Count

    modelos = _audited_models()
    modelos_ctx = [{'key': _audit_model_key(m),
                    'label': m._meta.verbose_name.title(),
                    'app': m._meta.app_label} for m in modelos]
    grupos = _audit_grupos(modelos)
    grupos_ctx = [{'key': g['key'], 'label': g['label'],
                   'modelos': [{'key': _audit_model_key(m), 'label': m._meta.verbose_name.title()} for m in g['modelos']]}
                  for g in grupos]

    f_tabla = (request.GET.get('tabla') or '').strip()
    f_op    = (request.GET.get('op') or '').strip().lower()
    op_db   = _AUDIT_OP_GET.get(f_op)

    # Filtro por rango de fechas (desde / hasta)  <--- hecho por claude code
    import datetime as _dt_aud
    def _parse_d(s):
        try:
            return _dt_aud.date.fromisoformat((s or '').strip())
        except ValueError:
            return None
    f_desde = _parse_d(request.GET.get('desde'))
    f_hasta = _parse_d(request.GET.get('hasta'))

    def _rango(qs):
        if f_desde:
            qs = qs.filter(history_date__date__gte=f_desde)
        if f_hasta:
            qs = qs.filter(history_date__date__lte=f_hasta)
        return qs

    sel_model = next((m for m in modelos if _audit_model_key(m) == f_tabla), None)
    # <--- hecho por claude code (30-sep-2026): "grupo:<key>" = todas las tablas de un programa
    sel_grupo = next((g for g in grupos if f_tabla == f"grupo:{g['key']}"), None)

    eventos = []
    page_obj = None
    total = creados = editados = eliminados = 0
    es_global = sel_model is None

    if sel_model is not None:
        H = sel_model.history.model
        base = _rango(H.objects.all())
        cnts = {r['history_type']: r['c']
                for r in base.values('history_type').annotate(c=Count('history_id'))}
        creados, editados, eliminados = cnts.get('+', 0), cnts.get('~', 0), cnts.get('-', 0)
        total = creados + editados + eliminados

        qs = base.select_related('history_user').order_by('-history_date')
        if op_db:
            qs = qs.filter(history_type=op_db)
        paginator = Paginator(qs, 40)
        page_obj  = paginator.get_page(request.GET.get('page'))
        eventos   = [_build_audit_event(hr) for hr in page_obj]
    else:
        # Feed global (o de un programa): últimos eventos de cada tabla, mezclados por fecha
        merged = []
        fuente = sel_grupo['modelos'] if sel_grupo else modelos
        # Con rango de fechas o programa se amplía la ventana por tabla; sin nada, los últimos 8.
        _lim = 60 if (f_desde or f_hasta or sel_grupo) else 8
        if sel_grupo:
            for m in fuente:
                cnts = {r['history_type']: r['c'] for r in _rango(m.history.model.objects.all()).values('history_type').annotate(c=Count('history_id'))}
                creados += cnts.get('+', 0); editados += cnts.get('~', 0); eliminados += cnts.get('-', 0)
            total = creados + editados + eliminados
        for m in fuente:
            q = _rango(m.history.model.objects.select_related('history_user').order_by('-history_date'))
            if op_db:
                q = q.filter(history_type=op_db)
            for hr in q[:_lim]:
                merged.append((hr.history_date, hr, m))
        merged.sort(key=lambda t: t[0], reverse=True)
        eventos = [_build_audit_event(hr, with_table=True, model=m)
                   for _, hr, m in merged[:300]]

    ctx = _settings_ctx(request, 'auditoria')
    ctx.update({
        'modelos':    modelos_ctx,
        'grupos':     grupos_ctx,
        'sel_grupo':  sel_grupo['label'] if sel_grupo else '',
        'eventos':    eventos,
        'page_obj':   page_obj,
        'es_global':  es_global,
        'sel_label':  sel_model._meta.verbose_name.title() if sel_model else (sel_grupo['label'] if sel_grupo else ''),
        'total':      total,
        'creados':    creados,
        'editados':   editados,
        'eliminados': eliminados,
        'n_tablas':   len(modelos),
        'f_tabla':    f_tabla,
        'f_op':       f_op,
        'f_desde':    f_desde.isoformat() if f_desde else '',
        'f_hasta':    f_hasta.isoformat() if f_hasta else '',
    })
    return render(request, 'accounts/settings_auditoria.html', ctx)


# ── Configuración de Correos ──────────────────────────────────────────────────

@login_required
def settings_correos(request):
    """Página de diagnóstico y configuración del sistema de correo."""
    if not request.user.is_superuser:
        return redirect('menu')

    from django.conf import settings as dj_settings
    from django.contrib.auth.models import User
    from .models import DestinatarioEmail
    from notas_parcial.views import (
        _CORREOS_VALIDOS,
        _DEST_POR_USUARIO, _CORREO_PRUEBAS,
    )
    from core.email_utils import (
        get_enfermeria_from,
        get_coord_bl_from,
        get_coord_col_from,
    )

    email_config = {
        'backend':      dj_settings.EMAIL_BACKEND,
        'host':         dj_settings.EMAIL_HOST,
        'port':         dj_settings.EMAIL_PORT,
        'use_tls':      getattr(dj_settings, 'EMAIL_USE_TLS', False),
        'user':         dj_settings.EMAIL_HOST_USER,
        'password_set': bool(dj_settings.EMAIL_HOST_PASSWORD),
        'from_email':   dj_settings.DEFAULT_FROM_EMAIL,
    }

    def _cfg_modulo(cfg_key, from_fn):
        cfg = getattr(dj_settings, cfg_key, {})
        return {
            'host':         cfg.get('HOST', '—'),
            'port':         cfg.get('PORT', '—'),
            'use_tls':      cfg.get('USE_TLS', False),
            'use_ssl':      cfg.get('USE_SSL', False),
            'user':         cfg.get('USER', ''),
            'password_set': bool(cfg.get('PASSWORD', '')),
            'from_email':   from_fn(),
        }

    email_modulos = {
        'enfermeria': _cfg_modulo('EMAIL_ENFERMERIA',  get_enfermeria_from),
        'bl':         _cfg_modulo('EMAIL_COORD_BL',    get_coord_bl_from),
        'col':        _cfg_modulo('EMAIL_COORD_COL',   get_coord_col_from),
    }

    usuarios = User.objects.filter(is_active=True).prefetch_related('groups').order_by('first_name', 'last_name')
    total_usuarios   = usuarios.count()
    con_email        = usuarios.exclude(email='').count()
    sin_email        = total_usuarios - con_email

    # ── Matriz de destinatarios de correo ──────────────────────────────────
    MODULOS_EMAIL = [
        ('conducta_bl',        'Conducta BL',               'ti-clipboard-text text-blue'),
        ('conducta_col',       'Conducta Colegio',           'ti-clipboard-text text-green'),
        ('progress_bl',        'Progress BL',               'ti-chart-bar text-cyan'),
        ('notas_parcial_bl',   'Notas Parcial BL',          'ti-book text-orange'),
        ('notas_parcial_col',  'Notas Parcial Colegio',     'ti-book text-teal'),
        ('salidas_negro_col',  'Salidas ⚫ Colegio',        'ti-door-exit text-dark'),
        ('salidas_negro_bach', 'Salidas ⚫ Bachillerato',   'ti-door-exit text-secondary'),
        ('salidas_negro_cfp',  'Salidas ⚫ CFP',            'ti-door-exit text-orange'),
        ('enfermeria',         'Enfermería',                'ti-stethoscope text-red'),
        ('tickets',            'Tickets Soporte',           'ti-ticket text-purple'),
    ]

    # Solo usuarios staff con email — candidatos a recibir notificaciones
    # glorenzo y yzavala excluidos de todos los módulos de notificación
    _EXCLUIR_NOTIF = ['glorenzo@ana-hn.org', 'yzavala@ana-hn.org']
    usuarios_con_email = (User.objects
                          .filter(is_active=True, is_staff=True)
                          .exclude(email='')
                          .exclude(username__in=_EXCLUIR_NOTIF)
                          .prefetch_related('groups')
                          .order_by('first_name', 'last_name'))

    # Obtener o crear DestinatarioEmail por usuario
    dest_map = {d.user_id: d for d in DestinatarioEmail.objects.filter(
        user__in=usuarios_con_email
    )}

    matrix_usuarios = []
    for u in usuarios_con_email:
        dest = dest_map.get(u.pk)
        celdas = []
        for campo, _, _ in MODULOS_EMAIL:
            celdas.append({
                'user_id': u.pk,
                'campo':   campo,
                'activo':  getattr(dest, campo, False) if dest else False,
            })
        matrix_usuarios.append({'user': u, 'celdas': celdas})

    matrix_modulos = [
        {'key': k, 'label': l, 'icon': i}
        for k, l, i in MODULOS_EMAIL
    ]

    def _build_tab_data(campos_list):
        """Construye lista de dicts {user, **campos} para tabs de módulo."""
        result = []
        for u in usuarios_con_email:
            d = dest_map.get(u.pk)
            entry = {'user': u}
            for campo in campos_list:
                entry[campo] = getattr(d, campo, False) if d else False
            result.append(entry)
        return result

    conducta_data   = _build_tab_data(['conducta_bl', 'conducta_col'])
    progress_data   = _build_tab_data(['progress_bl'])
    notas_data      = _build_tab_data(['notas_parcial_bl', 'notas_parcial_col'])
    enfermeria_data = _build_tab_data(['enfermeria'])

    # ── Tickets — solo soporte técnico (usuario admin) ──────────────────────
    tickets_user_qs = User.objects.filter(username='admin', is_active=True)
    tickets_dest_map = {d.user_id: d for d in DestinatarioEmail.objects.filter(
        user__in=tickets_user_qs
    )}
    tickets_data = []
    for u in tickets_user_qs:
        d = tickets_dest_map.get(u.pk)
        tickets_data.append({
            'user':    u,
            'tickets': getattr(d, 'tickets', False) if d else False,
        })

    # ── Salidas Baño — datos para panel de 4 usuarios específicos ─────────
    _SALIDAS_USERNAMES = ['flicona@ana-hn.org', 'kgarcia@ana-hn.org',
                          'bespino@ana-hn.org',  'fvalladares@ana-hn.org']
    salidas_users_qs = (User.objects
                        .filter(username__in=_SALIDAS_USERNAMES, is_active=True)
                        .order_by('first_name', 'last_name'))
    salidas_dest_map = {d.user_id: d for d in DestinatarioEmail.objects.filter(
        user__in=salidas_users_qs
    )}
    salidas_bano_data = []
    for u in salidas_users_qs:
        d = salidas_dest_map.get(u.pk)
        salidas_bano_data.append({
            'user':        u,
            'negro_col':   getattr(d, 'salidas_negro_col',  False) if d else False,
            'negro_bach':  getattr(d, 'salidas_negro_bach', False) if d else False,
            'negro_cfp':   getattr(d, 'salidas_negro_cfp',  False) if d else False,  # <--- hecho por claude code
        })

    ctx = _settings_ctx(request, 'correos')
    ctx.update({
        'nav_home_url':          '/',
        'email_config':          email_config,
        'email_modulos':         email_modulos,
        'usuarios':              usuarios,
        'total_usuarios':        total_usuarios,
        'con_email':             con_email,
        'sin_email':             sin_email,
        'correos_validos_pdf':   sorted(_CORREOS_VALIDOS),
        'correo_pruebas':        _CORREO_PRUEBAS,
        'dest_por_usuario':      _DEST_POR_USUARIO,
        # Matriz destinatarios (tab Notificaciones)
        'matrix_usuarios':       matrix_usuarios,
        'matrix_modulos':        matrix_modulos,
        # Tabs por módulo
        'conducta_data':         conducta_data,
        'progress_data':         progress_data,
        'notas_data':            notas_data,
        'enfermeria_data':       enfermeria_data,
        'tickets_data':          tickets_data,
        # Salidas Baño
        'salidas_bano_data':     salidas_bano_data,
    })
    return render(request, 'accounts/settings_correos.html', ctx)


@login_required
@require_POST
def settings_correos_notif_toggle(request):
    """AJAX: activa/desactiva un módulo de email para un usuario."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    try:
        from django.contrib.auth.models import User as AuthUser
        from .models import DestinatarioEmail
        import json
        data    = json.loads(request.body)
        user_id = int(data.get('user_id', 0))
        campo   = data.get('campo', '')
        valor   = bool(data.get('valor', False))

        CAMPOS_VALIDOS = {
            'conducta_bl', 'conducta_col', 'progress_bl',
            'notas_parcial_bl', 'notas_parcial_col',
            'salidas_negro_col', 'salidas_negro_bach', 'salidas_negro_cfp',
            'enfermeria', 'tickets',
        }
        if campo not in CAMPOS_VALIDOS:
            return JsonResponse({'ok': False, 'error': 'Campo inválido'}, status=400)

        user = AuthUser.objects.get(pk=user_id)
        dest, _ = DestinatarioEmail.objects.get_or_create(user=user)
        setattr(dest, campo, valor)
        dest.save(update_fields=[campo])
        return JsonResponse({'ok': True})
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)}, status=400)


@login_required
def settings_correos_smtp(request):
    """Verifica la conexión SMTP y retorna JSON."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    try:
        from django.core.mail import get_connection
        conn = get_connection()
        conn.open()
        conn.close()
        return JsonResponse({'ok': True})
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)})


@login_required
def settings_correos_test(request):
    """Envía un correo de prueba y retorna JSON."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Método no permitido'}, status=405)

    import json as _json
    from django.core.mail import EmailMultiAlternatives as _EMA
    try:
        data = _json.loads(request.body)
        dest = data.get('dest', '').strip()
    except Exception:
        dest = ''

    if not dest:
        return JsonResponse({'ok': False, 'error': 'Correo de destino vacío'})

    try:
        asunto = '[TechCare] Correo de prueba del sistema'
        texto  = f'Este es un correo de prueba enviado desde TechCare por {request.user.get_full_name() or request.user.username}.'
        html   = f'''<!DOCTYPE html><html><body style="font-family:Arial,sans-serif;background:#f0f4f8;padding:32px;">
<div style="max-width:480px;margin:0 auto;background:#fff;border-radius:12px;padding:28px;box-shadow:0 4px 24px rgba(0,0,0,.1);">
  <p style="font-size:22px;font-weight:700;color:#1864ab;margin:0 0 12px;">✅ TechCare — Prueba de correo</p>
  <p style="color:#495057;">{texto}</p>
  <p style="color:#adb5bd;font-size:12px;margin-top:24px;">Enviado desde Configuración › Correos</p>
</div></body></html>'''
        msg = _EMA(asunto, texto, None, [dest])
        msg.attach_alternative(html, 'text/html')
        msg.send(fail_silently=False)
        return JsonResponse({'ok': True})
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)})


@login_required
def settings_correos_modulo_test(request):
    """Prueba SMTP de un módulo específico y opcionalmente envía un correo de prueba."""
    # <--- hecho por claude code: prueba SMTP por módulo (enfermeria / bl / col / gmail)
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Sin permisos'}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Método no permitido'}, status=405)

    import json as _json
    from django.core.mail import EmailMultiAlternatives as _EMA
    from core.email_utils import (
        get_enfermeria_connection, get_enfermeria_from,
        get_coord_bl_connection,   get_coord_bl_from,
        get_coord_col_connection,  get_coord_col_from,
    )
    from django.core.mail import get_connection as _get_default_conn
    from django.conf import settings as _s

    try:
        data   = _json.loads(request.body)
    except Exception:
        data = {}

    modulo = data.get('modulo', '').strip()   # gmail | enfermeria | bl | col
    dest   = data.get('dest',   '').strip()
    solo_ping = data.get('ping', False)       # True → solo verificar conexión, no enviar

    _MAP = {
        'gmail':      (lambda: _get_default_conn(),       lambda: _s.DEFAULT_FROM_EMAIL),
        'enfermeria': (get_enfermeria_connection,          get_enfermeria_from),
        'bl':         (get_coord_bl_connection,            get_coord_bl_from),
        'col':        (get_coord_col_connection,           get_coord_col_from),
    }
    if modulo not in _MAP:
        return JsonResponse({'ok': False, 'error': f'Módulo desconocido: {modulo}'})

    conn_fn, from_fn = _MAP[modulo]

    # ── Solo ping (verificar conexión sin enviar) ────────────────────────────
    if solo_ping:
        try:
            conn = conn_fn()
            if conn is None:
                return JsonResponse({'ok': False, 'error': 'Sin credenciales configuradas → usando Gmail fallback'})
            conn.open(); conn.close()
            return JsonResponse({'ok': True})
        except Exception as e:
            return JsonResponse({'ok': False, 'error': str(e)})

    # ── Envío de prueba ──────────────────────────────────────────────────────
    if not dest:
        return JsonResponse({'ok': False, 'error': 'Correo de destino vacío'})

    try:
        conn     = conn_fn()
        from_addr = from_fn()
        asunto = f'[TechCare] Prueba SMTP – módulo {modulo.upper()}'
        texto  = f'Prueba de correo enviada desde TechCare.\nMódulo: {modulo.upper()}\nCuenta: {from_addr}'
        html   = f'''<!DOCTYPE html><html><body style="font-family:Arial,sans-serif;background:#f0f4f8;padding:32px;">
<div style="max-width:480px;margin:0 auto;background:#fff;border-radius:12px;padding:28px;box-shadow:0 4px 24px rgba(0,0,0,.1);">
  <p style="font-size:20px;font-weight:700;color:#1864ab;margin:0 0 12px;">✅ Prueba SMTP – {modulo.upper()}</p>
  <p style="color:#495057;">{texto}</p>
  <p style="color:#adb5bd;font-size:12px;margin-top:24px;">Enviado desde Configuración › Correos › SMTP Módulos</p>
</div></body></html>'''
        msg = _EMA(asunto, texto, from_addr, [dest], connection=conn)
        msg.attach_alternative(html, 'text/html')
        msg.send(fail_silently=False)
        return JsonResponse({'ok': True, 'from': from_addr})
    except Exception as e:
        return JsonResponse({'ok': False, 'error': str(e)})


# ── Envío de instrucciones de login ────────────────────────────────────────────
# <--- hecho por claude code

_LOGIN_EMAIL_DEFAULTS = {
    'asunto':   'Nuevo método de inicio de sesión – TechCare',
    'intro':    'Hemos actualizado la pantalla de acceso a TechCare. A continuación puedes ver los pasos según tu rol para ingresar sin problemas.',
    'paso_m1':  'En el campo Usuario escribe solo tu nombre (ej: jmartinez), sin el @ana-hn.org — el sistema lo agrega automáticamente.',
    'paso_m2':  'Escribe tu contraseña de siempre.',
    'paso_m3':  'Marca la casilla "Soy maestro" antes de hacer clic en Iniciar Sesión. Sin este paso el sistema no te reconocerá como docente.',
    'paso_m4':  'Haz clic en Iniciar Sesión. ¡Listo!',
    'paso_c1':  'En el campo Usuario escribe solo tu nombre (ej: jmartinez).',
    'paso_c2':  'Escribe tu contraseña.',
    'paso_c3':  'Haz clic en Iniciar Sesión — no es necesario marcar el checkbox.',
    'paso_a1':  'En la pantalla de login, haz clic en el enlace "Acceso admin" (arriba a la derecha del campo usuario).',
    'paso_a2':  'Escribe tu nombre de usuario completo y tu contraseña.',
    'paso_a3':  'Haz clic en Iniciar Sesión.',
    'tip':      'En la pantalla de login encontrarás el enlace "Olvidé mi contraseña" para restablecerla por correo electrónico.',
}


def _build_login_email_html(d, nombre_dest=''):
    """Construye el HTML del correo de instrucciones de login (compatible con Outlook)."""
    import html as _h
    import datetime as _dt

    def esc(s):
        return _h.escape(str(s or ''))

    anio  = _dt.datetime.now().year
    saludo = f'Hola, {nombre_dest}' if nombre_dest else 'Hola,'

    def _paso_row(num, texto, color, importante=False):
        bg  = '#dc2626' if importante else color
        pre = '<strong style="color:#dc2626;">Importante: </strong>' if importante else ''
        return f"""
        <tr>
          <td width="26" valign="top" style="padding-top:2px;padding-bottom:10px;">
            <table cellpadding="0" cellspacing="0" style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
              <tr><td width="24" height="24" align="center" valign="middle"
                      bgcolor="{bg}" style="background:{bg};width:24px;height:24px;">
                <span style="color:#ffffff;font-size:12px;font-weight:700;
                             font-family:Arial,sans-serif;line-height:24px;">{num}</span>
              </td></tr>
            </table>
          </td>
          <td style="padding-left:10px;padding-bottom:10px;color:#1e293b;font-size:14px;
                     line-height:1.6;font-family:Arial,sans-serif;">
            {pre}{esc(texto)}
          </td>
        </tr>"""

    pasos_m = (
        _paso_row('1', d.get('paso_m1',''), '#1d4ed8') +
        _paso_row('2', d.get('paso_m2',''), '#1d4ed8') +
        _paso_row('3', d.get('paso_m3',''), '#1d4ed8', importante=True) +
        _paso_row('4', d.get('paso_m4',''), '#1d4ed8')
    )
    pasos_c = (
        _paso_row('1', d.get('paso_c1',''), '#16a34a') +
        _paso_row('2', d.get('paso_c2',''), '#16a34a') +
        _paso_row('3', d.get('paso_c3',''), '#16a34a')
    )
    pasos_a = (
        _paso_row('1', d.get('paso_a1',''), '#7c3aed') +
        _paso_row('2', d.get('paso_a2',''), '#7c3aed') +
        _paso_row('3', d.get('paso_a3',''), '#7c3aed')
    )

    return f"""<!DOCTYPE html>
<html xmlns:v="urn:schemas-microsoft-com:vml"
      xmlns:o="urn:schemas-microsoft-com:office:office" lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta http-equiv="X-UA-Compatible" content="IE=edge">
  <!--[if mso]><noscript><xml>
    <o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings>
  </xml></noscript><![endif]-->
  <title>{esc(d.get('asunto','TechCare'))}</title>
</head>
<body style="margin:0;padding:0;background:#f0f4f8;-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;">

<table width="100%" cellpadding="0" cellspacing="0"
       style="background:#f0f4f8;mso-table-lspace:0pt;mso-table-rspace:0pt;">
<tr><td align="center" style="padding:32px 16px;">

  <table width="600" cellpadding="0" cellspacing="0" align="center"
         style="mso-table-lspace:0pt;mso-table-rspace:0pt;">

    <!-- HEADER -->
    <tr>
      <td align="center" bgcolor="#1a56db"
          style="background:#1a56db;padding:32px 24px 24px;">
        <p style="margin:0 0 4px;font-size:26px;font-weight:700;color:#ffffff;
                  font-family:Arial,sans-serif;">TechCare</p>
        <p style="margin:0;font-size:13px;color:#bfdbfe;font-family:Arial,sans-serif;">
          Asociaci&oacute;n Nuevo Amanecer
        </p>
      </td>
    </tr>

    <!-- BODY -->
    <tr>
      <td bgcolor="#ffffff"
          style="background:#ffffff;padding:36px 36px 28px;
                 border-left:1px solid #e2e8f0;border-right:1px solid #e2e8f0;">

        <p style="margin:0 0 4px;font-size:20px;font-weight:700;color:#1e293b;
                  font-family:Arial,sans-serif;">{esc(saludo)}</p>
        <p style="margin:0 0 24px;font-size:14px;color:#475569;line-height:1.6;
                  font-family:Arial,sans-serif;">{esc(d.get('intro',''))}</p>

        <!-- ─ MAESTROS ─ -->
        <table width="100%" cellpadding="0" cellspacing="0"
               style="mso-table-lspace:0pt;mso-table-rspace:0pt;margin-bottom:20px;">
          <tr>
            <td bgcolor="#eff6ff"
                style="background:#eff6ff;border:1px solid #bfdbfe;padding:18px 20px;">
              <p style="margin:0 0 14px;font-size:15px;font-weight:700;color:#1d4ed8;
                        font-family:Arial,sans-serif;">
                Si eres
                <span style="background:#1d4ed8;color:#ffffff;padding:2px 10px;
                             font-size:13px;font-family:Arial,sans-serif;">Maestro/a</span>
              </p>
              <table width="100%" cellpadding="0" cellspacing="0"
                     style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
                {pasos_m}
              </table>
              <!-- mockup formulario -->
              <table width="100%" cellpadding="0" cellspacing="0"
                     style="mso-table-lspace:0pt;mso-table-rspace:0pt;margin-top:14px;">
                <tr><td align="center">
                  <table cellpadding="0" cellspacing="0" width="300"
                         style="mso-table-lspace:0pt;mso-table-rspace:0pt;
                                background:#ffffff;border:1px solid #cbd5e1;">
                    <tr><td style="padding:12px 16px 4px;" align="center">
                      <p style="margin:0 0 8px;font-size:10px;color:#94a3b8;
                                text-transform:uppercase;letter-spacing:.05em;
                                font-weight:600;font-family:Arial,sans-serif;">
                        Vista previa del formulario
                      </p>
                    </td></tr>
                    <tr><td style="padding:0 16px 8px;">
                      <p style="margin:0 0 3px;font-size:11px;color:#475569;
                                font-weight:600;font-family:Arial,sans-serif;">Usuario</p>
                      <table width="100%" cellpadding="0" cellspacing="0"
                             style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
                        <tr>
                          <td width="30" bgcolor="#f1f5f9"
                              style="background:#f1f5f9;border:1px solid #cbd5e1;
                                     padding:7px 6px;text-align:center;
                                     font-size:13px;font-family:Arial,sans-serif;">&#128100;</td>
                          <td bgcolor="#f8fafc"
                              style="background:#f8fafc;border:1px solid #cbd5e1;
                                     border-left:none;padding:7px 10px;font-size:13px;
                                     color:#334155;font-family:Arial,sans-serif;">jmartinez</td>
                          <td bgcolor="#f1f5f9"
                              style="background:#f1f5f9;border:1px solid #cbd5e1;
                                     border-left:none;padding:7px 8px;font-size:12px;
                                     color:#64748b;white-space:nowrap;
                                     font-family:Arial,sans-serif;">@ana-hn.org</td>
                        </tr>
                      </table>
                    </td></tr>
                    <tr><td style="padding:0 16px 8px;">
                      <p style="margin:0 0 3px;font-size:11px;color:#475569;
                                font-weight:600;font-family:Arial,sans-serif;">Contrase&ntilde;a</p>
                      <table width="100%" cellpadding="0" cellspacing="0"
                             style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
                        <tr>
                          <td width="30" bgcolor="#f1f5f9"
                              style="background:#f1f5f9;border:1px solid #cbd5e1;
                                     padding:7px 6px;text-align:center;
                                     font-size:13px;font-family:Arial,sans-serif;">&#128274;</td>
                          <td bgcolor="#f8fafc"
                              style="background:#f8fafc;border:1px solid #cbd5e1;
                                     border-left:none;padding:7px 10px;font-size:14px;
                                     color:#94a3b8;letter-spacing:4px;
                                     font-family:Arial,sans-serif;">
                            &#8226;&#8226;&#8226;&#8226;&#8226;&#8226;&#8226;&#8226;
                          </td>
                        </tr>
                      </table>
                    </td></tr>
                    <tr><td style="padding:6px 16px 10px;">
                      <table cellpadding="0" cellspacing="0"
                             style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
                        <tr>
                          <td width="18" height="18" bgcolor="#1d4ed8"
                              style="background:#1d4ed8;text-align:center;
                                     vertical-align:middle;">
                            <span style="color:#ffffff;font-size:11px;font-weight:700;
                                         font-family:Arial,sans-serif;">&#10003;</span>
                          </td>
                          <td style="padding-left:8px;font-size:13px;color:#1e293b;
                                     font-weight:600;font-family:Arial,sans-serif;">
                            Soy maestro
                          </td>
                          <td style="padding-left:8px;font-size:10px;color:#b45309;
                                     font-weight:600;font-family:Arial,sans-serif;
                                     background:#fef9c3;">&nbsp;&#8592; &#161;No olvidar!&nbsp;</td>
                        </tr>
                      </table>
                    </td></tr>
                    <tr><td style="padding:0 16px 14px;" align="center">
                      <table width="100%" cellpadding="0" cellspacing="0"
                             style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
                        <tr>
                          <td align="center" bgcolor="#1d4ed8"
                              style="background:#1d4ed8;padding:10px;">
                            <span style="color:#ffffff;font-size:13px;font-weight:700;
                                         font-family:Arial,sans-serif;">Iniciar Sesi&oacute;n</span>
                          </td>
                        </tr>
                      </table>
                    </td></tr>
                  </table>
                </td></tr>
              </table>
            </td>
          </tr>
        </table>

        <!-- ─ COORDINADORES ─ -->
        <table width="100%" cellpadding="0" cellspacing="0"
               style="mso-table-lspace:0pt;mso-table-rspace:0pt;margin-bottom:20px;">
          <tr>
            <td bgcolor="#f0fdf4"
                style="background:#f0fdf4;border:1px solid #bbf7d0;padding:18px 20px;">
              <p style="margin:0 0 14px;font-size:15px;font-weight:700;color:#166534;
                        font-family:Arial,sans-serif;">
                Si eres
                <span style="background:#16a34a;color:#ffffff;padding:2px 10px;
                             font-size:13px;font-family:Arial,sans-serif;">Coordinador/a</span>
              </p>
              <table width="100%" cellpadding="0" cellspacing="0"
                     style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
                {pasos_c}
              </table>
            </td>
          </tr>
        </table>

        <!-- ─ ADMINISTRADORES ─ -->
        <table width="100%" cellpadding="0" cellspacing="0"
               style="mso-table-lspace:0pt;mso-table-rspace:0pt;margin-bottom:20px;">
          <tr>
            <td bgcolor="#faf5ff"
                style="background:#faf5ff;border:1px solid #e9d5ff;padding:18px 20px;">
              <p style="margin:0 0 14px;font-size:15px;font-weight:700;color:#6b21a8;
                        font-family:Arial,sans-serif;">
                Si eres
                <span style="background:#7c3aed;color:#ffffff;padding:2px 10px;
                             font-size:13px;font-family:Arial,sans-serif;">Administrador</span>
              </p>
              <table width="100%" cellpadding="0" cellspacing="0"
                     style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
                {pasos_a}
              </table>
            </td>
          </tr>
        </table>

        <!-- ─ TIP ─ -->
        <table width="100%" cellpadding="0" cellspacing="0"
               style="mso-table-lspace:0pt;mso-table-rspace:0pt;">
          <tr>
            <td bgcolor="#fff7ed"
                style="background:#fff7ed;border-left:4px solid #f97316;padding:14px 18px;">
              <p style="margin:0;font-size:14px;color:#431407;line-height:1.6;
                        font-family:Arial,sans-serif;">
                <strong>&#128161; &iquest;Olvidaste tu contrase&ntilde;a?</strong><br>
                {esc(d.get('tip',''))}
              </p>
            </td>
          </tr>
        </table>

      </td>
    </tr>

    <!-- FOOTER -->
    <tr>
      <td bgcolor="#1e293b"
          style="background:#1e293b;padding:20px 24px;text-align:center;">
        <p style="margin:0 0 4px;color:#94a3b8;font-size:13px;
                  font-family:Arial,sans-serif;">
          Si tienes alguna duda o problema para ingresar, contacta a soporte t&eacute;cnico.
        </p>
        <p style="margin:0;color:#64748b;font-size:12px;font-family:Arial,sans-serif;">
          &copy; {anio} Soporte T&eacute;cnico &ndash; Asociaci&oacute;n Nuevo Amanecer
        </p>
      </td>
    </tr>

  </table>

</td></tr>
</table>
</body>
</html>"""


@login_required
def settings_envio_login(request):
    """Página para redactar y enviar el correo de instrucciones de login."""
    if not request.user.is_superuser:
        raise PermissionDenied

    if request.method == 'POST':
        data    = {k: request.POST.get(k, v) for k, v in _LOGIN_EMAIL_DEFAULTS.items()}
        ids     = request.POST.getlist('usuario_ids')
        asunto  = data.get('asunto', 'Nuevo método de inicio de sesión – TechCare')
        enviados = 0
        errores  = []

        if not ids:
            return JsonResponse({'ok': False, 'error': 'No se seleccionó ningún usuario.'})

        usuarios = User.objects.filter(id__in=ids, is_active=True).exclude(email='')

        for u in usuarios:
            nombre = u.get_full_name() or u.username
            html   = _build_login_email_html(data, nombre_dest=nombre)
            texto  = (
                f'Hola {nombre},\n\n'
                f'{data.get("intro","")}\n\n'
                f'Accede en: https://servicios.ana-hn.org:437'
            )
            try:
                msg = EmailMultiAlternatives(asunto, texto,
                                             settings.DEFAULT_FROM_EMAIL, [u.email])
                msg.attach_alternative(html, 'text/html')
                msg.send(fail_silently=False)
                enviados += 1
            except Exception:
                errores.append(u.email)

        return JsonResponse({'ok': True, 'enviados': enviados, 'errores': errores})

    # GET — lista de usuarios activos con email
    ctx = _settings_ctx(request, 'envio_login')
    ctx['defaults'] = _LOGIN_EMAIL_DEFAULTS
    ctx['usuarios_lista'] = (
        User.objects
        .filter(is_active=True)
        .exclude(email='')
        .order_by('first_name', 'last_name', 'username')
        .values('id', 'first_name', 'last_name', 'username', 'email')
    )
    return render(request, 'accounts/settings_envio_login.html', ctx)


@login_required
def settings_envio_login_preview(request):
    """Devuelve el HTML renderizado del correo para la vista previa (POST)."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False}, status=403)
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    data = {k: request.POST.get(k, v) for k, v in _LOGIN_EMAIL_DEFAULTS.items()}
    html = _build_login_email_html(data, nombre_dest='[Nombre del usuario]')
    return JsonResponse({'html': html})


# ── Programas por aplicación (superuser) ─────────────────────────────
# <--- hecho por claude code (09-nov-2026): qué programas se ven en la Web, en la app de escritorio (.exe)
# y en la app móvil (APK). Lógica en core/canales.py; el bloqueo lo hace core.middleware.CanalAppMiddleware.
@login_required
def settings_canales(request):
    if not request.user.is_superuser:
        return redirect('settings_perfil')
    from constance import config as _cfg
    from core.programas import PROGRAMAS, ocultos as _ocultos_global
    from core.canales import CANALES, config_canales, canal_real, SESION_PRUEBA
    cfg = config_canales(_cfg)
    oc_global = _ocultos_global(_cfg)
    filas = [{**p,
              'global_oculto': p['key'] in oc_global,
              'canales': [{'key': c['key'], 'visible': p['key'] not in cfg[c['key']]} for c in CANALES]}
             for p in PROGRAMAS]
    resumen = [{**c, 'visibles': sum(1 for p in PROGRAMAS if p['key'] not in cfg[c['key']]),
                'total': len(PROGRAMAS)} for c in CANALES]
    ctx = _settings_ctx(request, 'canales')
    ctx.update({
        'canales':       CANALES,
        'canales_resumen': resumen,
        'filas':         filas,
        'canal_real':    canal_real(request),
        'canal_prueba':  request.session.get(SESION_PRUEBA) or '',
    })
    return render(request, 'accounts/settings_canales.html', ctx)


@login_required
@require_POST
def settings_canales_toggle(request):
    """Prende/apaga un programa en un canal (JSON). Autoguardado de la tabla."""
    if not request.user.is_superuser:
        return JsonResponse({'ok': False, 'error': 'Solo el superusuario.'}, status=403)
    from constance import config as _cfg
    from core.canales import guardar_canal, CANAL_LABEL
    from core.programas import POR_KEY
    canal = request.POST.get('canal', '')
    prog = request.POST.get('programa', '')
    visible = request.POST.get('visible') == '1'
    try:
        cfg = guardar_canal(_cfg, canal, prog, visible)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Canal o programa inválido.'}, status=400)
    return JsonResponse({'ok': True, 'canal': canal, 'programa': prog, 'visible': visible,
                         'msg': f"{POR_KEY[prog]['label']}: {'visible' if visible else 'oculto'} en {CANAL_LABEL[canal]}",
                         'visibles': len(POR_KEY) - len(cfg[canal])})


@login_required
@require_POST
def settings_canales_probar(request):
    """El superusuario ve el sistema como si entrara desde otro canal (solo en su sesión)."""
    if not request.user.is_superuser:
        return redirect('settings_perfil')
    from core.canales import CANAL_KEYS, SESION_PRUEBA
    canal = request.POST.get('canal', '')
    if canal in CANAL_KEYS:
        request.session[SESION_PRUEBA] = canal
    else:
        request.session.pop(SESION_PRUEBA, None)
    destino = request.POST.get('next') or ''
    if not destino.startswith('/') or destino.startswith('//'):
        destino = reverse('settings_canales')
    return redirect(destino)
