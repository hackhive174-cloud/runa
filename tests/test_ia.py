"""Tests de la Fase 6c — botón "Revisar con IA" (runa/ia.py) y el alcance en `runa contexto`.

NUNCA corren el `claude` de verdad (ni la IA ni la red): el "claude" es un script de
Python que imprime eventos stream-json falsos, y `auth status` se simula.
"""

import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runa import contexto, ia, scope_h1, trabajos
from runa.config import RAIZ


class TestComando(unittest.TestCase):

    def test_permisos_minimos_y_nunca_skip(self):
        cmd = ia.armar_comando("claude.exe", repo="vercel__ms", severidades=["alta", "crítica"])
        self.assertEqual(cmd[:2], ["claude.exe", "-p"])
        self.assertTrue(cmd[2].startswith("/revisar-hallazgos "))
        self.assertIn("--repo vercel__ms", cmd[2])
        self.assertIn("--severidad alta,crítica", cmd[2])
        self.assertIn("MODO NO INTERACTIVO", cmd[2])
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        self.assertNotIn("bypassPermissions", cmd)
        self.assertIn("--max-turns", cmd)
        permitidas = cmd[cmd.index("--allowedTools") + 1:]
        self.assertEqual(permitidas, [
            "Bash(./.venv/Scripts/python.exe -X utf8 -m runa listar *)",
            "Bash(./.venv/Scripts/python.exe -X utf8 -m runa contexto *)",
            "Bash(./.venv/Scripts/python.exe -X utf8 -m runa aplicar *)",
            "Bash(./.venv/Scripts/python.exe -X utf8 -m runa marcar *)",
            "Bash(./.venv/Scripts/python.exe -X utf8 -m runa reporte *)",
            "Edit(./datos/revisiones/**)",
        ])
        negadas = cmd[cmd.index("--disallowedTools") + 1:cmd.index("--allowedTools")]
        self.assertEqual(negadas, ["WebFetch", "WebSearch"])

    def test_add_dir_solo_para_carpetas_fuera_de_runa(self):
        afuera = Path(tempfile.mkdtemp())
        try:
            cmd = ia.armar_comando("claude.exe", carpetas=[str(RAIZ / "objetivo-vulnerable"), str(afuera)])
            agregadas = cmd[cmd.index("--add-dir") + 1:cmd.index("--disallowedTools")]
            self.assertEqual(agregadas, [str(afuera.resolve())])
        finally:
            shutil.rmtree(afuera, ignore_errors=True)
        self.assertNotIn("--add-dir", ia.armar_comando("claude.exe", carpetas=[str(RAIZ / "objetivo-vulnerable")]))

    def test_prompt_sin_caracteres_de_shell(self):
        # Aunque se usa claude.exe directo, el prompt no lleva nada que cmd.exe interprete
        prompt = ia.armar_prompt("vercel__next.js", ["media"])
        for raro in "&|<>^%!\"":
            self.assertNotIn(raro, prompt, raro)


class TestSuscripcion(unittest.TestCase):

    def test_saca_las_variables_de_api(self):
        entorno = ia.entorno_suscripcion({"ANTHROPIC_API_KEY": "sk-x", "ANTHROPIC_AUTH_TOKEN": "t",
                                          "CLAUDE_CODE_USE_BEDROCK": "1", "PATH": "c:/x"})
        self.assertEqual(entorno, {"PATH": "c:/x"})

    def test_metodo_de_auth(self):
        salida = json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": "x@y.z"})
        self.assertEqual(ia.metodo_de_auth(salida), (True, "claude.ai"))
        self.assertEqual(ia.metodo_de_auth("no json"), (False, "desconocido"))

    def test_no_lanza_si_no_es_suscripcion(self):
        ctx = mock.Mock()
        with mock.patch.object(ia, "_auth_status", return_value=json.dumps({"loggedIn": True, "authMethod": "api_key"})):
            with self.assertRaises(ia.ErrorIA) as error:
                ia.chequear_suscripcion(ctx, "claude", {})
        self.assertIn("NUNCA por API", str(error.exception))
        with mock.patch.object(ia, "_auth_status", return_value=json.dumps({"loggedIn": False})):
            with self.assertRaises(ia.ErrorIA):
                ia.chequear_suscripcion(ctx, "claude", {})


class TestEventos(unittest.TestCase):

    def test_init_result_y_herramientas(self):
        estado = {"api": False, "resultado": None}
        f = lambda e: ia.formatear_evento(json.dumps(e), estado)
        self.assertIn("sin clave API", f({"type": "system", "subtype": "init", "model": "m", "apiKeySource": "none"}))
        self.assertFalse(estado["api"])
        texto = f({"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Reviso ms"},
            {"type": "tool_use", "name": "Bash", "input": {"command": "./.venv/Scripts/python.exe -X utf8 -m runa listar"}}]}})
        self.assertEqual(texto, "IA: Reviso ms\n→ Bash: ./.venv/Scripts/python.exe -X utf8 -m runa listar")
        error = f({"type": "user", "message": {"content": [
            {"type": "tool_result", "is_error": True, "content": "Permission denied\nmas"}]}})
        self.assertEqual(error, "  ✗ Permission denied")
        fin = f({"type": "result", "subtype": "success", "num_turns": 7, "duration_ms": 61000,
                 "permission_denials": [{"tool_name": "WebFetch"}]})
        self.assertIn("7 vueltas, 61 s", fin)
        self.assertIn("Permisos negados: 1 (WebFetch)", fin)
        self.assertEqual(estado["resultado"]["num_turns"], 7)

    def test_init_con_clave_api_marca_el_corte(self):
        estado = {"api": False, "resultado": None}
        texto = ia.formatear_evento(json.dumps({"type": "system", "subtype": "init",
                                                "apiKeySource": "ANTHROPIC_API_KEY"}), estado)
        self.assertTrue(estado["api"])
        self.assertIn("ERROR", texto)


GUION_OK = """
import json, sys
print(json.dumps({"type": "system", "subtype": "init", "model": "falso", "apiKeySource": "none"}), flush=True)
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "listo"}]}}), flush=True)
print(json.dumps({"type": "result", "subtype": "success", "num_turns": 3, "duration_ms": 2000}), flush=True)
"""

GUION_API = """
import json, time
print(json.dumps({"type": "system", "subtype": "init", "apiKeySource": "ANTHROPIC_API_KEY"}), flush=True)
time.sleep(60)
"""


class TestRevisarConClaudeFalso(unittest.TestCase):

    def correr(self, guion):
        carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, carpeta, True)
        script = carpeta / "claude_falso.py"
        script.write_text(guion, encoding="utf-8")
        suscripcion = json.dumps({"loggedIn": True, "authMethod": "claude.ai"})
        with mock.patch.object(ia, "ruta_claude", return_value="claude"), \
                mock.patch.object(ia, "_auth_status", return_value=suscripcion), \
                mock.patch.object(ia, "armar_comando", return_value=[sys.executable, str(script)]):
            t = trabajos.Gestor().lanzar("ia", lambda ctx: ia.revisar_claude(ctx, repo="ms"))
            t.esperar(30)
        return t

    def test_corrida_normal(self):
        t = self.correr(GUION_OK)
        self.assertEqual(t.estado, trabajos.TERMINADO, t.texto_log())
        log = t.texto_log()
        self.assertIn("Autenticación: claude.ai (suscripción)", log)
        self.assertIn("IA: listo", log)
        self.assertIn("3 vueltas", log)
        self.assertEqual(t.resultado["num_turns"], 3)

    def test_si_usa_clave_api_se_corta(self):
        inicio = time.time()
        t = self.correr(GUION_API)
        self.assertEqual(t.estado, trabajos.CANCELADO, t.texto_log())
        self.assertIn("usando una clave API", t.texto_log())
        self.assertLess(time.time() - inicio, 30)

    def test_sin_claude_en_el_path(self):
        with mock.patch.object(ia, "ruta_claude", return_value=None):
            t = trabajos.Gestor().lanzar("ia", lambda ctx: ia.revisar_claude(ctx))
            t.esperar(10)
        self.assertEqual(t.estado, trabajos.ERROR)
        self.assertIn("corré la skill desde VS Code", t.texto_log())


class TestAlcance(unittest.TestCase):
    """La instruction del scope llega a la IA por `runa contexto`."""

    def setUp(self):
        self.scopes = {"vercel": scope_h1.leer_archivo(RAIZ / "ejemplos" / "scopes_vercel.csv")}

    def test_instrucciones_de_repo_y_org(self):
        ba = scope_h1.instrucciones_de("better-auth__better-auth@abc", self.scopes)
        self.assertEqual([(p, o) for p, o, _ in ba], [("vercel", scope_h1.REPO)])   # otro dueño: sin org
        self.assertIn("core library", ba[0][2])
        # vercel/ms está listado APARTE: asset propio (sin instruction) + la org solo como extra
        ms = scope_h1.instrucciones_de("vercel__ms", self.scopes)
        self.assertEqual([(p, o, t[:10]) for p, o, t in ms][0], ("vercel", scope_h1.REPO, ""))
        self.assertEqual(ms[1][1], scope_h1.ORG_EXTRA)
        self.assertIn("vulnerable GitHub Action", ms[1][2])
        self.assertEqual([o for _, o, _ in scope_h1.instrucciones_de("ms@4ff48ce", self.scopes)],
                         [scope_h1.REPO, scope_h1.ORG_EXTRA])
        # Un repo de vercel que NO está listado: solo lo cubre la org, y vale lo que dice
        otro = scope_h1.instrucciones_de("vercel__hyper", self.scopes)
        self.assertEqual([o for _, o, _ in otro], [scope_h1.ORG])
        self.assertEqual(scope_h1.instrucciones_de("otro", self.scopes), [])
        self.assertEqual(scope_h1.instrucciones_de("acme__x", self.scopes), [])

    def test_contexto_no_aplica_exclusiones_de_la_org_a_un_repo_listado(self):
        h = {"id": "abc123", "categoria": "XSS", "archivo": "a.js", "linea": 1, "severidad": "media",
             "estado": "nuevo", "regla": "r", "origen_repo": "vercel__ms@1", "fragmento": "x"}
        texto = contexto.armar([h], alcance={"vercel__ms": scope_h1.instrucciones_de("vercel__ms", self.scopes)})
        self.assertIn("asset propio, en scope", texto)
        self.assertIn("**NO** se aplican", texto)
        h2 = dict(h, origen_repo="vercel__hyper@1")
        texto = contexto.armar([h2], alcance={"vercel__hyper": scope_h1.instrucciones_de("vercel__hyper", self.scopes)})
        self.assertIn("NO está listado como repo", texto)

    def test_contexto_muestra_el_alcance_una_vez(self):
        h = {"id": "abc123", "categoria": "XSS", "archivo": "a.js", "linea": 1, "severidad": "media",
             "estado": "nuevo", "regla": "r", "origen_repo": "better-auth__better-auth@1", "fragmento": "x"}
        texto = contexto.armar([h, dict(h, id="def456")], alcance={
            "better-auth__better-auth": scope_h1.instrucciones_de("better-auth__better-auth", self.scopes)})
        self.assertEqual(texto.count("## Alcance según el scope de HackerOne"), 1)
        self.assertIn("core library", texto)
        self.assertNotIn("Alcance según", contexto.armar([h]))   # sin scope, no hay sección
