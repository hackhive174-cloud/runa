"""Tests de la Fase 6a — la web con un usuario SIMULADO de NiceGUI (sin navegador, sin red).

Usa `nicegui.testing.user_simulation`: arma la página en memoria y deja "clickear".
Base y assistant temporales (nunca datos/runa.db).
"""

import os
from pathlib import Path
from unittest import mock
import unittest

try:
    from nicegui import ui
    from nicegui.testing import user_simulation
except ImportError:   # sin NiceGUI instalado, estos tests se saltean
    ui = None

from runa import base
from tests.test_exportar import PROGRAMA, ConAssistantTemporal
from tests.test_revision import ID_SQLI_PY


@unittest.skipIf(ui is None, "NiceGUI no está instalado (pip install -r requirements.txt)")
class TestWeb(ConAssistantTemporal, unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        super().setUp()
        from runa import web
        self.web = web
        self.anteriores = (web._RUTA_BASE, web._CARPETA_ASSISTANT)
        web._RUTA_BASE, web._CARPETA_ASSISTANT = self.ruta_base, self.assistant
        # NiceGUI solo resetea bien su estado entre simulaciones si cree que corre bajo pytest
        # La tuerca guarda el motor de IA en un archivo: en los tests, uno temporal (nunca datos/ real)
        from runa import preferencias
        self.ruta_pref_anterior = preferencias.RUTA
        preferencias.RUTA = self.carpeta_tmp / "preferencias.json"
        self.tenia_pytest = "PYTEST_CURRENT_TEST" in os.environ
        os.environ.setdefault("PYTEST_CURRENT_TEST", "runa-unittest")

    def tearDown(self):
        from runa import preferencias
        preferencias.RUTA = self.ruta_pref_anterior
        self.web._RUTA_BASE, self.web._CARPETA_ASSISTANT = self.anteriores
        if not self.tenia_pytest:
            os.environ.pop("PYTEST_CURRENT_TEST", None)
        super().tearDown()

    def fila(self, id_):
        conexion = base.conectar(self.ruta_base)
        try:
            return dict(conexion.execute("SELECT * FROM hallazgos WHERE id = ?", (id_,)).fetchone())
        finally:
            conexion.close()

    async def test_lista_detalle_y_marcar(self):
        # Una nota con HTML: tiene que verse como TEXTO, no interpretarse
        base.marcar(self.conexion, ID_SQLI_PY, nota="<b>REAL</b> <script>alert(1)</script>")
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            await user.should_see("8 hallazgo(s) · nuevo: 8")
            tabla = user.find(marker="tabla").elements.pop()
            self.assertEqual(len(tabla.rows), 8)

            # Click en una fila -> detalle con nota IA y código
            user.find(marker="tabla").trigger("rowClick", [None, {"id": ID_SQLI_PY}])
            await user.should_see("<b>REAL</b> <script>alert(1)</script>")
            await user.should_see("cursor.execute", kind=ui.label)
            # El botón para copiar el hallazgo como .md está en el detalle
            self.assertEqual(len(user.find(marker="copiar-md").elements), 1)

            # Marcar desde la web -> queda en la MISMA base que usa la consola
            user.find(marker="marcar-estado").elements.pop().value = "confirmado"
            user.find(marker="marcar-severidad").elements.pop().value = "crítica"
            user.find(marker="marcar-nota").elements.pop().value = "REAL. desde la web"
            user.find("Guardar").click()
            await user.should_see("Guardado en runa.db")

        f = self.fila(ID_SQLI_PY)
        self.assertEqual((f["estado"], f["severidad"], f["nota_ia"], f["severidad_ajustada"]),
                         ("confirmado", "crítica", "REAL. desde la web", 1))

    async def test_modo_oscuro(self):
        from nicegui import app
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            user.find(marker="configuracion").click()            # está adentro de la tuerca
            switch = user.find(marker="modo-oscuro").elements.pop()
            self.assertFalse(switch.value)
            switch.value = True
            self.assertTrue(app.storage.general["modo_oscuro"])
            switch.value = False
            self.assertFalse(app.storage.general["modo_oscuro"])

    async def test_tuerca_motor_ia_se_guarda(self):
        from runa import ia, preferencias
        with mock.patch.object(ia, "disponible", return_value=(True, "")):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_see("IA: modelo local")            # por defecto: local
                user.find(marker="configuracion").click()
                radio = user.find(marker="motor-ia").elements.pop()
                self.assertEqual(radio.value, "local")
                radio.value = "claude"
                await user.should_see("Motor de IA: Claude")
                self.assertEqual(preferencias.motor_ia(), "claude")
                self.assertEqual(ia.motor(), "claude")
            # Se recuerda: otra visita arranca con Claude
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_see("IA: Claude")
                user.find(marker="configuracion").click()
                self.assertEqual(user.find(marker="motor-ia").elements.pop().value, "claude")

    async def test_filtro_bandeja(self):
        # Un hallazgo con confianza LOW: por defecto (bandeja principal) no se ve, pero se avisa
        self.conexion.execute("UPDATE hallazgos SET confianza = 'LOW' WHERE id = ?", (ID_SQLI_PY,))
        self.conexion.commit()
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            await user.should_see("7 hallazgo(s) · nuevo: 7 · +1 en la otra bandeja")
            user.find(marker="filtro-bandeja").elements.pop().value = "secundaria"
            await user.should_see("1 hallazgo(s)")
            tabla = user.find(marker="tabla").elements.pop()
            self.assertEqual([r["id"] for r in tabla.rows], [ID_SQLI_PY])
            self.assertEqual(tabla.rows[0]["bandeja"], "secundaria")
            user.find(marker="tabla").trigger("rowClick", [None, {"id": ID_SQLI_PY}])
            await user.should_see("bandeja secundaria: confianza baja (LOW)")
            user.find(marker="filtro-bandeja").elements.pop().value = "todas"
            await user.should_see("8 hallazgo(s)")

    async def test_marcar_no_paga_y_ocultar(self):
        # Marcar no-paga desde el panel "Marcar" de la web
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            user.find(marker="tabla").trigger("rowClick", [None, {"id": ID_SQLI_PY}])
            await user.should_see("cursor.execute", kind=ui.label)
            user.find(marker="marcar-estado").elements.pop().value = "no-paga"
            user.find(marker="marcar-nota").elements.pop().value = "REAL-NO-PAGA. hardening"
            user.find("Guardar").click()
            await user.should_see("Guardado en runa.db")
            await user.should_see("8 hallazgo(s) · no-paga: 1 · nuevo: 7")   # contado aparte

            # "Ocultar FP y no-paga" (igual que --ocultar-fp del reporte)
            user.find(marker="ocultar-fp").elements.pop().value = True
            await user.should_see("7 hallazgo(s) · nuevo: 7")
            tabla = user.find(marker="tabla").elements.pop()
            self.assertNotIn(ID_SQLI_PY, [r["id"] for r in tabla.rows])
            user.find(marker="ocultar-fp").elements.pop().value = False
            await user.should_see("8 hallazgo(s) · no-paga: 1 · nuevo: 7")

        f = self.fila(ID_SQLI_PY)
        self.assertEqual((f["estado"], f["nota_ia"]), ("no-paga", "REAL-NO-PAGA. hardening"))

    async def test_limpiar_borra_solo_lo_filtrado(self):
        base.marcar(self.conexion, ID_SQLI_PY, "falso-positivo")
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            await user.should_see("8 hallazgo(s)")
            user.find(marker="filtro").elements.pop().value = []      # por las dudas: sin filtro de severidad
            estado = next(e for e in user.find(marker="filtro").elements if e.props.get("label") == "Estado")
            estado.value = ["falso-positivo"]
            await user.should_see("1 hallazgo(s)")
            user.find(marker="limpiar").click()
            await user.should_see("¿Borrar 1 hallazgo(s) de runa.db?")
            await user.should_see("Filtro: Estado: falso-positivo")
            user.find(marker="limpiar-confirmar").click()
            await user.should_see("Borrados 1 hallazgo(s) de runa.db.")
        conexion = base.conectar(self.ruta_base)
        try:
            ids = [h["id"] for h in base.listar(conexion)]
        finally:
            conexion.close()
        self.assertEqual(len(ids), 7)
        self.assertNotIn(ID_SQLI_PY, ids)

    async def test_mis_reportes_lista_lo_exportado(self):
        from runa import exportar
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        exportar.exportar(self.conexion, PROGRAMA, carpeta_assistant=self.assistant)
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            await user.should_see(f"{PROGRAMA} / runa-{ID_SQLI_PY}")
            await user.should_see("sin report.md")

    async def test_scope_subir_csv_guardar_y_run(self):
        from nicegui.elements.upload_files import SmallFileUpload
        from runa import corrida, trabajos
        from tests.test_scope_h1 import CSV_VERCEL

        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            await user.should_see("Todavía no hay programas")

            # Subir el CSV real: aparece pendiente con el programa sacado del nombre
            subir = user.find(marker="subir-csv").elements.pop()
            nombre = "scopes_for_vercel_at_2026-12-07_11_02_37_UTC.csv"
            await subir.handle_uploads([SmallFileUpload(nombre, "text/csv", CSV_VERCEL.read_bytes())])
            await user.should_see(marker="programa-nombre")    # el handler de subida es asíncrono
            campo = user.find(marker="programa-nombre").elements.pop()
            self.assertEqual(campo.value, "vercel")
            campo.value = "vercel-bbp"                          # editable
            user.find(marker="guardar-scope").click()
            await user.should_see("1 programa(s) guardado(s) en runa.db")
            await user.should_see("Organizaciones (no se clonan enteras: «Ver repos» para elegir cuáles escanear)")

            # Repos: los 18 del CSV, sin duplicar y NINGUNO tildado
            tabla = user.find(marker="tabla-repos").elements.pop()
            self.assertEqual(len(tabla.rows), 18)
            self.assertEqual(tabla.selected, [])
            ba = next(r for r in tabla.rows if r["clave"] == "better-auth/better-auth")
            self.assertIn("core library", ba["instruction"])

            # Run sin tildar: avisa y no lanza nada
            user.find(marker="run").click()
            await user.should_see("Tildá al menos un repo.")

            # Run con uno tildado (corrida falsa: sin red ni git)
            llamadas = []
            def falso(ctx, repos, ruta_base, revisar=False):
                llamadas.append((repos, ruta_base, revisar))
                ctx.log("corrida falsa")
            tabla.selected = [r for r in tabla.rows if r["clave"] == "vercel/ms"]
            with mock.patch.object(corrida, "correr", falso):
                user.find(marker="run").click()
                trabajos.GESTOR.actual.esperar(10)
            self.assertEqual(llamadas, [([("vercel", "ms")], self.ruta_base, False)])
            self.assertEqual(trabajos.GESTOR.actual.estado, trabajos.TERMINADO)

            # Más de 3 tildados: pide confirmación; con "Revisar con IA después de cada repo"
            llamadas.clear()
            tabla.selected = tabla.rows[:4]
            user.find(marker="run-revisar").elements.pop().value = True
            with mock.patch.object(corrida, "correr", falso):
                user.find(marker="run").click()
                await user.should_see("¿Correr 4 repos de una vez?")
                self.assertEqual(llamadas, [])                     # todavía no lanzó nada
                user.find(marker="run-igual").click()
                await user.should_see("Run: 4 repo(s) + IA arrancó", retries=20)
                trabajos.GESTOR.actual.esperar(10)
            self.assertEqual(len(llamadas[0][0]), 4)
            self.assertTrue(llamadas[0][2])

        conexion = base.conectar(self.ruta_base)
        try:
            self.assertEqual([p["nombre"] for p in base.listar_programas(conexion)], ["vercel-bbp"])
        finally:
            conexion.close()

    async def test_batch_run_cola_retomar_y_cancelar(self):
        import tempfile
        from runa import batch, corrida, scope_h1, trabajos
        from tests.test_scope_h1 import CSV_VERCEL
        base.guardar_programa(self.conexion, "vercel", scope_h1.leer_csv(CSV_VERCEL.read_text(encoding="utf-8-sig")),
                              "scopes_for_vercel.csv")
        llamadas = []

        def falso(ctx, ruta_base, **kw):
            llamadas.append(kw)
            ctx.log("batch falso")

        # repos/ vacío (no el de verdad): así "Todos los pendientes" no depende de lo que tengas clonado
        with tempfile.TemporaryDirectory() as repos_tmp, \
                mock.patch.object(corrida, "CARPETA_REPOS", Path(repos_tmp)), \
                mock.patch.object(batch, "correr", falso):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_see("Batch Run: todavía no hay cola.")
                user.find(marker="batch-run").click()
                await user.should_see("Tildá al menos un repo (o usá «Todos los pendientes»).")

                tabla = user.find(marker="tabla-repos").elements.pop()
                tabla.selected = [r for r in tabla.rows if r["clave"] in ("vercel/ms", "vercel/swr")]
                user.find(marker="batch-tanda").elements.pop().value = 2
                user.find(marker="batch-run").click()
                await user.should_see("Batch Run arrancó", retries=20)
                trabajos.GESTOR.actual.esperar(10)
                self.assertEqual((llamadas[0]["tamano_tanda"], llamadas[0]["umbral_mb"]), (2, 150))
                self.assertFalse(llamadas[0]["borrar_sin_confirmados"])
                cola = {f["clave"]: f["estado"] for f in batch.leer_cola(self.conexion)}
                self.assertEqual(cola, {"vercel/ms": "pendiente", "vercel/swr": "pendiente"})
                await user.should_see("Parado: 2 repo(s) sin terminar → Retomar.", retries=20)

                # Retomar: sigue con la misma cola (no la rearma)
                user.find(marker="batch-retomar").click()
                await user.should_see("Batch Run arrancó", retries=20)
                trabajos.GESTOR.actual.esperar(10)
                self.assertEqual(len(llamadas), 2)

                # "Todos los pendientes" con una cola sin terminar: pregunta antes de reemplazarla
                user.find(marker="batch-todos").click()
                await user.should_see("Hay una cola sin terminar (2 repo(s)).")
                user.find(marker="batch-reemplazar").click()
                await user.should_see("Batch Run arrancó", retries=20)
                trabajos.GESTOR.actual.esperar(10)
                cola = batch.leer_cola(self.conexion)
                self.assertEqual(len(cola), 18)                 # los 18 repos del CSV pagan y no están clonados
                self.assertEqual({f["estado"] for f in cola}, {"pendiente"})

                # Cancelar con el batch parado: lo que falta queda salteado
                user.find(marker="batch-cancelar").click()
                await user.should_see("Cola cancelada: 18 repo(s) quedan salteados.")
                self.assertEqual({f["estado"] for f in batch.leer_cola(self.conexion)}, {"salteado"})

    async def test_confirmado_en_verde(self):
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            user.find(marker="tabla").trigger("rowClick", [None, {"id": ID_SQLI_PY}])
            await user.should_see("🟢 confirmado")
        self.assertEqual(self.web.COLORES_ESTADO["confirmado"], "green-7")

    async def test_twilio_orgs_y_no_paga(self):
        from runa import corrida, github_org, scope_h1
        from tests.test_github_org import CSV_TWILIO
        base.guardar_programa(self.conexion, "twilio", scope_h1.leer_archivo(CSV_TWILIO))
        repos_api = [{"nombre": "twilio-python", "lenguaje": "Python", "estrellas": 1900,
                      "ultimo_push": "2026-12-06", "descripcion": "SDK"},
                     {"nombre": "twilio-node", "lenguaje": "TypeScript", "estrellas": 1400,
                      "ultimo_push": "2026-12-05", "descripcion": "SDK"}]
        with mock.patch.object(github_org, "listar_repos", lambda org: repos_api):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_see("organización github.com/twilio-labs (twilio, paga)")
                tabla = user.find(marker="tabla-repos").elements.pop()
                self.assertEqual(len(tabla.rows), 18)                    # 17 de stytchauth que pagan + sqx
                self.assertEqual((tabla.rows[-1]["clave"], tabla.rows[-1]["paga"]), ("stytchauth/sqx", "no paga"))
                self.assertEqual(tabla.selected, [])

                # Ver repos de la org twilio -> elegir uno -> aparece en Repos para escanear
                self.assertEqual(len(user.find(marker="ver-repos-org").elements), 4)
                user.find(marker="ver-repos-twilio").click()
                await user.should_see("Repos públicos de twilio (2, sin forks ni archivados)")
                tabla_org = user.find(marker="tabla-org").elements.pop()
                tabla_org.selected = [r for r in tabla_org.rows if r["nombre"] == "twilio-python"]
                user.find(marker="agregar-repos-org").click()
                await user.should_see("1 repo(s) de twilio agregados a Repos para escanear.")
                tabla = user.find(marker="tabla-repos").elements.pop()
                fila = next(r for r in tabla.rows if r["clave"] == "twilio/twilio-python")
                self.assertEqual((fila["programas"], fila["paga"]), ("twilio (de la org twilio)", "sí"))

                # Run con sqx tildado: pide confirmación (no paga) y no lanza nada todavía
                llamadas = []
                tabla.selected = [r for r in tabla.rows if r["clave"] == "stytchauth/sqx"]
                with mock.patch.object(corrida, "correr", lambda *a, **k: llamadas.append(a)):
                    user.find(marker="run").click()
                    await user.should_see("¿Correr repos que no pagan?")
                    await user.should_see("No pagan (eligible_for_bounty = false): stytchauth/sqx.")
                self.assertEqual(llamadas, [])

    async def test_cerrar_programa_y_borrar_repo(self):
        from runa import corrida, reporte, scope_h1
        from tests.test_scope_h1 import CSV_VERCEL
        repos, reportes = self.carpeta_tmp / "repos", self.carpeta_tmp / "reportes"
        (repos / "vercel__ms" / ".git").mkdir(parents=True)
        (repos / "vercel__swr" / ".git").mkdir(parents=True)
        base.guardar_programa(self.conexion, "vercel",
                              scope_h1.leer_csv(CSV_VERCEL.read_text(encoding="utf-8-sig")))
        with mock.patch.object(corrida, "CARPETA_REPOS", repos), \
                mock.patch.object(reporte, "CARPETA_REPORTES", reportes):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_see("3. Repos para escanear")

                # Borrar UN repo: su carpeta se va, el programa queda
                tabla = user.find(marker="tabla-repos").elements.pop()
                tabla.selected = [r for r in tabla.rows if r["clave"] == "vercel/swr"]
                user.find(marker="borrar-repo").click()
                await user.should_see("¿Borrar el repo vercel/swr?")
                user.find(marker="borrar-repo-confirmar").click()
                await user.should_see("Borrados del disco: 1.")
                self.assertFalse((repos / "vercel__swr").exists())

                # Cerrar programa: muestra el resumen y confirma con un solo botón
                user.find(marker="cerrar-programa").click()
                await user.should_see("Se van a borrar: 1 repos clonados")
                user.find(marker="cerrar-confirmar").click()
                await user.should_see("el programa con su scope")
                await user.should_see("Todavía no hay programas")
        self.assertFalse((repos / "vercel__ms").exists())
        self.assertEqual(base.listar_programas(self.conexion), [])
        self.assertEqual(len(base.listar(self.conexion)), 8)      # objetivo-vulnerable no es de vercel

    async def test_boton_ia_deshabilitado_sin_claude(self):
        from runa import config, ia
        with mock.patch.object(ia, "motor", return_value="claude"), mock.patch.object(ia, "ruta_claude", return_value=None):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_see("Revisar con IA: corré la skill desde VS Code")
                self.assertFalse(user.find(marker="revisar-ia").elements.pop().enabled)

    async def test_generar_reporte_deshabilitado_sin_claude(self):
        from runa import ia
        with mock.patch.object(ia, "ruta_claude", return_value=None):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_see(marker="sin-claude-reporte")
                self.assertFalse(user.find(marker="generar-reporte").elements.pop().enabled)

    async def test_generar_reporte_lanza_y_aparece_en_mis_reportes(self):
        from runa import exportar, ia, reportar, trabajos
        llamadas = []
        def falso(ctx, programa, rehacer, ruta_base, carpeta_assistant):
            llamadas.append((programa, rehacer, ruta_base, carpeta_assistant))
            exportar.validar_programa(programa)
            carpeta = carpeta_assistant / "findings" / programa / f"runa-{ID_SQLI_PY}"
            carpeta.mkdir(parents=True)
            (carpeta / "finding.json").write_text('{"tipo": "SQLi"}', encoding="utf-8")
            (carpeta / "report.md").write_text("# borrador", encoding="utf-8")
        with mock.patch.object(ia, "ruta_claude", return_value="claude.exe"), \
                mock.patch.object(reportar, "generar",
                                  lambda ctx, programa, rehacer, ruta_base, carpeta_assistant:
                                  falso(ctx, programa, rehacer, ruta_base, carpeta_assistant)):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                self.assertEqual(user.find(marker="reporte-programa").elements.pop().value, PROGRAMA)
                user.find(marker="reporte-rehacer").elements.pop().value = True
                user.find(marker="generar-reporte").click()
                trabajos.GESTOR.actual.esperar(10)
                await user.should_see("report.md listo", retries=60)   # la lista se recarga sola
        self.assertEqual(llamadas, [(PROGRAMA, True, self.ruta_base, self.assistant)])

    async def test_boton_ia_lanza_la_revision_con_el_filtro(self):
        from runa import ia, trabajos
        llamadas = []
        def falso(ctx, repo, severidades, carpetas, ruta_base, bandeja):
            llamadas.append((repo, severidades, carpetas, ruta_base, bandeja))
            ctx.log("revisión falsa")
        with mock.patch.object(ia, "disponible", return_value=(True, "")), \
                mock.patch.object(ia, "revisar", falso):
            async with user_simulation(self.web.raiz) as user:
                await user.open("/")
                await user.should_not_see(marker="sin-claude")
                user.find(marker="revisar-ia").click()
                trabajos.GESTOR.actual.esperar(10)
                await user.should_see("Revisar con IA: 8 nuevo(s) arrancó")
        repo, severidades, carpetas, ruta_base, bandeja = llamadas[0]
        self.assertEqual((repo, severidades, ruta_base, bandeja), (None, [], self.ruta_base, "principal"))
        self.assertEqual(len(carpetas), 1)                    # la carpeta del objetivo
        self.assertEqual(trabajos.GESTOR.actual.estado, trabajos.TERMINADO)
