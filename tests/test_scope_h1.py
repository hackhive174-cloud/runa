"""Tests de la Fase 6b — CSV de scope de HackerOne (runa/scope_h1.py) y su guardado en runa.db.

Usa el CSV real de ejemplo (ejemplos/scopes_vercel.csv) y CSV chiquitos armados acá.
Sin red.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from runa import base, scope_h1
from runa.config import RAIZ

CSV_VERCEL = RAIZ / "ejemplos" / "scopes_vercel.csv"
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


class TestReglas(unittest.TestCase):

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
