"""Tests de limpiar el historial de hallazgos (runa borrar / base.borrar_hallazgos). Base temporal."""

import contextlib
import io

from runa import base
from runa.__main__ import main
from tests.test_revision import ID_SQLI_PY
from tests.test_triage import ConBaseTemporal


class TestBorrar(ConBaseTemporal):

    def correr(self, *args):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            codigo = main(["borrar", *args, "--base", str(self.ruta_base)])
        return codigo, salida.getvalue()

    def cuantos(self):
        return len(base.listar(self.conexion))

    def test_base_borra_solo_esos_ids(self):
        self.assertEqual(self.cuantos(), 8)
        self.assertEqual(base.borrar_hallazgos(self.conexion, [ID_SQLI_PY, ID_SQLI_PY, "no-existe"]), 1)
        self.assertEqual(self.cuantos(), 7)

    def test_sin_si_no_borra(self):
        codigo, texto = self.correr()
        self.assertEqual(codigo, 0)
        self.assertIn("Borraría 8", texto)
        self.assertEqual(self.cuantos(), 8)

    def test_con_filtros_y_si(self):
        base.marcar(self.conexion, ID_SQLI_PY, "falso-positivo")
        codigo, texto = self.correr("--estado", "falso-positivo", "--si")
        self.assertIn("Borrados 1", texto)
        self.assertEqual(self.cuantos(), 7)
        self.assertIn("nada que borrar", self.correr("--repo", "otro-repo", "--si")[1])
        self.correr("--si")
        self.assertEqual(self.cuantos(), 0)

    def test_estado_invalido(self):
        with self.assertRaises(SystemExit):
            self.correr("--estado", "inventado", "--si")
