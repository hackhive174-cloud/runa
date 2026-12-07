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
- **No invento.** Si el código no alcanza para decidir, el estado es `revisado` y la nota
  dice qué falta mirar. Prefiero un `revisado` honesto a un `confirmado` dudoso.
- No copio secretos completos en la nota (los recorto: `AKIA…R6T1`).

## Pasos

### 1. Ver qué hay pendiente

```
runa listar --estado nuevo            (agregar --repo <nombre> si el usuario lo pidió)
```

Si no hay ninguno, lo digo y termino. Si hay muchos (más de ~15), voy de a tandas por
severidad: primero `--severidad crítica,alta`, después el resto.

### 2. Cargar el contexto

```
runa contexto --estado nuevo [--repo <nombre>] [--severidad ...]
```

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

**Paso 0: ¿está dentro del alcance?** Si la instruction **que aplica a ese repo** (ver arriba:
la del repo listado, o la de la org solo si el repo NO está listado aparte) deja afuera ese tipo
de bug o esa parte del repo (ej.: "solo core library, no ejemplos ni docs", "fuera de scope:
dependencias desactualizadas / buenas prácticas"), el hallazgo es `falso-positivo` **para este
programa**, aunque el patrón sea real. La nota empieza con `FUERA DE ALCANCE:` y cita la regla.
Nunca descarto un bug de código de un repo listado aparte por una exclusión de la fila de la org.

Después, para cada uno me pregunto, en este orden:

1. **¿Llega dato controlado por un atacante?** (parámetro HTTP, header, cookie, body,
   archivo subido, mensaje de cola…). Sigo la variable hacia atrás hasta su origen.
2. **¿Llega sin protección al lugar peligroso?** (consulta SQL, HTML, shell, ruta de
   archivo, deserializador, request saliente…). Busco sanitización, parametrización,
   escape automático del framework, validación, allowlists.
3. **¿Es alcanzable?** ¿La función/ruta se usa? ¿Es código de tests, ejemplo o muerto?
   ¿Solo corre en desarrollo?
4. **¿Qué impacto real tiene?** Eso define la severidad.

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
    "nota": "REAL. El parámetro ?nombre (request.args) va directo a un f-string en cursor.execute (línea 19), sin parametrizar. Sin autenticación. Explotación: ?nombre=' OR '1'='1 devuelve toda la tabla. Severidad crítica: lectura de la base sin login. Arreglo: cursor.execute('... WHERE nombre = ?', (nombre,))."
  }
]
```

- `estado`: `confirmado` (bug real), `falso-positivo` (ruido) o `revisado` (no alcanza
  para decidir).
- `severidad`: opcional; solo si cambia. Queda fija aunque se re-escanee.
- `nota` (español, claro, 2-6 líneas): empieza con **REAL / FALSO POSITIVO / DUDOSO**,
  después el **por qué** (origen del dato → sink → protección), cómo se explotaría o
  qué lo impide, por qué esa severidad, y el arreglo en una línea.

### 5. Aplicar y mostrar

```
runa aplicar datos/revisiones/revision-AAAAMMDD-HHMM.json
runa listar --repo <nombre>
runa reporte --repo <nombre> --ocultar-fp
```

`aplicar` valida cada decisión (id, estado y severidad válidos) y avisa los errores sin
frenar las demás. Al final le muestro al usuario una tabla corta: id · dónde · veredicto ·
severidad, y cuántos quedaron confirmados / falsos positivos / dudosos.

## Modo no interactivo (lanzado desde la web con `claude -p`)

El botón **"Revisar con IA"** de la web me corre con `claude -p "/revisar-hallazgos ..."`, en
modo `dontAsk` y con permisos mínimos: solo puedo correr `./.venv/Scripts/python.exe -X utf8 -m
runa listar|contexto|aplicar|marcar|reporte ...`, leer archivos y escribir en `datos/revisiones/`.
Todo lo demás se niega solo. Entonces:

- **No pregunto nada** (no hay nadie): si algo no alcanza, `revisado` + qué falta en la nota.
  Si aparece `AVISO: sin ruta del repo`, lo marco `revisado` y la nota pide re-escanear.
- Uso **siempre** la forma Bash de arriba (no `runa.bat`) y un comando por llamada (sin `&&` ni `|`).
- Al regenerar el reporte agrego `--no-abrir` (no hay navegador que abrir).
- El nombre del JSON lleva la fecha y hora; si no puedo correr `date`, uso la fecha del contexto.
- Respeto los filtros que vienen en el pedido (`--repo`, `--severidad`, `--base`).
- Termino con el resumen corto (confirmados / falsos positivos / dudosos): queda en el log de la web.
