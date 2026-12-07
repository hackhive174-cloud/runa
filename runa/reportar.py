"""Botón "Generar reporte" (Fase 6d): exporta y corre el report-builder del assistant con `claude -p`.

Dos pasos, en un solo trabajo en segundo plano:

1. **Exportar** con la misma función de la Fase 5 (`exportar.exportar`): los confirmados del
   programa que estén en su scope pasan a <assistant>/findings/<programa>/runa-<id>/.
2. **Redactar**: `claude -p "/report-builder ..."` con la carpeta de trabajo = el assistant
   (así encuentra SU skill report-builder y su CLAUDE.md). Escribe report.md en cada carpeta,
   que después aparece en "Mis reportes".

Mismas reglas que el botón "Revisar con IA" (ver ia.py, flags verificadas en la doc oficial):
suscripción y NUNCA API, `--permission-mode dontAsk`, y permisos mínimos:
- puede leer dentro del assistant (leer en la carpeta de trabajo no pide permiso);
- solo puede ESCRIBIR `findings/<programa>/runa-*/report.md` (las reglas de escritura son Edit(...));
- Bash, WebFetch y WebSearch negados: redactar no necesita ni comandos ni red.
NUNCA `--dangerously-skip-permissions`.
"""

from pathlib import Path

from runa import base, exportar, ia
from runa.config import CARPETA_ASSISTANT

MAX_TURNOS = 60


def programas_assistant(carpeta_assistant=None, programas_db=()):
    """Programas exportables: los que tienen scope/<P>.scope.json en el assistant y los importados
    por CSV en runa (`programas_db`, nombres de base.listar_programas). Sin repetir."""
    carpeta = Path(carpeta_assistant or CARPETA_ASSISTANT) / "scope"
    nombres = set(programas_db)
    if carpeta.is_dir():
        nombres.update(r.name[: -len(".scope.json")] for r in carpeta.glob("*.scope.json"))
    return sorted(n for n in nombres if exportar.PATRON_PROGRAMA.match(n))


def a_redactar(exportados, rehacer=False):
    """De los exportados [(id, carpeta)], los que necesitan report.md (los que ya tienen uno
    se respetan: pueden tener cambios tuyos, salvo que pidas rehacerlos)."""
    return [(id_, carpeta) for id_, carpeta in exportados if rehacer or not (Path(carpeta) / "report.md").is_file()]


def permisos(programa):
    """Lo único que puede escribir la IA: el report.md de las carpetas que exportó runa."""
    exportar.validar_programa(programa)     # el nombre va dentro de la regla: solo [a-z0-9._-]
    return [f"Edit(./findings/{programa}/runa-*/report.md)"]


def armar_prompt(programa, ids):
    """La skill + qué carpetas + reglas del modo no interactivo. Sin caracteres que interprete un shell."""
    exportar.validar_programa(programa)
    carpetas = ", ".join(f"findings/{programa}/runa-{i}" for i in ids)
    return (
        f"/report-builder programa {programa}. Armá report.md SOLO para estas carpetas: {carpetas}. "
        "MODO NO INTERACTIVO (lo lanzó la web de runa): no hay nadie para contestar, así que no preguntes nada. "
        "Son hallazgos de análisis estático de runa: la evidencia es codigo.txt (el código del bug) y "
        "finding.json (con la nota_ia que explica por qué es real); no hay request.txt ni response.txt. "
        "No inventes requests ni respuestas: si para reproducirlo hace falta una PoC dinámica, el reporte "
        "queda INCOMPLETO y dice qué falta probar. "
        "Escribí cada report.md con la herramienta Write dentro de su carpeta y no toques ningún otro archivo. "
        "Terminá con un resumen corto: cada carpeta, listo o INCOMPLETO."
    )


def armar_comando(claude, programa, ids, max_turnos=MAX_TURNOS):
    """La línea de comando completa de `claude -p` con los permisos mínimos."""
    comando = [claude, "-p", armar_prompt(programa, ids),
               "--permission-mode", "dontAsk",
               "--output-format", "stream-json", "--verbose",
               "--max-turns", str(max_turnos),
               "--no-session-persistence",
               "--disallowedTools", "Bash", "WebFetch", "WebSearch",
               "--allowedTools", *permisos(programa)]
    assert "--dangerously-skip-permissions" not in comando
    return comando


def generar(ctx, programa, repo=None, rehacer=False, ruta_base=None, carpeta_assistant=None):
    """El trabajo del botón. Devuelve {"exportados", "saltados", "redactados", "listos"}."""
    carpeta_assistant = Path(carpeta_assistant or CARPETA_ASSISTANT)

    # 1) Exportar (Fase 5). Conexión corta: no traba la base mientras corre la IA.
    conexion = base.conectar(ruta_base)
    try:
        resultado = exportar.exportar(conexion, programa, repo, carpeta_assistant)
    except exportar.ErrorExportar as error:
        raise ia.ErrorIA(str(error)) from error
    finally:
        conexion.close()
    ctx.log(f"Exportados a findings/{programa}: {len(resultado['exportados'])}")
    for id_, motivo in resultado["saltados"]:
        ctx.log(f"  saltado {id_}: {motivo}")
    if not resultado["exportados"]:
        raise ia.ErrorIA("No hay hallazgos confirmados dentro del scope de este programa: no hay nada que reportar.")

    pendientes = a_redactar(resultado["exportados"], rehacer)
    salida = {"exportados": len(resultado["exportados"]), "saltados": len(resultado["saltados"]),
              "redactados": [i for i, _ in pendientes], "listos": []}
    if not pendientes:
        ctx.log("Todos ya tienen report.md (tildá 'rehacer' para volver a redactarlos).")
        return salida
    ctx.chequear()

    # 2) Redactar con el report-builder del assistant
    claude, entorno = ia.preparar(ctx)
    ids = [i for i, _ in pendientes]
    ctx.log(f"Lanzando: claude -p /report-builder sobre {len(ids)} hallazgo(s) (solo puede escribir report.md)")
    ia.correr_claude(ctx, armar_comando(claude, programa, ids), carpeta_assistant, entorno)

    salida["listos"] = [i for i, c in pendientes if (Path(c) / "report.md").is_file()]
    faltan = [i for i in ids if i not in salida["listos"]]
    ctx.log(f"report.md escritos: {len(salida['listos'])} de {len(ids)}" +
            (f" (faltan: {', '.join(faltan)})" if faltan else "") + ". Miralos en Mis reportes.")
    return salida
