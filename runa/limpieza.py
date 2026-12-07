"""Cerrar un programa terminado (o borrar un repo suelto) sin dejar restos. Sin NiceGUI.

Una sola lógica para la web (botones "Cerrar programa" y "Borrar repo") y la consola
(`runa borrar --programa`). Siempre en dos pasos:

1. `plan_programa()` / `plan_repo()`: calcula QUÉ se borraría (no borra nada). Con eso se
   muestra el resumen y se pide confirmación.
2. `ejecutar(plan)`: borra.
   - Primero el disco (repos clonados, reportes HTML y, si se pidió, lo exportado).
   - Si algo del disco falla, la base NO se toca: el programa sigue ahí y se puede reintentar.
   - Después la base, en UNA transacción (hallazgos + scope + programa): o todo o nada.

Qué es de un programa:
- Repos: las filas "repo" de su scope (CSV de HackerOne en runa.db). Un repo que también está
  en OTRO programa se conserva (carpeta y hallazgos).
- Hallazgos: los de esos repos, reconocidos por carpeta (`ms` o `vercel__ms`), igual que el
  filtro Programa de la web y el export.
- Reportes HTML: reportes/runa-<repo>.html de esos repos.
- Exportados (solo si se pide): findings/<programa>/runa-*/ del assistant (con su report.md).
  Lo que no empieza con runa- en findings/<programa>/ es del assistant y nunca se toca.

Seguridad: antes de borrar, cada ruta se resuelve (ruta real, sin ../ ni links) y tiene que
quedar ADENTRO de una carpeta permitida: repos/, reportes/, datos/ o findings/<programa>/.
Si no, ErrorLimpieza y no se borra.
"""

import os
import shutil
import stat
from pathlib import Path

from runa import base, corrida, exportar, panel, reporte, scope_h1
from runa.config import CARPETA_ASSISTANT, RAIZ


class ErrorLimpieza(Exception):
    """Ruta fuera de las carpetas permitidas, o programa/repo que no existe."""


# ---------------------------------------------------------------- borrar del disco, con cuidado

def _real(ruta):
    return Path(os.path.realpath(ruta))


def dentro_de(ruta, raices):
    """True si la ruta REAL queda adentro (no igual) de alguna de las raíces permitidas."""
    real = _real(ruta)
    return any(real != _real(r) and _real(r) in real.parents for r in raices)


def _quitar_solo_lectura(funcion, ruta, _error):
    """Windows: los archivos de .git son de solo lectura y rmtree falla. Se les quita y se reintenta."""
    os.chmod(ruta, stat.S_IWRITE)
    funcion(ruta)


def borrar_ruta(ruta, raices):
    """Borra un archivo o una carpeta, SOLO si su ruta real está adentro de `raices`."""
    ruta = Path(ruta)
    if not dentro_de(ruta, raices):
        raise ErrorLimpieza(f"No borro {ruta}: está fuera de las carpetas permitidas.")
    if ruta.is_symlink():
        ruta.unlink()            # un link se saca, nunca se sigue
    elif ruta.is_dir():
        shutil.rmtree(ruta, onerror=_quitar_solo_lectura)
    elif ruta.exists():
        try:
            ruta.unlink()
        except PermissionError:
            os.chmod(ruta, stat.S_IWRITE)
            ruta.unlink()


def tamano_mb(carpeta):
    """Tamaño de una carpeta en MB (sin seguir links)."""
    total = 0
    for raiz, _dirs, archivos in os.walk(carpeta):
        for a in archivos:
            try:
                total += os.lstat(os.path.join(raiz, a)).st_size
            except OSError:
                pass
    return total / (1024 * 1024)


# ---------------------------------------------------------------- qué se borraría

def _carpetas(carpeta_repos=None, carpeta_reportes=None, carpeta_assistant=None, ruta_base=None):
    return {
        "repos": Path(carpeta_repos or corrida.CARPETA_REPOS),
        "reportes": Path(carpeta_reportes or reporte.CARPETA_REPORTES),
        "datos": Path(ruta_base).parent if ruta_base else RAIZ / "datos",
        "assistant": Path(carpeta_assistant or CARPETA_ASSISTANT),
    }


def _reporte_de(nombre, carpeta_reportes):
    return Path(carpeta_reportes) / f"runa-{reporte._ancla(nombre)}.html"


def plan_programa(conexion, programa, incluir_exportados=False, carpeta_repos=None,
                  carpeta_reportes=None, carpeta_assistant=None, ruta_base=None):
    """Qué se borraría al cerrar `programa`. No borra nada."""
    exportar.validar_programa(programa)
    scopes = base.scopes_por_programa(conexion)
    if programa not in scopes:
        raise ErrorLimpieza(f"El programa '{programa}' no está en runa.db (mirá Scope + Run).")
    c = _carpetas(carpeta_repos, carpeta_reportes, carpeta_assistant, ruta_base)
    otros = {p: f for p, f in scopes.items() if p != programa}

    # Repos del programa; los que también son de otro programa se conservan
    repos, conservados = [], []
    claves_otros = {}
    for r in scope_h1.unir_repos(otros):
        claves_otros[r["clave"].lower()] = r["programas"]
    for f in scopes[programa]:
        if f["tipo"] not in scope_h1.CLONABLES:
            continue
        clave = f"{f['owner']}/{f['repo']}"
        if clave.lower() in claves_otros:
            conservados.append(f"{clave} (también de {', '.join(claves_otros[clave.lower()])})")
        elif (f["owner"], f["repo"]) not in repos:
            repos.append((f["owner"], f["repo"]))

    # Hallazgos: los repos de la base que el filtro Programa le asigna a ESTE programa y no a otro
    todos = base.listar(conexion)
    nombres = panel.repos_de(todos)
    mios = set(panel.programas(nombres, scopes_db={programa: scopes[programa]},
                               con_assistant=False).get(programa, []))
    de_otros = set()
    for repos_otro in panel.programas(nombres, scopes_db=otros, con_assistant=False).values():
        de_otros |= set(repos_otro)
    escaneados = sorted(mios - de_otros)
    conservados += [f"{n} (hallazgos: también de otro programa)" for n in sorted(mios & de_otros)]
    ids = [h["id"] for h in todos if panel.nombre_repo(h["origen_repo"]) in escaneados]

    clonados = []
    for owner, repo in repos:
        carpeta = corrida.carpeta_repo(owner, repo, c["repos"])
        if carpeta.exists():
            clonados.append(carpeta)
    reportes = sorted({_reporte_de(n, c["reportes"]) for n in escaneados}
                      | {_reporte_de(f"{o}__{r}", c["reportes"]) for o, r in repos})
    reportes = [r for r in reportes if r.is_file()]

    carpeta_findings = c["assistant"] / "findings" / programa
    exportados = sorted(carpeta_findings.glob("runa-*")) if carpeta_findings.is_dir() else []

    return {
        "tipo": "programa", "programa": programa,
        "clonados": clonados, "mb": sum(tamano_mb(x) for x in clonados),
        "escaneados": escaneados, "ids": ids, "filas_scope": len(scopes[programa]),
        "reportes": reportes, "conservados": conservados,
        "exportados": exportados, "incluir_exportados": bool(incluir_exportados),
        "carpeta_findings": carpeta_findings,
        "raices": [c["repos"], c["reportes"], c["datos"], carpeta_findings],
    }


def plan_repo(conexion, owner, repo, carpeta_repos=None, carpeta_reportes=None, ruta_base=None):
    """Qué se borraría de UN repo suelto: su carpeta clonada, sus hallazgos y su reporte HTML.
    El repo sigue en el scope del programa (se puede volver a correr)."""
    c = _carpetas(carpeta_repos, carpeta_reportes, None, ruta_base)
    carpeta = corrida.carpeta_repo(owner, repo, c["repos"])     # valida el nombre
    nombre = carpeta.name
    ids = [h["id"] for h in base.listar(conexion, nombre)]
    rep = _reporte_de(nombre, c["reportes"])
    return {
        "tipo": "repo", "programa": None, "repo": f"{owner}/{repo}",
        "clonados": [carpeta] if carpeta.exists() else [],
        "mb": tamano_mb(carpeta) if carpeta.exists() else 0.0,
        "escaneados": [nombre] if ids else [], "ids": ids, "filas_scope": 0,
        "reportes": [rep] if rep.is_file() else [], "conservados": [],
        "exportados": [], "incluir_exportados": False, "carpeta_findings": None,
        "raices": [c["repos"], c["reportes"], c["datos"]],
    }


def resumen(plan):
    """El texto que se muestra ANTES de borrar."""
    partes = [f"{len(plan['clonados'])} repos clonados ({plan['mb']:.1f} MB)",
              f"{len(plan['escaneados'])} repos escaneados en la base",
              f"{len(plan['ids'])} hallazgos"]
    if plan["tipo"] == "programa":
        partes.append(f"scope ({plan['filas_scope']} filas)")
    partes.append(f"{len(plan['reportes'])} reportes HTML")
    if plan["incluir_exportados"]:
        partes.append(f"{len(plan['exportados'])} exportados en findings/{plan['programa']}/ (con su report.md)")
    lineas = ["Se van a borrar: " + ", ".join(partes) + "."]
    if plan["tipo"] == "programa" and not plan["incluir_exportados"] and plan["exportados"]:
        lineas.append(f"Se conservan {len(plan['exportados'])} exportados en findings/{plan['programa']}/.")
    if plan["conservados"]:
        lineas.append("Se conservan (son de otro programa): " + "; ".join(plan["conservados"]) + ".")
    return "\n".join(lineas)


# ---------------------------------------------------------------- borrar de verdad

def ejecutar(conexion, plan):
    """Borra lo del plan. Devuelve {borrados: [...], fallos: [(qué, error)], base: bool, hallazgos: n}.

    Si falla algo del disco, la base queda intacta (base=False) para poder reintentar.
    """
    rutas = list(plan["clonados"]) + list(plan["reportes"])
    if plan["incluir_exportados"]:
        rutas += list(plan["exportados"])
    borrados, fallos = [], []
    for ruta in rutas:
        try:
            borrar_ruta(ruta, plan["raices"])
            borrados.append(str(ruta))
        except (OSError, ErrorLimpieza) as error:
            fallos.append((str(ruta), str(error)))
    # findings/<programa>/ vacía (solo tenía lo de runa): se saca también
    cf = plan.get("carpeta_findings")
    if plan["incluir_exportados"] and cf and cf.is_dir() and not any(cf.iterdir()) and not fallos:
        try:
            cf.rmdir()
        except OSError as error:
            fallos.append((str(cf), str(error)))

    resultado = {"tipo": plan["tipo"], "borrados": borrados, "fallos": fallos, "base": False, "hallazgos": 0}
    if fallos:
        return resultado        # la base no se toca: el programa sigue y se puede reintentar
    try:
        if plan["tipo"] == "programa":
            resultado["hallazgos"] = base.borrar_programa(conexion, plan["programa"], plan["ids"])
        else:
            resultado["hallazgos"] = base.borrar_hallazgos(conexion, plan["ids"])
        resultado["base"] = True
    except Exception as error:      # la transacción ya hizo rollback: la base quedó como estaba
        fallos.append(("runa.db", str(error)))
    return resultado


def informe(resultado):
    """Texto del resultado: qué se borró y qué no."""
    lineas = [f"Borrados del disco: {len(resultado['borrados'])}."]
    if resultado["base"]:
        extra = " y el programa con su scope" if resultado.get("tipo") == "programa" else ""
        lineas.append(f"Base: borrados {resultado['hallazgos']} hallazgo(s){extra}.")
    for que, error in resultado["fallos"]:
        lineas.append(f"NO se pudo borrar {que}: {error}")
    if resultado["fallos"] and not resultado["base"]:
        lineas.append("La base quedó INTACTA (nada a medias). Cerrá lo que tenga abierto esa carpeta "
                      "(VS Code, explorador) y reintentá.")
    return "\n".join(lineas)
