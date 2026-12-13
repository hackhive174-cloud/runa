"""Tests de la revisión IA LOCAL (runa/ia_local.py, Ollama).

Sin red ni Ollama: el modelo se reemplaza por una función que devuelve JSON armado a mano, y el
HTTP por un servidor falso en 127.0.0.1. El de punta a punta con el modelo de verdad es opcional:
    $env:RUNA_TEST_OLLAMA=1
"""

import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from runa import base, config, ia, ia_local, trabajos
from runa.__main__ import main
from tests.test_triage import ConBaseTemporal


def respuesta(veredicto, severidad="sin cambio", **extra):
    datos = {"que_hace_la_linea": "qué hace la línea", "de_donde_viene_el_dato": "request",
             "quien_ataca": "remoto", "que_gana": "lee la base", "protecciones": "",
             "falta_verificar": "", "veredicto": veredicto, "severidad": severidad}
    datos.update(extra)
    return json.dumps(datos)


class CtxFalso:
    def __init__(self):
        self.lineas = []
        self.cancelar_despues = None

    def log(self, texto):
        self.lineas.append(texto)

    def chequear(self):
        if self.cancelar_despues is not None:
            if self.cancelar_despues == 0:
                raise trabajos.Cancelado()
            self.cancelar_despues -= 1


class TestDecision(unittest.TestCase):

    def test_veredicto_a_estado(self):
        casos = [("REAL", "x.sqli", "confirmado", "REAL-REPORTABLE"),
                 ("REAL", "python.flask.debug-enabled", "no-paga", "REAL-NO-PAGA"),
                 ("REAL", "express-check-csurf-middleware-usage", "no-paga", "REAL-NO-PAGA"),
                 ("FALSO-POSITIVO", "python.flask.debug-enabled", "falso-positivo", "FALSO-POSITIVO"),
                 ("DUDOSO", "x.sqli", "revisado", "DUDOSO")]
        for veredicto, regla, estado, final in casos:
            d = ia_local.decision_desde_respuesta("abc", respuesta(veredicto), "m", "librería", regla)
            self.assertEqual(d["estado"], estado, regla)
            self.assertTrue(d["nota"].startswith("IA local (m)\nVEREDICTO: " + final))
            self.assertIn("Tipo de repo: librería", d["nota"])

    def test_json_roto_o_veredicto_desconocido_queda_revisado(self):
        for texto in ("no es json", "[1, 2]", respuesta("CONFIRMADO"), respuesta("REAL-REPORTABLE")):
            d = ia_local.decision_desde_respuesta("abc", texto, "m", "x")
            self.assertEqual(d["estado"], "revisado")
            self.assertIn("no dio una respuesta válida", d["nota"])

    def test_severidad(self):
        d = ia_local.decision_desde_respuesta("abc", respuesta("REAL", "crítica"), "m", "x")
        self.assertEqual(d["severidad"], "crítica")
        d = ia_local.decision_desde_respuesta("abc", respuesta("REAL", "crítica"), "m", "x", "flask.debug-enabled")
        self.assertNotIn("severidad", d)                       # no-paga: no se toca la severidad
        for sev in ("sin cambio", "gravísima"):
            d = ia_local.decision_desde_respuesta("abc", respuesta("REAL", sev), "m", "x")
            self.assertNotIn("severidad", d)

    def test_renglones_segun_veredicto(self):
        d = ia_local.decision_desde_respuesta("a", respuesta("REAL"), "m", "x", "yaml.github-actions.mutable-action-tag")
        self.assertIn("No paga porque: GitHub Actions sin pinear", d["nota"])
        d = ia_local.decision_desde_respuesta("a", respuesta("DUDOSO", falta_verificar="app.py -> login()"), "m", "x")
        self.assertIn("Falta verificar: app.py -> login()", d["nota"])
        d = ia_local.decision_desde_respuesta("a", respuesta("FALSO-POSITIVO"), "m", "x")
        self.assertNotIn("No paga", d["nota"])

    def test_atacante_input_ganancia_en_un_renglon(self):
        d = ia_local.decision_desde_respuesta("a", respuesta("REAL"), "m", "x")
        self.assertIn("Atacante / Input / Ganancia: remoto / request / lee la base", d["nota"])


class TestPistas(unittest.TestCase):

    def test_flask_y_express_son_servicio_con_fuentes_remotas(self):
        p = ia_local.pistas_de_texto("from flask import Flask, request\nnombre = request.args.get('n')")
        self.assertEqual((p["tipo"], p["fuentes"]), (ia_local.SERVICIO, ["request.args"]))
        p = ia_local.pistas_de_texto('const express = require("express");\napp.get("/x", (req, res) => req.query.id)')
        self.assertEqual(p["tipo"], ia_local.SERVICIO)
        self.assertIn("Express", p["por_que"])
        self.assertEqual(p["fuentes"], ["req.query"])

    def test_cli_y_libreria(self):
        p = ia_local.pistas_de_texto("#!/usr/bin/env node\nconst args = process.argv.slice(2)")
        self.assertEqual((p["tipo"], p["fuentes"]), (ia_local.CLI, []))
        p = ia_local.pistas_de_texto("export function parse(s) { return s.split(',') }")
        self.assertEqual(p["tipo"], ia_local.LIBRERIA)

    def test_texto_de_pistas(self):
        self.assertIn("atacante remoto", ia_local.texto_pistas(
            {"tipo": ia_local.SERVICIO, "por_que": "Flask", "fuentes": ["request.args"]}))
        self.assertIn("no pude leer", ia_local.texto_pistas(None))

    def test_agrupar_misma_regla_y_codigo(self):
        a = {"id": "1", "origen_repo": "r@x", "regla": "R", "fragmento": "uses: a@v4"}
        b = {"id": "2", "origen_repo": "r@y", "regla": "R", "fragmento": "uses:   a@v4"}
        c = {"id": "3", "origen_repo": "r", "regla": "R", "fragmento": "uses: b@v1"}
        self.assertEqual([len(g) for g in ia_local.agrupar([a, b, c]).values()], [2, 1])


class TestRevisar(ConBaseTemporal):

    def revisar(self, preguntar_fn, ctx=None, **kw):
        self.ctx = ctx or CtxFalso()
        return ia_local.revisar(self.ctx, ruta_base=self.ruta_base, modelo="m", bandeja="todas",
                                carpeta_revisiones=self.carpeta_tmp / "revisiones", preguntar_fn=preguntar_fn, **kw)

    def fila(self, id_):
        return dict(self.conexion.execute("SELECT * FROM hallazgos WHERE id = ?", (id_,)).fetchone())

    def test_marca_todos_y_guarda_el_json(self):
        preguntas = []

        def modelo(sistema, usuario, schema):
            preguntas.append(usuario)
            return respuesta("REAL" if "app.py:19" in usuario else "FALSO-POSITIVO")

        resumen = self.revisar(modelo)
        self.assertEqual(len(preguntas), 8)                              # una pregunta por hallazgo
        self.assertTrue(all("Pistas del archivo" in u for u in preguntas))
        self.assertEqual(resumen["revisados"], 8)
        self.assertEqual(resumen["por_estado"], {"confirmado": 1, "falso-positivo": 7})
        estados = {f["id"]: f["estado"] for f in base.listar(self.conexion)}
        self.assertNotIn("nuevo", estados.values())
        sqli = [f for f in base.listar(self.conexion) if (f["archivo"], f["linea"]) == ("app.py", 19)][0]
        self.assertEqual(sqli["estado"], "confirmado")
        self.assertIn("Tipo de repo: servicio expuesto (Flask", sqli["nota_ia"])
        guardado = json.loads(Path(resumen["archivo"]).read_text(encoding="utf-8"))
        self.assertEqual(len(guardado), 8)

    def test_solo_los_nuevo_y_filtro_por_id(self):
        ids = [f["id"] for f in base.listar(self.conexion)]
        base.marcar(self.conexion, ids[0], "confirmado", "a mano")
        resumen = self.revisar(lambda s, u, sch: respuesta("FALSO-POSITIVO"), ids=[ids[0][:6], ids[1][:6]])
        self.assertEqual(resumen["revisados"], 1)
        self.assertEqual(self.fila(ids[0])["nota_ia"], "a mano")             # lo ya revisado no se toca
        self.assertEqual(self.fila(ids[1])["estado"], "falso-positivo")

    def test_grupo_recibe_el_mismo_veredicto(self):
        ids = [f["id"] for f in base.listar(self.conexion)][:2]
        self.conexion.execute("UPDATE hallazgos SET regla = 'R', fragmento = 'igual' WHERE id IN (?, ?)", ids)
        self.conexion.commit()
        llamadas = []
        self.revisar(lambda s, u, sch: llamadas.append(u) or respuesta("FALSO-POSITIVO"), ids=ids)
        self.assertEqual(len(llamadas), 1)
        notas = [self.fila(i)["nota_ia"] for i in ids]
        self.assertEqual(sum("Mismo veredicto que" in n for n in notas), 1)
        self.assertEqual({self.fila(i)["estado"] for i in ids}, {"falso-positivo"})

    def test_cancelar_deja_guardado_lo_hecho(self):
        ctx = CtxFalso()
        ctx.cancelar_despues = 2
        with self.assertRaises(trabajos.Cancelado):
            self.revisar(lambda s, u, sch: respuesta("FALSO-POSITIVO"), ctx=ctx)
        estados = [f["estado"] for f in base.listar(self.conexion)]
        self.assertEqual(estados.count("falso-positivo"), 2)
        self.assertEqual(len(list((self.carpeta_tmp / "revisiones").glob("revision-local-*.json"))), 1)

    def test_nada_pendiente(self):
        resumen = self.revisar(lambda s, u, sch: self.fail("no tenía que preguntar"), repo="otro-repo")
        self.assertEqual(resumen["revisados"], 0)


class OllamaFalso(BaseHTTPRequestHandler):
    """Responde /api/tags y /api/chat como Ollama."""
    cuerpos = []

    def _json(self, datos):
        crudo = json.dumps(datos).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(crudo)))
        self.end_headers()
        self.wfile.write(crudo)

    def do_GET(self):
        self._json({"models": [{"name": "m:latest"}]})

    def do_POST(self):
        cuerpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        OllamaFalso.cuerpos.append(cuerpo)
        self._json({"message": {"role": "assistant", "content": respuesta("FALSO-POSITIVO")}})

    def log_message(self, *args):
        pass


class TestHTTP(unittest.TestCase):

    def setUp(self):
        self.servidor = HTTPServer(("127.0.0.1", 0), OllamaFalso)
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.servidor.server_port}"
        OllamaFalso.cuerpos = []

    def tearDown(self):
        if self.servidor:
            self.servidor.shutdown()
            self.servidor.server_close()

    def test_disponible_y_modelo(self):
        self.assertEqual(ia_local.disponible("m", self.url), (True, ""))
        ok, motivo = ia_local.disponible("otro:7b", self.url)
        self.assertFalse(ok)
        self.assertIn("ollama pull otro:7b", motivo)

    def test_pregunta_con_schema_y_sin_streaming(self):
        texto = ia_local.preguntar("sis", "usu", ia_local.SCHEMA_HALLAZGO, "m", self.url)
        self.assertEqual(json.loads(texto)["veredicto"], "FALSO-POSITIVO")
        cuerpo = OllamaFalso.cuerpos[0]
        self.assertEqual((cuerpo["model"], cuerpo["stream"], cuerpo["options"]["temperature"]), ("m", False, 0))
        self.assertEqual(cuerpo["format"], ia_local.SCHEMA_HALLAZGO)

    def test_ollama_apagado(self):
        self.servidor.shutdown()
        self.servidor.server_close()
        self.servidor = None
        ok, motivo = ia_local.disponible("m", self.url)
        self.assertFalse(ok)
        self.assertIn("Ollama no está corriendo", motivo)

    def test_solo_localhost(self):
        with self.assertRaises(ia_local.ErrorIALocal):
            ia_local.preguntar("s", "u", {}, "m", "http://ejemplo.com:11434")


class TestMotor(ConBaseTemporal):

    def test_ia_revisar_usa_el_motor_local(self):
        llamadas = []

        def falso(ctx, repo, severidades, ruta_base, bandeja):
            llamadas.append((repo, ruta_base, bandeja))
            return {"revisados": 3, "por_estado": {}, "archivo": None}

        with mock.patch.object(ia, "motor", return_value="local"), \
                mock.patch.object(ia_local, "disponible", return_value=(True, "")), \
                mock.patch.object(ia_local, "revisar", falso):
            resultado = ia.revisar(CtxFalso(), repo="r", ruta_base=self.ruta_base)
        self.assertEqual(llamadas, [("r", self.ruta_base, "principal")])
        self.assertEqual((resultado["subtype"], resultado["is_error"], resultado["revisados"]), ("success", False, 3))

    def test_sin_ollama_es_error_de_ia(self):
        with mock.patch.object(ia, "motor", return_value="local"), \
                mock.patch.object(ia_local, "disponible", return_value=(False, "Ollama no está corriendo")):
            with self.assertRaises(ia.ErrorIA):
                ia.revisar(CtxFalso())
            self.assertEqual(ia.disponible(), (False, "Ollama no está corriendo"))

    def test_cli_sin_ollama(self):
        with mock.patch.object(ia_local, "disponible", return_value=(False, "Ollama no está corriendo")):
            self.assertEqual(main(["revisar", "--base", str(self.ruta_base)]), 2)


@unittest.skipUnless(os.environ.get("RUNA_TEST_OLLAMA"), "poné RUNA_TEST_OLLAMA=1 (usa el modelo local, tarda)")
class TestPuntaAPuntaOllama(ConBaseTemporal):
    """Con el modelo de verdad sobre los hallazgos plantados del objetivo."""

    def test_modelo_real(self):
        ok, motivo = ia_local.disponible()
        self.assertTrue(ok, motivo)
        ctx = CtxFalso()
        try:
            resumen = ia_local.revisar(ctx, ruta_base=self.ruta_base, bandeja="todas",
                                       carpeta_revisiones=self.carpeta_tmp / "revisiones")
        finally:
            print("\n".join(ctx.lineas))
        self.assertEqual(resumen["revisados"], 8)
        for f in base.listar(self.conexion):
            print(f"{f['archivo']}:{f['linea']} -> {f['estado']}\n{f['nota_ia']}\n")
        estado = {(f["archivo"], f["linea"]): f["estado"] for f in base.listar(self.conexion)}
        # Los 5 bugs plantados tienen que salir reales (confirmado). Lo demás no se exige.
        plantados = [("app.py", 19), ("app.py", 28), ("config.py", 6), ("server.js", 13), ("server.js", 22)]
        self.assertEqual({l: estado[l] for l in plantados}, {l: "confirmado" for l in plantados})
