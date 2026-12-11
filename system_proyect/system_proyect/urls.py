# system_proyect/urls.py

from django.contrib import admin
from django.urls import path, include
from django.shortcuts import redirect
from django.conf import settings
from django.conf.urls.static import static
from accounts import views as accounts_views
from core.admin_auto import registrar_faltantes   # <--- hecho por claude code (16-oct-2026)
registrar_faltantes()   # todo modelo propio sin admin.py aparece en /admin/ (antes de admin.site.urls)

urlpatterns = [

    path('sw.js', accounts_views.pwa_service_worker, name='pwa_sw'),
    path('offline/', accounts_views.pwa_offline, name='pwa_offline'),

    # ──────────────────────────────────────────────────────────────────────────
    # 1) Ruta raíz: redirige al login
    # ──────────────────────────────────────────────────────────────────────────
    path('', lambda request: redirect('/accounts/login/')),

    # ──────────────────────────────────────────────────────────────────────────
    # 2) Admin de Django
    # ──────────────────────────────────────────────────────────────────────────
    path('asistente/', include(('asistente.urls', 'asistente'), namespace='asistente')),  # <--- hecho por claude code (26-oct-2026; producción 06-nov-2026): asistente IA
    path('admin/', admin.site.urls),
    path('core/', include('core.urls')),

    # ──────────────────────────────────────────────────────────────────────────
    # 3) Autenticación y perfil de usuario
    # ──────────────────────────────────────────────────────────────────────────
    path('accounts/', include('accounts.urls')),

    # ──────────────────────────────────────────────────────────────────────────
    # 4) Módulos principales de la aplicación
    # ──────────────────────────────────────────────────────────────────────────
    path('tickets/',       include('tickets.urls')),
    path('inventario/',    include('inventario.urls')),
    path('mantenimiento/', include(('mantenimiento.urls', 'mantenimiento'), namespace='mantenimiento')),
    path('servicio-tecnico/', include(('servicio_tecnico.urls', 'servicio_tecnico'), namespace='servicio_tecnico')),
    path('mantenimiento-mecanico/', include(('mantenimiento_mecanico.urls', 'mantenimiento_mecanico'), namespace='mantenimiento_mecanico')),   # <--- hecho por claude code (01-oct-2026)   # <--- hecho por claude code (28-sep-2026)
    path('mantenimiento-vehiculos/', include(('mantenimiento_mecanico.urls_vehiculos', 'vehiculos'), namespace='vehiculos')),   # <--- hecho por claude code (12-oct-2026): ventana aparte
    path('datashow/', include(('datashow.urls', 'datashow'), namespace='datashow')),   # <--- hecho por claude code (03-nov-2026): Solicitud de DataShow

    # ──────────────────────────────────────────────────────────────────────────
    # 5) Módulos agro-sanitarios y de salud
    # ──────────────────────────────────────────────────────────────────────────
    path('enfermeria/',      include(('enfermeria.urls', 'enfermeria'), namespace='enfermeria')),

    # ──────────────────────────────────────────────────────────────────────────
    # 6) Patrocinios
    # ──────────────────────────────────────────────────────────────────────────
    path('sponsors/', include('sponsors.urls')),


    # ──────────────────────────────────────────────────────────────────────────
    # 8) Módulo de Conducta 
    # ──────────────────────────────────────────────────────────────────────────
    path('conducta/', include('conducta.urls')),
    path('agendas/',  include(('agendas.urls', 'agendas'), namespace='agendas')),
    path('moodle-upload/', include(('moodle_upload.urls', 'moodle_upload'), namespace='moodle_upload')),   # <--- hecho por claude code (15-oct-2026)
    # <--- hecho por claude code: Gestión de Desarrollo (requerimientos y proyectos)
    path('desarrollo/', include(('desarrollo.urls', 'desarrollo'), namespace='desarrollo')),
    path('equipos/', include(('equipos.urls', 'equipos'), namespace='equipos')),  # <--- hecho por claude code (11-dic-2026): equipos con el .exe
    path('lecturas-sql/', include(('lecturas_sql.urls', 'lecturas_sql'), namespace='lecturas_sql')),  # <--- hecho por claude code (11-dic-2026): bitácora de lecturas a SQL Server
    path('red/', include(('red.urls', 'red'), namespace='red')),  # <--- hecho por claude code: ANA Network Manager
    # ──────────────────────────────────────────────────────────────────────────
    # 8) Módulo de reloj
    # ──────────────────────────────────────────────────────────────────────────
    path('reloj/', include('reloj.urls')),

    # ──────────────────────────────────────────────────────────────────────────
    # 9) Módulo de calculadoras
    # ──────────────────────────────────────────────────────────────────────────
    path('calculadoras/', include('calculadoras.urls')),

    path('cfp/', include(('cfp.urls', 'cfp'), namespace='cfp')),

    path('notas-parcial/', include('notas_parcial.urls')),

    # ──────────────────────────────────────────────────────────────────────────
    # 11) Inventario y Mantenimiento de Cámaras
    # ──────────────────────────────────────────────────────────────────────────
    path('inventario-camaras/', include(('inventario_camaras.urls', 'inventario_camaras'), namespace='inventario_camaras')),
    # <--- hecho por claude code: portal nuevo del superusuario
    path('portal/', include('portal_super.urls')),

    # Apps en construcción (solo superuser)
    # <--- hecho por claude code: 'atencion-padres' y 'camaras' eliminadas (no se usaban)
    path('salidas-bano/',    include(('salidas_bano.urls',    'salidas_bano'),    namespace='salidas_bano')),
    path('ingresos-notas/',  include(('ingresos_notas.urls',  'ingresos_notas'),  namespace='ingresos_notas')),  # <--- hecho por claude code
]

# <--- hecho por claude code: sirve archivos de media (imágenes subidas por usuarios)
# en modo desarrollo (DEBUG=True). Necesario para que las evidencias sean accesibles
# en el template vía {{ ev.imagen.url }}.
# En producción nginx debe tener un location /media/ apuntando a MEDIA_ROOT.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
