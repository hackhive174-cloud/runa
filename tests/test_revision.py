"""Tests de la Fase 4 — soporte de runa para la revisión IA (skill revisar-hallazgos).

La IA en sí es Claude Code (no se testea acá). Lo que se testea es lo que runa le da:
contexto, marcar con nota/severidad, aplicar un JSON de decisiones, y que nada de eso
se pierda al re-escanear. Base temporal, sin red, sin navegador.
"""

import contextlib
import io
import json
import sqlite3

from runa import base, contexto, hallazgos, reporte
from runa.__main__ import main
from tests.test_hallazgos import CARPETA, cargar_salida
from tests.test_triage import ID_SECRET_KEY, ConBaseTemporal

ID_SQLI_PY = "2535744e5026"   # app.py:19


class TestMarcarConNotaYSeveridad(ConBaseTemporal):

    def fila(self, id_):
        return dict(self.conexion.execute("SELECT * FROM hallazgos WHERE id = ?", (id_,)).fetchone())

    def test_guarda_nota_y_severidad(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado", "REAL. f-string en execute.", "crítica")
        f = self.fila(ID_SQLI_PY)
        self.assertEqual((f["estado"], f["severidad"], f["nota_ia"]),
                         ("confirmado", "crítica", "REAL. f-string en execute."))
        self.assertEqual(f["severidad_semgrep"], "alta")
        self.assertEqual(f["severidad_ajustada"], 1)

    def test_lo_que_no_se_pasa_no_se_toca(self):
        base.marcar(self.conexion, ID_SQLI_PY, nota="solo nota")
        f = self.fila(ID_SQLI_PY)
        self.assertEqual((f["estado"], f["severidad"]), ("nuevo", "alta"))

    def test_nada_que_cambiar_o_severidad_invalida(self):
        with self.assertRaises(base.ErrorMarcar):
            base.marcar(self.conexion, ID_SQLI_PY)
        with self.assertRaises(base.ErrorMarcar):
            base.marcar(self.conexion, ID_SQLI_PY, severidad="gravísima")

    def test_reescanear_respeta_severidad_ajustada_y_nota(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado", "nota IA", "crítica")
        otra = hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@otro")
        base.guardar(self.conexion, otra)
        f = self.fila(ID_SQLI_PY)
        self.assertEqual((f["estado"], f["severidad"], f["nota_ia"]), ("confirmado", "crítica", "nota IA"))

    def test_reescanear_sin_ajuste_sigue_a_semgrep(self):
        # Un hallazgo no ajustado toma la severidad nueva de Semgrep
        self.conexion.execute("UPDATE hallazgos SET severidad = 'baja' WHERE id = ?", (ID_SQLI_PY,))
        base.guardar(self.conexion, self.lista)
        self.assertEqual(self.fila(ID_SQLI_PY)["severidad"], "alta")

    def test_guarda_la_carpeta_del_repo(self):
        self.assertEqual(self.fila(ID_SQLI_PY)["carpeta"], str(CARPETA.resolve()))


class TestMigracion(ConBaseTemporal):

    def test_base_vieja_sin_columnas_nuevas(self):
        # Base creada como en la Fase 1-3 (sin carpeta ni severidad_*)
        vieja = self.carpeta_tmp / "vieja.db"
        con = sqlite3.connect(vieja)
        con.execute("""CREATE TABLE hallazgos (id TEXT PRIMARY KEY, archivo TEXT NOT NULL,
            linea INTEGER NOT NULL, regla TEXT NOT NULL, severidad TEXT NOT NULL,
            categoria TEXT NOT NULL, fragmento TEXT NOT NULL, estado TEXT NOT NULL DEFAULT 'nuevo',
            nota_ia TEXT NOT NULL DEFAULT '', origen_repo TEXT NOT NULL, linea_fin INTEGER,
            mensaje TEXT, reglas TEXT, escaneado_en TEXT)""")
        con.execute("INSERT INTO hallazgos (id, archivo, linea, regla, severidad, categoria, fragmento,"
                    " estado, origen_repo) VALUES ('aaaa11112222', 'a.py', 1, 'r', 'media', 'XSS', '',"
                    " 'falso-positivo', 'repo')")
        con.commit()
        con.close()

        con = base.conectar(vieja)   # migra sola
        fila = dict(con.execute("SELECT * FROM hallazgos").fetchone())
        con.close()
        self.assertEqual(fila["estado"], "falso-positivo")        # no se perdió nada
        self.assertEqual(fila["severidad_semgrep"], "media")
        self.assertEqual(fila["severidad_ajustada"], 0)
        self.assertIn("carpeta", fila)


class TestContexto(ConBaseTemporal):

    def test_trae_codigo_alrededor_y_marca_el_bug(self):
        texto = contexto.armar(base.listar(self.conexion, estados=["nuevo"]), alrededor=5)
        self.assertIn("8 hallazgo(s) para revisar", texto)
        self.assertIn(f"`{ID_SQLI_PY}`", texto)
        self.assertIn('>>   19 |     cursor.execute(f"SELECT', texto)
        self.assertIn("   14 |", texto)                  # 5 líneas arriba de la 19
        self.assertIn(str(CARPETA.resolve() / "app.py"), texto)

    def test_sin_carpeta_usa_el_fragmento_y_avisa(self):
        h = dict(base.listar(self.conexion)[0], carpeta=None)
        texto = contexto.armar([h])
        self.assertIn("**AVISO:** sin ruta del repo", texto)
        self.assertIn(h["fragmento"], texto)

    def test_sin_pendientes(self):
        self.assertIn("No hay hallazgos pendientes", contexto.armar([]))

    def test_hallazgo_a_markdown(self):
        h = next(x for x in base.listar(self.conexion) if x["id"] == ID_SQLI_PY)
        md = contexto.hallazgo_a_markdown(h, alrededor=5)
        self.assertTrue(md.startswith(f"# {h['categoria']} en {h['archivo']}:{h['linea']}"))
        self.assertIn(f"- **id:** `{ID_SQLI_PY}`", md)
        self.assertIn("## Nota IA", md)
        self.assertIn("## Código", md)
        self.assertIn('>>   19 |     cursor.execute(f"SELECT', md)   # el bug marcado, del archivo real

    def test_hallazgo_a_markdown_sin_nota_ni_carpeta(self):
        h = dict(base.listar(self.conexion)[0], nota_ia="", carpeta=None)
        md = contexto.hallazgo_a_markdown(h)
        self.assertIn("(sin nota todavía)", md)
        self.assertIn("**AVISO:** sin ruta del repo", md)


class TestComandosRevision(ConBaseTemporal):

    def correr(self, *argumentos):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
            codigo = main(list(argumentos) + ["--base", str(self.ruta_base)])
        return codigo, salida.getvalue()

    def escribir_json(self, datos, nombre="rev.json"):
        ruta = self.carpeta_tmp / nombre
        ruta.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        return str(ruta)

    def test_contexto_solo_nuevos(self):
        base.marcar(self.conexion, ID_SECRET_KEY, "falso-positivo")
        codigo, texto = self.correr("contexto")
        self.assertEqual(codigo, 0)
        self.assertIn("7 hallazgo(s) para revisar", texto)
        self.assertNotIn(ID_SECRET_KEY, texto)

    def test_contexto_un_solo_id(self):
        codigo, texto = self.correr("contexto", "--id", "2535")
        self.assertIn("1 hallazgo(s) para revisar", texto)

    def test_aplicar_revision_completa(self):
        ruta = self.escribir_json([
            {"id": ID_SQLI_PY, "estado": "confirmado", "severidad": "crítica",
             "nota": "REAL. Comillas \"dobles\", <script> y & no rompen nada."},
            {"id": ID_SECRET_KEY[:6], "estado": "falso-positivo", "nota": "FALSO POSITIVO."},
        ])
        codigo, texto = self.correr("aplicar", ruta)
        self.assertEqual(codigo, 0)
        self.assertIn("2 aplicada(s), 0 con error", texto)
        fila = [f for f in base.listar(self.conexion) if f["id"] == ID_SQLI_PY][0]
        self.assertEqual(fila["nota_ia"], "REAL. Comillas \"dobles\", <script> y & no rompen nada.")
        self.assertEqual(fila["severidad"], "crítica")

    def test_aplicar_con_errores_sigue_con_las_demas(self):
        ruta = self.escribir_json([
            {"id": "ffffffff", "estado": "confirmado"},           # no existe
            {"id": ID_SQLI_PY, "estado": "quizas"},                # estado inválido
            {"estado": "confirmado"},                              # sin id
            {"id": ID_SECRET_KEY, "estado": "confirmado", "nota": "ok"},
        ])
        codigo, texto = self.correr("aplicar", ruta)
        self.assertEqual(codigo, 1)
        self.assertIn("1 aplicada(s), 3 con error", texto)
        self.assertEqual(self.estado_de(ID_SECRET_KEY), "confirmado")
        self.assertEqual(self.estado_de(ID_SQLI_PY), "nuevo")

    def test_aplicar_json_roto(self):
        ruta = self.carpeta_tmp / "roto.json"
        ruta.write_text("[{ esto no es json", encoding="utf-8")
        codigo, _ = self.correr("aplicar", str(ruta))
        self.assertEqual(codigo, 2)

    def test_marcar_con_nota_y_severidad_por_consola(self):
        codigo, texto = self.correr("marcar", "2535", "--estado", "confirmado",
                                    "--severidad", "crítica", "--nota", "REAL")
        self.assertEqual(codigo, 0)
        self.assertIn("nuevo -> confirmado, alta -> crítica, nota guardada", texto)


class TestReporteConRevision(ConBaseTemporal):

    def test_muestra_nota_y_ajuste(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado", "REAL <b>", "crítica")
        html = reporte.generar_html(base.listar(self.conexion))
        self.assertIn("severidad ajustada (Semgrep: alta)", html)
        self.assertIn("Nota IA:</b> REAL &lt;b&gt;", html)
        self.assertIn('href="#sev-crítica"', html)   # la caja de crítica es link a su sección


if __name__ == "__main__":
    import unittest
    unittest.main()
