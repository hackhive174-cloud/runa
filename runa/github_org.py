"""Expandir una organización de GitHub: listar sus repos públicos para elegir cuáles escanear.

Usa la API pública de GitHub (https://api.github.com), solo lectura:
- Sin token alcanza, pero el límite es de 60 pedidos por hora por IP. Cada página trae hasta 100
  repos (una org grande como twilio son 3-5 pedidos). Si hay GITHUB_TOKEN en el entorno, se usa
  (límite de 5000 por hora). El token nunca se muestra ni se guarda.
- Se excluyen forks y repos archivados.
- Solo se manda el nombre de la org (dato público). User-Agent genérico ("runa"), sin datos
  personales.

Sin NiceGUI. `abrir` se puede cambiar en los tests (sin red).
"""

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime

API = "https://api.github.com"
POR_PAGINA = 100
MAX_PAGINAS = 10          # hasta 1000 repos: nunca gasta más de 10 pedidos por org
_NOMBRE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")   # nombres de usuario/org de GitHub


class ErrorGitHub(Exception):
    """La org no existe, no hay red, o se pasó el límite de pedidos."""


def _pedir(url, token, abrir):
    cabeceras = {"Accept": "application/vnd.github+json", "User-Agent": "runa",
                 "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    pedido = urllib.request.Request(url, headers=cabeceras)
    try:
        with abrir(pedido, timeout=20) as respuesta:
            return json.loads(respuesta.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        restantes = error.headers.get("X-RateLimit-Remaining") if error.headers else None
        if error.code in (403, 429) and restantes == "0":
            reset = error.headers.get("X-RateLimit-Reset")
            hora = datetime.fromtimestamp(int(reset)).strftime("%H:%M") if reset and reset.isdigit() else "en un rato"
            consejo = "" if token else " Sin token el límite es 60 por hora: poné GITHUB_TOKEN en el entorno para tener 5000."
            raise ErrorGitHub(f"GitHub: se acabó el límite de pedidos. Probá de nuevo a las {hora}.{consejo}") from None
        if error.code == 404:
            raise FileNotFoundError(url) from None
        raise ErrorGitHub(f"GitHub respondió {error.code} para {url}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ErrorGitHub(f"No pude hablar con GitHub (¿hay red?): {error}") from None


_NOMBRE_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def tamano_repo(owner, repo, token=None, abrir=urllib.request.urlopen):
    """Tamaño del repo en KB según GitHub (campo "size" de /repos/<owner>/<repo>). Un pedido.

    FileNotFoundError si el repo no existe (o es privado). ErrorGitHub si no hay red o se acabó
    el límite de pedidos (sin token: 60 por hora).
    """
    if not _NOMBRE.match(owner or "") or not _NOMBRE_REPO.match(repo or "") or repo.startswith("."):
        raise ErrorGitHub(f"Nombre de repo no válido: {owner}/{repo}")
    token = token if token is not None else os.environ.get("GITHUB_TOKEN") or None
    datos = _pedir(f"{API}/repos/{owner}/{repo}", token, abrir)
    return int(datos.get("size") or 0)


def listar_repos(org, token=None, abrir=urllib.request.urlopen):
    """Repos públicos de una org (o de un usuario), sin forks ni archivados.

    Devuelve [{nombre, lenguaje, estrellas, ultimo_push, descripcion}] ordenado por último push
    (lo más activo primero).
    """
    if not _NOMBRE.match(org or ""):
        raise ErrorGitHub(f"Nombre de organización no válido: {org!r}")
    token = token if token is not None else os.environ.get("GITHUB_TOKEN") or None
    crudos = None
    for base in (f"{API}/orgs/{org}/repos?type=public", f"{API}/users/{org}/repos?type=owner"):
        try:
            crudos = []
            for pagina in range(1, MAX_PAGINAS + 1):
                lote = _pedir(f"{base}&per_page={POR_PAGINA}&page={pagina}", token, abrir)
                crudos += lote
                if len(lote) < POR_PAGINA:
                    break
            break
        except FileNotFoundError:
            crudos = None     # no es una org: se prueba como usuario
    if crudos is None:
        raise ErrorGitHub(f"No existe la organización '{org}' en GitHub.")
    repos = [{
        "nombre": r["name"],
        "lenguaje": r.get("language") or "",
        "estrellas": r.get("stargazers_count") or 0,
        "ultimo_push": (r.get("pushed_at") or "")[:10],
        "descripcion": (r.get("description") or "")[:200],
    } for r in crudos if not r.get("fork") and not r.get("archived") and not r.get("private")]
    repos.sort(key=lambda r: r["ultimo_push"], reverse=True)
    return repos

