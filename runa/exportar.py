"""Export de hallazgos confirmados al bug-bounty-assistant (Fase 5). Sin red ni API.

runa NO inventa formato: escribe lo mismo que ya usa el assistant para su skill
`report-builder`, una carpeta por hallazgo:

    <assistant>/findings/<programa>/runa-<id>/
        finding.json   datos del hallazgo (claves en español, como los del assistant)
        codigo.txt     evidencia estática: el código alrededor del bug, marcado con '>>'

En los hallazgos dinámicos del assistant la evidencia es request.txt / response.txt;
en runa (análisis estático) la evidencia es el código. El `report-builder` después
escribe report.md en esa misma carpeta: runa nunca lo toca al re-exportar.

Scope: antes de exportar se lee <assistant>/scope/<programa>.scope.json (regla dura
del assistant: sin scope no se hace nada). Si no existe, se usa el CSV de HackerOne de ese
programa importado en runa (solo los repos que pagan). Solo se exportan hallazgos de repos
que estén en `in_scope_source_code` y no en `out_of_scope` (out_of_scope gana).

La función principal es `exportar(...)`: la usan la CLI (`runa exportar`) y la web (Fase 6d).
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from runa import base, contexto, scope_h1
from runa.config import CARPETA_ASSISTANT

# Nombre de programa válido: el mismo estilo que los scope del assistant (arc-bbp, live-nation).
# Evita también que un nombre como "../../algo" escriba fuera de findings/.
PATRON_PROGRAMA = re.compile(r"^[a-z0-9][a-z0-9._-]*$")

# Severidad de runa -> como la escribe el assistant en severidad_sugerida
SEVERIDAD_ASSISTANT = {"info": "Informativa", "baja": "Baja", "media": "Media",
                       "alta": "Alta", "crítica": "Crítica"}


class ErrorExportar(Exception):
    """No se puede exportar (programa inválido, sin scope, assistant no encontrado...)."""


# ---------------------------------------------------------------- scope (lógica pura)

def _repo_de_url(url):
    """'https://github.com/vercel/ms' -> ('vercel', 'ms').  Org sola o no-GitHub -> None."""
    m = re.match(r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?/?$",
                 (url or "").strip(), re.IGNORECASE)
    return (m.group(1).lower(), m.group(2).lower()) if m else None


def _nombre_repo(origen_repo):
    """'ms@4ff48ce' -> 'ms'.  'vercel__ms@abc' -> 'vercel__ms' (formato de la Fase 6b)."""
    return (origen_repo or "").split("@")[0].strip().lower()


def _coincide(nombre, owner_repo):
    """El nombre de carpeta del repo escaneado corresponde a ese owner/repo del scope."""
    owner, repo = owner_repo
    return nombre in (repo, f"{owner}__{repo}")


def repo_en_scope(origen_repo, scope):
    """Devuelve (url, '') si el repo está en scope, o (None, motivo) si no.

    Ante la duda, NO (misma regla que scope-guard del assistant).
    """
    nombre = _nombre_repo(origen_repo)
    for url in scope.get("out_of_scope", []):
        par = _repo_de_url(url)
        if par and _coincide(nombre, par):
            return None, f"el repo está en out_of_scope ({url})"
    urls = scope.get("in_scope_source_code", [])
    if not urls:
        return None, "el scope no tiene in_scope_source_code (el programa no incluye código fuente)"
    for url in urls:
        par = _repo_de_url(url)
        if par and _coincide(nombre, par):
            return url, ""
    return None, f"el repo '{nombre}' no aparece en in_scope_source_code"


def leer_scope(programa, carpeta_assistant=None):
    """Lee scope/<programa>.scope.json del assistant. Error claro si falta."""
    validar_programa(programa)
    carpeta = Path(carpeta_assistant or CARPETA_ASSISTANT)
    if not carpeta.is_dir():
        raise ErrorExportar(f"No encuentro el bug-bounty-assistant en {carpeta} (usá --assistant <ruta>).")
    ruta = carpeta / "scope" / f"{programa}.scope.json"
    if not ruta.is_file():
        raise ErrorExportar(f"No existe {ruta}. Cargá primero el scope del programa en el assistant.")
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ErrorExportar(f"No pude leer {ruta}: {error}") from error


def scope_desde_csv(programa, filas):
    """El scope de un programa importado por CSV en runa (Scope + Run), con la forma del
    scope.json del assistant. Solo entran los repos que PAGAN (bounty y submission en true):
    ante la duda, no se exporta."""
    urls = [f"https://github.com/{f['owner']}/{f['repo']}" for f in filas
            if f["tipo"] in scope_h1.CLONABLES and f["paga"]]
    return {"programa": programa, "in_scope_source_code": urls, "out_of_scope": [],
            "origen": "CSV de HackerOne importado en runa"}


def scope_para(conexion, programa, carpeta_assistant=None):
    """El scope para exportar: scope/<programa>.scope.json del assistant si existe (manda ese);
    si no, el CSV de HackerOne de ese programa guardado en runa.db. Error claro si no hay ninguno."""
    validar_programa(programa)
    carpeta = Path(carpeta_assistant or CARPETA_ASSISTANT)
    if (carpeta / "scope" / f"{programa}.scope.json").is_file() or conexion is None:
        return leer_scope(programa, carpeta)
    if not carpeta.is_dir():
        raise ErrorExportar(f"No encuentro el bug-bounty-assistant en {carpeta} (usá --assistant <ruta>).")
    filas = base.listar_scope(conexion, programa)
    if not filas:
        raise ErrorExportar(f"No existe scope para '{programa}': ni {carpeta / 'scope' / (programa + '.scope.json')} "
                            "en el assistant ni un CSV de HackerOne de ese programa importado en runa (Scope + Run).")
    return scope_desde_csv(programa, filas)


def validar_programa(programa):
    if not PATRON_PROGRAMA.match(programa or ""):
        raise ErrorExportar(f"Nombre de programa '{programa}' no válido: usá minúsculas, números, "
                            "'-', '_' o '.' (ej: arc-bbp).")


# ---------------------------------------------------------------- formato (lógica pura)

def armar_finding(h, url_repo="", fecha_utc=None):
    """El dict de finding.json para un hallazgo, con claves en español como las del assistant."""
    return {
        "tipo": h["categoria"],
        "severidad_sugerida": SEVERIDAD_ASSISTANT.get(h["severidad"], h["severidad"]),
        "fuente": "runa (análisis estático: Semgrep + revisión IA)",
        "metodo": "revisión de código fuente (SAST), sin tráfico al target",
        "repo": h.get("origen_repo", ""),
        "url_repo": url_repo,
        "archivo": h["archivo"],
        "linea": h["linea"],
        "linea_fin": h.get("linea_fin") or h["linea"],
        "regla": h["regla"],
        "reglas": h.get("reglas") or h["regla"],
        "mensaje_semgrep": h.get("mensaje") or "",
        "nota_ia": h.get("nota_ia") or "",
        "evidencia": "codigo.txt (código alrededor del bug, líneas marcadas con '>>')",
        "poc_dinamica": "no incluida: si el programa pide PoC con request/response, falta armarla",
        "runa_id": h["id"],
        "fecha_utc": fecha_utc or datetime.now(timezone.utc).isoformat(),
    }


def armar_codigo(h, alrededor=contexto.LINEAS_ALREDEDOR):
    """Texto de codigo.txt: cabecera + código alrededor del bug."""
    codigo, aviso = contexto.codigo_alrededor(h, alrededor)
    cabecera = f"# {h['archivo']}:{h['linea']}  ({h.get('origen_repo', '')})  regla: {h['regla']}\n"
    if aviso:
        cabecera += f"# AVISO: {aviso}\n"
    return cabecera + "\n" + codigo + "\n"


# ---------------------------------------------------------------- export (escribe archivos)

def exportar(conexion, programa, repo=None, carpeta_assistant=None, alrededor=contexto.LINEAS_ALREDEDOR):
    """Exporta los hallazgos CONFIRMADOS (opcionalmente de un solo repo) al assistant.

    Devuelve {"carpeta": Path de findings/<programa>,
              "exportados": [(id, Path de la carpeta del hallazgo)],
              "saltados":   [(id, motivo)]}.
    Lanza ErrorExportar si no se puede exportar nada (programa inválido, sin scope...).
    Re-exportar pisa finding.json y codigo.txt, pero nunca report.md (lo escribe el report-builder).
    """
    scope = scope_para(conexion, programa, carpeta_assistant)
    destino = Path(carpeta_assistant or CARPETA_ASSISTANT) / "findings" / programa
    resultado = {"carpeta": destino, "exportados": [], "saltados": []}

    for h in base.listar(conexion, repo, ["confirmado"]):
        url, motivo = repo_en_scope(h.get("origen_repo"), scope)
        if not url:
            resultado["saltados"].append((h["id"], motivo))
            continue
        carpeta = destino / f"runa-{h['id']}"
        carpeta.mkdir(parents=True, exist_ok=True)
        (carpeta / "finding.json").write_text(
            json.dumps(armar_finding(h, url), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (carpeta / "codigo.txt").write_text(armar_codigo(h, alrededor), encoding="utf-8")
        resultado["exportados"].append((h["id"], carpeta))
    return resultado
