"""<--- hecho por claude code (16-dic-2026): selector de año de Servicio técnico (mantenimiento/anio.py)."""
import datetime
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, RequestFactory

from mantenimiento import anio as anio_lib
from mantenimiento.models import MaintenanceRecord
from mantenimiento.views import _siguiente_record_id_prefijo, PREFIJO_PRESTAMO

HOY = datetime.date(2027, 3, 10)   # «hoy» simulado: ya estamos en 2027
KW = {'SERVER_NAME': 'servicios.ana-hn.org'}


def _ficha(rid, tipo, fecha, status='Completado', **extra):
    return MaintenanceRecord.objects.create(record_id=rid, tipo_equipo=tipo, date=fecha, status=status, **extra)


class AnioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.su = User.objects.create_superuser('root', 'r@ana-hn.org', 'x')
        cls.r26 = _ficha('ANAMAESCTRL-001', 'control', datetime.date(2026, 5, 4))
        cls.r26b = _ficha('ANAMAESCTRL-002', 'control', datetime.date(2026, 6, 4), status='Pendiente')
        cls.p26_abierto = _ficha('ANAMAESPRE-001', 'prestamo', datetime.date(2026, 11, 2), status='En Proceso')
        cls.p26_devuelto = _ficha('ANAMAESPRE-002', 'prestamo', datetime.date(2026, 11, 3), status='Completado')
        cls.r27 = _ficha('ANAMAESCTRL-003', 'control', datetime.date(2027, 2, 1))

    def setUp(self):
        from django.core.cache import cache
        cache.clear()   # <--- hecho por claude code (17-dic-2026): la caché de años no se deshace con la BD de cada prueba
        self.client.force_login(self.su)
        # solo se simula el año actual (parchar timezone.now caducaría la sesión de prueba y daría 302 al login)
        p = patch('mantenimiento.anio.anio_actual', return_value=2027)
        p.start()
        self.addCleanup(p.stop)

    def test_leer_anio_valida(self):
        rf = RequestFactory()
        self.assertEqual(anio_lib.leer_anio(rf.get('/?anio=2026')), 2026)
        for malo in ('abc', '²²²²', '1999', '2099', '20', ''):
            self.assertEqual(anio_lib.leer_anio(rf.get('/', {'anio': malo})), 2027, malo)
        self.assertEqual(anio_lib.leer_anio(rf.get('/')), 2027)

    def test_anios_disponibles(self):
        self.assertEqual(anio_lib.anios_disponibles(), [2028, 2027, 2026])

    def test_pagina_por_tipo_filtra_por_anio(self):
        r = self.client.get('/mantenimiento/control/?anio=2026', **KW)
        self.assertEqual(r.status_code, 200, getattr(r, 'url', ''))
        self.assertEqual(r.context['kpi_total'], 2)
        self.assertEqual(r.context['anio'], 2026)
        r = self.client.get('/mantenimiento/control/?anio=2027', **KW)   # 2027 (el año ahora persiste en la sesión)
        self.assertEqual(r.context['kpi_total'], 1)
        self.assertContains(r, 'data-anio-selector')

    def test_anio_nuevo_en_blanco(self):
        MaintenanceRecord.objects.filter(date__year=2027).delete()
        r = self.client.get('/mantenimiento/control/', **KW)
        self.assertEqual(r.context['kpi_total'], 0)

    def test_prestamo_abierto_de_2026_visible_en_2027(self):
        r = self.client.get('/mantenimiento/prestamos/', **KW)
        ids = [x.record_id for x in r.context['records_pre']]
        self.assertEqual(ids, ['ANAMAESPRE-001'])   # el abierto sí, el devuelto no
        self.assertEqual(r.context['records_pre'][0].de_anio, 2026)
        self.assertContains(r, 'de 2026')
        # en 2026 aparecen los dos, sin marca
        r = self.client.get('/mantenimiento/prestamos/?anio=2026', **KW)
        self.assertEqual(len(r.context['records_pre']), 2)
        self.assertIsNone(r.context['records_pre'][0].de_anio)

    def test_hub_filtra_y_conserva_pendientes(self):
        r = self.client.get('/servicio-tecnico/', **KW)
        self.assertEqual(r.status_code, 200)
        fichas = {x['t']: x['n'] for x in r.context['fichas_control']}
        self.assertEqual(fichas['Control de equipos'], 1)
        # pendientes vivos: control 2026 pendiente + préstamo abierto 2026
        kp = {k['t']: k['v'] for k in r.context['kpis']}
        self.assertEqual(kp['Pendientes / en proceso'], 2)
        self.assertTrue(any('de años anteriores' in a['s'] for a in r.context['alertas']))
        r = self.client.get('/servicio-tecnico/?anio=2026', **KW)
        fichas = {x['t']: x['n'] for x in r.context['fichas_control']}
        self.assertEqual(fichas['Control de equipos'], 2)
        self.assertTrue(all(x['url'].endswith('?anio=2026') for x in r.context['fichas_control']))
        self.assertEqual([x.record_id for x in r.context['recientes']][0], 'ANAMAESPRE-002')

    def test_reporte_excel_por_anio(self):
        from io import BytesIO
        from openpyxl import load_workbook
        # Control no tiene Excel (solo PDF): se usa Préstamos. 2026 = 2 préstamos; 2027 = solo el abierto de 2026 (arrastrado)
        r = self.client.get('/mantenimiento/reporte/prestamo.xlsx?anio=2026', **KW)
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(BytesIO(r.content)).active
        self.assertIn('2026', ws['A1'].value)
        filas_2026 = ws.max_row
        r = self.client.get('/mantenimiento/reporte/prestamo.xlsx?anio=2027', **KW)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(filas_2026 - load_workbook(BytesIO(r.content)).active.max_row, 1)

    def test_sin_control_cuenta_cualquier_anio(self):
        from inventario.models import Computadora
        c = Computadora.objects.create(asset_id='IDANAPC001', modelo='m', serie='s', ip='10.0.0.1', asignado_a='x',
                                       area='a', grado='g', fecha_instalado=datetime.date(2025, 1, 1))
        _ficha('ANAMAESCTRL-009', 'control', datetime.date(2026, 5, 4), computadora=c)   # control solo en 2026
        r = self.client.get('/servicio-tecnico/', **KW)   # viendo 2027
        self.assertEqual(r.status_code, 200)
        self.assertFalse(any('sin Control de equipo' in a['t'] for a in r.context['alertas']))

    def test_correlativo_no_se_reinicia(self):
        self.assertEqual(_siguiente_record_id_prefijo(PREFIJO_PRESTAMO), 'ANAMAESPRE-003')

    def test_ficha_por_id_funciona_en_cualquier_anio(self):
        r = self.client.get(f'/mantenimiento/download/{self.r26.pk}/', **KW)
        self.assertNotEqual(r.status_code, 404)

    # ── año GLOBAL (sesión) ── <--- hecho por claude code (16-dic-2026)
    def test_anio_persiste_en_la_sesion(self):
        self.client.get('/mantenimiento/control/?anio=2026', **KW)
        r = self.client.get('/mantenimiento/control/', **KW)   # sin parámetro: sigue en 2026
        self.assertEqual(r.context['anio'], 2026)
        self.assertEqual(r.context['kpi_total'], 2)
        r = self.client.get('/servicio-tecnico/', **KW)
        self.assertEqual(r.context['anio'], 2026)
        self.assertEqual(r.context['tc_anio'], 2026)
        self.assertFalse(r.context['tc_anio_es_actual'])
        self.assertContains(r, 'data-tc-anio')
        # ?anio= igual al actual vuelve al año actual y también persiste
        self.client.get('/mantenimiento/control/?anio=2027', **KW)
        self.assertEqual(self.client.get('/mantenimiento/control/', **KW).context['anio'], 2027)

    def test_endpoint_global_guarda_el_anio(self):
        r = self.client.post('/core/anio/', {'anio': '2026'}, **KW)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {'ok': True, 'anio': 2026})
        self.assertEqual(self.client.session['tc_anio'], 2026)
        self.assertEqual(self.client.get('/mantenimiento/control/', **KW).context['anio'], 2026)
        self.assertEqual(self.client.get('/core/anio/', **KW).status_code, 405)

    def test_anio_invalido_se_ignora(self):
        self.client.post('/core/anio/', {'anio': '2026'}, **KW)
        for malo in ('abc', '²²²²', '1999', '2099', ''):
            self.assertEqual(self.client.post('/core/anio/', {'anio': malo}, **KW).status_code, 400, malo)
            self.assertEqual(self.client.get('/mantenimiento/control/', {'anio': malo}, **KW).context['anio'], 2026, malo)
        self.assertEqual(self.client.session['tc_anio'], 2026)

    def test_inventario_comparte_el_anio(self):
        self.client.post('/core/anio/', {'anio': '2026'}, **KW)
        r = self.client.get('/inventario/computadoras/', **KW)
        self.assertEqual(r.context['anio'], 2026)

    def test_auditor_puede_cambiar_el_anio(self):
        from django.contrib.auth.models import Group
        aud = User.objects.create_user('aud', 'a@ana-hn.org', 'x')
        aud.groups.add(Group.objects.get_or_create(name='auditoria')[0])
        self.client.force_login(aud)
        r = self.client.post('/core/anio/', {'anio': '2026'}, **KW)
        self.assertEqual(r.status_code, 200)

    def test_sin_sesion_no_cambia_el_anio(self):
        self.client.logout()
        r = self.client.post('/core/anio/', {'anio': '2026'}, **KW)
        self.assertEqual(r.status_code, 302)   # el login lo exige
