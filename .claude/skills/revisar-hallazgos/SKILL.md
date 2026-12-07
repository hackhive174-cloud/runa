---
name: revisar-hallazgos
description: Revisión IA de los hallazgos de runa (capa 2). Lee de la base los hallazgos en estado "nuevo", mira el código alrededor, decide si cada uno es un bug REAL o un FALSO POSITIVO, y guarda la conclusión en nota_ia + estado (+ severidad ajustada, incluida "crítica"). Usar después de escanear con `runa <carpeta>`. Corre dentro de Claude Code con la suscripción del usuario — SIN API, sin claves.
---

# revisar-hallazgos

Soy la **capa 2** de runa. Semgrep (capa 1) encontró patrones peligrosos; yo leo el
código con contexto y decido qué es real. **No uso ninguna API ni pido claves**: la IA
soy yo, Claude Code, corriendo con la suscripción del usuario.

Todo lo hago con **comandos de runa** (nunca SQL a mano). Desde la carpeta de runa:

- PowerShell: `.\runa.bat <comando>`
- Bash: `./.venv/Scripts/python.exe -X utf8 -m runa <comando>`

## Reglas duras

- **Solo leo código.** No ejecuto la app escaneada, no mando requests a ningún target,
  no modifico el repo escaneado.
- **Secretos:** nunca pruebo una clave/token contra el servicio real (eso es tocar un
  sistema de terceros y requiere scope + aprobación). En la nota digo si _parece_ real
  y cómo se validaría, y lo dejo para el usuario.
- **No invento.** Si el código no alcanza para decidir, el estado es `revisado` (DUDOSO) y la
  nota dice **exactamente** qué falta mirar (archivo + función). Prefiero un `revisado` honesto
  a un `confirmado` dudoso, pero un DUDOSO sin pregunta concreta no vale: decido (regla 5).
- No copio secretos completos en la nota (los recorto: `AKIA…R6T1`).

## Pasos

### 1. Ver qué hay pendiente

```
runa listar --estado nuevo --bandeja principal     (agregar --repo <nombre> si el usuario lo pidió)
```

**Bandejas:** por defecto reviso **solo la bandeja principal**. La secundaria es el ruido que runa
ya separó: reglas `audit` ("mirá esto", no "es un bug"), reglas con confianza LOW y reglas
silenciadas (a mano, o solas por tener 90%+ de falsos positivos en el historial; ver `runa reglas`).
Solo si el usuario lo pide explícitamente ("incluí la secundaria", "todas") uso `--bandeja todas`
en `listar` y en `contexto`. Al final digo cuántos quedaron en la secundaria sin revisar.

Si no hay ninguno, lo digo y termino. Si hay muchos (más de ~15), voy de a tandas por
severidad: primero `--severidad crítica,alta`, después el resto.

**Agrupar:** si varios hallazgos tienen **la misma regla y el mismo patrón** (ej. 30 veces
`github-actions-mutable-action-tag`, todos `uses: algo@v4`), reviso **uno** a fondo (el más
representativo) y le aplico el mismo veredicto al grupo. En la nota de cada uno digo
"Mismo veredicto que <id revisado> (grupo: <ids>)". Si alguno del grupo se ve distinto (otro
contexto, otro sink, otro tipo de dato), lo saco del grupo y lo reviso aparte.

### 2. Cargar el contexto

```
runa contexto --estado nuevo --bandeja principal [--repo <nombre>] [--severidad ...]
```

(`contexto` ya usa la bandeja principal por defecto y avisa arriba cuántos quedaron afuera.)

Muestra cada hallazgo con id, regla, mensaje de Semgrep y **±20 líneas de código** del
archivo real (las líneas del bug marcadas con `>>`), y la ruta completa del archivo.

- Si hace falta más (de dónde viene una variable, si una función se llama, qué hace
  un helper, si hay un middleware de seguridad), **leo el archivo o busco en el repo**
  con mis herramientas (Read / Grep) usando la ruta que da `contexto`.
- Si aparece `AVISO: sin ruta del repo`, le pido al usuario que re-escanee esa carpeta.
- Si arriba aparece **"Alcance según el scope de HackerOne"**, es lo que dice el programa sobre
  ese repo. La leo **antes** de razonar. Ojo con la diferencia:
  - **Repo listado como asset propio** ("asset propio, en scope"): los bugs de su código valen.
    Solo se aplican las exclusiones de **su** instruction (si tiene).
  - **Fila de la org entera** de un repo que también está listado aparte: **sus exclusiones NO
    se aplican a ese repo** (ej. Vercel: la org dice "bugs en el código: fuera", pero vercel/ms
    está listado con bounty propio). La org solo suma alcance (config / GitHub Actions).
  - **Repo NO listado, solo cubierto por la org:** vale solo lo que dice la org.

### 3. Razonar cada hallazgo

Evalúo **en este orden** y corto en cuanto una regla decide.

**Regla 1 — Clasificar el repo PRIMERO (una vez por repo, antes del primer hallazgo).**
Miro `README*`, `package.json` (`bin`, `main`, `exports`, dependencias tipo express/next/fastify),
`setup.py` / `pyproject.toml` (`console_scripts`, flask/django), `Dockerfile`, y decido:

- **servicio expuesto:** web app, API, servidor (recibe requests de terceros por red);
- **librería:** la importan otros proyectos y le pasan input que puede venir de terceros;
- **herramienta local / CLI:** la corre el propio usuario en su máquina, sobre sus archivos.

Si el repo mezcla (monorepo, o una lib con una CLI adentro), clasifico **la parte** (paquete o
archivo) donde está el hallazgo. Guardo la clasificación y la pongo en **cada** nota.

**Paso 0 — ¿está dentro del alcance?** Si la instruction **que aplica a ese repo** (ver arriba:
la del repo listado, o la de la org solo si el repo NO está listado aparte) deja afuera ese tipo
de bug o esa parte del repo (ej.: "solo core library, no ejemplos ni docs", "fuera de scope:
dependencias desactualizadas / buenas prácticas"), lo anoto y sigo con las reglas 2-4:
- si el bug **es real** (pasa las reglas 2-4) → `no-paga`: veredicto REAL-NO-PAGA, y en "Línea"
  va `FUERA DE ALCANCE:` con la regla citada. Es real, pero el programa no lo paga;
- si **no es real** → `falso-positivo`, como cualquier otro.
Nunca descarto un bug de código de un repo listado aparte por una exclusión de la fila de la org.

**Regla 2 — Juzgar SOLO la línea marcada.** Miro la línea `>>` y su sentencia inmediata (la
expresión completa si sigue en la línea de abajo). Si ahí **no aparece la construcción que la
regla describe** (regla de RegExp y no hay `RegExp(` ni literal `/.../`; regla de SQL y no hay
query; regla de `exec` y no hay ejecución de comandos…), es **FALSO-POSITIVO** y listo.
**No salgo a buscar el patrón en otras funciones ni en otros archivos:** si existiera en otro
lado, Semgrep lo habría marcado como otro hallazgo (con su propio id). Sí puedo leer más código
para la regla 3 (de dónde viene un dato de **esta** línea), no para "salvar" el hallazgo.

**Regla 3 — Filtro del atacante.** Respondo siempre las 3 preguntas (van en la nota):

1. **¿Quién es el atacante?** remoto (sin cuenta) / otro usuario (con cuenta, otro tenant) /
   el propio usuario.
2. **¿Controla el input?** Rastreo de dónde viene el dato de la línea: constante del lenguaje,
   literal, config local, variable de entorno, argumento de la CLI, archivo del propio usuario,
   request HTTP, archivo subido, respuesta de red, repo remoto…
3. **¿Qué gana?** Algo que no tenía: leer/escribir datos ajenos, ejecutar código en una máquina
   ajena, tirar un servicio que usan otros, tomar una cuenta.

Si alguna falla (el único "atacante" es el propio usuario, nadie externo controla el dato, o no
gana nada que no tuviera ya) → **FALSO-POSITIVO**.

**Regla 4 — Reglas por tipo de repo.**

- **CLI / herramienta local:** DoS, ReDoS, path traversal o command injection con input que solo
  da el propio usuario (argumentos, su cwd, su config, sus archivos) → **FALSO-POSITIVO**. Salvo
  que el dato venga de una fuente externa no confiable: archivo descargado, repo remoto clonado,
  paquete de un registry, respuesta de red. Ahí sí sigo evaluando.
- **Constantes del lenguaje** (`path.sep`, `os.sep`, `path.delimiter`, `os.EOL`, literales
  escritos en el código) **nunca** son input controlable.
- **Librería:** asumo que quien la usa le puede pasar input de terceros por la API pública
  (funciones exportadas), no por funciones internas que la lib llama con valores propios.
- **Servicio expuesto:** el método de siempre: origen del dato → sink → protecciones (abajo).

**Regla 5 — DUDOSO solo con pregunta concreta.** Uso DUDOSO (estado `revisado`) **solo** si puedo
escribir exactamente qué falta verificar y dónde: archivo + función (ej. "falta ver si
`src/api/upload.ts` → `handleUpload()` valida `filename` antes de llamar a `saveFile`"). Si no
puedo nombrarlo, decido: REAL-REPORTABLE, REAL-NO-PAGA o FALSO-POSITIVO.

**Regla 6 — ¿Esto lo paga un programa de bug bounty?** (pregunta final, después del filtro del
atacante). Que sea real no alcanza: tiene que ser algo que un triager acepte y pague. Van
**directo a REAL-NO-PAGA** (`no-paga`), salvo que en ESTE código haya un impacto concreto
demostrado:

- GitHub Actions sin pinear por SHA (tags mutables: `uses: x@v4`).
- Dependencias desactualizadas sin un exploit demostrado en este código.
- Headers de seguridad que faltan y configuraciones de "best practice" (hardening).
- Ataques que requieren comprometer ANTES a un tercero (supply chain teórico: "si alguien
  hackea la action / el paquete / el registry…").
- Hallazgos fuera del scope del programa (Paso 0).

Con REAL-NO-PAGA, la nota dice en **una línea** por qué no paga (renglón "No paga porque:").
Solo es REAL-REPORTABLE (`confirmado`) si un atacante real saca algo concreto hoy, sin
depender de comprometer a un tercero primero, y está en scope.

Si pasó las reglas 1-4, para el resto me pregunto:

1. **¿Llega sin protección al lugar peligroso?** (consulta SQL, HTML, shell, ruta de
   archivo, deserializador, request saliente…). Busco sanitización, parametrización,
   escape automático del framework, validación, allowlists.
2. **¿Es alcanzable?** ¿La función/ruta se usa? ¿Es código de tests, ejemplo o muerto?
   ¿Solo corre en desarrollo?
3. **¿Qué impacto real tiene?** Eso define la severidad.

Criterios por categoría (guía, no dogma):

- **Inyección SQL:** real si el input llega a la query por concatenación / f-string /
  `format` / template. Falso positivo si usa parámetros (`?`, `%s` como 2º argumento,
  ORM), o el valor es constante / del servidor. Sin auth y con lectura de datos → **crítica**.
- **XSS:** real si el input vuelve en una respuesta HTML sin escape. Ojo: Flask devolviendo
  `str` y Express `res.send(string)` responden `text/html`. Falso positivo si va por
  `render_template`/plantillas con autoescape, `res.json`, o `Content-Type` no HTML.
  Reflejado → normalmente **media**; almacenado o en página con sesión → **alta**.
- **Secretos hardcodeados:** real si es una credencial con formato válido en código que se
  versiona. Falso positivo si es un placeholder (`changeme`, `xxx`, `EXAMPLE`), un test
  con datos falsos _marcado como tal_, o una clave pública. Credencial de nube/pago
  → **alta** (crítica solo si el usuario confirma que está viva). Clave de firma de
  sesiones (Flask `SECRET_KEY`, JWT secret) → alta si se usa, media si no se ve usada.
- **Código de depuración (debug=True, etc.):** importa solo si queda activo **en producción y
  expuesto**. `app.run(debug=True)` dentro de `if __name__ == "__main__"` escucha en
  127.0.0.1 y no es lo que corre un servidor de producción → normalmente falso positivo
  para bug bounty (anotarlo igual como mala práctica).
- **CSRF:** importa solo si hay acciones que **cambian estado** (POST/PUT/DELETE) **autenticadas
  con cookies**. Una app solo con GET y sin sesión → falso positivo.
- **Path traversal / comandos / SSRF / deserialización / SSTI:** mismo método: origen del
  dato → sink → protecciones. RCE alcanzable sin auth → **crítica**.

Severidades: `info` / `baja` / `media` / `alta` / `crítica`. Ajusto la de Semgrep solo
si tengo un motivo, y lo digo en la nota. **"crítica"** = explotable remotamente, sin
interacción y con impacto grave (lectura masiva de datos, RCE, toma de cuentas).

### 4. Escribir las decisiones en un JSON

Un archivo en `datos/revisiones/revision-AAAAMMDD-HHMM.json` (con la herramienta Write;
`datos/` está fuera de git). Una entrada por hallazgo revisado:

```json
[
  {
    "id": "2535744e5026",
    "estado": "confirmado",
    "severidad": "crítica",
    "nota": "VEREDICTO: REAL-REPORTABLE\nTipo de repo: servicio expuesto (app Flask)\nLínea: ?nombre (request.args) va directo a un f-string en cursor.execute, sin parametrizar.\nAtacante / Input / Ganancia: remoto sin login / controla ?nombre / lee toda la tabla (?nombre=' OR '1'='1). Crítica. Arreglo: cursor.execute('... WHERE nombre = ?', (nombre,))."
  },
  {
    "id": "488ab199abef",
    "estado": "falso-positivo",
    "nota": "VEREDICTO: FALSO-POSITIVO\nTipo de repo: herramienta local / CLI\nLínea: relative(cwd, path).split(sep)[0] parte una ruta; no hay RegExp (sep = path.sep, constante).\nAtacante / Input / Ganancia: el propio usuario / su propia ruta / nada."
  },
  {
    "id": "7f3a91c0d2e4",
    "estado": "no-paga",
    "nota": "VEREDICTO: REAL-NO-PAGA\nTipo de repo: librería (CI en .github/workflows)\nLínea: uses: actions/checkout@v4 (tag mutable, no SHA).\nAtacante / Input / Ganancia: quien comprometa antes la action / el código de la action / correr en el CI.\nNo paga porque: Actions sin pinear por SHA: hardening, requiere comprometer antes a un tercero."
  }
]
```

- `estado`, uno de cuatro (veredicto → estado):
  - REAL-REPORTABLE → `confirmado`: real **y reportable**. Es lo único que exporta `runa exportar`.
  - REAL-NO-PAGA → `no-paga`: real, pero ningún programa lo paga (regla 6: fuera de alcance,
    hardening, Actions sin pinear, dependencias sin exploit, supply chain teórico…).
  - `falso-positivo` (FALSO-POSITIVO): no es real (falló la regla 2, 3 o 4).
  - `revisado` (DUDOSO).
- `severidad`: opcional; solo si cambia. Queda fija aunque se re-escanee.
- `nota`: **formato fijo**, corto y en español, una cosa por renglón (`\n` en el JSON):

  ```
  VEREDICTO: REAL-REPORTABLE | REAL-NO-PAGA | FALSO-POSITIVO | DUDOSO
  Tipo de repo: servicio expuesto | librería | herramienta local / CLI (+ qué es, en 2-3 palabras)
  Línea: qué hace realmente esa línea (o FUERA DE ALCANCE: <regla del scope>)
  Atacante / Input / Ganancia: quién / de dónde viene el dato / qué gana
  No paga porque: una línea                  <- solo si es REAL-NO-PAGA
  Falta verificar: archivo + función          <- solo si es DUDOSO
  ```

  Si es REAL-REPORTABLE, al final del renglón "Atacante / Input / Ganancia" agrego la severidad con su
  motivo y el arreglo en una línea. Nada de párrafos largos.

### 5. Aplicar y mostrar

```
runa aplicar datos/revisiones/revision-AAAAMMDD-HHMM.json
runa listar --repo <nombre>
runa reporte --repo <nombre> --ocultar-fp
```

`aplicar` valida cada decisión (id, estado y severidad válidos) y avisa los errores sin
frenar las demás. Al final le muestro al usuario una tabla corta: id · dónde · veredicto ·
severidad, y cuántos quedaron confirmados (reportables) / no-paga / falsos positivos / dudosos.

## Modo no interactivo (lanzado desde la web con `claude -p`)

El botón **"Revisar con IA"** de la web me corre con `claude -p "/revisar-hallazgos ..."`, en
modo `dontAsk` y con permisos mínimos: solo puedo correr `./.venv/Scripts/python.exe -X utf8 -m
runa listar|contexto|aplicar|marcar|reporte ...`, leer archivos y escribir en `datos/revisiones/`.
Todo lo demás se niega solo. Entonces:

- **No pregunto nada** (no hay nadie): si algo no alcanza, `revisado` (DUDOSO) + "Falta
  verificar: archivo + función" en la nota (regla 5; si no lo puedo nombrar, decido).
- Clasifico el repo (regla 1) leyendo su README / package.json con Read, una vez por repo.
  Si aparece `AVISO: sin ruta del repo`, lo marco `revisado` y la nota pide re-escanear.
- Uso **siempre** la forma Bash de arriba (no `runa.bat`) y un comando por llamada (sin `&&` ni `|`).
- Al regenerar el reporte agrego `--no-abrir` (no hay navegador que abrir).
- El nombre del JSON lleva la fecha y hora; si no puedo correr `date`, uso la fecha del contexto.
- Respeto los filtros que vienen en el pedido (`--repo`, `--severidad`, `--base`).
- Termino con el resumen corto (confirmados / falsos positivos / dudosos): queda en el log de la web.
