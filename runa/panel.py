"""Lógica pura de la web de runa (Fase 6a). Sin NiceGUI: se testea sola.

La web (runa/web.py) solo dibuja; todo lo que decide qué mostrar está acá:
filtros, programas, filas de la tabla, y la lista de "Mis reportes".
Lee la MISMA base que la CLI (datos/runa.db), así que lo que se marca en VS Code
se ve en la web y al revés.
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path

from runa import exportar
from runa.config import CARPETA_ASSISTANT, RAIZ

CARPETA_REPORTES = RAIZ / "reportes"


# ---------------------------------------------------------------- programas y repos

def nombre_repo(origen_repo):
    """'ms@4ff48ce' -> 'ms' (el nombre que usa --repo en la CLI)."""
    return (origen_repo or "").split("@")[0]


def repos_de(filas):
    """Nombres de repo distintos, ordenados."""
    return sorted({nombre_repo(f["origen_repo"]) for f in filas})


def programas(repos, carpeta_assistant=None):
    """{programa: [repos]} según los scope del bug-bounty-assistant.

    Un repo es de un programa si está en su `in_scope_source_code` (misma regla que el
    export de la Fase 5, out_of_scope gana). Hasta la Fase 6b, los programas salen de ahí;
    en la 6b se van a guardar en runa.db al subir el CSV de HackerOne.
    """
    carpeta = Path(carpeta_assistant or CARPETA_ASSISTANT) / "scope"
    resultado = {}
    if not carpeta.is_dir():
        return resultado
    for ruta in sorted(carpeta.glob("*.scope.json")):
        programa = ruta.name[: -len(".scope.json")]
        try:
            scope = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue   # un scope roto no rompe la web
        suyos = [r for r in repos if exportar.repo_en_scope(r, scope)[0]]
        if suyos:
            resultado[programa] = suyos
    return resultado


def filtrar(filas, repos_permitidos=None):
    """Deja solo las filas de esos repos (None = sin filtro). Programa y repo usan esto."""
    if repos_permitidos is None:
        return list(filas)
    permitidos = set(repos_permitidos)
    return [f for f in filas if nombre_repo(f["origen_repo"]) in permitidos]


# ---------------------------------------------------------------- tabla

def filas_tabla(filas):
    """Filas para la tabla de la web: solo texto plano (la tabla lo escapa)."""
    return [{
        "id": f["id"],
        "severidad": f["severidad"],
        "estado": f["estado"],
        "repo": nombre_repo(f["origen_repo"]),
        "donde": f"{f['archivo']}:{f['linea']}",
        "categoria": f["categoria"],
        "ia": "sí" if f.get("nota_ia") else "",
    } for f in filas]


def huella(filas):
    """Resumen corto de lo que importa mostrar. Si cambia, la web recarga la tabla
    (así ve lo que se marcó desde la consola sin pisar lo que estás mirando)."""
    texto = "|".join(f"{f['id']}:{f['estado']}:{f['severidad']}:{f.get('nota_ia') or ''}"
                     for f in filas)
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()


def resumen(filas):
    """'3 hallazgos · confirmado: 1 · nuevo: 2'"""
    cuenta = {}
    for f in filas:
        cuenta[f["estado"]] = cuenta.get(f["estado"], 0) + 1
    partes = [f"{len(filas)} hallazgo(s)"] + [f"{e}: {n}" for e, n in sorted(cuenta.items())]
    return " · ".join(partes)


# ---------------------------------------------------------------- Mis reportes

def _fecha(ruta):
    return datetime.fromtimestamp(ruta.stat().st_mtime).strftime("%Y-%m-%d %H:%M")


def reportes_html(carpeta=None):
    """Reportes HTML generados por runa (reportes/*.html), el más nuevo primero."""
    carpeta = Path(carpeta or CARPETA_REPORTES)
    if not carpeta.is_dir():
        return []
    archivos = sorted(carpeta.glob("*.html"), key=lambda r: r.stat().st_mtime, reverse=True)
    return [{"nombre": r.name, "ruta": r, "fecha": _fecha(r)} for r in archivos]


def findings_exportados(carpeta_assistant=None):
    """Hallazgos que runa exportó al assistant (findings/<programa>/runa-<id>/).

    Solo mira las carpetas runa-*: el resto de findings/ es del assistant, no de runa.
    """
    carpeta = Path(carpeta_assistant or CARPETA_ASSISTANT) / "findings"
    if not carpeta.is_dir():
        return []
    resultado = []
    for dir_ in carpeta.glob("*/runa-*"):
        json_ = dir_ / "finding.json"
        if not json_.is_file():
            continue
        try:
            datos = json.loads(json_.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            datos = {}
        resultado.append({
            "programa": dir_.parent.name,
            "id": dir_.name[len("runa-"):],
            "carpeta": dir_,
            "tipo": datos.get("tipo", ""),
            "donde": f"{datos.get('archivo', '?')}:{datos.get('linea', '?')}",
            "report_md": (dir_ / "report.md").is_file(),
            "fecha": _fecha(json_),
        })
    return sorted(resultado, key=lambda r: r["fecha"], reverse=True)


def leer_texto(ruta, maximo=200_000):
    """Lee un archivo de texto para mostrarlo (cortado si es enorme). Nunca falla."""
    try:
        texto = Path(ruta).read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return f"(no pude leer {ruta}: {error})"
    return texto if len(texto) <= maximo else texto[:maximo] + "\n\n(... cortado ...)"
