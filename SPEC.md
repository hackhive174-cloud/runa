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
  usuario. Sin costo por token. (Una clave API opcional queda para el futuro, si
  algún día se quiere automatizar sin la persona presente.)
- **Dos capas, en orden:**
  1. Semgrep → pasada ancha, rápida, encuentra patrones peligrosos conocidos.
  2. IA (skill) → revisa los hallazgos sospechosos, entiende el contexto, explica
     por qué es (o no es) vulnerable, y caza bugs de lógica que el patrón no ve.
- **Salida: SQLite + un reporte HTML** que se abre solo en el navegador (sin
  servidor, sin API). Lo visual sale barato.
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
- `estado` — nuevo / revisado / confirmado / falso-positivo
- `nota_ia` — explicación de la revisión IA (se completa en la capa 3)
- `origen_repo` — de qué repo/commit salió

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

Poder marcar cada hallazgo: confirmado / falso-positivo / revisado. Que el estado
se guarde. Filtrar por estado y severidad.
✅ "Marco un hallazgo como falso-positivo y queda guardado."

### Fase 4 — Skill de revisión IA (en Claude Code)

Un skill que: lee los hallazgos "nuevos" de la base, arma el contexto (fragmento +
archivo), y deja que Claude Code los revise y escriba `nota_ia` + ajuste de
severidad. SIN API: corre dentro de Claude Code.
✅ "Le paso los hallazgos al skill y vuelve con explicaciones y falsos-positivos
descartados."

### Fase 5 — Conexión con mirador y bug-bounty-assistant

- Importar un repo que mirador bajó con su "Git Exposed".
- Exportar hallazgos confirmados a la estructura que YA usa el bug-bounty-assistant
  (otra herramienta de hackhive): escribir en `findings/<programa>/` con el formato
  que su skill `report-builder` espera, y respetar sus `scope/<programa>.scope.json`.
  NO inventar un formato nuevo: runa se enchufa al que ya existe.
  ✅ "Exporto un hallazgo confirmado y el report-builder del assistant lo arma para
  HackerOne."

### Fase 6 — App web (FUTURO, opcional)

Recién cuando las fases 0-5 funcionen bien por consola. La app web NO reemplaza el
cerebro: lo envuelve. La idea: una pantalla (estilo mirador / NiceGUI) donde

1. pegás un repo (URL o carpeta), 2) corre el escaneo (Semgrep), 3) muestra los
   hallazgos en una tabla interactiva (el reporte HTML pero vivo), 4) marcás
   falsos-positivos y exportás. O sea: lo visual encima del pipeline que ya existe.

Decisión clave de esta fase — DÓNDE corre la IA:

- **Híbrida (recomendada, sin costo):** la web hace escaneo + tabla + triage +
  export; la revisión IA se sigue corriendo como skill en Claude Code (suscripción,
  sin API). Menos "un botón", pero gratis.
- **Web con botón de IA (cuesta):** un botón "revisar con IA" en la pantalla →
  necesita clave API → paga por uso. UX más linda, pero con costo.
  Arrancar híbrida; sumar la API solo si más adelante se quiere el clic mágico y se
  acepta el gasto.

---

## Fuera de alcance (por ahora)

- Análisis que ejecuta el código (DAST) — eso es mirador.
- Motor de reglas propio (usamos Semgrep).
- IA por API (usamos skill en Claude Code).
- Soporte de todos los lenguajes desde el día 1 (arrancar por los que Semgrep ya
  cubre fuerte: JS/TS, Python, Java).

---

## Decisiones abiertas (confirmar cuando aparezcan)

- ¿hackhive/runa se mueve a una carpeta fuera de OneDrive? Recomendado SÍ.
- ¿UI tipo NiceGUI (como mirador) más adelante, o alcanza con el reporte HTML?
  Recomendado: arrancar con HTML, UI después si hace falta (ver Fase 6).
- App web: ¿híbrida (IA en Claude Code, sin costo) o con botón de IA por API (con
  costo)? Recomendado: híbrida primero (ver Fase 6).
