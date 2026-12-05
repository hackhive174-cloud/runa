"""Tests de la capa SQLite (runa/base.py). Usan una base temporal, nunca datos/runa.db."""

import shutil
import tempfile
import unittest
from pathlib import Path

from runa import base
from tests.test_hallazgos import CAMPOS_PROTOCOLO, CARPETA, cargar_salida
from runa import hallazgos


class TestBase(unittest.TestCase):

    def setUp(self):
        self.carpeta_tmp = tempfile.mkdtemp()
        self.conexion = base.conectar(Path(self.carpeta_tmp) / "prueba.db")
        self.lista = hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@abc123")

    def tearDown(self):
        self.conexion.close()
        shutil.rmtree(self.carpeta_tmp, ignore_errors=True)

    def test_guarda_todos_con_todos_los_campos(self):
        nuevos, actualizados = base.guardar(self.conexion, self.lista)
        self.assertEqual((nuevos, actualizados), (8, 0))
        filas = base.listar(self.conexion)
        self.assertEqual(len(filas), 8)
        for fila in filas:
            for campo in CAMPOS_PROTOCOLO:
                self.assertIn(campo, fila)
            self.assertTrue(fila["escaneado_en"])

    def test_reescanear_no_duplica(self):
        base.guardar(self.conexion, self.lista)
        nuevos, actualizados = base.guardar(self.conexion, self.lista)
        self.assertEqual((nuevos, actualizados), (0, 8))
        self.assertEqual(len(base.listar(self.conexion)), 8)

    def test_reescanear_no_pisa_estado_ni_nota_ia(self):
        base.guardar(self.conexion, self.lista)
        un_id = self.lista[0]["id"]
        self.conexion.execute(
            "UPDATE hallazgos SET estado = 'falso-positivo', nota_ia = 'no es explotable' WHERE id = ?",
            (un_id,))
        # Nuevo escaneo, otro commit
        otra = hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@def456")
        base.guardar(self.conexion, otra)
        fila = [f for f in base.listar(self.conexion) if f["id"] == un_id][0]
        self.assertEqual(fila["estado"], "falso-positivo")
        self.assertEqual(fila["nota_ia"], "no es explotable")
        self.assertEqual(fila["origen_repo"], "objetivo-vulnerable@def456")  # esto sí se actualiza

    def test_listar_ordena_por_severidad(self):
        base.guardar(self.conexion, self.lista)
        severidades = [f["severidad"] for f in base.listar(self.conexion)]
        orden = ["crítica", "alta", "media", "baja", "info"]
        self.assertEqual(severidades, sorted(severidades, key=orden.index))

    def test_listar_por_repo(self):
        base.guardar(self.conexion, self.lista)
        self.assertEqual(len(base.listar(self.conexion, "objetivo-vulnerable")), 8)
        self.assertEqual(len(base.listar(self.conexion, "otro-repo")), 0)


if __name__ == "__main__":
    unittest.main()
