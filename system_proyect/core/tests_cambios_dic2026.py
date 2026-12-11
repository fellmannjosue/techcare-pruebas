# <--- hecho por claude code (11-dic-2026): pruebas de la tanda de seguridad H1-H7 (Excel, imágenes Moodle, dashboard admin, 2FA)
import io
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase

from core.tests_seguridad import HOST


class ExcelSeguroTests(TestCase):
    def test_formulas_quedan_como_texto(self):
        from openpyxl import Workbook
        from core.excel_seguro import neutralizar_formulas
        wb = Workbook()
        ws = wb.active
        ws.append(['=1+1', '=SUM(A1)', 5, 2.5, 'normal'])
        neutralizar_formulas(wb)
        a, b, c, d, e = ws[1]
        self.assertEqual((a.data_type, b.data_type, e.data_type), ('s', 's', 's'))
        self.assertEqual((c.data_type, d.data_type), ('n', 'n'))
        # también acepta una hoja suelta
        ws2 = Workbook().active
        ws2['A1'] = '=2+2'
        neutralizar_formulas(ws2)
        self.assertEqual(ws2['A1'].data_type, 's')


class ValidarImagenTests(TestCase):
    def _img(self, fmt):
        from PIL import Image
        buf = io.BytesIO()
        Image.new('RGB', (4, 4), (10, 20, 30)).save(buf, fmt)
        return buf.getvalue()

    def test_png_real_ok(self):
        from moodle_upload.views import _validar_imagen
        datos, ext = _validar_imagen(SimpleUploadedFile('a.png', self._img('PNG')))
        self.assertEqual(ext, 'png')
        self.assertTrue(datos.startswith(b'\x89PNG'))

    def test_jpeg_real_ok(self):
        from moodle_upload.views import _validar_imagen
        self.assertEqual(_validar_imagen(SimpleUploadedFile('a.jpg', self._img('JPEG')))[1], 'jpg')

    def test_texto_con_extension_png_se_rechaza(self):
        from moodle_upload.views import _validar_imagen
        with self.assertRaises(ValueError):
            _validar_imagen(SimpleUploadedFile('a.png', b'esto no es una imagen'))

    def test_gif_se_rechaza(self):
        from moodle_upload.views import _validar_imagen
        with self.assertRaises(ValueError):
            _validar_imagen(SimpleUploadedFile('a.png', self._img('GIF')))

    def test_nombre_con_extension_real(self):
        from moodle_upload.views import _nombre_con_ext
        self.assertEqual(_nombre_con_ext('agenda.jpeg', 'png'), 'agenda.png')


class DashboardAdminTests(TestCase):
    def _ctx(self, user):
        from core.admin_dashboard import dashboard_callback
        req = RequestFactory().get('/admin/')
        req.user = User.objects.get(pk=user.pk)
        cache.clear()
        return dashboard_callback(req, {})

    def test_staff_con_un_solo_permiso_no_ve_usuarios_ni_accesos(self):
        u = User.objects.create_user('staff1', password='x', is_staff=True)
        u.user_permissions.add(Permission.objects.get(codename='view_ticket'))
        ctx = self._ctx(u)
        self.assertIsNone(ctx['stat_total_users'])
        self.assertIsNone(ctx['stat_total_actions'])
        self.assertIsNone(ctx['accesos_recientes'])
        self.assertIsNone(ctx['k_accesos_hoy'])
        self.assertEqual(ctx['chart_logins_data'], [])
        self.assertEqual(ctx['k_prestamos'], {})
        self.assertTrue(ctx['k_tickets'])
        self.assertFalse(ctx['ver_usuarios'] or ctx['ver_acciones'] or ctx['ver_accesos'])

    def test_superusuario_ve_todo(self):
        u = User.objects.create_superuser('su1', 'su1@ana-hn.org', 'x')
        ctx = self._ctx(u)
        self.assertEqual(ctx['stat_total_users'], 1)
        self.assertIsNotNone(ctx['accesos_recientes'])
        self.assertEqual(len(ctx['chart_logins_data']), 14)
        for k in ('k_tickets', 'k_prestamos', 'k_agendas', 'k_moodle'):
            self.assertTrue(ctx[k], k)
        self.assertTrue(ctx['ver_usuarios'] and ctx['ver_acciones'] and ctx['ver_accesos'])


class Reenvio2FATests(TestCase):
    def setUp(self):
        cache.clear()
        self.u = User.objects.create_user('dosfa1', 'dosfa1@ana-hn.org', 'x')

    def _post(self, c, **datos):
        with mock.patch('accounts.dosfa.dosfa_activo', return_value=True), \
             mock.patch('accounts.dosfa.necesita_verificar', return_value=True):
            return c.post('/accounts/2fa/', datos)

    def test_dos_reenvios_seguidos_mandan_un_solo_correo(self):
        c = self.client_class(SERVER_NAME=HOST, REMOTE_ADDR='192.168.10.51', secure=True)
        c.force_login(self.u)
        self._post(c, reenviar='1')
        self.assertEqual(len(mail.outbox), 1)
        self._post(c, reenviar='1')
        self.assertEqual(len(mail.outbox), 1)

    def test_reenvio_no_reinicia_intentos(self):
        from accounts.models import Verificacion2FA
        c = self.client_class(SERVER_NAME=HOST, REMOTE_ADDR='192.168.10.52', secure=True)
        c.force_login(self.u)
        self._post(c, reenviar='1')
        v = Verificacion2FA.objects.get(usuario=self.u)
        v.intentos = 3
        # simula que pasó el enfriamiento (código emitido hace 1 minuto)
        from datetime import timedelta
        from django.utils import timezone
        v.codigo_expira = timezone.now() + timedelta(minutes=9)
        v.save()
        self._post(c, reenviar='1')
        v.refresh_from_db()
        self.assertEqual(v.intentos, 3)
        self.assertEqual(len(mail.outbox), 2)


class TextoCsvTests(SimpleTestCase):
    # <--- hecho por claude code (11-dic-2026): CSV de la lista blanca sin inyección de fórmulas
    def test_texto_csv(self):
        from core.excel_seguro import texto_csv
        self.assertEqual(texto_csv('=HYPERLINK("http://x")'), '\'=HYPERLINK("http://x")')
        for v in ('+1', '-1', '@a', '\tx', '\rx'):
            self.assertEqual(texto_csv(v), "'" + v)
        self.assertEqual(texto_csv('Ana López'), 'Ana López')
        self.assertEqual(texto_csv('ana@ana-hn.org'), 'ana@ana-hn.org')
        self.assertEqual(texto_csv(''), '')
        self.assertIsNone(texto_csv(None))
        self.assertEqual(texto_csv(5), 5)
