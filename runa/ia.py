"""Botón "Revisar con IA" (Fase 6c): corre la skill revisar-hallazgos con `claude -p`.

La IA es Claude Code con la SUSCRIPCIÓN del usuario, NUNCA por API. Flags verificadas en
la documentación oficial de Claude Code (headless, cli-reference, permissions,
authentication) y en `claude --help` (2.1.x):

- `claude -p "/revisar-hallazgos ..."`: en modo no interactivo una skill se invoca
  empezando el prompt con /nombre; el resto de la línea son sus argumentos.
- `--permission-mode dontAsk`: niega todo lo que pediría permiso, salvo lo de --allowedTools.
- `--allowedTools`: SOLO los comandos de runa que usa la skill + escribir en
  datos/revisiones/ (las reglas de escritura se escriben como Edit(...)).
  Leer dentro de la carpeta de trabajo no pide permiso; las carpetas escaneadas que
  estén afuera se suman con --add-dir (solo lectura de esas carpetas).
- `--disallowedTools WebFetch WebSearch`: la revisión es solo leer código local.
- `--output-format stream-json --verbose`: eventos de a uno, para el log en pantalla.
- `--max-turns`: tope de vueltas. `--no-session-persistence`: no guarda la sesión.
- NUNCA `--dangerously-skip-permissions`.

Suscripción y no API: según la doc, en `-p` Claude Code usa ANTHROPIC_API_KEY SIEMPRE que
exista, y también tienen prioridad ANTHROPIC_AUTH_TOKEN, CLAUDE_CODE_USE_BEDROCK/VERTEX/
FOUNDRY y apiKeyHelper. Por eso: (1) se sacan esas variables del entorno del proceso,
(2) antes de lanzar se exige `claude auth status` con authMethod = claude.ai, y
(3) si el evento init de la corrida dice que usa una clave API, se corta.
"""

import json
import os
import shutil
from pathlib import Path

from runa import config, ia_local, preferencias
from runa.config import RAIZ

# Cómo llama la skill a runa (Bash de Claude Code en Windows = Git Bash)
PYTHON_RUNA = "./.venv/Scripts/python.exe -X utf8 -m runa"
SUBCOMANDOS_IA = ("listar", "contexto", "aplicar", "marcar", "reporte")
MAX_TURNOS = 80

# Variables que harían que Claude Code use la API (y cobre por token) en vez de la suscripción
VARIABLES_API = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_PROFILE",
                 "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
METODOS_SUSCRIPCION = ("claude.ai", "oauth_token")

MENSAJE_SIN_CLAUDE = "corré la skill desde VS Code"


class ErrorIA(Exception):
    """No se puede lanzar la revisión (sin claude, sin suscripción, ...)."""


def ruta_claude():
    """El ejecutable de Claude Code, o None si no está en el PATH.

    En Windows, npm deja un `claude.cmd` que llama a `claude.exe`: se prefiere el .exe
    directo (pasarle argumentos a un .cmd pasa por cmd.exe, que interpreta & | % ...).
    """
    encontrado = shutil.which("claude")
    if not encontrado:
        return None
    ruta = Path(encontrado)
    if ruta.suffix.lower() in (".cmd", ".bat") or not ruta.suffix:
        exe = ruta.parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.is_file():
            return str(exe)
    return encontrado


def entorno_suscripcion(base=None):
    """Copia del entorno SIN las variables que harían usar la API."""
    entorno = dict(os.environ if base is None else base)
    for variable in VARIABLES_API:
        entorno.pop(variable, None)
    return entorno


def metodo_de_auth(salida_json):
    """De la salida de `claude auth status --json` saca (logueado, authMethod). No guarda nada más
    (la salida trae el email: no se muestra ni se guarda)."""
    try:
        datos = json.loads(salida_json)
    except (json.JSONDecodeError, TypeError):
        return False, "desconocido"
    return bool(datos.get("loggedIn")), str(datos.get("authMethod") or "desconocido")


def _auth_status(claude, entorno):
    """Salida de `claude auth status --json` (no hace llamadas a la IA: lee la sesión local)."""
    import subprocess
    proceso = subprocess.run([claude, "auth", "status", "--json"], env=entorno, capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=60,
                             stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return proceso.stdout


def chequear_suscripcion(ctx, claude, entorno):
    """Corta con ErrorIA si Claude Code no va a usar la suscripción."""
    logueado, metodo = metodo_de_auth(_auth_status(claude, entorno))
    if not logueado:
        raise ErrorIA("Claude Code no tiene sesión iniciada: abrí `claude` en una terminal y hacé /login.")
    if metodo not in METODOS_SUSCRIPCION:
        raise ErrorIA(f"Claude Code usaría '{metodo}' y no tu suscripción. No se lanza (la regla es NUNCA por API).")
    ctx.log(f"Autenticación: {metodo} (suscripción) ✓")


def _carpetas_afuera(carpetas):
    """Carpetas escaneadas que no están dentro de runa: se suman con --add-dir para poder leerlas."""
    raiz = RAIZ.resolve()
    afuera = []
    for c in carpetas:
        try:
            ruta = Path(c).resolve()
        except OSError:
            continue
        if ruta.is_dir() and raiz not in (ruta, *ruta.parents) and str(ruta) not in afuera:
            afuera.append(str(ruta))
    return afuera


def armar_prompt(repo=None, severidades=None, ruta_base=None, bandeja="principal"):
    """El prompt: la skill + filtros + reglas del modo no interactivo.

    Solo usa texto propio y nombres ya validados (repo = carpeta, severidades de la lista fija).
    """
    filtros = []
    if repo:
        filtros.append(f"solo el repo {repo} (usá --repo {repo} en listar y contexto)")
    if severidades:
        filtros.append(f"solo severidad {','.join(severidades)} (--severidad {','.join(severidades)})")
    if bandeja == "todas":
        filtros.append("incluí también la bandeja secundaria (--bandeja todas en listar y contexto)")
    else:
        filtros.append("solo la bandeja principal (--bandeja principal en listar y contexto)")
    if ruta_base:
        filtros.append(f"la base es {Path(ruta_base).as_posix()} (agregá --base {Path(ruta_base).as_posix()} a cada comando)")
    return (
        "/revisar-hallazgos " + ("; ".join(filtros) + ". " if filtros else "") +
        "MODO NO INTERACTIVO (lo lanzó la web de runa): no hay nadie para contestar, así que no preguntes "
        "nada; si algo no alcanza para decidir, el estado es revisado y la nota dice qué falta. "
        f"Corré runa siempre así con Bash: {PYTHON_RUNA} seguido del comando, uno por llamada. "
        "Al regenerar el reporte agregá --no-abrir. "
        "Respetá la sección Alcance según el scope de HackerOne que muestra runa contexto."
    )


def armar_comando(claude, repo=None, severidades=None, carpetas=(), ruta_base=None, max_turnos=MAX_TURNOS,
                  bandeja="principal"):
    """La línea de comando completa de `claude -p` con los permisos mínimos."""
    permitidas = [f"Bash({PYTHON_RUNA} {sub} *)" for sub in SUBCOMANDOS_IA]
    permitidas.append("Edit(./datos/revisiones/**)")   # el JSON de decisiones (Write usa reglas Edit)
    comando = [claude, "-p", armar_prompt(repo, severidades, ruta_base, bandeja),
               "--permission-mode", "dontAsk",
               "--output-format", "stream-json", "--verbose",
               "--max-turns", str(max_turnos),
               "--no-session-persistence"]
    afuera = _carpetas_afuera(carpetas)
    if afuera:
        comando += ["--add-dir", *afuera]
    comando += ["--disallowedTools", "WebFetch", "WebSearch"]
    comando += ["--allowedTools", *permitidas]
    assert "--dangerously-skip-permissions" not in comando
    return comando


def formatear_evento(linea, estado):
    """Una línea de stream-json -> texto para el log (o None si no vale la pena mostrarla).

    `estado` es un dict que se va llenando: api (bool: usa clave API), resultado (dict final).
    """
    try:
        evento = json.loads(linea)
    except json.JSONDecodeError:
        return linea.strip() or None
    tipo, subtipo = evento.get("type"), evento.get("subtype")
    if tipo == "system" and subtipo == "init":
        fuente = evento.get("apiKeySource")
        if fuente and fuente != "none":
            estado["api"] = True
            return f"ERROR: Claude Code arrancó usando una clave API ({fuente}). Se corta."
        return f"IA iniciada (modelo {evento.get('model', '?')}, sin clave API)"
    if tipo == "system" and subtipo == "api_retry":
        return "  (reintentando la conexión con Claude...)"
    if tipo == "assistant":
        partes = []
        for bloque in (evento.get("message") or {}).get("content") or []:
            if bloque.get("type") == "text" and bloque.get("text", "").strip():
                texto = bloque["text"].strip()
                partes.append("IA: " + (texto if len(texto) <= 800 else texto[:800] + " …"))
            elif bloque.get("type") == "tool_use":
                entrada = bloque.get("input") or {}
                detalle = entrada.get("command") or entrada.get("file_path") or entrada.get("pattern") or ""
                partes.append(f"→ {bloque.get('name')}: {str(detalle)[:300]}")
        return "\n".join(partes) or None
    if tipo == "user":
        for bloque in (evento.get("message") or {}).get("content") or []:
            if isinstance(bloque, dict) and bloque.get("type") == "tool_result" and bloque.get("is_error"):
                contenido = bloque.get("content")
                texto = contenido if isinstance(contenido, str) else json.dumps(contenido, ensure_ascii=False)
                return "  ✗ " + texto.strip().splitlines()[0][:300] if texto.strip() else "  ✗ (error)"
        return None
    if tipo == "result":
        estado["resultado"] = evento
        negadas = evento.get("permission_denials") or []
        texto = (f"Claude terminó ({subtipo}): {evento.get('num_turns', '?')} vueltas, "
                 f"{round((evento.get('duration_ms') or 0) / 1000)} s.")
        if negadas:
            nombres = sorted({str(n.get("tool_name")) for n in negadas})
            texto += f" Permisos negados: {len(negadas)} ({', '.join(nombres)})."
        return texto
    return None


def preparar(ctx):
    """Antes de lanzar: claude en el PATH + suscripción. Devuelve (ruta de claude, entorno sin API)."""
    claude = ruta_claude()
    if not claude:
        raise ErrorIA(f"No encuentro `claude` en el PATH: {MENSAJE_SIN_CLAUDE}.")
    entorno = entorno_suscripcion()
    chequear_suscripcion(ctx, claude, entorno)
    ctx.chequear()
    return claude, entorno


def correr_claude(ctx, comando, cwd, entorno):
    """Corre `claude -p` mostrando los eventos en el log; corta si usa una clave API.
    Devuelve el evento result. Lo usan los botones "Revisar con IA" (6c) y "Generar reporte" (6d)."""
    assert "--dangerously-skip-permissions" not in comando
    estado = {"api": False, "resultado": None}

    def al_linea(linea):
        texto = formatear_evento(linea, estado)
        if estado["api"]:
            ctx.abortar()
        return texto

    codigo = ctx.correr(comando, cwd=str(cwd), env=entorno, formatear=al_linea)
    if estado["api"]:
        raise ErrorIA("Se cortó: estaba usando una clave API.")
    if codigo != 0 and not estado["resultado"]:
        raise ErrorIA(f"claude terminó con código {codigo}.")
    return estado["resultado"]


def motor():
    """'local' o 'claude': lo elegido en la tuerca de Configuración (datos/preferencias.json);
    si no se eligió nada, config.IA_MOTOR."""
    return preferencias.motor_ia()


def disponible():
    """(True, "") si se puede revisar con el motor elegido (motor()); si no, (False, motivo).
    Lo usa la web para habilitar "Revisar con IA", la casilla del Run y la IA del Batch Run."""
    if motor() == "local":
        return ia_local.disponible()
    if ruta_claude():
        return True, ""
    return False, MENSAJE_SIN_CLAUDE


def revisar(ctx, repo=None, severidades=None, carpetas=(), ruta_base=None, bandeja="principal"):
    """Revisión IA de los 'nuevo' con el motor elegido (motor(): local o claude).

    La llaman el botón "Revisar con IA", el Run (corrida.py) y el Batch Run. Con el motor local
    devuelve un evento con la misma forma que el `result` de Claude (lo lee batch._fallo_de_ia).
    """
    if motor() != "local":
        return revisar_claude(ctx, repo, severidades, carpetas, ruta_base, bandeja)
    ok, motivo = ia_local.disponible()
    if not ok:
        raise ErrorIA(f"IA local: {motivo}.")
    try:
        resumen = ia_local.revisar(ctx, repo, severidades, ruta_base, bandeja)
    except ia_local.ErrorIALocal as error:
        raise ErrorIA(f"IA local: {error}") from error
    return {"type": "result", "subtype": "success", "is_error": False, **resumen}


def revisar_claude(ctx, repo=None, severidades=None, carpetas=(), ruta_base=None, bandeja="principal"):
    """La skill con claude -p: chequea la suscripción y la corre. Devuelve el evento result.

    `bandeja`: por defecto solo la principal (bandejas.py); "todas" suma la secundaria.
    """
    claude, entorno = preparar(ctx)
    comando = armar_comando(claude, repo, severidades, carpetas, ruta_base, bandeja=bandeja)
    ctx.log("Lanzando: claude -p /revisar-hallazgos (permisos mínimos, modo dontAsk)")
    return correr_claude(ctx, comando, RAIZ, entorno)
