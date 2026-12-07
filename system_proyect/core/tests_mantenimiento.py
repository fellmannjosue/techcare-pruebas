# <--- hecho por claude code (01-dic-2026): Modo Mantenimiento — acciones explícitas, audiencia que no se pierde y un solo correo.
import datetime as dt
import json
from unittest.mock import patch

from constance import config
from django.contrib.auth.models import AnonymousUser, User
from django.core.cache import cache
from django.test import RequestFactory, TestCase

from core import views_maintenance as vm
from core.middleware import MaintenanceModeMiddleware


class MantenimientoTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.su = User.objects.create_user('su', 'su@x.org', 'x', is_superuser=True)
        self.ana = User.objects.create_user('ana', 'ana@x.org', 'x')
        self.luis = User.objects.create_user('luis', 'luis@x.org', 'x', is_staff=True)
        for k, v in (('MAINTENANCE_MODE', False), ('MAINTENANCE_AREA', 'all'), ('MAINTENANCE_END_TIME', ''),
                     ('MAINTENANCE_BLOCKED_USERS', ''), ('MAINTENANCE_AUDIENCIA_PREVIA', ''), ('MAINTENANCE_MODULES', '')):
            setattr(config, k, v)
        p = patch.object(vm, '_enviar_async')
        self.correo = p.start()
        self.addCleanup(p.stop)

    def post(self, datos, vista=vm.toggle_mantenimiento, usuario=None):
        r = RequestFactory().post('/x/', json.dumps(datos), content_type='application/json')
        r.user = usuario or self.su
        resp = vista(r)
        return resp.status_code, json.loads(resp.content)

    def activar(self, **extra):
        return self.post({'accion': 'activar', 'area': 'all', 'message': 'm', 'end_time': '', 'blocked_users': [], **extra})

    def test_activar_dos_veces_no_lo_apaga_ni_repite_correos(self):
        self.assertTrue(self.activar()[1]['activo'])
        _, d = self.activar()
        self.assertTrue(d['activo'] and d['sin_cambios'])
        self.assertTrue(config.MAINTENANCE_MODE)
        self.assertEqual(self.correo.call_count, 1)

    def test_pagina_vieja_sin_accion_no_cambia_nada(self):
        self.activar()
        self.assertEqual(self.post({'area': 'all', 'blocked_users': []})[0], 409)
        self.assertTrue(config.MAINTENANCE_MODE)

    def test_solo_superusuario(self):
        self.assertEqual(self.post({'accion': 'activar'}, usuario=self.luis)[0], 403)

    def test_datos_invalidos_no_activan(self):
        ayer = (dt.datetime.now() - dt.timedelta(days=1)).isoformat(timespec='minutes')
        for extra in ({'end_time': ayer}, {'end_time': 'mañana'}, {'area': 'otra'}, {'blocked_users': 'ana@x.org'},
                      {'blocked_users': [1]}, {'area': ['all']}):
            self.assertEqual(self.activar(**extra)[0], 400, extra)
        self.assertFalse(config.MAINTENANCE_MODE)
        self.correo.assert_not_called()

    def test_otro_cambio_en_curso(self):
        cache.add(vm._LLAVE_CAMBIO, 1, 30)
        self.assertEqual(self.activar()[0], 409)
        self.assertFalse(config.MAINTENANCE_MODE)

    def test_correo_solo_a_los_bloqueados(self):
        self.activar(blocked_users=['ANA@x.org'])
        self.assertEqual(self.correo.call_args[0][0], ['ana@x.org'])
        self.post({'accion': 'desactivar'})
        self.assertEqual(self.correo.call_args[0][0], ['ana@x.org'])

    def test_al_desactivar_vuelve_la_audiencia_del_bloqueo_por_formulario(self):
        config.MAINTENANCE_AREA = 'bilingue'
        config.MAINTENANCE_BLOCKED_USERS = 'ana@x.org'
        self.activar()
        self.assertEqual(config.MAINTENANCE_BLOCKED_USERS, '')
        # con el general activo, guardar formularios no cambia a quién bloquea
        _, d = self.post({'modulos': {'agendas': 'lectura'}, 'area': 'staff', 'blocked_users': ['luis@x.org']}, vm.modulos_guardar)
        self.assertTrue(d['audiencia_fija'])
        self.assertEqual((config.MAINTENANCE_AREA, config.MAINTENANCE_BLOCKED_USERS), ('all', ''))
        self.assertEqual(d['modulos']['agendas'], 'lectura')
        _, d = self.post({'accion': 'desactivar'})
        self.assertEqual((d['activo'], d['area'], d['blocked_users']), (False, 'bilingue', ['ana@x.org']))

    def _visitar(self, usuario):
        r = RequestFactory().get('/agendas/')
        r.user, r.session = usuario, {}
        return MaintenanceModeMiddleware(lambda q: vm.JsonResponse({'paso': True}))(r)

    def test_bloquea_y_termina_solo_con_un_correo(self):
        fin = (dt.datetime.now() + dt.timedelta(hours=1)).isoformat(timespec='minutes')
        self.assertEqual(self.activar(end_time=fin)[0], 200)
        self.assertEqual(self._visitar(self.ana).status_code, 503)
        self.assertEqual(self._visitar(self.su).status_code, 200)
        self.assertEqual(self._visitar(AnonymousUser()).status_code, 200)
        config.MAINTENANCE_END_TIME = (dt.datetime.now() - dt.timedelta(minutes=1)).isoformat(timespec='minutes')
        self.correo.reset_mock()
        for _ in range(3):
            self.assertEqual(self._visitar(self.ana).status_code, 200)
        self.assertFalse(config.MAINTENANCE_MODE)
        self.assertEqual(self.correo.call_count, 1)
        self.assertEqual(set(self.correo.call_args[0][0]), {'ana@x.org', 'luis@x.org'})

    def test_las_cuatro_cuentas_exentas_nunca_se_bloquean(self):
        from core.maintenance_modules import usuarios_para_lista
        from core.middleware import SIEMPRE_EXENTOS
        self.assertEqual(SIEMPRE_EXENTOS, {f'{n}@ana-hn.org' for n in ('glorenzo', 'ylagos', 'yzavala', 'mcarias', 'auditoria')})
        correos = sorted(SIEMPRE_EXENTOS)
        exentos = [User.objects.create_user(c, c.upper(), 'x', is_staff=True) for c in correos]
        normal = User.objects.create_user('otro', 'x@x.org', 'x', is_staff=True)
        for extra in ({}, {'area': 'staff'}, {'blocked_users': correos + ['x@x.org']}):
            self.activar(**extra)
            for u in exentos:
                self.assertEqual(self._visitar(u).status_code, 200, (u.email, extra))
                self.assertNotIn(u.email, self.correo.call_args[0][0])
            self.assertEqual(self._visitar(normal).status_code, 503, extra)
            self.post({'accion': 'desactivar'})
        config.MAINTENANCE_AREA, config.MAINTENANCE_BLOCKED_USERS = 'all', ''
        config.MAINTENANCE_MODULES = '{"agendas": "bloqueado"}'
        for u in exentos:
            self.assertEqual(self._visitar(u).status_code, 200)
            self.assertFalse(u.is_superuser)
        self.assertEqual(self._visitar(normal).status_code, 503)
        for u, c in zip(exentos, correos):
            User.objects.filter(pk=u.pk).update(email=c)
        self.assertFalse(usuarios_para_lista(User.objects.all()).filter(email__in=correos).exists())
        self.assertTrue(usuarios_para_lista(User.objects.all()).filter(pk=normal.pk).exists())

    def test_fecha_danada_no_rompe_el_sitio(self):
        self.activar()
        config.MAINTENANCE_END_TIME = 'xx'
        self.assertEqual(self._visitar(self.ana).status_code, 503)
        self.assertTrue(config.MAINTENANCE_MODE)
