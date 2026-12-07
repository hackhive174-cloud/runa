"""Scope sin esquema (Twilio), organizaciones enteras y su expansión con la API de GitHub.

La API se simula (sin red): `abrir` falso que devuelve páginas armadas a mano.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from runa import base, github_org, panel, scope_h1
from runa.__main__ import main
from runa.config import RAIZ

CSV_TWILIO = RAIZ / "ejemplos" / "scopes_twilio.csv"
STYTCH_PAGAN = ["is-agent", "stytch-android", "stytch-browser", "stytch-dotnet", "stytch-go", "stytch-ios",
                "stytch-ios-dfp", "stytch-java", "stytch-management-go", "stytch-management-python",
                "stytch-mobile", "stytch-node", "stytch-php", "stytch-python", "stytch-ruby", "stytch-rust",
                "terraform-provider-stytch"]


def fila_csv(identifier, bounty="true"):
    return {"identifier": identifier, "asset_type": "SOURCE_CODE", "eligible_for_bounty": bounty,
            "eligible_for_submission": bounty}


class TestIdentificadores(unittest.TestCase):

    def test_con_y_sin_esquema_git_y_barra(self):
        for ident in ("github.com/stytchauth/stytch-go", "https://github.com/stytchauth/stytch-go",
                      "http://www.github.com/stytchauth/stytch-go/", "github.com/stytchauth/stytch-go.git",
                      "https://github.com/StytchAuth/Stytch-Go.git/"):
            f = scope_h1.clasificar(fila_csv(ident))
            self.assertEqual((f["tipo"], f["owner"], f["repo"]), (scope_h1.REPO, "stytchauth", "stytch-go"), ident)
        for ident in ("github.com/twilio", "https://github.com/twilio/", "www.github.com/twilio-labs"):
            self.assertEqual(scope_h1.clasificar(fila_csv(ident))["tipo"], scope_h1.ORG, ident)
        for ident in ("gitlab.com/a/b", "github.com/a/b/c", "github.com/../x", "evilgithub.com/a/b"):
            self.assertEqual(scope_h1.clasificar(fila_csv(ident))["tipo"], scope_h1.SIN_FORMATO, ident)

    def test_csv_de_twilio(self):
        filas = scope_h1.leer_archivo(CSV_TWILIO)
        repos = [f for f in filas if f["tipo"] == scope_h1.REPO]
        self.assertEqual(sorted(f["repo"] for f in repos if f["paga"]), STYTCH_PAGAN)
        self.assertEqual([f["repo"] for f in repos if not f["paga"]], ["sqx"])
        self.assertEqual(sorted(f["owner"] for f in filas if f["tipo"] == scope_h1.ORG),
                         ["segmentio", "sendgrid", "twilio", "twilio-labs"])

    def test_tabla_de_repos_no_paga_abajo(self):
        filas = panel.repos_para_run({"twilio": scope_h1.leer_archivo(CSV_TWILIO)})
        self.assertEqual(len(filas), 18)
        self.assertEqual((filas[-1]["clave"], filas[-1]["paga"]), ("stytchauth/sqx", "no paga"))
        self.assertTrue(all(f["paga"] == "sí" for f in filas[:-1]))


class RespuestaFalsa(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def repo_api(nombre, **extra):
    return dict({"name": nombre, "language": "Python", "stargazers_count": 3, "pushed_at": "2026-11-30T10:00:00Z",
                 "description": "d", "fork": False, "archived": False, "private": False}, **extra)


class ApiFalsa:
    """Responde como la API de GitHub. `paginas` = {url_base: [página1, página2...]}."""

    def __init__(self, paginas, error=None):
        self.paginas, self.error, self.pedidos = paginas, error, []

    def __call__(self, pedido, timeout=None):
        self.pedidos.append(pedido)
        if self.error:
            raise self.error
        url = pedido.full_url
        for base_url, paginas in self.paginas.items():
            if url.startswith(base_url):
                n = int(url.rsplit("page=", 1)[1])
                return RespuestaFalsa(json.dumps(paginas[n - 1] if n <= len(paginas) else []).encode())
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


class TestApiGitHub(unittest.TestCase):

    def test_pagina_y_saca_forks_y_archivados(self):
        pagina1 = [repo_api(f"r{i:03d}") for i in range(99)] + [repo_api("viejo", archived=True)]
        pagina2 = [repo_api("twilio-python", stargazers_count=2000, pushed_at="2026-12-06T00:00:00Z"),
                   repo_api("un-fork", fork=True)]
        api = ApiFalsa({"https://api.github.com/orgs/twilio/repos": [pagina1, pagina2]})
        repos = github_org.listar_repos("twilio", token="", abrir=api)
        nombres = [r["nombre"] for r in repos]
        self.assertEqual(len(api.pedidos), 2)
        self.assertEqual(len(repos), 100)
        self.assertNotIn("viejo", nombres)
        self.assertNotIn("un-fork", nombres)
        self.assertEqual(repos[0], {"nombre": "twilio-python", "lenguaje": "Python", "estrellas": 2000,
                                    "ultimo_push": "2026-12-06", "descripcion": "d"})   # lo más activo primero
        self.assertNotIn("Authorization", api.pedidos[0].headers)

    def test_usa_github_token_si_hay(self):
        api = ApiFalsa({"https://api.github.com/orgs/twilio/repos": [[repo_api("a")]]})
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "ghp_prueba"}):
            github_org.listar_repos("twilio", abrir=api)
        self.assertEqual(api.pedidos[0].headers["Authorization"], "Bearer ghp_prueba")

    def test_si_no_es_org_prueba_como_usuario(self):
        api = ApiFalsa({"https://api.github.com/users/alguien/repos": [[repo_api("x")]]})
        self.assertEqual([r["nombre"] for r in github_org.listar_repos("alguien", token="", abrir=api)], ["x"])
        with self.assertRaises(github_org.ErrorGitHub):
            github_org.listar_repos("no-existe", token="", abrir=ApiFalsa({}))

    def test_limite_de_pedidos_y_nombres_raros(self):
        error = urllib.error.HTTPError("u", 403, "rate", {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "x"}, None)
        with self.assertRaises(github_org.ErrorGitHub) as ctx:
            github_org.listar_repos("twilio", token="", abrir=ApiFalsa({}, error=error))
        self.assertIn("GITHUB_TOKEN", str(ctx.exception))
        for raro in ("../x", "a/b", "", "a b"):
            with self.assertRaises(github_org.ErrorGitHub):
                github_org.listar_repos(raro, token="", abrir=ApiFalsa({}))


class TestAgregarReposDeOrg(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ruta_base = self.tmp / "prueba.db"
        self.conexion = base.conectar(self.ruta_base)
        filas = scope_h1.leer_archivo(CSV_TWILIO)
        filas.append(scope_h1.clasificar(dict(fila_csv("github.com/twilio/ya-listado"), max_severity="high")))
        base.guardar_programa(self.conexion, "twilio", filas)

    def tearDown(self):
        self.conexion.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_heredan_programa_y_paga_y_no_duplican(self):
        n = base.agregar_repos_de_org(self.conexion, "twilio", "twilio", ["twilio-python", "Ya-Listado", "twilio-python"])
        self.assertEqual(n, 1)
        nueva = next(f for f in base.listar_scope(self.conexion, "twilio") if f["repo"] == "twilio-python")
        self.assertEqual((nueva["tipo"], nueva["owner"], nueva["paga"], nueva["max_severity"]),
                         (scope_h1.REPO_DE_ORG, "twilio", True, "critical"))
        fila = next(r for r in panel.repos_para_run(base.scopes_por_programa(self.conexion))
                    if r["clave"] == "twilio/twilio-python")
        self.assertEqual((fila["programas"], fila["paga"]), ("twilio (de la org twilio)", "sí"))
        with self.assertRaises(ValueError):
            base.agregar_repos_de_org(self.conexion, "twilio", "stytchauth", ["x"])    # no es org del scope
        with self.assertRaises(ValueError):
            base.agregar_repos_de_org(self.conexion, "twilio", "twilio", ["../malo"])

    def test_para_el_alcance_vale_la_org(self):
        # Un repo elegido de la org NO es un asset listado: la IA ve las reglas de la org
        base.guardar_programa(self.conexion, "v", [scope_h1.clasificar(
            dict(fila_csv("github.com/vercel"), instruction="Bugs in the code: out of scope"))])
        base.agregar_repos_de_org(self.conexion, "v", "vercel", ["algo"])
        origenes = [o for _, o, _ in scope_h1.instrucciones_de("vercel__algo", base.scopes_por_programa(self.conexion))]
        self.assertEqual(origenes, [scope_h1.ORG])

    def test_cli_org(self):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            main(["org", "--programa", "twilio", "--base", str(self.ruta_base)])
        self.assertIn("twilio-labs", salida.getvalue())
        api = ApiFalsa({"https://api.github.com/orgs/twilio/repos": [[repo_api("twilio-node"), repo_api("otro")]]})
        original = github_org.listar_repos
        with mock.patch.object(github_org, "listar_repos", lambda org: original(org, token="", abrir=api)):
            salida = io.StringIO()
            with contextlib.redirect_stdout(salida):
                main(["org", "--programa", "twilio", "--org", "twilio", "--base", str(self.ruta_base)])
            self.assertIn("twilio-node", salida.getvalue())
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["org", "--programa", "twilio", "--org", "twilio", "--agregar", "no-esta",
                                       "--base", str(self.ruta_base)]), 1)
                self.assertEqual(main(["org", "--programa", "twilio", "--org", "twilio", "--agregar", "twilio-node",
                                       "--base", str(self.ruta_base)]), 0)
        self.assertIn("twilio-node", [f["repo"] for f in base.listar_scope(self.conexion, "twilio")])


if __name__ == "__main__":
    unittest.main()
