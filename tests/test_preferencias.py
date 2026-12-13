"""Tests de runa/preferencias.py: el motor de la IA elegido en la tuerca se recuerda (archivo temporal)."""

import shutil
import tempfile
import unittest
from pathlib import Path

from runa import config, preferencias


class TestPreferencias(unittest.TestCase):

    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.ruta = self.carpeta / "sub" / "preferencias.json"

    def tearDown(self):
        shutil.rmtree(self.carpeta, ignore_errors=True)

    def test_por_defecto_es_local(self):
        self.assertEqual(config.IA_MOTOR, "local")
        self.assertEqual(preferencias.motor_ia(self.ruta), "local")

    def test_guarda_y_recuerda(self):
        preferencias.guardar_motor_ia("claude", self.ruta)
        self.assertEqual(preferencias.motor_ia(self.ruta), "claude")
        preferencias.guardar("otra", 1, self.ruta)                  # no pisa lo demás
        self.assertEqual(preferencias.motor_ia(self.ruta), "claude")

    def test_motor_invalido(self):
        with self.assertRaises(ValueError):
            preferencias.guardar_motor_ia("gpt", self.ruta)

    def test_archivo_roto_o_valor_raro_vuelve_al_defecto(self):
        self.ruta.parent.mkdir(parents=True)
        self.ruta.write_text("{roto", encoding="utf-8")
        self.assertEqual(preferencias.motor_ia(self.ruta), "local")
        self.ruta.write_text('{"ia_motor": "gpt"}', encoding="utf-8")
        self.assertEqual(preferencias.motor_ia(self.ruta), "local")
