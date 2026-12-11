# <--- hecho por claude code (11-dic-2026): pruebas de la bitácora de lecturas a SQL Server.
# En las pruebas no hay SQL Server: se rastrea la base «default» (SQLite) con LECTURAS_SQL_ALIASES.
import datetime
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone


from . import rastreo, services
from .middleware import LecturasSQLMiddleware
from .models import AlertaLectura, LecturaSQL, ReglasAlertaLectura, ResumenLecturaDiario

HOST = {'SERVER_NAME': 'servicios.ana-hn.org'}


def _vista_lee(n_filas=3, descarga=False):
    def vista(request):
        with connection.cursor() as c:
            c.execute('SELECT 1 FROM auth_user UNION ALL SELECT 2 FROM auth_user LIMIT %s', [n_filas])
            c.fetchall()
        r = HttpResponse(b'%PDF-1.4' if descarga else b'ok',
                         content_type='application/pdf' if descarga else 'text/html')
        if descarga:
            r['Content-Disposition'] = 'attachment; filename="x.pdf"'
        return r
    return vista


def _vista_no_lee(request):
    return HttpResponse('ok')


@override_settings(LECTURAS_SQL_ALIASES=['default'])
class RastreoTests(TestCase):
    def setUp(self):
        cache.clear()
        self.rf = RequestFactory()
        self.u = User.objects.create_user('maestra', password='x', first_name='Ana', last_name='López')
        self.su = User.objects.create_superuser('jefe', password='x')
        for i in range(4):  # filas para que el SELECT devuelva algo
            User.objects.create_user(f'u{i}', password='x')

    def _peticion(self, vista, user=None, path='/reloj/reporte/', metodo='get'):
        req = getattr(self.rf, metodo)(path, **HOST)
        req.user = user or self.u
        return LecturasSQLMiddleware(vista)(req)

    def test_objetos_de(self):
        self.assertEqual(rastreo.objetos_de('SELECT a FROM [dbo].[tblPrsDtosGen] t JOIN dbo.tblEdcArea a ON 1=1'),
                         ['tblPrsDtosGen', 'tblEdcArea'])
        self.assertEqual(rastreo.objetos_de('EXEC dbo.spEdcNotasInsertBL @Area=1'), ['spEdcNotasInsertBL'])
        self.assertEqual(rastreo.objetos_de('SELECT * FROM @tabla'), [])

    def test_vista_que_lee_crea_una_fila(self):
        self._peticion(_vista_lee(3))
        l = LecturaSQL.objects.get()
        self.assertEqual(l.username, 'maestra')
        self.assertEqual(l.tipo, 'vista')
        self.assertEqual(l.bases, ['default'])
        self.assertGreaterEqual(l.consultas, 1)
        self.assertEqual(l.filas, 3)
        self.assertIn('auth_user', l.objetos)
        self.assertEqual(l.estado_http, 200)
        self.assertEqual(ResumenLecturaDiario.objects.get(usuario=self.u).acciones, 1)

    def test_vista_que_no_lee_no_deja_nada(self):
        self._peticion(_vista_no_lee)
        self.assertFalse(LecturaSQL.objects.exists())

    def test_fuera_de_peticion_no_mide(self):
        with connection.cursor() as c:
            c.execute('SELECT 1')
            c.fetchall()
        self.assertIsNone(rastreo.actual())

    def test_repeticion_se_suma(self):
        for _ in range(3):
            self._peticion(_vista_lee(2))
        l = LecturaSQL.objects.get()
        self.assertEqual(l.repeticiones, 3)
        self.assertEqual(l.filas, 6)

    def test_otra_ruta_es_otra_fila(self):
        self._peticion(_vista_lee(2))
        self._peticion(_vista_lee(2), path='/notas/x/')
        self.assertEqual(LecturaSQL.objects.count(), 2)

    def test_descarga_detectada(self):
        with mock.patch.object(ReglasAlertaLectura, 'actuales',
                               return_value=ReglasAlertaLectura(horario_activa=False)):
            self._peticion(_vista_lee(1, descarga=True))
        self.assertEqual(LecturaSQL.objects.get().tipo, 'descarga')
        self.assertEqual(ResumenLecturaDiario.objects.get().descargas, 1)

    def test_post_es_accion(self):
        self._peticion(_vista_lee(1), metodo='post')
        self.assertEqual(LecturaSQL.objects.get().tipo, 'accion')

    def test_error_en_la_vista_igual_registra(self):
        def vista(request):
            with connection.cursor() as c:
                c.execute('SELECT 1')
                c.fetchall()
            raise ValueError('boom')
        with self.assertRaises(ValueError):
            self._peticion(vista)
        self.assertEqual(LecturaSQL.objects.get().estado_http, 500)

    def test_parametros_sin_datos_personales(self):
        req = self.rf.get('/notas/x/?area=bl&parcial=2&q=Juan+Perez&dni=0801200012345', **HOST)
        req.user = self.u
        LecturasSQLMiddleware(_vista_lee(1))(req)
        p = LecturaSQL.objects.get().parametros
        self.assertIn('area=bl', p)
        self.assertIn('parcial=2', p)
        self.assertNotIn('Juan', p)
        self.assertNotIn('0801200012345', p)

    def test_lectura_del_rol_auditoria_queda_fuera_del_rollback(self):
        from django.contrib.sessions.backends.db import SessionStore
        from core import auditoria
        aud = User.objects.create_user('aud', password='x')
        aud.groups.add(Group.objects.create(name=auditoria.GRUPO))
        req = self.rf.get('/reloj/reporte/', **HOST)
        req.user = User.objects.get(pk=aud.pk)
        req.session = SessionStore()

        def vista(request):
            User.objects.create_user('se_deshace', password='x')   # lo deshace el rollback de Auditoría
            return _vista_lee(1)(request)
        r = LecturasSQLMiddleware(auditoria.AuditoriaMiddleware(vista))(req)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(username='se_deshace').exists())
        self.assertEqual(LecturaSQL.objects.get().username, 'aud')

    def test_fallo_al_guardar_no_rompe_la_respuesta(self):
        with mock.patch('lecturas_sql.services.registrar_accion', side_effect=RuntimeError('x')):
            r = self._peticion(_vista_lee(1))
        self.assertEqual(r.status_code, 200)


@override_settings(LECTURAS_SQL_ALIASES=['default'])
class AlertasTests(TestCase):
    def setUp(self):
        cache.clear()
        self.rf = RequestFactory()
        self.u = User.objects.create_user('maestra', password='x')
        self.su = User.objects.create_superuser('jefe', password='x')
        for i in range(10):
            User.objects.create_user(f'u{i}', password='x')

    def _peticion(self, vista, ahora):
        req = self.rf.get('/reloj/reporte/', **HOST)
        req.user = self.u
        with mock.patch('lecturas_sql.services.timezone.now', return_value=ahora):
            LecturasSQLMiddleware(vista)(req)

    def _historial(self, dias, filas, ahora):
        for d in range(1, dias + 1):
            ResumenLecturaDiario.objects.create(usuario=self.u, fecha=ahora.date() - datetime.timedelta(days=d),
                                                base='default', acciones=1, filas=filas)

    def _martes(self, hora):
        return timezone.make_aware(datetime.datetime(2026, 12, 8, hora, 0)) if timezone.is_aware(timezone.now()) \
            else datetime.datetime(2026, 12, 8, hora, 0)

    def test_masiva(self):
        ahora = self._martes(10)
        self._historial(6, 2, ahora)
        r = ReglasAlertaLectura.actuales()
        r.masiva_minimo, r.masiva_factor = 5, 2
        r.save()
        self._peticion(_vista_lee(10), ahora)
        a = AlertaLectura.objects.get(tipo='masiva')
        self.assertEqual(a.usuario, self.u)
        self._peticion(_vista_lee(10), ahora)  # mismo día: no duplica
        self.assertEqual(AlertaLectura.objects.filter(tipo='masiva').count(), 1)

    def test_masiva_sin_historial_no_alerta(self):
        ahora = self._martes(10)
        self._historial(2, 1, ahora)
        r = ReglasAlertaLectura.actuales()
        r.masiva_minimo = 5
        r.save()
        self._peticion(_vista_lee(10), ahora)
        self.assertFalse(AlertaLectura.objects.filter(tipo='masiva').exists())

    def test_fuera_horario_agrupa(self):
        ahora = self._martes(21)
        self._peticion(_vista_lee(1, descarga=True), ahora)
        self._peticion(_vista_lee(1, descarga=True), ahora + datetime.timedelta(minutes=5))
        self.assertEqual(AlertaLectura.objects.filter(tipo='fuera_horario').count(), 1)
        self._peticion(_vista_lee(1, descarga=True), ahora + datetime.timedelta(minutes=45))
        self.assertEqual(AlertaLectura.objects.filter(tipo='fuera_horario').count(), 2)

    def test_en_horario_no_alerta(self):
        self._peticion(_vista_lee(1, descarga=True), self._martes(10))
        self.assertFalse(AlertaLectura.objects.exists())

    def test_primera_base(self):
        ahora = self._martes(10)
        otro = User.objects.get(username='u0')
        ResumenLecturaDiario.objects.create(usuario=otro, fecha=ahora.date() - datetime.timedelta(days=20),
                                            base='default', acciones=1, filas=1)
        self._peticion(_vista_lee(1), ahora)
        self.assertTrue(AlertaLectura.objects.filter(tipo='primera_base', usuario=self.u).exists())

    def test_primera_base_no_en_la_primera_semana(self):
        self._peticion(_vista_lee(1), self._martes(10))
        self.assertFalse(AlertaLectura.objects.filter(tipo='primera_base').exists())

    def test_aviso_al_superusuario(self):
        ahora = self._martes(21)
        with mock.patch('core.utils_notifications.crear_notificacion') as cn:
            self._peticion(_vista_lee(1, descarga=True), ahora)
        self.assertEqual(cn.call_count, 1)
        self.assertEqual(cn.call_args[0][0], self.su)
        self.assertEqual(cn.call_args[0][2], 'lecturas_sql')


class PantallaTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser('jefe', password='x')
        self.mon = User.objects.create_user('monitor', password='x')
        self.mon.groups.add(Group.objects.create(name='monitoreo'))
        self.otro = User.objects.create_user('maestra', password='x')
        ahora = timezone.now()
        self.l = LecturaSQL.objects.create(usuario=self.otro, username='maestra', fecha=ahora, ultima=ahora,
                                           metodo='GET', ruta='/reloj/x/', programa='Reloj', tipo='vista',
                                           bases=['academico_real'], consultas=2, filas=40,
                                           objetos={'tblPrsDtosGen': {'consultas': 2, 'filas': 40, 'base': 'academico_real'}})
        self.a = AlertaLectura.objects.create(tipo='masiva', usuario=self.otro, username='maestra',
                                              base='academico_real', fecha=ahora, dia=ahora.date(), mensaje='=HYPERLINK("x")')

    def test_superusuario_ve(self):
        self.client.force_login(self.su)
        r = self.client.get('/lecturas-sql/', **HOST)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'maestra')
        r = self.client.get(f'/lecturas-sql/?sel={self.l.pk}&base=academico_real', **HOST)
        self.assertContains(r, 'tblPrsDtosGen')

    def test_filtro_por_base(self):
        self.client.force_login(self.su)
        r = self.client.get('/lecturas-sql/?base=zkbio_sqlserver', **HOST)
        self.assertEqual(len(r.context['pagina'].object_list), 0)
        r = self.client.get('/lecturas-sql/?base=academico_real', **HOST)
        self.assertEqual(len(r.context['pagina'].object_list), 1)

    def test_grupo_monitoreo_ve_pero_no_cambia(self):
        self.client.force_login(self.mon)
        self.assertEqual(self.client.get('/lecturas-sql/', **HOST).status_code, 200)
        self.client.post(f'/lecturas-sql/alerta/{self.a.pk}/revisada/', **HOST)
        self.a.refresh_from_db()
        self.assertFalse(self.a.revisada)
        self.client.post('/lecturas-sql/reglas/', {'masiva_factor': '50'}, **HOST)
        self.assertEqual(ReglasAlertaLectura.actuales().masiva_factor, 5)

    def test_sin_permiso(self):
        self.client.force_login(self.otro)
        r = self.client.get('/lecturas-sql/', **HOST)
        self.assertEqual(r.status_code, 302)
        r = self.client.get('/lecturas-sql/excel/', **HOST)
        self.assertEqual(r.status_code, 302)

    def test_marcar_revisada_y_reglas(self):
        self.client.force_login(self.su)
        self.client.post(f'/lecturas-sql/alerta/{self.a.pk}/revisada/', **HOST)
        self.a.refresh_from_db()
        self.assertTrue(self.a.revisada)
        self.assertEqual(self.a.revisada_por, self.su)
        self.client.post('/lecturas-sql/reglas/', {'masiva_activa': '1', 'masiva_factor': '999',
                                                   'horario_desde': '18', 'horario_hasta': '6'}, **HOST)
        r = ReglasAlertaLectura.actuales()
        self.assertEqual(r.masiva_factor, 100)
        self.assertEqual((r.horario_desde, r.horario_hasta), (18, 19))
        self.assertFalse(r.primera_activa)

    def test_excel(self):
        self.client.force_login(self.mon)
        r = self.client.get('/lecturas-sql/excel/', **HOST)
        self.assertEqual(r.status_code, 200)
        self.assertIn('attachment', r['Content-Disposition'])
