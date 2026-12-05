"""Tests del parser/deduplicador (runa/hallazgos.py). Sin red: usan una salida real
de Semgrep guardada en tests/muestras/semgrep_objetivo.json (16 disparos sobre objetivo-vulnerable/).
"""

import json
import unittest

from runa import hallazgos
from runa.config import RAIZ

CARPETA = RAIZ / "objetivo-vulnerable"
CAMPOS_PROTOCOLO = ["id", "archivo", "linea", "regla", "severidad", "categoria",
                    "fragmento", "estado", "nota_ia", "origen_repo"]


def cargar_salida():
    with open(RAIZ / "tests" / "muestras" / "semgrep_objetivo.json", encoding="utf-8") as f:
        return json.load(f)


class TestHallazgosObjetivo(unittest.TestCase):
    """La salida real del objetivo vulnerable se convierte bien."""

    def setUp(self):
        self.lista = hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@abc123")
        self.por_lugar = {(h["archivo"], h["linea"]): h for h in self.lista}

    def test_deduplica_16_disparos_en_8_hallazgos(self):
        self.assertEqual(len(cargar_salida()["results"]), 16)
        self.assertEqual(len(self.lista), 8)

    def test_los_5_bugs_plantados_estan_una_sola_vez(self):
        plantados = {
            ("app.py", 19): "inyección SQL",
            ("app.py", 28): "XSS",
            ("config.py", 6): "secretos hardcodeados",
            ("server.js", 13): "inyección SQL",
            ("server.js", 22): "XSS",
        }
        for lugar, categoria in plantados.items():
            self.assertIn(lugar, self.por_lugar, f"falta el bug plantado {lugar}")
            self.assertEqual(self.por_lugar[lugar]["categoria"], categoria, lugar)
        # La SQLi de app.py: 5 reglas, 1 solo hallazgo
        sqli = self.por_lugar[("app.py", 19)]
        self.assertEqual(len(sqli["reglas"].split(", ")), 5)
        self.assertEqual(sum(1 for h in self.lista if h["categoria"] == "inyección SQL"), 2)
        self.assertEqual(sum(1 for h in self.lista if h["categoria"] == "XSS"), 2)

    def test_todos_los_campos_del_protocolo(self):
        for h in self.lista:
            for campo in CAMPOS_PROTOCOLO:
                self.assertIn(campo, h)
            self.assertEqual(h["estado"], "nuevo")
            self.assertEqual(h["nota_ia"], "")
            self.assertEqual(h["origen_repo"], "objetivo-vulnerable@abc123")
            self.assertIn(h["severidad"], hallazgos.SEVERIDADES)
            self.assertTrue(h["fragmento"], f"fragmento vacío en {h['archivo']}:{h['linea']}")

    def test_fragmento_tiene_el_codigo_real(self):
        frag = self.por_lugar[("app.py", 19)]["fragmento"]
        self.assertIn("  19 | ", frag)
        self.assertIn("cursor.execute(f\"SELECT", frag)
        self.assertNotIn("requires login", frag)

    def test_severidad_es_la_maxima_del_grupo(self):
        # La SQLi de app.py tiene disparos WARNING y ERROR -> alta
        self.assertEqual(self.por_lugar[("app.py", 19)]["severidad"], "alta")

    def test_id_estable_y_sin_commit(self):
        # Mismo repo con otro commit -> mismos ids (para no perder el triage)
        otra = hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@zzz999")
        self.assertEqual(sorted(h["id"] for h in otra), sorted(h["id"] for h in self.lista))
        self.assertEqual(len({h["id"] for h in self.lista}), len(self.lista))


class TestAgrupar(unittest.TestCase):
    """Casos chicos armados a mano."""

    def disparo(self, archivo, inicio, fin, regla="r"):
        return {"archivo": archivo, "inicio": inicio, "fin": fin, "regla": regla,
                "severidad": "media", "categoria": "XSS", "mensaje": ""}

    def test_rangos_que_se_pisan_se_juntan(self):
        grupos = hallazgos.agrupar([self.disparo("a.py", 16, 19), self.disparo("a.py", 19, 19)])
        self.assertEqual(len(grupos), 1)

    def test_rangos_separados_no_se_juntan(self):
        grupos = hallazgos.agrupar([self.disparo("a.py", 10, 10), self.disparo("a.py", 12, 12)])
        self.assertEqual(len(grupos), 2)

    def test_misma_linea_en_otro_archivo_no_se_junta(self):
        grupos = hallazgos.agrupar([self.disparo("a.py", 5, 5), self.disparo("b.py", 5, 5)])
        self.assertEqual(len(grupos), 2)

    def test_rango_gigante_no_se_come_otros_bugs(self):
        grupos = hallazgos.agrupar([self.disparo("a.py", 1, 100),
                                    self.disparo("a.py", 10, 10),
                                    self.disparo("a.py", 50, 50)])
        self.assertEqual(len(grupos), 3)

    def test_rutas_de_windows_se_normalizan(self):
        salida = {"results": [{"check_id": "x", "path": ".\\src\\app.py",
                               "start": {"line": 1}, "end": {"line": 1},
                               "extra": {"severity": "INFO", "metadata": {}}}]}
        self.assertEqual(hallazgos.disparos_de(salida)[0]["archivo"], "src/app.py")


class TestCategoria(unittest.TestCase):

    def test_nombre_de_regla_gana_a_metadata_equivocada(self):
        # tainted-sql-string viene con vulnerability_class "Mass Assignment" (mal)
        meta = {"vulnerability_class": ["Mass Assignment"], "cwe": ["CWE-915: ..."]}
        self.assertEqual(hallazgos.categoria_de("x.tainted-sql-string", meta), "inyección SQL")

    def test_cwe_si_la_regla_no_dice_nada(self):
        self.assertEqual(hallazgos.categoria_de("x.algo-raro", {"cwe": "cwe-22"}), "path traversal")

    def test_otro_si_no_hay_pistas(self):
        self.assertEqual(hallazgos.categoria_de("x.algo", {"vulnerability_class": ["Other"]}), "otro")


if __name__ == "__main__":
    unittest.main()
