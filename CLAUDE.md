# CLAUDE.md — instrucciones para trabajar en runa

> Este archivo es para el agente (Claude). Dice **cómo** se trabaja en este repo.
> El **qué** y el **por qué** del producto están en [SPEC.md](SPEC.md). Los pasos de
> prueba manual están en [PRUEBAS.md](PRUEBAS.md).

## Qué es

Herramienta de **hackhive** para **buscar bugs en código fuente (SAST)** para bug bounty.
Hermana de **mirador** (`..\mirador`, clon de Burp), pero separada:

- mirador = **dinámico** (app corriendo, tráfico HTTP).
- runa = **estático** (lee los archivos del repo, caja blanca).

"runa" = descifrar los símbolos del código para revelar lo oculto.

## Arquitectura (ya decidida, no se discute)

```
 carpeta/repo ──► Semgrep (capa 1: patrones) ──► parser ──► SQLite (datos/runa.db)
                                                               │
                         ┌─────────────────────────────────────┤
                         ▼                                     ▼
          skill de Claude Code (capa 2: IA)          reporte HTML (sin servidor)
          completa nota_ia / ajusta severidad        + export a bug-bounty-assistant
                         ▲                                     ▲
                         └──────── web local NiceGUI ──────────┘   (Fase 6, misma runa.db)
                                   (botones: Run, Revisar con IA vía claude -p, Generar reporte)
```

- **Python 3.10**, un solo entorno `.venv`. Windows.
- **Motor: Semgrep.** NO escribir un analizador propio con regex.
- **La IA NO es por API**: es un skill de Claude Code que lee los hallazgos de la base.
  Se corre a mano en VS Code o desde la web con `claude -p` (suscripción del usuario).
- **IA local (por defecto):** la revisión de la web / Run / Batch y `runa revisar` usan un modelo
  de **Ollama en 127.0.0.1** (`ia_local.py`) para no gastar cuota. Se cambia a Claude (`claude -p`)
  en la **tuerca ⚙ de la web** (se guarda en `datos/preferencias.json`; sin elegir nada vale
  `config.IA_MOTOR = "local"`). "Generar reporte" siempre usa Claude.
- **Salida:** SQLite + reporte HTML que se abre solo en el navegador.
- **Web (Fase 6):** NiceGUI, solo `127.0.0.1`, **misma `datos/runa.db`** que la CLI. La web
  no tiene lógica propia: llama a las mismas funciones que la CLI (por eso toda lógica nueva,
  como el export de la Fase 5, va en una función reutilizable, no dentro de `__main__.py`).
- **Protocolo de hallazgos** (contrato estable, ver SPEC.md): `id, archivo, linea, regla,
  severidad, categoria, fragmento, estado, nota_ia, origen_repo`.
- Export de hallazgos `confirmado` (= real **y reportable**; nunca `no-paga`): al formato que YA usa el bug-bounty-assistant
  (`findings/<programa>/`, skill `report-builder`). No inventar formato propio.

## Convenciones

1. **Lógica pura separada de la presentación** (parser, base, reporte en módulos propios, testeables).
2. **Una responsabilidad por módulo.**
3. **Código simple y comentado en español. Primero que funcione.**
4. Si algo queda dudoso, anotarlo en `PRUEBAS.md`, no inventar.
5. Código, comentarios, variables y commits: **en español**.

## Comandos

```powershell
# Versión de Semgrep (confirma el entorno)
.\.venv\Scripts\semgrep.exe --version

# Escaneo manual con Semgrep contra el objetivo de prueba (Fase 0)
$env:PYTHONUTF8=1
.\.venv\Scripts\semgrep.exe scan --config p/default --config p/secrets --config p/nodejsscan --metrics=off objetivo-vulnerable

# Escanear una carpeta y guardar los hallazgos en datos\runa.db (Fase 1)
.\runa.bat objetivo-vulnerable     # = .venv python -m runa <carpeta> [--base x.db] [--origen nombre] [--abrir] [--todo]
                                   # por defecto saltea examples/docs/tests/fixtures/*.md (config.EXCLUIR_RUIDO); --todo no
                                   # también deja armado reportes\runa-<repo>.html

# Regenerar el reporte HTML desde la base y abrirlo (Fase 2/3)
.\runa.bat reporte [--repo R] [--ocultar-fp (oculta FP y no-paga)] [--estado E,E] [--severidad S,S] [--no-abrir] [--salida x.html]

# Triage (Fase 3): ver ids y marcar estado (nuevo / revisado / confirmado / no-paga / falso-positivo)
# confirmado = real Y reportable (lo único que se exporta) · no-paga = real pero no se paga · falso-positivo = no es real
.\runa.bat listar [--repo R] [--estado E,E] [--severidad S,S]
.\runa.bat marcar <id o comienzo del id> [<id>...] --estado falso-positivo [--severidad crítica] [--nota "..."]

# Revisión IA (Fase 4): la hace el skill /revisar-hallazgos (Claude Code, SIN API)
.\runa.bat contexto [--estado nuevo] [--repo R] [--id X] [--alrededor 20]   # lo que lee la IA
.\runa.bat aplicar datos\revisiones\revision-AAAAMMDD-HHMM.json             # lo que escribe la IA

# Revisión IA LOCAL (Ollama, sin cuota de Claude): marca los "nuevo" igual que la skill
.\runa.bat revisar [--repo R] [--severidad S,S] [--id X,Y] [--bandeja todas] [--modelo qwen2.5-coder:7b]

# Limpiar el historial de hallazgos (sin --si solo cuenta). En la web: botón Limpiar (borra lo filtrado)
.\runa.bat borrar [--repo R] [--estado E,E] [--severidad S,S] --si

# Cerrar un programa terminado: repos clonados + hallazgos + scope + reportes HTML (sin --si pide
# escribir el nombre). En la web: Scope + Run -> "Cerrar programa"; y "Borrar repo" para uno suelto
.\runa.bat borrar --programa <P> [--incluir-exportados] [--si]

# Bandejas (ruido de Semgrep): estadísticas por regla, % falsos positivos y silenciado
# (5+ revisados y 90%+ FP -> sus "nuevo" van solos a la bandeja secundaria; umbrales en config.py)
.\runa.bat reglas [--silenciar <check_id> | --reactivar <check_id>]

# Organizaciones enteras del scope (github.com/<org>): listar sus repos públicos (API de GitHub, sin forks
# ni archivados; GITHUB_TOKEN opcional) y agregar los elegidos a "Repos para escanear". En la web: "Ver repos"
.\runa.bat org --programa <P> [--org <org> [--agregar a,b | --todos]]
# contexto / reporte usan la bandeja principal; listar muestra todas. Cambiar con --bandeja principal|secundaria|todas

# Export (Fase 5): confirmados -> ..\bug-bounty-assistant\findings\<P>\runa-<id>\ (finding.json + codigo.txt)
.\runa.bat exportar --programa <P> [--repo R] [--assistant ruta]   # scope: scope\<P>.scope.json del assistant, o si no existe el CSV de <P> importado en runa.db (solo repos que pagan)

# Web local (Fase 6): http://127.0.0.1:8090, misma datos\runa.db. Ctrl+C la cierra
# Pestañas: Hallazgos · Scope + Run (CSV de HackerOne -> elegir repos -> clonar + Semgrep) · Mis reportes
# (Mis reportes tiene el botón Generar reporte: export + report-builder del assistant)
.\runa.bat web [--puerto 8090] [--base x.db] [--no-abrir]

# Tests (sin red). Con $env:RUNA_TEST_SEMGREP=1 corre también el de punta a punta (usa red)
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```

Módulos (`runa/`): `config.py` (rutas, packs de reglas) · `escaneo.py` (corre Semgrep) ·
`hallazgos.py` (parser + deduplicado, lógica pura) · `base.py` (SQLite, migra sola columnas nuevas) · `reporte.py` (HTML, lógica pura) ·
`contexto.py` (Markdown para la IA, lógica pura) · `exportar.py` (export al assistant, respeta su
scope; `exportar()` la reusa la web) · `panel.py` (lógica de la web: filtros, programas, Mis
reportes; pura) · `web.py` (NiceGUI, solo dibuja; `raiz()` es la página) · `scope_h1.py` (CSV de
scope de HackerOne, pura) · `trabajos.py` (un trabajo a la vez en segundo plano, log + Cancelar que
mata el proceso; `GESTOR` único) · `corrida.py` (botón Run: clonar/actualizar + escanear) ·
`ia_local.py` (revisión con Ollama en localhost: clasifica el repo, un JSON con schema por hallazgo,
valida contra enums y marca con `base.marcar`; JSON de auditoría en `datos/revisiones/revision-local-*`) ·
`preferencias.py` (datos/preferencias.json: motor de IA elegido en la tuerca; el modo oscuro va en
app.storage de NiceGUI) · `ia.py` (`ia.motor()` / `ia.revisar` elige el motor según preferencias; `ia.disponible()` para la web; botón "Revisar con IA": `claude -p "/revisar-hallazgos ..."` con `--permission-mode dontAsk`,
`--allowedTools` solo de runa + `Edit(./datos/revisiones/**)`, sin variables de API, exige
`claude auth status` = claude.ai; flags verificadas en la doc oficial, ver PRUEBAS.md 6c) ·
`reportar.py` (botón "Generar reporte": `exportar()` + `claude -p "/report-builder ..."` con cwd = assistant,
solo puede escribir `Edit(./findings/<P>/runa-*/report.md)`, sin Bash ni red; no pisa report.md salvo "rehacer") ·
`github_org.py` (API pública de GitHub: repos de una org, solo lectura, User-Agent genérico) ·
`bandejas.py` (principal / secundaria según la metadata de la regla + historial por regla + silenciado;
la bandeja se calcula al leer, no se guarda) · `limpieza.py` (Cerrar programa / Borrar repo: plan → resumen → borrar; solo adentro de repos/, reportes/,
datos/ y findings/<P>/runa-*; si falla el disco la base no se toca; la base va en una transacción) ·
`__main__.py` (CLI). `runa contexto` muestra el "Alcance según el scope" (instruction del CSV). Tablas de `runa.db`: `hallazgos`, `programas`, `scope`, `reglas_silenciadas`.
Ejemplos reales de CSV: `ejemplos/scopes_vercel.csv`, `ejemplos/scopes_twilio.csv` (sin esquema,
orgs enteras y un repo que no paga) y `ejemplos/scopes_netflix.csv` (repos como OTHER, URL en
instruction). Los usan los tests.
Skill de la capa IA: `.claude/skills/revisar-hallazgos/SKILL.md`. La IA escribe en la base
**solo vía `runa aplicar` / `runa marcar`** (validan id, estado y severidad), nunca SQL a mano.
Severidad ajustada (`severidad_ajustada = 1`) y `estado` / `nota_ia` no se pisan al re-escanear.
El reporte HTML: un solo archivo, CSS adentro, **sin JS ni recursos externos**, y **todo texto del
repo escaneado se escapa** (`reporte._e`): el código ajeno nunca se ejecuta en el reporte.
En la web, el texto del repo escaneado va **solo** por `ui.label` / tabla, **nunca** `ui.html` ni
`ui.markdown`. La web abre una conexión corta a la base por operación (no traba a la consola).
Tests de la web: `nicegui.testing.user_simulation` (usuario simulado, sin navegador).
`runa.bat` tiene que quedar en **ASCII puro** (cmd rompe con acentos o rayas largas).

Recrear el entorno desde cero:

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Objetivo de prueba

`objetivo-vulnerable/`: archivos chicos con bugs **plantados a propósito** (SQLi, secreto
hardcodeado, XSS), más un **falso positivo plantado** (`cli.js`: Semgrep ve "RegExp" en un
`split(path.sep)` de una CLI; la IA lo tiene que descartar). Se escanea esto para probar todo,
nunca repos reales durante el desarrollo.
Los "secretos" ahí son **falsos**.

## Flujo de trabajo (obligatorio)

- **Una fase por vez, en orden** (las de SPEC.md). Al terminar cada una: tests en verde,
  explicación en español simple, `PRUEBAS.md` actualizado, commit si quedó verde, y
  **PARAR** hasta el "siguiente".
- No reconstruir lo que ya anda.

## Seguridad y git (reglas duras)

- **NUNCA commitear** `datos/`, `.venv/`, reportes generados ni repos de terceros (`repos/`).
  Los hallazgos de repos reales pueden contener secretos ajenos.
- **Nunca** mandar el email ni datos personales del usuario a servicios externos.
- Semgrep se corre con `--metrics=off` (no mandar telemetría).
- **Web solo en localhost** (`127.0.0.1`), nunca `0.0.0.0`.
- **Ollama solo en localhost** (`config.OLLAMA_URL`; `ia_local._url` rechaza otro host): el código
  de los repos escaneados nunca sale de la PC.
- **`claude -p` (Fases 6c/6d):** solo con la suscripción, **nunca por API** (que no se cuele
  una `ANTHROPIC_API_KEY` del entorno). Verificar las flags en la documentación oficial antes
  de programar, no inventarlas. Permisos mínimos con `--allowedTools`. **Prohibido
  `--dangerously-skip-permissions`.** Si `claude` no está en el PATH, botón deshabilitado con
  "corré la skill desde VS Code". Un trabajo a la vez, en segundo plano, con log y Cancelar.
- **CSV de scope de HackerOne:** leer con el módulo `csv`; repos de filas `SOURCE_CODE` u `OTHER`,
  con la URL en `identifier` o, si no, en `instruction`; pagan solo con bounty y submission en
  `true` y sin una línea que declare la fila "out of scope"; org sola (`github.com/<owner>`) **no se clona**; clonar con
  `git clone --depth 1` en `repos/<owner>__<repo>`; ningún repo tildado por defecto. Detalle
  completo en SPEC.md ("Reglas del CSV de scope de HackerOne").
