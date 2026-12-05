"""Comando de runa:  runa <carpeta>   (o:  python -m runa <carpeta>)

Escanea la carpeta con Semgrep, deduplica los hallazgos y los guarda en SQLite.
"""

import argparse
import sys

from runa import base, escaneo, hallazgos


def main(argumentos=None):
    parser = argparse.ArgumentParser(prog="runa", description="SAST para bug bounty (hackhive).")
    parser.add_argument("carpeta", help="carpeta o repo a escanear")
    parser.add_argument("--base", help="ruta de la base SQLite (por defecto datos/runa.db)")
    parser.add_argument("--origen", help="nombre para origen_repo (por defecto: carpeta@commit)")
    args = parser.parse_args(argumentos)

    # Que los acentos se vean bien en la consola de Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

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
    with base.conectar(args.base) as conexion:
        nuevos, actualizados = base.guardar(conexion, lista)

    disparos = len(salida.get("results", []))
    print(f"\nSemgrep disparó {disparos} reglas -> {len(lista)} hallazgos "
          f"(deduplicados por archivo + líneas). Nuevos: {nuevos}, ya conocidos: {actualizados}.\n")
    for h in sorted(lista, key=lambda h: (-hallazgos.SEVERIDADES.index(h["severidad"]),
                                          h["archivo"], h["linea"])):
        donde = f"{h['archivo']}:{h['linea']}"
        print(f"  [{h['severidad']:>7}] {donde:<24} {h['categoria']:<28} {h['id']}")
    print(f"\nGuardado en: {args.base or base.RUTA_BASE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
