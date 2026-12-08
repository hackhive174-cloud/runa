"""Lectura de los CSV de scope de HackerOne (Fase 6b). Lógica pura, sin red.

HackerOne exporta el scope de un programa como `scopes_for_<programa>_at_<fecha>.csv`,
con columnas identifier, asset_type, instruction, eligible_for_bounty,
eligible_for_submission, max_severity, ... (ejemplo real: ejemplos/scopes_vercel.csv).

Reglas (SPEC.md, "Reglas del CSV de scope de HackerOne"):
- Se lee con el módulo csv: hay campos entre comillas con saltos de línea.
- runa usa filas SOURCE_CODE y OTHER (Netflix pone repos como OTHER).
- La URL de GitHub se busca primero en identifier y, si no está, adentro de instruction
  (Netflix: identifier "Open Source - Atlas", instruction "## https://github.com/Netflix/atlas").
  En una fila OTHER solo cuenta un repo (owner/repo), nunca una org sola.
- Paga solo si eligible_for_bounty == true Y eligible_for_submission == true, y la instruction
  no declara la fila fuera de scope (una línea que dice solo "out of scope", ver _declara_fuera).
- github.com/<owner>/<repo> -> repo clonable.  github.com/<owner> -> org (NO se clona entera).
  Con o sin https:// o www., con o sin ".git" y "/" final (Twilio lo escribe sin esquema).
- Una org se puede "expandir" (runa/github_org.py): los repos que elegís se guardan como
  REPO_DE_ORG, heredan programa y "paga" de la org, y para el alcance vale lo que dice la org.
- URL / WILDCARD / OTHER sin repo de GitHub (y cualquier otro tipo) -> "no es para runa".
"""

import csv
import io
import re
from pathlib import Path

# Tipos de fila, como los muestra la web
REPO = "repo"            # SOURCE_CODE con owner/repo: se puede clonar
ORG = "org"              # SOURCE_CODE con la org sola: se muestra aparte, no se clona
NO_RUNA = "no-runa"      # URL, WILDCARD, OTHER sin repo...: no es código fuente
SIN_FORMATO = "sin-formato"  # SOURCE_CODE que no es un link de GitHub reconocible
ORG_EXTRA = "org-extra"  # (instrucciones_de) la org, para un repo que además está listado aparte
REPO_DE_ORG = "repo-de-org"  # repo elegido al expandir una org: se clona, pero NO es un asset listado

# De dónde salió la URL del repo / org (columna url_origen)
EN_IDENTIFIER = "identifier"
EN_INSTRUCTION = "instruction"
DE_ORG = "org"                 # repo-de-org: lo elegiste al expandir la org

# Tipos de asset de HackerOne donde runa busca repos
TIPOS_ASSET_CODIGO = ("SOURCE_CODE", "OTHER")

# Tipos que se pueden clonar y escanear (tabla "Repos para escanear")
CLONABLES = (REPO, REPO_DE_ORG)

# owner y repo de GitHub: letras, números, '.', '_' y '-'. Nada de '/', '\' ni '..'
# (el nombre termina siendo una carpeta: repos/<owner>__<repo>).
_NOMBRE_GH = r"[A-Za-z0-9_.-]+"
_PREFIJO_GH = r"^(?:https?://)?(?:www\.)?github\.com/"        # el esquema es opcional
_URL_REPO = re.compile(rf"{_PREFIJO_GH}({_NOMBRE_GH})/({_NOMBRE_GH}?)(?:\.git)?/?$", re.I)
_URL_ORG = re.compile(rf"{_PREFIJO_GH}({_NOMBRE_GH})/?$", re.I)
# Un repo ADENTRO de un texto (instruction): no anclado, puede seguir "/tree/main", ")" o ".".
# El (?<!...) evita agarrar "notgithub.com" o la mitad de otra URL.
_URL_REPO_EN_TEXTO = re.compile(
    rf"(?<![\w.-])(?:https?://)?(?:www\.)?github\.com/({_NOMBRE_GH})/({_NOMBRE_GH})", re.I)
# Línea que declara la fila entera fuera de scope: "**Out of Scope**", "As of Feb 2026: out of scope".
# NO cuenta "Out of scope:" (título de una lista de exclusiones, Vercel) ni una frase que
# menciona exclusiones parciales ("... out of scope for example code", better-auth).
_LINEA_FUERA = re.compile(r"^(?:[^:]*:\s*)?out[ -]of[ -]scope$", re.I)


class ErrorCSV(Exception):
    """El archivo no parece un CSV de scope de HackerOne."""


def programa_de_archivo(nombre_archivo):
    """'scopes_for_vercel_at_2026-12-07_11_02_37_UTC.csv' -> 'vercel'.

    Si el nombre no tiene ese formato, se usa el nombre del archivo sin extensión
    (en minúsculas, con espacios cambiados por '-'). En la web es editable.
    """
    base = Path(nombre_archivo or "").name
    m = re.match(r"^scopes_for_(.+?)_at_\d{4}-\d{2}-\d{2}", base, re.I)
    nombre = m.group(1) if m else Path(base).stem
    return re.sub(r"[^a-z0-9._-]+", "-", nombre.strip().lower()).strip("-") or "programa"


def _es_true(valor):
    return (valor or "").strip().lower() == "true"


def _nombre_valido(nombre):
    return nombre not in (".", "..") and not nombre.startswith(".")


def _declara_fuera(instruction):
    """True si alguna línea de la instruction dice SOLO que la fila está fuera de scope.

    Se le sacan los adornos de Markdown (*, #, _) y el punto final antes de comparar.
    """
    for linea in (instruction or "").splitlines():
        limpia = linea.strip().strip("*#_ \t").rstrip(".").strip("*_ ")
        if _LINEA_FUERA.match(limpia):
            return True
    return False


def _repo_en_texto(texto):
    """Primer github.com/<owner>/<repo> válido adentro de un texto -> (owner, repo) o None."""
    for m in _URL_REPO_EN_TEXTO.finditer(texto or ""):
        owner, repo = m.group(1), m.group(2).rstrip(".")   # "…/atlas." al final de una frase
        if repo.lower().endswith(".git"):
            repo = repo[:-4]
        if repo and _nombre_valido(owner) and _nombre_valido(repo):
            return owner.lower(), repo.lower()
    return None


def clasificar(fila):
    """Una fila del CSV -> dict con lo que runa necesita.

    {identifier, asset_type, instruction, paga, tipo, owner, repo, max_severity, url_origen}
    url_origen = de dónde salió la URL de GitHub: "identifier", "instruction" o "" (sin URL).
    """
    identificador = (fila.get("identifier") or "").strip()
    tipo_asset = (fila.get("asset_type") or "").strip().upper()
    instruction = (fila.get("instruction") or "").strip()
    resultado = {
        "identifier": identificador,
        "asset_type": tipo_asset,
        "instruction": instruction,
        "paga": (_es_true(fila.get("eligible_for_bounty")) and _es_true(fila.get("eligible_for_submission"))
                 and not _declara_fuera(instruction)),
        "max_severity": (fila.get("max_severity") or "").strip(),
        "tipo": NO_RUNA, "owner": "", "repo": "", "url_origen": "",
    }
    if tipo_asset not in TIPOS_ASSET_CODIGO:
        return resultado
    # 1) La URL en identifier (lo normal: Vercel, Twilio)
    m = _URL_REPO.match(identificador)
    if m and _nombre_valido(m.group(1)) and _nombre_valido(m.group(2)):
        resultado.update(tipo=REPO, owner=m.group(1).lower(), repo=m.group(2).lower(), url_origen=EN_IDENTIFIER)
        return resultado
    m = _URL_ORG.match(identificador)
    if tipo_asset == "SOURCE_CODE" and m and _nombre_valido(m.group(1)):
        resultado.update(tipo=ORG, owner=m.group(1).lower(), url_origen=EN_IDENTIFIER)
        return resultado
    # 2) La URL adentro de instruction (Netflix: Atlas, Zuul, Spectator...)
    encontrado = _repo_en_texto(instruction)
    if encontrado:
        resultado.update(tipo=REPO, owner=encontrado[0], repo=encontrado[1], url_origen=EN_INSTRUCTION)
        return resultado
    # SOURCE_CODE sin link reconocible se avisa; OTHER sin repo es lo de siempre ("no es para runa")
    if tipo_asset == "SOURCE_CODE":
        resultado["tipo"] = SIN_FORMATO
    return resultado


def leer_csv(texto):
    """Texto del CSV -> lista de filas clasificadas (ver clasificar). Valida las columnas."""
    lector = csv.DictReader(io.StringIO(texto.lstrip("﻿")))   # ﻿ = BOM de Excel
    columnas = set(lector.fieldnames or [])
    faltan = {"identifier", "asset_type", "eligible_for_bounty", "eligible_for_submission"} - columnas
    if faltan:
        raise ErrorCSV(f"No parece un CSV de scope de HackerOne: faltan las columnas {', '.join(sorted(faltan))}.")
    return [clasificar(f) for f in lector if (f.get("identifier") or "").strip()]


def leer_archivo(ruta):
    """Lee un CSV desde disco (para la CLI y los tests)."""
    return leer_csv(Path(ruta).read_text(encoding="utf-8-sig", errors="replace"))


def clave_repo(fila):
    """'vercel/ms': lo que identifica a un repo sin importar mayúsculas ni el programa."""
    return f"{fila['owner']}/{fila['repo']}"


def unir_repos(scopes):
    """Varios CSV (programa -> filas) -> repos clonables SIN duplicar.

    Devuelve una lista ordenada de
    {clave, owner, repo, url, paga, programas, instrucciones, de_org, url_origen}.
    Si un repo aparece en dos programas, queda uno solo con los dos programas; paga si
    paga en alguno. `instrucciones` = {programa: instruction} (solo las que no están vacías).
    `de_org` = True si solo entró expandiendo una org (no está listado como asset propio).
    `url_origen` = lista de dónde salió la URL ("identifier", "instruction", "org"), sin repetir.
    """
    repos = {}
    for programa, filas in scopes.items():
        for f in filas:
            if f["tipo"] not in CLONABLES:
                continue
            r = repos.setdefault(clave_repo(f), {
                "clave": clave_repo(f), "owner": f["owner"], "repo": f["repo"],
                "url": f"https://github.com/{f['owner']}/{f['repo']}",
                "paga": False, "programas": [], "instrucciones": {}, "de_org": True, "url_origen": [],
            })
            origen = f.get("url_origen") or ""
            if origen and origen not in r["url_origen"]:
                r["url_origen"].append(origen)
            r["paga"] = r["paga"] or f["paga"]
            r["de_org"] = r["de_org"] and f["tipo"] == REPO_DE_ORG
            if programa not in r["programas"]:
                r["programas"].append(programa)
            if f["instruction"]:
                r["instrucciones"][programa] = f["instruction"]
    return [repos[c] for c in sorted(repos)]


def resumen(filas):
    """Cuántas filas de cada tipo: {'repo': 18, 'org': 1, 'no-runa': 8, 'no paga': 1}."""
    cuenta = {}
    for f in filas:
        cuenta[f["tipo"]] = cuenta.get(f["tipo"], 0) + 1
        if f["tipo"] in (REPO, ORG, REPO_DE_ORG) and not f["paga"]:
            cuenta["no paga"] = cuenta.get("no paga", 0) + 1
    return cuenta


def fila_de_org(org_fila, repo):
    """Fila de scope para un repo elegido al expandir una org: hereda paga y max_severity.
    La instruction queda vacía: para el alcance vale la de la org (instrucciones_de -> ORG)."""
    if not re.fullmatch(_NOMBRE_GH, repo or "") or not _nombre_valido(repo):
        raise ValueError(f"Nombre de repo no válido: {repo!r}")
    owner = org_fila["owner"]
    return {"identifier": f"https://github.com/{owner}/{repo.lower()}", "asset_type": "SOURCE_CODE",
            "tipo": REPO_DE_ORG, "owner": owner, "repo": repo.lower(), "paga": org_fila["paga"],
            "instruction": "", "max_severity": org_fila.get("max_severity", ""), "url_origen": DE_ORG}


def instrucciones_de(nombre_repo, scopes):
    """Lo que dice el scope sobre un repo escaneado, para que la IA descarte lo fuera de alcance.

    `nombre_repo` = carpeta escaneada ('ms' o 'vercel__ms'); `scopes` = {programa: [filas]}.
    Devuelve [(programa, origen, texto)]:
      REPO       el repo está listado como asset propio (texto = su instruction, puede ser "").
      ORG_EXTRA  instruction de la org del mismo dueño, para un repo listado aparte: solo SUMA
                 alcance (ej. config / GitHub Actions); sus exclusiones NO valen para este repo.
                 (Caso Vercel: la org dice "bugs en el código: fuera", pero vercel/ms, eve, chat...
                 están listados aparte con bounty, y ahí los bugs de código sí pagan.)
      ORG        el repo NO está listado, pero su org sí: vale solo lo que dice la org.
    """
    nombre = (nombre_repo or "").split("@")[0].lower()
    resultado, listado_en = [], set()
    for programa, filas in scopes.items():
        for f in filas:
            if f["tipo"] == REPO and nombre in (f["repo"], f"{f['owner']}__{f['repo']}"):
                listado_en.add((programa, f["owner"]))
                resultado.append((programa, REPO, f["instruction"] or ""))
    # Dueño del repo escaneado, si el nombre de carpeta lo trae (owner__repo, como clona el Run)
    dueno_carpeta = nombre.split("__", 1)[0] if "__" in nombre else None
    for programa, filas in scopes.items():
        for f in filas:
            if f["tipo"] != ORG or not f["instruction"]:
                continue
            if (programa, f["owner"]) in listado_en:
                # Repo listado APARTE: es un asset propio y sus bugs de código están en scope.
                # La fila de la org solo SUMA lo suyo (ej. config / GitHub Actions); sus
                # exclusiones son para los repos de la org que NO están listados.
                resultado.append((programa, ORG_EXTRA, f["instruction"]))
            elif f["owner"] == dueno_carpeta and not any(p == programa for p, _ in listado_en):
                # Repo de la org que NO está listado: vale solo lo que dice la org
                resultado.append((programa, ORG, f["instruction"]))
    return resultado
