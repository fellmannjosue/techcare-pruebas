from django.db import models
from django.contrib.auth import get_user_model
from django.db.models.signals import post_save
from django.dispatch import receiver

User = get_user_model()


class RegistroAccesoQuerySet(models.QuerySet):
    def reales(self):
        """<--- hecho por claude code (24-nov-2026): sin los accesos de pruebas internas (no cuentan en totales ni gráficas)."""
        return self.filter(es_prueba=False)


class RegistroAcceso(models.Model):
    CIERRES = [('logout', 'Cerró sesión'), ('inactividad', 'Por inactividad')]
    usuario    = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='accesos')
    username   = models.CharField(max_length=150)
    ip         = models.GenericIPAddressField(null=True, blank=True)
    agente     = models.TextField(blank=True)
    fecha_hora = models.DateTimeField(auto_now_add=True)
    # <--- hecho por claude code (24-nov-2026): salida, duración y pruebas internas
    es_prueba  = models.BooleanField('Prueba interna', default=False, db_index=True,
                                     help_text='Acceso sin navegador o desde el propio servidor (pruebas). No cuenta en totales.')
    salida     = models.DateTimeField('Salida', null=True, blank=True)
    cierre     = models.CharField('Cómo salió', max_length=12, choices=CIERRES, blank=True, default='')
    ultima_actividad = models.DateTimeField('Última actividad', null=True, blank=True)

    objects = RegistroAccesoQuerySet.as_manager()

    @property
    def duracion(self):
        """timedelta hasta la salida o, si la sesión caducó sola, hasta la última actividad registrada."""
        fin = self.salida or self.ultima_actividad
        return (fin - self.fecha_hora) if fin and fin >= self.fecha_hora else None

    @property
    def duracion_txt(self):
        d = self.duracion
        if d is None:
            return ''
        m = int(d.total_seconds() // 60)
        return f'{m // 60} h {m % 60:02d} min' if m >= 60 else f'{m} min'

    class Meta:
        ordering = ['-fecha_hora']
        verbose_name = 'Registro de acceso'
        verbose_name_plural = 'Registros de acceso'

    def __str__(self):
        return f'{self.username} — {self.fecha_hora:%d/%m/%Y %H:%M}'


class IntentoFallido(models.Model):
    """<--- hecho por claude code (24-nov-2026): cada intento de inicio de sesión rechazado (nunca guarda la contraseña)."""
    MOTIVOS = [('clave', 'Contraseña incorrecta'), ('usuario', 'Usuario que no existe'),
               ('sin_rol', 'Sin rol para entrar'), ('inactivo', 'Cuenta desactivada'),
               ('cuenta_bloqueada', 'Cuenta bloqueada'), ('bloqueo_temporal', 'Bloqueo temporal'),
               ('bloqueo_ip', 'IP bloqueada')]
    username   = models.CharField('Usuario escrito', max_length=150, blank=True)
    usuario    = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='intentos_fallidos')
    motivo     = models.CharField(max_length=20, choices=MOTIVOS)
    ip         = models.GenericIPAddressField(null=True, blank=True)
    agente     = models.TextField(blank=True)
    fecha_hora = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'accounts_intento_fallido'
        ordering = ['-fecha_hora']
        verbose_name = 'Intento de acceso fallido'
        verbose_name_plural = 'Intentos de acceso fallidos'

    def __str__(self):
        return f'{self.username} — {self.get_motivo_display()} ({self.fecha_hora:%d/%m/%Y %H:%M})'


# <--- hecho por claude code (24-nov-2026): bitácoras de acceso IMBORRABLES. pre_delete corre también en
# queryset.delete() y en el admin, así que nadie (ni el superusuario) puede borrar una fila.
from django.db.models.signals import pre_delete
from django.db.models.deletion import ProtectedError


@receiver(pre_delete, sender=RegistroAcceso, dispatch_uid='tc_acceso_imborrable')
@receiver(pre_delete, sender=IntentoFallido, dispatch_uid='tc_intento_imborrable')
def _bitacora_imborrable(sender, instance, **kwargs):
    raise ProtectedError(f'{sender._meta.verbose_name_plural} es una bitácora de seguridad: no se puede borrar.', [instance])


class PerfilUsuario(models.Model):
    usuario            = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil')
    avatar             = models.ImageField(upload_to='avatars/', null=True, blank=True, verbose_name='Avatar')
    puede_ver_usuarios = models.BooleanField(
        'Puede gestionar usuarios/grupos', default=False,
        help_text='Permite a este usuario Staff ver y editar la sección Usuarios y Grupos en Settings.'
    )
    es_coord_maestro   = models.BooleanField(
        'Es coordinador-maestro', default=False,
        help_text='Activa el checkbox "Soy maestro" en el login para que este usuario pueda alternar entre dashboard de coordinador y maestro.'
    )
    # Bloqueo de acceso por intentos fallidos de login (5+ intentos → bloqueo total).
    login_bloqueado    = models.BooleanField('Acceso bloqueado', default=False)
    login_bloqueado_en = models.DateTimeField('Bloqueado el', null=True, blank=True)
    # <--- hecho por claude code: última versión cuyas novedades vio el usuario
    version_vista      = models.CharField('Última versión vista', max_length=20, blank=True, default='')
    # <--- hecho por claude code: portal nuevo del superusuario (toggle Nueva/Clásica).
    # Mientras esté en False (default) el sistema clásico funciona igual que hoy.
    prefer_new_ui      = models.BooleanField('Prefiere el portal nuevo', default=False)

    class Meta:
        verbose_name = 'Perfil de usuario'
        verbose_name_plural = 'Perfiles de usuario'

    def __str__(self):
        return f'Perfil de {self.usuario.username}'


@receiver(post_save, sender=User)
def crear_perfil_usuario(sender, instance, created, **kwargs):
    if created:
        PerfilUsuario.objects.get_or_create(usuario=instance)


class CoordPermiso(models.Model):
    """Permisos de edición/eliminación por módulo para coordinadores BL y Colegio."""
    user = models.OneToOneField(
        User, on_delete=models.CASCADE,
        related_name='coord_permiso', verbose_name='Usuario',
    )
    # Notas Mitad de Parcial
    notas_editar          = models.BooleanField('Notas – Editar',              default=False)
    notas_eliminar        = models.BooleanField('Notas – Eliminar',            default=False)
    notas_eliminar_hasta  = models.DateTimeField('Notas – Eliminar hasta',     null=True, blank=True)
    # Salidas Baño
    salidas_editar          = models.BooleanField('Salidas – Editar',            default=False)
    salidas_eliminar        = models.BooleanField('Salidas – Eliminar',          default=False)
    salidas_eliminar_hasta  = models.DateTimeField('Salidas – Eliminar hasta',   null=True, blank=True)
    # Agenda
    agenda_editar          = models.BooleanField('Agenda – Editar',             default=False)
    agenda_eliminar        = models.BooleanField('Agenda – Eliminar',           default=False)
    agenda_eliminar_hasta  = models.DateTimeField('Agenda – Eliminar hasta',    null=True, blank=True)
    # Dashboard Coordinador (reportes conducta)
    dashboard_editar          = models.BooleanField('Dashboard – Editar',          default=False)
    dashboard_eliminar        = models.BooleanField('Dashboard – Eliminar',        default=False)
    dashboard_eliminar_hasta  = models.DateTimeField('Dashboard – Eliminar hasta', null=True, blank=True)

    class Meta:
        db_table            = 'accounts_coord_permiso'
        verbose_name        = 'Permiso coordinador'
        verbose_name_plural = 'Permisos coordinadores'

    def __str__(self):
        return f'Permisos coord – {self.user}'


class DestinatarioEmail(models.Model):
    """Configura qué módulos le envían correo directamente a cada usuario."""
    user = models.OneToOneField(
        User, on_delete=models.CASCADE,
        related_name='destinatario_email',
        verbose_name='Usuario',
    )
    conducta_bl        = models.BooleanField('Conducta BL',               default=False)
    conducta_col       = models.BooleanField('Conducta Colegio',           default=False)
    progress_bl        = models.BooleanField('Progress BL',                default=False)
    notas_parcial_bl   = models.BooleanField('Notas Parcial BL',           default=False)
    notas_parcial_col  = models.BooleanField('Notas Parcial Colegio',      default=False)
    salidas_negro_col  = models.BooleanField('Salidas Negro – Colegio',    default=False)
    salidas_negro_bach = models.BooleanField('Salidas Negro – Bachillerato', default=False)
    salidas_negro_cfp  = models.BooleanField('Salidas Negro – CFP',          default=False)  # <--- hecho por claude code
    enfermeria         = models.BooleanField('Enfermería',                  default=False)
    tickets            = models.BooleanField('Tickets Soporte',             default=False)

    class Meta:
        db_table            = 'accounts_destinatario_email'
        verbose_name        = 'Destinatario de correo'
        verbose_name_plural = 'Destinatarios de correos'

    def __str__(self):
        return f'Correos → {self.user.username}'


# <--- hecho por claude code (seguridad): lista blanca de correos institucionales que
# PUEDEN convertirse en cuenta. Antes la lista vivía solo en el JS del registro y el
# servidor aceptaba cualquier @ana-hn.org; ahora se valida contra esta tabla. Editable
# desde el admin, así se controla exactamente qué correos existen.
class CorreoInstitucional(models.Model):
    correo = models.EmailField('Correo institucional', unique=True)
    nombre = models.CharField('Nombre (referencia)', max_length=120, blank=True, default='')
    activo = models.BooleanField('Habilitado para registro', default=True)
    # <--- hecho por claude code (17-nov-2026): área para clasificar la lista en Seguridad (vacío = automático por grupos)
    AREAS = [('dir', 'Dirección'), ('coord_bl', 'Coordinación BL'), ('coord_col', 'Coordinación Col'),
             ('bl', 'BL'), ('col', 'Col'), ('cfp', 'CFP'), ('admin', 'Admin'), ('pruebas', 'Pruebas'), ('otros', 'Otros')]
    area = models.CharField('Área', max_length=10, choices=AREAS, blank=True, default='')
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'accounts_correo_institucional'
        ordering = ['correo']
        verbose_name = 'Correo institucional permitido'
        verbose_name_plural = 'Correos institucionales permitidos'

    def __str__(self):
        return self.correo


# 2FA por correo: recuerda cuándo cada usuario verificó por última vez, para exigirlo
# de forma periódica según su rol (superusuario 15 días, staff 30, usuario 60).
class Verificacion2FA(models.Model):
    usuario = models.OneToOneField(get_user_model(), on_delete=models.CASCADE,
                                   related_name='verif_2fa')
    ultima_verificacion = models.DateTimeField(null=True, blank=True)
    # código pendiente (hash no hace falta: es de un solo uso y caduca en minutos)
    codigo = models.CharField(max_length=6, blank=True, default='')
    codigo_expira = models.DateTimeField(null=True, blank=True)
    intentos = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = 'accounts_verificacion_2fa'
        verbose_name = 'Verificación 2FA'
        verbose_name_plural = 'Verificaciones 2FA'

    def __str__(self):
        return f'2FA {self.usuario.username}'


class Suplantacion(models.Model):
    """<--- hecho por claude code (12-oct-2026): "Iniciar sesión como" (como el *Log in as* de Moodle), SOLO superusuario.
    Bitácora de cada vez que un superusuario entra a la cuenta de otro usuario: quién, a quién, desde dónde y cuánto duró."""
    superusuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='suplantaciones_hechas')
    usuario      = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='suplantaciones_recibidas')
    super_username = models.CharField(max_length=150)
    username     = models.CharField(max_length=150)
    ip           = models.GenericIPAddressField(null=True, blank=True)
    inicio       = models.DateTimeField(auto_now_add=True)
    fin          = models.DateTimeField(null=True, blank=True)
    cierre       = models.CharField(max_length=20, blank=True)   # volver / logout

    class Meta:
        ordering = ['-inicio']
        verbose_name = 'Inicio de sesión como otro usuario'
        verbose_name_plural = 'Inicios de sesión como otro usuario'

    def __str__(self):
        return f'{self.super_username} → {self.username} ({self.inicio:%d/%m/%Y %H:%M})'


class BitacoraEntorno(models.Model):
    """<--- hecho por claude code (06-nov-2026): bitácora de Configuración → Variables del sistema. NUNCA guarda valores."""
    ACCIONES = [('desbloqueo', 'Desbloqueó con su contraseña'), ('fallo', 'Contraseña incorrecta'),
                ('ver', 'Vio un valor'), ('editar', 'Editó'), ('agregar', 'Agregó'),
                ('deshabilitar', 'Deshabilitó'), ('habilitar', 'Habilitó'), ('probar', 'Probó conexión')]
    usuario = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, related_name='+')
    accion = models.CharField(max_length=15, choices=ACCIONES)
    variable = models.CharField(max_length=64, blank=True)
    resultado = models.CharField(max_length=200, blank=True)
    ip = models.CharField(max_length=45, blank=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'accounts_bitacora_entorno'
        ordering = ['-fecha']
        verbose_name = 'Bitácora de variables del sistema'
        verbose_name_plural = 'Bitácora de variables del sistema'

    def __str__(self):
        return f'{self.fecha:%Y-%m-%d %H:%M} {self.usuario} {self.accion} {self.variable}'


# <--- hecho por claude code (15-dic-2026): restablecimiento masivo de contraseñas por enlace (Configuración → Seguridad). Nunca se guarda ni se envía una contraseña.
class LoteRestablecimiento(models.Model):
    """Una corrida de restablecimiento masivo: quién la lanzó, con qué alcance y cuántos usuarios entraron."""
    creado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='lotes_restablecimiento')
    creado_por_nombre = models.CharField(max_length=150, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    alcance = models.CharField('Alcance', max_length=250, blank=True)
    incluye_superusuarios = models.BooleanField(default=False)
    base_url = models.CharField(max_length=200, blank=True)   # https://host:puerto con el que se arma el enlace del correo

    class Meta:
        db_table = 'accounts_lote_restablecimiento'
        ordering = ['-creado_en']
        verbose_name = 'Lote de restablecimiento de contraseñas'
        verbose_name_plural = 'Lotes de restablecimiento de contraseñas'

    def __str__(self):
        return f'Lote {self.pk} ({self.creado_en:%d/%m/%Y %H:%M})'

    def conteos(self):
        from django.db.models import Count
        d = {e: 0 for e, _ in RestablecimientoUsuario.ESTADOS}
        for r in self.items.values('estado').annotate(n=Count('id')):
            d[r['estado']] = r['n']
        d['total'] = sum(d.values())
        return d


class RestablecimientoUsuario(models.Model):
    """Un usuario dentro de un lote. Se guarda su usuario/correo como texto para conservar el registro aunque la cuenta cambie."""
    ESTADOS = [('pendiente', 'Pendiente'), ('enviado', 'Enviado'), ('error', 'Error'), ('completado', 'Completado')]
    lote = models.ForeignKey(LoteRestablecimiento, on_delete=models.CASCADE, related_name='items')
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='restablecimientos')
    username = models.CharField(max_length=150)
    correo = models.CharField(max_length=254)
    nombre = models.CharField(max_length=200, blank=True)
    estado = models.CharField(max_length=12, choices=ESTADOS, default='pendiente')
    creado_en = models.DateTimeField(auto_now_add=True)
    enviado_en = models.DateTimeField(null=True, blank=True)
    completado_en = models.DateTimeField(null=True, blank=True)
    intentos = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = 'accounts_restablecimiento_usuario'
        ordering = ['lote_id', 'username']
        verbose_name = 'Restablecimiento de contraseña (usuario)'
        verbose_name_plural = 'Restablecimientos de contraseña (usuarios)'

    def __str__(self):
        return f'{self.username} · {self.estado}'
