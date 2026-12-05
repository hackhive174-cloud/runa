"""Comandos de runa (o:  python -m runa ...)

    runa <carpeta>                         escanea con Semgrep, guarda en SQLite y arma el reporte
    runa listar [--estado X] [--severidad Y] [--repo R]
                                           muestra los hallazgos con su id y estado
    runa marcar <id> [<id>...] --estado E  cambia el estado (nuevo/revisado/confirmado/falso-positivo)
    runa reporte [--ocultar-fp] ...        regenera el reporte HTML desde la base y lo abre
"""

import argparse
import sys
import webbrowser

from runa import base, escaneo, hallazgos, reporte

SUBCOMANDOS = ("listar", "marcar", "reporte")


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
    parser.add_argument("--ocultar-fp", action="store_true", help="el reporte sin falsos positivos")
    args = parser.parse_args(argumentos)

    origen = args.origen or escaneo.origen_de(args.carpeta)
    print(f"runa: escaneando {args.carpeta} ({origen}) con Semgrep... (puede tardar)")
    try:
        salida = escaneo.correr_semgrep(args.carpeta)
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
        guardados = base.listar(conexion, origen)
    finally:
        conexion.close()

    disparos = len(salida.get("results", []))
    print(f"\nSemgrep disparó {disparos} reglas -> {len(lista)} hallazgos "
          f"(deduplicados por archivo + líneas). Nuevos: {nuevos}, ya conocidos: {actualizados}.\n")
    _imprimir_tabla(guardados)

    ocultos = 0
    if args.ocultar_fp:
        guardados, ocultos = reporte.sin_falsos_positivos(guardados)
    ruta = reporte.escribir(guardados, nombre_repo=origen, ocultos=ocultos)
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
    print(f"  {'id':<12}  {'severidad':<9}  {'estado':<14}  {'dónde':<26}  categoría")
    print(f"  {'-' * 12}  {'-' * 9}  {'-' * 14}  {'-' * 26}  {'-' * 20}")
    for h in filas:
        donde = f"{h['archivo']}:{h['linea']}"
        print(f"  {h['id']:<12}  {h['severidad']:<9}  {h['estado']:<14}  {donde:<26}  {h['categoria']}")


def comando_listar(argumentos):
    parser = argparse.ArgumentParser(prog="runa listar",
                                     description="Muestra los hallazgos guardados, con su id y estado.")
    parser.add_argument("--repo", help="solo este repo (nombre de carpeta)")
    parser.add_argument("--estado", help=f"filtrar por estado (uno o varios con coma): {', '.join(base.ESTADOS)}")
    parser.add_argument("--severidad", help="filtrar por severidad (uno o varios con coma): "
                                            + ", ".join(hallazgos.SEVERIDADES))
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    estados, severidades = _lista_de(args.estado), _lista_de(args.severidad)
    _validar(estados, base.ESTADOS, "estado")
    _validar(severidades, hallazgos.SEVERIDADES, "severidad")

    conexion = base.conectar(args.base)
    try:
        filas = base.listar(conexion, args.repo, estados, severidades)
    finally:
        conexion.close()
    _imprimir_tabla(filas)
    print(f"\n  {len(filas)} hallazgo(s). Para marcar: runa marcar <id> --estado falso-positivo")
    return 0


# ---------------------------------------------------------------- marcar

def comando_marcar(argumentos):
    parser = argparse.ArgumentParser(
        prog="runa marcar",
        description="Cambia el estado de uno o varios hallazgos. Alcanza con los primeros "
                    "caracteres del id (mínimo 4) si no se repiten.")
    parser.add_argument("ids", nargs="+", help="id(s) del hallazgo (ver: runa listar)")
    parser.add_argument("--estado", required=True, choices=base.ESTADOS, help="estado nuevo")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    args = parser.parse_args(argumentos)

    conexion = base.conectar(args.base)
    errores = 0
    try:
        for id_o_prefijo in args.ids:
            try:
                id_completo, anterior = base.marcar(conexion, id_o_prefijo, args.estado)
                print(f"  {id_completo}: {anterior} -> {args.estado}")
            except base.ErrorMarcar as error:
                print(f"  ERROR: {error}", file=sys.stderr)
                errores += 1
    finally:
        conexion.close()
    return 1 if errores else 0


# ---------------------------------------------------------------- reporte

def comando_reporte(argumentos):
    parser = argparse.ArgumentParser(prog="runa reporte",
                                     description="Genera el reporte HTML desde la base (sin escanear).")
    parser.add_argument("--repo", help="solo los hallazgos de este repo (nombre de carpeta)")
    parser.add_argument("--ocultar-fp", action="store_true",
                        help="no mostrar los marcados como falso-positivo (siguen en la base)")
    parser.add_argument("--estado", help="solo estos estados (con coma)")
    parser.add_argument("--severidad", help="solo estas severidades (con coma)")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    parser.add_argument("--salida", help="ruta del .html (por defecto reportes/runa-<repo>.html)")
    parser.add_argument("--no-abrir", action="store_true", help="no abrir el navegador")
    args = parser.parse_args(argumentos)

    estados, severidades = _lista_de(args.estado), _lista_de(args.severidad)
    _validar(estados, base.ESTADOS, "estado")
    _validar(severidades, hallazgos.SEVERIDADES, "severidad")

    conexion = base.conectar(args.base)
    try:
        lista = base.listar(conexion, args.repo, estados, severidades)
    finally:
        conexion.close()

    ocultos = 0
    if args.ocultar_fp:
        lista, ocultos = reporte.sin_falsos_positivos(lista)

    ruta = reporte.escribir(lista, ruta=args.salida, nombre_repo=args.repo, ocultos=ocultos)
    extra = f" ({ocultos} falso(s) positivo(s) oculto(s))" if ocultos else ""
    print(f"runa: reporte con {len(lista)} hallazgos{extra} -> {ruta}")
    if not args.no_abrir:
        _abrir(ruta)
    return 0


def main(argumentos=None):
    _consola_utf8()
    argumentos = list(sys.argv[1:] if argumentos is None else argumentos)
    # listar / marcar / reporte son subcomandos; cualquier otra cosa es una carpeta a escanear.
    # (Para escanear una carpeta que se llame igual que un subcomando, usar .\nombre)
    if argumentos and argumentos[0] in SUBCOMANDOS:
        comando = {"listar": comando_listar, "marcar": comando_marcar,
                   "reporte": comando_reporte}[argumentos[0]]
        return comando(argumentos[1:])
    return comando_escanear(argumentos)


if __name__ == "__main__":
    sys.exit(main())
