# <--- hecho por claude code (30-nov-2026): Respaldo y limpieza — las marcas (M2M) del reporte se borran con él; lo ajeno cancela todo.
import glob
import tempfile
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, override_settings

from conducta.models import IncisoConductual, MateriaDocenteColegio, ReporteConductual
from core import limpieza_modulos as lm


class LimpiezaConductaTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for ctx in (patch.object(lm, 'DIRECTORIO', self.tmp.name), override_settings(MEDIA_ROOT=self.tmp.name)):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)
        self.user = User.objects.create_user('limpieza_test', password='x')
        self.inciso = IncisoConductual.objects.create(**self._minimos(IncisoConductual))
        self.reporte = ReporteConductual.objects.create(**self._minimos(ReporteConductual))
        self.reporte.incisos_leve.add(self.inciso)

    def _minimos(self, model):
        """Valores mínimos para los campos obligatorios sin default."""
        out = {}
        for f in model._meta.concrete_fields:
            if f.primary_key or f.has_default() or f.null or getattr(f, 'auto_now', False) or getattr(f, 'auto_now_add', False):
                continue
            if f.is_relation:
                out[f.name] = self.user if f.related_model is User else f.related_model.objects.create(**self._minimos(f.related_model))
            elif f.choices:
                out[f.name] = f.choices[0][0]
            elif f.get_internal_type() == 'DateField':
                out[f.name] = '2026-11-30'
            elif f.get_internal_type() == 'DateTimeField':
                out[f.name] = '2026-11-30 08:00'
            elif 'Integer' in f.get_internal_type():
                out[f.name] = 1
            elif not f.blank:
                out[f.name] = 'x'
        return out

    def test_borra_marcas_conserva_incisos_y_se_restaura(self):
        nombre = lm.crear_respaldo(['conducta'], self.user)
        total = lm.limpiar(nombre)
        self.assertEqual(total['conducta.ReporteConductual_incisos_leve'], 1)
        self.assertFalse(ReporteConductual.objects.exists())
        self.assertTrue(IncisoConductual.objects.filter(pk=self.inciso.pk).exists())
        # el respaldo devuelve el reporte CON sus marcas
        import os
        import zipfile
        with zipfile.ZipFile(lm.ruta_respaldo(nombre)) as z:
            z.extractall(os.path.join(self.tmp.name, 'r'))
        call_command('loaddata', *glob.glob(os.path.join(self.tmp.name, 'r', 'datos', 'conducta.*.json')), verbosity=0)
        r = ReporteConductual.objects.get(pk=self.reporte.pk)
        self.assertEqual(list(r.incisos_leve.all()), [self.inciso])

    def test_tabla_ajena_sigue_cancelando_todo(self):
        nombre = lm.crear_respaldo(['conducta'], self.user)
        with patch.object(lm, '_intermedias', return_value=set()):
            with self.assertRaises(lm.Rechazo):
                lm.limpiar(nombre)
        self.assertEqual(ReporteConductual.objects.get(pk=self.reporte.pk).incisos_leve.count(), 1)

    def test_solo_intermedias_de_los_modelos_que_se_borran(self):
        labels = [m._meta.label for m in lm.tablas_borrar('conducta')]
        self.assertEqual(lm._intermedias(labels), {'conducta.ReporteConductual_incisos_' + n for n in ('leve', 'grave', 'muygrave')})
        self.assertNotIn(MateriaDocenteColegio.coordinadores.through._meta.label, lm._intermedias(labels))


class RestaurarTests(LimpiezaConductaTests):
    """<--- hecho por claude code (07-dic-2026): paso 3 «Restaurar»."""

    def _zip_con(self, base, extra):
        """Copia del respaldo `base` con archivos extra {nombre_en_zip: bytes}."""
        import os
        import zipfile
        destino = os.path.join(self.tmp.name, 'otro.zip')
        with zipfile.ZipFile(lm.ruta_respaldo(base)) as src, zipfile.ZipFile(destino, 'w') as dst:
            for i in src.infolist():
                dst.writestr(i, src.read(i.filename))
            for n, b in extra.items():
                dst.writestr(n, b)
        return destino

    def test_restaura_lo_borrado_con_marcas_y_no_duplica(self):
        nombre = lm.crear_respaldo(['conducta'], self.user)
        n_hist = ReporteConductual.history.count()
        lm.limpiar(nombre)
        self.assertFalse(ReporteConductual.objects.exists())
        an = lm.analizar(lm.ruta_respaldo(nombre))
        self.assertGreaterEqual(an['agregar'], 1)
        res = lm.restaurar(lm.ruta_respaldo(nombre))
        self.assertEqual(res['tablas']['conducta.ReporteConductual'], 1)
        r = ReporteConductual.objects.get(pk=self.reporte.pk)
        self.assertEqual(list(r.incisos_leve.all()), [self.inciso])
        self.assertEqual(ReporteConductual.history.count(), n_hist)   # el historial vuelve tal cual, sin filas nuevas
        # segunda vez: nada que agregar, nada se duplica
        self.assertEqual(lm.analizar(lm.ruta_respaldo(nombre))['agregar'], 0)
        self.assertEqual(lm.restaurar(lm.ruta_respaldo(nombre))['tablas'], {})
        self.assertEqual(ReporteConductual.objects.count(), 1)

    def test_no_pisa_lo_que_ya_existe(self):
        nombre = lm.crear_respaldo(['conducta'], self.user)
        campo = next(f.name for f in ReporteConductual._meta.concrete_fields
                     if f.get_internal_type() in ('CharField', 'TextField') and not f.choices and f.max_length != 0)
        ReporteConductual.objects.filter(pk=self.reporte.pk).update(**{campo: 'cambiado despues'})
        lm.restaurar(lm.ruta_respaldo(nombre))
        self.assertEqual(getattr(ReporteConductual.objects.get(pk=self.reporte.pk), campo), 'cambiado despues')

    def test_rechaza_zip_con_tablas_ajenas(self):
        import json
        from django.contrib.auth.models import User as U
        nombre = lm.crear_respaldo(['conducta'], self.user)
        lm.limpiar(nombre)
        malo = self._zip_con(nombre, {'datos/auth.user.json': json.dumps([{'model': 'auth.user', 'pk': 999, 'fields': {
            'username': 'intruso', 'password': 'x', 'is_superuser': True, 'is_staff': True}}])})
        with self.assertRaises(lm.Rechazo):
            lm.restaurar(malo)
        self.assertFalse(U.objects.filter(username='intruso').exists())
        self.assertFalse(ReporteConductual.objects.exists())   # rechazado ENTERO: tampoco volvió lo de conducta

    def test_archivos_solo_dentro_de_media_y_sin_reemplazar(self):
        import os
        nombre = lm.crear_respaldo(['conducta'], self.user)
        os.makedirs(os.path.join(self.tmp.name, 'conducta'), exist_ok=True)
        existente = os.path.join(self.tmp.name, 'conducta', 'ya.jpg')
        with open(existente, 'wb') as f:
            f.write(b'original')
        z = self._zip_con(nombre, {'media/conducta/ya.jpg': b'otro', 'media/conducta/nuevo.jpg': b'nuevo',
                                   'media/../../fuera.jpg': b'x', 'media/conducta/malo.php': b'<?php'})
        res = lm.restaurar(z)
        self.assertEqual(res['archivos'], 1)
        with open(existente, 'rb') as f:
            self.assertEqual(f.read(), b'original')
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, 'conducta', 'nuevo.jpg')))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'conducta', 'malo.php')))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.tmp.name), 'fuera.jpg')))

    def test_subido_sirve_para_restaurar_no_para_limpiar(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        import time
        base = lm.crear_respaldo(['conducta'], self.user)
        time.sleep(1.1)   # el nombre lleva la hora con segundos
        with open(lm.ruta_respaldo(base), 'rb') as f:
            nombre = lm.guardar_subido(SimpleUploadedFile('mi_respaldo.zip', f.read()), self.user)
        fila = next(r for r in lm.listar_respaldos() if r['nombre'] == nombre)
        self.assertTrue(fila['subido'])
        self.assertFalse(fila['vigente'])
        with self.assertRaises(lm.Rechazo):
            lm.limpiar(nombre)
        self.assertTrue(ReporteConductual.objects.exists())

    def test_zip_que_no_es_respaldo(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        with self.assertRaises(lm.Rechazo):
            lm.guardar_subido(SimpleUploadedFile('x.zip', b'no es zip'), self.user)


class SoloRespaldoTests(TestCase):
    """<--- hecho por claude code (16-dic-2026): Inventario y Servicio técnico son SOLO RESPALDO (nunca se limpian)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for ctx in (patch.object(lm, 'DIRECTORIO', self.tmp.name), override_settings(MEDIA_ROOT=self.tmp.name)):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)
        self.user = User.objects.create_user('solo_resp', password='x')
        from inventario.models import Computadora
        from mantenimiento.models import TipoFalla
        self.comp = Computadora.objects.create(**{**LimpiezaConductaTests._minimos(self, Computadora), 'asset_id': 'ANA-T-1'})
        self.falla = TipoFalla.objects.create(**LimpiezaConductaTests._minimos(self, TipoFalla))

    def test_claves_y_banderas(self):
        for c in ('inventario', 'servicio_tecnico'):
            m = lm.POR_CLAVE[c]
            self.assertTrue(m['solo_respaldo'])
            self.assertEqual(m['borrar'], [])
            self.assertTrue(m['conservar'])
        self.assertNotIn('servicio', lm.POR_CLAVE)
        self.assertIn('servicio', lm.RETIRADOS)
        self.assertIn('inventario.ItemGeneral', lm.POR_CLAVE['inventario']['conservar'])
        self.assertIn('mantenimiento.FotoMantenimiento', lm.POR_CLAVE['servicio_tecnico']['conservar'])
        self.assertNotIn('datashow.ReservaDataShow', lm.POR_CLAVE['inventario']['conservar'])

    def test_web_no_crea_pero_comando_si_y_se_lee(self):
        with self.assertRaises(ValueError):
            lm.crear_respaldo(['inventario'], self.user)
        nombre = lm.crear_respaldo(['inventario', 'servicio_tecnico'], self.user, desde_comando=True)
        import zipfile
        with zipfile.ZipFile(lm.ruta_respaldo(nombre)) as z:
            nombres = set(z.namelist())
        for t in ('inventario.Computadora', 'inventario.HistoricalComputadora', 'mantenimiento.TipoFalla',
                  'mantenimiento.HistoricalMaintenanceRecord', 'mantenimiento.FotoMantenimiento'):
            self.assertIn(f'datos/{t}.json', nombres)
        an = lm.analizar(lm.ruta_respaldo(nombre))
        self.assertEqual(an['agregar'], 0)
        self.assertEqual(an['conflictos'], [])

    def test_limpiar_se_niega_incluso_manipulado(self):
        import json
        import os
        nombre = lm.crear_respaldo(['inventario'], self.user, desde_comando=True)
        with self.assertRaises(lm.Rechazo):
            lm.limpiar(nombre)
        p = lm.ruta_respaldo(nombre)[:-4] + '.json'   # manifiesto manipulado: sin bandera y con «borrar» de inventario
        man = lm.leer_manifiesto(nombre)
        man.pop('solo_respaldo', None)
        man['borrar'] = ['inventario.Computadora']
        with open(p, 'w') as f:
            json.dump(man, f)
        with self.assertRaises(lm.Rechazo):
            lm.limpiar(nombre)
        os.remove(p)
        mixto = lm.crear_respaldo(['conducta', 'inventario'], self.user, desde_comando=True)
        with self.assertRaises(lm.Rechazo):
            lm.limpiar(mixto)
        from inventario.models import Computadora
        self.assertTrue(Computadora.objects.filter(pk=self.comp.pk).exists())

    def test_respaldo_viejo_servicio_sigue_rechazado(self):
        import json
        import os
        import zipfile
        nombre = lm.crear_respaldo(['inventario'], self.user, desde_comando=True)
        malo = os.path.join(self.tmp.name, 'viejo.zip')
        with zipfile.ZipFile(lm.ruta_respaldo(nombre)) as src, zipfile.ZipFile(malo, 'w') as dst:
            for i in src.infolist():
                if i.filename != 'manifiesto.json':
                    dst.writestr(i, src.read(i.filename))
            man = json.loads(src.read('manifiesto.json'))
            dst.writestr('manifiesto.json', json.dumps(dict(man, modulos=['servicio'])))
            dst.writestr('datos/otra.Cosa.json', '[]')
        with self.assertRaises(lm.Rechazo):
            lm.restaurar(malo)

    def test_aviso_de_campo_unico_que_choca(self):
        from inventario.models import Computadora
        nombre = lm.crear_respaldo(['inventario'], self.user, desde_comando=True)
        Computadora.objects.filter(pk=self.comp.pk).delete()
        Computadora.objects.create(**{**LimpiezaConductaTests._minimos(self, Computadora), 'asset_id': 'ANA-T-1'})
        an = lm.analizar(lm.ruta_respaldo(nombre))
        self.assertTrue(any(c['campo'] == 'asset_id' for c in an['conflictos']))
        with self.assertRaises(lm.Rechazo):
            lm.restaurar(lm.ruta_respaldo(nombre))
