# PRUEBAS — checklist de runa

Todo en **PowerShell**, parado en la carpeta del proyecto (`...\hackhive\runa`).

> Si `Activate.ps1` da error de permisos, corré una vez:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

---

## Fase 0 — Base

### 1. git
```powershell
git log --oneline
```
- [ ] Aparece el primer commit (`Commit 0: SPEC, CLAUDE.md y .gitignore de runa`).
- [ ] `git status` NO muestra `.venv/` (está ignorado).

### 2. Entorno con Semgrep
```powershell
.\.venv\Scripts\semgrep.exe --version
```
- [ ] Imprime un número de versión (ej. `1.x.y`).

Si no existe el `.venv`, recrearlo:
```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Escaneo del objetivo vulnerable (el ✅ de la Fase 0)
```powershell
$env:PYTHONUTF8=1
.\.venv\Scripts\semgrep.exe scan --config p/default --config p/secrets --config p/nodejsscan --metrics=off objetivo-vulnerable
```
(La primera vez baja las reglas de internet; tarda unos segundos.)

Bugs plantados que **tiene que** encontrar:

| # | Archivo | Línea aprox. | Bug |
|---|---------|--------------|-----|
| # | Archivo | Línea | Bug | Regla que lo detecta |
|---|---------|-------|-----|----------------------|
| 1 | `app.py` | 19 | Inyección SQL (f-string en `cursor.execute`) | `tainted-sql-string`, `formatted-sql-query` |
| 2 | `app.py` | 28 | XSS reflejado (HTML armado con el input) | `raw-html-format`, `directly-returned-format-string` |
| 3 | `config.py` | 6 y 14 | Secretos hardcodeados (clave AWS + `SECRET_KEY` de Flask) | `detected-aws-access-key-id-value`, `avoid_hardcoded_config_SECRET_KEY` |
| 4 | `server.js` | 13 | Inyección SQL (concatenación en `db.query`) | `node_sqli_injection` (pack `p/nodejsscan`) |
| 5 | `server.js` | 21-22 | XSS reflejado (`res.send` con el input) | `express_xss`, `raw-html-format` |

Resultado esperado (verificado el 2026-12-05, Semgrep 1.188.0): **16 hallazgos, 0 errores**.
Además salen 2 extra no plantados pero ciertos: `debug-enabled` (app.py:32) y falta de CSRF
en Express (server.js:8).

- [ ] Semgrep lista hallazgos en los 3 archivos.
- [ ] Aparecen los 5 bugs de la tabla.

---

## Dudas / pendientes anotados

- **OneDrive:** el SPEC recomienda que runa viva fuera de OneDrive. Hoy está en
  `OneDrive\Desktop\...\hackhive\runa` (ahí lo dejaste). Funciona, pero OneDrive puede
  sincronizar el `.venv` (miles de archivos) y la base. Decisión abierta: ¿moverlo?
- **`PYTHONUTF8=1`:** en Windows, Semgrep puede fallar al leer/imprimir caracteres
  no-ASCII (los comentarios en español) si la consola no está en UTF-8. Con esa variable
  se evita. En la Fase 1 el comando `runa` la va a setear solo.
- **Reglas:** con `p/default` solo NO alcanza: se le escapan la SQLi de JS y la clave AWS.
  Por eso se suman `p/secrets` y `p/nodejsscan` (necesitan internet para bajarse). Decisión
  abierta: ¿guardar las reglas localmente para escanear offline y que no cambien entre corridas?
- **Claves de ejemplo:** Semgrep ignora a propósito las claves de ejemplo de la doc de AWS
  (`AKIA...EXAMPLE`). En el objetivo usamos claves falsas inventadas. Ojo en repos reales:
  una clave con "EXAMPLE" no va a aparecer (está bien, casi siempre es de juguete).
- **Duplicados:** un mismo bug dispara varias reglas (la SQLi de app.py:19 sale 4 veces).
  En la Fase 1/2 conviene agruparlos por archivo+línea para no inflar el reporte.
