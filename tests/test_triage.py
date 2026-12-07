"""Tests de la Fase 3 — triage: marcar estado, filtrar, y reporte sin falsos positivos.

Usan una base temporal (nunca datos/runa.db) y no abren el navegador.
"""

import contextlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path

from runa import base, hallazgos, reporte
from runa.__main__ import main
from tests.test_hallazgos import CARPETA, cargar_salida

ID_SECRET_KEY = "3866b10bb2e5"   # config.py:14 (SECRET_KEY de Flask)


class ConBaseTemporal(unittest.TestCase):
    """Base temporal cargada con los 8 hallazgos del objetivo."""

    def setUp(self):
        self.carpeta_tmp = Path(tempfile.mkdtemp())
        self.ruta_base = self.carpeta_tmp / "prueba.db"
        self.conexion = base.conectar(self.ruta_base)
        self.lista = hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@abc123")
        base.guardar(self.conexion, self.lista)

    def tearDown(self):
        self.conexion.close()
        shutil.rmtree(self.carpeta_tmp, ignore_errors=True)

    def estado_de(self, id_):
        return self.conexion.execute("SELECT estado FROM hallazgos WHERE id = ?", (id_,)).fetchone()[0]


class TestMarcar(ConBaseTemporal):

    def test_marcar_por_id_completo(self):
        id_, anterior = base.marcar(self.conexion, ID_SECRET_KEY, "falso-positivo")
        self.assertEqual((id_, anterior["estado"]), (ID_SECRET_KEY, "nuevo"))
        self.assertEqual(self.estado_de(ID_SECRET_KEY), "falso-positivo")

    def test_marcar_por_prefijo(self):
        id_, _ = base.marcar(self.conexion, "3866", "confirmado")
        self.assertEqual(id_, ID_SECRET_KEY)
        self.assertEqual(self.estado_de(ID_SECRET_KEY), "confirmado")

    def test_todos_los_estados_validos(self):
        for estado in ["revisado", "confirmado", "falso-positivo", "nuevo"]:
            base.marcar(self.conexion, ID_SECRET_KEY, estado)
            self.assertEqual(self.estado_de(ID_SECRET_KEY), estado)

    def test_estado_invalido(self):
        with self.assertRaises(base.ErrorMarcar):
            base.marcar(self.conexion, ID_SECRET_KEY, "quizas")
        self.assertEqual(self.estado_de(ID_SECRET_KEY), "nuevo")

    def test_id_inexistente_o_corto(self):
        with self.assertRaises(base.ErrorMarcar):
            base.marcar(self.conexion, "ffffffff", "revisado")
        with self.assertRaises(base.ErrorMarcar):
            base.marcar(self.conexion, "38", "revisado")      # menos de 4 caracteres

    def test_prefijo_ambiguo(self):
        # Dos ids que empiezan igual: no adivinamos
        self.conexion.execute("UPDATE hallazgos SET id = 'abcd1111aaaa' WHERE id = ?", (self.lista[0]["id"],))
        self.conexion.execute("UPDATE hallazgos SET id = 'abcd2222bbbb' WHERE id = ?", (self.lista[1]["id"],))
        with self.assertRaises(base.ErrorMarcar) as ctx:
            base.marcar(self.conexion, "abcd", "revisado")
        self.assertIn("ambiguo", str(ctx.exception))

    def test_estado_sobrevive_al_reescaneo(self):
        base.marcar(self.conexion, ID_SECRET_KEY, "falso-positivo")
        otra = hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@nuevo99")
        base.guardar(self.conexion, otra)
        self.assertEqual(self.estado_de(ID_SECRET_KEY), "falso-positivo")


class TestFiltros(ConBaseTemporal):

    def test_filtrar_por_estado(self):
        base.marcar(self.conexion, ID_SECRET_KEY, "falso-positivo")
        fp = base.listar(self.conexion, estados=["falso-positivo"])
        self.assertEqual([h["id"] for h in fp], [ID_SECRET_KEY])
        self.assertEqual(len(base.listar(self.conexion, estados=["nuevo"])), 7)

    def test_filtrar_por_severidad(self):
        self.assertEqual(len(base.listar(self.conexion, severidades=["alta"])), 5)
        self.assertEqual(len(base.listar(self.conexion, severidades=["media", "baja"])), 3)

    def test_filtros_combinados(self):
        base.marcar(self.conexion, ID_SECRET_KEY, "confirmado")
        filas = base.listar(self.conexion, "objetivo-vulnerable", ["confirmado"], ["alta"])
        self.assertEqual(len(filas), 1)
        self.assertEqual(len(base.listar(self.conexion, "objetivo-vulnerable", ["confirmado"], ["baja"])), 0)


class TestReporteSinFP(ConBaseTemporal):

    def test_ocultar_fp_saca_de_la_vista_pero_no_de_la_base(self):
        base.marcar(self.conexion, ID_SECRET_KEY, "falso-positivo")
        quedan, ocultos = reporte.sin_falsos_positivos(base.listar(self.conexion))
        self.assertEqual((len(quedan), ocultos), (7, 1))
        html = reporte.generar_html(quedan, ocultos=ocultos)
        self.assertNotIn(ID_SECRET_KEY, html)
        self.assertIn("1 oculto(s) (falso-positivo / no-paga)", html)
        self.assertEqual(html.count('<article class="hallazgo"'), 7)
        # Sigue en la base
        self.assertEqual(len(base.listar(self.conexion)), 8)

    def test_sin_ocultar_el_fp_se_ve_con_su_estado(self):
        base.marcar(self.conexion, ID_SECRET_KEY, "falso-positivo")
        html = reporte.generar_html(base.listar(self.conexion))
        tarjeta = html[html.index(f'id="h-{ID_SECRET_KEY}"'):]
        tarjeta = tarjeta[:tarjeta.index("</article>")]
        self.assertIn('class="estado estado-falso-positivo">falso-positivo<', tarjeta)
        self.assertIn("falso-positivo: 1", html)   # conteo de estados arriba


class TestComandos(ConBaseTemporal):
    """Los comandos de consola de punta a punta (sin Semgrep: la base ya está cargada)."""

    def correr(self, *argumentos):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
            codigo = main(list(argumentos) + ["--base", str(self.ruta_base)])
        return codigo, salida.getvalue()

    def test_listar_muestra_ids_y_estados(self):
        codigo, texto = self.correr("listar")
        self.assertEqual(codigo, 0)
        for h in self.lista:
            self.assertIn(h["id"], texto)
        self.assertIn("8 hallazgo(s)", texto)

    def test_flujo_completo_marcar_y_reporte_oculto(self):
        codigo, texto = self.correr("marcar", ID_SECRET_KEY[:6], "--estado", "falso-positivo")
        self.assertEqual(codigo, 0)
        self.assertIn("nuevo -> falso-positivo", texto)

        codigo, texto = self.correr("listar", "--estado", "falso-positivo")
        self.assertIn(ID_SECRET_KEY, texto)
        self.assertIn("1 hallazgo(s)", texto)

        ruta_html = self.carpeta_tmp / "r.html"
        codigo, texto = self.correr("reporte", "--ocultar-fp", "--no-abrir", "--salida", str(ruta_html))
        self.assertEqual(codigo, 0)
        self.assertIn("7 hallazgos (1 oculto(s) (falso-positivo / no-paga))", texto)
        self.assertNotIn(ID_SECRET_KEY, ruta_html.read_text(encoding="utf-8"))

    def test_marcar_varios_y_uno_malo(self):
        otro = self.lista[0]["id"]
        codigo, texto = self.correr("marcar", ID_SECRET_KEY, otro, "ffffffff", "--estado", "revisado")
        self.assertEqual(codigo, 1)                       # hubo un error...
        self.assertEqual(self.estado_de(ID_SECRET_KEY), "revisado")   # ...pero los buenos se marcaron
        self.assertEqual(self.estado_de(otro), "revisado")

    def test_marcar_estado_invalido_lo_frena_argparse(self):
        with self.assertRaises(SystemExit):
            self.correr("marcar", ID_SECRET_KEY, "--estado", "quizas")

    def test_listar_filtro_invalido(self):
        with self.assertRaises(SystemExit):
            self.correr("listar", "--severidad", "altisima")


if __name__ == "__main__":
    unittest.main()
