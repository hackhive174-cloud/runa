"""Correr Semgrep sobre una carpeta y devolver su salida JSON (como dict).

Este módulo solo habla con Semgrep. No sabe nada de la base ni del protocolo.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from runa.config import EXCLUIR_RUIDO, REGLAS


class ErrorEscaneo(Exception):
    """Semgrep no corrió o devolvió algo que no se puede leer."""


def ruta_semgrep():
    """Busca semgrep.exe: primero en el mismo .venv que corre runa, después en el PATH."""
    junto_a_python = Path(sys.executable).parent / ("semgrep.exe" if os.name == "nt" else "semgrep")
    if junto_a_python.exists():
        return str(junto_a_python)
    en_path = shutil.which("semgrep")
    if en_path:
        return en_path
    raise ErrorEscaneo("No encuentro semgrep. ¿Activaste el .venv e instalaste requirements.txt?")


def armar_comando(semgrep, reglas=None, excluir=None):
    """La línea de comando de Semgrep. `excluir`: None = EXCLUIR_RUIDO; () = no excluir nada."""
    comando = [semgrep, "scan", "--json", "--quiet", "--metrics=off"]
    for regla in reglas or REGLAS:
        comando += ["--config", regla]
    for patron in EXCLUIR_RUIDO if excluir is None else excluir:
        comando.append(f"--exclude={patron}")
    comando.append(".")
    return comando


def correr_semgrep(carpeta, reglas=None, al_lanzar=None, excluir=None):
    """Escanea `carpeta` y devuelve el dict del JSON de Semgrep.

    Se corre CON la carpeta como directorio actual y objetivo ".", así las rutas de
    los hallazgos salen relativas a la carpeta escaneada (app.py, src/x.js...).
    `al_lanzar(proceso)`: opcional, recibe el proceso de Semgrep apenas arranca
    (la web lo usa para poder matarlo con el botón Cancelar).
    `excluir`: patrones --exclude (None = config.EXCLUIR_RUIDO: ejemplos, docs, tests...; () = nada).
    """
    carpeta = Path(carpeta).resolve()
    if not carpeta.is_dir():
        raise ErrorEscaneo(f"No existe la carpeta: {carpeta}")

    comando = armar_comando(ruta_semgrep(), reglas, excluir)

    # En Windows, sin UTF-8 Semgrep puede romperse con acentos (ver PRUEBAS.md, Fase 0)
    entorno = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    with subprocess.Popen(
        comando, cwd=carpeta, env=entorno, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proceso:
        if al_lanzar:
            al_lanzar(proceso)
        salida, errores = proceso.communicate()

    # Semgrep devuelve 0 (sin hallazgos o con hallazgos) o 1 (hallazgos con --error).
    # Cualquier otro código es un fallo real (reglas que no bajan, sin red, etc.).
    if proceso.returncode not in (0, 1):
        raise ErrorEscaneo(
            f"Semgrep falló (código {proceso.returncode}):\n{(errores or '').strip()[-2000:]}"
        )
    try:
        return json.loads(salida)
    except json.JSONDecodeError as error:
        raise ErrorEscaneo(f"La salida de Semgrep no es JSON válido: {error}") from error


def origen_de(carpeta):
    """Arma el texto de `origen_repo`: nombre de la carpeta + commit de git si hay.

    Ej: "objetivo-vulnerable@343160e". Si no es un repo git, solo el nombre.
    """
    carpeta = Path(carpeta).resolve()
    try:
        proceso = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=carpeta,
            capture_output=True, text=True, timeout=10,
        )
        if proceso.returncode == 0 and proceso.stdout.strip():
            return f"{carpeta.name}@{proceso.stdout.strip()}"
    except (OSError, subprocess.SubprocessError):
        pass  # sin git instalado: seguimos sin commit
    return carpeta.name
