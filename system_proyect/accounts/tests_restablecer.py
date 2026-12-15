# <--- hecho por claude code (15-dic-2026): pruebas del restablecimiento masivo por enlace (settings_test, correo locmem)
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group, User
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase
from django.utils import timezone

from accounts import restablecer as rs
from accounts.models import LoteRestablecimiento, RestablecimientoUsuario

HOST = {'SERVER_NAME': 'servicios.ana-hn.org'}
VIEJA = 'Vieja-Clave-123!'
NUEVA = 'Nueva-Clave-9876!'


class _Base(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('root_t', 'root_t@ana-hn.org', 'Admin-Clave-123!')
        self.otro_super = User.objects.create_superuser('super2', 'super2@ana-hn.org', VIEJA)
        self.ana = User.objects.create_user('ana', 'ana@ana-hn.org', VIEJA, first_name='Ana')
        self.beto = User.objects.create_user('beto', 'beto@ana-hn.org', VIEJA)
        self.ext = User.objects.create_user('ext', 'ext@gmail.com', VIEJA)
        self.mant = User.objects.create_user('mantenimiento', 'mantenimiento@ana-hn.org', VIEJA)
        cache.clear()   # el candado anti doble clic vive en la caché
        self.c = Client()
        self.c.force_login(self.admin)

    def lanzar(self, **extra):
        data = {'alcance': 'todos', 'confirmar': 'RESTABLECER'}
        data.update(extra)
        return self.c.post('/accounts/settings/restablecer/', data, **HOST)

    def enlace_de(self, correo):
        m = [x for x in mail.outbox if x.to == [correo]][-1]
        return re.search(r'https?://[^/]+(/accounts/restablecer/\S+)', m.body).group(1), m


class LanzarTests(_Base):
    def test_no_superusuario_403(self):
        c = Client()
        c.force_login(self.ana)
        self.assertEqual(c.get('/accounts/settings/restablecer/', **HOST).status_code, 403)
        self.assertEqual(c.post('/accounts/settings/restablecer/', {'alcance': 'todos', 'confirmar': 'RESTABLECER'}, **HOST).status_code, 403)

    def test_vista_previa_no_cambia_nada(self):
        r = self.c.get('/accounts/settings/restablecer/?previa=1&alcance=todos', **HOST)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.context['previa']['enviar']), 2)          # ana, beto
        self.assertEqual(len(r.context['previa']['compartidas']), 1)     # mantenimiento
        self.assertEqual(len(r.context['previa']['sin_envio']), 1)       # ext
        self.assertEqual(r.context['previa']['excluidos_super'], 1)      # super2 (root_t es el actor)
        self.assertTrue(User.objects.get(pk=self.ana.pk).has_usable_password())
        self.assertEqual(LoteRestablecimiento.objects.count(), 0)

    def test_sin_confirmacion_no_lanza(self):
        self.lanzar(confirmar='nada')
        self.assertEqual(LoteRestablecimiento.objects.count(), 0)
        self.assertTrue(User.objects.get(pk=self.ana.pk).has_usable_password())

    def test_lanzar_invalida_clave_vieja_y_excluye(self):
        sesion = Client()
        sesion.force_login(self.ana)
        self.assertTrue(Session.objects.exists())
        self.lanzar()
        lote = LoteRestablecimiento.objects.get()
        self.assertEqual(sorted(i.username for i in lote.items.all()), ['ana', 'beto'])
        self.assertFalse(self.client.login(username='ana', password=VIEJA))
        for u in (self.otro_super, self.ext, self.mant, self.admin):
            self.assertTrue(User.objects.get(pk=u.pk).has_usable_password(), u.username)
        # sesiones: la de ana ya no sirve y la del admin que lanza sigue viva
        self.assertEqual(sesion.get('/accounts/settings/', **HOST).status_code, 302)
        self.assertEqual(self.c.get('/accounts/settings/restablecer/', **HOST).status_code, 200)
        self.assertEqual(User.objects.count(), 6)   # nada se borra

    def test_doble_clic_no_lanza_dos_lotes(self):
        self.lanzar()
        self.lanzar()
        self.assertEqual(LoteRestablecimiento.objects.count(), 1)

    def test_incluir_superusuarios(self):
        self.lanzar(incluir_super='1')
        nombres = {i.username for i in LoteRestablecimiento.objects.get().items.all()}
        self.assertIn('super2', nombres)
        self.assertNotIn('root_t', nombres)   # el actor nunca entra

    def test_suplantacion_bloquea(self):
        s = self.c.session
        s['tc_suplantador_id'] = self.admin.pk
        s.save()
        self.assertEqual(self.lanzar().status_code, 403)
        self.assertEqual(LoteRestablecimiento.objects.count(), 0)

    def test_alcance_grupo_y_manual(self):
        g = Group.objects.create(name='grupo_x')
        self.ana.groups.add(g)
        self.lanzar(alcance='grupo', grupos='grupo_x')
        self.assertEqual([i.username for i in LoteRestablecimiento.objects.get().items.all()], ['ana'])
        self.lanzar(alcance='manual', ids=str(self.beto.pk))
        self.assertEqual(LoteRestablecimiento.objects.count(), 2)

    def test_excel_sin_envio(self):
        r = self.c.get('/accounts/settings/restablecer/sin-envio.xlsx?alcance=todos', **HOST)
        self.assertEqual(r.status_code, 200)
        self.assertIn('spreadsheetml', r['Content-Type'])


class EnvioYEnlaceTests(_Base):
    def setUp(self):
        super().setUp()
        self.lanzar()
        mail.outbox.clear()

    def test_correo_sin_contrasena_y_enlace_unico(self):
        call_command('enviar_restablecimiento', stdout=mock.Mock())
        self.assertEqual(len(mail.outbox), 2)
        ruta, msg = self.enlace_de('ana@ana-hn.org')
        self.assertNotIn(VIEJA, msg.body + msg.alternatives[0][0])
        self.assertNotIn('Contraseña:', msg.body)
        self.assertTrue(RestablecimientoUsuario.objects.get(username='ana').estado == 'enviado')
        # el enlace abre el formulario, guarda la clave y marca completado
        r = self.client.get(ruta, **HOST, follow=True)
        self.assertTrue(r.context['validlink'])
        post_url = r.redirect_chain[-1][0] if r.redirect_chain else ruta
        r = self.client.post(post_url, {'new_password1': NUEVA, 'new_password2': NUEVA}, **HOST)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(self.client.login(username='ana', password=NUEVA))
        self.assertFalse(Client().login(username='ana', password=VIEJA))
        self.assertEqual(RestablecimientoUsuario.objects.get(username='ana').estado, 'completado')
        self.assertIsNotNone(RestablecimientoUsuario.objects.get(username='ana').completado_en)
        # un solo uso
        r = Client().get(ruta, **HOST, follow=True)
        self.assertFalse(r.context['validlink'])

    def test_caducidad_7_dias(self):
        call_command('enviar_restablecimiento', stdout=mock.Mock())
        ruta, _ = self.enlace_de('beto@ana-hn.org')
        futuro = rs.generador._now() + timedelta(days=rs.VALIDEZ_DIAS, hours=1)
        with mock.patch.object(rs.GeneradorTokenRestablecimiento, '_now', return_value=futuro):
            r = Client().get(ruta, **HOST, follow=True)
        self.assertFalse(r.context['validlink'])
        dentro = rs.generador._now() + timedelta(days=rs.VALIDEZ_DIAS - 1)
        with mock.patch.object(rs.GeneradorTokenRestablecimiento, '_now', return_value=dentro):
            r = Client().get(ruta, **HOST, follow=True)
        self.assertTrue(r.context['validlink'])

    def test_token_de_recuperacion_normal_no_sirve(self):
        from django.contrib.auth.tokens import default_token_generator
        self.assertFalse(rs.generador.check_token(self.ana, default_token_generator.make_token(self.ana)))

    def test_simulacro_no_envia(self):
        call_command('enviar_restablecimiento', '--simulacro', stdout=mock.Mock())
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(RestablecimientoUsuario.objects.filter(estado='pendiente').count(), 2)

    def test_limite_por_corrida_y_reintentar(self):
        call_command('enviar_restablecimiento', '--max', '1', stdout=mock.Mock())
        self.assertEqual(len(mail.outbox), 1)
        with mock.patch('django.core.mail.EmailMultiAlternatives.send', side_effect=OSError('smtp caído')):
            call_command('enviar_restablecimiento', stdout=mock.Mock())
        self.assertEqual(RestablecimientoUsuario.objects.filter(estado='error').count(), 1)
        call_command('enviar_restablecimiento', '--reintentar', stdout=mock.Mock())
        self.assertEqual(RestablecimientoUsuario.objects.filter(estado='enviado').count(), 2)

    def test_reenviar_invalida_enlace_anterior(self):
        call_command('enviar_restablecimiento', stdout=mock.Mock())
        ruta_vieja, _ = self.enlace_de('ana@ana-hn.org')
        lote = LoteRestablecimiento.objects.get()
        item = lote.items.get(username='ana')
        self.c.post(f'/accounts/settings/restablecer/lote/{lote.pk}/', {'accion': 'reenviar_usuario', 'item': item.pk}, **HOST)
        ruta_nueva, _ = self.enlace_de('ana@ana-hn.org')
        self.assertNotEqual(ruta_vieja, ruta_nueva)
        self.assertFalse(Client().get(ruta_vieja, **HOST, follow=True).context['validlink'])
        self.assertTrue(Client().get(ruta_nueva, **HOST, follow=True).context['validlink'])

    def test_enviar_ahora_desde_la_web(self):
        lote = LoteRestablecimiento.objects.get()
        self.c.post(f'/accounts/settings/restablecer/lote/{lote.pk}/', {'accion': 'enviar_ahora'}, **HOST)
        self.assertEqual(len(mail.outbox), 2)

    def test_tokens_no_se_intercambian(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        self.ana.refresh_from_db()   # setUp ya lanzó el lote: la clave en BD cambió
        uid = urlsafe_base64_encode(force_bytes(self.ana.pk))
        normal =default_token_generator.make_token(self.ana)
        propio = rs.generador.make_token(self.ana)
        r = Client().get(f'/accounts/restablecer/{uid}/{normal}/', **HOST, follow=True)
        self.assertFalse(r.context['validlink'])
        r = Client().get(f'/accounts/reset/{uid}/{propio}/', **HOST, follow=True)
        self.assertFalse(r.context['validlink'])
        r = Client().get(f'/accounts/restablecer/{uid}/{propio}/', **HOST, follow=True)
        self.assertTrue(r.context['validlink'])
