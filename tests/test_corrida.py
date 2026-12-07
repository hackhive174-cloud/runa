"""Tests de la Fase 6b — trabajos en segundo plano (runa/trabajos.py) y el botón Run (runa/corrida.py).

Sin red: el "GitHub" es un repo git local (file://) y Semgrep se reemplaza por la
salida guardada de tests/muestras. Usan git, que ya hace falta para runa.
"""

import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runa import base, corrida, escaneo, reporte, trabajos
from tests.test_hallazgos import cargar_salida


def esperar_fin(trabajo, segundos=60):
    trabajo.esperar(segundos)
    if trabajo.activo:
        raise AssertionError(f"el trabajo no terminó: {trabajo.texto_log()}")


class TestTrabajos(unittest.TestCase):

    def test_corre_en_segundo_plano_con_log(self):
        gestor = trabajos.Gestor()
        t = gestor.lanzar("prueba", lambda ctx: (ctx.log("hola"), 42)[1])
        esperar_fin(t)
        self.assertEqual((t.estado, t.resultado), (trabajos.TERMINADO, 42))
        self.assertIn("hola", t.texto_log())

    def test_un_trabajo_a_la_vez(self):
        gestor = trabajos.Gestor()
        t = gestor.lanzar("lento", lambda ctx: ctx.correr([sys.executable, "-c", "import time; time.sleep(30)"]))
        try:
            with self.assertRaises(trabajos.Ocupado):
                gestor.lanzar("otro", lambda ctx: None)
        finally:
            t.cancelar()
            esperar_fin(t)

    def test_cancelar_mata_el_proceso(self):
        gestor = trabajos.Gestor()
        inicio = time.time()
        t = gestor.lanzar("lento", lambda ctx: ctx.correr(
            [sys.executable, "-c", "print('arranco', flush=True); import time; time.sleep(60)"]))
        while "arranco" not in t.texto_log() and time.time() - inicio < 20:
            time.sleep(0.05)
        t.cancelar()
        esperar_fin(t, 20)
        self.assertEqual(t.estado, trabajos.CANCELADO)
        self.assertLess(time.time() - inicio, 30)
        # Ya terminado: se puede lanzar otro
        esperar_fin(gestor.lanzar("otro", lambda ctx: None))

    def test_un_error_queda_en_el_log(self):
        def explota(ctx):
            raise RuntimeError("se rompió")
        t = trabajos.Gestor().lanzar("roto", explota)
        esperar_fin(t)
        self.assertEqual(t.estado, trabajos.ERROR)
        self.assertIn("se rompió", t.texto_log())


def _git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=runa", "-c", "user.email=runa@test.local", *args],
                   cwd=cwd, check=True, capture_output=True)


class TestCorrida(unittest.TestCase):
    """Clonar / actualizar desde un repo local (como si fuera github.com/acme/demo)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.origen = self.tmp / "origen" / "acme" / "demo.git"   # url_base/acme/demo.git
        self.origen.mkdir(parents=True)
        _git("init", "-q", cwd=self.origen)
        (self.origen / "app.py").write_text("print('v1')\n", encoding="utf-8")
        _git("add", ".", cwd=self.origen)
        _git("commit", "-q", "-m", "v1", cwd=self.origen)
        self.url_base = (self.tmp / "origen").as_uri()
        self.repos = self.tmp / "repos"
        self.ruta_base = self.tmp / "prueba.db"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def correr(self, funcion):
        t = trabajos.Gestor().lanzar("prueba", funcion)
        esperar_fin(t)
        return t

    def test_clona_y_despues_actualiza(self):
        t = self.correr(lambda ctx: corrida.clonar_o_actualizar(ctx, "acme", "demo", self.repos, self.url_base))
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        destino = self.repos / "acme__demo"
        self.assertEqual(t.resultado, destino)
        self.assertEqual((destino / "app.py").read_text(encoding="utf-8"), "print('v1')\n")

        (self.origen / "app.py").write_text("print('v2')\n", encoding="utf-8")
        _git("commit", "-q", "-am", "v2", cwd=self.origen)
        t = self.correr(lambda ctx: corrida.clonar_o_actualizar(ctx, "acme", "demo", self.repos, self.url_base))
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        self.assertIn("Actualizando", t.texto_log())
        self.assertEqual((destino / "app.py").read_text(encoding="utf-8"), "print('v2')\n")

    def test_nombres_raros_no_salen_de_repos(self):
        for owner, repo in (("..", "x"), ("a", ".."), ("a/b", "c"), ("a", "b\\c"), ("", "x")):
            with self.assertRaises(corrida.ErrorCorrida, msg=f"{owner}/{repo}"):
                corrida.carpeta_repo(owner, repo, self.repos)

    def test_run_completo_guarda_en_la_base_y_sigue_si_un_repo_falla(self):
        # Semgrep falso: devuelve la salida guardada del objetivo (sin red).
        # El reporte HTML va a la carpeta temporal, no a reportes/ de verdad.
        with mock.patch.object(escaneo, "correr_semgrep", return_value=cargar_salida()), \
                mock.patch.object(reporte, "CARPETA_REPORTES", self.tmp / "reportes"):
            t = self.correr(lambda ctx: corrida.correr(
                ctx, [("acme", "no-existe"), ("acme", "demo")], self.ruta_base, self.repos, self.url_base))
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        self.assertIn("error", t.resultado["acme/no-existe"])
        self.assertEqual(t.resultado["acme/demo"]["hallazgos"], 8)
        self.assertIn("1 de 2 repos escaneados", t.texto_log())

        conexion = base.conectar(self.ruta_base)
        try:
            guardados = base.listar(conexion, "acme__demo")
        finally:
            conexion.close()
        self.assertEqual(len(guardados), 8)
        self.assertTrue(guardados[0]["origen_repo"].startswith("acme__demo@"))

    def test_run_informa_progreso_y_resumen(self):
        with mock.patch.object(escaneo, "correr_semgrep", return_value=cargar_salida()), \
                mock.patch.object(reporte, "CARPETA_REPORTES", self.tmp / "reportes"):
            t = self.correr(lambda ctx: corrida.correr(ctx, [("acme", "demo")], self.ruta_base,
                                                       self.repos, self.url_base))
        self.assertEqual(t.progreso, (1, 1, "terminado"))
        log = t.texto_log()
        self.assertIn("✓ acme/demo: 8 hallazgos, 8 nuevos (0 min", log)
        self.assertNotIn("Receiving objects", log)        # git en silencio: sin ruido de progreso
        self.assertIn("min", t.duracion())


class TestLatido(unittest.TestCase):

    def test_avisa_mientras_el_paso_largo_sigue(self):
        def lento(ctx):
            ctx.progreso(0, 3, "repo 1 de 3: acme/x")
            with ctx.latido("Semgrep sobre x", cada=0.2):
                time.sleep(0.7)
        t = trabajos.Gestor().lanzar("lento", lento)
        esperar_fin(t)
        log = t.texto_log()
        self.assertGreaterEqual(log.count("Semgrep sobre x: sigue trabajando"), 2)
        self.assertEqual(t.progreso, (0, 3, "repo 1 de 3: acme/x"))
        n = log.count("sigue trabajando")
        time.sleep(0.5)                                   # terminado el paso, deja de latir
        self.assertEqual(t.texto_log().count("sigue trabajando"), n)


class TestRunConIA(TestCorrida):
    """Run + Revisar con IA de a un repo (la IA es falsa: nunca corre claude)."""

    def test_revisa_cada_repo_despues_de_escanearlo(self):
        from runa import ia
        llamadas = []
        def revisar_falso(ctx, repo=None, severidades=None, carpetas=(), ruta_base=None):
            llamadas.append((repo, carpetas, ruta_base))
        with mock.patch.object(escaneo, "correr_semgrep", return_value=cargar_salida()), \
                mock.patch.object(reporte, "CARPETA_REPORTES", self.tmp / "reportes"), \
                mock.patch.object(ia, "revisar", revisar_falso):
            t = self.correr(lambda ctx: corrida.correr(ctx, [("acme", "demo")], self.ruta_base,
                                                       self.repos, self.url_base, revisar=True))
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        self.assertEqual(llamadas, [("acme__demo", [str(self.repos / "acme__demo")], self.ruta_base)])
        self.assertIn("8 revisados con IA", t.texto_log())

    def test_si_la_ia_falla_sigue_con_el_siguiente(self):
        from runa import ia
        def revisar_roto(ctx, **kw):
            raise ia.ErrorIA("sin suscripción")
        with mock.patch.object(escaneo, "correr_semgrep", return_value=cargar_salida()), \
                mock.patch.object(reporte, "CARPETA_REPORTES", self.tmp / "reportes"), \
                mock.patch.object(ia, "revisar", revisar_roto):
            t = self.correr(lambda ctx: corrida.correr(ctx, [("acme", "demo"), ("acme", "no-existe")],
                                                       self.ruta_base, self.repos, self.url_base, revisar=True))
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        self.assertIn("ERROR en acme/demo: sin suscripción", t.texto_log())
        self.assertIn("✗ acme/demo: 8 hallazgos, ERROR", t.texto_log())   # lo escaneado quedó
        self.assertIn("error", t.resultado["acme/no-existe"])


class TestExcluirRuido(unittest.TestCase):

    def test_por_defecto_saltea_ejemplos_docs_y_tests(self):
        cmd = escaneo.armar_comando("semgrep")
        for patron in ("--exclude=examples", "--exclude=docs", "--exclude=tests", "--exclude=*.md"):
            self.assertIn(patron, cmd)
        self.assertEqual(cmd[-1], ".")
        self.assertIn("--metrics=off", cmd)
        self.assertFalse([c for c in escaneo.armar_comando("semgrep", excluir=()) if c.startswith("--exclude")])
