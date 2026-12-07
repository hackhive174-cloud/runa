"""Estado no-paga: el bug es real, pero ningún programa lo paga (fuera de alcance, clase excluida).

confirmado = real Y reportable (lo único que exporta la Fase 5) · no-paga = real, no se paga ·
falso-positivo = no es real. Base y assistant temporales.
"""

import contextlib
import io
import json

from runa import bandejas, base, reporte
from runa.__main__ import main
from tests.test_exportar import ConAssistantTemporal
from tests.test_revision import ID_SQLI_PY
from tests.test_triage import ID_SECRET_KEY


class TestNoPaga(ConAssistantTemporal):

    def test_es_un_estado_valido(self):
        self.assertIn("no-paga", base.ESTADOS)
        base.marcar(self.conexion, ID_SQLI_PY, "no-paga", "NO-PAGA. FUERA DE ALCANCE: solo core library.")
        self.assertEqual([h["id"] for h in base.listar(self.conexion, estados=["no-paga"])], [ID_SQLI_PY])

    def test_aplicar_y_marcar_desde_la_consola(self):
        revision = self.carpeta_tmp / "revision.json"
        revision.write_text(json.dumps([{"id": ID_SQLI_PY, "estado": "no-paga", "nota": "NO-PAGA."}]),
                            encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["aplicar", str(revision), "--base", str(self.ruta_base)]), 0)
            self.assertEqual(main(["marcar", ID_SECRET_KEY, "--estado", "no-paga",
                                   "--base", str(self.ruta_base)]), 0)
        self.assertEqual(len(base.listar(self.conexion, estados=["no-paga"])), 2)

    def test_exportar_solo_lleva_confirmados(self):
        base.marcar(self.conexion, ID_SQLI_PY, "no-paga")
        base.marcar(self.conexion, ID_SECRET_KEY, "confirmado")
        r = self.exportar()
        self.assertEqual([i for i, _ in r["exportados"]], [ID_SECRET_KEY])
        self.assertFalse(self.carpeta_de(ID_SQLI_PY).exists())

    def test_cuenta_como_real_en_las_estadisticas(self):
        base.marcar(self.conexion, ID_SQLI_PY, "no-paga")
        regla = next(h["regla"] for h in base.listar(self.conexion) if h["id"] == ID_SQLI_PY)
        r = next(x for x in bandejas.estadisticas(self.conexion) if x["regla"] == regla)
        self.assertEqual((r["reales"], r["no_paga"], r["fp"], r["pct_fp"]), (1, 1, 0, 0))

    def test_reporte_lo_muestra_y_no_lo_oculta_como_fp(self):
        base.marcar(self.conexion, ID_SQLI_PY, "no-paga")
        lista, ocultos = reporte.sin_falsos_positivos(base.listar(self.conexion))
        self.assertEqual(ocultos, 0)
        html = reporte.generar_html(lista)
        self.assertIn('class="estado estado-no-paga"', html)
        self.assertIn(".estado-no-paga", html)
