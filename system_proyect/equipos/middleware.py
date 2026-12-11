# <--- hecho por claude code (11-dic-2026): cuenta las PÁGINAS abiertas desde un equipo con el .exe.
# Solo GET de páginas HTML con sesión; nunca AJAX, estáticos ni el latido. Un fallo aquí nunca
# tumba la petición.
import logging

log = logging.getLogger(__name__)

_EXCLUIR = ('/static/', '/media/', '/equipos/api/', '/favicon', '/sw.js', '/core/api/',
            '/accounts/notificaciones', '/pwa')


class ActividadEquipoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            self._contar(request, response)
        except Exception:
            log.exception('equipos: no se pudo contar la actividad')
        return response

    def _contar(self, request, response):
        from .services import ENCABEZADO, contar_pagina, equipo_de_request
        if request.method != 'GET' or ENCABEZADO not in request.META:
            return
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return
        if getattr(request, 'tc_auditoria', False):
            return   # rol Auditoría: lo que mira no es actividad del equipo
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return
        if request.path.startswith(_EXCLUIR) or response.status_code != 200:
            return
        if 'text/html' not in (response.get('Content-Type') or ''):
            return
        eq = equipo_de_request(request)
        if eq is not None:
            contar_pagina(eq, user, request.path)
