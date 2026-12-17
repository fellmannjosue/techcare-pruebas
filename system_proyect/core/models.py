from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


# <!-- <--- hecho por claude code: modelo abstracto de auditoría reutilizable.
#      Agrega creado_por, modificado_por, fecha_creado y fecha_modificado
#      a cualquier modelo que herede de él. related_name='+' desactiva
#      la relación inversa para evitar conflictos entre modelos. -->
class AuditModel(models.Model):
    creado_por = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='+', verbose_name="Creado por"
    )
    modificado_por = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='+', verbose_name="Modificado por"
    )
    fecha_creado = models.DateTimeField(default=timezone.now, editable=False, verbose_name="Fecha de creación")
    fecha_modificado = models.DateTimeField(auto_now=True, verbose_name="Fecha de modificación")

    class Meta:
        abstract = True


class AuditLog(models.Model):
    """Registro de bajo nivel: capturado por triggers MySQL.
    Complementa a django-simple-history (que registra cambios vía ORM con usuario).
    Los triggers lo alimentan incluso ante SQL directo / migraciones / imports."""
    table_name = models.CharField("Tabla", max_length=100, db_index=True)
    operation  = models.CharField("Operación", max_length=10)  # INSERT UPDATE DELETE
    record_pk  = models.CharField("PK del registro", max_length=100, db_index=True)
    changed_at = models.DateTimeField("Fecha/hora", db_index=True)

    class Meta:
        db_table = 'core_audit_log'
        verbose_name = 'Audit log (trigger)'
        verbose_name_plural = 'Audit logs (trigger)'
        ordering = ['-changed_at']

    def __str__(self):
        return f'{self.operation} on {self.table_name} pk={self.record_pk}'


class Notificacion(models.Model):
    destinatario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notificaciones')
    mensaje = models.CharField(max_length=300)
    modulo = models.CharField(max_length=50)
    tipo = models.CharField(max_length=30, default='info')
    leida = models.BooleanField(default=False)
    fecha = models.DateTimeField(auto_now_add=True)
    extra = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ['-fecha']

    def __str__(self):
        return f'{self.destinatario} - {self.mensaje[:40]}'


class AnioSistema(models.Model):
    """<--- hecho por claude code (16-dic-2026): lista de años del sistema (Configuración → Años del sistema).
    Solo un año vigente a la vez. Nada se borra: un año se oculta (visible) o se cierra (cerrado)."""
    anio = models.PositiveSmallIntegerField('Año', unique=True)
    vigente = models.BooleanField('Vigente', default=False)
    visible = models.BooleanField('Visible en el selector', default=True)
    cerrado = models.BooleanField('Cerrado (solo lectura)', default=False)
    nota = models.CharField('Nota', max_length=200, blank=True, default='')
    actualizado_por = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    actualizado_en = models.DateTimeField('Actualizado', default=timezone.now)

    class Meta:
        ordering = ['-anio']
        verbose_name = 'Año del sistema'
        verbose_name_plural = 'Años del sistema'

    def __str__(self):
        return str(self.anio)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        from core import anio_sistema
        anio_sistema.invalidar()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        from core import anio_sistema
        anio_sistema.invalidar()
