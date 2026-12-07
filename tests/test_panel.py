"""Tests de la Fase 6a — lógica pura de la web (runa/panel.py). Sin NiceGUI, sin red."""

import json
import os
import time

from runa import base, panel
from tests.test_exportar import PROGRAMA, URL_OBJETIVO, ConAssistantTemporal
from tests.test_revision import ID_SQLI_PY


class TestProgramasYFiltros(ConAssistantTemporal):

    def test_repos_y_programas_salen_del_scope(self):
        filas = base.listar(self.conexion)
        repos = panel.repos_de(filas)
        self.assertEqual(repos, ["objetivo-vulnerable"])
        self.assertEqual(panel.programas(repos, self.assistant), {PROGRAMA: ["objetivo-vulnerable"]})

    def test_programa_sin_ese_repo_no_aparece(self):
        self.escribir_scope({"in_scope_source_code": ["https://github.com/otra/cosa"]})
        self.assertEqual(panel.programas(["objetivo-vulnerable"], self.assistant), {})

    def test_scope_roto_no_rompe(self):
        (self.assistant / "scope" / "roto.scope.json").write_text("{no es json", encoding="utf-8")
        self.assertIn(PROGRAMA, panel.programas(["objetivo-vulnerable"], self.assistant))

    def test_sin_assistant(self):
        self.assertEqual(panel.programas(["x"], self.carpeta_tmp / "no-existe"), {})

    def test_filtrar_por_repos(self):
        filas = base.listar(self.conexion)
        self.assertEqual(len(panel.filtrar(filas, None)), 8)
        self.assertEqual(len(panel.filtrar(filas, ["objetivo-vulnerable"])), 8)
        self.assertEqual(panel.filtrar(filas, ["otro"]), [])


class TestTablaYHuella(ConAssistantTemporal):

    def test_filas_tabla(self):
        base.marcar(self.conexion, ID_SQLI_PY, nota="REAL.")
        filas = {f["id"]: f for f in panel.filas_tabla(base.listar(self.conexion))}
        self.assertEqual(filas[ID_SQLI_PY]["donde"], "app.py:19")
        self.assertEqual(filas[ID_SQLI_PY]["repo"], "objetivo-vulnerable")
        self.assertEqual(filas[ID_SQLI_PY]["ia"], "sí")

    def test_huella_cambia_si_se_marca_afuera(self):
        antes = panel.huella(base.listar(self.conexion))
        self.assertEqual(antes, panel.huella(base.listar(self.conexion)))
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")   # como si fuera la consola
        self.assertNotEqual(antes, panel.huella(base.listar(self.conexion)))

    def test_resumen(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        self.assertEqual(panel.resumen(base.listar(self.conexion)),
                         "8 hallazgo(s) · confirmado: 1 · nuevo: 7")


class TestMisReportes(ConAssistantTemporal):

    def test_reportes_html_mas_nuevo_primero(self):
        carpeta = self.carpeta_tmp / "reportes"
        carpeta.mkdir()
        (carpeta / "viejo.html").write_text("a", encoding="utf-8")
        (carpeta / "nuevo.html").write_text("b", encoding="utf-8")
        (carpeta / "otro.txt").write_text("c", encoding="utf-8")
        hace_rato = time.time() - 100
        os.utime(carpeta / "viejo.html", (hace_rato, hace_rato))
        self.assertEqual([r["nombre"] for r in panel.reportes_html(carpeta)], ["nuevo.html", "viejo.html"])
        self.assertEqual(panel.reportes_html(self.carpeta_tmp / "no-existe"), [])

    def test_findings_exportados_solo_los_de_runa(self):
        from runa import exportar
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        exportar.exportar(self.conexion, PROGRAMA, carpeta_assistant=self.assistant)
        # Algo del assistant que NO es de runa: no se lista
        ajeno = self.assistant / "findings" / PROGRAMA / "xss-1"
        ajeno.mkdir()
        (ajeno / "finding.json").write_text(json.dumps({"tipo": "XSS"}), encoding="utf-8")

        items = panel.findings_exportados(self.assistant)
        self.assertEqual([i["id"] for i in items], [ID_SQLI_PY])
        self.assertEqual(items[0]["programa"], PROGRAMA)
        self.assertEqual(items[0]["donde"], "app.py:19")
        self.assertFalse(items[0]["report_md"])
        (items[0]["carpeta"] / "report.md").write_text("# borrador", encoding="utf-8")
        self.assertTrue(panel.findings_exportados(self.assistant)[0]["report_md"])

    def test_leer_texto_no_falla(self):
        self.assertIn("no pude leer", panel.leer_texto(self.carpeta_tmp / "no-existe.txt"))
        largo = self.carpeta_tmp / "largo.txt"
        largo.write_text("x" * 50, encoding="utf-8")
        self.assertTrue(panel.leer_texto(largo, maximo=10).endswith("(... cortado ...)"))

    def test_url_objetivo_coincide(self):
        self.assertTrue(URL_OBJETIVO.endswith("objetivo-vulnerable"))
