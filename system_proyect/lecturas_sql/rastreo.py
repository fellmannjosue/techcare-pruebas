# <--- hecho por claude code (11-dic-2026): rastreo de lecturas a SQL Server dentro de una petición.
# Se engancha una sola vez a la capa de conexión de Django:
#   - execute_wrapper en las conexiones de SQL Server → cuenta consultas, tiempo y tablas/procedimientos;
#   - los fetch* / iteración de CursorWrapper → cuentan las filas leídas.
# Solo mide mientras haya un «rastreo» activo (lo abre el middleware); fuera de una petición no
# hace nada. Nunca altera la consulta ni su resultado, y un fallo aquí jamás corta la consulta.
import contextvars
import re
import time

from django.conf import settings
from django.db.backends import utils as db_utils

_ACTUAL = contextvars.ContextVar('lecturas_sql_rastreo', default=None)
_OBJ = re.compile(r'\b(?:FROM|JOIN|EXEC(?:UTE)?|INTO|UPDATE)\s+((?:\[[^\]]+\]|[A-Za-z_#@][\w$#@]*)(?:\s*\.\s*(?:\[[^\]]+\]|[A-Za-z_][\w$#@]*)){0,3})',
                  re.IGNORECASE)
_RESERVADAS = {'select', 'where', 'values', 'set', 'openjson', 'string_split', 'dual'}
MAX_OBJETOS = 30


def aliases_rastreados():
    fijos = getattr(settings, 'LECTURAS_SQL_ALIASES', None)
    if fijos is not None:
        return set(fijos)
    return {a for a, c in settings.DATABASES.items() if 'mssql' in c.get('ENGINE', '')}


def objetos_de(sql):
    """Tablas y procedimientos que nombra una consulta (sin esquema ni corchetes)."""
    out = []
    for m in _OBJ.finditer(sql or ''):
        nombre = m.group(1).replace('[', '').replace(']', '').replace(' ', '').split('.')[-1]
        if nombre and nombre.lower() not in _RESERVADAS and not nombre.startswith(('@', '#')) and nombre not in out:
            out.append(nombre)
    return out


class Rastreo:
    def __init__(self):
        self.por_base = {}       # alias → {'consultas', 'filas', 'ms'}
        self.objetos = {}        # nombre → {'consultas', 'filas', 'base'}
        self._objeto_cursor = {}  # id(cursor) → (alias, nombre principal)

    @property
    def consultas(self):
        return sum(v['consultas'] for v in self.por_base.values())

    @property
    def filas(self):
        return sum(v['filas'] for v in self.por_base.values())

    @property
    def ms(self):
        return sum(v['ms'] for v in self.por_base.values())

    def consulta(self, alias, sql, ms, cursor):
        b = self.por_base.setdefault(alias, {'consultas': 0, 'filas': 0, 'ms': 0})
        b['consultas'] += 1
        b['ms'] += ms
        nombres = objetos_de(sql)
        for n in nombres:
            if n in self.objetos or len(self.objetos) < MAX_OBJETOS:
                o = self.objetos.setdefault(n, {'consultas': 0, 'filas': 0, 'base': alias})
                o['consultas'] += 1
        self._objeto_cursor[id(cursor)] = (alias, nombres[0] if nombres else '')

    def filas_leidas(self, cursor, n):
        alias, nombre = self._objeto_cursor.get(id(cursor), (None, ''))
        if alias is None:
            return
        self.por_base[alias]['filas'] += n
        if nombre in self.objetos:
            self.objetos[nombre]['filas'] += n


def iniciar():
    r = Rastreo()
    return r, _ACTUAL.set(r)


def terminar(token):
    _ACTUAL.reset(token)


def actual():
    return _ACTUAL.get()


def envoltura_execute(alias):
    """execute_wrapper para una conexión de SQL Server."""
    def _envolver(execute, sql, params, many, context):
        r = _ACTUAL.get()
        if r is None:
            return execute(sql, params, many, context)
        t0 = time.monotonic()
        try:
            return execute(sql, params, many, context)
        finally:
            try:
                r.consulta(alias, sql, int((time.monotonic() - t0) * 1000), context.get('cursor'))
            except Exception:
                pass
    return _envolver


def _contar(wrapper, n):
    r = _ACTUAL.get()
    if r is None or not n:
        return
    try:
        if wrapper.db.alias in r.por_base:
            r.filas_leidas(wrapper, n)
    except Exception:
        pass


def instalar():
    """Agrega a CursorWrapper los fetch* que cuentan filas (una sola vez por proceso)."""
    CW = db_utils.CursorWrapper
    if getattr(CW, '_lecturas_sql', False):
        return

    def fetchone(self):
        fila = self.db.wrap_database_errors(self.cursor.fetchone)()
        if fila is not None:
            _contar(self, 1)
        return fila

    def fetchmany(self, *a, **k):
        filas = self.db.wrap_database_errors(self.cursor.fetchmany)(*a, **k)
        _contar(self, len(filas) if filas else 0)
        return filas

    def fetchall(self):
        filas = self.db.wrap_database_errors(self.cursor.fetchall)()
        _contar(self, len(filas) if filas else 0)
        return filas

    iter_original = CW.__iter__

    def __iter__(self):
        for fila in iter_original(self):
            _contar(self, 1)
            yield fila

    CW.fetchone, CW.fetchmany, CW.fetchall, CW.__iter__ = fetchone, fetchmany, fetchall, __iter__
    CW._lecturas_sql = True
