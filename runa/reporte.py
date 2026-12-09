"""Reporte HTML de runa: un solo archivo, sin servidor, sin internet, sin JavaScript.

Lógica pura: recibe una lista de hallazgos (dicts del protocolo) y devuelve el HTML.
Todo el CSS va adentro del archivo (nada de CDN): se abre igual sin conexión.

OJO SEGURIDAD: el fragmento de código viene de repos AJENOS. Si tiene "<script>",
no puede ejecutarse en nuestro reporte. Por eso TODO texto pasa por `_e()` (html.escape).
"""

import html
from collections import Counter
from datetime import datetime
from pathlib import Path

from runa.config import RAIZ
from runa.base import ESTADOS
from runa.hallazgos import SEVERIDADES

# Carpeta de reportes (está en .gitignore: pueden tener código y secretos ajenos)
CARPETA_REPORTES = RAIZ / "reportes"

# Orden de presentación: de más grave a menos grave
ORDEN_SEVERIDAD = list(reversed(SEVERIDADES))   # crítica, alta, media, baja, info

# Color de cada severidad (fondo de la etiqueta)
COLORES = {"crítica": "#7a1fa2", "alta": "#c62828", "media": "#ef6c00",
           "baja": "#1565c0", "info": "#546e7a"}


def _e(texto):
    """Escapa texto para meterlo en HTML (evita que código ajeno se ejecute)."""
    return html.escape(str(texto if texto is not None else ""), quote=True)


def _ancla(*partes):
    """Id HTML simple y válido para los links del índice (ej: 'sev-alta-xss')."""
    texto = "-".join(str(p) for p in partes).lower()
    return "".join(c if c.isalnum() else "-" for c in texto)


# ---------------------------------------------------------------- piezas

def _fragmento_html(h):
    """El código con número de línea; las líneas del bug quedan resaltadas.

    El fragmento viene guardado como '  19 |     cursor.execute(...)' (ver hallazgos._fragmento).
    """
    desde = h["linea"]
    hasta = h.get("linea_fin") or h["linea"]
    filas = []
    for renglon in (h.get("fragmento") or "").splitlines():
        numero, _, codigo = renglon.partition(" | ")
        try:
            n = int(numero.strip())
        except ValueError:
            n = None
        clase = ' class="bug"' if n is not None and desde <= n <= hasta else ""
        filas.append(f'<span{clase}><span class="num">{_e(numero)}</span> {_e(codigo)}</span>')
    if not filas:
        return '<p class="vacio">(sin fragmento de código)</p>'
    # Sin "\n" entre filas: cada <span> ya es un bloque (si no, quedan renglones en blanco)
    return "<pre>" + "".join(filas) + "</pre>"


def _ajuste_html(h):
    """Si la severidad la cambió la IA o una persona, muestra cuál había puesto Semgrep."""
    original = h.get("severidad_semgrep")
    if original and original != h["severidad"]:
        return f' · <span class="ajuste">severidad ajustada (Semgrep: {_e(original)})</span>'
    return ""


def _bandeja_html(h):
    """Etiqueta de bandeja (bandejas.py): principal / secundaria + el motivo."""
    if not h.get("bandeja"):
        return ""
    motivo = f": {_e(h['motivo_bandeja'])}" if h.get("motivo_bandeja") else ""
    return f' · <span class="bandeja bandeja-{_ancla(h["bandeja"])}">bandeja {_e(h["bandeja"])}{motivo}</span>'


def _tarjeta_html(h):
    """Un hallazgo: archivo:línea, severidad, categoría, regla, mensaje y código."""
    lineas = f"{h['linea']}" if not h.get("linea_fin") or h["linea_fin"] == h["linea"] \
        else f"{h['linea']}-{h['linea_fin']}"
    otras = [r for r in (h.get("reglas") or "").split(", ") if r and r != h["regla"]]
    otras_html = ""
    if otras:
        # <details> se despliega solo con HTML, sin JavaScript
        items = "".join(f"<li><code>{_e(r)}</code></li>" for r in otras)
        otras_html = (f"<details><summary>+{len(otras)} reglas más detectaron lo mismo</summary>"
                      f"<ul>{items}</ul></details>")
    nota = f'<div class="nota"><b>Nota IA:</b> {_e(h["nota_ia"])}</div>' if h.get("nota_ia") else ""
    color = COLORES.get(h["severidad"], "#546e7a")

    return f"""
<article class="hallazgo" id="h-{_e(h['id'])}">
  <header>
    <span class="sev" style="background:{color}">{_e(h['severidad'])}</span>
    <span class="donde">{_e(h['archivo'])}:{_e(lineas)}</span>
    <span class="cat">{_e(h['categoria'])}</span>
    <span class="estado estado-{_ancla(h.get('estado', 'nuevo'))}">{_e(h.get('estado', 'nuevo'))}</span>
  </header>
  <div class="regla">Regla: <code>{_e(h['regla'])}</code>{_ajuste_html(h)}{_bandeja_html(h)}</div>
  {otras_html}
  <p class="mensaje">{_e(h.get('mensaje', ''))}</p>
  {_fragmento_html(h)}
  {nota}
  <div class="pie">id <code>{_e(h['id'])}</code> · origen <code>{_e(h.get('origen_repo', ''))}</code></div>
</article>"""


def _resumen_html(conteo, total):
    """Las cajitas de arriba: cuántos hallazgos hay por severidad."""
    cajas = []
    for sev in ORDEN_SEVERIDAD:
        n = conteo.get(sev, 0)
        contenido = (f'<span class="n">{n}</span><span class="t">{_e(sev)}</span>')
        if n:   # con hallazgos: es un link a la sección
            cajas.append(f'<a class="caja" href="#{_ancla("sev", sev)}" '
                         f'style="border-color:{COLORES[sev]}">{contenido}</a>')
        else:
            cajas.append(f'<div class="caja cero">{contenido}</div>')
    cajas.append(f'<div class="caja total"><span class="n">{total}</span><span class="t">total</span></div>')
    return '<section class="resumen">' + "".join(cajas) + "</section>"


# ---------------------------------------------------------------- todo junto

def agrupar(hallazgos):
    """Devuelve [(severidad, [(categoria, [hallazgos...]), ...]), ...] en orden de presentación.

    Severidad: crítica → info. Categoría: la que tiene más hallazgos primero (empate: alfabético).
    Dentro de cada categoría: por archivo y línea.
    """
    resultado = []
    for sev in ORDEN_SEVERIDAD:
        de_esta = [h for h in hallazgos if h["severidad"] == sev]
        if not de_esta:
            continue
        por_categoria = {}
        for h in de_esta:
            por_categoria.setdefault(h["categoria"], []).append(h)
        categorias = sorted(por_categoria, key=lambda c: (-len(por_categoria[c]), c))
        resultado.append((sev, [(c, sorted(por_categoria[c], key=lambda h: (h["archivo"], h["linea"])))
                                for c in categorias]))
    return resultado


def _estados_html(hallazgos, ocultos, secundarios=0, bandeja=None):
    """Renglón bajo el resumen: cuántos hay en cada estado (+ cuántos se ocultaron)."""
    conteo = Counter(h.get("estado", "nuevo") for h in hallazgos)
    partes = [f'<span class="estado estado-{_ancla(e)}">{_e(e)}: {n}</span>'
              for e, n in sorted(conteo.items(), key=lambda par: ESTADOS.index(par[0])
                                 if par[0] in ESTADOS else 99)]
    if ocultos:
        partes.append(f'<span class="ocultos">{ocultos} oculto(s) (falso-positivo / no-paga)</span>')
    if secundarios:
        partes.append(f'<span class="ocultos">{secundarios} fuera de la bandeja {_e(bandeja or "principal")} '
                      f'(ver todo: <code>runa reporte --bandeja todas</code>)</span>')
    return '<p class="estados">Estados: ' + " ".join(partes) + "</p>" if partes else ""


def generar_html(hallazgos, titulo="runa — reporte", fecha=None, ocultos=0, secundarios=0, bandeja=None):
    """Arma el HTML completo del reporte a partir de una lista de hallazgos.

    `ocultos` = cuántos se sacaron antes (ej: falsos positivos con --ocultar-fp);
    solo se usa para avisarlo arriba, así nunca parece que "desaparecieron" sin razón.
    """
    fecha = fecha or datetime.now().strftime("%Y-%m-%d %H:%M")
    conteo = Counter(h["severidad"] for h in hallazgos)
    origenes = sorted({h.get("origen_repo", "") for h in hallazgos} - {""})
    grupos = agrupar(hallazgos)

    # Índice (lista de secciones con links) y cuerpo
    indice, cuerpo = [], []
    for sev, categorias in grupos:
        sub = "".join(f'<li><a href="#{_ancla("sev", sev, cat)}">{_e(cat)}</a> ({len(lista)})</li>'
                      for cat, lista in categorias)
        indice.append(f'<li><a href="#{_ancla("sev", sev)}">{_e(sev).capitalize()}</a> '
                      f'({conteo[sev]})<ul>{sub}</ul></li>')
        cuerpo.append(f'<section class="severidad" id="{_ancla("sev", sev)}">'
                      f'<h2 style="border-color:{COLORES[sev]}">Severidad {_e(sev)} '
                      f'<small>({conteo[sev]})</small></h2>')
        for cat, lista in categorias:
            cuerpo.append(f'<h3 id="{_ancla("sev", sev, cat)}">{_e(cat)} <small>({len(lista)})</small></h3>')
            cuerpo.extend(_tarjeta_html(h) for h in lista)
        cuerpo.append("</section>")

    if not hallazgos:
        cuerpo.append('<p class="vacio">No hay hallazgos guardados. Corré primero <code>runa &lt;carpeta&gt;</code>.</p>')

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(titulo)}</title>
<style>{CSS}</style>
</head>
<body>
<header class="top">
  <h1>runa <span>· reporte de hallazgos</span></h1>
  <p>Repo: {", ".join(f"<code>{_e(o)}</code>" for o in origenes) or "—"} · generado {_e(fecha)}</p>
</header>
<main>
{_resumen_html(conteo, len(hallazgos))}
{_estados_html(hallazgos, ocultos, secundarios, bandeja)}
<nav class="indice"><ul>{"".join(indice)}</ul></nav>
{"".join(cuerpo)}
</main>
<footer>hackhive · runa — análisis estático (Semgrep). Los hallazgos son candidatos: revisalos antes de reportar.</footer>
</body>
</html>
"""


# Lo que --ocultar-fp saca de la vista: lo que no es real y lo real que no se paga
ESTADOS_OCULTABLES = ("falso-positivo", "no-paga")


def sin_falsos_positivos(hallazgos):
    """Saca los falso-positivo y los no-paga (--ocultar-fp). Devuelve (los que quedan, cuántos se sacaron)."""
    quedan = [h for h in hallazgos if h.get("estado") not in ESTADOS_OCULTABLES]
    return quedan, len(hallazgos) - len(quedan)


def nombre_archivo(nombre_repo=None):
    """'runa-<repo>.html' (o 'runa-todos.html'). Cada hallazgo tiene el ancla #h-<id> adentro."""
    return f"runa-{_ancla(nombre_repo.split('@')[0]) if nombre_repo else 'todos'}.html"


def escribir(hallazgos, ruta=None, nombre_repo=None, ocultos=0, secundarios=0, bandeja="principal"):
    """Genera el reporte y lo guarda en disco. Devuelve la ruta del archivo.

    Por defecto: reportes/runa-<repo>.html (o reportes/runa-todos.html si no hay filtro).
    """
    if ruta is None:
        ruta = CARPETA_REPORTES / nombre_archivo(nombre_repo)
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    titulo = f"runa — {nombre_repo.split('@')[0]}" if nombre_repo else "runa — todos los repos"
    ruta.write_text(generar_html(hallazgos, titulo=titulo, ocultos=ocultos,
                                       secundarios=secundarios, bandeja=bandeja), encoding="utf-8")
    return ruta


# Estilos: todo local, sin fuentes ni librerías de afuera
CSS = """
* { box-sizing: border-box; }
body { margin: 0; font-family: Segoe UI, system-ui, sans-serif; background: #f4f5f7; color: #1d2330; }
.top { background: #1d2330; color: #fff; padding: 18px 32px; }
.top h1 { margin: 0; font-size: 26px; letter-spacing: .5px; }
.top h1 span { font-weight: 400; color: #aab3c5; font-size: 18px; }
.top p { margin: 6px 0 0; color: #aab3c5; font-size: 14px; }
.top code { color: #fff; }
main { max-width: 1100px; margin: 0 auto; padding: 24px 32px; }
.resumen { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 20px; }
.caja { display: flex; flex-direction: column; align-items: center; min-width: 110px; padding: 12px 18px;
        background: #fff; border-radius: 8px; border-left: 6px solid #ccc; text-decoration: none; color: inherit;
        box-shadow: 0 1px 2px rgba(0,0,0,.08); }
.caja .n { font-size: 30px; font-weight: 700; }
.caja .t { font-size: 13px; text-transform: uppercase; color: #5b6478; }
.caja.cero { opacity: .45; }
.caja.total { border-left-color: #1d2330; }
.indice { background: #fff; border-radius: 8px; padding: 10px 20px; margin-bottom: 24px; font-size: 14px; }
.indice ul { margin: 4px 0; padding-left: 18px; }
.indice > ul { columns: 2; }
.indice li { break-inside: avoid; }
a { color: #1565c0; }
h2 { border-left: 6px solid; padding-left: 10px; margin: 32px 0 8px; text-transform: capitalize; }
h3 { margin: 18px 0 8px; color: #3a4357; }
small { color: #7a8396; font-weight: 400; }
.hallazgo { background: #fff; border-radius: 8px; padding: 14px 18px; margin-bottom: 14px;
            box-shadow: 0 1px 2px rgba(0,0,0,.08); }
.hallazgo header { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.sev { color: #fff; font-size: 12px; font-weight: 700; text-transform: uppercase; padding: 2px 8px; border-radius: 4px; }
.donde { font-family: Consolas, monospace; font-weight: 700; font-size: 15px; }
.cat { background: #e8ebf1; padding: 2px 8px; border-radius: 4px; font-size: 13px; }
.estado { margin-left: auto; font-size: 12px; padding: 2px 8px; border-radius: 10px; border: 1px solid #b9c0ce; color: #5b6478; }
.estado-confirmado { background: #2e7d32; color: #fff; border-color: #2e7d32; font-weight: 700; }
.estado-confirmado::before { content: "🟢 "; }
.estado-revisado { background: #e3f2fd; color: #1565c0; border-color: #90caf9; }
.estado-falso-positivo { text-decoration: line-through; }
.estado-no-paga { background: #eceff1; color: #607d8b; border-color: #b0bec5; }
.estados { font-size: 13px; color: #5b6478; margin: -8px 0 18px; display: flex; gap: 8px;
           align-items: center; flex-wrap: wrap; }
.estados .estado { margin-left: 0; }
.ocultos { font-style: italic; }
/* Un falso positivo que se muestra (sin --ocultar-fp) queda apagado */
.hallazgo:has(.estado-falso-positivo), .hallazgo:has(.estado-no-paga) { opacity: .55; }
/* confirmado = real Y reportable: en VERDE bien visible */
.hallazgo:has(header .estado-confirmado) { background: #e8f5e9; border-left: 6px solid #2e7d32; }
.regla { font-size: 13px; color: #5b6478; margin-top: 8px; }
details { font-size: 13px; color: #5b6478; margin-top: 4px; }
details ul { margin: 4px 0; }
.mensaje { font-size: 14px; margin: 10px 0; }
pre { background: #1d2330; color: #dfe4ee; padding: 10px 0; border-radius: 6px; overflow-x: auto;
      font-family: Consolas, monospace; font-size: 13px; line-height: 1.5; margin: 0; }
pre > span { display: block; padding: 0 14px; }
pre .num { color: #6c7489; user-select: none; }
pre .bug { background: rgba(229, 57, 53, .28); border-left: 3px solid #e53935; padding-left: 11px; }
.ajuste { color: #7a1fa2; font-weight: 600; }
.bandeja { font-size: 12px; padding: 1px 6px; border-radius: 8px; }
.bandeja-principal { background: #e8f5e9; color: #2e7d32; }
.bandeja-secundaria { background: #eceff1; color: #546e7a; }
.nota { white-space: pre-wrap; }
.nota { margin-top: 10px; background: #fff8e1; border-left: 4px solid #f9a825; padding: 8px 12px; font-size: 14px; }
.pie { margin-top: 8px; font-size: 12px; color: #7a8396; }
.vacio { color: #7a8396; font-style: italic; }
footer { text-align: center; color: #7a8396; font-size: 12px; padding: 24px; }
"""
