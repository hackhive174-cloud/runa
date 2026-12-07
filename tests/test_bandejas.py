"""Tests de las bandejas (runa/bandejas.py): metadata de reglas, historial por regla y silenciado.

Base temporal y datos de prueba armados a mano (sin Semgrep, sin red).
"""

import contextlib
import io
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from runa import bandejas, base, hallazgos, ia, reporte
from runa.__main__ import main

REGLA_RUIDOSA = "javascript.lang.regex_injection_dos"


def resultado(regla, linea, metadata, archivo="a.js"):
    """Un resultado crudo de Semgrep (lo mínimo que lee el parser)."""
    return {"check_id": regla, "path": archivo, "start": {"line": linea}, "end": {"line": linea},
            "extra": {"severity": "ERROR", "message": "m", "metadata": metadata}}


def hallazgo(id_, regla, sub=None, conf=None, estado="nuevo", repo="repo-x"):
    return {"id": id_, "archivo": "a.js", "linea": 1,
            "regla": regla, "severidad": "alta", "categoria": "otro", "fragmento": "x", "estado": estado,
            "nota_ia": "", "origen_repo": f"{repo}@abc", "linea_fin": 1, "mensaje": "", "reglas": regla,
            "carpeta": None, "subcategoria": sub, "confianza": conf}


class ConBase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ruta_base = self.tmp / "prueba.db"
        self.conexion = base.conectar(self.ruta_base)

    def tearDown(self):
        self.conexion.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def bandeja_de(self, id_):
        h = next(h for h in bandejas.anotar(self.conexion, base.listar(self.conexion)) if h["id"] == id_)
        return h["bandeja"], h["motivo_bandeja"]

    def correr(self, *args):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
            codigo = main([*args, "--base", str(self.ruta_base)])
        return codigo, salida.getvalue()


class TestMetadata(unittest.TestCase):

    def test_clasificacion(self):
        P, S = bandejas.PRINCIPAL, bandejas.SECUNDARIA
        self.assertEqual(bandejas.por_metadata("vuln", "HIGH")[0], P)
        self.assertEqual(bandejas.por_metadata("vuln", "MEDIUM")[0], P)
        self.assertEqual(bandejas.por_metadata(None, None), (P, ""))          # sin metadata: principal
        self.assertEqual(bandejas.por_metadata("audit", "HIGH")[0], S)
        self.assertEqual(bandejas.por_metadata("vuln", "LOW")[0], S)
        self.assertEqual(bandejas.por_metadata(None, "LOW")[0], S)
        self.assertIn("audit", bandejas.por_metadata("audit", "LOW")[1])

    def test_parser_guarda_la_metadata(self):
        salida = {"results": [
            resultado("r.audit", 1, {"subcategory": ["audit"], "confidence": "LOW",
                                     "likelihood": "LOW", "impact": "HIGH"}),
            resultado("r.sin", 30, {}),
        ]}
        lista = {h["linea"]: h for h in hallazgos.hallazgos_de(salida, ".", "repo@1")}
        self.assertEqual((lista[1]["subcategoria"], lista[1]["confianza"], lista[1]["probabilidad"],
                          lista[1]["impacto"]), ("audit", "LOW", "LOW", "HIGH"))
        self.assertEqual((lista[30]["subcategoria"], lista[30]["confianza"]), (None, None))

    def test_grupo_usa_la_regla_mas_confiable(self):
        # Mismo bug visto por una regla audit/LOW (más angosta: es la "principal" del grupo) y una vuln
        salida = {"results": [
            resultado("r.audit", 5, {"subcategory": ["audit"], "confidence": "LOW"}),
            {**resultado("r.vuln", 4, {"subcategory": ["vuln"], "confidence": "MEDIUM"}),
             "end": {"line": 5}},
        ]}
        [h] = hallazgos.hallazgos_de(salida, ".", "repo@1")
        self.assertEqual(h["regla"], "r.audit")
        self.assertEqual(bandejas.por_metadata(h["subcategoria"], h["confianza"])[0], bandejas.PRINCIPAL)


class TestBandejasEnLaBase(ConBase):

    def test_a_audit_low_va_a_secundaria_y_b_sin_metadata_a_principal(self):
        base.guardar(self.conexion, [hallazgo("aa01", "r.audit", "audit", "LOW"),
                                     hallazgo("bb02", "r.sin")])
        self.assertEqual(self.bandeja_de("aa01")[0], bandejas.SECUNDARIA)
        self.assertEqual(self.bandeja_de("bb02"), (bandejas.PRINCIPAL, ""))
        principal, fuera = bandejas.listar(self.conexion, bandeja=bandejas.PRINCIPAL)
        self.assertEqual(([h["id"] for h in principal], fuera), (["bb02"], 1))

    def test_base_vieja_se_migra_y_queda_en_principal(self):
        vieja = self.tmp / "vieja.db"
        con = sqlite3.connect(vieja)
        con.execute("CREATE TABLE hallazgos (id TEXT PRIMARY KEY, archivo TEXT NOT NULL, linea INTEGER NOT NULL, "
                    "regla TEXT NOT NULL, severidad TEXT NOT NULL, categoria TEXT NOT NULL, fragmento TEXT NOT NULL, "
                    "estado TEXT NOT NULL DEFAULT 'nuevo', nota_ia TEXT NOT NULL DEFAULT '', origen_repo TEXT NOT NULL)")
        con.execute("INSERT INTO hallazgos VALUES ('abcd1234abcd','a.py',1,'r','alta','otro','x','nuevo','','v@1')")
        con.commit()
        con.close()
        con = base.conectar(vieja)
        try:
            [h] = bandejas.anotar(con, base.listar(con))
            self.assertIsNone(h["confianza"])
            self.assertEqual(h["bandeja"], bandejas.PRINCIPAL)
        finally:
            con.close()


class TestHistorialYSilencio(ConBase):

    def setUp(self):
        super().setUp()
        # 5 revisados como FP + 1 nuevo de la misma regla; y otra regla con 4 FP (no llega al umbral)
        base.guardar(self.conexion, [hallazgo(f"f0{i}", REGLA_RUIDOSA, estado="falso-positivo") for i in range(1, 6)]
                     + [hallazgo("ab0a", REGLA_RUIDOSA)]
                     + [hallazgo(f"c0{i}", "otra.regla", estado="falso-positivo") for i in range(1, 5)]
                     + [hallazgo("cc0f", "otra.regla")])

    def test_estadisticas(self):
        r = {x["regla"]: x for x in bandejas.estadisticas(self.conexion)}
        self.assertEqual((r[REGLA_RUIDOSA]["total"], r[REGLA_RUIDOSA]["revisados"], r[REGLA_RUIDOSA]["fp"],
                          r[REGLA_RUIDOSA]["pct_fp"], r[REGLA_RUIDOSA]["silencio"]), (6, 5, 5, 100, bandejas.AUTO))
        self.assertEqual(r["otra.regla"]["silencio"], "")

    def test_c_cinco_fp_silencia_y_los_nuevos_van_a_secundaria(self):
        bandeja, motivo = self.bandeja_de("ab0a")
        self.assertEqual(bandeja, bandejas.SECUNDARIA)
        self.assertIn("regla ruidosa", motivo)
        self.assertEqual(self.bandeja_de("cc0f")[0], bandejas.PRINCIPAL)     # 4 revisados: todavía no
        self.assertEqual(len(base.listar(self.conexion)), 11)                # nada se borró

    def test_d_reactivar_la_vuelve_a_principal_y_queda(self):
        regla, estaba = bandejas.reactivar(self.conexion, "regex_injection_dos")   # alcanza el final
        self.assertEqual((regla, estaba), (REGLA_RUIDOSA, True))
        self.assertEqual(self.bandeja_de("ab0a"), (bandejas.PRINCIPAL, ""))
        # Más FP no la vuelven a silenciar: la reactivación queda guardada
        base.guardar(self.conexion, [hallazgo("f0a", REGLA_RUIDOSA, estado="falso-positivo")])
        self.assertEqual(self.bandeja_de("ab0a")[0], bandejas.PRINCIPAL)

    def test_silenciar_a_mano_y_reactivar(self):
        bandejas.silenciar(self.conexion, "otra.regla")
        self.assertIn("a mano", self.bandeja_de("cc0f")[1])
        bandejas.reactivar(self.conexion, "otra.regla")
        self.assertEqual(self.bandeja_de("cc0f")[0], bandejas.PRINCIPAL)

    def test_lo_revisado_no_cambia_de_bandeja(self):
        self.assertEqual(self.bandeja_de("f01")[0], bandejas.PRINCIPAL)

    def test_regla_desconocida_o_ambigua(self):
        with self.assertRaises(bandejas.ErrorReglas):
            bandejas.silenciar(self.conexion, "no-existe")
        base.guardar(self.conexion, [hallazgo("dd01", "python.regex_injection_dos")])
        with self.assertRaises(bandejas.ErrorReglas):
            bandejas.silenciar(self.conexion, "regex_injection_dos")

    def test_cli_reglas(self):
        codigo, texto = self.correr("reglas")
        self.assertEqual(codigo, 0)
        self.assertIn("auto", texto)
        primera = [l for l in texto.splitlines() if REGLA_RUIDOSA in l or "otra.regla" in l][0]
        self.assertIn(REGLA_RUIDOSA, primera)                          # ordenado por % FP
        codigo, texto = self.correr("reglas", "--reactivar", "regex_injection_dos")
        self.assertIn("Reactivada", texto)
        self.assertIn("reactivada", self.correr("reglas")[1])
        codigo, texto = self.correr("reglas", "--silenciar", "otra.regla")
        self.assertIn("Silenciada: otra.regla", texto)
        self.assertEqual(self.correr("reglas", "--silenciar", "nada")[0], 1)

    def test_cli_contexto_y_listar(self):
        _, texto = self.correr("contexto")
        self.assertIn("cc0f", texto)
        self.assertNotIn("`ab0a`", texto)                               # silenciada: fuera por defecto
        self.assertIn("1 hallazgo(s) más quedaron afuera", texto)
        self.assertIn("`ab0a`", self.correr("contexto", "--bandeja", "todas")[1])
        self.assertIn("`ab0a`", self.correr("contexto", "--id", "ab0a")[1])   # por id: siempre
        _, texto = self.correr("listar", "--estado", "nuevo")
        self.assertIn("secundaria", texto)
        self.assertIn("principal", texto)

    def test_reporte_html(self):
        destino = self.tmp / "r.html"
        self.correr("reporte", "--no-abrir", "--salida", str(destino))
        html = destino.read_text(encoding="utf-8")
        self.assertIn("bandeja principal", html)
        self.assertIn("1 fuera de la bandeja principal", html)
        self.assertNotIn("h-ab0a", html)
        self.correr("reporte", "--no-abrir", "--salida", str(destino), "--bandeja", "todas")
        html = destino.read_text(encoding="utf-8")
        self.assertIn("bandeja secundaria: regla ruidosa", html)


class TestPromptIA(unittest.TestCase):

    def test_bandeja_en_el_prompt(self):
        self.assertIn("solo la bandeja principal", ia.armar_prompt())
        self.assertIn("--bandeja todas", ia.armar_prompt(bandeja="todas"))


if __name__ == "__main__":
    unittest.main()
