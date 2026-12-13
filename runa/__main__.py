"""Comandos de runa (o:  python -m runa ...)

    runa <carpeta>                         escanea con Semgrep, guarda en SQLite y arma el reporte
    runa listar [--estado X] [--severidad Y] [--repo R]
                                           muestra los hallazgos con su id y estado
    runa marcar <id> [<id>...] --estado E [--severidad S] [--nota "texto"]
                                           cambia estado / severidad / nota_ia
    runa reporte [--ocultar-fp] ...        regenera el reporte HTML desde la base y lo abre
    runa contexto [--estado nuevo] ...     hallazgos + código alrededor, para la revisión IA (Fase 4)
    runa aplicar <revision.json>           aplica las decisiones de la revisión IA a la base
    runa revisar [--repo R] [--modelo M]   revisión IA con el modelo LOCAL (Ollama), sin gastar cuota de Claude
    runa exportar --programa P [--repo R]  confirmados -> findings/<P>/ del bug-bounty-assistant
    runa web [--puerto N] [--no-abrir]     web local (NiceGUI) en 127.0.0.1, misma base
    runa org --programa P [--org O [--agregar a,b | --todos]]
                                           expandir una organización del scope: elegir sus repos
    runa reglas [--silenciar X | --reactivar X]
                                           estadísticas por regla (% falsos positivos) y silenciado
"""

import argparse
import json
import sys
import webbrowser

from runa import bandejas, base, contexto, escaneo, exportar, hallazgos, reporte, scope_h1
from runa.config import EXCLUIR_RUIDO

SUBCOMANDOS = ("listar", "marcar", "reporte", "contexto", "aplicar", "revisar", "exportar", "web", "borrar", "reglas",
              "org")


def _consola_utf8():
    """Que los acentos se vean bien en la consola de Windows."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _abrir(ruta):
    """Abre el reporte en el navegador por defecto (es un archivo local, sin servidor)."""
    webbrowser.open(ruta.resolve().as_uri())


def _lista_de(texto):
    """'alta,media' -> ['alta', 'media'];  None -> None (sin filtro)."""
    return [t.strip() for t in texto.split(",") if t.strip()] if texto else None


def _arg_bandeja(parser, por_defecto, para_que):
    parser.add_argument("--bandeja", choices=bandejas.BANDEJAS, default=por_defecto,
                        help=f"principal / secundaria / todas (por defecto: {por_defecto}). {para_que}")


def _validar(valores, permitidos, que):
    """Corta con un mensaje claro si un filtro tiene un valor que no existe."""
    for v in valores or []:
        if v not in permitidos:
            raise SystemExit(f"ERROR: {que} '{v}' no válido. Opciones: {', '.join(permitidos)}")


# ---------------------------------------------------------------- escanear

def comando_escanear(argumentos):
    parser = argparse.ArgumentParser(prog="runa", description="SAST para bug bounty (hackhive).",
                                     epilog="Otros comandos: runa listar | runa marcar | runa reporte")
    parser.add_argument("carpeta", help="carpeta o repo a escanear")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    parser.add_argument("--origen", help="nombre para origen_repo (por defecto: carpeta@commit)")
    parser.add_argument("--abrir", action="store_true", help="abrir el reporte al terminar")
    parser.add_argument("--ocultar-fp", action="store_true", help="el reporte sin falsos positivos ni no-paga")
    parser.add_argument("--todo", action="store_true",
                        help="escanear también ejemplos, docs y tests (por defecto se saltean: "
                             + ", ".join(EXCLUIR_RUIDO) + ")")
    args = parser.parse_args(argumentos)

    origen = args.origen or escaneo.origen_de(args.carpeta)
    print(f"runa: escaneando {args.carpeta} ({origen}) con Semgrep... (puede tardar)")
    if not args.todo:
        print("  (salteando ejemplos, docs y tests; usá --todo para escanear todo)")
    try:
        salida = escaneo.correr_semgrep(args.carpeta, excluir=() if args.todo else None)
    except escaneo.ErrorEscaneo as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    # Errores de Semgrep que no frenan el escaneo (ej: un archivo que no pudo parsear)
    for e in salida.get("errors", []):
        print(f"  aviso de Semgrep: {str(e.get('message', e))[:200]}", file=sys.stderr)

    lista = hallazgos.hallazgos_de(salida, args.carpeta, origen)
    conexion = base.conectar(args.base)
    try:
        nuevos, actualizados = base.guardar(conexion, lista)
        # Lo que se muestra sale de la BASE (no de `lista`): así se ven el estado y la
        # nota_ia que ya estaban guardados de antes.
        guardados = bandejas.anotar(conexion, base.listar(conexion, origen))
    finally:
        conexion.close()

    disparos = len(salida.get("results", []))
    print(f"\nSemgrep disparó {disparos} reglas -> {len(lista)} hallazgos "
          f"(deduplicados por archivo + líneas). Nuevos: {nuevos}, ya conocidos: {actualizados}.\n")
    _imprimir_tabla(guardados)

    ocultos = 0
    if args.ocultar_fp:
        guardados, ocultos = reporte.sin_falsos_positivos(guardados)
    para_reporte = bandejas.filtrar(guardados, bandejas.PRINCIPAL)
    secundarios = len(guardados) - len(para_reporte)
    if secundarios:
        print(f"\n  {secundarios} en la bandeja secundaria (audit / confianza LOW / reglas silenciadas): "
              "el reporte muestra la principal. Todo: runa reporte --bandeja todas")
    ruta = reporte.escribir(para_reporte, nombre_repo=origen, ocultos=ocultos, secundarios=secundarios)
    print(f"\nBase:    {args.base or base.RUTA_BASE}")
    print(f"Reporte: {ruta}")
    if args.abrir:
        _abrir(ruta)
    return 0


# ---------------------------------------------------------------- listar

def _imprimir_tabla(filas):
    """Tabla de consola: id, severidad, estado, archivo:línea, categoría."""
    if not filas:
        print("  (no hay hallazgos con esos filtros)")
        return
    print(f"  {'id':<12}  {'severidad':<9}  {'estado':<14}  {'bandeja':<10}  {'dónde':<26}  categoría")
    print(f"  {'-' * 12}  {'-' * 9}  {'-' * 14}  {'-' * 10}  {'-' * 26}  {'-' * 20}")
    for h in filas:
        donde = f"{h['archivo']}:{h['linea']}"
        print(f"  {h['id']:<12}  {h['severidad']:<9}  {h['estado']:<14}  {h.get('bandeja', ''):<10}  "
              f"{donde:<26}  {h['categoria']}")


def comando_listar(argumentos):
    parser = argparse.ArgumentParser(prog="runa listar",
                                     description="Muestra los hallazgos guardados, con su id y estado.")
    parser.add_argument("--repo", help="solo este repo (nombre de carpeta)")
    parser.add_argument("--estado", help=f"filtrar por estado (uno o varios con coma): {', '.join(base.ESTADOS)}")
    parser.add_argument("--severidad", help="filtrar por severidad (uno o varios con coma): "
                                            + ", ".join(hallazgos.SEVERIDADES))
    _arg_bandeja(parser, bandejas.TODAS, "")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    estados, severidades = _lista_de(args.estado), _lista_de(args.severidad)
    _validar(estados, base.ESTADOS, "estado")
    _validar(severidades, hallazgos.SEVERIDADES, "severidad")

    conexion = base.conectar(args.base)
    try:
        filas, fuera = bandejas.listar(conexion, args.repo, estados, severidades, args.bandeja)
    finally:
        conexion.close()
    _imprimir_tabla(filas)
    extra = f" (+{fuera} en la otra bandeja: --bandeja todas)" if fuera else ""
    print(f"\n  {len(filas)} hallazgo(s){extra}. Para marcar: runa marcar <id> --estado falso-positivo")
    return 0


# ---------------------------------------------------------------- marcar

def comando_marcar(argumentos):
    parser = argparse.ArgumentParser(
        prog="runa marcar",
        description="Cambia estado, severidad y/o nota_ia de uno o varios hallazgos. Alcanza "
                    "con los primeros caracteres del id (mínimo 4) si no se repiten.")
    parser.add_argument("ids", nargs="+", help="id(s) del hallazgo (ver: runa listar)")
    parser.add_argument("--estado", choices=base.ESTADOS, help="estado nuevo")
    parser.add_argument("--severidad", choices=base.SEVERIDADES,
                        help="ajustar la severidad (queda fija aunque re-escanees)")
    parser.add_argument("--nota", help="texto para nota_ia (para notas largas, mejor: runa aplicar)")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)
    if args.estado is None and args.severidad is None and args.nota is None:
        parser.error("pasá al menos --estado, --severidad o --nota")

    conexion = base.conectar(args.base)
    errores = 0
    try:
        for id_o_prefijo in args.ids:
            try:
                id_completo, anterior = base.marcar(conexion, id_o_prefijo, args.estado,
                                                    args.nota, args.severidad)
                print(f"  {id_completo}: {_cambios(anterior, args.estado, args.severidad, args.nota)}")
            except base.ErrorMarcar as error:
                print(f"  ERROR: {error}", file=sys.stderr)
                errores += 1
    finally:
        conexion.close()
    return 1 if errores else 0


def _cambios(anterior, estado, severidad, nota):
    """Texto corto de lo que cambió, ej: 'nuevo -> confirmado, alta -> crítica, nota ok'."""
    partes = []
    if estado is not None:
        partes.append(f"{anterior['estado']} -> {estado}")
    if severidad is not None:
        partes.append(f"{anterior['severidad']} -> {severidad}")
    if nota is not None:
        partes.append("nota guardada")
    return ", ".join(partes)


# ---------------------------------------------------------------- contexto (Fase 4)

def comando_contexto(argumentos):
    parser = argparse.ArgumentParser(
        prog="runa contexto",
        description="Muestra los hallazgos con el código de alrededor, para que Claude Code los revise.")
    parser.add_argument("--estado", default="nuevo", help="qué estados mostrar (con coma). Por defecto: nuevo")
    parser.add_argument("--repo", help="solo este repo (nombre de carpeta)")
    parser.add_argument("--severidad", help="solo estas severidades (con coma)")
    parser.add_argument("--id", help="solo este hallazgo (id o comienzo del id)")
    _arg_bandeja(parser, bandejas.PRINCIPAL, "La revisión IA toma la principal; --bandeja todas incluye "
                                            "la secundaria (audit, confianza LOW, reglas silenciadas).")
    parser.add_argument("--alrededor", type=int, default=contexto.LINEAS_ALREDEDOR,
                        help=f"líneas de código arriba y abajo (por defecto {contexto.LINEAS_ALREDEDOR})")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    estados, severidades = _lista_de(args.estado), _lista_de(args.severidad)
    _validar(estados, base.ESTADOS, "estado")
    _validar(severidades, hallazgos.SEVERIDADES, "severidad")

    conexion = base.conectar(args.base)
    try:
        if args.id:
            try:
                id_completo = base.buscar_id(conexion, args.id)
            except base.ErrorMarcar as error:
                print(f"ERROR: {error}", file=sys.stderr)
                return 1
            # Un id pedido a mano se muestra siempre, sea de la bandeja que sea
            filas = bandejas.anotar(conexion, [f for f in base.listar(conexion) if f["id"] == id_completo])
            fuera = 0
        else:
            filas, fuera = bandejas.listar(conexion, args.repo, estados, severidades, args.bandeja)
        # Alcance de cada repo según los CSV de HackerOne importados (Fase 6c)
        scopes = base.scopes_por_programa(conexion)
    finally:
        conexion.close()
    alcance = {}
    for h in filas:
        repo = (h.get("origen_repo") or "").split("@")[0]
        if repo not in alcance:
            alcance[repo] = scope_h1.instrucciones_de(repo, scopes)
    print(contexto.armar(filas, args.alrededor, alcance, fuera_de_bandeja=fuera, bandeja=args.bandeja))
    return 0


# ---------------------------------------------------------------- aplicar (Fase 4)

def comando_aplicar(argumentos):
    parser = argparse.ArgumentParser(
        prog="runa aplicar",
        description="Aplica un archivo JSON con decisiones de revisión: "
                    '[{"id": "...", "estado": "confirmado", "severidad": "crítica", "nota": "..."}]')
    parser.add_argument("archivo", help="ruta del .json (ej: datos/revisiones/revision.json)")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    try:
        with open(args.archivo, encoding="utf-8") as f:
            decisiones = json.load(f)
    except (OSError, json.JSONDecodeError) as error:
        print(f"ERROR: no pude leer {args.archivo}: {error}", file=sys.stderr)
        return 2
    if not isinstance(decisiones, list):
        print("ERROR: el JSON tiene que ser una lista de decisiones [ {...}, {...} ]", file=sys.stderr)
        return 2

    conexion = base.conectar(args.base)
    errores = 0
    try:
        for i, d in enumerate(decisiones, start=1):
            if not isinstance(d, dict) or not d.get("id"):
                print(f"  ERROR en la decisión {i}: falta el id", file=sys.stderr)
                errores += 1
                continue
            try:
                id_completo, anterior = base.marcar(conexion, d["id"], d.get("estado"),
                                                    d.get("nota"), d.get("severidad"))
                print(f"  {id_completo}: {_cambios(anterior, d.get('estado'), d.get('severidad'), d.get('nota'))}")
            except base.ErrorMarcar as error:
                print(f"  ERROR en la decisión {i} ({d['id']}): {error}", file=sys.stderr)
                errores += 1
    finally:
        conexion.close()
    print(f"\n  {len(decisiones) - errores} aplicada(s), {errores} con error.")
    return 1 if errores else 0


# ---------------------------------------------------------------- revisar con IA local

class _ConsolaCtx:
    """Lo mínimo de trabajos.Contexto para correr ia_local.revisar desde la consola (Ctrl+C corta)."""

    def log(self, texto):
        print(texto, flush=True)

    def chequear(self):
        pass


def comando_revisar(argumentos):
    from runa import config, ia_local
    parser = argparse.ArgumentParser(
        prog="runa revisar",
        description="Revisión IA de los hallazgos 'nuevo' con un modelo LOCAL de Ollama (no usa la cuota "
                    "de Claude). Marca estado + nota_ia igual que /revisar-hallazgos.")
    parser.add_argument("--repo", help="solo los hallazgos de este repo (nombre de carpeta)")
    parser.add_argument("--severidad", help="ej: crítica,alta")
    parser.add_argument("--id", help="solo estos ids (o comienzos), separados por coma")
    _arg_bandeja(parser, bandejas.PRINCIPAL, "La secundaria es el ruido (audit, LOW, silenciadas).")
    parser.add_argument("--modelo", default=config.MODELO_LOCAL,
                        help=f"modelo de Ollama (por defecto {config.MODELO_LOCAL})")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    severidades = _lista_de(args.severidad)
    _validar(severidades, hallazgos.SEVERIDADES, "severidad")
    ok, motivo = ia_local.disponible(args.modelo)
    if not ok:
        print(f"ERROR: IA local: {motivo}.", file=sys.stderr)
        return 2
    try:
        resumen = ia_local.revisar(_ConsolaCtx(), args.repo, severidades, args.base, args.bandeja,
                                   modelo=args.modelo, ids=_lista_de(args.id))
    except ia_local.ErrorIALocal as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCortado. Lo ya revisado quedó guardado en la base.", file=sys.stderr)
        return 130
    return 0


# ---------------------------------------------------------------- exportar (Fase 5)

def comando_exportar(argumentos):
    parser = argparse.ArgumentParser(
        prog="runa exportar",
        description="Exporta los hallazgos CONFIRMADOS a findings/<programa>/ del bug-bounty-assistant "
                    "(formato de su report-builder). Solo repos que estén en su scope.")
    parser.add_argument("--programa", required=True,
                        help="nombre del programa (tiene que existir scope/<programa>.scope.json)")
    parser.add_argument("--repo", help="solo los hallazgos de este repo (nombre de carpeta)")
    parser.add_argument("--assistant", help=f"carpeta del bug-bounty-assistant (por defecto {exportar.CARPETA_ASSISTANT})")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    conexion = base.conectar(args.base)
    try:
        resultado = exportar.exportar(conexion, args.programa, args.repo, args.assistant)
    except exportar.ErrorExportar as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    finally:
        conexion.close()

    for id_, carpeta in resultado["exportados"]:
        print(f"  {id_}: exportado -> {carpeta}")
    for id_, motivo in resultado["saltados"]:
        print(f"  {id_}: NO exportado ({motivo})", file=sys.stderr)
    print(f"\n  {len(resultado['exportados'])} exportado(s), {len(resultado['saltados'])} fuera de scope.")
    if not resultado["exportados"] and not resultado["saltados"]:
        print("  No hay hallazgos confirmados con esos filtros (marcá con: runa marcar <id> --estado confirmado).")
    elif resultado["exportados"]:
        print(f"  Siguiente paso: en el bug-bounty-assistant, correr report-builder sobre {resultado['carpeta']}")
    return 0


# ---------------------------------------------------------------- web (Fase 6)

def comando_web(argumentos):
    from runa.config import PUERTO_WEB
    parser = argparse.ArgumentParser(prog="runa web",
                                     description="Web local de runa (solo 127.0.0.1), con la misma base que la consola.")
    parser.add_argument("--puerto", type=int, default=PUERTO_WEB, help=f"puerto (por defecto {PUERTO_WEB})")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    parser.add_argument("--no-abrir", action="store_true", help="no abrir el navegador")
    args = parser.parse_args(argumentos)
    # Se importa recién acá: el resto de los comandos no necesita NiceGUI
    from runa import web
    print(f"runa web: http://127.0.0.1:{args.puerto}  (Ctrl+C para cerrar)")
    web.iniciar(args.base, args.puerto, abrir=not args.no_abrir)
    return 0


# ---------------------------------------------------------------- reporte

def comando_reporte(argumentos):
    parser = argparse.ArgumentParser(prog="runa reporte",
                                     description="Genera el reporte HTML desde la base (sin escanear).")
    parser.add_argument("--repo", help="solo los hallazgos de este repo (nombre de carpeta)")
    parser.add_argument("--ocultar-fp", action="store_true",
                        help="no mostrar los falso-positivo ni los no-paga (siguen en la base)")
    parser.add_argument("--estado", help="solo estos estados (con coma)")
    parser.add_argument("--severidad", help="solo estas severidades (con coma)")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    _arg_bandeja(parser, bandejas.PRINCIPAL, "")
    parser.add_argument("--salida", help="ruta del .html (por defecto reportes/runa-<repo>.html)")
    parser.add_argument("--no-abrir", action="store_true", help="no abrir el navegador")
    args = parser.parse_args(argumentos)

    estados, severidades = _lista_de(args.estado), _lista_de(args.severidad)
    _validar(estados, base.ESTADOS, "estado")
    _validar(severidades, hallazgos.SEVERIDADES, "severidad")

    conexion = base.conectar(args.base)
    try:
        lista, secundarios = bandejas.listar(conexion, args.repo, estados, severidades, args.bandeja)
    finally:
        conexion.close()

    ocultos = 0
    if args.ocultar_fp:
        lista, ocultos = reporte.sin_falsos_positivos(lista)

    ruta = reporte.escribir(lista, ruta=args.salida, nombre_repo=args.repo, ocultos=ocultos,
                            secundarios=secundarios, bandeja=args.bandeja)
    extra = f" ({ocultos} oculto(s) (falso-positivo / no-paga))" if ocultos else ""
    if secundarios:
        extra += f" ({secundarios} fuera de la bandeja {args.bandeja}: --bandeja todas)"
    print(f"runa: reporte con {len(lista)} hallazgos{extra} -> {ruta}")
    if not args.no_abrir:
        _abrir(ruta)
    return 0


def comando_borrar(argumentos):
    """runa borrar [--repo R] [--estado E] [--severidad S] --si : limpia hallazgos de la base.
    runa borrar --programa P [--incluir-exportados] [--si] : cierra un programa (limpieza.py)."""
    parser = argparse.ArgumentParser(
        prog="runa borrar",
        description="Borra hallazgos de la base (todos, o los que cumplan los filtros). No se puede deshacer. "
                    "Sin --si solo muestra cuántos borraría.")
    parser.add_argument("--repo", help="solo este repo (nombre de carpeta)")
    parser.add_argument("--estado", help="solo estos estados (con coma)")
    parser.add_argument("--severidad", help="solo estas severidades (con coma)")
    parser.add_argument("--programa", help="CERRAR un programa: sus repos clonados, hallazgos, scope y "
                                           "reportes HTML (no toca otros programas)")
    parser.add_argument("--incluir-exportados", action="store_true",
                        help="con --programa: borrar también findings/<programa>/runa-* del assistant")
    parser.add_argument("--assistant", help="carpeta del bug-bounty-assistant (por defecto ..\bug-bounty-assistant)")
    parser.add_argument("--si", action="store_true", help="confirmar el borrado")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)
    if args.programa:
        if args.repo or args.estado or args.severidad:
            parser.error("--programa va solo (cierra todo el programa): no se combina con --repo/--estado/--severidad")
        return _cerrar_programa(args)
    if args.incluir_exportados:
        parser.error("--incluir-exportados va con --programa")
    estados, severidades = _lista_de(args.estado), _lista_de(args.severidad)
    _validar(estados, base.ESTADOS, "estado")
    _validar(severidades, base.SEVERIDADES, "severidad")

    conexion = base.conectar(args.base)
    try:
        ids = [h["id"] for h in base.listar(conexion, args.repo, estados, severidades)]
        if not ids:
            print("No hay hallazgos con esos filtros: nada que borrar.")
            return 0
        if not args.si:
            print(f"Borraría {len(ids)} hallazgo(s). Para hacerlo, repetí el comando con --si (no se puede deshacer).")
            return 0
        print(f"Borrados {base.borrar_hallazgos(conexion, ids)} hallazgo(s) de la base.")
        return 0
    finally:
        conexion.close()


def _cerrar_programa(args):
    """runa borrar --programa P: resumen, confirmación (escribir el nombre) y borrado."""
    from runa import exportar, limpieza
    conexion = base.conectar(args.base)
    try:
        try:
            plan = limpieza.plan_programa(conexion, args.programa, args.incluir_exportados,
                                          carpeta_assistant=args.assistant, ruta_base=args.base)
        except (limpieza.ErrorLimpieza, exportar.ErrorExportar) as error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
        print(f"Cerrar programa {args.programa}")
        print(limpieza.resumen(plan))
        if not args.si:
            try:
                escrito = input(f"Para confirmar escribí el nombre del programa ({args.programa}): ")
            except EOFError:
                escrito = ""
            if escrito.strip() != args.programa:
                print("Cancelado: no se borró nada.")
                return 1
        resultado = limpieza.ejecutar(conexion, plan)
        print(limpieza.informe(resultado))
        return 0 if not resultado["fallos"] else 1
    finally:
        conexion.close()


def comando_reglas(argumentos):
    """runa reglas [--silenciar X | --reactivar X]: aprender del historial (bandejas.py)."""
    from runa.config import SILENCIO_MIN_FP, SILENCIO_MIN_REVISADOS
    parser = argparse.ArgumentParser(
        prog="runa reglas",
        description="Estadísticas por regla de Semgrep sobre TODOS los repos de la base, ordenadas por % de "
                    f"falsos positivos. Una regla con {SILENCIO_MIN_REVISADOS}+ revisados y "
                    f"{round(SILENCIO_MIN_FP * 100)}%+ FP se silencia sola: sus 'nuevo' van a la bandeja secundaria.")
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument("--silenciar", metavar="CHECK_ID", help="mandar a la bandeja secundaria los 'nuevo' de esa regla")
    grupo.add_argument("--reactivar", metavar="CHECK_ID", help="deshacer el silencio (manual o automático)")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    conexion = base.conectar(args.base)
    try:
        try:
            if args.silenciar:
                regla = bandejas.silenciar(conexion, args.silenciar)
                print(f"Silenciada: {regla}. Sus hallazgos 'nuevo' van a la bandeja secundaria "
                      f"(nada se borra; se deshace con: runa reglas --reactivar {regla}).")
                return 0
            if args.reactivar:
                regla, estaba = bandejas.reactivar(conexion, args.reactivar)
                print(f"Reactivada: {regla}." + ("" if estaba else " (no estaba silenciada; igual queda "
                                                  "marcada para que el silenciado automático no la toque)"))
                return 0
        except bandejas.ErrorReglas as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
        filas = bandejas.estadisticas(conexion)
    finally:
        conexion.close()

    if not filas:
        print("  (no hay hallazgos en la base)")
        return 0
    print(f"  {'%FP':>4}  {'total':>5}  {'revis.':>6}  {'reales':>6}  {'no-paga':>7}  {'FP':>4}  {'silencio':<10}  regla")
    print(f"  {'-' * 4}  {'-' * 5}  {'-' * 6}  {'-' * 6}  {'-' * 7}  {'-' * 4}  {'-' * 10}  {'-' * 40}")
    for r in filas:
        pct = f"{r['pct_fp']}%" if r["pct_fp"] is not None else "-"
        print(f"  {pct:>4}  {r['total']:>5}  {r['revisados']:>6}  {r['reales']:>6}  {r['no_paga']:>7}  {r['fp']:>4}  "
              f"{r['silencio'] or '':<10}  {r['regla']}")
    print(f"\n  {len(filas)} regla(s). silencio: auto = {SILENCIO_MIN_REVISADOS}+ revisados y "
          f"{round(SILENCIO_MIN_FP * 100)}%+ FP · manual = runa reglas --silenciar · "
          "reactivada = runa reglas --reactivar")
    return 0


def comando_org(argumentos):
    """runa org: las organizaciones del scope (github.com/<org>) y sus repos públicos para elegir."""
    from runa import github_org
    parser = argparse.ArgumentParser(
        prog="runa org",
        description="Expandir una organización del scope (github.com/<org>): lista sus repos públicos (API de "
                    "GitHub, sin forks ni archivados) y agrega los que elijas a 'Repos para escanear'. Heredan "
                    "programa y 'paga' de la org. Sin token: 60 pedidos por hora (GITHUB_TOKEN sube el límite).")
    parser.add_argument("--programa", required=True, help="programa (CSV importado)")
    parser.add_argument("--org", help="organización a expandir (sin --org: lista las orgs del programa)")
    grupo = parser.add_mutually_exclusive_group()
    grupo.add_argument("--agregar", help="repos a agregar, con coma (ej: twilio-python,twilio-node)")
    grupo.add_argument("--todos", action="store_true", help="agregar todos los repos públicos de la org")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    conexion = base.conectar(args.base)
    try:
        orgs = [f for f in base.listar_scope(conexion, args.programa) if f["tipo"] == scope_h1.ORG]
        if not args.org:
            if not orgs:
                print(f"  {args.programa}: no tiene organizaciones enteras en su scope.")
            for o in orgs:
                print(f"  {o['owner']:<24} {'paga' if o['paga'] else 'no paga':<8} {o['identifier']}")
            return 0
        if args.org.lower() not in {o["owner"] for o in orgs}:
            print(f"ERROR: la org '{args.org}' no está en el scope de {args.programa}. Mirá: runa org "
                  f"--programa {args.programa}", file=sys.stderr)
            return 1
        try:
            repos = github_org.listar_repos(args.org)
        except github_org.ErrorGitHub as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
        if args.agregar or args.todos:
            nombres = [r["nombre"] for r in repos] if args.todos else _lista_de(args.agregar)
            desconocidos = sorted(set(n.lower() for n in nombres) - {r["nombre"].lower() for r in repos})
            if desconocidos:
                print(f"ERROR: no son repos públicos de {args.org}: {', '.join(desconocidos)}", file=sys.stderr)
                return 1
            n = base.agregar_repos_de_org(conexion, args.programa, args.org, nombres)
            print(f"Agregados {n} repo(s) de {args.org} a 'Repos para escanear' (los ya listados se saltean).")
            return 0
    finally:
        conexion.close()
    print(f"  {'repo':<36} {'lenguaje':<12} {'estrellas':>9}  último push")
    print(f"  {'-' * 36} {'-' * 12} {'-' * 9}  {'-' * 11}")
    for r in repos:
        print(f"  {r['nombre']:<36} {r['lenguaje']:<12} {r['estrellas']:>9}  {r['ultimo_push']}")
    print(f"\n  {len(repos)} repo(s) públicos (sin forks ni archivados). Para agregar: "
          f"runa org --programa {args.programa} --org {args.org} --agregar <repo>,<repo>")
    return 0


def main(argumentos=None):
    _consola_utf8()
    argumentos = list(sys.argv[1:] if argumentos is None else argumentos)
    # listar / marcar / reporte son subcomandos; cualquier otra cosa es una carpeta a escanear.
    # (Para escanear una carpeta que se llame igual que un subcomando, usar .\nombre)
    if argumentos and argumentos[0] in SUBCOMANDOS:
        comando = {"listar": comando_listar, "marcar": comando_marcar,
                   "reporte": comando_reporte, "contexto": comando_contexto,
                   "aplicar": comando_aplicar, "revisar": comando_revisar, "exportar": comando_exportar,
                   "web": comando_web, "borrar": comando_borrar,
                   "reglas": comando_reglas, "org": comando_org}[argumentos[0]]
        return comando(argumentos[1:])
    return comando_escanear(argumentos)


if __name__ == "__main__":
    sys.exit(main())
