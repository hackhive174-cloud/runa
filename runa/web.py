"""Web local de runa con NiceGUI (Fase 6a: esqueleto). Se abre con:  .\\runa.bat web

Solo escucha en 127.0.0.1 (nunca en la red). Usa la MISMA base que la consola
(datos/runa.db): lo que marcás acá lo ve `runa listar`, y lo que marcás en VS Code
aparece acá solo (la tabla se refresca si la base cambió).

Este módulo solo DIBUJA. La lógica está en panel.py (filtros, reportes), base.py
(marcar, con la misma validación que `runa marcar`) y contexto.py (código alrededor).

Seguridad: el código y los textos del repo escaneado son de terceros. Acá se muestran
SIEMPRE como texto (ui.label / tabla), nunca con ui.html ni ui.markdown: así no se
interpretan como HTML ni se ejecutan.
"""

import os
from pathlib import Path

from nicegui import app, ui

from runa import base, contexto, panel
from runa.config import PUERTO_WEB

# Rutas: las fija iniciar() (None = las de siempre: datos/runa.db y ..ug-bounty-assistant).
# Los tests las cambian por carpetas temporales.
_RUTA_BASE = None
_CARPETA_ASSISTANT = None

COLORES_SEVERIDAD = {"crítica": "red-10", "alta": "red-6", "media": "orange-7",
                     "baja": "blue-6", "info": "grey-6"}

COLUMNAS = [
    {"name": "severidad", "label": "Severidad", "field": "severidad", "sortable": True, "align": "left"},
    {"name": "estado", "label": "Estado", "field": "estado", "sortable": True, "align": "left"},
    {"name": "repo", "label": "Repo", "field": "repo", "sortable": True, "align": "left"},
    {"name": "donde", "label": "Dónde", "field": "donde", "sortable": True, "align": "left"},
    {"name": "categoria", "label": "Categoría", "field": "categoria", "sortable": True, "align": "left"},
    {"name": "ia", "label": "Nota IA", "field": "ia", "align": "left"},
    {"name": "id", "label": "id", "field": "id", "align": "left"},
]

TEXTO_MONO = "font-mono text-xs whitespace-pre"


def _leer(repo=None, estados=None, severidades=None):
    """Una conexión corta por lectura: así no se traba la base con la consola."""
    conexion = base.conectar(_RUTA_BASE)
    try:
        return base.listar(conexion, repo, estados or None, severidades or None)
    finally:
        conexion.close()


# ---------------------------------------------------------------- pestaña Hallazgos

def _pestana_hallazgos():
    todos = _leer()
    repos = panel.repos_de(todos)
    progs = panel.programas(repos, _CARPETA_ASSISTANT)
    estado = {"filas": [], "huella": None, "actual": None}

    with ui.row().classes("w-full items-end gap-3"):
        f_programa = ui.select(["(todos)"] + sorted(progs), value="(todos)", label="Programa").classes("w-44")
        f_repo = ui.select(["(todos)"] + repos, value="(todos)", label="Repo").classes("w-52")
        f_estado = ui.select(base.ESTADOS, multiple=True, value=[], label="Estado") \
            .classes("w-72").props("use-chips").mark("filtro")
        f_sev = ui.select(base.SEVERIDADES, multiple=True, value=[], label="Severidad") \
            .classes("w-72").props("use-chips").mark("filtro")
        ui.button("Recargar", icon="refresh", on_click=lambda: recargar(forzar=True)).props("flat")
    lbl_resumen = ui.label().classes("text-sm text-gray-600")
    if not progs:
        ui.label("Programas: salen de los scope del bug-bounty-assistant (in_scope_source_code). "
                 "Ninguno coincide todavía con los repos escaneados.").classes("text-xs text-gray-500")

    with ui.splitter(value=55).classes("w-full") as division:
        with division.before:
            tabla = ui.table(columns=COLUMNAS, rows=[], row_key="id", pagination=25) \
                .classes("w-full").props("dense flat").mark("tabla")
        with division.after:
            detalle = ui.column().classes("w-full pl-4 gap-2")

    def filtradas():
        repo = None if f_repo.value == "(todos)" else f_repo.value
        filas = _leer(repo, f_estado.value, f_sev.value)
        if f_programa.value != "(todos)":
            filas = panel.filtrar(filas, progs.get(f_programa.value, []))
        return filas

    def recargar(forzar=False):
        filas = filtradas()
        nueva = panel.huella(filas)
        if not forzar and nueva == estado["huella"]:
            return   # nada cambió en la base: no se toca lo que estás mirando
        estado["filas"], estado["huella"] = filas, nueva
        tabla.rows = panel.filas_tabla(filas)
        tabla.update()
        lbl_resumen.text = panel.resumen(filas)
        if forzar and estado["actual"]:
            mostrar(estado["actual"])

    def mostrar(id_):
        estado["actual"] = id_
        h = next((f for f in _leer() if f["id"] == id_), None)
        detalle.clear()
        with detalle:
            if h is None:
                ui.label("Ese hallazgo ya no está en la base.")
                return
            _dibujar_detalle(h, al_guardar=lambda: recargar(forzar=True))

    for control in (f_programa, f_repo, f_estado, f_sev):
        control.on_value_change(lambda _: recargar(forzar=True))
    tabla.on("rowClick", lambda e: mostrar(e.args[1]["id"]))
    with detalle:
        ui.label("Elegí un hallazgo de la tabla para ver el código y la nota IA.").classes("text-gray-500")

    recargar(forzar=True)
    # Si alguien marca desde la consola (o la skill de IA), la tabla se entera sola
    ui.timer(5.0, recargar)


def _dibujar_detalle(h, al_guardar):
    """Detalle de un hallazgo: datos, nota IA, código alrededor y el formulario para marcar."""
    color = COLORES_SEVERIDAD.get(h["severidad"], "grey-6")
    with ui.row().classes("items-center gap-2"):
        ui.badge(h["severidad"], color=color)
        ui.badge(h["estado"], color="grey-8")
        ui.label(f"{h['categoria']} · {h['archivo']}:{h['linea']}").classes("text-base font-medium")
    ui.label(f"id {h['id']} · repo {h.get('origen_repo', '')} · regla {h['regla']}").classes("text-xs text-gray-500")
    if h.get("severidad_semgrep") and h["severidad_semgrep"] != h["severidad"]:
        ui.label(f"severidad ajustada (Semgrep: {h['severidad_semgrep']})").classes("text-xs text-gray-500")
    if h.get("mensaje"):
        ui.label(h["mensaje"]).classes("text-xs text-gray-700")

    with ui.card().classes("w-full bg-amber-50"):
        ui.label("Nota IA").classes("text-xs font-bold")
        ui.label(h.get("nota_ia") or "(sin nota todavía)").classes("text-sm whitespace-pre-wrap")

    codigo, aviso = contexto.codigo_alrededor(h, contexto.LINEAS_ALREDEDOR)
    if aviso:
        ui.label(f"AVISO: {aviso}").classes("text-xs text-red-700")
    with ui.scroll_area().classes("w-full h-80 border rounded bg-gray-50"):
        ui.label(codigo).classes(TEXTO_MONO)

    # Marcar: misma validación que `runa marcar` (base.marcar)
    ui.separator()
    ui.label("Marcar").classes("text-sm font-bold")
    with ui.row().classes("items-end gap-3"):
        s_estado = ui.select(base.ESTADOS, value=h["estado"], label="Estado").classes("w-40").mark("marcar-estado")
        s_sev = ui.select(base.SEVERIDADES, value=h["severidad"], label="Severidad").classes("w-32").mark("marcar-severidad")
    t_nota = ui.textarea("Nota (nota_ia)", value=h.get("nota_ia") or "").classes("w-full").props("outlined autogrow").mark("marcar-nota")

    def guardar():
        cambia_estado = s_estado.value if s_estado.value != h["estado"] else None
        cambia_sev = s_sev.value if s_sev.value != h["severidad"] else None
        cambia_nota = t_nota.value if (t_nota.value or "") != (h.get("nota_ia") or "") else None
        if cambia_estado is None and cambia_sev is None and cambia_nota is None:
            ui.notify("No hay cambios para guardar.")
            return
        conexion = base.conectar(_RUTA_BASE)
        try:
            base.marcar(conexion, h["id"], cambia_estado, cambia_nota, cambia_sev)
        except base.ErrorMarcar as error:
            ui.notify(str(error), type="negative")
            return
        finally:
            conexion.close()
        ui.notify("Guardado en runa.db", type="positive")
        al_guardar()

    ui.button("Guardar", icon="save", on_click=guardar)


# ---------------------------------------------------------------- pestaña Mis reportes

def _abrir_carpeta(ruta):
    """Abre la carpeta en el Explorador (la web es local: corre en tu misma PC)."""
    if hasattr(os, "startfile"):
        os.startfile(str(ruta))   # noqa: S606 (ruta nuestra, no del usuario)
    else:
        ui.notify(f"Abrila a mano: {ruta}")


def _ver_finding(item):
    """Diálogo con finding.json, codigo.txt y report.md (si ya lo escribió el report-builder)."""
    with ui.dialog().props("maximized") as dialogo, ui.card().classes("w-full"):
        with ui.row().classes("w-full items-center"):
            ui.label(f"{item['programa']} / runa-{item['id']}").classes("text-lg font-medium")
            ui.space()
            ui.button("Abrir carpeta", icon="folder_open", on_click=lambda: _abrir_carpeta(item["carpeta"])).props("flat")
            ui.button("Cerrar", on_click=dialogo.close).props("flat")
        archivos = [n for n in ("report.md", "finding.json", "codigo.txt") if (item["carpeta"] / n).is_file()]
        with ui.tabs() as pestanas:
            for nombre in archivos:
                ui.tab(nombre)
        with ui.tab_panels(pestanas, value=archivos[0] if archivos else None).classes("w-full"):
            for nombre in archivos:
                with ui.tab_panel(nombre):
                    # Texto plano a propósito (ver docstring del módulo)
                    ui.label(panel.leer_texto(item["carpeta"] / nombre)).classes(TEXTO_MONO)
    dialogo.open()


def _pestana_reportes():
    contenedor = ui.column().classes("w-full gap-4")

    def dibujar():
        contenedor.clear()
        with contenedor:
            ui.button("Recargar", icon="refresh", on_click=dibujar).props("flat")

            ui.label("Reportes HTML de runa").classes("text-lg font-medium")
            html = panel.reportes_html()
            if not html:
                ui.label("Todavía no hay reportes (se arman con: runa <carpeta> o runa reporte).").classes("text-gray-500")
            for r in html:
                with ui.row().classes("items-center gap-3"):
                    ui.link(r["nombre"], f"/reportes/{r['nombre']}", new_tab=True)
                    ui.label(r["fecha"]).classes("text-xs text-gray-500")

            ui.label("Findings exportados al bug-bounty-assistant").classes("text-lg font-medium")
            exportados = panel.findings_exportados(_CARPETA_ASSISTANT)
            if not exportados:
                ui.label("Todavía no exportaste nada (runa exportar --programa <P>).").classes("text-gray-500")
            for item in exportados:
                with ui.row().classes("items-center gap-3"):
                    ui.button(f"{item['programa']} / runa-{item['id']}",
                              on_click=lambda i=item: _ver_finding(i)).props("flat dense no-caps")
                    ui.label(f"{item['tipo']} · {item['donde']}").classes("text-sm")
                    if item["report_md"]:
                        ui.badge("report.md listo", color="green")
                    else:
                        ui.badge("sin report.md", color="grey-6")
                    ui.label(item["fecha"]).classes("text-xs text-gray-500")

    dibujar()


# ---------------------------------------------------------------- página y arranque

def raiz():
    """La página principal (NiceGUI 3: se pasa a ui.run; así también la usan los tests)."""
    with ui.header().classes("py-1 items-center"):
        ui.label("runa").classes("text-xl font-bold")
        ui.label("SAST para bug bounty · hackhive").classes("text-sm opacity-80")
        with ui.tabs().props("align=left") as pestanas:
            ui.tab("hallazgos", "Hallazgos")
            ui.tab("reportes", "Mis reportes")
    with ui.tab_panels(pestanas, value="hallazgos").classes("w-full"):
        with ui.tab_panel("hallazgos"):
            _pestana_hallazgos()
        with ui.tab_panel("reportes"):
            _pestana_reportes()


def iniciar(ruta_base=None, puerto=PUERTO_WEB, abrir=True):
    """Arranca la web en http://127.0.0.1:<puerto>. Solo localhost, a propósito."""
    global _RUTA_BASE
    _RUTA_BASE = ruta_base
    panel.CARPETA_REPORTES.mkdir(parents=True, exist_ok=True)
    # Los reportes HTML de runa (sin JS, todo escapado) se sirven para abrirlos con un click
    app.add_static_files("/reportes", str(Path(panel.CARPETA_REPORTES)))
    ui.run(raiz, host="127.0.0.1", port=puerto, title="runa", reload=False, show=abrir,
           favicon="🔎")
