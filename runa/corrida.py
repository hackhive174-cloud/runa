"""Botón Run de la web (Fase 6b): clonar (o actualizar) repos y escanearlos con Semgrep.

Corre dentro de un trabajo de runa/trabajos.py (en segundo plano, con log y Cancelar).
Sin NiceGUI: se testea solo con un repo git local.

- Clona con `git clone --depth 1` en repos/<owner>__<repo>. Si ya existe, lo actualiza
  (fetch --depth 1 + reset al último commit: la carpeta es una copia de runa, no se edita).
- Después escanea igual que `runa <carpeta>`: Semgrep -> parser -> runa.db -> reporte HTML.
- Si un repo falla (no existe, sin red...), se anota y se sigue con el siguiente.

Seguridad: el repo clonado es código de terceros y NUNCA se ejecuta. git no corre hooks
del repo al clonar, no se bajan submódulos, y GIT_LFS_SKIP_SMUDGE evita bajar binarios LFS.
"""

import os
import re
import shutil
import time
from pathlib import Path

from runa import bandejas, base, escaneo, hallazgos, ia, reporte, trabajos
from runa.config import RAIZ

CARPETA_REPOS = RAIZ / "repos"   # en .gitignore: código de terceros, nunca a git
URL_GITHUB = "https://github.com"

_NOMBRE = re.compile(r"^[a-z0-9_.-]+$")


class ErrorCorrida(Exception):
    """Un repo no se pudo clonar o escanear."""


def carpeta_repo(owner, repo, carpeta_repos=None):
    """repos/<owner>__<repo>. Valida los nombres para no escribir fuera de repos/."""
    for parte in (owner, repo):
        if not _NOMBRE.match(parte or "") or parte.startswith("."):
            raise ErrorCorrida(f"Nombre de repo no válido: {owner}/{repo}")
    return Path(carpeta_repos or CARPETA_REPOS) / f"{owner}__{repo}"


def _entorno_git():
    return dict(os.environ,
                GIT_TERMINAL_PROMPT="0",      # repo privado o inexistente: falla, no pide usuario
                GIT_LFS_SKIP_SMUDGE="1")      # no bajar archivos grandes de LFS


def clonar_o_actualizar(ctx, owner, repo, carpeta_repos=None, url_base=URL_GITHUB):
    """Deja el repo al día en repos/<owner>__<repo> y devuelve esa carpeta."""
    destino = carpeta_repo(owner, repo, carpeta_repos)
    url = f"{url_base}/{owner}/{repo}.git"
    entorno = _entorno_git()
    if (destino / ".git").is_dir():
        ctx.log(f"Actualizando {destino.name} (ya estaba clonado)...")
        if ctx.correr(["git", "-C", str(destino), "fetch", "--quiet", "--depth", "1", "origin"], env=entorno) != 0:
            raise ErrorCorrida(f"git fetch falló para {owner}/{repo}")
        if ctx.correr(["git", "-C", str(destino), "reset", "--quiet", "--hard", "FETCH_HEAD"], env=entorno) != 0:
            raise ErrorCorrida(f"git reset falló para {owner}/{repo}")
    elif destino.exists():
        raise ErrorCorrida(f"{destino} existe pero no es un repo git: borrala o renombrala a mano.")
    else:
        ctx.log(f"Clonando {url} (--depth 1)...")
        destino.parent.mkdir(parents=True, exist_ok=True)
        try:
            codigo = ctx.correr(["git", "clone", "--quiet", "--depth", "1", "--no-tags", url, str(destino)], env=entorno)
        except trabajos.Cancelado:
            # Clone a medias: se borra (la carpeta no existía antes, la creó este clone)
            shutil.rmtree(destino, ignore_errors=True)
            raise
        if codigo != 0:
            raise ErrorCorrida(f"git clone falló para {owner}/{repo} (¿existe? ¿hay red?)")
    return destino


def escanear_y_guardar(ctx, carpeta, ruta_base=None):
    """Lo mismo que `runa <carpeta>`: Semgrep -> runa.db -> reporte. Devuelve un resumen."""
    origen = escaneo.origen_de(carpeta)
    ctx.log(f"Semgrep sobre {origen} (puede tardar varios minutos en repos grandes; "
            "saltea ejemplos, docs y tests)...")
    # Semgrep no escribe nada mientras trabaja: el latido avisa cada minuto que sigue vivo
    with ctx.latido(f"Semgrep sobre {origen}"):
        salida = escaneo.correr_semgrep(carpeta, al_lanzar=ctx.registrar)
    ctx.chequear()
    lista = hallazgos.hallazgos_de(salida, carpeta, origen)
    conexion = base.conectar(ruta_base)
    try:
        nuevos, actualizados = base.guardar(conexion, lista)
        guardados, secundarios = bandejas.listar(conexion, origen, bandeja=bandejas.PRINCIPAL)
    finally:
        conexion.close()
    ruta = reporte.escribir(guardados, nombre_repo=origen, secundarios=secundarios)
    ctx.log(f"{origen}: {len(lista)} hallazgos (nuevos {nuevos}, ya conocidos {actualizados}; "
            f"{secundarios} en la bandeja secundaria). Reporte: {ruta.name}")
    return {"origen": origen, "hallazgos": len(lista), "nuevos": nuevos, "reporte": ruta}


def revisar_repo(ctx, carpeta, ruta_base=None):
    """Después de escanear: la skill revisar-hallazgos (claude -p, suscripción) sobre los 'nuevo'
    de ESE repo, solo la bandeja principal. Devuelve cuántos había para revisar (0 = no lanzó la IA)."""
    conexion = base.conectar(ruta_base)
    try:
        lista, secundarios = bandejas.listar(conexion, carpeta.name, ["nuevo"], bandeja=bandejas.PRINCIPAL)
        pendientes = len(lista)
    finally:
        conexion.close()
    if not pendientes:
        ctx.log(f"{carpeta.name}: no hay hallazgos 'nuevo' en la bandeja principal para revisar con IA.")
        return 0
    ctx.log(f"Revisar con IA: {pendientes} nuevo(s) de {carpeta.name} (bandeja principal; "
            f"{secundarios} en la secundaria quedan para después)...")
    ia.revisar(ctx, repo=carpeta.name, carpetas=[str(carpeta)], ruta_base=ruta_base)
    return pendientes


def correr(ctx, repos, ruta_base=None, carpeta_repos=None, url_base=URL_GITHUB, revisar=False):
    """El trabajo del botón Run. `repos` = [(owner, repo), ...]. Devuelve {clave: resumen o error}.

    `revisar=True`: de a un repo, apenas termina de escanearlo lo revisa con IA (antes de pasar
    al siguiente), así lo primero ya queda revisado aunque el Run sea largo.
    """
    resultados = {}
    total = len(repos)
    for i, (owner, repo) in enumerate(repos, start=1):
        ctx.chequear()
        clave = f"{owner}/{repo}"
        ctx.progreso(i - 1, total, f"repo {i} de {total}: {clave}")
        ctx.log(f"── [{i}/{total}] {clave}")
        inicio = time.monotonic()
        try:
            carpeta = clonar_o_actualizar(ctx, owner, repo, carpeta_repos, url_base)
            ctx.chequear()
            resultados[clave] = escanear_y_guardar(ctx, carpeta, ruta_base)
            if revisar:
                ctx.chequear()
                ctx.progreso(i - 1, total, f"repo {i} de {total}: {clave} (revisando con IA)")
                resultados[clave]["revisados"] = revisar_repo(ctx, carpeta, ruta_base)
        except (ErrorCorrida, escaneo.ErrorEscaneo, ia.ErrorIA) as error:
            ctx.log(f"ERROR en {clave}: {error}")
            resultados[clave] = dict(resultados.get(clave) or {}, error=str(error))
        resultados[clave]["segundos"] = round(time.monotonic() - inicio)
    ctx.progreso(total, total, "terminado")
    ctx.log(resumen(resultados))
    return resultados


def resumen(resultados):
    """Texto final del Run: una línea por repo con hallazgos y tiempo (o el error)."""
    ok = sum(1 for r in resultados.values() if "error" not in r)
    lineas = [f"Terminado: {ok} de {len(resultados)} repos escaneados."]
    for clave, r in resultados.items():
        tiempo = f"{r.get('segundos', 0) // 60} min {r.get('segundos', 0) % 60:02d} s"
        ia_txt = f", {r['revisados']} revisados con IA" if r.get("revisados") else ""
        if "error" in r:
            escaneado = f"{r['hallazgos']} hallazgos, " if "hallazgos" in r else ""
            lineas.append(f"  ✗ {clave}: {escaneado}ERROR ({tiempo})")
        else:
            lineas.append(f"  ✓ {clave}: {r['hallazgos']} hallazgos, {r['nuevos']} nuevos{ia_txt} ({tiempo})")
    return "\n".join(lineas)
