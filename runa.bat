@echo off
rem Uso: runa CARPETA  - escanea la carpeta con Semgrep y guarda los hallazgos en datos\runa.db
rem Usa el .venv del proyecto, no hace falta activarlo. Anda desde cualquier carpeta.
rem OJO: este archivo tiene que quedar en ASCII puro (cmd rompe con acentos o rayas largas).
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
"%~dp0.venv\Scripts\python.exe" -m runa %*
