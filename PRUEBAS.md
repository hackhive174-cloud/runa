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

## Fase 1 — Escaneo + guardado

### 1. Tests automáticos (sin red, ~1 s)
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK` (19 tests + 1 salteado: el de punta a punta).

Con el de punta a punta (corre Semgrep de verdad, usa red, ~30 s):
```powershell
$env:RUNA_TEST_SEMGREP=1
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
Remove-Item Env:RUNA_TEST_SEMGREP
```
- [ ] `Ran 20 tests ... OK`.

### 2. Escanear el objetivo con el comando `runa`
```powershell
.\runa.bat objetivo-vulnerable
```
(En `cmd` alcanza con `runa objetivo-vulnerable`. En PowerShell hace falta el `.\`.)

Salida esperada (verificada el 2026-12-05):
```
Semgrep disparó 16 reglas -> 8 hallazgos (deduplicados por archivo + líneas). Nuevos: 8, ya conocidos: 0.

  [   alta] app.py:19                inyección SQL                2535744e5026
  [   alta] config.py:6              secretos hardcodeados        366d98df27e3
  [   alta] config.py:14             secretos hardcodeados        3866b10bb2e5
  [   alta] server.js:13             inyección SQL                f8fdd72b7c98
  [   alta] server.js:22             XSS                          43a311d13182
  [  media] app.py:28                XSS                          25ad463fe3c3
  [  media] app.py:32                código de depuración activo  5e4861d8e2ac
  [   baja] server.js:8              CSRF                         31d828f0fe82
```
- [ ] 16 disparos de Semgrep quedan en **8 hallazgos**: cada bug aparece una sola vez.
- [ ] Están los 5 bugs plantados (app.py:19, app.py:28, config.py:6, server.js:13, server.js:22).
- [ ] Se creó `datos\runa.db` (y `git status` NO la muestra).

### 3. Re-escanear no duplica
```powershell
.\runa.bat objetivo-vulnerable
```
- [ ] Dice `Nuevos: 0, ya conocidos: 8`. Los ids son los mismos.

### 4. Mirar la base por dentro (todos los campos)
```powershell
.\.venv\Scripts\python.exe -X utf8 -c "import sqlite3; c=sqlite3.connect('datos/runa.db'); c.row_factory=sqlite3.Row; r=c.execute(\"select * from hallazgos where archivo='app.py' and linea=19\").fetchone(); [print(k, '=', r[k]) for k in r.keys()]"
```
- [ ] Aparecen los 10 campos del protocolo: `id, archivo, linea, regla, severidad, categoria,
      fragmento, estado (= nuevo), nota_ia (vacía), origen_repo (= objetivo-vulnerable@<commit>)`.
- [ ] Y los de apoyo: `linea_fin, mensaje, reglas` (las 5 reglas que dispararon) y `escaneado_en`.
- [ ] `fragmento` tiene el código real con número de línea (`  19 |     cursor.execute(f"SELECT ...`).

### Cómo se decide cada campo (para revisar si estás de acuerdo)
- **Deduplicado:** se juntan los disparos del **mismo archivo cuyos rangos de líneas se pisan**
  (no solo la línea exacta: la SQLi de app.py venía como 16-19 + 19, y el XSS de JS como 21-22 + 22).
  Un rango de más de 10 líneas no se junta con nada (no se "come" bugs distintos).
- **linea / regla:** las del disparo más preciso (rango más angosto; si empatan, el más severo).
- **severidad:** la más alta del grupo. Semgrep `ERROR`→alta, `WARNING`→media, `INFO`→baja.
- **categoria:** primero por el nombre de la regla (`sql`, `xss`, `secret`...), después por CWE.
- **id:** hash de `repo + archivo + línea + categoría` (sin el commit). Re-escanear el mismo repo
  da los mismos ids, y **no pisa `estado` ni `nota_ia`** (lo que marques en la Fase 3 queda).

---

## Fase 2 — Reporte HTML

### 1. Tests automáticos (sin red)
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)` — 31 tests (11 nuevos del reporte).

### 2. Generar y abrir el reporte desde la base
```powershell
.\runa.bat reporte --repo objetivo-vulnerable
```
- [ ] Dice `runa: reporte con 8 hallazgos -> ...\runa\reportes\runa-objetivo-vulnerable.html`.
- [ ] Se abre solo en el navegador (es un archivo local: la barra dice `file:///...`).

Variantes:
- `.\runa.bat reporte` → todos los repos de la base, en `reportes\runa-todos.html`.
- `--no-abrir` → solo lo genera. `--salida otra\ruta.html` → otro lugar.
- `.\runa.bat objetivo-vulnerable` (escanear) **también** deja el reporte armado y muestra
  la ruta en la última línea (`Reporte: ...`). Con `--abrir` lo abre al terminar.

### 3. Qué tenés que ver en el reporte
- [ ] Arriba, el resumen: **0 crítica · 5 alta · 2 media · 1 baja · 0 info · 8 total**
      (las cajas con 0 se ven apagadas; las otras son links a su sección).
- [ ] Un índice: Alta (inyección SQL 2, secretos hardcodeados 2, XSS 1) · Media (XSS 1,
      código de depuración activo 1) · Baja (CSRF 1).
- [ ] Las secciones van **Alta → Media → Baja**, y dentro, por categoría.
- [ ] Cada tarjeta muestra: severidad (etiqueta de color), `archivo:línea`, categoría,
      estado (`nuevo`), regla, "+N reglas más detectaron lo mismo" (se despliega con un click),
      el mensaje de Semgrep y el código con las **líneas del bug resaltadas en rojo**.
- [ ] Desconectá internet y recargá (F5): se ve igual (no usa nada de afuera).

### Cómo está hecho (para revisar)
- Un solo `.html` con el CSS adentro. **Sin JavaScript** y sin CDN, fuentes ni imágenes externas.
- Todo texto que sale del repo escaneado (código, mensajes, nombres de archivo) se **escapa**:
  un repo malicioso con `<script>` en el código no puede ejecutar nada en tu navegador (hay test).
- El reporte se arma desde la **base**, no del escaneo: así va a mostrar el `estado` y la
  `nota_ia` cuando existan (Fases 3 y 4). Ya están preparados en la tarjeta.
- `reportes/` está en `.gitignore` (tiene código y secretos de repos ajenos).

---

## Fase 3 — Triage (marcar estado)

Estados: `nuevo` (el inicial) · `revisado` · `confirmado` · `falso-positivo`.

### 1. Tests automáticos (sin red)
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)` — 48 tests (17 nuevos en `test_triage.py`).

### 2. Ver qué hay para marcar
```powershell
.\runa.bat listar
```
- [ ] Tabla con `id · severidad · estado · dónde · categoría`; los 8 en `nuevo`.

Filtros (se combinan; varios valores con coma):
```powershell
.\runa.bat listar --estado nuevo,revisado
.\runa.bat listar --severidad alta
.\runa.bat listar --repo objetivo-vulnerable --estado confirmado
```

### 3. Marcar uno como falso positivo (la prueba pedida)
```powershell
.\runa.bat marcar 3866b10bb2e5 --estado falso-positivo
```
- [ ] Dice `3866b10bb2e5: nuevo -> falso-positivo`.
- Alcanza con el comienzo del id (mínimo 4 caracteres): `.\runa.bat marcar 3866 --estado falso-positivo`.
- Varios de una: `.\runa.bat marcar 2535 25ad --estado revisado`.
- Un id que no existe o es ambiguo da `ERROR` y no toca nada (los demás de la lista sí se marcan).

### 4. El estado sobrevive a un nuevo escaneo
```powershell
.\runa.bat objetivo-vulnerable
```
- [ ] Dice `Nuevos: 0, ya conocidos: 8` y en la tabla `config.py:14` sigue en `falso-positivo`.

### 5. Reporte ocultando los falsos positivos
```powershell
.\runa.bat reporte --repo objetivo-vulnerable --ocultar-fp
```
- [ ] Dice `runa: reporte con 7 hallazgos (1 falso(s) positivo(s) oculto(s))`.
- [ ] En el navegador: resumen **4 alta · 2 media · 1 baja · 7 total**, debajo
      `Estados: nuevo: 7 · 1 falso(s) positivo(s) oculto(s)`, y `config.py:14` **no aparece**.

### 6. ...pero sigue en la base
```powershell
.\runa.bat listar --estado falso-positivo
```
- [ ] Aparece `3866b10bb2e5 ... falso-positivo  config.py:14`.

### 7. Reporte completo (sin `--ocultar-fp`)
```powershell
.\runa.bat reporte --repo objetivo-vulnerable
```
- [ ] Están los 8. El falso positivo se ve **apagado y con la etiqueta tachada**.
- [ ] `confirmado` = etiqueta roja llena, `revisado` = celeste, `nuevo` = gris.
- Otros filtros del reporte: `--estado confirmado` (solo lo confirmado) y `--severidad alta,media`.

### Volver todo a "nuevo" (para repetir la prueba)
```powershell
.\runa.bat marcar 3866 --estado nuevo
```

---

## Fase 4 — Revisión IA (skill en Claude Code, SIN API)

La IA es **Claude Code** con tu suscripción. runa no llama a ninguna API ni pide claves:
solo le da a Claude el contexto (`runa contexto`) y recibe sus decisiones (`runa aplicar`).

Piezas nuevas:
- Skill: [.claude/skills/revisar-hallazgos/SKILL.md](.claude/skills/revisar-hallazgos/SKILL.md)
- `runa contexto` → hallazgos pendientes + ±20 líneas del archivo real (bug marcado con `>>`).
- `runa aplicar <revision.json>` → aplica estado / severidad / nota_ia de muchos de una vez.
- `runa marcar ... --nota "..." --severidad crítica` → lo mismo a mano, de a uno.
- La base guarda `carpeta` (ruta del repo), `severidad_semgrep` (original) y
  `severidad_ajustada`. Una base vieja se migra sola al abrirla.

### 1. Tests automáticos
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)` — 65 tests (17 nuevos en `test_revision.py`).

### 2. Preparar (base con los 8 en "nuevo")
```powershell
.\runa.bat marcar 2535 366d 3866 f8fd 43a3 25ad 5e48 31d8 --estado nuevo
.\runa.bat objetivo-vulnerable
```
(Re-escanear hace falta UNA vez si la base es de antes de la Fase 4: así guarda la ruta del repo.)
Ojo: las severidades ajustadas quedan fijas aunque vuelvas el estado a "nuevo" (ver dudas).

### 3. Invocar el skill desde Claude Code
Abrí Claude Code **en la carpeta `runa`** (para que encuentre `.claude/skills/`) y escribí:
```
/revisar-hallazgos
```
o en palabras: "revisá los hallazgos nuevos de runa". Para un solo repo:
`/revisar-hallazgos solo los de objetivo-vulnerable`.

Lo que hace Claude, en orden (lo vas viendo):
1. `runa listar --estado nuevo`
2. `runa contexto --estado nuevo` (y abre/busca en el repo si necesita más)
3. Razona cada uno: origen del dato → lugar peligroso → protecciones → impacto.
4. Escribe `datos\revisiones\revision-AAAAMMDD-HHMM.json` con sus decisiones.
5. `runa aplicar <ese json>` → `runa listar` → `runa reporte --ocultar-fp`.

### 4. Resultado esperado con objetivo-vulnerable (verificado el 2026-12-05)
```
  2535744e5026  crítica    confirmado      app.py:19      inyección SQL
  f8fdd72b7c98  crítica    confirmado      server.js:13   inyección SQL
  366d98df27e3  alta       confirmado      config.py:6    secretos hardcodeados
  25ad463fe3c3  media      confirmado      app.py:28      XSS
  5e4861d8e2ac  media      falso-positivo  app.py:32      código de depuración activo
  3866b10bb2e5  media      confirmado      config.py:14   secretos hardcodeados
  43a311d13182  media      confirmado      server.js:22   XSS
  31d828f0fe82  baja       falso-positivo  server.js:8    CSRF
```
- [ ] Los 5 bugs plantados quedan **confirmados**, cada uno con su nota.
- [ ] Los 2 extra quedan **falso-positivo** con el por qué: `debug=True` está dentro de
      `if __name__ == "__main__"` (no corre en producción) y CSRF no aplica (solo GET, sin sesión).
- [ ] Severidades ajustadas con motivo: las 2 SQLi suben a **crítica**; XSS de JS baja a media
      (reflejado, sin sesión); SECRET_KEY baja a media (`configurar()` no se llama nunca).
- [ ] Ninguna llamada a API ni pedido de clave.

La IA razona: no es determinista. Otra corrida puede redactar distinto o discutir una severidad;
lo importante es que los 5 reales salgan confirmados y los 2 de ruido como falso positivo.

### 5. Ver el resultado
```powershell
.\runa.bat reporte --repo objetivo-vulnerable --ocultar-fp
```
- [ ] Resumen **2 crítica · 1 alta · 3 media · 6 total**, `confirmado: 6 · 2 falso(s) positivo(s) oculto(s)`.
- [ ] Cada tarjeta tiene el recuadro amarillo **Nota IA** y, si cambió, "severidad ajustada (Semgrep: alta)".

### 6. Nada se pierde al re-escanear
```powershell
.\runa.bat objetivo-vulnerable
```
- [ ] Siguen las 2 críticas, los estados y las notas.

---

## Fase 5 — Export al bug-bounty-assistant

`runa exportar --programa <P>` copia los hallazgos **confirmados** a
`..\bug-bounty-assistant\findings\<P>\runa-<id>\`, con el formato que ya usa su
`report-builder` (una carpeta por hallazgo):
- `finding.json` → tipo, severidad sugerida, archivo:línea, regla, nota_ia, url del repo, fecha.
- `codigo.txt` → la evidencia estática: el código alrededor del bug, marcado con `>>`.
  (En los hallazgos dinámicos del assistant la evidencia es `request.txt`/`response.txt`.)

Respeta el scope del assistant: sin `scope\<P>.scope.json` no exporta nada, y solo exporta
repos que estén en `in_scope_source_code` (y no en `out_of_scope`, que gana).
Re-exportar actualiza `finding.json` y `codigo.txt`, pero **nunca pisa `report.md`**.
La lógica está en `runa/exportar.py` → `exportar(...)`, lista para que la use la web (6d).

### 1. Tests automáticos
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)` — 77 tests (12 nuevos en `test_exportar.py`).

### 2. Sin scope, no exporta
```powershell
.\runa.bat exportar --programa ms
```
- [ ] `ERROR: No existe ...\bug-bounty-assistant\scope\ms.scope.json. Cargá primero el scope...`

### 3. Exportar a un assistant de prueba (sin tocar el real)
```powershell
mkdir $env:TEMP\asist-prueba\scope -Force
'{"programa":"prueba","in_scope_source_code":["https://github.com/hackhive/objetivo-vulnerable"]}' |
  Out-File -Encoding utf8 $env:TEMP\asist-prueba\scope\prueba.scope.json
.\runa.bat exportar --programa prueba --assistant $env:TEMP\asist-prueba
```
- [ ] `6 exportado(s), 0 fuera de scope.` (los 6 confirmados del objetivo).
- [ ] En `findings\prueba\runa-2535744e5026\` hay `finding.json` (con la nota IA) y `codigo.txt`
      (línea 19 marcada con `>>`).
- [ ] Cambiá el scope a otra URL y repetí: `0 exportado(s), 6 fuera de scope` y el motivo de cada uno.

### 4. Con el assistant real (cuando tengas un hallazgo confirmado de un programa)
```powershell
.\runa.bat exportar --programa <programa> [--repo <repo>]
```
Después, en Claude Code abierto en `bug-bounty-assistant`: pedirle el `report-builder` sobre
`findings\<programa>\`.
- [ ] El report-builder escribe `report.md` en cada carpeta `runa-<id>`.

---

## Fase 6a — Web local (esqueleto)

`.\runa.bat web` abre **http://127.0.0.1:8090** (solo localhost; mirador usa 8080/8081).
Usa la **misma `datos\runa.db`** que la consola. Dos pestañas:
- **Hallazgos:** tabla con filtros (programa, repo, estado, severidad). Click en una fila →
  detalle con badges, mensaje de Semgrep, **Nota IA**, ±20 líneas de código y el formulario
  **Marcar** (estado, severidad, nota) que usa `base.marcar` (misma validación que `runa marcar`).
  Cada 5 s mira si la base cambió (ej.: marcaste desde la consola) y refresca la tabla.
- **Mis reportes:** los HTML de `reportes\` (se abren en otra pestaña) y los findings que
  exportó runa al assistant (`findings\<P>\runa-*`): click → `report.md` / `finding.json` /
  `codigo.txt` en texto plano, y botón "Abrir carpeta".

Programas: hasta la Fase 6b salen de los scope del assistant (un repo es de un programa si está
en su `in_scope_source_code`). Código y notas del repo escaneado se muestran SIEMPRE como texto.

Lógica en `runa/panel.py` (pura, testeable); dibujo en `runa/web.py`.

### 0. Instalar NiceGUI (una vez)
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 1. Tests automáticos
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)` — 91 tests (12 en `test_panel.py`, 2 en `test_web.py` con usuario simulado
      de NiceGUI: click en fila, nota con `<script>` que se ve como texto, guardar en la base).

### 2. Abrir la web
```powershell
.\runa.bat web
```
- [ ] Se abre el navegador en `http://127.0.0.1:8090` con la tabla y el resumen
      (`97 hallazgo(s) · confirmado: 6 · ...` con tu base actual).
- [ ] Filtro Repo = `ms` → 11 hallazgos. Sumando Estado = `revisado` → los 3 de `release.yml`.

### 3. Detalle y marcar
- [ ] Click en un hallazgo → nota IA en el recuadro amarillo y el código con `>>` en la línea del bug.
- [ ] Cambiar estado/severidad/nota y **Guardar** → aviso "Guardado en runa.db" y la tabla se actualiza.
- [ ] En otra consola: `.\runa.bat listar --repo ms` → se ve el cambio.

### 4. De la consola a la web
- [ ] Con la web abierta: `.\runa.bat marcar 75a9 --estado nuevo` → en ≤ 5 s la tabla lo muestra
      (si tenías el detalle abierto, apretá "Recargar" para refrescarlo).

### 5. Mis reportes
- [ ] Aparece `runa-ms.html` (y los demás) → click lo abre en otra pestaña.
- [ ] Si exportaste algo (Fase 5), aparece `programa / runa-<id>` con "sin report.md" o
      "report.md listo"; click → se ven los archivos; "Abrir carpeta" abre el Explorador.

### 6. Solo localhost
```powershell
Get-NetTCPConnection -LocalPort 8090 -State Listen
```
- [ ] `LocalAddress` es `127.0.0.1` (no `0.0.0.0`).

Ctrl+C en la consola cierra la web.

---

## Fase 6b — Scope + Run (CSV de HackerOne → clonar → Semgrep)

Pestaña nueva **Scope + Run** en la web:
1. **Subir CSV** de HackerOne (uno o varios). El nombre del programa sale del archivo
   (`scopes_for_<programa>_at_...`) y se puede cambiar antes de **Guardar en runa.db**.
2. **Programas guardados:** cada uno con su tabla de scope (tipo para runa, "no paga",
   instruction). Las **orgs enteras** (`github.com/<owner>`) van aparte con su instruction y
   **no se clonan**. URL / WILDCARD / OTHER salen como "no es para runa".
3. **Repos para escanear:** los repos de todos los programas, **sin duplicar**, con programa,
   paga, si ya está clonado e instruction. **Ninguno viene tildado.** **Run** = por cada tildado:
   `git clone --depth 1` en `repos\<owner>__<repo>` (o actualizar si ya está) + Semgrep + runa.db +
   reporte HTML. Si un repo falla, sigue con el siguiente.
4. **Progreso:** log en vivo y **Cancelar** (mata git/Semgrep). Un trabajo a la vez para toda la web.

Programa + scope quedan en `runa.db` (tablas `programas` y `scope`). El filtro **Programa** de la
pestaña Hallazgos ya los usa (los repos clonados por Run se llaman `owner__repo`).

Piezas: `runa/scope_h1.py` (CSV, pura), `runa/trabajos.py` (segundo plano + Cancelar, lo reusan
6c/6d), `runa/corrida.py` (clonar + escanear), tablas nuevas en `runa/base.py`.

### 1. Tests automáticos
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)` — 111 tests. Nuevos: `test_scope_h1.py` (CSV real de Vercel + reglas + base),
      `test_corrida.py` (trabajos, Cancelar mata el proceso, clonar/actualizar desde un repo git
      local, Run que sigue si un repo falla) y uno más en `test_web.py` (subir CSV, renombrar,
      guardar, ninguno tildado, Run).

### 2. Importar el CSV de Vercel
```powershell
.\runa.bat web
```
Pestaña **Scope + Run** → subir `ejemplos\scopes_vercel.csv`.
- [ ] Aparece con Programa = `vercel` y `no-runa: 8, org: 1, repo: 18`.
- [ ] **Guardar en runa.db** → "1 programa(s) guardado(s)".
- [ ] En "Programas guardados", `vercel` muestra las 27 filas; `*.vercel.app` dice "no paga".
- [ ] "Orgs enteras": `https://github.com/vercel` con su instruction (configuración de repos /
      GitHub Actions; fuera de scope: dependencias, buenas prácticas y bugs del código).
- [ ] "Repos para escanear": 18, ninguno tildado; better-auth muestra su instruction.

### 3. Run con un repo chico (esto SÍ usa red: clona de GitHub)
- [ ] Tildar solo `vercel/ms` → **Run** → el log muestra el clone, Semgrep y
      `vercel__ms@...: N hallazgos`. Queda `repos\vercel__ms\` y `reportes\runa-vercel--ms.html`.
- [ ] Pestaña Hallazgos: aparece el repo `vercel__ms` y, con Programa = `vercel`, se filtran
      sus hallazgos (y los del `ms` viejo, que también es vercel/ms).
- [ ] **Run** otra vez sobre `vercel/ms` → el log dice "Actualizando ... (ya estaba clonado)".

### 4. Cancelar y uno a la vez
- [ ] Tildar un repo grande (ej. `sveltejs/svelte`) → Run → **Cancelar** durante el clone →
      estado "cancelado" y no queda `repos\sveltejs__svelte` a medias.
- [ ] Con un Run andando, apretar Run de nuevo → aviso "Ya hay un trabajo corriendo".

### 5. Re-importar / borrar
- [ ] Subir el mismo CSV de nuevo y guardar → reemplaza el scope (no duplica).
- [ ] "Borrar programa de runa.db" → se va el programa; hallazgos y repos clonados quedan.

---

## Fase 6c — Botón "Revisar con IA" (claude -p con la suscripción, NUNCA API)

Botón **Revisar con IA** en la pestaña Hallazgos: revisa los hallazgos en estado **nuevo** del
filtro actual (Repo y Severidad) corriendo la skill `revisar-hallazgos` con Claude Code en modo
no interactivo. Log en vivo y Cancelar en "Trabajo en segundo plano" (abajo de la tabla, y también
en Scope + Run). La tabla se actualiza sola a medida que la IA aplica sus decisiones.

Cómo se lanza (flags verificadas en la doc oficial de Claude Code y en `claude --help` 2.1.223):
```
claude.exe -p "/revisar-hallazgos solo el repo X ... MODO NO INTERACTIVO ..."
  --permission-mode dontAsk --output-format stream-json --verbose --max-turns 80
  --no-session-persistence [--add-dir <carpetas escaneadas fuera de runa>]
  --disallowedTools WebFetch WebSearch
  --allowedTools "Bash(./.venv/Scripts/python.exe -X utf8 -m runa listar *)" (y contexto,
                 aplicar, marcar, reporte) "Edit(./datos/revisiones/**)"
```
- **Suscripción, no API:** se sacan del entorno `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `ANTHROPIC_BASE_URL`, `ANTHROPIC_PROFILE` y `CLAUDE_CODE_USE_BEDROCK/VERTEX/FOUNDRY` (la doc dice
  que en `-p` la API key se usa SIEMPRE que exista). Antes de lanzar se exige
  `claude auth status` → `authMethod: claude.ai`. Si el evento `init` dice que usa una clave API,
  se corta. Nunca `--dangerously-skip-permissions`.
- Sin `claude` en el PATH → botón deshabilitado con "corré la skill desde VS Code".
- Se usa `claude.exe` directo (no el `claude.cmd` de npm, que pasaría por cmd.exe).
- **Alcance:** `runa contexto` ahora muestra arriba "Alcance según el scope de HackerOne" (la
  instruction del repo y la de la org del mismo dueño, de los CSV importados). La skill lo lee
  primero y marca `falso-positivo` con `FUERA DE ALCANCE:` lo que el programa excluye. Esto también
  vale cuando corrés `/revisar-hallazgos` desde VS Code.

Prueba real hecha (con tu suscripción, modelo haiku, sin tocar hallazgos): `runa listar` permitido,
Write en `datos/revisiones/` permitido, Write en la raíz **negado** (dontAsk), `git status`
permitido (es de solo lectura: la doc dice que esos corren en cualquier modo), `apiKeySource: none`.
Y `/revisar-hallazgos` se carga desde `-p` y respeta el filtro de repo.

### 1. Tests automáticos
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)` — 126 tests. Nuevos: `test_ia.py` (permisos del comando, variables de API
      fuera, auth que no es suscripción, eventos stream-json, "claude" falso que termina bien y
      otro que arranca con clave API y se corta, alcance en contexto) y 2 en `test_web.py`.

### 2. Botón deshabilitado sin claude
- [ ] (Opcional) Abrir la web desde una consola sin `claude` en el PATH → botón gris y el texto
      "Revisar con IA: corré la skill desde VS Code".

### 3. Revisión real (usa tu suscripción)
Escaneá algo con hallazgos nuevos (ej. Run de `vercel/ms` en la 6b, o `.\runa.bat marcar <id> --estado nuevo`).
```powershell
.\runa.bat web
```
- [ ] Hallazgos → Repo = el repo → **Revisar con IA** → el log muestra `Autenticación: claude.ai
      (suscripción) ✓`, `IA iniciada (modelo ..., sin clave API)`, los comandos `→ Bash: ... runa
      contexto ...`, `→ Write: ...datos\revisiones\revision-....json` y `runa aplicar`.
- [ ] Al terminar: `Claude terminó (success): N vueltas` y la tabla muestra los estados nuevos con nota IA.
- [ ] Si el repo tiene instruction en el scope (ej. better-auth), la nota de lo excluido empieza
      con `FUERA DE ALCANCE:`.
- [ ] **Cancelar** a mitad → estado "cancelado"; lo ya aplicado queda, lo demás sigue en "nuevo".
- [ ] Con la revisión andando, Run en Scope + Run → "Ya hay un trabajo corriendo".

---

## Fase 6d — Botón "Generar reporte" (export + report-builder con claude -p)

En **Mis reportes** hay una caja "Generar reporte para HackerOne". Elegís un **Programa**: los que
tienen `scope\<P>.scope.json` en el bug-bounty-assistant, porque sin scope el assistant no hace
nada. Opcionalmente tildás "rehacer los que ya tienen report.md". Al apretar **Generar reporte**, un
solo trabajo en segundo plano:
1. **Exporta** con la misma función de la Fase 5 (`runa exportar`): los confirmados en scope pasan a
   `findings\<P>
una-<id>\` (finding.json + codigo.txt). El log dice cuántos y cuáles se saltearon y por qué.
2. **Redacta**: corre la skill `report-builder` del assistant, que escribe un `report.md` por hallazgo
   (título, CVSS/CWE, resumen, pasos, PoC, impacto, remediación). Aparece solo en la lista de abajo
   con la etiqueta verde "report.md listo"; click → pestaña report.md.

Cómo se lanza (mismas flags verificadas que la 6c):
```
claude.exe -p "/report-builder programa P. Armá report.md SOLO para estas carpetas: ... MODO NO INTERACTIVO ..."
  --permission-mode dontAsk --output-format stream-json --verbose --max-turns 60
  --no-session-persistence --disallowedTools Bash WebFetch WebSearch
  --allowedTools "Edit(./findings/P/runa-*/report.md)"
```
con la carpeta de trabajo = `..ug-bounty-assistant` (así encuentra su skill y su CLAUDE.md).
Suscripción igual que la 6c: sin variables de API, `auth status` = claude.ai, y se corta si `init` trae clave API.
Nunca `--dangerously-skip-permissions`. Sin `claude` en el PATH, el botón queda gris con "corré la skill desde VS Code".
Los `report.md` que ya existen **no se pisan** (pueden tener cambios tuyos), salvo que tildes "rehacer".

Prueba real hecha (tu suscripción, modelo haiku, en una copia temporal del assistant con un finding
falso): `/report-builder` aparece en los comandos y `apiKeySource: none`. Escribió
`runa-abc123
eport.md` y lo marcó INCOMPLETO por falta de PoC dinámica. Write en `findings\prueba\otro.md`
y en `runa-abc123\extra.md` fueron **negados**. Tu `findings\` real no se tocó.

### 1. Tests automáticos
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```
- [ ] `OK (skipped=1)`, 138 tests. Son nuevos `test_reportar.py` y 2 en `test_web.py`:
      - el comando con permisos mínimos y sin skip;
      - un nombre de programa inválido no llega a la regla;
      - `report.md` existente respetado o rehecho;
      - un "claude" falso que exporta y redacta;
      - sin confirmados, sin scope o sin claude, no lanza nada;
      - el botón deshabilitado, y el reporte que aparece solo en Mis reportes.

### 2. Reporte real (usa tu suscripción)
Necesitás un hallazgo **confirmado** de un repo que esté en `in_scope_source_code` del
`scope\<P>.scope.json` del assistant (ej.: confirmados de `ms` y un scope de vercel en el assistant).
```powershell
.\runa.bat web
```
- [ ] Mis reportes → Programa → **Generar reporte** → en el log aparecen, en orden:
      - `Exportados a findings/P: N`;
      - `Autenticación: claude.ai (suscripción) ✓`;
      - `→ Read: ...codigo.txt`;
      - `→ Write: ...report.md`;
      - `report.md escritos: N de N`.
- [ ] El hallazgo pasa a "report.md listo" sin recargar; al abrirlo se ve el borrador.
- [ ] Apretar de nuevo sin "rehacer" → "Todos ya tienen report.md" (no gasta IA).
- [ ] Revisar el borrador antes de mandarlo: **runa ni el assistant envían nada a HackerOne**.

---

## Extra — Limpiar el historial de hallazgos

Al terminar de analizar, se borra lo que ya no querés ver en la base:
- **Web:** en la pestaña Hallazgos, el botón rojo **Limpiar** borra **lo que muestra el filtro actual**.
  - Sin filtros, borra todo.
  - Con Repo = mirador, borra solo mirador.
  - Con Estado = falso-positivo, borra solo esos.
  - Antes pide confirmación, dice cuántos son y avisa si hay confirmados (para que generes el reporte antes).
  - Si hay un trabajo corriendo, no deja borrar.
- **Consola:** `.\runa.bat borrar [--repo R] [--estado E] [--severidad S]` solo dice cuántos borraría;
  con `--si` los borra.
- **Qué NO se borra:** los programas/scope, los reportes HTML de `reportes\` y lo exportado al
  bug-bounty-assistant (`findings\`). No se puede deshacer.

- [ ] Tests: `OK (skipped=1)`, 143 tests (nuevos: `test_borrar.py` y uno en `test_web.py`).
- [ ] Web: filtrar Repo = omarchy → **Limpiar** → el diálogo dice "¿Borrar 65 hallazgo(s)...?" → Borrar →
      desaparecen y omarchy ya no está en el filtro de Repo.

---

## Extra — Scope de org vs. repo listado + progreso del Run

**Scope (arreglo):** en el CSV de Vercel, la fila de la org `github.com/vercel` dice "bugs en el
código: fuera de alcance". Pero vercel/ms, eve, chat, ai, next.js… están **listados aparte** con
bounty: ahí los bugs de código **sí** pagan (HackerOne muestra reportes resueltos en eve y chat).
Antes runa le pasaba la regla de la org a la IA para esos repos, y la IA podía descartarlos como
"FUERA DE ALCANCE". Ahora `runa contexto` dice para cada repo:
- **asset propio, en scope**, más su instruction si tiene (ej. better-auth: solo core library);
- la fila de la org como **extra**, aclarando que sus exclusiones **NO** se aplican a ese repo;
- si un repo de la org **no** está listado (ej. vercel__hyper): vale solo lo que dice la org.

La skill `revisar-hallazgos` (Paso 0) sigue esa misma regla. En tu base no había hallazgos de
vercel descartados por la org: los 6 "FUERA DE ALCANCE" que hay son de better-auth y están bien.

**Progreso del Run:**
- **Barra "N/M · repo N de M: owner/repo"** y tiempo transcurrido en "Trabajo en segundo plano".
- **Latido:** cada minuto el log dice `… Semgrep sobre X: sigue trabajando (N min)`. Un repo
  grande puede tardar 15 minutos o más, pero ya no parece trabado.
- **git en silencio** (`--quiet`): no más cientos de líneas "Updating files: 89%".
- **Resumen final:** una línea por repo, `✓ owner/repo: N hallazgos, M nuevos (X min)` o `✗ … ERROR`.

- [ ] Tests: `OK (skipped=1)`, 146 tests.
- [ ] `.\runa.bat contexto --repo vercel__ms` (después de un Run de ms) → "asset propio, en scope" y
      "las exclusiones de la org … **NO** se aplican".
- [ ] Run de 2 repos chicos (ms y async-sema) → barra 0/2 → 1/2 → 2/2, latido si tarda más de
      un minuto, y el resumen al final.
- [ ] Recomendado: correr de a 1–3 repos y revisar con IA cada uno antes de seguir.

## Extra — Run de a un repo con IA + Semgrep sin ruido

- **Casilla "Revisar con IA después de cada repo"** (Scope + Run, al lado de Run). Por cada repo:
  clona, escanea y enseguida corre la revisión con IA sobre los "nuevo" de **ese** repo. Después
  pasa al siguiente: lo primero ya queda revisado aunque el Run sea largo.
  - Si la IA falla en un repo, lo escaneado queda guardado y el Run sigue con el siguiente.
  - El resumen final dice "N revisados con IA".
  - Sin `claude` en el PATH, la casilla queda gris.
- **Más de 3 repos tildados → confirmación** ("¿Correr N repos de una vez?"), con "Volver" o "Correr igual".
- **Semgrep saltea ruido:** `examples`, `example`, `docs`, `test`, `tests`, `__tests__`, `e2e`,
  `fixtures`, `__fixtures__`, `*.md` y `*.mdx`, a cualquier profundidad (`config.EXCLUIR_RUIDO`).
  - Vale para el Run y para `runa <carpeta>`.
  - `.\\runa.bat <carpeta> --todo` escanea todo igual.
  - Los hallazgos viejos de esas carpetas que ya están en la base no se borran solos: usá Limpiar.

- [ ] Tests: `OK (skipped=1)`, 155 tests.
- [ ] Scope + Run → tildar `vercel/ms` + la casilla → Run → en el log aparecen Semgrep, después
      `Revisar con IA: N nuevo(s) de vercel__ms...` y los pasos de la IA, y al final `✓ vercel/ms: ...
      N revisados con IA`.
- [ ] Tildar 4 repos → Run → aparece la confirmación.
- [ ] Re-escanear better-auth → muchos menos hallazgos que los 249 de antes y más rápido.

---

## Extra — Skill revisar-hallazgos: menos DUDOSO, más decisión

El skill dejaba como DUDOSO hallazgos que eran ruido. Caso real: `488ab199abef` (vercel-labs__skills,
`src/commands/remove.ts:448`, regla njsscan `regex_injection_dos`). Marcó
`relative(cwd, path).split(sep)[0]`: ahí no hay ninguna RegExp (`sep` = `path.sep`, constante) y el
repo es una CLI local. La IA, en vez de descartarlo, se fue a buscar regex en otras funciones.

Reglas nuevas del paso 3 de [SKILL.md](.claude/skills/revisar-hallazgos/SKILL.md), en este orden:
1. **Clasificar el repo primero:** servicio expuesto / librería / herramienta local-CLI (README,
   package.json, setup). Va en cada nota.
2. **Juzgar solo la línea marcada:** si ahí no está la construcción de la regla → FALSO-POSITIVO,
   sin buscarla en otras funciones (si existiera, Semgrep la habría marcado aparte).
3. **Filtro del atacante:** quién es / ¿controla el input? / ¿qué gana? Si falla una → FALSO-POSITIVO.
4. **Por tipo de repo:** en una CLI, DoS/ReDoS/path traversal/command injection con input del propio
   usuario → FALSO-POSITIVO (salvo fuente externa: archivo descargado, repo remoto, red).
   `path.sep`, `os.sep` y literales nunca son input controlable.
5. **DUDOSO solo con pregunta concreta:** archivo + función. Si no, se decide.
6. **Nota con formato fijo:** `VEREDICTO` / `Tipo de repo` / `Línea` / `Atacante / Input / Ganancia`
   (/ `Falta verificar` si es DUDOSO).

Caso nuevo en el objetivo: `objetivo-vulnerable/cli.js` es un **falso positivo plantado**. Es la
misma construcción (`relative(cwd, path).split(sep)[0]` en una CLI) y Semgrep la marca con la
misma regla (`cli.js:11`, categoría "otro"). Ahora objetivo-vulnerable da **9 hallazgos** (antes 8).

### 1. Tests automáticos
- [ ] `OK`, 155 tests. Con `$env:RUNA_TEST_SEMGREP=1`, el de punta a punta exige también `cli.js:11`.

### 2. Re-revisar el caso real `488ab199abef`
Vuelve a "nuevo" (hoy está en "revisado" con la nota DUDOSO vieja) y se revisa solo ese repo:
```powershell
.\runa.bat marcar 488ab199abef --estado nuevo
```
En Claude Code, en la carpeta `runa` (reabrilo para que tome el skill nuevo):
```
/revisar-hallazgos solo el 488ab199abef de vercel-labs__skills
```
(o desde la web: Hallazgos → Repo `vercel-labs__skills` → Revisar con IA. Ojo: revisa todos los
"nuevo" de ese repo, no solo este.)

Resultado esperado:
- [ ] `488ab199abef` queda **falso-positivo** (no `revisado`).
- [ ] La nota tiene el formato fijo, más o menos:
  ```
  VEREDICTO: FALSO-POSITIVO
  Tipo de repo: herramienta local / CLI
  Línea: relative(cwd, path).split(sep)[0] parte una ruta; no hay RegExp (sep = path.sep, constante).
  Atacante / Input / Ganancia: el propio usuario / su propia ruta / nada.
  ```
- [ ] En el log o la conversación, la IA **no** sale a leer `pathsOverlap()` ni
      `computeSkillFolderHash()` buscando una regex.

### 3. Lo mismo con el objetivo de prueba (sin repos reales)
```powershell
.\runa.bat objetivo-vulnerable
.\runa.bat marcar 2535 366d 3866 f8fd 43a3 25ad 5e48 31d8 e2fb --estado nuevo
```
`/revisar-hallazgos solo los de objetivo-vulnerable`
- [ ] `e2fb24480815` (`cli.js:11`) → **falso-positivo**, "Tipo de repo" dice CLI (la parte `cli.js`
      del repo; el resto es servicio: app Flask / Express).
- [ ] Los 5 plantados siguen **confirmados** y los 2 de ruido de antes (`debug=True`, CSRF) siguen
      **falso-positivo**, todos con la nota en el formato nuevo.

---

## Extra — Cerrar programa y Borrar repo

Para limpiar todo lo de un programa terminado y pasar al siguiente sin restos. Una sola lógica
(`runa/limpieza.py`) que usan la web y la consola. "Limpiar" (pestaña Hallazgos) y
`runa borrar --repo/--estado` siguen igual: borran solo hallazgos.

**Qué es de un programa:**
- **Repos:** las filas "repo" de su CSV.
- **Hallazgos:** los de esos repos, con el mismo criterio que el filtro Programa (`ms` o `vercel__ms`).
- **Carpetas:** `repos/<owner>__<repo>` y `reportes/runa-<repo>.html`.

**Qué NO se toca:**
- Un repo que también está en otro programa: se conserva, y el resumen lo dice.
- Lo que no empieza con `runa-` dentro de `findings/<P>/`: eso es del assistant.
- `scope/<P>.scope.json` del assistant: es del assistant. Si existe, el programa sigue en el
  filtro y en Generar reporte.

**Seguridad:**
- Cada ruta se resuelve a su ruta real y tiene que quedar adentro de `repos/`, `reportes/`,
  `datos/` o `findings/<P>/`. Si no, no se borra.
- Los `.git` de solo lectura se borran igual: se les quita el solo-lectura y se reintenta.
- Primero se borra el disco. **Si algo falla ahí, la base no se toca** (el programa sigue y se
  puede reintentar).
- La base va en una transacción: hallazgos + scope + programa, todo o nada.
- La web no deja cerrar ni borrar si hay un trabajo corriendo (Run / IA / reporte).

### 1. Tests automáticos
- [ ] `OK (skipped=1)`, 168 tests (12 nuevos en `test_limpieza.py` + 1 en `test_web.py`).

### 2. Web: Cerrar programa
1. Scope + Run → "2. Programas guardados" → abrir el programa → **Cerrar programa**.
   - [ ] Aparece el resumen ANTES de borrar: "Se van a borrar: N repos clonados (X MB), N repos
         escaneados en la base, N hallazgos, scope (N filas), N reportes HTML".
   - [ ] La casilla "Borrar también los exportados…" viene **destildada**. Al tildarla, el resumen
         suma "N exportados en findings/<P>/".
   - [ ] Debajo dice "No se puede deshacer." y el botón rojo **Cerrar programa** (sin pedir que
         escribas el nombre).
2. Cerrar programa.
   - [ ] Aviso "Borrados del disco: N. Base: borrados N hallazgo(s) y el programa con su scope."
   - [ ] El programa desaparece de "Programas guardados" y sus repos de "3. Repos para escanear".
   - [ ] En unos segundos tampoco está en Hallazgos (filtros Programa/Repo y tabla) ni en Mis
         reportes, salvo los exportados si no tildaste la casilla.
   - [ ] `repos\` ya no tiene sus carpetas.

### 3. Web: Borrar un repo suelto
Tildá **un** repo en "3. Repos para escanear" → **Borrar repo** → resumen → Borrar.
- [ ] Se va su carpeta de `repos\`, sus hallazgos y su reporte HTML.
- [ ] El repo sigue en la tabla, con "Clonado" vacío: se puede volver a correr.
- [ ] Con 0 o con 2 tildados, avisa "Tildá exactamente UN repo".

### 4. Consola
```powershell
.\runa.bat borrar --programa vercel                         # resumen + pide escribir "vercel"
.\runa.bat borrar --programa vercel --incluir-exportados --si
```
- [ ] Sin `--si`: muestra el resumen y pide el nombre. Si escribís otra cosa: "Cancelado: no se borró nada".
- [ ] `--programa` junto con `--estado`/`--repo` → error (va solo).

### 5. Si algo está abierto (Windows)
Con una terminal o VS Code abierto **adentro** de `repos\<owner>__<repo>`, cerrar el programa.
- [ ] Dice "NO se pudo borrar …" y "La base quedó INTACTA". Cerrás lo abierto, reintentás y anda.

---

## Extra — Bandejas: ruido de Semgrep separado antes de la IA

Cada hallazgo cae en una **bandeja**. Nada se borra: solo cambia qué se ve primero.
- **Principal:** reglas `vuln` (o que no dicen) con confianza MEDIUM/HIGH (o que no dicen).
  Sin metadata → principal.
- **Secundaria:** reglas `audit`, confianza LOW, o reglas silenciadas.

La revisión IA (skill, botón y Run + IA), `runa contexto`, el reporte HTML y la web muestran por
defecto la **principal**. `runa listar` muestra todas, con una columna "bandeja".

**Aprender del historial:** `runa reglas` muestra por regla el total, los revisados, los reales, los
FP y el % de FP, sobre todos los repos de la base. Si una regla tiene **5+ revisados y 90%+ FP**,
sus hallazgos "nuevo" van solos a la secundaria ("regla ruidosa"). Los umbrales están en
`config.py`: `SILENCIO_MIN_REVISADOS`, `SILENCIO_MIN_FP`.

Ojo, base vieja: los hallazgos escaneados antes de esto no tienen metadata y quedan en principal.
Re-escaneá el repo para que la tome.

### 1. Tests automáticos
- [ ] `OK (skipped=1)`, 184 tests (15 nuevos en `test_bandejas.py` + 1 en `test_web.py`).

### 2. Preparar una base de prueba (no toca datos\runa.db)
```powershell
$B = "$env:TEMP\runa-bandejas.db"; Remove-Item $B -ErrorAction SilentlyContinue
.\runa.bat objetivo-vulnerable --base $B
```

### (a) Un hallazgo audit / LOW cae en secundaria
- [ ] En la tabla del escaneo, `server.js:8` (CSRF, regla `express-check-csurf-middleware-usage`:
      audit, confianza LOW) dice **secundaria**.
- [ ] Abajo: "3 en la bandeja secundaria…". Son el CSRF y las dos claves de `config.py` (ver la
      duda anotada abajo).
- [ ] `.\runa.bat contexto --base $B` no muestra `31d828f0fe82` y avisa arriba "N hallazgo(s) más
      quedaron afuera". Con `--bandeja todas` sí aparece, con "bandeja: secundaria (regla de
      auditoría (audit))".

### (b) Uno sin metadata cae en principal
- [ ] `cli.js:11` (`regex_injection_dos`) y `server.js:13` (`node_sqli_injection`) son reglas de
      njsscan que no traen subcategory ni confidence. Dicen **principal**.
- [ ] La SQLi de `app.py:19`: su regla "principal" (`sqlalchemy-execute-raw-query`) es audit/LOW,
      pero otra regla del mismo grupo es `vuln`/MEDIUM. Queda en **principal**: en un grupo manda la
      regla más confiable.

### (c) Una regla con 5 FP revisados queda silenciada y sus nuevos van a secundaria
Se escanea el mismo objetivo con 6 nombres distintos. Así la regla del `cli.js` junta 6 hallazgos:
```powershell
1..6 | % { .\runa.bat objetivo-vulnerable --base $B --origen "ov$_" | Out-Null }
.\runa.bat listar --base $B | Select-String "cli.js"        # ver los ids de ov1..ov5
.\runa.bat marcar <id ov1> <id ov2> <id ov3> <id ov4> <id ov5> --estado falso-positivo --base $B
.\runa.bat reglas --base $B
```
- [ ] Primera fila: `100%  7  5  0  5  auto  ajinabraham.njsscan.dos.regex_injection.regex_injection_dos`.
- [ ] `.\runa.bat listar --repo ov6 --base $B` → `cli.js:11` dice **secundaria**.
- [ ] `.\runa.bat contexto --repo ov6 --base $B --bandeja todas` → su bandeja dice "regla ruidosa
      (100% falsos positivos en 5 revisados)".
- [ ] Los 5 marcados siguen en principal: lo ya revisado no cambia de bandeja.
- [ ] Con 4 FP no alcanza: la regla no se silencia.

### (d) `--reactivar` la vuelve a principal
```powershell
.\runa.bat reglas --reactivar regex_injection_dos --base $B      # alcanza el final del check_id
.\runa.bat listar --repo ov6 --base $B | Select-String "cli.js"
```
- [ ] "Reactivada: ajinabraham.njsscan.dos.regex_injection.regex_injection_dos." y `cli.js:11` vuelve
      a **principal**.
- [ ] En `runa reglas`, la columna silencio dice `reactivada`. Si marcás más FP, no se vuelve a
      silenciar sola.
- [ ] Manual: `runa reglas --silenciar node_sqli_injection` → `server.js:13` de cada repo pasa a
      secundaria; `--reactivar` lo deshace.

### Web y reporte
- [ ] Hallazgos: filtro **Bandeja** (por defecto principal) y columna "Bandeja". El resumen dice
      "+N en la otra bandeja". El detalle muestra la bandeja y el motivo.
- [ ] Revisar con IA con Bandeja = principal revisa solo esa. Con secundaria o todas, el trabajo dice
      "(con la bandeja secundaria)".
- [ ] `runa reporte` → cada tarjeta dice "bandeja principal". Arriba: "N fuera de la bandeja
      principal". Con `--bandeja todas` se ven todas, las secundarias con su motivo.

---

## Extra — Estado no-paga

| estado | significa |
|---|---|
| `falso-positivo` | no es real |
| `no-paga` (nuevo) | es real, pero ningún programa lo paga: fuera de alcance, o una clase de bug excluida (dependencias, buenas prácticas…) |
| `confirmado` | real **y** reportable: lo único que exporta la Fase 5 |

- **Skill:** el Paso 0 (scope) ya no descarta como falso-positivo. Si el bug es real pero queda
  fuera de alcance → `no-paga`, con "VEREDICTO: NO-PAGA" y "Línea: FUERA DE ALCANCE: …". Si no es
  real → `falso-positivo`, como siempre.
- `runa reglas`: columna `no-paga`. "reales" = confirmado + no-paga. El % FP solo cuenta los falsos
  positivos, así que una regla que encuentra bugs reales pero no pagos no se silencia.
- Web: aparece en los filtros y en "Marcar" (sale de la misma lista `base.ESTADOS`).

### Segunda vuelta (2026-12-07): no-paga gris, oculto con --ocultar-fp, veredictos de la skill

Cambios:
- **Reporte HTML:** `no-paga` en **gris** y apagado como los FP. En "Estados:" se cuenta aparte
  (`no-paga: N`). **`--ocultar-fp` ahora oculta también los no-paga** (dice "N oculto(s)
  (falso-positivo / no-paga)").
- **Web:** el estado tiene color en la tabla y en el detalle (no-paga gris y apagado). Hay un
  tilde nuevo, **"Ocultar FP y no-paga"**, que hace lo mismo que `--ocultar-fp`.
- **Skill:** veredictos `REAL-REPORTABLE` (→ confirmado) · `REAL-NO-PAGA` (→ no-paga) ·
  `FALSO-POSITIVO` · `DUDOSO`.
  - Regla 6: "¿Esto lo paga un programa de bug bounty?". Van directo a no-paga, salvo impacto
    concreto: Actions sin pinear por SHA, dependencias viejas sin exploit en este código, headers y
    "best practice", supply chain que exige comprometer antes a un tercero, fuera de scope.
  - Línea "No paga porque: …".
  - Agrupa: la misma regla con el mismo patrón se revisa una vez y se aplica a todos los ids.
- **Base real:** se hizo backup en `datos\runa.db.bak-20261207-2018`. Los **37 confirmados** de
  `github-actions-mutable-action-tag` pasaron a `no-paga`, con la nota "Actions sin pinear por SHA:
  hardening, requiere comprometer antes a un tercero. No pagable.". Quedan **0 confirmados**.
  Antes: nuevo 7, no-paga 30, confirmado 37. Después: nuevo 7, no-paga 67.

Pruebas:
- [ ] Tests: `OK (skipped=1)`, 202 tests (incluye `test_web.TestWeb.test_marcar_no_paga_y_ocultar`).
- [ ] **(a) Marcar no-paga por CLI:**
      `.\runa.bat marcar <id> --estado no-paga --nota "REAL-NO-PAGA. No paga porque: ..."`.
      Después, `.\runa.bat listar --estado no-paga` lo muestra.
- [ ] **(a) Marcar no-paga por web:** `.\runa.bat web` → click en un hallazgo → panel Marcar →
      Estado `no-paga` + nota → Guardar.
      - Arriba dice `... · no-paga: 1 · ...`.
      - La etiqueta del estado aparece gris y apagada.
- [ ] **(b) Reporte:** `.\runa.bat reporte --repo <R>`.
      - En "Estados:" aparece `no-paga: N` en gris.
      - Las tarjetas no-paga se ven apagadas.
- [ ] **(b) Ocultar:** `.\runa.bat reporte --repo <R> --ocultar-fp`.
      - Los no-paga desaparecen.
      - Dice `N oculto(s) (falso-positivo / no-paga)`.
      - En la web, el tilde "Ocultar FP y no-paga" hace lo mismo.
- [ ] **(c) Export:** `.\runa.bat exportar --programa <P>` exporta **solo confirmados**. Ningún
      `runa-<id>` de un no-paga aparece en `findings\<P>\`. Hay un test: `test_no_paga`.
      Con la base actual (0 confirmados) dice que no hay nada para exportar.
- [ ] Re-revisar con IA un workflow con un Action sin pinear → `REAL-NO-PAGA` con "No paga
      porque: …".
- [ ] Re-revisar con IA un hallazgo real de una carpeta fuera de scope (ej. ejemplos/docs de
      better-auth) → queda `no-paga`, no `falso-positivo`.
- Para volver atrás la migración, cerrá la web y copiá `datos\runa.db.bak-20261207-2018` sobre
  `datos\runa.db`.

---

## Extra — Scope de Twilio: links sin esquema, organizaciones y "no paga"

Bug: al cargar el CSV de Twilio no aparecía ningún repo. Sus 22 filas SOURCE_CODE vienen como
`github.com/stytchauth/stytch-go`, sin `https://`, y el parser exigía el esquema.

**Qué cambió:**
- **Links:** se aceptan con o sin `https://`, `http://` o `www.`, con o sin `.git` y `/` final.
- **Organizaciones** (`github.com/twilio`): aparecen como "organización" con el botón **Ver repos**,
  que lista sus repos públicos con la API de GitHub (sin forks ni archivados).
  - La lista muestra nombre, lenguaje, estrellas y último push, con lo más activo primero.
  - Los que elegís pasan a "Repos para escanear" con "(de la org X)". Heredan programa y "paga"
    de la org, y para el alcance la IA ve las reglas de la org.
  - Sin token: 60 pedidos por hora (una org grande son 3-5). Con `GITHUB_TOKEN` en el entorno se
    usa ese, y nunca se muestra.
- **No paga** (`eligible_for_bounty=false`, ej. `stytchauth/sqx`): dice "no paga", queda al final
  de la tabla y nunca viene tildado. Si lo tildás, el Run pide confirmación ("¿Correr repos que no
  pagan?").

### 1. Tests automáticos
- [ ] `OK (skipped=1)`, 200 tests (10 en `test_github_org.py` con la API simulada + 1 en `test_web.py`).

### 2. Web con el CSV real
Reiniciá `runa web` → Scope + Run → subí `scopes_for_twilio_at_...csv` → Guardar.
- [ ] "Repos para escanear": **18 repos**. Son los 17 de stytchauth que pagan, y abajo de todo
      `stytchauth/sqx` con **no paga**. Ninguno tildado.
- [ ] "Organizaciones": **4 tarjetas** (segmentio, sendgrid, twilio, twilio-labs), cada una con
      "Ver repos".
- [ ] Ver repos en twilio-labs → tabla con lenguaje, estrellas y último push (verificado el
      2026-12-07: 80 repos).
- [ ] Elegí 1-2 → **Agregar a Repos para escanear** → aparecen como "twilio (de la org twilio-labs)".
- [ ] Tildá `stytchauth/sqx` → Run → "¿Correr repos que no pagan?" → Volver.

### 3. Consola
```powershell
.\runa.bat org --programa twilio                                   # las 4 organizaciones
.\runa.bat org --programa twilio --org twilio-labs                 # sus repos públicos
.\runa.bat org --programa twilio --org twilio-labs --agregar paste,function-templates
```
- [ ] Un repo que no es de la org → error, no agrega nada.

---

## Extra — Botón "Copiar .md" en el detalle del hallazgo

Arriba a la derecha del panel de detalle hay un botón **Copiar .md**. De un click copia al
portapapeles el hallazgo entero en Markdown: título, datos (id, archivo, severidad, estado,
bandeja, regla, repo, mensaje), la Nota IA y el código alrededor (leído del archivo real; si no
se puede leer, el fragmento guardado con su AVISO). La lógica es pura: `contexto.hallazgo_a_markdown`.

### 1. Tests automáticos
- [ ] `OK (skipped=1)`, con los tests nuevos de `contexto.hallazgo_a_markdown` (test_revision)
      y el del botón en el detalle (test_web).

### 2. Web
Abrí `runa web` → Hallazgos → clic en un hallazgo.
- [ ] Arriba a la derecha aparece **Copiar .md**.
- [ ] Apretarlo → aviso "Hallazgo copiado como .md" → pegar en un editor: sale el `.md` completo.
- [ ] Un hallazgo sin nota IA → el `.md` dice "(sin nota todavía)", no rompe.

---

## Extra — Modo oscuro en la web

Interruptor **Modo oscuro** arriba a la derecha del encabezado. La elección se recuerda entre visitas
(se guarda en `.nicegui/`, que está fuera de git).
- [ ] Prenderlo → toda la web pasa a oscuro. Se leen bien la nota IA, el código y las tarjetas de orgs.
- [ ] Recargar la página (F5) → sigue en oscuro.
- [ ] Apagarlo → vuelve a claro.

---

## Extra — Scope de Netflix: repos como OTHER y URL en instruction

Problema: Netflix pone sus repos de GitHub como `OTHER` (Zuul, Spectator) y la URL adentro de
`instruction` en vez de `identifier` (Atlas: identifier "Open Source - Atlas"). runa los ignoraba.
Ejemplo real: `ejemplos/scopes_netflix.csv` (export del 2026-12-08).

**Qué cambió:**
- Se busca `github.com/<owner>/<repo>` en `identifier` y, si no está, adentro de `instruction`.
- Se acepta como repo cualquier fila `SOURCE_CODE` u `OTHER` con esa URL. `URL` / `WILDCARD` no.
- Pagar sigue igual: `eligible_for_bounty` y `eligible_for_submission` en true. Además, si la
  instruction **declara** la fila "out of scope", no paga aunque el CSV diga true.
- Columna nueva **"URL en"** (identifier / instruction / org) en las dos tablas de Scope + Run.
  Se guarda en `runa.db` (columna `scope.url_origen`); una base vieja se migra sola y lo que ya
  estaba queda como "identifier".

### 1. Tests automáticos
- [ ] `OK (skipped=1)`, con 11 tests nuevos en `test_scope_h1.py` (Netflix, URL en instruction,
      out of scope, migración, columna de la web).

### 2. Web con el CSV real
Reiniciá `runa web` → Scope + Run → subí `ejemplos\scopes_netflix.csv` (o el de Descargas) → Guardar.
- [ ] "Repos para escanear": **6 repos**. Arriba `netflix/atlas`, `netflix/spectator`,
      `netflix/zuul` (paga **sí**). Abajo `netflix/consoleme`, `netflix/dispatch`, `netflix/weep`
      con **no paga**. Ninguno tildado. "URL en" = **instruction** en los 6.
- [ ] Tabla del scope de netflix: "Open Source - Zuul" → Tipo HackerOne `OTHER`, Para runa `repo`,
      URL en `instruction`. "Microsites" sigue "no es para runa", con "URL en" vacío.
- [ ] Recargar el CSV de Vercel o Twilio → mismos repos que antes, "URL en" = **identifier**.
- [ ] (Opcional, usa red) tildar `netflix/atlas` → Run → se clona en `repos
etflix__atlas`.

### Dudas de esta mejora
- **"out of scope" literal hubiera roto filas que pagan.** Si se marcara "no paga" toda instruction
  que contenga "out of scope", quedarían como no paga la org de Vercel ("Out of scope:" + lista),
  better-auth ("out of scope for example code") y malachite de Arc ("anything outside code/crates
  is out of scope"). Por eso cuenta solo una **línea** que dice eso solo (`**Out of Scope**`,
  `**As of Feb 2026: out of scope**`). Si aparece un CSV que lo escribe de otra forma
  ("This asset is out of scope"), va a seguir pagando: avisame y se agrega.
- **En Netflix no cambia nada hoy:** ConsoleMe, Weep y Dispatch ya vienen con false/false. La regla
  de "out of scope" está probada con CSV armados en los tests.
- **Varias URLs en una instruction:** se usa la primera. Ningún CSV real lo tiene todavía.
- **Filas OTHER con una org sola** (`github.com/netflix`) no se toman: con OTHER no se sabe si es
  "toda la org paga". Si aparece un caso real, se ve.
- **Re-importar:** Netflix ya importado antes de este cambio no muestra los repos hasta volver a
  subir el CSV (lo guardado se clasificó con la regla vieja).

---

## Extra — Revisión IA local con Ollama (sin gastar cuota de Claude)

Por defecto, "Revisar con IA" en la web, la IA del Run y la del Batch Run, y el comando nuevo
`runa revisar`, usan **Ollama en 127.0.0.1** con `qwen2.5-coder:7b` (`runa/ia_local.py`) en vez de
`claude -p`. Se cambia en la **tuerca ⚙** de la web (ver "Tuerca de Configuración" abajo).
"Generar reporte" sigue con Claude.

### 1. Tests automáticos
```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v      # sin Ollama
$env:RUNA_TEST_OLLAMA=1                                                       # con el modelo real (~13 min)
.\.venv\Scripts\python.exe -X utf8 -u -m unittest tests.test_ia_local.TestPuntaAPuntaOllama -v
```

### 2. Consola
- [ ] Ollama abierto: `.\runa.bat objetivo-vulnerable` y después `.\runa.bat revisar --bandeja todas`
      → una línea por hallazgo, `-> confirmado / no-paga / falso-positivo`, y al final el JSON en
      `datos\revisiones\revision-local-*.json`.
- [ ] Ollama cerrado: `.\runa.bat revisar` → "ERROR: IA local: Ollama no está corriendo".
- [ ] `--modelo algo:inexistente` → "falta el modelo: corré `ollama pull ...`".

### 3. Web
- [ ] Con Ollama abierto: "Revisar con IA" habilitado; el log muestra `[n/N] id regla en archivo:línea`.
- [ ] Con Ollama cerrado (recargar la página): botón deshabilitado con "Ollama no está corriendo".

### Resultados medidos (2026-12-13, i7-1165G7, 16 GB, sin GPU, 8 hallazgos de objetivo-vulnerable)

| Prueba | Tiempo | Bugs plantados detectados | Qué falló |
|---|---|---|---|
| 1ª: todas las reglas de la skill en el prompt, el modelo clasifica el repo | 14,5 min | 1 de 5 | Clasificó Flask + Express como "CLI" → todo "input del propio usuario" → falso positivo |
| 2ª: tipo de archivo y fuentes de input detectados por código, prompt corto | 14,7 min | 5 de 5 reales, pero 4 en `no-paga` | "¿lo paga?" con motivos sin sentido |
| 3ª: el modelo solo dice REAL / FP / DUDOSO; `no-paga` lo decide la regla de Semgrep | **13 min (~97 s c/u)** | **5 de 5 `confirmado`** | `SECRET_KEY` de Flask quedó falso positivo (discutible); severidades movidas sin motivo → ahora solo se ajustan en los `confirmado` |

Lo que hace el código y no el modelo (lección de las pruebas): tipo de archivo (servicio /
CLI / librería por imports y rutas), fuentes de input remoto (`request.args`, `req.query`...) y
la regla 6 (debug, CSRF, headers, cookies, Actions sin pinear, dependencias → `no-paga`).

### Dudas de esta mejora
- **Es una prueba chica.** 8 hallazgos plantados y obvios. En repos reales (librerías grandes,
  monorepos, lógica repartida en varios archivos) el modelo de 7B solo ve ±20 líneas y no puede
  salir a buscar como Claude: esperar más DUDOSO y más errores. **Los `confirmado` de la IA local
  hay que mirarlos (o pasarlos por `/revisar-hallazgos`) antes de exportar.**
- **Scope:** las exclusiones del CSV de HackerOne no se aplican solas (el modelo ve el texto, pero
  no se le confía). Un `confirmado` fuera de alcance hay que pasarlo a `no-paga` a mano.
- **Velocidad:** ~1,5 min por hallazgo en CPU. Un Batch Run de muchos repos tarda horas (pero no
  se corta por límite de uso). Un modelo más grande (14B) sería más preciso y ~2x más lento.
- **Las notas tienen "IA local (qwen2.5-coder:7b)"** en la primera línea, para distinguirlas de las de Claude.

---

## Extra — Tuerca de Configuración (modo oscuro + motor de IA)

El interruptor "Modo oscuro" del encabezado se reemplazó por una **tuerca ⚙** que abre
"Configuración": modo oscuro y **motor de la IA** (Modelo local (Ollama) / Claude). Las dos cosas se
recuerdan: el modo oscuro en `.nicegui/` (como antes) y el motor en `datos/preferencias.json` (lo leen
también el Run y el Batch Run). Sin elegir nada: modelo local. Al lado de la tuerca se ve "IA: modelo
local" o "IA: Claude".

### 1. Tests automáticos
`test_preferencias.py` y en `test_web.py`: `test_modo_oscuro`, `test_tuerca_motor_ia_se_guarda`.

### 2. Web
- [ ] `.\runa.bat web` → arriba a la derecha "IA: modelo local" y la tuerca. Ya no está el switch suelto.
- [ ] Tuerca → Modo oscuro → se oscurece; cerrar la web y volver a abrir → sigue oscuro.
- [ ] Tuerca → Claude → aviso "Motor de IA: Claude… Guardado", arriba dice "IA: Claude". Recargar
      (F5): "Revisar con IA" ahora depende de `claude` en el PATH (no de Ollama).
- [ ] Cerrar la web (Ctrl+C) y volver a abrir → sigue en Claude. `datos\preferencias.json` tiene
      `"ia_motor": "claude"`.
- [ ] Volver a "Modelo local" con Ollama cerrado → el aviso dice "Ojo: Ollama no está corriendo".

### Dudas de esta mejora
- **Hay que recargar la página** para que el botón "Revisar con IA" y la casilla del Run se
  habiliten/deshabiliten según el motor nuevo (se calculan al dibujar la página). Lo dice el aviso.
- **`runa revisar` (consola) usa siempre el modelo local**, elija lo que elija la tuerca: es el
  comando del modelo local. Para Claude en la consola sigue estando `/revisar-hallazgos` en VS Code.

---

## Dudas / pendientes anotados

- **OneDrive:** el SPEC recomienda que runa viva fuera de OneDrive. Hoy está en
  `OneDrive\Desktop\...\hackhive\runa` (ahí lo dejaste). Funciona, pero OneDrive puede
  sincronizar el `.venv` (miles de archivos) y la base. Decisión abierta: ¿moverlo?
- **`PYTHONUTF8=1`:** en Windows, Semgrep puede fallar al leer/imprimir caracteres
  no-ASCII (los comentarios en español) si la consola no está en UTF-8. Con esa variable
  se evita. El comando `runa` ya la setea solo (Fase 1).
- **Reglas:** con `p/default` solo NO alcanza: se le escapan la SQLi de JS y la clave AWS.
  Por eso se suman `p/secrets` y `p/nodejsscan` (necesitan internet para bajarse). Decisión
  abierta: ¿guardar las reglas localmente para escanear offline y que no cambien entre corridas?
- **Claves de ejemplo:** Semgrep ignora a propósito las claves de ejemplo de la doc de AWS
  (`AKIA...EXAMPLE`). En el objetivo usamos claves falsas inventadas. Ojo en repos reales:
  una clave con "EXAMPLE" no va a aparecer (está bien, casi siempre es de juguete).
- **Duplicados:** RESUELTO en la Fase 1 (agrupar rangos que se pisan, ver arriba).
- **"crítica":** Semgrep nunca la pone (su máximo es ERROR → alta). Queda para cuando la
  revisión IA (Fase 4) ajuste la severidad. ¿Te parece bien o querés algún criterio automático?
- **Campos extra:** además de los 10 del protocolo guardo `linea_fin`, `mensaje`, `reglas`,
  `escaneado_en`. No cambian el contrato; ayudan al reporte y a la IA.
- **Secreto no detectado:** `config.py:9` (`SECRET_KEY = "super-secreto-123"` a nivel módulo)
  y la `AWS_SECRET_ACCESS_KEY` de la línea 7 no disparan regla propia (la 7 se ve en el
  fragmento de la 6). Es un límite de las reglas de Semgrep, no de runa. Para la IA (Fase 4).
- **Archivos ignorados por git:** si la carpeta escaneada es un repo git, Semgrep respeta su
  `.gitignore` (no escanea lo ignorado). Para repos bajados con "Git Exposed" está bien;
  si hiciera falta, se puede sumar `--no-git-ignore`.
- **Subcomandos `listar`, `marcar`, `reporte`:** si alguna vez querés escanear una carpeta
  que se llame literalmente así, usá `.\runa.bat .\reporte`.
- **Re-escanear y el reporte automático:** `runa <carpeta>` muestra TODOS en su reporte
  (el falso positivo apagado). Si lo querés limpio, agregá `--ocultar-fp` también ahí.
- **Hallazgos que desaparecen:** si arreglás un bug y re-escaneás, el hallazgo viejo queda en
  la base (no se borra solo). Decisión abierta: ¿marcarlo como "ya no aparece" en algún momento?
- **Severidad ajustada es "pegajosa":** una vez que la IA (o vos) la cambia, los re-escaneos
  ya no la tocan, aunque vuelvas el estado a "nuevo". Hoy no hay comando para "volver a la de
  Semgrep" (se puede poner a mano con `--severidad`). ¿Hace falta un `--severidad semgrep`?
- **El skill se descubre al abrir Claude Code:** si lo agregaste con una sesión ya abierta y
  `/revisar-hallazgos` no aparece, cerrá y abrí Claude Code en la carpeta `runa`.
- **Muchos hallazgos:** el skill va de a tandas por severidad (más de ~15), para no llenar el
  contexto. En repos grandes conviene filtrar con `--repo` y `--severidad crítica,alta`.
- **El AWS key del objetivo** salió confirmado aunque el archivo dice que es falso: es el bug
  plantado, y el criterio del skill es "un comentario no alcanza en un repo real". Nunca valida
  claves contra el servicio (eso queda para vos, con scope).
- **Estilo del FP apagado:** usa CSS `:has()` (Chrome/Edge/Firefox actuales). En un navegador
  viejo simplemente no se apaga; la etiqueta tachada se ve igual.
- **El test de punta a punta** (`RUNA_TEST_SEMGREP=1`) usa una base temporal, pero deja
  el reporte en `reportes\runa-objetivo-vulnerable.html` (lo pisa; está ignorado por git).
- **ids y repos con el mismo nombre:** el id usa el nombre de la carpeta. Dos repos distintos
  con la misma carpeta (ej. dos "app") compartirían ids. Se puede pasar `--origen nombre` para
  diferenciarlos.
- **`ejemplos/scopes_vercel.csv`** (Fase 6b): copiado de Descargas y **commiteado**. Es el scope
  público del programa (lo ve cualquiera en HackerOne), sin datos personales. Si preferís que no
  esté en git, se saca y los tests de `test_scope_h1.py` que lo usan se saltean a mano.
- **"Importar de mirador (Git Exposed)"** estaba en la Fase 5 vieja y salió del plan nuevo;
  quedó en "Fuera de alcance (por ahora)" del SPEC.
- **Export y PoC dinámica:** el report-builder dice "si falta evidencia reproducible, lo marco
  como INCOMPLETO". Un hallazgo de runa trae evidencia de código (`codigo.txt`), no
  request/response. Para programas que aceptan revisión de código alcanza; si el programa pide
  PoC dinámica, el report-builder lo va a marcar INCOMPLETO (es lo correcto). `finding.json` lo
  avisa en `poc_dinamica`.
- **Nombre del repo vs scope:** el export reconoce el repo por el nombre de carpeta (`ms`) o por
  `owner__repo` (como clonará la Fase 6b). Si escaneaste con `--origen` un nombre distinto al del
  repo en GitHub, el export lo va a dar como fuera de scope (ante la duda, no exporta).
- **Formato CWE / CVSS:** runa no guarda el CWE de Semgrep; el report-builder lo propone.
- **Web: detalle abierto y cambios de afuera.** La tabla se refresca sola si la base cambió, pero
  el detalle abierto no (para no borrarte lo que estás escribiendo en la nota). "Recargar" lo
  refresca. Si guardás desde la web, lo tuyo pisa lo que se haya marcado afuera en ese hallazgo.
- **Programas antes de la 6b:** salen de los `scope\*.scope.json` del assistant. Si un repo no está
  en ningún `in_scope_source_code`, el filtro Programa no lo muestra (se ve con "(todos)").
- **Tests de la web:** usan `nicegui.testing.user_simulation`, que solo resetea bien si ve la
  variable `PYTEST_CURRENT_TEST`; el test la pone y la saca (detalle interno de NiceGUI 3.18).
- **Web: puerto ocupado.** Si quedó una `runa web` vieja abierta, la nueva no puede tomar el 8090 y
  el navegador sigue mostrando la vieja (pasó en la 6b: faltaba la pestaña nueva). Cerrar la vieja
  (Ctrl+C en su consola) o: `Get-NetTCPConnection -LocalPort 8090 -State Listen | % { Stop-Process -Id $_.OwningProcess }`.
- **Reportes que desaparecieron (6b):** durante la 6b la carpeta `reportes\` quedó vacía (antes
  tenía `runa-ms.html` y otros). Probé uno por uno y ningún test ni comando de runa borra ahí;
  no sé qué fue (¿OneDrive? ¿borrado a mano?). Se regeneraron `runa-ms.html` y
  `runa-objetivo-vulnerable.html` con `runa reporte`. Los demás se rearman con
  `.\runa.bat reporte --repo <repo>`.
- **Instruction de la org vercel y los hallazgos de ms:** la fila `https://github.com/vercel` dice
  que SÍ entran los problemas de configuración de repos ("vulnerable GitHub Action") y que los
  bugs del código van a su programa de disclosure, no al bounty. Los 9 "tag mutable" de ms los
  marcamos FP/revisado porque no son explotables por un atacante externo; eso no cambia, pero
  conviene tener esta instruction a mano en la 6c (la IA la va a leer).
  **Corregido (ver "Extra — Scope de org vs. repo listado"):** antes runa le pasaba esta regla a
  la IA también para vercel/ms, eve, chat… y la IA podía descartar bugs de código que sí pagan.
- **Renombrar un programa ya guardado:** el nombre se edita antes de guardar. Si re-importás con
  otro nombre queda un programa nuevo y el viejo sigue (borralo con "Borrar programa de runa.db").
- **Repos que "no pagan":** se pueden tildar igual (a veces sirve para practicar); la tabla los marca.
- **Orgs enteras:** runa no lista los repos de una org (eso sería pedirle a la API de GitHub). Si
  querés uno, agregalo a mano: hoy no hay campo para eso (¿hace falta?).
- **Más archivos que desaparecieron (6c):** además de `reportes\`, faltaba
  `datos\revisiones\revision-20261207-0742.json` (la revisión de ms de esta mañana). Sus decisiones
  NO se perdieron (ya estaban aplicadas en `runa.db`). Volví a probar con archivos testigo y la suite
  completa: ningún test ni comando de runa borra ahí, y en las dos corridas reales de `claude -p` no
  hubo ningún borrado. Las dos carpetas están fuera de git y dentro de OneDrive. Sospecha: OneDrive
  (o una limpieza externa). Recomendación del SPEC pendiente: mover runa fuera de OneDrive.
- **Costo de la revisión IA:** usa la cuota de tu suscripción (no se cobra por token). El log no
  muestra `total_cost_usd` a propósito: en suscripción es una estimación, no un cobro.
- **`git status` y otros comandos de solo lectura** corren aunque no estén en `--allowedTools`
  (Claude Code los permite en todos los modos). No escriben nada; queda anotado por si se quiere
  cerrar más con `--disallowedTools "Bash(git *)"`.
- **Revisiones grandes:** `--max-turns 80`. Si un repo tiene muchos "nuevo", conviene filtrar por
  severidad (crítica,alta primero) antes de apretar el botón; si se queda sin vueltas, el log dice
  `error_max_turns` y lo que ya aplicó queda.
- **Programas de la 6d (resuelto):** "Generar reporte" y `runa exportar` ahora aceptan también
  los programas importados por CSV en runa (ej. vercel).
  - Si el assistant tiene `scope\<P>.scope.json`, manda ese archivo.
  - Si no lo tiene, se usa el CSV guardado en runa.db, y solo entran los repos que **pagan**.
  - runa no escribe nada en `scope\` del assistant.
  - Prueba: Mis reportes → el Programa "vercel" aparece en la lista.
- **INCOMPLETO casi siempre:** el report-builder exige evidencia reproducible y la de runa es código.
  Lo esperable es un borrador bien armado marcado INCOMPLETO hasta que agregues la PoC (request.txt /
  response.txt) en la carpeta del hallazgo y lo rehagas.
- **Cerrar programa desde la consola con la web corriendo:** la web bloquea el botón si hay un Run o
  una IA en curso, pero `runa borrar --programa` es otro proceso y no lo ve. Si tenés un Run en la
  web, esperá a que termine antes de cerrar el programa por consola.
- **Programas que solo están en el assistant** (`scope/<P>.scope.json`, sin CSV en runa): "Cerrar
  programa" no los ofrece (no hay nada de runa.db que cerrar). Para sus hallazgos, usá Limpiar con el
  filtro Programa.
- **Bandejas y secretos (IMPORTANTE):** en p/secrets, las reglas de claves (AWS, SECRET_KEY…) vienen
  `audit` / confianza LOW. Con la regla pedida caen en la **secundaria**: en objetivo-vulnerable, las
  dos claves plantadas (`config.py:6` y `:14`, bugs reales) quedan fuera de la revisión IA por
  defecto. Decisión abierta: ¿excepción "secretos siempre en principal"?
- **no-paga en la base actual:** hay 1 falso-positivo con "FUERA DE ALCANCE" (`b270172de86b`,
  circlefin__malachite, `.github/dependabot.yml`). La IA lo descartó por alcance **sin** evaluar si
  era real, así que no lo pasé a no-paga solo. Si querés, re-revisalo (`runa marcar b270 --estado
  nuevo` + la skill) o marcalo a mano.
- **Twilio: ¿21 o 22 assets SOURCE_CODE?** El CSV trae 22 filas: 18 repos de stytchauth (17 pagan +
  `sqx`) y 4 orgs. Si en HackerOne ves 21, puede que alguna fila no cuente igual ahí.
- **Repos de org y re-importar:** volver a subir el CSV del programa reemplaza su scope entero, y
  con él los repos elegidos de las orgs. Hay que volver a elegirlos.
- **sqx "no paga":** además de no tener bounty, `eligible_for_submission` es false. El programa no
  quiere reportes de ahí. Se deja escanear (con confirmación) por si te sirve para estudiar el código.
