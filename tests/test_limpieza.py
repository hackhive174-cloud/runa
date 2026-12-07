"""Tests de "Cerrar programa" y "Borrar repo" (runa/limpieza.py y `runa borrar --programa`).

Todo en carpetas temporales: base, repos/, reportes/ y un assistant falso. Nunca los reales.
"""

import contextlib
import io
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runa import base, corrida, limpieza, reporte
from runa.__main__ import main


def fila_scope(owner, repo):
    return {"identifier": f"https://github.com/{owner}/{repo}", "asset_type": "SOURCE_CODE", "tipo": "repo",
            "owner": owner, "repo": repo, "paga": True, "instruction": "", "max_severity": "critical"}


def hallazgo(id_, carpeta):
    return {"id": id_, "archivo": "a.js", "linea": 1, "regla": "r", "severidad": "alta",
            "categoria": "otro", "fragmento": "x", "estado": "nuevo", "nota_ia": "",
            "origen_repo": f"{carpeta}@abc", "linea_fin": 1, "mensaje": "", "reglas": "r",
            "carpeta": None}


class ConDosProgramas(unittest.TestCase):
    """alfa = acme/uno + acme/compartido ; beta = otra/dos + acme/compartido."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repos = self.tmp / "repos"
        self.reportes = self.tmp / "reportes"
        self.assistant = self.tmp / "bug-bounty-assistant"
        self.ruta_base = self.tmp / "datos" / "runa.db"
        self.conexion = base.conectar(self.ruta_base)
        base.guardar_programa(self.conexion, "alfa", [fila_scope("acme", "uno"), fila_scope("acme", "compartido")])
        base.guardar_programa(self.conexion, "beta", [fila_scope("otra", "dos"), fila_scope("acme", "compartido")])
        base.guardar(self.conexion, [hallazgo("a1", "acme__uno"), hallazgo("a2", "acme__uno"),
                                     hallazgo("b1", "otra__dos"), hallazgo("c1", "acme__compartido"),
                                     hallazgo("s1", "objetivo-suelto")])
        for carpeta in ("acme__uno", "otra__dos", "acme__compartido"):
            git = self.repos / carpeta / ".git" / "objects"
            git.mkdir(parents=True)
            archivo = git / "pack.idx"
            archivo.write_bytes(b"x" * 1024)
            os.chmod(archivo, stat.S_IREAD)            # como git en Windows: solo lectura
            reporte.escribir([], self.reportes / f"runa-{reporte._ancla(carpeta)}.html")
        for programa, carpeta in (("alfa", "runa-a1"), ("alfa", "propio-del-assistant"), ("beta", "runa-b1")):
            (self.assistant / "findings" / programa / carpeta).mkdir(parents=True)
            (self.assistant / "findings" / programa / carpeta / "report.md").write_text("# r", encoding="utf-8")
        # Las carpetas por defecto apuntan a las temporales (nunca a repos/ ni reportes/ reales)
        self.parches = [mock.patch.object(corrida, "CARPETA_REPOS", self.repos),
                        mock.patch.object(reporte, "CARPETA_REPORTES", self.reportes)]
        for p in self.parches:
            p.start()

    def tearDown(self):
        for p in self.parches:
            p.stop()
        self.conexion.close()
        shutil.rmtree(self.tmp, onerror=limpieza._quitar_solo_lectura)

    def plan(self, programa="alfa", exportados=False):
        return limpieza.plan_programa(self.conexion, programa, exportados,
                                      carpeta_assistant=self.assistant, ruta_base=self.ruta_base)

    def ids(self):
        return sorted(h["id"] for h in base.listar(self.conexion))

    def programas(self):
        return [p["nombre"] for p in base.listar_programas(self.conexion)]


class TestCerrarPrograma(ConDosProgramas):

    def test_resumen_antes_de_borrar(self):
        plan = self.plan()
        texto = limpieza.resumen(plan)
        self.assertIn("Se van a borrar: 1 repos clonados", texto)
        self.assertIn("2 hallazgos", texto)
        self.assertIn("scope (2 filas)", texto)
        self.assertIn("1 reportes HTML", texto)
        self.assertIn("Se conservan 1 exportados en findings/alfa/", texto)
        self.assertIn("acme/compartido (también de beta)", texto)
        self.assertEqual(self.ids(), ["a1", "a2", "b1", "c1", "s1"])      # el plan no borra nada

    def test_cerrar_no_toca_otro_programa_y_conserva_exportados(self):
        r = limpieza.ejecutar(self.conexion, self.plan())
        self.assertEqual(r["fallos"], [])
        self.assertTrue(r["base"])
        self.assertFalse((self.repos / "acme__uno").exists())            # .git de solo lectura: igual se borró
        self.assertTrue((self.repos / "otra__dos").exists())
        self.assertTrue((self.repos / "acme__compartido").exists())      # también es de beta
        self.assertEqual(self.ids(), ["b1", "c1", "s1"])
        self.assertEqual(self.programas(), ["beta"])
        self.assertEqual(base.listar_scope(self.conexion, "alfa"), [])
        self.assertEqual(len(base.listar_scope(self.conexion, "beta")), 2)
        self.assertFalse((self.reportes / "runa-acme--uno.html").exists())
        self.assertTrue((self.reportes / "runa-otra--dos.html").exists())
        self.assertTrue((self.assistant / "findings" / "alfa" / "runa-a1" / "report.md").exists())

    def test_incluir_exportados_borra_solo_los_de_runa(self):
        plan = self.plan(exportados=True)
        self.assertIn("1 exportados en findings/alfa/", limpieza.resumen(plan))
        limpieza.ejecutar(self.conexion, plan)
        findings = self.assistant / "findings"
        self.assertFalse((findings / "alfa" / "runa-a1").exists())
        self.assertTrue((findings / "alfa" / "propio-del-assistant").exists())   # no es de runa
        self.assertTrue((findings / "beta" / "runa-b1").exists())

    def test_si_falla_el_disco_la_base_queda_intacta(self):
        original = limpieza.borrar_ruta

        def falla_con_repos(ruta, raices):
            if Path(ruta).name == "acme__uno":
                raise PermissionError("archivo abierto en otro programa")
            return original(ruta, raices)

        with mock.patch.object(limpieza, "borrar_ruta", falla_con_repos):
            r = limpieza.ejecutar(self.conexion, self.plan())
        self.assertFalse(r["base"])
        self.assertIn("acme__uno", r["fallos"][0][0])
        self.assertEqual(self.ids(), ["a1", "a2", "b1", "c1", "s1"])
        self.assertEqual(self.programas(), ["alfa", "beta"])
        self.assertIn("La base quedó INTACTA", limpieza.informe(r))

    def test_programa_inexistente_o_nombre_raro(self):
        with self.assertRaises(limpieza.ErrorLimpieza):
            self.plan("gamma")
        with self.assertRaises(Exception):
            self.plan("../alfa")


class TestBorrarRepo(ConDosProgramas):

    def test_borra_carpeta_hallazgos_y_reporte_y_deja_el_scope(self):
        plan = limpieza.plan_repo(self.conexion, "acme", "uno", ruta_base=self.ruta_base)
        self.assertIn("1 repos clonados", limpieza.resumen(plan))
        self.assertIn("2 hallazgos", limpieza.resumen(plan))
        limpieza.ejecutar(self.conexion, plan)
        self.assertFalse((self.repos / "acme__uno").exists())
        self.assertFalse((self.reportes / "runa-acme--uno.html").exists())
        self.assertEqual(self.ids(), ["b1", "c1", "s1"])
        self.assertEqual(self.programas(), ["alfa", "beta"])             # el programa sigue
        self.assertEqual(len(base.listar_scope(self.conexion, "alfa")), 2)

    def test_nombre_de_repo_no_valido(self):
        with self.assertRaises(corrida.ErrorCorrida):
            limpieza.plan_repo(self.conexion, "..", "uno", ruta_base=self.ruta_base)


class TestRutasPermitidas(ConDosProgramas):

    def test_rechaza_rutas_fuera(self):
        raices = [self.repos, self.reportes]
        afuera = self.tmp / "afuera"
        afuera.mkdir()
        for ruta in (afuera, self.repos, self.repos / ".." / "afuera", self.tmp):
            with self.assertRaises(limpieza.ErrorLimpieza, msg=str(ruta)):
                limpieza.borrar_ruta(ruta, raices)
        self.assertTrue(afuera.exists())
        self.assertTrue(self.repos.exists())

    def test_un_plan_con_una_ruta_ajena_no_la_borra(self):
        afuera = self.tmp / "afuera"
        afuera.mkdir()
        plan = self.plan()
        plan["clonados"].append(afuera)
        r = limpieza.ejecutar(self.conexion, plan)
        self.assertTrue(afuera.exists())
        self.assertIn("fuera de las carpetas permitidas", r["fallos"][0][1])
        self.assertFalse(r["base"])


class TestCLI(ConDosProgramas):

    def correr(self, *args, escrito=None):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), mock.patch("builtins.input", return_value=escrito or ""):
            codigo = main(["borrar", *args, "--base", str(self.ruta_base), "--assistant", str(self.assistant)])
        return codigo, salida.getvalue()

    def test_sin_si_pide_el_nombre(self):
        codigo, texto = self.correr("--programa", "alfa", escrito="alf")
        self.assertEqual(codigo, 1)
        self.assertIn("Se van a borrar", texto)
        self.assertIn("Cancelado", texto)
        self.assertEqual(self.programas(), ["alfa", "beta"])
        codigo, texto = self.correr("--programa", "alfa", escrito="alfa")
        self.assertEqual(codigo, 0)
        self.assertEqual(self.programas(), ["beta"])

    def test_con_si_e_incluir_exportados(self):
        codigo, texto = self.correr("--programa", "alfa", "--incluir-exportados", "--si")
        self.assertEqual(codigo, 0, texto)
        self.assertIn("Base: borrados 2 hallazgo(s) y el programa con su scope.", texto)
        self.assertFalse((self.assistant / "findings" / "alfa" / "runa-a1").exists())

    def test_programa_no_se_mezcla_con_filtros(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.correr("--programa", "alfa", "--estado", "nuevo")


if __name__ == "__main__":
    unittest.main()
