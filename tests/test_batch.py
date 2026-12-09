"""Tests del Batch Run (runa/batch.py): cola persistente, tandas por tamaño, pausar y retomar.

Sin red: "GitHub" son repos git locales (file://), el tamaño lo da una función falsa, Semgrep
devuelve la salida guardada de tests/muestras y la IA es falsa (nunca corre claude).
"""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runa import base, batch, escaneo, ia, reporte, trabajos
from tests.test_corrida import _git, esperar_fin
from tests.test_hallazgos import cargar_salida
from tests.test_revision import ID_SQLI_PY

MB = 1024   # el "size" de GitHub viene en KB


def fila(owner, repo, paga=True):
    return {"clave": f"{owner}/{repo}", "owner": owner, "repo": repo, "paga": "sí" if paga else "no paga",
            "programas": "acme", "clonado": ""}


class TestTandas(unittest.TestCase):
    """armar_tandas: lógica pura."""

    def test_chicos_de_a_tres_y_grandes_solos_al_final(self):
        filas = [{"clave": c, "tamano_kb": kb, "orden": i} for i, (c, kb) in enumerate(
            [("grande", 400 * MB), ("d", 40), ("a", 10), ("c", 30), ("b", 20), ("medio", 200 * MB), ("e", 50)])]
        tandas = batch.armar_tandas(filas, tamano_tanda=3, umbral_mb=150)
        self.assertEqual(tandas, {"a": 1, "b": 1, "c": 1, "d": 2, "e": 2, "medio": 3, "grande": 4})

    def test_sin_tamano_van_despues_de_los_chicos_y_antes_de_los_grandes(self):
        filas = [{"clave": "x", "tamano_kb": None, "orden": 0}, {"clave": "a", "tamano_kb": 10, "orden": 1},
                 {"clave": "g", "tamano_kb": 999 * MB, "orden": 2}]
        self.assertEqual(batch.armar_tandas(filas, 3, 150), {"a": 1, "x": 2, "g": 3})

    def test_tamano_de_tanda_configurable(self):
        filas = [{"clave": c, "tamano_kb": i, "orden": i} for i, c in enumerate("abcd")]
        self.assertEqual(batch.armar_tandas(filas, tamano_tanda=1, umbral_mb=150), {"a": 1, "b": 2, "c": 3, "d": 4})


class TestBatch(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ruta_base = self.tmp / "prueba.db"
        self.repos = self.tmp / "repos"
        self.url_base = (self.tmp / "origen").as_uri()
        self.tamanos = {}
        self.eventos = []       # orden de los pasos: ("semgrep", carpeta) / ("ia", repo)
        for nombre in ("a", "b", "c", "grande"):
            self.crear_repo(nombre)
        self.parches = [mock.patch.object(escaneo, "correr_semgrep", side_effect=self.semgrep_falso),
                        mock.patch.object(reporte, "CARPETA_REPORTES", self.tmp / "reportes")]
        for p in self.parches:
            p.start()

    def tearDown(self):
        for p in self.parches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def crear_repo(self, nombre, kb=10):
        origen = self.tmp / "origen" / "acme" / f"{nombre}.git"
        origen.mkdir(parents=True)
        _git("init", "-q", cwd=origen)
        (origen / "app.py").write_text("print(1)\n", encoding="utf-8")
        _git("add", ".", cwd=origen)
        _git("commit", "-q", "-m", "v1", cwd=origen)
        self.tamanos[nombre] = kb

    def semgrep_falso(self, carpeta, al_lanzar=None):
        self.eventos.append(("semgrep", Path(carpeta).name))
        return cargar_salida()

    def tamano_falso(self, owner, repo):
        if repo not in self.tamanos:
            raise FileNotFoundError(repo)
        return self.tamanos[repo]

    def ia_ok(self, ctx, repo=None, carpetas=(), ruta_base=None, **_):
        self.eventos.append(("ia", repo))
        return {"type": "result", "subtype": "success", "is_error": False}

    def armar(self, *filas):
        conexion = base.conectar(self.ruta_base)
        try:
            return batch.armar_cola(conexion, list(filas))
        finally:
            conexion.close()

    def cola(self):
        conexion = base.conectar(self.ruta_base)
        try:
            return {f["clave"]: f for f in batch.leer_cola(conexion)}
        finally:
            conexion.close()

    def correr(self, revisar_falso=None, gestor=None, **kw):
        gestor = gestor or trabajos.Gestor()
        with mock.patch.object(ia, "revisar", revisar_falso or self.ia_ok):
            t = gestor.lanzar(batch.NOMBRE_TRABAJO, lambda ctx: batch.correr(
                ctx, self.ruta_base, self.repos, self.url_base, tamano_de=self.tamano_falso, **kw))
            esperar_fin(t)
        return t

    # (a) 3 repos chicos en una tanda: primero clonar + Semgrep los 3, después la IA
    def test_tres_chicos_en_una_tanda(self):
        self.tamanos.update(a=30, b=10, c=20)
        self.assertEqual(self.armar(fila("acme", "a"), fila("acme", "b"), fila("acme", "c")), 3)
        t = self.correr()
        self.assertEqual((t.estado, t.resultado), (trabajos.TERMINADO, "terminado"), t.texto_log())
        cola = self.cola()
        self.assertEqual({c: (f["tanda"], f["estado"]) for c, f in cola.items()},
                         {"acme/a": (1, "listo"), "acme/b": (1, "listo"), "acme/c": (1, "listo")})
        self.assertEqual(self.eventos, [("semgrep", "acme__b"), ("semgrep", "acme__c"), ("semgrep", "acme__a"),
                                        ("ia", "acme__b"), ("ia", "acme__c"), ("ia", "acme__a")])
        self.assertIn("Tanda 1/1", t.texto_log())
        self.assertIn("Batch terminado: 3/3 repos listos · 24 hallazgos", t.texto_log())
        self.assertEqual(t.progreso, (1, 1, "terminado"))

    # (b) el grande (más del umbral) va solo, en la última tanda
    def test_el_grande_va_solo_al_final(self):
        self.tamanos.update(a=10, b=20, grande=300 * MB)
        self.armar(fila("acme", "grande"), fila("acme", "a"), fila("acme", "b"))
        t = self.correr(umbral_mb=150)
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        cola = self.cola()
        self.assertEqual({c: f["tanda"] for c, f in cola.items()}, {"acme/a": 1, "acme/b": 1, "acme/grande": 2})
        self.assertEqual(self.eventos[-2:], [("semgrep", "acme__grande"), ("ia", "acme__grande")])
        self.assertIn("Tanda 2/2: acme/grande", t.texto_log())

    def test_no_paga_se_saltea_y_404_queda_en_error(self):
        self.armar(fila("acme", "a"), fila("acme", "b", paga=False), fila("acme", "no-existe"))
        t = self.correr()
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        cola = self.cola()
        self.assertEqual(cola["acme/b"]["estado"], "salteado")
        self.assertIn("eligible_for_bounty", cola["acme/b"]["motivo"])
        self.assertEqual(cola["acme/no-existe"]["estado"], "error")
        self.assertEqual(cola["acme/a"]["estado"], "listo")
        self.assertNotIn(("semgrep", "acme__b"), self.eventos)

    # (c) la IA llega al límite de uso a mitad de tanda: pausa sin perder nada, y Retomar sigue
    def test_limite_de_la_ia_pausa_y_retomar_sigue(self):
        self.tamanos.update(a=10, b=20, c=30)
        self.armar(fila("acme", "a"), fila("acme", "b"), fila("acme", "c"))

        def ia_con_limite(ctx, repo=None, **_):
            self.eventos.append(("ia", repo))
            if repo == "acme__b":
                return {"type": "result", "subtype": "success", "is_error": True,
                        "result": "Claude AI usage limit reached|1765000000"}
            return {"type": "result", "subtype": "success", "is_error": False}

        t = self.correr(ia_con_limite)
        self.assertEqual(t.resultado, "pausado", t.texto_log())
        cola = self.cola()
        self.assertEqual({c: f["estado"] for c, f in cola.items()},
                         {"acme/a": "listo", "acme/b": "pausado", "acme/c": "pausado"})
        self.assertIn("límite de uso de la IA", cola["acme/b"]["motivo"])
        self.assertIn("PAUSADO", t.texto_log())

        # Retomar: no vuelve a clonar ni a escanear, solo la IA de lo que faltaba
        self.eventos.clear()
        t = self.correr()
        self.assertEqual(t.resultado, "terminado", t.texto_log())
        self.assertEqual(self.eventos, [("ia", "acme__b"), ("ia", "acme__c")])
        self.assertEqual({f["estado"] for f in self.cola().values()}, {"listo"})

    def test_pausar_a_mano_y_retomar(self):
        self.tamanos.update(a=10, b=20)
        self.armar(fila("acme", "a"), fila("acme", "b"))
        gestor = trabajos.Gestor()

        def ia_y_pausa(ctx, repo=None, **_):
            self.eventos.append(("ia", repo))
            gestor.actual.cancelar("pausa")     # = botón Pausar mientras corre la IA
            ctx.chequear()

        t = self.correr(ia_y_pausa, gestor)
        self.assertEqual(t.estado, trabajos.CANCELADO)
        self.assertTrue(t.texto_log().rstrip().endswith("Pausado."), t.texto_log())
        self.assertEqual({c: f["estado"] for c, f in self.cola().items()},
                         {"acme/a": "pausado", "acme/b": "pausado"})
        self.eventos.clear()
        t = self.correr()
        self.assertEqual(t.resultado, "terminado", t.texto_log())
        self.assertEqual(self.eventos, [("ia", "acme__a"), ("ia", "acme__b")])

    def test_cortar_en_pleno_escaneo_reescanea_al_retomar(self):
        """Se cerró la web a mitad de Semgrep: el repo quedó en "escaneando" y se vuelve a escanear."""
        self.tamanos.update(a=10)
        self.armar(fila("acme", "a"))
        conexion = base.conectar(self.ruta_base)
        try:
            batch.poner(conexion, "acme/a", batch.ESCANEANDO, tanda=1, tamano_kb=10)
        finally:
            conexion.close()
        t = self.correr()
        self.assertEqual(t.resultado, "terminado", t.texto_log())
        self.assertEqual(self.eventos, [("semgrep", "acme__a"), ("ia", "acme__a")])

    def test_cancelar_deja_lo_que_falta_salteado(self):
        self.tamanos.update(a=10, b=20)
        self.armar(fila("acme", "a"), fila("acme", "b"))
        gestor = trabajos.Gestor()

        def ia_y_cancelar(ctx, repo=None, **_):
            gestor.actual.cancelar()
            ctx.chequear()

        t = self.correr(ia_y_cancelar, gestor)
        self.assertEqual(t.estado, trabajos.CANCELADO)
        self.assertEqual({f["estado"] for f in self.cola().values()}, {"salteado"})

    def test_sin_ia_solo_escanea(self):
        self.armar(fila("acme", "a"))
        t = self.correr(revisar=False)
        self.assertEqual(t.resultado, "terminado", t.texto_log())
        self.assertEqual(self.eventos, [("semgrep", "acme__a")])
        self.assertEqual(self.cola()["acme/a"]["estado"], "listo")

    def test_borrar_clon_si_quedo_sin_confirmados(self):
        self.armar(fila("acme", "a"), fila("acme", "b"))

        def ia_confirma_en_a(ctx, repo=None, ruta_base=None, **_):
            if repo == "acme__a":
                self.confirmar_sqli("acme__a")
            return {"subtype": "success", "is_error": False}

        t = self.correr(ia_confirma_en_a, borrar_sin_confirmados=True)
        self.assertEqual(t.resultado, "terminado", t.texto_log())
        self.assertTrue((self.repos / "acme__a").is_dir())         # tiene un confirmado: se queda
        self.assertFalse((self.repos / "acme__b").exists())        # sin confirmados: clon borrado
        self.assertIn("clon borrado", self.cola()["acme/b"]["motivo"])

    def confirmar_sqli(self, nombre_repo):
        """Lo que haría la skill con un bug real y reportable: marcarlo confirmado."""
        conexion = base.conectar(self.ruta_base)
        try:
            sqli = next(h for h in base.listar(conexion, nombre_repo)
                        if h["archivo"] == "app.py" and h["linea"] == 19)
            base.marcar(conexion, sqli["id"], "confirmado", "REAL-REPORTABLE. SQLi sin auth.")
            return sqli["id"]
        finally:
            conexion.close()

    # (d) un confirmado se ve en verde: contador, resumen final con link, y el reporte HTML
    def test_confirmado_verde_en_resumen_contador_y_reporte(self):
        self.armar(fila("acme", "a"))
        ids = []

        def ia_confirma(ctx, repo=None, **_):
            ids.append(self.confirmar_sqli(repo))
            return {"subtype": "success", "is_error": False}

        t = self.correr(ia_confirma)
        self.assertEqual(t.resultado, "terminado", t.texto_log())
        log = t.texto_log()
        self.assertIn("🟢 1 confirmados", log)
        self.assertIn(f"🟢 {ids[0]} · acme__a · app.py:19", log)
        self.assertIn(f"reportes/runa-acme--a.html#h-{ids[0]}", log)
        conexion = base.conectar(self.ruta_base)
        try:
            c = batch.contador(conexion)
        finally:
            conexion.close()
        self.assertEqual(([h["id"] for h in c["confirmados"]], c["listos"]), (ids, 1))
        self.assertEqual(batch.enlace(c["confirmados"][0]), f"/reportes/runa-acme--a.html#h-{ids[0]}")
        html = (self.tmp / "reportes" / "runa-acme--a.html").read_text(encoding="utf-8")
        self.assertIn(f'id="h-{ids[0]}"', html)
        self.assertIn('class="estado estado-confirmado"', html)
        self.assertIn(".estado-confirmado { background: #2e7d32", html)          # verde
        self.assertIn(".hallazgo:has(header .estado-confirmado)", html)          # tarjeta verde


class TestNoEscaneados(unittest.TestCase):

    def test_solo_los_que_pagan_sin_clonar_y_sin_hallazgos(self):
        filas = [fila("acme", "a"), dict(fila("acme", "b"), clonado="sí"), fila("acme", "c"),
                 fila("acme", "d", paga=False)]
        self.assertEqual([f["clave"] for f in batch.no_escaneados(filas, {"acme__c"})], ["acme/a"])


class TestTamanoGitHub(unittest.TestCase):

    def test_pide_un_solo_repo_y_devuelve_size(self):
        from runa import github_org
        pedidos = []

        class Respuesta:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"size": 2048, "name": "ms"}'

        def abrir(pedido, timeout=None):
            pedidos.append(pedido)
            return Respuesta()

        self.assertEqual(github_org.tamano_repo("vercel", "ms", token="", abrir=abrir), 2048)
        self.assertEqual(pedidos[0].full_url, "https://api.github.com/repos/vercel/ms")
        self.assertNotIn("Authorization", pedidos[0].headers)
        with self.assertRaises(github_org.ErrorGitHub):
            github_org.tamano_repo("vercel", "../x", abrir=abrir)


if __name__ == "__main__":
    unittest.main()
