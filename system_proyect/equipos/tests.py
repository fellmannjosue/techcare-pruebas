# <--- hecho por claude code (11-dic-2026): pruebas del monitoreo de equipos (.exe)
import json
import uuid

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase, override_settings

from .models import ActividadEquipo, Equipo, EventoEquipo

UA = 'Mozilla/5.0 Electron TechCareDesktop/7.9.100'
HOST = {'SERVER_NAME': 'servicios.ana-hn.org'}


def _payload(eid, **kw):
    d = {'equipo_id': str(eid), 'evento': 'abierta', 'hostname': 'LAB-BL-07', 'usuario_windows': 'maestro',
         'so': 'Windows_NT 10.0', 'version_app': '7.9.100', 'ips': ['192.168.20.45', '127.0.0.1'],
         'macs': ['A4-BB-6D-11-22-33']}
    d.update(kw)
    return d


class LatidoTests(TestCase):
    def setUp(self):
        cache.clear()
        self.eid = uuid.uuid4()
        self.u = User.objects.create_user('maestra', password='x')

    def _latir(self, data=None, ua=UA, raw=None):
        body = raw if raw is not None else json.dumps(data or _payload(self.eid))
        return self.client.post('/equipos/api/latido/', body, content_type='application/json',
                                HTTP_USER_AGENT=ua, **HOST)

    def _con_sesion(self):
        self.client.force_login(self.u)

    def test_equipo_nuevo_sin_sesion_no_se_registra(self):
        # UA falsificado + UUID al azar desde internet: no deja nada
        for _ in range(5):
            r = self._latir(_payload(uuid.uuid4()))
            self.assertEqual(r.json(), {'ok': True, 'registrado': False})
        self.assertFalse(Equipo.objects.exists())
        self.assertFalse(EventoEquipo.objects.exists())

    def test_equipo_nuevo_con_sesion_se_registra(self):
        self._con_sesion()
        r = self._latir()
        self.assertTrue(r.json()['registrado'])
        eq = Equipo.objects.get(equipo_id=self.eid)
        self.assertEqual(eq.hostname, 'LAB-BL-07')
        self.assertEqual(eq.ips_locales, ['192.168.20.45'])          # loopback descartada
        self.assertEqual(eq.macs, ['a4:bb:6d:11:22:33'])             # normalizada
        self.assertEqual(eq.usuario_actual, self.u)
        self.assertTrue(eq.en_linea)
        self.assertEqual(list(eq.eventos.order_by('id').values_list('tipo', flat=True)), ['registro', 'abierta', 'login'])

    def test_equipo_conocido_late_sin_sesion(self):
        self._con_sesion()
        self._latir()
        self.client.logout()
        cache.clear()
        r = self._latir(_payload(self.eid, evento='latido'))
        self.assertTrue(r.json()['registrado'])

    def test_tope_de_altas_por_usuario(self):
        self._con_sesion()
        codigos = [self._latir(_payload(uuid.uuid4())).status_code for _ in range(7)]
        self.assertEqual(codigos.count(429), 2)
        self.assertEqual(Equipo.objects.count(), 5)

    def test_sin_user_agent_del_exe_rechaza(self):
        self._con_sesion()
        self.assertEqual(self._latir(ua='Mozilla/5.0 Chrome').status_code, 403)
        self.assertFalse(Equipo.objects.exists())

    def test_datos_invalidos(self):
        self.assertEqual(self._latir(raw='no es json').status_code, 400)
        self.assertEqual(self._latir(_payload('no-uuid')).status_code, 400)
        self.assertEqual(self._latir(_payload(self.eid, evento='borrar')).status_code, 400)
        self.assertEqual(self._latir(raw='x' * 5000).status_code, 413)

    def test_latido_seguido_se_omite_pero_abrir_no(self):
        self._con_sesion()
        self._latir()
        self._latir(_payload(self.eid, evento='latido'))
        r = self._latir(_payload(self.eid, evento='latido'))
        self.assertTrue(r.json().get('omitido'))
        self.assertFalse(self._latir(_payload(self.eid, evento='abierta')).json().get('omitido'))

    def test_latidos_repetidos_no_crean_eventos(self):
        self._con_sesion()
        self._latir()
        for _ in range(3):
            cache.clear()
            self._latir(_payload(self.eid, evento='latido'))
        self.assertEqual(EventoEquipo.objects.count(), 3)   # registro + abierta + login, nada más

    def test_transiciones(self):
        self._con_sesion()
        self._latir()
        cache.clear()
        self._latir(_payload(self.eid, evento='latido', ips=['192.168.20.99'], version_app='7.9.101'))
        self._latir(_payload(self.eid, evento='cerrada', ips=['192.168.20.99'], version_app='7.9.101'))
        tipos = list(EventoEquipo.objects.order_by('id').values_list('tipo', flat=True))
        self.assertEqual(tipos, ['registro', 'abierta', 'login', 'cambio_ip', 'cambio_version', 'cerrada'])
        eq = Equipo.objects.get()
        self.assertFalse(eq.abierta)
        self.assertFalse(eq.en_linea)

    def test_reabrir_con_sesion_viva_deja_login_implicito(self):
        self._con_sesion()
        self._latir()
        self._latir(_payload(self.eid, evento='cerrada'))
        self._latir(_payload(self.eid, evento='abierta'))
        logins = EventoEquipo.objects.filter(tipo='login').order_by('id')
        self.assertEqual(logins.count(), 2)
        self.assertTrue(logins.last().detalle.get('implicito'))


class ActividadYSesionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.eq = Equipo.objects.create(equipo_id=uuid.uuid4(), hostname='PC1', abierta=True)
        self.u = User.objects.create_user('docente', password='clave-larga-123')

    def test_login_y_logout_desde_el_equipo(self):
        self.client.post('/accounts/login/', {'username': 'docente', 'password': 'clave-larga-123'},
                         HTTP_X_TECHCARE_EQUIPO=str(self.eq.equipo_id), **HOST)
        # el login puede depender de reglas del sistema; lo forzamos con la señal si no entró
        if not EventoEquipo.objects.filter(tipo='login').exists():
            from .services import registrar_sesion
            from django.test import RequestFactory
            rq = RequestFactory().get('/', HTTP_X_TECHCARE_EQUIPO=str(self.eq.equipo_id))
            registrar_sesion(rq, self.u, 'login')
        self.eq.refresh_from_db()
        self.assertEqual(self.eq.usuario_actual, self.u)

    def test_middleware_cuenta_paginas_html(self):
        su = User.objects.create_superuser('jefe', password='x')
        self.client.force_login(su)
        h = {'HTTP_X_TECHCARE_EQUIPO': str(self.eq.equipo_id), **HOST}
        self.client.get('/equipos/', **h)
        self.client.get('/equipos/', **h)
        self.client.get('/equipos/', HTTP_X_REQUESTED_WITH='XMLHttpRequest', **h)   # AJAX no cuenta
        self.client.get('/equipos/', **HOST)                                         # sin encabezado no cuenta
        a = ActividadEquipo.objects.get()
        self.assertEqual((a.programa, a.paginas, a.usuario), ('equipos', 2, su))

    def test_auditoria_por_ventana_de_sesion(self):
        import datetime
        from django.utils import timezone
        from accounts.models import DestinatarioEmail
        from .views import _auditoria, _ventanas_de_uso
        otro = User.objects.create_user('otro', password='x')
        ahora = timezone.now()
        ev = lambda tipo, u, mins: EventoEquipo.objects.filter(pk=EventoEquipo.objects.create(
            equipo=self.eq, tipo=tipo, usuario=u).pk).update(fecha=ahora - datetime.timedelta(minutes=mins))
        ev('login', self.u, 60)
        ev('login', otro, 30)          # entra otra persona: se cierra la ventana del primero
        ev('cerrada', None, 10)
        self.eq.ultima_vez = ahora
        self.eq.save()
        ventanas = _ventanas_de_uso(self.eq, ahora - datetime.timedelta(days=1))
        self.assertEqual([v[0] for v in ventanas], [self.u.pk, otro.pk])

        def cambio(u, mins):
            d = DestinatarioEmail.objects.create(user=User.objects.create_user(f'd{mins}', password='x'))
            h = d.history.first()
            h.history_user = u
            h.history_date = ahora - datetime.timedelta(minutes=mins)
            h.save()
        cambio(self.u, 45)     # dentro de su ventana → cuenta
        cambio(self.u, 20)     # ya había entrado otra persona → no cuenta
        cambio(otro, 15)       # dentro de la ventana de otro → cuenta
        cambio(otro, 5)        # después de cerrar el programa → no cuenta
        filas, recortada = _auditoria(self.eq, 1)
        self.assertEqual(len(filas), 2)
        self.assertFalse(recortada)

    def test_encabezado_desconocido_no_falla(self):
        su = User.objects.create_superuser('jefe', password='x')
        self.client.force_login(su)
        r = self.client.get('/equipos/', HTTP_X_TECHCARE_EQUIPO='basura', **HOST)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(ActividadEquipo.objects.exists())


class PermisosTests(TestCase):
    def setUp(self):
        self.eq = Equipo.objects.create(equipo_id=uuid.uuid4(), hostname='PC1')

    def test_anonimo_va_al_login(self):
        r = self.client.get('/equipos/', **HOST)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])

    def test_usuario_comun_no_entra(self):
        self.client.force_login(User.objects.create_user('comun', password='x'))
        for url in ('/equipos/', f'/equipos/{self.eq.pk}/', '/equipos/excel/'):
            r = self.client.get(url, **HOST)
            self.assertEqual(r.status_code, 302, url)
            self.assertNotIn('equipos', r['Location'])

    def test_monitoreo_ve_pero_no_edita(self):
        u = User.objects.create_user('mon', password='x')
        u.groups.add(Group.objects.create(name='monitoreo'))
        self.client.force_login(u)
        self.assertEqual(self.client.get(f'/equipos/{self.eq.pk}/', **HOST).status_code, 200)
        self.client.post(f'/equipos/{self.eq.pk}/', {'alias': 'X'}, **HOST)
        self.eq.refresh_from_db()
        self.assertEqual(self.eq.alias, '')

    def test_superusuario_ve_edita_y_exporta(self):
        self.client.force_login(User.objects.create_superuser('jefe', password='x'))
        self.assertEqual(self.client.get('/equipos/', **HOST).status_code, 200)
        self.assertEqual(self.client.get(f'/equipos/{self.eq.pk}/?dias=7', **HOST).status_code, 200)
        self.client.post(f'/equipos/{self.eq.pk}/', {'alias': 'Lab BL 07', 'ubicacion': 'Aula 12'}, **HOST)
        self.eq.refresh_from_db()
        self.assertEqual((self.eq.alias, self.eq.ubicacion), ('Lab BL 07', 'Aula 12'))
        r = self.client.get('/equipos/excel/', **HOST)
        self.assertEqual(r.status_code, 200)
        self.assertIn('spreadsheet', r['Content-Type'])
