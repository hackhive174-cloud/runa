"""Test de punta a punta: corre Semgrep DE VERDAD sobre objetivo-vulnerable/.

Necesita internet (Semgrep baja las reglas) y tarda ~30 s, así que es opcional:
    $env:RUNA_TEST_SEMGREP=1
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from runa import base
from runa.__main__ import main
from runa.config import RAIZ


@unittest.skipUnless(os.environ.get("RUNA_TEST_SEMGREP"), "poné RUNA_TEST_SEMGREP=1 (usa red)")
class TestPuntaAPunta(unittest.TestCase):

    def test_runa_objetivo_vulnerable(self):
        carpeta_tmp = tempfile.mkdtemp()
        try:
            ruta = Path(carpeta_tmp) / "e2e.db"
            codigo = main([str(RAIZ / "objetivo-vulnerable"), "--base", str(ruta)])
            self.assertEqual(codigo, 0)
            with base.conectar(ruta) as conexion:
                filas = base.listar(conexion)
            conexion.close()
            lugares = {(f["archivo"], f["linea"]) for f in filas}
            for plantado in [("app.py", 19), ("app.py", 28), ("config.py", 6),
                             ("server.js", 13), ("server.js", 22)]:
                self.assertIn(plantado, lugares)
            # Falso positivo plantado: "RegExp" en un split(sep) de una CLI (la IA lo descarta)
            self.assertIn(("cli.js", 11), lugares)
            self.assertEqual(len(filas), len(lugares), "hay hallazgos repetidos")
        finally:
            shutil.rmtree(carpeta_tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
