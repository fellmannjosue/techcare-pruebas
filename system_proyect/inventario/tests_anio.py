"""<--- hecho por claude code (16-dic-2026): inventario por año, «Confirmar equipos» (inventario/anio.py)."""
import datetime
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.test import TestCase

from datashow.models import ReservaDataShow
from inventario import anio as inv_anio
from inventario.models import Computadora, DataShow, InventarioAnual, Televisor
from mantenimiento.models import MaintenanceRecord

KW = {'SERVER_NAME': 'servicios.ana-hn.org'}


def _pc(n):
    return Computadora.objects.create(asset_id=f'IDANACOMP{n:03d}', modelo='M', serie=f'S{n}', ip='10.0.0.1',
                                      asignado_a='x', area='a', grado='g', fecha_instalado=datetime.date(2025, 1, 1))


def _tv(n):
    return Televisor.objects.create(asset_id=f'ANATV-{n:03d}', modelo='M', serie='s', ip='0.0.0.0', grado='g', area='a')


class InventarioAnioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.su = User.objects.create_superuser('root', 'r@ana-hn.org', 'x')
        cls.inv = User.objects.create_user('inv', 'i@ana-hn.org', 'x')
        cls.inv.groups.add(Group.objects.get_or_create(name='inventario')[0])
        cls.otro = User.objects.create_user('otro', 'o@ana-hn.org', 'x')
        cls.pcs = [_pc(i) for i in range(1, 6)]   # 5 equipos de 2026 (hoy simulado = 2026, sin filas)
        cls.tv = _tv(1)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()   # <--- hecho por claude code (17-dic-2026): la caché de años no se deshace con la BD de cada prueba
        self.client.force_login(self.su)
        # solo se simula el año actual (no parchar timezone.now: caducaría la sesión de prueba)
        self.actual = patch('mantenimiento.anio.anio_actual', return_value=2026)
        self.actual.start()
        self.addCleanup(self.actual.stop)

    def _pasar(self, ids, anio=2027, tipo='computadora', user=None):
        if user:
            self.client.force_login(user)
        return self.client.post('/inventario/anio/pasar/', {'tipo': tipo, 'anio': anio, 'ids': ids}, **KW)

    def test_2026_cuenta_todo_y_2027_en_cero(self):
        self.assertEqual(inv_anio.contar('computadora', 2026), 5)
        self.assertEqual(inv_anio.contar('computadora', 2027), 0)
        self.assertEqual(inv_anio.contar('televisor', 2027), 0)
        self.assertEqual(InventarioAnual.objects.count(), 0)   # el año base no crea filas
        r = self.client.get('/servicio-tecnico/?anio=2027', **KW)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x['n'] for x in r.context['inventario']], [0] * 6)
        r = self.client.get('/servicio-tecnico/?anio=2026', **KW)
        self.assertEqual(r.context['inventario'][0]['n'], 5)
        self.assertEqual(r.context['inventario'][2]['n'], 1)

    def test_paginas_por_tipo_filtran(self):
        r = self.client.get('/inventario/computadoras/?anio=2027', **KW)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['computadoras']), 0)
        self.assertEqual(r.context['inv_pendientes_n'], 5)
        self.assertContains(r, 'Pendientes de pasar a 2027 (5)')
        r = self.client.get('/inventario/computadoras/?anio=2026', **KW)   # el año ahora persiste en la sesión: se pide explícito
        self.assertEqual(len(r.context['computadoras']), 5)
        self.assertNotContains(r, 'id="inv-anio-panel"')
        for url in ('televisores', 'monitores', 'impresoras', 'routers', 'datashows'):
            self.assertEqual(self.client.get(f'/inventario/{url}/?anio=2027', **KW).status_code, 200, url)
        self.assertEqual(self.client.get('/inventario/registros/?anio=2027', **KW).status_code, 200)

    def test_pasar_dos_equipos(self):
        r = self._pasar([self.pcs[0].pk, self.pcs[1].pk])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['pasados'], 2)
        self.assertEqual(inv_anio.contar('computadora', 2027), 2)
        self.assertEqual(inv_anio.contar('computadora', 2026), 5)   # 2026 intacto
        self.assertEqual(inv_anio.pendientes_de_confirmar('computadora', 2027).count(), 3)
        fila = InventarioAnual.objects.get(tipo='computadora', objeto_id=self.pcs[0].pk, anio=2027)
        self.assertEqual(fila.confirmado_por, self.su)
        self.assertFalse(fila.es_alta)

    def test_doble_confirmacion_no_duplica(self):
        self._pasar([self.pcs[0].pk])
        r = self._pasar([self.pcs[0].pk])
        self.assertEqual(r.json()['pasados'], 0)
        self.assertEqual(r.json()['ya_estaban'], 1)
        self.assertEqual(InventarioAnual.objects.filter(tipo='computadora', anio=2027).count(), 1)

    def test_validaciones(self):
        self.assertEqual(self._pasar([self.pcs[0].pk], anio=2026).status_code, 400)   # el año base no se «pasa»
        self.assertEqual(self._pasar([self.pcs[0].pk], anio=2099).status_code, 400)
        self.assertEqual(self._pasar([self.pcs[0].pk], tipo='x').status_code, 400)
        self.assertEqual(self._pasar(['²']).status_code, 400)
        self.assertEqual(self._pasar([]).status_code, 400)
        # un id inexistente no crea nada
        self.assertEqual(self._pasar([999999]).json()['pasados'], 0)
        self.assertEqual(InventarioAnual.objects.count(), 0)
        self.assertEqual(self.client.get('/inventario/anio/pasar/', **KW).status_code, 405)

    def test_sin_permiso_403(self):
        r = self._pasar([self.pcs[0].pk], user=self.otro)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(InventarioAnual.objects.count(), 0)
        # el grupo inventario sí puede
        self.assertEqual(self._pasar([self.pcs[0].pk], user=self.inv).json()['pasados'], 1)

    def test_equipo_nuevo_en_2027_entra_solo(self):
        with patch('mantenimiento.anio.anio_actual', return_value=2027):
            nuevo = _pc(50)
            self.assertEqual(inv_anio.contar('computadora', 2027), 1)
            self.assertTrue(InventarioAnual.objects.get(tipo='computadora', objeto_id=nuevo.pk, anio=2027).es_alta)
            # no pendiente, y no aparece en 2026
            self.assertNotIn(nuevo.pk, inv_anio.pendientes_de_confirmar('computadora', 2027).values_list('pk', flat=True))
        self.assertEqual(inv_anio.contar('computadora', 2026), 5)
        self.assertNotIn(nuevo.pk, inv_anio.filtrar(Computadora.objects.all(), 'computadora', 2026).values_list('pk', flat=True))

    def test_alta_viendo_2027_aunque_hoy_sea_2026(self):
        r = self.client.post('/inventario/datashows/?anio=2027', {
            'asset_id': 'ANADS-900', 'nombre': 'n', 'modelo': 'm', 'serie': 's', 'estado': 'ok'}, **KW)
        self.assertEqual(r.status_code, 302)
        self.assertIn('anio=2027', r.url)
        ds = DataShow.objects.get(asset_id='ANADS-900')
        self.assertTrue(InventarioAnual.objects.filter(tipo='datashow', objeto_id=ds.pk, anio=2027, es_alta=True).exists())
        self.assertEqual(inv_anio.contar('datashow', 2027), 1)
        self.assertEqual(inv_anio.contar('datashow', 2026), 0)   # nació en 2027
        # viendo 2026 el alta NO crea filas
        self.client.post('/inventario/datashows/?anio=2026', {'asset_id': 'ANADS-901', 'nombre': 'n', 'modelo': 'm', 'serie': 's', 'estado': 'ok'}, **KW)
        self.assertEqual(InventarioAnual.objects.filter(objeto_id=DataShow.objects.get(asset_id='ANADS-901').pk).count(), 0)

    def test_enlaces_de_otras_apps_intactos(self):
        ds = DataShow.objects.create(asset_id='ANADS-001', nombre='n', modelo='m', serie='s', estado='ok')
        res = ReservaDataShow.objects.create(
            datashow=ds, solicitante=self.su, fecha=datetime.date(2026, 12, 20),
            hora_inicio=datetime.time(8, 0), hora_fin=datetime.time(9, 0))
        ficha = MaintenanceRecord.objects.create(record_id='ANAMAESCTRL-900', tipo_equipo='control',
                                                 date=datetime.date(2026, 5, 1), computadora=self.pcs[0])
        self._pasar([self.pcs[0].pk])
        self._pasar([ds.pk], tipo='datashow')
        res.refresh_from_db(); ficha.refresh_from_db()
        self.assertEqual(res.datashow_id, ds.pk)
        self.assertEqual(ficha.computadora_id, self.pcs[0].pk)
        self.assertEqual(Computadora.objects.count(), 5)   # nada se borra ni se duplica

    def test_exportar_respeta_el_anio(self):
        self._pasar([self.pcs[0].pk])
        r = self.client.get('/inventario/registros/pdf/computadoras/?anio=2027', **KW)
        self.assertEqual(r.status_code, 200)
        from inventario.views import _inventario_export_datos
        from django.test import RequestFactory
        req = RequestFactory().get('/', {'anio': '2027'})
        self.assertEqual(len(_inventario_export_datos(req, 'computadoras')[2]), 1)
        req = RequestFactory().get('/', {'anio': '2026'})
        self.assertEqual(len(_inventario_export_datos(req, 'computadoras')[2]), 5)
        self.assertEqual(self.client.get('/inventario/registros/excel/computadoras/?anio=2027', **KW).status_code, 200)

    def test_auditor_no_puede_confirmar(self):
        aud = User.objects.create_user('aud', 'a@ana-hn.org', 'x')
        aud.groups.add(Group.objects.get_or_create(name='auditoria')[0])
        r = self._pasar([self.pcs[0].pk], user=aud)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(InventarioAnual.objects.count(), 0)
