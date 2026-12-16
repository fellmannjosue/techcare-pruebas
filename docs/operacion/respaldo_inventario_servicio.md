# Respaldo de Inventario y Servicio técnico

Estos dos módulos son **SOLO RESPALDO**: se exportan a un ZIP y se pueden restaurar, pero **no existe forma de limpiarlos ni borrarlos** desde esta herramienta (la limpieza se niega aunque el respaldo sea mixto o el manifiesto se manipule).

## Qué respalda

- **`inventario`**: todos los modelos de la app Inventario (computadoras, monitores, televisores, impresoras, routers, DataShow, inventario general, categorías y todos los catálogos) + su historial (`Historical*`) + las fotos (`ItemGeneral.foto`).
- **`servicio_tecnico`**: todos los modelos de la app Mantenimiento (fichas `MaintenanceRecord`, `FotoMantenimiento`, `TipoFalla`, maestros y grados) + su historial + las fotos y PDFs firmados (`prest_pdf`, `rep_pdf`, `firma_pdf`, fotos).
- No incluye `datashow` (reservas, apuntan a `inventario.DataShow`) ni `red` (se sincroniza con inventario): solo dependen de estos datos.

## Cómo crear el respaldo

Pesa cientos de MB, por eso solo se crea por comando (la pantalla Configuración → Respaldo y limpieza muestra la instrucción):

```bash
cd /home/admin2/techcare_project/system_proyect
../venv/bin/python manage.py respaldar_modulos inventario servicio_tecnico
```

El ZIP queda en `/home/admin2/backups/limpieza_modulos/` (mismo formato y carpeta que la web, permisos 664). El comando **solo lee** la base de datos y copia archivos; no borra nada.

## Cómo verificarlo

El comando corre `analizar()` sobre el ZIP al terminar y muestra tablas, registros y archivos (y los archivos que faltaban en disco). Además, en la pantalla el respaldo aparece con la etiqueta «Solo respaldo»; su botón **Restaurar** abre el análisis sin tocar nada. Si algún registro del ZIP chocara con otro ya existente por un campo único (`asset_id`, `record_id`, `codigo`, `token_firma`…), el análisis lo avisa antes de restaurar.

## Restaurar

Agrega únicamente los registros cuya llave primaria falta, todo o nada, sin pisar nada y sin reemplazar archivos. **Restaurar de verdad solo se prueba con `settings_test`** (SQLite en memoria), nunca contra producción:

```bash
DJANGO_SECRET_KEY=solo-pruebas ../venv/bin/python manage.py test core.tests_limpieza --settings=system_proyect.settings_test
```
