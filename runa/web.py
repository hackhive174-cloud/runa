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

from runa.config import RAIZ

# NiceGUI guarda sus preferencias (ej. el modo oscuro) en ".nicegui" relativo a la carpeta
# actual: como runa.bat anda desde cualquier carpeta, la preferencia se "perdía" al lanzarlo
# desde otro lado. Se fija a la carpeta del proyecto (fuera de git). Tiene que ir ANTES de
# importar nicegui, que lee la variable al importarse.
os.environ.setdefault("NICEGUI_STORAGE_PATH", str(RAIZ / ".nicegui"))

from nicegui import app, run as nicegui_run, ui  # noqa: E402

from runa import (batch, bandejas, base, contexto, corrida, github_org, ia, limpieza, panel, preferencias, reportar,
                  reporte, scope_h1, trabajos)
from runa.config import PUERTO_WEB, TANDA_TAMANO, TANDA_UMBRAL_MB

# Rutas: las fija iniciar() (None = las de siempre: datos/runa.db y ../bug-bounty-assistant).
# Los tests las cambian por carpetas temporales.
_RUTA_BASE = None
_CARPETA_ASSISTANT = None

COLORES_SEVERIDAD = {"crítica": "red-10", "alta": "red-6", "media": "orange-7",
                     "baja": "blue-6", "info": "grey-6"}
# no-paga = real pero ningún programa lo paga: gris y apagado, igual que los falsos positivos
# confirmado = real Y reportable: VERDE bien visible (con 🟢)
COLORES_ESTADO = {"nuevo": "blue-grey-6", "revisado": "blue-6", "confirmado": "green-7",
                  "no-paga": "grey-5", "falso-positivo": "grey-5"}

COLUMNAS = [
    {"name": "severidad", "label": "Severidad", "field": "severidad", "sortable": True, "align": "left"},
    {"name": "estado", "label": "Estado", "field": "estado", "sortable": True, "align": "left"},
    {"name": "bandeja", "label": "Bandeja", "field": "bandeja", "sortable": True, "align": "left"},
    {"name": "repo", "label": "Repo", "field": "repo", "sortable": True, "align": "left"},
    {"name": "donde", "label": "Dónde", "field": "donde", "sortable": True, "align": "left"},
    {"name": "categoria", "label": "Categoría", "field": "categoria", "sortable": True, "align": "left"},
    {"name": "ia", "label": "Nota IA", "field": "ia", "align": "left"},
    {"name": "id", "label": "id", "field": "id", "align": "left"},
]

TEXTO_MONO = "font-mono text-xs whitespace-pre"


def _leer(repo=None, estados=None, severidades=None):
    """Una conexión corta por lectura: así no se traba la base con la consola. Con bandeja anotada."""
    return _leer_bandeja(repo, estados, severidades)[0]


def _leer_bandeja(repo=None, estados=None, severidades=None, bandeja=bandejas.TODAS):
    """(hallazgos de esa bandeja, cuántos quedaron afuera por la bandeja)."""
    conexion = base.conectar(_RUTA_BASE)
    try:
        return bandejas.listar(conexion, repo, estados or None, severidades or None, bandeja)
    finally:
        conexion.close()


def _leer_scopes():
    """{programa: [filas de scope]} de runa.db (Fase 6b)."""
    conexion = base.conectar(_RUTA_BASE)
    try:
        return base.scopes_por_programa(conexion)
    finally:
        conexion.close()


def _programas(repos):
    """Programas para el filtro: CSV importados (runa.db) + scope del assistant."""
    return panel.programas(repos, _CARPETA_ASSISTANT, _leer_scopes())


# ---------------------------------------------------------------- pestaña Hallazgos

def _pestana_hallazgos():
    repos = panel.repos_de(_leer())
    progs = _programas(repos)
    estado = {"filas": [], "huella": None, "actual": None, "progs": progs, "fuera": 0}

    with ui.row().classes("w-full items-end gap-3"):
        f_programa = ui.select(["(todos)"] + sorted(progs), value="(todos)", label="Programa").classes("w-44")
        f_repo = ui.select(["(todos)"] + repos, value="(todos)", label="Repo").classes("w-52")
        f_estado = ui.select(base.ESTADOS, multiple=True, value=[], label="Estado") \
            .classes("w-72").props("use-chips").mark("filtro")
        f_sev = ui.select(base.SEVERIDADES, multiple=True, value=[], label="Severidad") \
            .classes("w-72").props("use-chips").mark("filtro")
        # Bandejas: la principal es lo que vale revisar; la secundaria = audit / confianza LOW / silenciadas
        f_bandeja = ui.select(bandejas.BANDEJAS, value=bandejas.PRINCIPAL, label="Bandeja") \
            .classes("w-36").mark("filtro-bandeja")
        # Igual que --ocultar-fp del reporte: esconde falsos positivos y no-paga
        f_ocultar = ui.checkbox("Ocultar FP y no-paga").mark("ocultar-fp")
        ui.button("Recargar", icon="refresh", on_click=lambda: recargar(forzar=True)).props("flat")
        ui.button("Limpiar", icon="delete_sweep", color="red",
                  on_click=lambda: limpiar()).props("flat").mark("limpiar")
        # 6c: Revisar con IA (motor elegido en la tuerca: Ollama local o claude -p). Si no se puede: deshabilitado.
        boton_ia = ui.button("Revisar con IA", icon="psychology",
                             on_click=lambda: revisar_con_ia()).mark("revisar-ia")
        ia_ok, ia_motivo = ia.disponible()
        if not ia_ok:
            boton_ia.disable()
            ui.label(f"Revisar con IA: {ia_motivo}").classes("text-xs text-red-700").mark("sin-claude")
    lbl_resumen = ui.label().classes("text-sm text-gray-600")
    ui.label("Programas: los CSV importados en Scope + Run y los scope del bug-bounty-assistant.") \
        .classes("text-xs text-gray-500")

    with ui.splitter(value=55).classes("w-full") as division:
        with division.before:
            tabla = ui.table(columns=COLUMNAS, rows=[], row_key="id", pagination=25) \
                .classes("w-full").props("dense flat").mark("tabla")
            # Estado con su color; falso-positivo y no-paga apagados
            tabla.add_slot("body-cell-estado", """
                <q-td :props="props">
                  <q-badge :color="%s[props.value] || 'grey-8'"
                           :label="props.value === 'confirmado' ? '🟢 confirmado' : props.value"
                           :class="props.value === 'confirmado' ? 'text-weight-bold text-body2 q-px-sm' : ''"
                           :style="['falso-positivo', 'no-paga'].includes(props.value) ? 'opacity: .55' : ''" />
                </q-td>""" % str(COLORES_ESTADO).replace('"', "'"))
        with division.after:
            detalle = ui.column().classes("w-full pl-4 gap-2")

    def filtradas():
        repo = None if f_repo.value == "(todos)" else f_repo.value
        filas, estado["fuera"] = _leer_bandeja(repo, f_estado.value, f_sev.value, f_bandeja.value)
        if f_programa.value != "(todos)":
            filas = panel.filtrar(filas, estado["progs"].get(f_programa.value, []))
        if f_ocultar.value:
            filas = [f for f in filas if f["estado"] not in reporte.ESTADOS_OCULTABLES]
        return filas

    def actualizar_opciones():
        """Repos y programas nuevos (después de un Run o de importar un CSV) aparecen solos."""
        repos_ahora = panel.repos_de(_leer())
        estado["progs"] = _programas(repos_ahora)
        for control, opciones in ((f_repo, ["(todos)"] + repos_ahora),
                                  (f_programa, ["(todos)"] + sorted(estado["progs"]))):
            if control.options != opciones:
                control.set_options(opciones, value=control.value if control.value in opciones else "(todos)")

    def recargar(forzar=False):
        actualizar_opciones()
        filas = filtradas()
        nueva = panel.huella(filas)
        if not forzar and nueva == estado["huella"]:
            return   # nada cambió en la base: no se toca lo que estás mirando
        estado["filas"], estado["huella"] = filas, nueva
        tabla.rows = panel.filas_tabla(filas)
        tabla.update()
        lbl_resumen.text = panel.resumen(filas) + (
            f" · +{estado['fuera']} en la otra bandeja (filtro Bandeja: todas)" if estado["fuera"] else "")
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

    for control in (f_programa, f_repo, f_estado, f_sev, f_bandeja, f_ocultar):
        control.on_value_change(lambda _: recargar(forzar=True))
    tabla.on("rowClick", lambda e: mostrar(e.args[1]["id"]))
    with detalle:
        ui.label("Elegí un hallazgo de la tabla para ver el código y la nota IA.").classes("text-gray-500")

    def limpiar():
        """Borra de runa.db los hallazgos que muestra el filtro actual (todos, si no hay filtro)."""
        if trabajos.GESTOR.actual and trabajos.GESTOR.actual.activo:
            ui.notify("Hay un trabajo corriendo (Run / IA / reporte): esperá a que termine o cancelalo.", type="warning")
            return
        filas = filtradas()
        if not filas:
            ui.notify("No hay hallazgos con este filtro: nada que limpiar.", type="warning")
            return
        filtros = [f"{n}: {v if isinstance(v, str) else ', '.join(v)}"
                   for n, v in (("Programa", f_programa.value), ("Repo", f_repo.value),
                                ("Estado", f_estado.value), ("Severidad", f_sev.value),
                                ("Bandeja", "" if f_bandeja.value == bandejas.TODAS else f_bandeja.value))
                   if v and v != "(todos)"]
        confirmados = sum(1 for f in filas if f["estado"] == "confirmado")
        with ui.dialog() as dialogo, ui.card():
            ui.label(f"¿Borrar {len(filas)} hallazgo(s) de runa.db?").classes("text-lg font-medium")
            ui.label("Filtro: " + ("; ".join(filtros) if filtros else "ninguno → se borra TODO el historial"))
            if confirmados:
                ui.label(f"Ojo: {confirmados} están confirmados. Si los querés reportar, usá antes "
                         "Generar reporte (Mis reportes).").classes("text-orange-8")
            ui.label("Se pierden estados y notas de la IA. No se puede deshacer. No se borran los "
                     "programas, los reportes HTML ni lo exportado al bug-bounty-assistant.").classes("text-sm text-gray-600")
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancelar", on_click=dialogo.close).props("flat")

                def confirmar():
                    conexion = base.conectar(_RUTA_BASE)
                    try:
                        n = base.borrar_hallazgos(conexion, [f["id"] for f in filas])
                    finally:
                        conexion.close()
                    dialogo.close()
                    estado["actual"] = None
                    detalle.clear()
                    recargar(forzar=True)
                    ui.notify(f"Borrados {n} hallazgo(s) de runa.db.")

                ui.button("Borrar", icon="delete", color="red", on_click=confirmar).mark("limpiar-confirmar")
        dialogo.open()

    def revisar_con_ia():
        """Revisión IA (Ollama local o claude -p, según la tuerca de Configuración) de los 'nuevo' del filtro actual.
        Bandeja principal: solo esa. Secundaria o todas: la IA revisa las dos (se pidió explícitamente)."""
        repo = None if f_repo.value == "(todos)" else f_repo.value
        severidades = list(f_sev.value or [])
        bandeja = bandejas.PRINCIPAL if f_bandeja.value == bandejas.PRINCIPAL else bandejas.TODAS
        pendientes, _ = _leer_bandeja(repo, ["nuevo"], severidades, bandeja)
        if not pendientes:
            ui.notify("No hay hallazgos en estado 'nuevo' con ese repo/severidad.", type="warning")
            return
        carpetas = sorted({h["carpeta"] for h in pendientes if h.get("carpeta")})
        nombre = f"Revisar con IA: {len(pendientes)} nuevo(s)" + (f" de {repo}" if repo else "") + \
            ("" if bandeja == bandejas.PRINCIPAL else " (con la bandeja secundaria)")
        ruta_base = _RUTA_BASE
        try:
            trabajos.GESTOR.lanzar(nombre, lambda ctx: ia.revisar(ctx, repo, severidades, carpetas, ruta_base,
                                                                      bandeja=bandeja))
        except trabajos.Ocupado as error:
            ui.notify(str(error), type="warning")
            return
        ui.notify(f"{nombre} arrancó. El log está abajo; la tabla se actualiza sola.")

    with ui.expansion("Trabajo en segundo plano (Run / IA)", value=True).classes("w-full mt-2"):
        _panel_trabajo()

    recargar(forzar=True)
    # Si alguien marca desde la consola (o la skill de IA), la tabla se entera sola
    ui.timer(5.0, recargar)


def _dibujar_detalle(h, al_guardar):
    """Detalle de un hallazgo: datos, nota IA, código alrededor y el formulario para marcar."""
    color = COLORES_SEVERIDAD.get(h["severidad"], "grey-6")
    with ui.row().classes("w-full items-start justify-between gap-2 no-wrap"):
        with ui.row().classes("items-center gap-2"):
            ui.badge(h["severidad"], color=color)
            ui.badge(("🟢 " if h["estado"] == "confirmado" else "") + h["estado"],
                     color=COLORES_ESTADO.get(h["estado"], "grey-8"))
            ui.label(f"{h['categoria']} · {h['archivo']}:{h['linea']}").classes("text-base font-medium")

        # Copia el hallazgo entero como Markdown (datos + nota IA + código) de un click
        async def copiar_md():
            await ui.clipboard.write(contexto.hallazgo_a_markdown(h))
            ui.notify("Hallazgo copiado como .md", type="positive")

        ui.button("Copiar .md", icon="content_copy", on_click=copiar_md) \
            .props("flat dense no-caps").classes("shrink-0").mark("copiar-md")
    ui.label(f"id {h['id']} · repo {h.get('origen_repo', '')} · regla {h['regla']}").classes("text-xs text-gray-500")
    if h.get("severidad_semgrep") and h["severidad_semgrep"] != h["severidad"]:
        ui.label(f"severidad ajustada (Semgrep: {h['severidad_semgrep']})").classes("text-xs text-gray-500")
    if h.get("bandeja"):
        ui.label(f"bandeja {h['bandeja']}" + (f": {h['motivo_bandeja']}" if h.get("motivo_bandeja") else "")) \
            .classes("text-xs text-gray-500").mark("detalle-bandeja")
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


# ---------------------------------------------------------------- panel de trabajo (6b, lo reusan 6c y 6d)

def _panel_trabajo():
    """Estado + log + Cancelar del trabajo en segundo plano (uno solo para toda la web)."""
    with ui.card().classes("w-full"):
        with ui.row().classes("w-full items-center"):
            ui.label("Trabajo en segundo plano").classes("text-sm font-bold")
            lbl_estado = ui.label("(ninguno todavía)").classes("text-sm").mark("trabajo-estado")
            ui.space()
            boton = ui.button("Cancelar", icon="stop", color="red",
                              on_click=lambda: trabajos.GESTOR.actual and trabajos.GESTOR.actual.cancelar()) \
                .props("flat").mark("trabajo-cancelar")
        # Progreso general (Run: repo N de M). Solo se ve si el trabajo lo informa.
        with ui.row().classes("w-full items-center gap-3") as fila_progreso:
            barra = ui.linear_progress(value=0, show_value=False, size="10px").classes("flex-grow")
            lbl_progreso = ui.label("").classes("text-sm").mark("trabajo-progreso")
        fila_progreso.set_visibility(False)
        with ui.scroll_area().classes("w-full h-64 border rounded bg-gray-900"):
            log = ui.label("").classes(TEXTO_MONO + " text-green-200").mark("trabajo-log")

    def refrescar():
        t = trabajos.GESTOR.actual
        if t is None:
            boton.disable()
            return
        lbl_estado.text = f"{t.nombre} — {t.estado} · {t.duracion()}"
        if t.progreso:
            hechos, total, detalle = t.progreso
            fila_progreso.set_visibility(True)
            barra.value = hechos / total if total else 0
            lbl_progreso.text = f"{hechos}/{total} · {detalle}"
        else:
            fila_progreso.set_visibility(False)
        texto = t.texto_log()
        if log.text != texto:
            log.text = texto
        boton.enable() if t.activo else boton.disable()

    refrescar()
    ui.timer(1.0, refrescar)


# ---------------------------------------------------------------- pestaña Scope + Run (6b)

# Más repos que esto en un Run pide confirmación (Run largo y hallazgos mezclados)
MAX_REPOS_SIN_AVISO = 3

COLUMNAS_REPOS = [
    {"name": "clave", "label": "Repo", "field": "clave", "sortable": True, "align": "left"},
    {"name": "programas", "label": "Programa", "field": "programas", "sortable": True, "align": "left"},
    {"name": "paga", "label": "Paga", "field": "paga", "sortable": True, "align": "left"},
    {"name": "clonado", "label": "Clonado", "field": "clonado", "align": "left"},
    {"name": "url_origen", "label": "URL en", "field": "url_origen", "align": "left"},
    {"name": "instruction", "label": "Instruction (alcance)", "field": "instruction", "align": "left",
     "style": "white-space: normal; max-width: 420px", "headerStyle": "max-width: 420px"},
]

COLUMNAS_SCOPE = [
    {"name": "identifier", "label": "Asset", "field": "identifier", "align": "left"},
    {"name": "asset_type", "label": "Tipo HackerOne", "field": "asset_type", "align": "left"},
    {"name": "tipo", "label": "Para runa", "field": "tipo", "align": "left"},
    {"name": "url_origen", "label": "URL en", "field": "url_origen", "align": "left"},
    {"name": "paga", "label": "Paga", "field": "paga", "align": "left"},
    {"name": "instruction", "label": "Instruction", "field": "instruction", "align": "left",
     "style": "white-space: normal; max-width: 480px"},
]


def _pestana_scope():
    pendientes = []   # CSV subidos que todavía no se guardaron: {archivo, filas, campo}
    opciones_run = {"revisar": False}   # sobrevive a que se redibuje la tabla de repos
    opciones_batch = _OPCIONES_BATCH

    # --- 1. Subir CSV
    ui.label("1. Subí uno o varios CSV de scope de HackerOne").classes("text-lg font-medium")
    ui.label("En HackerOne: programa → Scope → Download CSV. El nombre del programa sale del "
             "archivo (scopes_for_<programa>_at_...) y lo podés cambiar antes de guardar.") \
        .classes("text-xs text-gray-500")
    caja_pendientes = ui.column().classes("w-full gap-2")

    async def al_subir(e):
        try:
            filas = scope_h1.leer_csv(await e.file.text("utf-8-sig"))
        except (scope_h1.ErrorCSV, UnicodeDecodeError) as error:
            ui.notify(f"{e.file.name}: {error}", type="negative")
            return
        pendientes.append({"archivo": e.file.name, "filas": filas,
                           "programa": scope_h1.programa_de_archivo(e.file.name)})
        dibujar_pendientes()

    ui.upload(label="CSV de HackerOne", multiple=True, auto_upload=True, on_upload=al_subir) \
        .props('accept=".csv"').classes("w-96").mark("subir-csv")

    def dibujar_pendientes():
        caja_pendientes.clear()
        with caja_pendientes:
            for p in pendientes:
                cuenta = scope_h1.resumen(p["filas"])
                with ui.row().classes("items-center gap-3"):
                    ui.label(p["archivo"]).classes("text-sm font-mono")
                    ui.input("Programa", value=p["programa"]).classes("w-40").mark("programa-nombre") \
                        .on_value_change(lambda e, p=p: p.update(programa=e.value))
                    ui.label(", ".join(f"{k}: {v}" for k, v in sorted(cuenta.items()))).classes("text-xs")
            if pendientes:
                with ui.row():
                    ui.button("Guardar en runa.db", icon="save", on_click=guardar).mark("guardar-scope")
                    ui.button("Descartar", on_click=lambda: (pendientes.clear(), dibujar_pendientes())).props("flat")

    def guardar():
        conexion = base.conectar(_RUTA_BASE)
        try:
            for p in pendientes:
                nombre = scope_h1.programa_de_archivo(p["programa"] or p["archivo"])
                base.guardar_programa(conexion, nombre, p["filas"], p["archivo"])
        finally:
            conexion.close()
        ui.notify(f"{len(pendientes)} programa(s) guardado(s) en runa.db", type="positive")
        pendientes.clear()
        dibujar_pendientes()
        dibujar_programas()

    # --- 2. Programas guardados + 3. Repos para escanear
    caja_programas = ui.column().classes("w-full gap-2")

    def dibujar_programas():
        scopes = _leer_scopes()
        caja_programas.clear()
        with caja_programas:
            ui.label("2. Programas guardados").classes("text-lg font-medium mt-4")
            if not scopes:
                ui.label("Todavía no hay programas: subí un CSV arriba.").classes("text-gray-500")
            for programa, filas in scopes.items():
                cuenta = scope_h1.resumen(filas)
                titulo = f"{programa} — " + ", ".join(f"{k}: {v}" for k, v in sorted(cuenta.items()))
                # El botón va AFUERA del desplegable: tiene que verse sin abrirlo
                with ui.row().classes("w-full items-start no-wrap gap-2"):
                    with ui.expansion(titulo).classes("grow border rounded"):
                        ui.table(columns=COLUMNAS_SCOPE, rows=panel.filas_scope_tabla(filas), row_key="identifier",
                                 pagination=50).classes("w-full").props("dense flat wrap-cells")
                    ui.button("Cerrar programa", icon="delete_forever", color="red",
                              on_click=lambda p=programa: cerrar(p)).props("outline").mark("cerrar-programa")

            sueltas = panel.orgs(scopes)
            if sueltas:
                ui.label("Organizaciones (no se clonan enteras: «Ver repos» para elegir cuáles escanear)") \
                    .classes("text-base font-medium mt-2")
                for o in sueltas:
                    with ui.card().classes("w-full bg-blue-50"):
                        with ui.row().classes("w-full items-center"):
                            ui.label(f"organización {o['identifier']} ({o['programa']}, "
                                     f"{'paga' if o['paga'] else 'no paga'})").classes("text-sm font-medium")
                            ui.space()
                            ui.button("Ver repos", icon="list",
                                      on_click=lambda o=o: ver_repos_org(o)).props("flat dense").mark(f"ver-repos-org ver-repos-{o['owner']}")
                        ui.label(o["instruction"] or "(sin instruction)").classes("text-xs whitespace-pre-wrap")

            ui.label("3. Repos para escanear").classes("text-lg font-medium mt-4")
            ui.label("Ninguno viene tildado: hay repos enormes (next.js, turborepo). Run = git clone --depth 1 "
                     "en repos/<owner>__<repo> (o actualizar si ya está) + Semgrep.").classes("text-xs text-gray-500")
            if scopes:
                ui.label("Esta lista sale del scope de los programas guardados. \"Borrar repo\" saca su carpeta "
                         "clonada y sus hallazgos, pero el repo sigue acá. Para vaciar la lista: \"Cerrar "
                         "programa\" (arriba, en 2).").classes("text-xs text-orange-8")
            tabla = ui.table(columns=COLUMNAS_REPOS, rows=panel.repos_para_run(scopes), row_key="clave",
                             selection="multiple", pagination=50) \
                .classes("w-full").props("dense flat wrap-cells").mark("tabla-repos")
            with ui.row().classes("items-center gap-3"):
                ui.button("Run", icon="play_arrow", on_click=lambda: run(tabla.selected)).mark("run")
                ui.button("Borrar repo", icon="delete", color="red", on_click=lambda: borrar_repo(tabla.selected)) \
                    .props("flat").mark("borrar-repo")
                ui.label().bind_text_from(tabla, "selected", lambda s: f"{len(s)} tildado(s)").classes("text-sm")
                # Flujo de a un repo: escanear y revisar con IA cada uno antes de pasar al siguiente
                casilla = ui.checkbox("Revisar con IA después de cada repo").bind_value(opciones_run, "revisar") \
                    .mark("run-revisar")
                ia_ok, ia_motivo = ia.disponible()
                if not ia_ok:
                    casilla.disable()
                    opciones_run["revisar"] = False
                    ui.label(f"(IA: {ia_motivo})").classes("text-xs text-orange-8")
            ui.label("Semgrep saltea ejemplos, docs y tests (casi nunca pagan). Recomendado: de a 1-3 repos.") \
                .classes("text-xs text-gray-500")
            # Batch Run: muchos repos solos, por tandas (chicos primero), con IA entre tandas
            with ui.row().classes("items-center gap-3"):
                ui.button("Batch Run", icon="playlist_play", color="deep-purple",
                          on_click=lambda: batch_run(tabla.selected)).mark("batch-run")
                ui.button("Todos los pendientes", icon="select_all",
                          on_click=lambda: batch_run(None)).props("outline").mark("batch-todos")
                ui.number("Repos por tanda", min=1, max=20, step=1, format="%d") \
                    .bind_value(opciones_batch, "tanda").classes("w-32").mark("batch-tanda")
                ui.number("Umbral MB (va solo)", min=1, step=10, format="%d") \
                    .bind_value(opciones_batch, "umbral").classes("w-40").mark("batch-umbral")
                ui.checkbox("Borrar clon si quedó sin confirmados").bind_value(opciones_batch, "borrar") \
                    .mark("batch-borrar")
            ui.label("Batch Run: tamaño según GitHub → de chico a grande, de a N por tanda; los que pasan el "
                     "umbral van solos al final; los que no pagan se saltean. Después de cada tanda, revisión IA "
                     "(bandeja principal). Se puede pausar y retomar (la cola queda en runa.db).") \
                .classes("text-xs text-gray-500")

    def _ocupado():
        if trabajos.GESTOR.ocupado:
            ui.notify("Hay un trabajo corriendo (Run / IA / reporte): esperá a que termine o cancelalo.",
                      type="warning")
            return True
        return False

    def _plan(funcion, *args, **kwargs):
        conexion = base.conectar(_RUTA_BASE)
        try:
            return funcion(conexion, *args, ruta_base=_RUTA_BASE, **kwargs)
        finally:
            conexion.close()

    def _ejecutar(plan):
        conexion = base.conectar(_RUTA_BASE)
        try:
            resultado = limpieza.ejecutar(conexion, plan)
        finally:
            conexion.close()
        ui.notify(limpieza.informe(resultado), multi_line=True, close_button=True,
                  type="negative" if resultado["fallos"] else "positive", timeout=0 if resultado["fallos"] else 8000)
        dibujar_programas()     # las otras pestañas se refrescan solas (miran la base cada pocos segundos)

    def cerrar(programa):
        """Cerrar programa: resumen ANTES de borrar + confirmación con un botón."""
        if _ocupado():
            return
        opciones = {"exportados": False}
        with ui.dialog() as dialogo, ui.card().classes("w-[40rem]"):
            ui.label(f"Cerrar programa {programa}").classes("text-lg font-medium")
            lbl = ui.label("").classes("text-sm whitespace-pre-wrap").mark("cerrar-resumen")

            def actualizar_resumen():
                lbl.text = limpieza.resumen(_plan(limpieza.plan_programa, programa, opciones["exportados"],
                                                  carpeta_assistant=_CARPETA_ASSISTANT))

            ui.checkbox(f"Borrar también los exportados en findings/{programa}/ del bug-bounty-assistant "
                        "y los reportes generados (report.md)", on_change=lambda _: actualizar_resumen()) \
                .bind_value(opciones, "exportados").mark("cerrar-exportados")
            ui.label("No se puede deshacer.").classes("text-sm")
            with ui.row().classes("w-full justify-end"):
                ui.button("Volver", on_click=dialogo.close).props("flat")

                def confirmar():
                    if _ocupado():
                        return
                    plan = _plan(limpieza.plan_programa, programa, opciones["exportados"],
                                 carpeta_assistant=_CARPETA_ASSISTANT)
                    dialogo.close()
                    _ejecutar(plan)

                ui.button("Cerrar programa", icon="delete_forever", color="red", on_click=confirmar) \
                    .mark("cerrar-confirmar")
            actualizar_resumen()
        dialogo.open()

    def borrar_repo(seleccion):
        """Borra UN repo: su carpeta clonada + sus hallazgos + su reporte HTML (sigue en el scope)."""
        if len(seleccion) != 1:
            ui.notify("Tildá exactamente UN repo para borrarlo.", type="warning")
            return
        if _ocupado():
            return
        owner, repo = seleccion[0]["owner"], seleccion[0]["repo"]
        plan = _plan(limpieza.plan_repo, owner, repo)
        with ui.dialog() as dialogo, ui.card():
            ui.label(f"¿Borrar el repo {owner}/{repo}?").classes("text-lg font-medium")
            ui.label(limpieza.resumen(plan)).classes("text-sm whitespace-pre-wrap").mark("borrar-repo-resumen")
            ui.label("Sigue en el scope del programa: lo podés volver a correr.").classes("text-xs text-gray-600")
            with ui.row().classes("w-full justify-end"):
                ui.button("Volver", on_click=dialogo.close).props("flat")
                ui.button("Borrar", icon="delete", color="red",
                          on_click=lambda: (dialogo.close(), None if _ocupado() else _ejecutar(plan))) \
                    .mark("borrar-repo-confirmar")
        dialogo.open()

    async def ver_repos_org(org):
        """Expandir una org: sus repos públicos (API de GitHub, sin forks ni archivados) para elegir."""
        ui.notify(f"Pidiendo a GitHub los repos de {org['owner']}...")
        try:
            repos = await nicegui_run.io_bound(github_org.listar_repos, org["owner"])
        except github_org.ErrorGitHub as error:
            ui.notify(str(error), type="negative", multi_line=True, timeout=0, close_button=True)
            return
        with ui.dialog() as dialogo, ui.card().classes("w-[60rem] max-w-full"):
            ui.label(f"Repos públicos de {org['owner']} ({len(repos)}, sin forks ni archivados)") \
                .classes("text-lg font-medium")
            ui.label(f"Los que agregues heredan el programa {org['programa']} y "
                     f"{'paga' if org['paga'] else 'NO paga'} de la organización. Para el alcance vale lo que "
                     "dice la org.").classes("text-xs text-gray-600")
            columnas = [{"name": c, "label": l, "field": c, "sortable": True, "align": "left"}
                        for c, l in (("nombre", "Repo"), ("lenguaje", "Lenguaje"), ("estrellas", "Estrellas"),
                                     ("ultimo_push", "Último push"), ("descripcion", "Descripción"))]
            tabla_org = ui.table(columns=columnas, rows=repos, row_key="nombre", selection="multiple",
                                 pagination=20).classes("w-full").props("dense flat wrap-cells").mark("tabla-org")
            with ui.row().classes("w-full justify-end items-center"):
                ui.label().bind_text_from(tabla_org, "selected", lambda s: f"{len(s)} elegido(s)").classes("text-sm")
                ui.button("Volver", on_click=dialogo.close).props("flat")

                def agregar():
                    if not tabla_org.selected:
                        ui.notify("Elegí al menos un repo.", type="warning")
                        return
                    conexion = base.conectar(_RUTA_BASE)
                    try:
                        n = base.agregar_repos_de_org(conexion, org["programa"], org["owner"],
                                                      [r["nombre"] for r in tabla_org.selected])
                    finally:
                        conexion.close()
                    dialogo.close()
                    ui.notify(f"{n} repo(s) de {org['owner']} agregados a Repos para escanear.", type="positive")
                    dibujar_programas()

                ui.button("Agregar a Repos para escanear", icon="add", on_click=agregar).mark("agregar-repos-org")
        dialogo.open()

    def run(seleccion):
        if not seleccion:
            ui.notify("Tildá al menos un repo.", type="warning")
            return
        repos = [(r["owner"], r["repo"]) for r in seleccion]
        no_pagan = [r["clave"] for r in seleccion if r["paga"] != "sí"]
        if len(repos) > MAX_REPOS_SIN_AVISO or no_pagan:
            # Muchos repos juntos = horas de Run; repos que no pagan = trabajo sin bounty: se confirma
            with ui.dialog() as dialogo, ui.card():
                ui.label(f"¿Correr {len(repos)} repos de una vez?" if len(repos) > MAX_REPOS_SIN_AVISO
                         else "¿Correr repos que no pagan?").classes("text-lg font-medium")
                if no_pagan:
                    ui.label(f"No pagan (eligible_for_bounty = false): {', '.join(no_pagan)}.") \
                        .classes("text-sm text-orange-8").mark("run-no-pagan")
                if len(repos) > MAX_REPOS_SIN_AVISO:
                    ui.label("Puede tardar horas (repos grandes como next.js tardan 15+ min cada uno) y mezcla "
                             f"muchos hallazgos. Recomendado: de a {MAX_REPOS_SIN_AVISO} o menos, y revisar con IA "
                             "cada uno.").classes("text-sm")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Volver", on_click=dialogo.close).props("flat")
                    ui.button("Correr igual", color="orange",
                              on_click=lambda: (dialogo.close(), lanzar_run(repos))).mark("run-igual")
            dialogo.open()
            return
        lanzar_run(repos)

    def lanzar_run(repos):
        revisar = bool(opciones_run["revisar"])
        nombre = f"Run: {len(repos)} repo(s)" + (" + IA" if revisar else "")
        ruta_base = _RUTA_BASE
        try:
            trabajos.GESTOR.lanzar(nombre, lambda ctx: corrida.correr(ctx, repos, ruta_base, revisar=revisar))
        except trabajos.Ocupado as error:
            ui.notify(str(error), type="warning")
            return
        ui.notify(f"{nombre} arrancó. Mirá el log abajo.")

    def batch_run(seleccion):
        """Batch Run con los tildados (o, con None, todos los que pagan y nunca se escanearon)."""
        if _ocupado():
            return
        if seleccion is None:
            elegidos = batch.no_escaneados(panel.repos_para_run(_leer_scopes()), set(panel.repos_de(_leer())))
            if not elegidos:
                ui.notify("No hay repos pendientes: todos los que pagan ya están clonados o escaneados.",
                          type="warning")
                return
        elif not seleccion:
            ui.notify("Tildá al menos un repo (o usá «Todos los pendientes»).", type="warning")
            return
        else:
            elegidos = list(seleccion)
        with _con() as conexion:
            sin_terminar = batch.pendientes(batch.leer_cola(conexion))
        if not sin_terminar:
            armar_y_lanzar(elegidos)
            return
        with ui.dialog() as dialogo, ui.card():
            ui.label(f"Hay una cola sin terminar ({len(sin_terminar)} repo(s)).").classes("text-lg font-medium")
            ui.label(f"¿La reemplazo por estos {len(elegidos)}? Lo ya escaneado sigue en la base. "
                     "Si no, usá Retomar en el panel Batch Run.").classes("text-sm")
            with ui.row().classes("w-full justify-end"):
                ui.button("Volver", on_click=dialogo.close).props("flat")
                ui.button("Reemplazar", color="orange",
                          on_click=lambda: (dialogo.close(), armar_y_lanzar(elegidos))).mark("batch-reemplazar")
        dialogo.open()

    def armar_y_lanzar(elegidos):
        with _con() as conexion:
            n = batch.armar_cola(conexion, elegidos)
        saltados = len(elegidos) - n
        if not n:
            ui.notify("Ninguno de esos repos paga (eligible_for_bounty = false): no hay nada para correr.",
                      type="warning")
            return
        if saltados:
            ui.notify(f"{saltados} repo(s) no pagan: quedan salteados.", type="info")
        _lanzar_batch()

    dibujar_programas()
    ui.label("Batch Run").classes("text-lg font-medium mt-4")
    _panel_batch()
    ui.label("Progreso").classes("text-lg font-medium mt-4")
    _panel_trabajo()


# ---------------------------------------------------------------- Batch Run (runa/batch.py)

# Opciones del Batch Run: compartidas por toda la web (Retomar usa las mismas)
_OPCIONES_BATCH = {"tanda": TANDA_TAMANO, "umbral": TANDA_UMBRAL_MB, "borrar": False}

COLUMNAS_COLA = [
    {"name": "tanda", "label": "Tanda", "field": "tanda", "align": "left"},
    {"name": "clave", "label": "Repo", "field": "clave", "align": "left"},
    {"name": "tamano", "label": "Tamaño", "field": "tamano", "align": "left"},
    {"name": "estado", "label": "Estado", "field": "estado", "align": "left"},
    {"name": "motivo", "label": "Motivo / resultado", "field": "motivo", "align": "left",
     "style": "white-space: normal; max-width: 480px"},
]
COLORES_COLA = {"pendiente": "blue-grey-5", "clonando": "blue-6", "escaneando": "blue-8",
                "escaneado": "indigo-6", "revisando-ia": "deep-purple-6", "listo": "green-7",
                "error": "red-7", "salteado": "grey-5", "pausado": "orange-8"}


class _con:
    """`with _con() as conexion:` conexión corta a la base de la web."""

    def __enter__(self):
        self.conexion = base.conectar(_RUTA_BASE)
        return self.conexion

    def __exit__(self, *_):
        self.conexion.close()


def _trabajo_batch():
    t = trabajos.GESTOR.actual
    return t if t is not None and t.nombre == batch.NOMBRE_TRABAJO else None


def _lanzar_batch():
    """Arranca (o retoma) el Batch Run con la cola que está en runa.db."""
    revisar, ia_motivo = ia.disponible()
    o = dict(_OPCIONES_BATCH)
    ruta_base = _RUTA_BASE
    try:
        trabajos.GESTOR.lanzar(batch.NOMBRE_TRABAJO, lambda ctx: batch.correr(
            ctx, ruta_base, revisar=revisar, borrar_sin_confirmados=bool(o["borrar"]),
            tamano_tanda=int(o["tanda"] or TANDA_TAMANO), umbral_mb=float(o["umbral"] or TANDA_UMBRAL_MB)))
    except trabajos.Ocupado as error:
        ui.notify(str(error), type="warning")
        return
    if not revisar:
        ui.notify(f"Sin IA: el batch solo escanea ({ia_motivo}).", type="warning")
    ui.notify("Batch Run arrancó. Mirá el panel Batch Run.")


def _panel_batch():
    """Contador + tanda/repo/paso actual + cola + 🟢 confirmados + log corto, con Pausar / Retomar / Cancelar."""
    with ui.card().classes("w-full"):
        with ui.row().classes("w-full items-center"):
            lbl_contador = ui.label("").classes("text-base font-medium").mark("batch-contador")
            ui.space()
            ui.button("Pausar", icon="pause", on_click=lambda: pausar()).props("flat").mark("batch-pausar")
            ui.button("Retomar", icon="play_arrow", on_click=lambda: retomar()).props("flat").mark("batch-retomar")
            ui.button("Cancelar", icon="stop", color="red", on_click=lambda: cancelar()).props("flat") \
                .mark("batch-cancelar")
        lbl_paso = ui.label("").classes("text-sm").mark("batch-paso")
        tabla = ui.table(columns=COLUMNAS_COLA, rows=[], row_key="clave", pagination=20) \
            .classes("w-full").props("dense flat wrap-cells").mark("tabla-cola")
        tabla.add_slot("body-cell-estado", """
            <q-td :props="props">
              <q-badge :color="%s[props.value] || 'grey-8'" :label="props.value" />
            </q-td>""" % str(COLORES_COLA).replace('"', "'"))
        caja_verdes = ui.column().classes("w-full gap-1").mark("batch-verdes")
        with ui.scroll_area().classes("w-full h-40 border rounded bg-gray-900"):
            log = ui.label("").classes(TEXTO_MONO + " text-green-200").mark("batch-log")
    huella = {"filas": None, "verdes": None}

    def refrescar():
        with _con() as conexion:
            filas = batch.leer_cola(conexion)
            cuenta = batch.contador(conexion)
        lbl_contador.text = batch.texto_contador(cuenta) if filas else "Batch Run: todavía no hay cola."
        t = _trabajo_batch()
        quedan = len(batch.pendientes(filas))
        if t is not None and t.activo:
            paso = t.progreso[2] if t.progreso else "preparando"
            lbl_paso.text = f"Corriendo · {paso} · {t.duracion()}"
        else:
            lbl_paso.text = f"Parado: {quedan} repo(s) sin terminar → Retomar." if quedan else ""
        if t is not None:
            texto = "\n".join(t.texto_log().splitlines()[-15:])
            if log.text != texto:
                log.text = texto
        filas_tabla = [{"tanda": f["tanda"] or "", "clave": f["clave"], "tamano": batch.texto_tamano(f["tamano_kb"]),
                        "estado": f["estado"], "motivo": f["motivo"]} for f in filas]
        if filas_tabla != huella["filas"]:
            huella["filas"] = filas_tabla
            tabla.rows = filas_tabla
            tabla.update()
        verdes = [(h["id"], h["archivo"], h["linea"]) for h in cuenta["confirmados"]]
        if verdes != huella["verdes"]:
            huella["verdes"] = verdes
            caja_verdes.clear()
            with caja_verdes:
                if cuenta["confirmados"]:
                    ui.label("🟢 Confirmados (reales y reportables)").classes("text-sm font-bold text-green-8")
                for h in cuenta["confirmados"]:
                    # Texto del repo escaneado: solo como texto de link/label, nunca HTML
                    with ui.row().classes("items-center gap-2"):
                        ui.badge("🟢 confirmado", color="green-7")
                        ui.link(f"{batch.carpeta_de_origen(h)} · {h['archivo']}:{h['linea']} · {h['categoria']}",
                                batch.enlace(h), new_tab=True).classes("text-sm")
                        ui.label(f"{h['severidad']} · id {h['id']}").classes("text-xs text-gray-500")

    def pausar():
        t = _trabajo_batch()
        if t is None or not t.activo:
            ui.notify("El Batch Run no está corriendo.", type="warning")
            return
        t.cancelar("pausa")
        ui.notify("Pausando: corta el paso actual; Retomar sigue desde ahí.")

    def retomar():
        if trabajos.GESTOR.ocupado:
            ui.notify("Hay un trabajo corriendo: esperá a que termine o pausalo.", type="warning")
            return
        with _con() as conexion:
            quedan = batch.pendientes(batch.leer_cola(conexion))
        if not quedan:
            ui.notify("No hay nada para retomar: la cola está terminada (o vacía).", type="warning")
            return
        _lanzar_batch()

    def cancelar():
        t = _trabajo_batch()
        if t is not None and t.activo:
            t.cancelar()
            ui.notify("Cancelando el Batch Run: lo que no terminó queda salteado.")
            return
        with _con() as conexion:
            n = batch.cancelar_cola(conexion)
        ui.notify(f"Cola cancelada: {n} repo(s) quedan salteados." if n else "No hay nada para cancelar.")

    refrescar()
    ui.timer(2.0, refrescar)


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


def _generar_reporte():
    """Botón "Generar reporte" (6d): exporta (Fase 5) + report-builder del assistant con claude -p."""
    with ui.card().classes("w-full"):
        ui.label("Generar reporte para HackerOne").classes("text-lg font-medium")
        ui.label("Exporta los confirmados del programa (dentro de su scope) al bug-bounty-assistant y "
                 "su skill report-builder redacta un report.md por hallazgo. Nunca envía nada: lo revisás vos."
                 ).classes("text-sm text-gray-600")
        opciones = reportar.programas_assistant(_CARPETA_ASSISTANT, list(_leer_scopes()))
        with ui.row().classes("items-center gap-4"):
            f_prog = ui.select(opciones, value=opciones[0] if opciones else None, label="Programa (CSV de runa o scope del assistant)") \
                .classes("min-w-64").mark("reporte-programa")
            f_rehacer = ui.checkbox("rehacer los que ya tienen report.md").mark("reporte-rehacer")
            hay_claude = ia.ruta_claude() is not None
            texto = "Generar reporte" if hay_claude else f"Generar reporte: {ia.MENSAJE_SIN_CLAUDE}"
            boton = ui.button(texto, icon="description").mark("generar-reporte")
            if not hay_claude:
                boton.disable()
                ui.label(f"No encuentro `claude` en el PATH: {ia.MENSAJE_SIN_CLAUDE} "
                         "(runa exportar + /report-builder en el assistant).").classes("text-sm text-orange-8") \
                    .mark("sin-claude-reporte")
        if not opciones:
            ui.label("No hay programas: subí el CSV de HackerOne en Scope + Run (o cargá un "
                     "scope/<programa>.scope.json en el assistant).") \
                .classes("text-sm text-gray-500")

    def generar():
        programa, rehacer = f_prog.value, bool(f_rehacer.value)
        if not programa:
            ui.notify("Elegí un programa.", type="warning")
            return
        ruta_base, assistant = _RUTA_BASE, _CARPETA_ASSISTANT
        nombre = f"Generar reporte: {programa}"
        try:
            trabajos.GESTOR.lanzar(nombre, lambda ctx: reportar.generar(
                ctx, programa, rehacer=rehacer, ruta_base=ruta_base, carpeta_assistant=assistant))
        except trabajos.Ocupado as error:
            ui.notify(str(error), type="warning")
            return
        ui.notify(f"{nombre} arrancó. El log está abajo; los report.md aparecen solos en la lista.")

    boton.on_click(generar)


def _pestana_reportes():
    _generar_reporte()
    with ui.expansion("Trabajo en segundo plano (Run / IA / reporte)", value=True).classes("w-full"):
        _panel_trabajo()
    contenedor = ui.column().classes("w-full gap-4 mt-2")
    huella = {"valor": None}

    def estado_actual():
        return (tuple(p.name for p in panel.CARPETA_REPORTES.glob("*.html")) if panel.CARPETA_REPORTES.is_dir() else (),
                tuple((i["programa"], i["id"], i["report_md"]) for i in panel.findings_exportados(_CARPETA_ASSISTANT)))

    def recargar_si_cambio():
        # Cuando el report-builder termina, el report.md aparece sin tocar nada
        if estado_actual() != huella["valor"]:
            dibujar()

    def dibujar():
        huella["valor"] = estado_actual()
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
    ui.timer(3.0, recargar_si_cambio)


# ---------------------------------------------------------------- página y arranque

# Colores fijos claros (bg-*-50, text-gray-*) que en modo oscuro quedarían ilegibles.
# Quasar marca el <body> con .body--dark cuando el modo oscuro está activo.
CSS_OSCURO = """
.body--dark .bg-gray-50  { background-color: #1e1e1e !important; }
.body--dark .bg-amber-50 { background-color: #3a3220 !important; }
.body--dark .bg-blue-50  { background-color: #1c2a3a !important; }
.body--dark .text-gray-500, .body--dark .text-gray-600 { color: #a0a0a0 !important; }
.body--dark .text-gray-700 { color: #c8c8c8 !important; }
"""


def raiz():
    """La página principal (NiceGUI 3: se pasa a ui.run; así también la usan los tests)."""
    ui.add_css(CSS_OSCURO)
    # Modo oscuro: se recuerda entre visitas (app.storage.general -> .nicegui/, fuera de git)
    oscuro = ui.dark_mode(value=bool(app.storage.general.get("modo_oscuro", False)))
    with ui.header().classes("py-1 items-center"):
        ui.label("runa").classes("text-xl font-bold")
        with ui.tabs().props("align=left") as pestanas:
            ui.tab("hallazgos", "Hallazgos")
            ui.tab("scope", "Scope + Run")
            ui.tab("reportes", "Mis reportes")
        ui.space()
        ui.label().bind_text_from(_MOTOR_VISIBLE, "texto").classes("text-xs opacity-80").mark("motor-ia-actual")
        ui.button(icon="settings", on_click=lambda: dialogo.open()).props("flat round color=white") \
            .tooltip("Configuración").mark("configuracion")
    dialogo = _dialogo_configuracion(oscuro)
    with ui.tab_panels(pestanas, value="hallazgos").classes("w-full"):
        with ui.tab_panel("hallazgos"):
            _pestana_hallazgos()
        with ui.tab_panel("scope"):
            _pestana_scope()
        with ui.tab_panel("reportes"):
            _pestana_reportes()


# Lo que muestra el encabezado ("IA: local"); se actualiza al cambiar el motor en la tuerca
_MOTOR_VISIBLE = {"texto": ""}


def _texto_motor():
    return "IA: " + ("modelo local" if ia.motor() == "local" else "Claude")


def _dialogo_configuracion(oscuro):
    """La tuerca: modo oscuro (app.storage.general, solo de la web) y motor de la IA
    (datos/preferencias.json: lo respetan también el Run y el Batch Run). Los dos se recuerdan."""
    _MOTOR_VISIBLE["texto"] = _texto_motor()

    def cambiar_modo(e):
        oscuro.value = e.value
        app.storage.general["modo_oscuro"] = bool(e.value)

    def cambiar_motor(e):
        if e.value == ia.motor():
            return
        preferencias.guardar_motor_ia(e.value)
        _MOTOR_VISIBLE["texto"] = _texto_motor()
        ok, motivo = ia.disponible()
        aviso = "" if ok else f" Ojo: {motivo}."
        ui.notify(f"Motor de IA: {preferencias.MOTORES[e.value]}. Guardado.{aviso} Recargá la página "
                  "para que los botones de IA lo tomen.", type="positive" if ok else "warning", multi_line=True)

    with ui.dialog() as dialogo, ui.card().classes("min-w-96"):
        ui.label("Configuración").classes("text-lg font-bold")
        ui.switch("Modo oscuro", value=oscuro.value, on_change=cambiar_modo).mark("modo-oscuro")
        ui.separator()
        ui.label("Motor de la IA (Revisar con IA, Run y Batch Run)").classes("text-sm font-medium")
        ui.radio(preferencias.MOTORES, value=ia.motor(), on_change=cambiar_motor).mark("motor-ia")
        ui.label("Local: Ollama en esta PC, sin gastar cuota (más lento; mirá los confirmados antes de "
                 "exportar). Claude: la skill revisar-hallazgos con tu suscripción. "
                 "\"Generar reporte\" usa siempre Claude.").classes("text-xs text-gray-500")
        with ui.row().classes("w-full justify-end"):
            ui.button("Cerrar", on_click=dialogo.close).props("flat")
    return dialogo


def iniciar(ruta_base=None, puerto=PUERTO_WEB, abrir=True):
    """Arranca la web en http://127.0.0.1:<puerto>. Solo localhost, a propósito."""
    global _RUTA_BASE
    _RUTA_BASE = ruta_base
    panel.CARPETA_REPORTES.mkdir(parents=True, exist_ok=True)
    # Los reportes HTML de runa (sin JS, todo escapado) se sirven para abrirlos con un click
    app.add_static_files("/reportes", str(Path(panel.CARPETA_REPORTES)))
    ui.run(raiz, host="127.0.0.1", port=puerto, title="runa", reload=False, show=abrir,
           favicon="🔎")
