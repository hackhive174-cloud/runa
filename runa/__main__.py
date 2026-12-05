"""Comandos de runa (o:  python -m runa ...)

    runa <carpeta>          escanea con Semgrep, guarda en SQLite y deja armado el reporte HTML
    runa reporte            regenera el reporte HTML desde la base y lo abre en el navegador
"""

import argparse
import sys
import webbrowser

from runa import base, escaneo, hallazgos, reporte


def _consola_utf8():
    """Que los acentos se vean bien en la consola de Windows."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _abrir(ruta):
    """Abre el reporte en el navegador por defecto (es un archivo local, sin servidor)."""
    webbrowser.open(ruta.resolve().as_uri())


def comando_escanear(argumentos):
    parser = argparse.ArgumentParser(prog="runa", description="SAST para bug bounty (hackhive).",
                                     epilog="Para regenerar el reporte: runa reporte")
    parser.add_argument("carpeta", help="carpeta o repo a escanear")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    parser.add_argument("--origen", help="nombre para origen_repo (por defecto: carpeta@commit)")
    parser.add_argument("--abrir", action="store_true", help="abrir el reporte al terminar")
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
        # El reporte sale de la BASE (no de `lista`) para mostrar el estado/nota_ia guardados
        guardados = base.listar(conexion, origen)
    finally:
        conexion.close()

    disparos = len(salida.get("results", []))
    print(f"\nSemgrep disparó {disparos} reglas -> {len(lista)} hallazgos "
          f"(deduplicados por archivo + líneas). Nuevos: {nuevos}, ya conocidos: {actualizados}.\n")
    for h in sorted(lista, key=lambda h: (-hallazgos.SEVERIDADES.index(h["severidad"]),
                                          h["archivo"], h["linea"])):
        donde = f"{h['archivo']}:{h['linea']}"
        print(f"  [{h['severidad']:>7}] {donde:<24} {h['categoria']:<28} {h['id']}")

    ruta = reporte.escribir(guardados, nombre_repo=origen)
    print(f"\nBase:    {args.base or base.RUTA_BASE}")
    print(f"Reporte: {ruta}")
    if args.abrir:
        _abrir(ruta)
    return 0


def comando_reporte(argumentos):
    parser = argparse.ArgumentParser(prog="runa reporte",
                                     description="Genera el reporte HTML desde la base (sin escanear).")
    parser.add_argument("--repo", help="solo los hallazgos de este repo (nombre de carpeta)")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    parser.add_argument("--salida", help="ruta del .html (por defecto reportes/runa-<repo>.html)")
    parser.add_argument("--no-abrir", action="store_true", help="no abrir el navegador")
    args = parser.parse_args(argumentos)

    conexion = base.conectar(args.base)
    try:
        lista = base.listar(conexion, args.repo)
    finally:
        conexion.close()

    ruta = reporte.escribir(lista, ruta=args.salida, nombre_repo=args.repo)
    print(f"runa: reporte con {len(lista)} hallazgos -> {ruta}")
    if not args.no_abrir:
        _abrir(ruta)
    return 0


def main(argumentos=None):
    _consola_utf8()
    argumentos = list(sys.argv[1:] if argumentos is None else argumentos)
    # "reporte" es un subcomando; cualquier otra cosa es una carpeta a escanear.
    # (Para escanear una carpeta que se llame "reporte", usar .\reporte)
    if argumentos and argumentos[0] == "reporte":
        return comando_reporte(argumentos[1:])
    return comando_escanear(argumentos)


if __name__ == "__main__":
    sys.exit(main())
