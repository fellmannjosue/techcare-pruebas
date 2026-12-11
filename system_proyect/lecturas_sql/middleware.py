# <--- hecho por claude code (11-dic-2026): abre un rastreo por petición y, si la petición leyó de
# SQL Server, guarda UNA fila en la bitácora. Va ANTES de AuditoriaMiddleware: así la fila se
# escribe fuera de su rollback y también queda lo que lee el rol Auditoría.
import contextlib
import logging

from django.db import connections

from . import rastreo

log = logging.getLogger(__name__)


class LecturasSQLMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        aliases = rastreo.aliases_rastreados()
        if not aliases:
            return self.get_response(request)
        r, token = rastreo.iniciar()
        response = None
        try:
            with contextlib.ExitStack() as pila:
                for a in aliases:
                    pila.enter_context(connections[a].execute_wrapper(rastreo.envoltura_execute(a)))
                response = self.get_response(request)
            return response
        finally:
            rastreo.terminar(token)
            if r.consultas:
                try:
                    from .services import registrar_accion
                    registrar_accion(request, response, r)
                except Exception:
                    log.exception('lecturas_sql: no se pudo guardar la acción')
