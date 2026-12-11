# <--- hecho por claude code (11-dic-2026): bitácora de lecturas a SQL Server.
# Una fila por ACCIÓN (pantalla, petición o descarga que leyó de SQL Server), no por consulta.
# Las acciones idénticas seguidas (mismo usuario, ruta y tablas en 60 s) suman «repeticiones».
from django.conf import settings
from django.db import models

BASES = {
    'academico_real': 'Académico',
    'padres_sqlserver': 'Académico (copia Test2)',
    'zkbio_sqlserver': 'Reloj',
}


def nombre_base(alias):
    return BASES.get(alias, alias)


class LecturaSQL(models.Model):
    TIPOS = [('vista', 'Vista'), ('descarga', 'Descarga'), ('accion', 'Acción')]
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='+')
    username = models.CharField(max_length=150, blank=True)
    fecha = models.DateTimeField(db_index=True)
    ultima = models.DateTimeField()
    repeticiones = models.PositiveIntegerField(default=1)
    metodo = models.CharField(max_length=8)
    ruta = models.CharField(max_length=300)
    parametros = models.CharField(max_length=300, blank=True)
    vista = models.CharField(max_length=150, blank=True)
    programa = models.CharField(max_length=120, blank=True)
    tipo = models.CharField(max_length=10, choices=TIPOS, default='vista', db_index=True)
    bases = models.JSONField(default=list)
    consultas = models.PositiveIntegerField(default=0)
    filas = models.PositiveIntegerField(default=0)
    tiempo_ms = models.PositiveIntegerField(default=0)
    objetos = models.JSONField(default=dict)
    ip = models.GenericIPAddressField(null=True, blank=True)
    # Sin FK a propósito: la bitácora no depende de que la app «equipos» esté instalada.
    equipo_ref = models.PositiveIntegerField('Equipo (id en Equipos .exe)', null=True, blank=True)
    equipo_nombre = models.CharField('Equipo', max_length=100, blank=True)
    estado_http = models.PositiveSmallIntegerField(default=200)

    class Meta:
        verbose_name = 'Lectura a SQL Server'
        verbose_name_plural = 'Lecturas a SQL Server'
        ordering = ['-ultima', '-id']
        indexes = [models.Index(fields=['usuario', 'fecha'])]

    def __str__(self):
        return f'{self.username} · {self.programa or self.ruta} · {self.fecha:%d/%m/%Y %H:%M}'

    @property
    def bases_txt(self):
        return ', '.join(nombre_base(b) for b in self.bases)

    @property
    def objetos_orden(self):
        return sorted(self.objetos.items(), key=lambda kv: (-kv[1].get('filas', 0), kv[0]))


class ResumenLecturaDiario(models.Model):
    """Totales por usuario, día y base: base de los promedios de las alertas."""
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='+')
    fecha = models.DateField(db_index=True)
    base = models.CharField(max_length=40)
    acciones = models.PositiveIntegerField(default=0)
    descargas = models.PositiveIntegerField(default=0)
    filas = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = 'Resumen diario de lecturas'
        verbose_name_plural = 'Resúmenes diarios de lecturas'
        constraints = [models.UniqueConstraint(fields=['usuario', 'fecha', 'base'], name='lecturas_resumen_unico')]


class AlertaLectura(models.Model):
    TIPOS = [
        ('masiva', 'Lectura masiva fuera de lo normal'),
        ('fuera_horario', 'Descarga fuera de horario'),
        ('primera_base', 'Primera vez en una base'),
        ('muchas_descargas', 'Muchas descargas en un día'),
    ]
    tipo = models.CharField(max_length=20, choices=TIPOS)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='+')
    username = models.CharField(max_length=150, blank=True)
    base = models.CharField(max_length=40, blank=True)
    fecha = models.DateTimeField(db_index=True)
    dia = models.DateField(db_index=True)
    mensaje = models.CharField(max_length=300)
    lectura = models.ForeignKey(LecturaSQL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    revisada = models.BooleanField(default=False, db_index=True)
    revisada_por = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name='+')
    revisada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Alerta de lectura'
        verbose_name_plural = 'Alertas de lectura'
        ordering = ['revisada', '-fecha']


class ReglasAlertaLectura(models.Model):
    """Registro único con las reglas (las edita el superusuario en la pantalla)."""
    masiva_activa = models.BooleanField('Lectura masiva', default=True)
    masiva_factor = models.PositiveSmallIntegerField('Veces sobre su promedio', default=5)
    masiva_minimo = models.PositiveIntegerField('Mínimo de filas en el día', default=20000)
    horario_activa = models.BooleanField('Descarga fuera de horario', default=True)
    horario_desde = models.PositiveSmallIntegerField('Horario desde (hora)', default=7)
    horario_hasta = models.PositiveSmallIntegerField('Horario hasta (hora)', default=17)
    primera_activa = models.BooleanField('Primera vez en una base', default=True)
    descargas_activa = models.BooleanField('Muchas descargas en un día', default=False)
    descargas_maximo = models.PositiveSmallIntegerField('Descargas por día', default=20)

    class Meta:
        verbose_name = 'Reglas de alerta de lecturas'
        verbose_name_plural = 'Reglas de alerta de lecturas'

    @classmethod
    def actuales(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
