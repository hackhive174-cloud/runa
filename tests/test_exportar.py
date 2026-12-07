"""Tests de la Fase 5 — export al bug-bounty-assistant (runa/exportar.py y `runa exportar`).

Usan una base temporal y un "assistant" falso en una carpeta temporal (nunca el real).
Sin red.
"""

import contextlib
import io
import json

from runa import base, exportar
from runa.__main__ import main
from tests.test_revision import ID_SQLI_PY
from tests.test_triage import ID_SECRET_KEY, ConBaseTemporal

PROGRAMA = "programa-prueba"
URL_OBJETIVO = "https://github.com/hackhive/objetivo-vulnerable"


class ConAssistantTemporal(ConBaseTemporal):
    """Base temporal + un bug-bounty-assistant falso con scope/<programa>.scope.json."""

    def setUp(self):
        super().setUp()
        self.assistant = self.carpeta_tmp / "bug-bounty-assistant"
        (self.assistant / "scope").mkdir(parents=True)
        self.escribir_scope({"programa": PROGRAMA, "in_scope_source_code": [URL_OBJETIVO],
                             "out_of_scope": []})

    def escribir_scope(self, scope):
        (self.assistant / "scope" / f"{PROGRAMA}.scope.json").write_text(
            json.dumps(scope), encoding="utf-8")

    def exportar(self, **kw):
        return exportar.exportar(self.conexion, PROGRAMA, carpeta_assistant=self.assistant, **kw)

    def carpeta_de(self, id_):
        return self.assistant / "findings" / PROGRAMA / f"runa-{id_}"


class TestExportar(ConAssistantTemporal):

    def test_solo_exporta_confirmados(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado", "REAL. f-string en execute.", "crítica")
        base.marcar(self.conexion, ID_SECRET_KEY, "revisado")
        r = self.exportar()
        self.assertEqual([i for i, _ in r["exportados"]], [ID_SQLI_PY])
        self.assertEqual(r["saltados"], [])
        self.assertFalse(self.carpeta_de(ID_SECRET_KEY).exists())

    def test_formato_finding_json_y_codigo(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado", "REAL. f-string en execute.", "crítica")
        self.exportar()
        carpeta = self.carpeta_de(ID_SQLI_PY)
        finding = json.loads((carpeta / "finding.json").read_text(encoding="utf-8"))
        self.assertEqual(finding["severidad_sugerida"], "Crítica")
        self.assertEqual(finding["nota_ia"], "REAL. f-string en execute.")
        self.assertEqual((finding["archivo"], finding["linea"]), ("app.py", 19))
        self.assertEqual(finding["url_repo"], URL_OBJETIVO)
        self.assertEqual(finding["runa_id"], ID_SQLI_PY)
        for clave in ("tipo", "regla", "repo", "evidencia", "fecha_utc"):
            self.assertTrue(finding[clave], clave)
        codigo = (carpeta / "codigo.txt").read_text(encoding="utf-8")
        self.assertIn(">>   19 |", codigo)       # la línea del bug, marcada

    def test_no_pisa_report_md_al_reexportar(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        self.exportar()
        reporte_md = self.carpeta_de(ID_SQLI_PY) / "report.md"
        reporte_md.write_text("borrador del report-builder", encoding="utf-8")
        base.marcar(self.conexion, ID_SQLI_PY, nota="nota nueva")
        self.exportar()
        self.assertEqual(reporte_md.read_text(encoding="utf-8"), "borrador del report-builder")
        finding = json.loads((self.carpeta_de(ID_SQLI_PY) / "finding.json").read_text(encoding="utf-8"))
        self.assertEqual(finding["nota_ia"], "nota nueva")

    def test_filtro_por_repo(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        self.assertEqual(self.exportar(repo="otro-repo")["exportados"], [])
        self.assertEqual(len(self.exportar(repo="objetivo-vulnerable")["exportados"]), 1)


class TestScope(ConAssistantTemporal):

    def test_repo_fuera_de_in_scope_no_se_exporta(self):
        self.escribir_scope({"in_scope_source_code": ["https://github.com/otra/cosa"]})
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        r = self.exportar()
        self.assertEqual(r["exportados"], [])
        self.assertIn("no aparece en in_scope_source_code", r["saltados"][0][1])
        self.assertFalse(self.carpeta_de(ID_SQLI_PY).exists())

    def test_out_of_scope_gana(self):
        self.escribir_scope({"in_scope_source_code": [URL_OBJETIVO], "out_of_scope": [URL_OBJETIVO]})
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        self.assertIn("out_of_scope", self.exportar()["saltados"][0][1])

    def test_scope_sin_codigo_fuente(self):
        self.escribir_scope({"in_scope": ["*.ejemplo.com"]})
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        self.assertIn("no tiene in_scope_source_code", self.exportar()["saltados"][0][1])

    def test_sin_archivo_de_scope_es_error(self):
        with self.assertRaises(exportar.ErrorExportar):
            exportar.exportar(self.conexion, "no-existe", carpeta_assistant=self.assistant)

    def test_sin_scope_json_usa_el_csv_importado_en_runa(self):
        from runa import scope_h1
        # Programa importado por CSV en runa (6b), sin scope.json en el assistant
        filas = scope_h1.leer_csv(
            "identifier,asset_type,instruction,eligible_for_bounty,eligible_for_submission,max_severity\n"
            "https://github.com/hackhive/objetivo-vulnerable,SOURCE_CODE,,true,true,critical\n"
            "https://github.com/hackhive/no-paga,SOURCE_CODE,,false,true,critical\n"
            "https://github.com/hackhive,SOURCE_CODE,org entera,true,true,critical\n"
            "ejemplo.com,URL,,true,true,critical\n")
        base.guardar_programa(self.conexion, "desde-csv", filas)
        scope = exportar.scope_para(self.conexion, "desde-csv", self.assistant)
        self.assertEqual(scope["in_scope_source_code"], ["https://github.com/hackhive/objetivo-vulnerable"])
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        r = exportar.exportar(self.conexion, "desde-csv", carpeta_assistant=self.assistant)
        self.assertEqual([i for i, _ in r["exportados"]], [ID_SQLI_PY])
        self.assertTrue((self.assistant / "findings" / "desde-csv" / f"runa-{ID_SQLI_PY}" / "finding.json").is_file())
        self.assertFalse((self.assistant / "scope" / "desde-csv.scope.json").exists())   # no escribe en el assistant

    def test_scope_json_del_assistant_manda_sobre_el_csv(self):
        from runa import scope_h1
        filas = scope_h1.leer_csv(
            "identifier,asset_type,instruction,eligible_for_bounty,eligible_for_submission,max_severity\n"
            "https://github.com/otro/repo,SOURCE_CODE,,true,true,critical\n")
        base.guardar_programa(self.conexion, PROGRAMA, filas)
        self.assertEqual(exportar.scope_para(self.conexion, PROGRAMA, self.assistant)["in_scope_source_code"],
                         [URL_OBJETIVO])

    def test_programa_con_ruta_rara_es_error(self):
        for malo in ("../fuera", "a/b", "", "Mayus"):
            with self.assertRaises(exportar.ErrorExportar, msg=malo):
                exportar.exportar(self.conexion, malo, carpeta_assistant=self.assistant)

    def test_nombres_de_repo(self):
        scope = {"in_scope_source_code": ["https://github.com/vercel/ms",
                                          "https://github.com/vercel"]}   # org sola: no cuenta
        self.assertEqual(exportar.repo_en_scope("ms@4ff48ce", scope)[0], "https://github.com/vercel/ms")
        self.assertEqual(exportar.repo_en_scope("vercel__ms@abc", scope)[0], "https://github.com/vercel/ms")
        self.assertIsNone(exportar.repo_en_scope("vercel@abc", scope)[0])
        self.assertIsNone(exportar.repo_en_scope("otro__ms@abc", scope)[0])


class TestComandoExportar(ConAssistantTemporal):

    def correr(self, *args):
        salida, errores = io.StringIO(), io.StringIO()
        self.conexion.commit()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(errores):
            codigo = main(["exportar", "--base", str(self.ruta_base),
                           "--assistant", str(self.assistant), *args])
        return codigo, salida.getvalue(), errores.getvalue()

    def test_cli_exporta(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        codigo, salida, _ = self.correr("--programa", PROGRAMA)
        self.assertEqual(codigo, 0)
        self.assertIn("1 exportado(s)", salida)
        self.assertTrue((self.carpeta_de(ID_SQLI_PY) / "finding.json").is_file())

    def test_cli_sin_scope(self):
        codigo, _, errores = self.correr("--programa", "no-existe")
        self.assertEqual(codigo, 2)
        self.assertIn("No existe", errores)
