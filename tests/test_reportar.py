"""Tests de la Fase 6d — botón "Generar reporte" (runa/reportar.py).

NUNCA corren el `claude` de verdad: el "claude" es un script de Python que imprime eventos
stream-json falsos y escribe un report.md, y `auth status` se simula. Assistant y base temporales.
"""

import json
import sys
from pathlib import Path
from unittest import mock

from runa import base, ia, reportar, trabajos
from tests.test_exportar import PROGRAMA, ConAssistantTemporal
from tests.test_revision import ID_SQLI_PY
from tests.test_triage import ID_SECRET_KEY

# "claude" falso: corre con cwd = assistant y escribe el report.md de las carpetas que recibe
GUION_REPORT_BUILDER = """
import json, sys
from pathlib import Path
print(json.dumps({"type": "system", "subtype": "init", "model": "falso", "apiKeySource": "none"}), flush=True)
for carpeta in sys.argv[1:]:
    (Path(carpeta) / "report.md").write_text("# Inyección SQL en app.py\\nINCOMPLETO: falta PoC dinámica\\n", encoding="utf-8")
print(json.dumps({"type": "result", "subtype": "success", "num_turns": 4, "duration_ms": 3000}), flush=True)
"""

SUSCRIPCION = json.dumps({"loggedIn": True, "authMethod": "claude.ai"})


class TestComando(ConAssistantTemporal):

    def test_permisos_minimos_y_nunca_skip(self):
        cmd = reportar.armar_comando("claude.exe", "arc-bbp", ["abc123", "def456"])
        self.assertEqual(cmd[:2], ["claude.exe", "-p"])
        self.assertTrue(cmd[2].startswith("/report-builder programa arc-bbp."))
        self.assertIn("findings/arc-bbp/runa-abc123, findings/arc-bbp/runa-def456", cmd[2])
        self.assertIn("MODO NO INTERACTIVO", cmd[2])
        self.assertIn("INCOMPLETO", cmd[2])
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        self.assertNotIn("bypassPermissions", cmd)
        self.assertEqual(cmd[cmd.index("--allowedTools") + 1:], ["Edit(./findings/arc-bbp/runa-*/report.md)"])
        negadas = cmd[cmd.index("--disallowedTools") + 1:cmd.index("--allowedTools")]
        self.assertEqual(negadas, ["Bash", "WebFetch", "WebSearch"])

    def test_prompt_sin_caracteres_de_shell(self):
        prompt = reportar.armar_prompt("live-nation", ["abc123"])
        for raro in "&|<>^%!\"":
            self.assertNotIn(raro, prompt, raro)

    def test_programa_invalido_no_llega_a_la_regla(self):
        from runa import exportar
        for malo in ("../x", "a/b", "A B", ""):
            with self.assertRaises(exportar.ErrorExportar):
                reportar.permisos(malo)

    def test_programas_del_assistant(self):
        (self.assistant / "scope" / "Malo Nombre.scope.json").write_text("{}", encoding="utf-8")
        self.assertEqual(reportar.programas_assistant(self.assistant), [PROGRAMA])
        self.assertEqual(reportar.programas_assistant(self.carpeta_tmp / "no-existe"), [])
        # + los programas importados por CSV en runa, sin repetir
        self.assertEqual(reportar.programas_assistant(self.assistant, ["vercel", PROGRAMA, "Malo Nombre"]),
                         sorted([PROGRAMA, "vercel"]))

    def test_a_redactar_respeta_report_md_existente(self):
        a, b = self.carpeta_tmp / "a", self.carpeta_tmp / "b"
        a.mkdir(), b.mkdir()
        (a / "report.md").write_text("mío", encoding="utf-8")
        self.assertEqual(reportar.a_redactar([("a", a), ("b", b)]), [("b", b)])
        self.assertEqual(len(reportar.a_redactar([("a", a), ("b", b)], rehacer=True)), 2)


class TestGenerar(ConAssistantTemporal):

    def correr(self, rehacer=False, claude="claude"):
        script = self.carpeta_tmp / "claude_falso.py"
        script.write_text(GUION_REPORT_BUILDER, encoding="utf-8")
        comandos = []

        def comando_falso(claude_, programa, ids, max_turnos=reportar.MAX_TURNOS):
            comandos.append((programa, ids))
            return [sys.executable, str(script)] + [f"findings/{programa}/runa-{i}" for i in ids]

        with mock.patch.object(ia, "ruta_claude", return_value=claude), \
                mock.patch.object(ia, "_auth_status", return_value=SUSCRIPCION), \
                mock.patch.object(reportar, "armar_comando", comando_falso):
            t = trabajos.Gestor().lanzar("reporte", lambda ctx: reportar.generar(
                ctx, PROGRAMA, rehacer=rehacer, ruta_base=self.ruta_base, carpeta_assistant=self.assistant))
            t.esperar(30)
        return t, comandos

    def test_exporta_y_redacta(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado", "REAL. f-string en execute.", "crítica")
        t, comandos = self.correr()
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        self.assertEqual(comandos, [(PROGRAMA, [ID_SQLI_PY])])
        carpeta = self.carpeta_de(ID_SQLI_PY)
        self.assertTrue((carpeta / "finding.json").is_file())        # paso 1: export de la Fase 5
        self.assertIn("INCOMPLETO", (carpeta / "report.md").read_text(encoding="utf-8"))   # paso 2
        self.assertEqual(t.resultado["listos"], [ID_SQLI_PY])
        log = t.texto_log()
        self.assertIn("Autenticación: claude.ai (suscripción)", log)
        self.assertIn("report.md escritos: 1 de 1", log)

    def test_no_pisa_report_md_salvo_rehacer(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        self.exportar()
        (self.carpeta_de(ID_SQLI_PY) / "report.md").write_text("editado a mano", encoding="utf-8")
        t, comandos = self.correr()
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        self.assertEqual(comandos, [])                                 # no lanzó claude
        self.assertIn("rehacer", t.texto_log())
        self.assertEqual((self.carpeta_de(ID_SQLI_PY) / "report.md").read_text(encoding="utf-8"), "editado a mano")
        t, comandos = self.correr(rehacer=True)
        self.assertEqual(comandos, [(PROGRAMA, [ID_SQLI_PY])])

    def test_sin_confirmados_en_scope_no_lanza_claude(self):
        base.marcar(self.conexion, ID_SECRET_KEY, "revisado")
        t, comandos = self.correr()
        self.assertEqual(t.estado, trabajos.ERROR)
        self.assertEqual(comandos, [])
        self.assertIn("no hay nada que reportar", t.texto_log())

    def test_sin_scope_del_programa(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        (self.assistant / "scope" / f"{PROGRAMA}.scope.json").unlink()
        t, comandos = self.correr()
        self.assertEqual(t.estado, trabajos.ERROR)
        self.assertIn("scope", t.texto_log())
        self.assertEqual(comandos, [])

    def test_sin_claude_en_el_path(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        t, comandos = self.correr(claude=None)
        self.assertEqual(t.estado, trabajos.ERROR)
        self.assertIn("corré la skill desde VS Code", t.texto_log())
        self.assertTrue((self.carpeta_de(ID_SQLI_PY) / "finding.json").is_file())   # el export sí quedó
        self.assertFalse((self.carpeta_de(ID_SQLI_PY) / "report.md").exists())
