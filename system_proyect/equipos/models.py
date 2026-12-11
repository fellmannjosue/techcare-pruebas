# <--- hecho por claude code (11-dic-2026): equipos con el .exe de TechCare.
# Solo se escribe en TRANSICIONES (eventos) y en contadores agregados (actividad):
# nunca una fila por latido ni por petición (lección del historial de CFP).
import datetime

from django.conf import settings
from django.db import models
from django.utils import timezone

EN_LINEA_MIN = 7   # sin latido en 7 min (el .exe late cada 5) = apagado/cerrado


class Equipo(models.Model):
    equipo_id = models.UUIDField('Identificador del equipo', unique=True)
    hostname = models.CharField('Nombre del equipo', max_length=100, blank=True)
    usuario_windows = models.CharField('Usuario de Windows', max_length=100, blank=True)
    ips_locales = models.JSONField('IPs locales', default=list, blank=True)
    macs = models.JSONField('MAC', default=list, blank=True)
    so = models.CharField('Sistema operativo', max_length=100, blank=True)
    version_app = models.CharField('Versión del .exe', max_length=30, blank=True)
    ip_vista = models.GenericIPAddressField('IP vista por el servidor', null=True, blank=True)
    primera_vez = models.DateTimeField('Primera vez', auto_now_add=True)
    ultima_vez = models.DateTimeField('Último latido', null=True, blank=True)
    abierta = models.BooleanField('App abierta', default=False)
    alias = models.CharField('Alias', max_length=100, blank=True)
    ubicacion = models.CharField('Ubicación', max_length=150, blank=True)
    usuario_actual = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                       on_delete=models.SET_NULL, related_name='+',
                                       verbose_name='Usuario en TechCare')
    usuario_actual_desde = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Equipo'
        verbose_name_plural = 'Equipos'
        ordering = ['alias', 'hostname']

    def __str__(self):
        return self.alias or self.hostname or str(self.equipo_id)[:8]

    @property
    def nombre(self):
        return str(self)

    @property
    def en_linea(self):
        if not (self.abierta and self.ultima_vez):
            return False
        return timezone.now() - self.ultima_vez < datetime.timedelta(minutes=EN_LINEA_MIN)

    @property
    def ip_principal(self):
        return self.ips_locales[0] if self.ips_locales else ''

    @property
    def mac_principal(self):
        return self.macs[0] if self.macs else ''


class EventoEquipo(models.Model):
    TIPOS = [
        ('abierta', 'Abrió TechCare'),
        ('cerrada', 'Cerró TechCare'),
        ('login', 'Inició sesión'),
        ('logout', 'Cerró sesión'),
        ('cambio_ip', 'Cambió de IP'),
        ('cambio_version', 'Cambió de versión'),
        ('cambio_usuario_windows', 'Cambió el usuario de Windows'),
        ('registro', 'Equipo nuevo'),
    ]
    equipo = models.ForeignKey(Equipo, on_delete=models.PROTECT, related_name='eventos')
    tipo = models.CharField(max_length=30, choices=TIPOS)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='+')
    fecha = models.DateTimeField(auto_now_add=True, db_index=True)
    detalle = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = 'Evento de equipo'
        verbose_name_plural = 'Eventos de equipos'
        ordering = ['-fecha', '-id']

    def __str__(self):
        return f'{self.equipo} · {self.get_tipo_display()} · {self.fecha:%d/%m/%Y %H:%M}'


class ActividadEquipo(models.Model):
    equipo = models.ForeignKey(Equipo, on_delete=models.PROTECT, related_name='actividad')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name='+')
    fecha = models.DateField(db_index=True)
    programa = models.CharField(max_length=40)
    programa_label = models.CharField(max_length=120, blank=True)
    paginas = models.PositiveIntegerField(default=0)
    primera = models.DateTimeField(null=True, blank=True)
    ultima = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Actividad de equipo'
        verbose_name_plural = 'Actividad de equipos'
        ordering = ['-fecha', 'programa']
        constraints = [models.UniqueConstraint(fields=['equipo', 'usuario', 'fecha', 'programa'],
                                               name='equipos_actividad_unica')]

    def __str__(self):
        return f'{self.equipo} · {self.fecha} · {self.programa}'
