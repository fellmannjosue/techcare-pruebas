from django.urls import path
from django.shortcuts import redirect
from . import views

app_name = "inventario"

urlpatterns = [

    # ---------------------------------------------------------
    # DASHBOARD Y LISTADOS
    # ---------------------------------------------------------
    path("", views.dashboard, name="dashboard"),
    path("por_categoria/", views.inventario_por_categoria, name="inventario_por_categoria"),

    path("computadoras/", views.inventario_computadoras, name="inventario_computadoras"),
    path("computadoras/filtro/", views.computadoras_list, name="filtro_computadoras"),

    path("televisores/", views.inventario_televisores, name="inventario_televisores"),
    path("impresoras/", views.inventario_impresoras, name="inventario_impresoras"),
    path("routers/", views.inventario_routers, name="inventario_routers"),
    path("datashows/", views.inventario_datashows, name="inventario_datashows"),
    path("monitores/", views.inventario_monitores, name="inventario_monitores"),
    # <--- hecho por claude code (13-oct-2026): Inventario general
    path("general/", views.inventario_general, name="inventario_general"),
    path("general/<int:pk>/comentario/", views.item_general_comentario, name="item_general_comentario"),
    path("general/<int:pk>/eliminar/", views.item_general_eliminar, name="item_general_eliminar"),
    path("general/<int:pk>/pdf/", views.item_general_pdf, name="item_general_pdf"),
    path("general/<int:pk>/foto/", views.item_general_foto, name="item_general_foto"),   # <--- hecho por claude code (seguridad 05-nov-2026): la foto ya no va por /media/ (sin sesión)
    path("general/pdf/", views.item_general_pdf, name="item_general_pdf_todos"),
    path("general/excel/", views.item_general_excel, name="item_general_excel"),
    path("general/reporte.pdf", views.item_general_reporte_pdf, name="item_general_reporte_pdf"),   # <--- hecho por claude code (13-nov-2026): reporte general por tipo
    path("general/reporte.xlsx", views.item_general_reporte_excel, name="item_general_reporte_excel"),
    path("general/tipo-lote/", views.item_general_tipo_lote, name="item_general_tipo_lote"),   # <--- hecho por claude code (12-nov-2026)
    path("general/categoria/add/", views.categoria_general_add, name="categoria_general_add"),

    path("anio/pasar/", views.pasar_a_anio, name="pasar_a_anio"),   # <--- hecho por claude code (16-dic-2026): Confirmar equipos en un año
    path("registros/", views.inventario_registros, name="inventario_registros"),
    path("registros/excel/<str:categoria>/", views.exportar_excel_inventario, name="exportar_excel"),
    path("registros/pdf/<str:categoria>/", views.exportar_pdf_inventario, name="exportar_pdf"),  # <--- hecho por claude code (17-sep-2026)

    # ---------------------------------------------------------
    # PDF + QR
    # ---------------------------------------------------------
    path("download/<str:tipo>/<int:pk>/", views.download_model_pdf, name="download_model_pdf"),
    path("registros/qr/<str:tipo>/<int:pk>/", views.descargar_qr, name="descargar_qr"),

    # Atajo al menú principal
    # <--- hecho por claude code (seguridad 05-nov-2026): el namespace 'accounts' no existe (NoReverseMatch = 500 a todos); la URL del menú se llama 'menu'
    path("menu/", lambda req: redirect("menu"), name="menu"),

    # ---------------------------------------------------------
    # GET - Cargar formulario en MODAL (AJAX)
    # ---------------------------------------------------------
    path("computadora/get/<int:pk>/", views.get_computadora, name="get_computadora"),
    path("computadora/json/<int:pk>/", views.computadora_json, name="computadora_json"),
    path("televisor/get/<int:pk>/", views.get_televisor, name="get_televisor"),
    path("impresora/get/<int:pk>/", views.get_impresora, name="get_impresora"),
    path("router/get/<int:pk>/", views.get_router, name="get_router"),
    path("datashow/get/<int:pk>/", views.get_datashow, name="get_datashow"),
    path("monitor/get/<int:pk>/", views.get_monitor, name="get_monitor"),

    # ---------------------------------------------------------
    # UPDATE - Guardar cambios vía AJAX (POST)
    # ---------------------------------------------------------
    path("computadora/grupo/<int:pk>/", views.asignar_grupo_computadora, name="asignar_grupo_computadora"),
    path("computadora/grupo-bulk/", views.asignar_grupo_bulk, name="asignar_grupo_bulk"),
    path("televisor/categoria/<int:pk>/", views.asignar_categoria_televisor, name="asignar_categoria_televisor"),
    path("router/categoria/<int:pk>/", views.asignar_categoria_router, name="asignar_categoria_router"),
    path("impresora/categoria/<int:pk>/", views.asignar_categoria_impresora, name="asignar_categoria_impresora"),
    path("datashow/categoria/<int:pk>/", views.asignar_categoria_datashow, name="asignar_categoria_datashow"),
    path("monitor/categoria/<int:pk>/", views.asignar_categoria_monitor, name="asignar_categoria_monitor"),
    path("categoria-bulk/", views.asignar_categoria_bulk, name="asignar_categoria_bulk"),
    path("computadora/update/<int:pk>/", views.update_computadora, name="update_computadora"),
    path("televisor/update/<int:pk>/", views.update_televisor, name="update_televisor"),
    path("impresora/update/<int:pk>/", views.update_impresora, name="update_impresora"),
    path("router/update/<int:pk>/", views.update_router, name="update_router"),
    path("datashow/update/<int:pk>/", views.update_datashow, name="update_datashow"),
    path("monitor/update/<int:pk>/", views.update_monitor, name="update_monitor"),

    # ---------------------------------------------------------
    # DELETE - Eliminar vía AJAX
    # ---------------------------------------------------------
    path("computadora/delete/<int:pk>/", views.eliminar_computadora, name="delete_computadora"),
    path("televisor/delete/<int:pk>/", views.eliminar_televisor, name="delete_televisor"),
    path("impresora/delete/<int:pk>/", views.eliminar_impresora, name="delete_impresora"),
    path("router/delete/<int:pk>/", views.eliminar_router, name="delete_router"),
    path("datashow/delete/<int:pk>/", views.eliminar_datashow, name="delete_datashow"),
    path("monitor/delete/<int:pk>/", views.eliminar_monitor, name="delete_monitor"),
]
