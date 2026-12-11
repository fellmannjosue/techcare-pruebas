# <--- hecho por claude code (11-dic-2026): evita la inyección de fórmulas en los Excel exportados
"""openpyxl convierte en FÓRMULA todo texto que empieza con '='; este helper los deja como texto."""


def neutralizar_formulas(obj):
    """Acepta un Workbook o un Worksheet; fuerza data_type 's' en fórmulas y textos."""
    hojas = obj.worksheets if hasattr(obj, 'worksheets') else [obj]
    for ws in hojas:
        for fila in ws.iter_rows():
            for c in fila:
                if c.data_type == 'f' or isinstance(c.value, str):
                    c.data_type = 's'
    return obj
