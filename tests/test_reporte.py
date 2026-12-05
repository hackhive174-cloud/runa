"""Tests del reporte HTML (runa/reporte.py). Sin red, sin navegador."""

import re
import shutil
import tempfile
import unittest
from pathlib import Path

from runa import hallazgos, reporte
from tests.test_hallazgos import CARPETA, cargar_salida


def lista_objetivo():
    return hallazgos.hallazgos_de(cargar_salida(), CARPETA, "objetivo-vulnerable@abc123")


class TestReporte(unittest.TestCase):

    def setUp(self):
        self.lista = lista_objetivo()
        self.html = reporte.generar_html(self.lista)

    def test_estan_los_8_hallazgos(self):
        self.assertEqual(self.html.count('<article class="hallazgo"'), 8)
        for h in self.lista:
            self.assertIn(f'id="h-{h["id"]}"', self.html)

    def test_orden_alta_media_baja(self):
        alta = self.html.index('id="sev-alta"')
        media = self.html.index('id="sev-media"')
        baja = self.html.index('id="sev-baja"')
        self.assertLess(alta, media)
        self.assertLess(media, baja)
        # Las tarjetas aparecen en el mismo orden de severidad
        severidades = re.findall(r'<span class="sev"[^>]*>([^<]+)</span>', self.html)
        orden = ["crítica", "alta", "media", "baja", "info"]
        self.assertEqual(severidades, sorted(severidades, key=orden.index))
        self.assertEqual(severidades.count("alta"), 5)

    def test_resumen_con_conteos(self):
        resumen = self.html[self.html.index('class="resumen"'):self.html.index('class="indice"')]
        cajas = dict((t, int(n)) for n, t in
                     re.findall(r'<span class="n">(\d+)</span><span class="t">([^<]+)</span>', resumen))
        self.assertEqual(cajas, {"crítica": 0, "alta": 5, "media": 2, "baja": 1, "info": 0, "total": 8})

    def test_dentro_de_alta_agrupa_por_categoria(self):
        grupos = dict(reporte.agrupar(self.lista))
        categorias_alta = [c for c, _ in grupos["alta"]]
        self.assertEqual(categorias_alta, ["inyección SQL", "secretos hardcodeados", "XSS"])

    def test_cada_tarjeta_muestra_los_campos(self):
        h = [h for h in self.lista if h["archivo"] == "app.py" and h["linea"] == 19][0]
        tarjeta = self.html[self.html.index(f'id="h-{h["id"]}"'):]
        tarjeta = tarjeta[:tarjeta.index("</article>")]
        self.assertIn("app.py:19", tarjeta)
        self.assertIn(h["regla"], tarjeta)
        self.assertIn("inyección SQL", tarjeta)
        self.assertIn(">alta<", tarjeta)
        self.assertIn("cursor.execute(f&quot;SELECT", tarjeta)   # el código, escapado
        self.assertIn('<span class="bug"><span class="num">  19</span>', tarjeta)  # línea resaltada

    def test_funciona_sin_internet(self):
        # Nada externo: ni <link>, ni <script>, ni src=, ni url(...) en el CSS
        for prohibido in ["<link", "<script", "src=", "url(", "@import"]:
            self.assertNotIn(prohibido, self.html.lower())

    def test_codigo_ajeno_no_se_ejecuta(self):
        # Un repo malicioso con HTML/JS en el código no puede inyectar en nuestro reporte
        malo = dict(self.lista[0], fragmento='   1 | x = "<script>alert(1)</script>"',
                    linea=1, linea_fin=1, mensaje="<img src=x onerror=alert(1)>",
                    archivo='a"><b>.py', nota_ia="<iframe>")
        html = reporte.generar_html([malo])
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("<iframe>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)

    def test_sin_hallazgos(self):
        html = reporte.generar_html([])
        self.assertIn("No hay hallazgos guardados", html)

    def test_nota_ia_y_estado_se_muestran(self):
        h = dict(self.lista[0], estado="confirmado", nota_ia="explotable con ' OR 1=1")
        html = reporte.generar_html([h])
        self.assertIn("Nota IA:", html)
        self.assertIn("explotable con &#x27; OR 1=1", html)
        self.assertIn("estado-confirmado", html)


class TestEscribir(unittest.TestCase):

    def test_escribe_archivo_utf8(self):
        carpeta = tempfile.mkdtemp()
        try:
            ruta = reporte.escribir(lista_objetivo(), ruta=Path(carpeta) / "r.html",
                                    nombre_repo="objetivo-vulnerable@abc123")
            texto = ruta.read_text(encoding="utf-8")
            self.assertTrue(texto.startswith("<!DOCTYPE html>"))
            self.assertIn("<title>runa — objetivo-vulnerable</title>", texto)
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)

    def test_nombre_por_defecto(self):
        # Sin ruta: reportes/runa-<repo>.html (no escribimos: solo miramos la ruta que arma)
        self.assertEqual(reporte.CARPETA_REPORTES.name, "reportes")


if __name__ == "__main__":
    unittest.main()
