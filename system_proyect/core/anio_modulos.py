"""<--- hecho por claude code (16-dic-2026): módulos y su relación con el año global. UN solo lugar: al conectar un módulo,
cambiar su estado aquí y aparece actualizado en la ventana «Años del sistema» (solo informativo)."""
CONECTADO, PENDIENTE, EXCEPCION = 'conectado', 'pendiente', 'excepcion'

MODULOS_ANIO = [
    # (módulo, estado, nota)
    ('Servicio técnico (fichas)', CONECTADO, 'Filtra por el año elegido; los préstamos abiertos de años anteriores siguen visibles.'),
    ('Inventario de equipos', CONECTADO, 'Cada año se «pasa» equipo por equipo (Confirmar equipos).'),
    ('Reloj · compensatorio', PENDIENTE, ''),
    ('Conducta', PENDIENTE, ''),
    ('Notas (mitad de parcial)', PENDIENTE, ''),
    ('Ingresos de notas', PENDIENTE, ''),
    ('Salidas al baño', PENDIENTE, ''),
    ('CFP', PENDIENTE, ''),
    ('Agendas', PENDIENTE, ''),
    ('Tickets', PENDIENTE, ''),
    ('Enfermería', PENDIENTE, ''),
    ('DataShow', PENDIENTE, ''),
    ('Gestión de Desarrollo', PENDIENTE, ''),
    ('Mantenimiento mecánico', PENDIENTE, 'Diésel y similares: excepción «siempre visible» (se ve el 2026 aunque cambie el año).'),
    ('Inventario General', EXCEPCION, 'Excepción permanente: no cambia con el año ni se limpia.'),
]
ETIQUETAS = {CONECTADO: ('Conectado', 'green'), PENDIENTE: ('Pendiente', 'yellow'), EXCEPCION: ('Excepción permanente', 'azure')}


def para_plantilla():
    return [{'modulo': m, 'estado': e, 'etiqueta': ETIQUETAS[e][0], 'color': ETIQUETAS[e][1], 'nota': n}
            for m, e, n in MODULOS_ANIO]
