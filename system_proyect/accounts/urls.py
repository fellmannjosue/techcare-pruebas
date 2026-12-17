from django.urls import path
from . import views, suplantar, views_entorno
from . import views_documentacion   # <--- hecho por claude code (09-nov-2026): Configuración → Documentación
from . import views_auditoria_rol   # <--- hecho por claude code (10-nov-2026): Configuración → Rol Auditoría
from . import views_anios   # <--- hecho por claude code (17-dic-2026): Configuración → Años del sistema
from . import views_restablecer  # <--- hecho por claude code (15-dic-2026): restablecimiento masivo por enlace
from . import recuperacion  # <--- hecho por claude code (09-nov-2026): recuperación de contraseña con límite y bitácora
from django.contrib.auth import views as auth_views

urlpatterns = [
    # Login principal (unificado)
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('iniciar-como/<int:pk>/', suplantar.confirmar, name='suplantar'),   # <--- hecho por claude code (12-oct-2026): solo superusuario
    path('iniciar-como/volver/', suplantar.volver, name='suplantar_volver'),
    path('maestro_logout/', views.maestro_logout, name='maestro_logout'),
    path('register/', views.register_maestro, name='register_maestro'),
    path('register/correos-disponibles/', views.correos_disponibles_json, name='correos_disponibles_json'),  # <--- hecho por claude code
    path('2fa/', views.verificar_2fa, name='verificar_2fa'),  # <--- hecho por claude code (seguridad)
    # ── Panel de Seguridad (superusuario) ──
    path('seguridad/',                 views.panel_seguridad,        name='panel_seguridad'),
    path('seguridad/toggle/',          views.seguridad_toggle,       name='seguridad_toggle'),
    path('seguridad/programa/toggle/', views.seguridad_programa_toggle, name='seguridad_programa_toggle'),  # <--- hecho por claude code (10-sep-2026)
    path('seguridad/correo/add/',      views.seguridad_correo_add,   name='seguridad_correo_add'),
    path('seguridad/correo/toggle/',   views.seguridad_correo_toggle,name='seguridad_correo_toggle'),
    path('seguridad/correo/area/',     views.seguridad_correo_area, name='seguridad_correo_area'),  # <--- hecho por claude code (17-nov-2026)
    path('seguridad/correo/masivo/',   views.seguridad_correo_masivo, name='seguridad_correo_masivo'),  # <--- hecho por claude code (17-nov-2026)
    path('seguridad/correo/del/',      views.seguridad_correo_del,   name='seguridad_correo_del'),
    path('seguridad/correos/export/<str:fmt>/', views.seguridad_correos_export, name='seguridad_correos_export'),
    path('seguridad/correos/import/',           views.seguridad_correos_import, name='seguridad_correos_import'),
    path('reenviar-bienvenida/', views.reenviar_bienvenida, name='reenviar_bienvenida'),
    path('usuarios-lista/', views.usuarios_lista_json, name='usuarios_lista_json'),
    path('menu/', views.menu_view, name='menu'),
    path('panel/', views.panel_general, name='panel_general'),
    path('panel-super/<str:grupo>/', views.panel_grupo, name='panel_grupo'),
    path('seleccion-rol/', views.seleccion_rol, name='seleccion_rol'),
    path('aplicar-rol/<str:rol>/', views.aplicar_rol, name='aplicar_rol'),

    # ── Account Settings ──────────────────────────────────────
    path('settings/',                                  views.settings_perfil,           name='settings_perfil'),
    path('settings/notificaciones/',                   views.settings_notificaciones,   name='settings_notificaciones'),
    path('settings/usuarios/',                         views.settings_usuarios,         name='settings_usuarios'),
    path('settings/usuarios/crear/',                   views.settings_usuario_crear,    name='settings_usuario_crear'),
    path('settings/usuarios/<int:pk>/editar/',         views.settings_usuario_editar,   name='settings_usuario_editar'),
    path('settings/usuarios/<int:pk>/eliminar/',       views.settings_usuario_eliminar,    name='settings_usuario_eliminar'),
    path('settings/usuarios/<int:pk>/toggle-perms/',  views.settings_usuario_toggle_perms, name='settings_usuario_toggle_perms'),
    path('settings/grupos/',                           views.settings_grupos,           name='settings_grupos'),
    path('settings/grupos/crear/',                     views.settings_grupo_crear,      name='settings_grupo_crear'),
    path('settings/grupos/<int:pk>/editar/',           views.settings_grupo_editar,     name='settings_grupo_editar'),
    path('settings/grupos/<int:pk>/eliminar/',         views.settings_grupo_eliminar,   name='settings_grupo_eliminar'),
    path('settings/grupos/<int:pk>/usuarios/',         views.settings_grupo_usuarios,        name='settings_grupo_usuarios'),
    path('settings/usuarios/asignar-grupos/',          views.settings_usuarios_asignar_grupos, name='settings_usuarios_asignar_grupos'),
    path('settings/actividad/',                        views.settings_actividad,        name='settings_actividad'),
    path('settings/logs/',                             views.settings_logs,             name='settings_logs'),
    # <--- hecho por claude code (06-nov-2026): Configuración → Variables del sistema (.env), solo superusuario
    path('settings/variables/',                        views_entorno.settings_entorno,     name='settings_entorno'),
    path('settings/variables/desbloquear/',            views_entorno.entorno_desbloquear,  name='entorno_desbloquear'),
    path('settings/variables/ver/',                    views_entorno.entorno_ver,          name='entorno_ver'),
    path('settings/variables/guardar/',                views_entorno.entorno_guardar,      name='entorno_guardar'),
    path('settings/variables/probar/',                 views_entorno.entorno_probar,       name='entorno_probar'),
    path('settings/codigo/',                           views.settings_codigo,           name='settings_codigo'),   # <--- hecho por claude code (16-oct-2026)
    path('settings/sin-conexion/',                     views.settings_offline,          name='settings_offline'),   # <--- hecho por claude code (13-nov-2026): modo sin conexión (beta)
    path('settings/limpieza/',                         views.settings_limpieza,         name='settings_limpieza'),   # <--- hecho por claude code (13-nov-2026): respaldo JSON general + limpieza de módulos
    path('settings/limpieza/descargar/',               views.settings_limpieza_descargar, name='settings_limpieza_descargar'),
    path('settings/limpieza/analizar/',                views.settings_limpieza_analizar, name='settings_limpieza_analizar'),   # <--- hecho por claude code (07-dic-2026): restaurar
    path('settings/logs/api/',                         views.settings_logs_api,         name='settings_logs_api'),
    path('settings/auditoria/',                        views.settings_auditoria,        name='settings_auditoria'),
    path('settings/correos/',                          views.settings_correos,          name='settings_correos'),
    path('settings/correos/smtp/',                     views.settings_correos_smtp,          name='settings_correos_smtp'),
    path('settings/correos/test/',                     views.settings_correos_test,          name='settings_correos_test'),
    path('settings/correos/modulo/test/',              views.settings_correos_modulo_test,      name='settings_correos_modulo_test'),
    path('settings/correos/notif/toggle/',             views.settings_correos_notif_toggle,     name='settings_correos_notif_toggle'),
    path('settings/correos/envio-login/',              views.settings_envio_login,         name='settings_envio_login'),
    path('settings/correos/envio-login/preview/',      views.settings_envio_login_preview, name='settings_envio_login_preview'),
    path('settings/conducta/coordinadores/',                    views.settings_coordinadores,            name='settings_coordinadores'),
    path('settings/conducta/coordinadores/<int:pk>/eliminar/',  views.settings_coordinador_eliminar,     name='settings_coordinador_eliminar'),
    path('settings/conducta/notificaciones/',                   views.settings_notificaciones_conducta,  name='settings_notificaciones_conducta'),
    path('settings/conducta/notificaciones/<int:pk>/eliminar/', views.settings_notificacion_eliminar,    name='settings_notificacion_eliminar'),
    path('settings/conducta/roles/',                            views.settings_roles,                    name='settings_roles'),
    # <--- hecho por claude code (09-nov-2026): programas por aplicación (Web / .exe / APK)
    path('settings/canales/',          views.settings_canales,        name='settings_canales'),
    path('settings/anios/', views_anios.settings_anios, name='settings_anios'),   # <--- hecho por claude code (17-dic-2026)
    path('settings/anios/guardar/', views_anios.settings_anios_guardar, name='settings_anios_guardar'),
    path('settings/restablecer/', views_restablecer.settings_restablecer, name='settings_restablecer'),   # <--- hecho por claude code (15-dic-2026)
    path('settings/restablecer/lote/<int:pk>/', views_restablecer.settings_restablecer_lote, name='settings_restablecer_lote'),
    path('settings/restablecer/sin-envio.xlsx', views_restablecer.settings_restablecer_sin_envio, name='settings_restablecer_sin_envio'),
    path('restablecer/<uidb64>/<token>/', views_restablecer.RestablecerConfirmView.as_view(), name='restablecer_confirm'),
    path('settings/auditoria-rol/',views_auditoria_rol.settings_auditoria_rol, name='settings_auditoria_rol'),   # <--- hecho por claude code (10-nov-2026)
    path('settings/documentacion/',    views_documentacion.settings_documentacion, name='settings_documentacion'),   # <--- hecho por claude code (09-nov-2026)
    path('settings/documentacion/pdf/', views_documentacion.settings_documentacion_pdf, name='settings_documentacion_pdf'),   # <--- hecho por claude code (10-nov-2026)
    path('settings/canales/toggle/',   views.settings_canales_toggle, name='settings_canales_toggle'),
    path('settings/canales/probar/',   views.settings_canales_probar, name='settings_canales_probar'),
    path('settings/datashow/',                                  views.settings_datashow,                 name='settings_datashow'),  # <--- hecho por claude code (03-nov-2026): asignar grupo "datashow" con checkboxes
    path('settings/reloj/permisos/',                            views.settings_reloj_permisos,           name='settings_reloj_permisos'),
    path('settings/coordinadores/permisos/',                    views.settings_coord_permisos,           name='settings_coord_permisos'),
    path('mantenimiento-modo/',                                 views.mantenimiento_modo,                name='mantenimiento_modo'),
    path('settings/desbloqueos/',                               views.settings_desbloqueos,              name='settings_desbloqueos'),
    path('settings/desbloqueos/desbloquear/',                   views.desbloquear_usuario,               name='desbloquear_usuario'),

    # Recuperación de contraseña (vistas estándar de Django)
    path('password_reset/', recuperacion.PasswordResetLimitadoView.as_view(
        template_name='accounts/password_reset_form.html',
        email_template_name='accounts/password_reset_email.txt',
        subject_template_name='accounts/password_reset_subject.txt',
    ), name='password_reset'),
    path('password_reset/done/', auth_views.PasswordResetDoneView.as_view(
        template_name='accounts/password_reset_done.html',
    ), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', recuperacion.PasswordResetConfirmRegistradoView.as_view(
        template_name='accounts/password_reset_confirm.html',
    ), name='password_reset_confirm'),
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(
        template_name='accounts/password_reset_complete.html',
    ), name='password_reset_complete'),
]
