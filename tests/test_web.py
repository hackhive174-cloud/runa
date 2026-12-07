"""Tests de la Fase 6a — la web con un usuario SIMULADO de NiceGUI (sin navegador, sin red).

Usa `nicegui.testing.user_simulation`: arma la página en memoria y deja "clickear".
Base y assistant temporales (nunca datos/runa.db).
"""

import os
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
        self.tenia_pytest = "PYTEST_CURRENT_TEST" in os.environ
        os.environ.setdefault("PYTEST_CURRENT_TEST", "runa-unittest")

    def tearDown(self):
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

            # Marcar desde la web -> queda en la MISMA base que usa la consola
            user.find(marker="marcar-estado").elements.pop().value = "confirmado"
            user.find(marker="marcar-severidad").elements.pop().value = "crítica"
            user.find(marker="marcar-nota").elements.pop().value = "REAL. desde la web"
            user.find("Guardar").click()
            await user.should_see("Guardado en runa.db")

        f = self.fila(ID_SQLI_PY)
        self.assertEqual((f["estado"], f["severidad"], f["nota_ia"], f["severidad_ajustada"]),
                         ("confirmado", "crítica", "REAL. desde la web", 1))

    async def test_mis_reportes_lista_lo_exportado(self):
        from runa import exportar
        base.marcar(self.conexion, ID_SQLI_PY, "confirmado")
        exportar.exportar(self.conexion, PROGRAMA, carpeta_assistant=self.assistant)
        async with user_simulation(self.web.raiz) as user:
            await user.open("/")
            await user.should_see(f"{PROGRAMA} / runa-{ID_SQLI_PY}")
            await user.should_see("sin report.md")
