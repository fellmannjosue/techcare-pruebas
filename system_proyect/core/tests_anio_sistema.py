# <--- hecho por claude code (17-dic-2026): pruebas de Configuración → Años del sistema
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase, override_settings

from core import anio_sistema, auditoria
from core.models import AnioSistema

URL = '/accounts/settings/anios/'
URL_G = '/accounts/settings/anios/guardar/'


@override_settings(ALLOWED_HOSTS=['*'])
class AniosSistemaTests(TestCase):
    def setUp(self):
        cache.clear()
        self.su = User.objects.create_superuser('su@ana-hn.org', 'su@ana-hn.org', 'Clave-Prueba-123')
        self.otro = User.objects.create_user('otro@ana-hn.org', 'otro@ana-hn.org', 'Clave-Prueba-123')
        self.aud = User.objects.create_user('aud@ana-hn.org', 'aud@ana-hn.org', 'Clave-Prueba-123')
        self.aud.groups.add(Group.objects.create(name=auditoria.GRUPO))

    def _post(self, **d):
        return self.client.post(URL_G, d)

    def test_acceso_solo_superusuario(self):
        self.client.force_login(self.otro)
        self.assertIn(self.client.get(URL).status_code, (302, 403))
        self.assertIn(self._post(accion='agregar', anio='2028').status_code, (302, 403))
        self.assertFalse(AnioSistema.objects.exists())
        self.client.logout()
        self.assertEqual(self.client.get(URL).status_code, 302)

    def test_ver_siembra_2026_y_2027(self):
        self.client.force_login(self.su)
        self.assertEqual(self.client.get(URL).status_code, 200)
        self.assertEqual(list(AnioSistema.objects.order_by('anio').values_list('anio', 'vigente', 'visible')),
                         [(2026, True, True), (2027, False, True)])
        self.client.get(URL)   # no vuelve a sembrar
        self.assertEqual(AnioSistema.objects.count(), 2)

    def test_agregar_anio_y_duplicado(self):
        self.client.force_login(self.su)
        self.client.get(URL)
        self.assertEqual(self._post(accion='agregar', anio='2028', nota='x').status_code, 200)
        self.assertTrue(AnioSistema.objects.filter(anio=2028, vigente=False).exists())
        self.assertEqual(self._post(accion='agregar', anio='2028').status_code, 400)
        self.assertEqual(self._post(accion='agregar', anio='abc').status_code, 400)

    def test_un_solo_vigente(self):
        self.client.force_login(self.su)
        self.client.get(URL)
        self.assertEqual(self._post(accion='vigente', anio='2027').status_code, 200)
        self.assertEqual(list(AnioSistema.objects.filter(vigente=True).values_list('anio', flat=True)), [2027])
        self.assertEqual(anio_sistema.vigente(), 2027)

    def test_no_hay_borrado(self):
        self.client.force_login(self.su)
        self.client.get(URL)
        self.assertEqual(self._post(accion='eliminar', anio='2027').status_code, 400)
        self.assertEqual(self._post(accion='borrar', anio='2027').status_code, 400)
        self.assertEqual(AnioSistema.objects.count(), 2)
        self.assertNotIn('eliminar', self.client.get(URL).content.decode().lower())

    def test_selector_usa_visibles(self):
        self.client.force_login(self.su)
        self.client.get(URL)
        self.assertEqual(self._post(accion='visible', anio='2027', valor='0').status_code, 200)
        self.assertEqual(anio_sistema.visibles(), [2026])
        self.assertEqual(self._post(accion='visible', anio='2026', valor='0').status_code, 400)   # el vigente no se oculta

    def test_cerrado_no_bloquea(self):
        self.client.force_login(self.su)
        self.client.get(URL)
        self.assertEqual(self._post(accion='cerrado', anio='2027', valor='1').status_code, 200)
        self.assertTrue(anio_sistema.anio_cerrado(2027))
        self.assertEqual(self._post(accion='nota', anio='2027', nota='sigue editable').status_code, 200)
        self.assertEqual(self._post(accion='cerrado', anio='2026', valor='1').status_code, 400)   # vigente no se cierra

    def test_bitacora_historial(self):
        self.client.force_login(self.su)
        self.client.get(URL)
        self._post(accion='vigente', anio='2027')
        self.assertTrue(AnioSistema.history.filter(anio=2027, history_type='~').exists())

    def test_auditor_no_puede_post(self):
        self.client.force_login(self.aud)
        r = self._post(accion='agregar', anio='2030')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(AnioSistema.objects.filter(anio=2030).exists())
        self.assertEqual(self.client.get(URL).status_code, 403)   # la ruta está en PROHIBIDAS
