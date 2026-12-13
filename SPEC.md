# runa — SPEC

Herramienta de **hackhive** (tu marca) para **buscar bugs en código fuente**
(SAST) para bug bounty. Hermana de mirador, pero mundo distinto: mirador es
dinámico (app corriendo, tráfico HTTP); runa es estática (lee los archivos del
repo, caja blanca). "runa" = descifrar los símbolos del código para revelar lo
oculto.

Vive en `hackhive/runa/`. Reusa las convenciones de mirador (git desde el commit
0, SPEC.md, CLAUDE.md, PRUEBAS.md, objetivo de prueba).

---

## Decisiones de arquitectura (ya tomadas, no se discuten)

- **Herramienta separada de mirador.** No se mete dentro. Más adelante se conectan
  (mirador ya baja código con su "Git Exposed"; runa lo puede recibir).
- **Lenguaje: Python** (consistente con mirador). Un solo entorno `.venv`.
- **Motor de análisis: Semgrep** (open source, gratis, miles de reglas de la
  comunidad). NO reinventar un analizador con regex casero.
- **La "IA" NO es por API.** Es un **skill en Claude Code** que lee los hallazgos
  de runa y hace la revisión profunda/contextual, usando la suscripción del
  usuario. Sin costo por token. Se dispara de dos formas, siempre con la
  suscripción: a mano desde VS Code (`/revisar-hallazgos`) o desde la web con
  Claude Code en modo no interactivo (`claude -p`, ver Fase 6c). **Nunca** con
  clave API.
- **IA local (por defecto desde 2026-12-13).** Para no gastar la cuota de Claude, la revisión
  de la capa 2 la puede hacer un modelo **local con Ollama** (`runa/ia_local.py`,
  `config.IA_MOTOR = "local"`, modelo `config.MODELO_LOCAL`). Mismas reglas que la skill
  (condensadas en el prompt), mismo formato de nota (arranca con `IA local (<modelo>)`) y mismos
  estados; escribe solo con `base.marcar`. Ollama **solo en 127.0.0.1**: el código escaneado no
  sale de la PC. Es más lento (sin GPU) y menos fino que Claude: los `confirmado` se miran a mano
  antes de exportar. Con `IA_MOTOR = "claude"` todo vuelve a `claude -p`. "Generar reporte" (6d)
  sigue siempre con Claude.
- **Dos capas, en orden:**
  1. Semgrep → pasada ancha, rápida, encuentra patrones peligrosos conocidos.
  2. IA (skill) → revisa los hallazgos sospechosos, entiende el contexto, explica
     por qué es (o no es) vulnerable, y caza bugs de lógica que el patrón no ve.
- **Salida: SQLite + un reporte HTML** que se abre solo en el navegador (sin
  servidor, sin API). Lo visual sale barato.
- **Web local con NiceGUI** (Fase 6, como mirador), solo en `127.0.0.1`. Usa **la
  misma `datos/runa.db`** que la consola: lo que se haga en VS Code se ve en la web
  y al revés. La web no tiene lógica propia: llama a las mismas funciones que la CLI.
- Windows + Python 3.10. Se corre con el `.venv` (como mirador).

---

## Protocolo de hallazgos (el "handoff")

Cada hallazgo es un registro con estos campos (esquema estable, es el contrato
entre las capas y con el asistente de HackerOne):

- `id` — identificador único
- `archivo` + `linea` — dónde está
- `regla` — qué regla de Semgrep disparó
- `severidad` — info / baja / media / alta / crítica
- `categoria` — ej: inyección SQL, XSS, secretos hardcodeados, path traversal…
- `fragmento` — las líneas de código relevantes
- `estado` — nuevo / revisado / confirmado / no-paga / falso-positivo
  - `confirmado`: real **y reportable** (lo único que exporta la Fase 5)
  - `no-paga`: real, pero ningún programa lo paga (fuera de alcance, clase de bug excluida:
    Actions sin pinear por SHA, dependencias viejas sin exploit, headers / best practice,
    supply chain que exige comprometer antes a un tercero). Gris y apagado en reporte y web;
    `--ocultar-fp` (y en la web "Ocultar FP y no-paga") lo oculta junto con los FP. **Nunca se exporta.**
  - `falso-positivo`: no es real
- `nota_ia` — explicación de la revisión IA (se completa en la capa 3)
- `origen_repo` — de qué repo/commit salió

Campos de apoyo para las **bandejas** (no cambian el contrato): `subcategoria`, `confianza`,
`probabilidad`, `impacto`, sacados de `extra.metadata` de Semgrep (subcategory / confidence /
likelihood / impact). NULL si la regla no los trae.

### Bandejas: ruido de Semgrep separado ANTES de la revisión IA

- **Principal:** subcategory `vuln` (o sin subcategory) y confidence MEDIUM/HIGH (o sin confidence).
  Sin metadata → principal (preferimos no perder nada). En un grupo de reglas manda la más confiable.
- **Secundaria:** subcategory `audit`, confidence LOW, o regla silenciada.
- **Silenciado automático:** regla con 5+ revisados y 90%+ falsos positivos (sobre todos los repos;
  umbrales en `config.py`) → sus hallazgos "nuevo" van a secundaria ("regla ruidosa").
  Manual: `runa reglas --silenciar`; `runa reglas --reactivar` deshace las dos (queda guardado en
  la tabla `reglas_silenciadas`). Nada se borra.
- La bandeja se calcula al leer (no se guarda). La revisión IA, `runa contexto`, el reporte HTML y
  la web usan por defecto la principal; `--bandeja todas` (o el filtro de la web) suma la secundaria.

Export: a la estructura del **bug-bounty-assistant** (`findings/<programa>/`, para su
skill `report-builder`) y a un **reporte HTML legible**. No inventar formato propio
para el handoff: usar el que el assistant ya espera.

---

## Reglas de trabajo para Claude Code (obligatorias)

- Una fase por vez, en orden. Al terminar cada una: tests en verde, explicación
  en español simple, PRUEBAS.md actualizado, y PARAR hasta el "siguiente".
- Commits de git permitidos y recomendados (uno por fase que quede verde).
- NO reconstruir lo que ya anda. Código simple y comentado en español.
- Probar contra el repo-objetivo de prueba (ver Fase 0).
- Si algo queda dudoso, anotarlo en PRUEBAS.md, no inventar.

---

## Fase 0 — Base (hacer primero)

1. **git:** repo propio de runa (en `hackhive/runa/`, fuera de OneDrive si se
   puede), `.gitignore` con `.venv/`, `datos/`, reportes generados. Primer commit.
2. **Entorno:** un `.venv` con Semgrep instalado. Confirmar que corre
   (`semgrep --version`).
3. **Repo-objetivo de prueba:** una carpeta `objetivo-vulnerable/` con un par de
   archivos chicos que tengan bugs plantados a propósito (una inyección SQL
   obvia, un secreto hardcodeado, un XSS). Sirve para probar TODO sin tocar
   repos reales.

✅ Verde: "Corro runa contra objetivo-vulnerable/ y Semgrep encuentra los bugs
plantados."

---

## Fases de desarrollo (cada una termina con tests en verde)

### Fase 1 — Escaneo + guardado

Correr Semgrep sobre una carpeta, parsear su salida y guardar cada hallazgo en
SQLite con el esquema del protocolo. Comando simple: `runa <carpeta>`.
✅ "Escaneo el objetivo y los hallazgos quedan en la base con todos sus campos."

### Fase 2 — Reporte HTML

Generar un reporte HTML legible (sin servidor): lista de hallazgos agrupados por
severidad y categoría, con el fragmento de código. Se abre en el navegador.
✅ "Abro el reporte y veo los hallazgos ordenados y legibles."

### Fase 3 — Triage (marcar estado)

Poder marcar cada hallazgo: confirmado / no-paga / falso-positivo / revisado. Que el estado
se guarde. Filtrar por estado y severidad.
✅ "Marco un hallazgo como falso-positivo y queda guardado."

### Fase 4 — Skill de revisión IA (en Claude Code)

Un skill que: lee los hallazgos "nuevos" de la base, arma el contexto (fragmento +
archivo), y deja que Claude Code los revise y escriba `nota_ia` + ajuste de
severidad. SIN API: corre dentro de Claude Code.
Veredictos: REAL-REPORTABLE (→ confirmado) · REAL-NO-PAGA (→ no-paga, con "No paga porque: …")
· FALSO-POSITIVO · DUDOSO (→ revisado). Última pregunta: "¿Esto lo paga un programa de bug bounty?".
Hallazgos con la misma regla y el mismo patrón se revisan una vez y el veredicto se aplica al grupo.
✅ "Le paso los hallazgos al skill y vuelve con explicaciones y falsos-positivos
descartados."

### Fase 5 — Export al bug-bounty-assistant

Comando `runa exportar --programa <nombre>`: escribe **solo** los hallazgos `confirmado`
(real y reportable; **nunca** `no-paga`, falso-positivo ni revisado)
en `findings/<programa>/` del bug-bounty-assistant, con el formato que su skill
`report-builder` ya espera (y respetando su `scope/<programa>.scope.json`).
NO inventar un formato nuevo: antes de programar, leer el report-builder y copiar
su formato tal cual.

- La lógica vive en una **función reutilizable** en su propio módulo (lógica pura
  separada de la CLI), porque después la llama la web (Fase 6d).
- La CLI solo parsea argumentos y llama a esa función.

✅ "Exporto un hallazgo confirmado y el report-builder del assistant lo arma para
HackerOne."

### Fase 6 — Web local con NiceGUI (ya NO es opcional)

Web **local** (igual que mirador), escuchando solo en `127.0.0.1`. Usa la **misma
`datos/runa.db`** que la consola. La web envuelve el pipeline, no lo reemplaza:
cada botón llama a las mismas funciones que la CLI. Se hace en sub-fases, cada una
con tests en verde, commit y PARAR.

#### 6a — Esqueleto web

- Lista de hallazgos con filtros por **programa, repo, estado y severidad**.
- Detalle de un hallazgo: código alrededor + `nota_ia`.
- Marcar estado (y severidad) desde la web, con la misma validación que `runa marcar`.
- Sección **"Mis reportes"**: abre con un click los reportes HTML de `reportes/` y
  los findings exportados (Fase 5).

✅ "Marco un hallazgo en la web y `runa listar` en la consola lo muestra cambiado (y
al revés)."

#### 6b — Scope + Run

- Subir **uno o varios CSV de scope de HackerOne** (reglas abajo).
- Elegir repos con casillas → botón **Run**: clonar + Semgrep, con el progreso en
  pantalla.
- Programa + scope + repos quedan guardados en `runa.db`.

✅ "Subo el CSV de un programa, tildo un repo, aprieto Run y aparecen sus hallazgos
filtrados por ese programa."

#### 6c — Botón "Revisar con IA"

Ejecuta Claude Code en modo no interactivo (`claude -p`) con la **suscripción del
usuario, NUNCA por API**, para que corra la skill `revisar-hallazgos`. A la IA se le
pasa la `instruction` del scope de cada repo para que descarte lo que esté fuera de
alcance.

✅ "Aprieto Revisar con IA, veo el log en pantalla y los hallazgos quedan con
`nota_ia` y estado, igual que si corriera la skill desde VS Code."

Con `IA_MOTOR = "local"` el mismo botón (y la IA del Run y del Batch Run) usa Ollama en vez de
`claude -p`; sin Ollama abierto o sin el modelo, el botón queda deshabilitado con el motivo.

#### 6d — Botón "Generar reporte"

Exporta (función de la Fase 5) y corre el `report-builder` del bug-bounty-assistant
con `claude -p`. El resultado aparece en "Mis reportes".

✅ "Aprieto Generar reporte y el reporte para HackerOne aparece en Mis reportes."

Hecho así (ver PRUEBAS.md, Fase 6d): en "Mis reportes" se elige el programa: los que tienen
`scope/<P>.scope.json` en el assistant, y los importados por CSV en runa. Si un programa tiene los
dos, manda el scope.json. Si solo tiene CSV, entran solo los repos que pagan. Corre `claude -p "/report-builder ..."` con la carpeta de
trabajo = el assistant, en modo `dontAsk`. Lo único que puede escribir es
`findings/<P>/runa-*/report.md`, y no tiene Bash ni red. Los `report.md` que ya existen no se pisan,
salvo que tildes "rehacer". Como la evidencia de runa es código (no request/response), lo que pide
PoC dinámica queda marcado INCOMPLETO.

---

## Reglas del CSV de scope de HackerOne (Fase 6b)

Ejemplo real en `ejemplos/scopes_vercel.csv` (export de HackerOne del 2026-12-07: scope
público del programa, sin datos personales; los tests lo usan).

- Leerlo con el módulo **`csv`** de Python (no con `split`): hay campos entre
  comillas con saltos de línea adentro.
- runa usa filas con `asset_type` **`SOURCE_CODE` u `OTHER`** que tengan una URL de GitHub.
  Netflix (`ejemplos/scopes_netflix.csv`) pone repos como `OTHER` (Zuul, Spectator).
- La URL `github.com/<owner>/<repo>` se busca **primero en `identifier`** y, si no está, **adentro
  de `instruction`** (Netflix: identifier "Open Source - Atlas", instruction
  "## https://github.com/Netflix/atlas"). Si la instruction trae varias, vale la primera. En una
  fila `OTHER` solo cuenta un repo, nunca una org sola. La web muestra de dónde salió la URL
  (columna **"URL en"**: identifier / instruction / org).
- Solo cuentan las filas con `eligible_for_bounty == true` **y**
  `eligible_for_submission == true`. Las demás se muestran marcadas como **"no paga"**.
- Si la `instruction` **declara la fila fuera de scope** → **"no paga"**, aunque el CSV diga true.
  Cuenta una línea que dice solo eso, sin adornos de Markdown: `**Out of Scope**`,
  `**As of Feb 2026: out of scope**`. **No** cuenta `Out of scope:` como título de una lista de
  exclusiones (org de Vercel) ni una frase con exclusiones parciales ("out of scope for example
  code", better-auth; "anything outside code/crates is out of scope", malachite): esas filas pagan.
- `github.com/<owner>/<repo>` → repo clonable. El esquema es opcional (`https://`, `http://`,
  `www.`), igual que `.git` y la `/` final (Twilio los escribe sin esquema).
- `github.com/<owner>` (organización entera) → **NO se clona entera**. Se muestra aparte, con su
  `instruction` y el botón **Ver repos** (o `runa org`): lista sus repos públicos con la API de
  GitHub, sin forks ni archivados (sin token: 60 pedidos/hora; usa `GITHUB_TOKEN` si existe).
  Los que elegís se guardan como `repo-de-org`: heredan programa, "paga" y max_severity de la org,
  se clonan como cualquier repo, y **para el alcance vale lo que dice la org** (no son un asset
  listado aparte).
- `eligible_for_bounty` o `eligible_for_submission` en false → **"no paga"**: se muestra abajo en
  la tabla, nunca tildado, y el Run pide confirmación si lo tildás.
- Filas `URL` / `WILDCARD` (y `OTHER` sin repo de GitHub) → se muestran como **"no es para runa"**.
- Se guarda la columna **`instruction`** de cada repo, se muestra en la web y se le
  pasa a la IA en la revisión, para que descarte lo fuera de alcance (ej.:
  better-auth: solo core, no ejemplos ni docs).
- **Repo listado vs. org:** si un repo está listado como asset propio, valen **solo** las
  exclusiones de su propia `instruction` (sin instruction = todo bug de su código está en
  scope). La `instruction` de la fila de la org del mismo dueño solo **suma** alcance (ej.
  config / GitHub Actions) y **sus exclusiones no se le aplican**. Ejemplo Vercel: la org dice
  "bugs en el código: fuera", pero vercel/ms, eve, chat… están listados con bounty propio. A
  un repo de la org que **no** está listado le vale solo lo que dice la org.
- Nombre del programa: sale del nombre del archivo (`scopes_for_<programa>_at_...`),
  **editable** en la web.
- Varios CSV: se unen **sin duplicar repos**. Programa + scope + repos se guardan en
  `runa.db`.
- Clonar con `git clone --depth 1` en `repos/<owner>__<repo>`. Si ya existe, se
  actualiza en lugar de clonar de nuevo.
- Por defecto **ningún repo viene tildado**: hay repos enormes (next.js, turborepo).

---

## Reglas para `claude -p` (Fases 6c y 6d)

- **Antes de programar 6c**, verificar en la documentación oficial de Claude Code
  las flags exactas (`-p`, `--allowedTools`, etc.). No inventarlas.
- Solo con la **suscripción** del usuario, nunca por API. (Ojo: si en el entorno hay
  una `ANTHROPIC_API_KEY`, Claude Code puede usarla en vez de la suscripción; hay
  que verificar en la documentación cómo evitarlo y hacerlo al lanzar el proceso.)
- Si `claude` no está en el PATH: el botón queda **deshabilitado** con el mensaje
  "corré la skill desde VS Code".
- Permisos mínimos con `--allowedTools` (solo los comandos de runa y lectura del
  repo escaneado). **Prohibido `--dangerously-skip-permissions`.**
- **Un trabajo a la vez**, en segundo plano, con el log en pantalla y botón
  **Cancelar**.

---

## Módulos (detalle)

En CLAUDE.md hay una línea por módulo; acá va cómo funciona cada uno por dentro.

- **`ia.py`** — `ia.motor()` lee el motor elegido (preferencias); `ia.revisar` despacha a
  `ia_local` o a `revisar_claude`; `ia.disponible()` habilita los botones de IA de la web.
  Camino Claude: `claude -p "/revisar-hallazgos ..."` con `--permission-mode dontAsk`,
  `--allowedTools` solo de runa + `Edit(./datos/revisiones/**)`, sin variables de API, exige
  `claude auth status` = claude.ai (flags verificadas en la doc oficial, ver PRUEBAS.md 6c).
- **`ia_local.py`** — revisión con Ollama en 127.0.0.1. El código decide el tipo de archivo
  (servicio / CLI / librería por imports y rutas), las fuentes de input remoto y si un real
  "no paga" (por la regla de Semgrep); el modelo solo dice REAL / FALSO-POSITIVO / DUDOSO, en un
  JSON con schema que se valida contra enums. Marca con `base.marcar`; la severidad solo se ajusta
  en los `confirmado`. JSON de auditoría en `datos/revisiones/revision-local-*`. Resultados
  medidos en PRUEBAS.md.
- **`preferencias.py`** — `datos/preferencias.json`: motor de IA elegido en la tuerca ⚙ (lo leen
  web, Run y Batch Run). El modo oscuro va aparte, en `app.storage.general` de NiceGUI (`.nicegui/`).
- **`reportar.py`** — botón "Generar reporte": `exportar()` + `claude -p "/report-builder ..."` con
  cwd = assistant; solo puede escribir `Edit(./findings/<P>/runa-*/report.md)`, sin Bash ni red;
  no pisa report.md salvo "rehacer".
- **`trabajos.py`** — un trabajo a la vez en segundo plano, log + Cancelar que mata el proceso;
  `GESTOR` único para toda la web.
- **`bandejas.py`** — principal / secundaria según la metadata de la regla + historial por regla +
  silenciado; la bandeja se calcula al leer, no se guarda.
- **`limpieza.py`** — Cerrar programa / Borrar repo: plan → resumen → borrar; solo adentro de
  `repos/`, `reportes/`, `datos/` y `findings/<P>/runa-*`; si falla el disco la base no se toca;
  la base va en una transacción.
- **`github_org.py`** — API pública de GitHub: repos de una org, solo lectura, User-Agent genérico.
- **`base.py`** — SQLite, migra sola las columnas nuevas. Tablas: `hallazgos`, `programas`,
  `scope`, `reglas_silenciadas`, `cola`. Severidad ajustada (`severidad_ajustada = 1`), `estado` y
  `nota_ia` no se pisan al re-escanear.
- **`contexto.py`** — Markdown para la IA; `runa contexto` muestra el "Alcance según el scope"
  (instruction del CSV).
- **Ejemplos reales de CSV** (los usan los tests): `ejemplos/scopes_vercel.csv`,
  `ejemplos/scopes_twilio.csv` (sin esquema, orgs enteras y un repo que no paga) y
  `ejemplos/scopes_netflix.csv` (repos como OTHER, URL en instruction).

---

## Fuera de alcance (por ahora)

- Análisis que ejecuta el código (DAST) — eso es mirador.
- Motor de reglas propio (usamos Semgrep).
- IA por API (la IA es Claude Code con la suscripción —skill o `claude -p`— o un modelo local de Ollama).
- Web expuesta a la red: la web de runa es solo `127.0.0.1`.
- Soporte de todos los lenguajes desde el día 1 (arrancar por los que Semgrep ya
  cubre fuerte: JS/TS, Python, Java).
- Importar un repo bajado por el "Git Exposed" de mirador: estaba en la Fase 5 vieja,
  queda para más adelante (con la web, alcanza con apuntar a esa carpeta).

---

## Decisiones abiertas (confirmar cuando aparezcan)

- ¿hackhive/runa se mueve a una carpeta fuera de OneDrive? Recomendado SÍ.

Decisiones ya cerradas (antes estaban abiertas):
- UI: **sí**, web local con NiceGUI (Fase 6), además del reporte HTML.
- IA en la web: **botón que lanza `claude -p` con la suscripción**, sin API ni costo
  por token (Fase 6c).
