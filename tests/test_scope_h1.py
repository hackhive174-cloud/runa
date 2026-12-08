"""Tests de la Fase 6b — CSV de scope de HackerOne (runa/scope_h1.py) y su guardado en runa.db.

Usa los CSV reales de ejemplo (ejemplos/scopes_vercel.csv, ejemplos/scopes_netflix.csv) y
CSV chiquitos armados acá.
Sin red.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from runa import base, scope_h1
from runa.config import RAIZ

CSV_VERCEL = RAIZ / "ejemplos" / "scopes_vercel.csv"
CSV_NETFLIX = RAIZ / "ejemplos" / "scopes_netflix.csv"
CSV_TWILIO = RAIZ / "ejemplos" / "scopes_twilio.csv"
CABECERA = "identifier,asset_type,instruction,eligible_for_bounty,eligible_for_submission,max_severity\n"


def csv_de(*filas):
    return CABECERA + "".join(f + "\n" for f in filas)


class TestCSVReal(unittest.TestCase):
    """El export real de HackerOne de Vercel."""

    def setUp(self):
        self.filas = scope_h1.leer_archivo(CSV_VERCEL)
        self.por_id = {f["identifier"]: f for f in self.filas}

    def test_cuenta_por_tipo(self):
        self.assertEqual(len(self.filas), 27)
        self.assertEqual(scope_h1.resumen(self.filas), {"repo": 18, "org": 1, "no-runa": 8})

    def test_org_sola_no_es_repo_y_guarda_su_instruction(self):
        org = self.por_id["https://github.com/vercel"]
        self.assertEqual((org["tipo"], org["owner"], org["repo"]), (scope_h1.ORG, "vercel", ""))
        # instruction con saltos de línea adentro de las comillas: el módulo csv la lee entera
        self.assertIn("vulnerable GitHub Action", org["instruction"])
        self.assertIn("Out of scope:\n- Vulnerable/outdated dependencies", org["instruction"])

    def test_repos_y_instruction_de_better_auth(self):
        ms = self.por_id["https://github.com/vercel/ms"]
        self.assertEqual((ms["tipo"], ms["owner"], ms["repo"], ms["paga"]), (scope_h1.REPO, "vercel", "ms", True))
        self.assertEqual(self.por_id["https://github.com/vercel/next.js"]["repo"], "next.js")
        ba = self.por_id["https://github.com/better-auth/better-auth"]
        self.assertIn("out of scope for example code", ba["instruction"])

    def test_url_wildcard_other_no_son_para_runa(self):
        for ident in ("vercel.com", "*.vercel.live", "Vercel sandbox"):
            self.assertEqual(self.por_id[ident]["tipo"], scope_h1.NO_RUNA, ident)
        self.assertFalse(self.por_id["*.vercel.app"]["paga"])   # eligible false/false

    def test_nombre_del_programa(self):
        self.assertEqual(scope_h1.programa_de_archivo("scopes_for_vercel_at_2026-12-07_11_02_37_UTC.csv"), "vercel")
        self.assertEqual(scope_h1.programa_de_archivo("scopes_for_agoda-public_at_2026-10-26_17_20_29_UTC.csv"),
                         "agoda-public")
        self.assertEqual(scope_h1.programa_de_archivo("Mi Scope.csv"), "mi-scope")
        self.assertEqual(scope_h1.programa_de_archivo("../../x.csv"), "x")


class TestCSVNetflix(unittest.TestCase):
    """Netflix pone los repos como OTHER (Zuul, Spectator) y la URL en instruction (Atlas)."""

    def setUp(self):
        self.filas = scope_h1.leer_archivo(CSV_NETFLIX)
        self.repos = {f["repo"]: f for f in self.filas if f["tipo"] == scope_h1.REPO}

    def test_seis_repos_tres_pagan(self):
        self.assertEqual(sorted(self.repos), ["atlas", "consoleme", "dispatch", "spectator", "weep", "zuul"])
        self.assertEqual(scope_h1.resumen(self.filas), {"repo": 6, "no-runa": 33, "no paga": 3})

    def test_atlas_zuul_spectator_clonables_y_pagan(self):
        atlas = self.repos["atlas"]
        self.assertEqual((atlas["asset_type"], atlas["identifier"]), ("SOURCE_CODE", "Open Source - Atlas"))
        self.assertEqual(self.repos["zuul"]["asset_type"], "OTHER")
        self.assertEqual(self.repos["spectator"]["asset_type"], "OTHER")
        for nombre in ("atlas", "zuul", "spectator"):
            f = self.repos[nombre]
            self.assertEqual((f["owner"], f["paga"], f["url_origen"]), ("netflix", True, scope_h1.EN_INSTRUCTION))

    def test_consoleme_weep_dispatch_no_pagan(self):
        for nombre in ("consoleme", "weep", "dispatch"):
            self.assertFalse(self.repos[nombre]["paga"], nombre)

    def test_run_los_ofrece_con_los_que_pagan_primero(self):
        repos = scope_h1.unir_repos({"netflix": self.filas})
        self.assertEqual({r["clave"]: r["paga"] for r in repos}, {
            "netflix/atlas": True, "netflix/zuul": True, "netflix/spectator": True,
            "netflix/consoleme": False, "netflix/weep": False, "netflix/dispatch": False})
        self.assertEqual(repos[0]["url_origen"], [scope_h1.EN_INSTRUCTION])
        self.assertIn("github.com/Netflix/atlas", repos[0]["instrucciones"]["netflix"])

    def test_other_sin_repo_sigue_sin_ser_para_runa(self):
        por_id = {f["identifier"]: f for f in self.filas}
        for ident in ("Corporate Assets", "Microsites", "Secondary Assets", "www.netflix.com"):
            self.assertEqual(por_id[ident]["tipo"], scope_h1.NO_RUNA, ident)
            self.assertEqual(por_id[ident]["url_origen"], "")

    def test_la_web_muestra_de_donde_salio_la_url(self):
        from runa import panel
        tabla = {f["identifier"]: f for f in panel.filas_scope_tabla(self.filas)}
        self.assertEqual(tabla["Open Source - Zuul"]["url_origen"], "instruction")
        self.assertEqual(tabla["Open Source - Zuul"]["tipo"], "repo")
        self.assertEqual(tabla["Open Source - Weep"]["paga"], "no paga")
        self.assertEqual(tabla["Microsites"]["url_origen"], "")
        repos = {r["clave"]: r for r in panel.repos_para_run({"netflix": self.filas}, self.tmp_repos())}
        self.assertEqual(repos["netflix/atlas"]["url_origen"], "instruction")
        self.assertEqual(repos["netflix/dispatch"]["paga"], "no paga")
        vercel = panel.filas_scope_tabla(scope_h1.leer_archivo(CSV_VERCEL))
        self.assertEqual(next(f for f in vercel if f["identifier"] == "https://github.com/vercel/ms")["url_origen"],
                         "identifier")

    def tmp_repos(self):
        carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, carpeta, True)
        return carpeta

    def test_vercel_y_twilio_no_cambian(self):
        """Sus URLs están en identifier y sus "out of scope" son listas de exclusiones, no la fila entera."""
        vercel = scope_h1.leer_archivo(CSV_VERCEL)
        self.assertEqual(scope_h1.resumen(vercel), {"repo": 18, "org": 1, "no-runa": 8})
        self.assertTrue(all(f["url_origen"] == scope_h1.EN_IDENTIFIER for f in vercel if f["tipo"] != scope_h1.NO_RUNA))
        org = next(f for f in vercel if f["tipo"] == scope_h1.ORG)
        self.assertTrue(org["paga"])     # "Out of scope:\n- ..." es el título de una lista
        twilio = scope_h1.leer_archivo(CSV_TWILIO)
        self.assertEqual([f["repo"] for f in twilio if f["tipo"] == scope_h1.REPO and not f["paga"]], ["sqx"])


class TestReglas(unittest.TestCase):

    def test_url_en_instruction(self):
        filas = scope_h1.leer_csv(csv_de(
            'Lib,OTHER,"Repo: https://github.com/Acme/Lib.git/tree/main.",true,true,',
            'Lib2,OTHER,"ver github.com/acme/lib2.",true,true,',
            'Org,OTHER,"https://github.com/acme",true,true,',                 # OTHER: una org sola no cuenta
            'Otro,OTHER,"https://notgithub.com/a/b",true,true,',
            'Codigo,SOURCE_CODE,"https://github.com/acme/codigo",true,true,',
            'Sitio,URL,"https://github.com/acme/sitio",true,true,',           # URL nunca es repo
            'https://github.com/acme/uno,SOURCE_CODE,"y https://github.com/acme/otro",true,true,'))
        self.assertEqual([(f["tipo"], f["owner"], f["repo"], f["url_origen"]) for f in filas], [
            (scope_h1.REPO, "acme", "lib", "instruction"),
            (scope_h1.REPO, "acme", "lib2", "instruction"),
            (scope_h1.NO_RUNA, "", "", ""),
            (scope_h1.NO_RUNA, "", "", ""),
            (scope_h1.REPO, "acme", "codigo", "instruction"),
            (scope_h1.NO_RUNA, "", "", ""),
            (scope_h1.REPO, "acme", "uno", "identifier"),                      # identifier manda
        ])

    def test_out_of_scope_en_instruction_no_paga(self):
        filas = scope_h1.leer_csv(csv_de(
            'A,OTHER,"https://github.com/a/a\n\n**As of Feb 2026: out of scope**",true,true,',
            'B,OTHER,"https://github.com/a/b\n## Out-of-Scope.",true,true,',
            'C,OTHER,"https://github.com/a/c\nOut of scope:\n- docs",true,true,',
            'D,OTHER,"https://github.com/a/d - examples are out of scope",true,true,'))
        self.assertEqual([f["paga"] for f in filas], [False, False, True, True])

    def test_paga_solo_con_los_dos_true(self):
        filas = scope_h1.leer_csv(csv_de(
            "https://github.com/a/uno,SOURCE_CODE,,true,true,critical",
            "https://github.com/a/dos,SOURCE_CODE,,true,false,critical",
            "https://github.com/a/tres,SOURCE_CODE,,false,true,critical",
            "https://github.com/a/cuatro,SOURCE_CODE,,TRUE,True,critical"))
        self.assertEqual([f["paga"] for f in filas], [True, False, False, True])
        self.assertEqual(scope_h1.resumen(filas)["no paga"], 2)

    def test_formatos_de_url(self):
        filas = scope_h1.leer_csv(csv_de(
            "https://github.com/Acme/Repo.git,SOURCE_CODE,,true,true,",
            "https://github.com/acme/repo2/,SOURCE_CODE,,true,true,",
            "https://gitlab.com/acme/repo,SOURCE_CODE,,true,true,",
            "https://github.com/acme/..,SOURCE_CODE,,true,true,",
            "https://github.com/acme/repo/tree/main/sub,SOURCE_CODE,,true,true,"))
        self.assertEqual([(f["tipo"], f["owner"], f["repo"]) for f in filas], [
            (scope_h1.REPO, "acme", "repo"),           # .git y mayúsculas
            (scope_h1.REPO, "acme", "repo2"),          # barra final
            (scope_h1.SIN_FORMATO, "", ""),            # no es GitHub
            (scope_h1.SIN_FORMATO, "", ""),            # '..' nunca es un repo (sería una ruta)
            (scope_h1.SIN_FORMATO, "", ""),            # subcarpeta: no se adivina
        ])

    def test_bom_de_excel_y_filas_vacias(self):
        filas = scope_h1.leer_csv("﻿" + csv_de("https://github.com/a/b,SOURCE_CODE,,true,true,", ",,,,,"))
        self.assertEqual(len(filas), 1)

    def test_no_es_un_csv_de_hackerone(self):
        with self.assertRaises(scope_h1.ErrorCSV):
            scope_h1.leer_csv("nombre,edad\nana,3\n")

    def test_unir_varios_csv_sin_duplicar(self):
        uno = scope_h1.leer_csv(csv_de(
            "https://github.com/acme/core,SOURCE_CODE,solo core,false,false,",
            "https://github.com/acme/solo-uno,SOURCE_CODE,,true,true,"))
        dos = scope_h1.leer_csv(csv_de(
            "https://github.com/ACME/core.git,SOURCE_CODE,,true,true,",
            "https://github.com/acme,SOURCE_CODE,org entera,true,true,"))
        repos = scope_h1.unir_repos({"prog-uno": uno, "prog-dos": dos})
        self.assertEqual([r["clave"] for r in repos], ["acme/core", "acme/solo-uno"])
        core = repos[0]
        self.assertEqual(core["programas"], ["prog-uno", "prog-dos"])
        self.assertTrue(core["paga"])                       # paga en alguno
        self.assertEqual(core["instrucciones"], {"prog-uno": "solo core"})


class TestGuardarEnBase(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conexion = base.conectar(self.tmp / "prueba.db")

    def tearDown(self):
        self.conexion.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_guardar_listar_reimportar_y_borrar(self):
        filas = scope_h1.leer_archivo(CSV_VERCEL)
        base.guardar_programa(self.conexion, "vercel", filas, "scopes_vercel.csv")
        self.assertEqual([p["nombre"] for p in base.listar_programas(self.conexion)], ["vercel"])
        guardadas = base.listar_scope(self.conexion, "vercel")
        self.assertEqual(len(guardadas), 27)
        ba = next(f for f in guardadas if f["repo"] == "better-auth")
        self.assertIn("core library", ba["instruction"])
        self.assertIs(ba["paga"], True)

        # Re-importar reemplaza el scope (el CSV nuevo manda)
        base.guardar_programa(self.conexion, "vercel", filas[:3], "otro.csv")
        self.assertEqual(len(base.listar_scope(self.conexion, "vercel")), 3)
        self.assertEqual(base.listar_programas(self.conexion)[0]["archivo"], "otro.csv")

        base.borrar_programa(self.conexion, "vercel")
        self.assertEqual(base.listar_programas(self.conexion), [])
        self.assertEqual(base.listar_scope(self.conexion), [])

    def test_scopes_por_programa_y_union(self):
        base.guardar_programa(self.conexion, "vercel", scope_h1.leer_archivo(CSV_VERCEL))
        scopes = base.scopes_por_programa(self.conexion)
        repos = scope_h1.unir_repos(scopes)
        self.assertEqual(len(repos), 18)
        self.assertIn("vercel/ms", [r["clave"] for r in repos])

    def test_guarda_url_origen(self):
        base.guardar_programa(self.conexion, "netflix", scope_h1.leer_archivo(CSV_NETFLIX))
        atlas = next(f for f in base.listar_scope(self.conexion, "netflix") if f["repo"] == "atlas")
        self.assertEqual(atlas["url_origen"], scope_h1.EN_INSTRUCTION)

    def test_base_vieja_sin_url_origen_se_migra(self):
        """Una base de antes no tiene la columna: se agrega y lo viejo queda como 'identifier'."""
        self.conexion.close()
        ruta = self.tmp / "vieja.db"
        import sqlite3
        vieja = sqlite3.connect(ruta)
        vieja.executescript(
            "CREATE TABLE programas (nombre TEXT PRIMARY KEY, archivo TEXT, importado_en TEXT);"
            "CREATE TABLE scope (programa TEXT NOT NULL, identifier TEXT NOT NULL, asset_type TEXT NOT NULL,"
            " tipo TEXT NOT NULL, owner TEXT NOT NULL DEFAULT '', repo TEXT NOT NULL DEFAULT '',"
            " paga INTEGER NOT NULL, instruction TEXT NOT NULL DEFAULT '', max_severity TEXT NOT NULL DEFAULT '',"
            " PRIMARY KEY (programa, identifier));"
            "INSERT INTO programas VALUES ('v', '', '');"
            "INSERT INTO scope VALUES ('v', 'https://github.com/v/ms', 'SOURCE_CODE', 'repo', 'v', 'ms', 1, '', '');"
            "INSERT INTO scope VALUES ('v', 'https://github.com/v/x', 'SOURCE_CODE', 'repo-de-org', 'v', 'x', 1, '', '');"
            "INSERT INTO scope VALUES ('v', 'v.com', 'URL', 'no-runa', '', '', 1, '', '');")
        vieja.commit()
        vieja.close()
        self.conexion = base.conectar(ruta)
        origen = {f["identifier"]: f["url_origen"] for f in base.listar_scope(self.conexion)}
        self.assertEqual(origen, {"https://github.com/v/ms": "identifier", "https://github.com/v/x": "org",
                                  "v.com": ""})
