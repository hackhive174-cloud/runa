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

from runa import exportar, scope_h1
from runa.config import CARPETA_ASSISTANT, RAIZ

CARPETA_REPORTES = RAIZ / "reportes"


# ---------------------------------------------------------------- programas y repos

def nombre_repo(origen_repo):
    """'ms@4ff48ce' -> 'ms' (el nombre que usa --repo en la CLI)."""
    return (origen_repo or "").split("@")[0]


def repos_de(filas):
    """Nombres de repo distintos, ordenados."""
    return sorted({nombre_repo(f["origen_repo"]) for f in filas})


def programas(repos, carpeta_assistant=None, scopes_db=None, con_assistant=True):
    """{programa: [repos]} juntando dos fuentes:

    1. runa.db (Fase 6b): los CSV de HackerOne importados. `scopes_db` =
       base.scopes_por_programa(conexion). Cuentan las filas de tipo repo.
    2. Los scope del bug-bounty-assistant (`in_scope_source_code`, out_of_scope gana).

    Un repo escaneado se reconoce por su carpeta: `ms` o `vercel__ms` (como clona el Run).
    `con_assistant=False`: solo runa.db (lo usa limpieza.py para saber qué es de cada programa).
    """
    resultado = {}
    for programa, filas in (scopes_db or {}).items():
        urls = [f"https://github.com/{f['owner']}/{f['repo']}" for f in filas if f["tipo"] in scope_h1.CLONABLES]
        suyos = [r for r in repos if exportar.repo_en_scope(r, {"in_scope_source_code": urls})[0]]
        if suyos:
            resultado[programa] = suyos
    carpeta = Path(carpeta_assistant or CARPETA_ASSISTANT) / "scope"
    if not con_assistant or not carpeta.is_dir():
        return resultado
    for ruta in sorted(carpeta.glob("*.scope.json")):
        programa = ruta.name[: -len(".scope.json")]
        try:
            scope = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue   # un scope roto no rompe la web
        suyos = [r for r in repos if exportar.repo_en_scope(r, scope)[0]]
        if suyos:
            resultado[programa] = sorted(set(resultado.get(programa, [])) | set(suyos))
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
        "bandeja": f.get("bandeja", ""),
        "repo": nombre_repo(f["origen_repo"]),
        "donde": f"{f['archivo']}:{f['linea']}",
        "categoria": f["categoria"],
        "ia": "sí" if f.get("nota_ia") else "",
    } for f in filas]


def huella(filas):
    """Resumen corto de lo que importa mostrar. Si cambia, la web recarga la tabla
    (así ve lo que se marcó desde la consola sin pisar lo que estás mirando)."""
    texto = "|".join(f"{f['id']}:{f['estado']}:{f['severidad']}:{f.get('bandeja', '')}:{f.get('nota_ia') or ''}"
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


# ---------------------------------------------------------------- Scope + Run (Fase 6b)

ETIQUETA_TIPO = {
    scope_h1.REPO: "repo",
    scope_h1.ORG: "organización (no se clona entera: «Ver repos»)",
    scope_h1.REPO_DE_ORG: "repo de la organización (elegido)",
    scope_h1.NO_RUNA: "no es para runa",
    scope_h1.SIN_FORMATO: "código, link no reconocido",
}


# De dónde salió la URL de GitHub (columna "URL en" de la web)
ETIQUETA_ORIGEN = {
    scope_h1.EN_IDENTIFIER: "identifier",
    scope_h1.EN_INSTRUCTION: "instruction",
    scope_h1.DE_ORG: "org (elegido)",
}


def _origen_legible(origenes):
    """'instruction' o ['identifier', 'instruction'] -> texto para la tabla."""
    if isinstance(origenes, str):
        origenes = [origenes] if origenes else []
    return ", ".join(ETIQUETA_ORIGEN.get(o, o) for o in origenes)


def filas_scope_tabla(filas):
    """Filas de scope para mostrar: tipo legible, de dónde salió la URL y 'no paga' marcado."""
    return [{
        "identifier": f["identifier"],
        "asset_type": f["asset_type"],
        "tipo": ETIQUETA_TIPO.get(f["tipo"], f["tipo"]),
        "url_origen": _origen_legible(f.get("url_origen", "")),
        "paga": "sí" if f["paga"] else "no paga",
        "instruction": f["instruction"],
    } for f in filas]


def orgs(scopes_db):
    """Orgs sueltas (github.com/<owner>) de todos los programas: se muestran aparte, no se clonan."""
    return [dict(f, programa=p) for p, filas in scopes_db.items() for f in filas if f["tipo"] == scope_h1.ORG]


def repos_para_run(scopes_db, carpeta_repos=None):
    """Repos clonables de todos los programas, sin duplicar, con si ya están clonados."""
    from runa import corrida   # import acá: panel no necesita git para lo demás
    filas = []
    # Los que pagan primero (los "no paga", como stytchauth/sqx, quedan abajo y sin tildar)
    for r in sorted(scope_h1.unir_repos(scopes_db), key=lambda r: (not r["paga"], r["clave"])):
        carpeta = corrida.carpeta_repo(r["owner"], r["repo"], carpeta_repos)
        filas.append({
            "clave": r["clave"],
            "programas": ", ".join(r["programas"]) + (f" (de la org {r['owner']})" if r["de_org"] else ""),
            "paga": "sí" if r["paga"] else "no paga",
            "clonado": "sí" if (carpeta / ".git").is_dir() else "",
            "url_origen": _origen_legible(r["url_origen"]),
            "instruction": " | ".join(f"{p}: {t}" if len(r["programas"]) > 1 else t
                                      for p, t in r["instrucciones"].items()),
            "owner": r["owner"], "repo": r["repo"],
        })
    return filas
