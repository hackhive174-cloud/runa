# runa

> 🇬🇧 [English version](README.md)

**runa** es un analizador estático de código fuente (SAST) para bug bounty, escrito en Python.
Escanea un repositorio con [Semgrep](https://semgrep.dev), guarda cada hallazgo en SQLite y después
una IA los revisa uno por uno para separar los bugs reales y reportables de los falsos positivos:
con un modelo local (gratis, sin internet) o con Claude Code. Todo corre en tu máquina, con una
interfaz web local.

> ⚠️ **Solo uso ético.** runa es una herramienta para analizar código **tuyo** o código sobre el
> que tenés **autorización explícita** (por ejemplo, repositorios dentro del alcance de un programa
> de bug bounty). Respetá el scope de cada programa y nunca pruebes contra servicios reales las
> credenciales que encuentres en el código sin permiso. Sos el único responsable del uso que le des.

"runa": descifrar los símbolos del código para revelar lo oculto. Es la hermana estática de
[mirador](https://github.com/hackhive174-cloud/mirador), que trabaja sobre tráfico HTTP en vivo.

## Funcionalidades

Todo está disponible desde la consola (`runa.bat`) y desde la web (`http://127.0.0.1:8090`), con
las pestañas **Hallazgos**, **Scope + Run** y **Mis reportes**:

- **Escaneo** – Semgrep con los packs `p/default`, `p/secrets` y `p/nodejsscan`, deduplicado (varias
  reglas sobre las mismas líneas quedan como un solo hallazgo). Por defecto saltea ejemplos, docs,
  tests y fixtures (casi nunca pagan); `--todo` escanea todo.
- **Bandejas** – el ruido se separa *antes* de la IA: las reglas `audit`, las de confianza `LOW` y
  las que en tu propio historial dan casi siempre falso positivo van a una bandeja secundaria.
  También se pueden silenciar reglas a mano (`runa reglas`).
- **Revisión IA** – cada hallazgo se lee con ±20 líneas del código real y termina en un estado:

  | Estado | Significa |
  |---|---|
  | `confirmado` | real **y** reportable |
  | `no-paga` | real, pero ningún programa lo pagaría (hardening, modo debug, CSRF sin impacto, fuera de scope…) |
  | `falso-positivo` | no es real |
  | `revisado` | dudoso: la nota dice exactamente qué archivo y función mirar |

  Dos motores, que se eligen en el panel de configuración ⚙ y se recuerdan (ver
  [Motores de IA](#motores-de-ia)).
- **Scope de HackerOne** – importás el CSV de scope de un programa: runa lista los repos de GitHub,
  cuáles pagan y qué dice el programa de cada uno (ese texto se le pasa a la IA). Las
  organizaciones enteras (`github.com/<org>`) se pueden expandir en sus repos públicos.
- **Run / Batch Run** – clonar (`--depth 1`) y escanear uno o muchos repos. Batch Run va por tandas,
  de chico a grande, con revisión IA entre tandas; la cola se guarda en la base y se puede retomar
  después de una pausa o un corte.
- **Triage a mano** – cambiar estado, severidad y nota desde la consola o la web. La severidad
  ajustada, el estado y la nota sobreviven a los re-escaneos.
- **Reporte HTML** – un solo archivo autocontenido (sin JavaScript, sin recursos externos, todo el
  código escaneado escapado), que se regenera desde la base cuando quieras.
- **Export** – los `confirmado` se exportan a una carpeta compañera de bug bounty, y "Generar
  reporte" arma el borrador del reporte con Claude (ver
  [Integración con el assistant](#integración-con-el-assistant)).
- **Limpieza** – cerrar un programa terminado: repos clonados, hallazgos, scope y reportes, de una vez.

También incluye:

- **`objetivo-vulnerable/`** – un proyecto chiquito con bugs **plantados a propósito** (inyección
  SQL, XSS, secretos hardcodeados) y un falso positivo plantado, para probar runa sin tocar código
  de nadie. Los "secretos" que tiene son falsos.
- **`ejemplos/`** – CSV de scope reales (públicos) de HackerOne que usan los tests.
- **`.claude/skills/revisar-hallazgos/`** – la skill de Claude Code que usa el motor Claude.

## Motores de IA

| Motor | Cómo | A favor | En contra |
|---|---|---|---|
| **Local** (por defecto) | [Ollama](https://ollama.com) en `127.0.0.1`, `qwen2.5-coder:7b` | gratis, sin límite de uso, el código escaneado **no sale de tu PC** | más lento (~1,5 min por hallazgo en una laptop sin GPU) y menos preciso: **revisá los `confirmado` antes de reportar** |
| **Claude** | Claude Code en modo no interactivo (`claude -p`) corriendo la skill `revisar-hallazgos`, con tu **suscripción** | razona mejor, puede leer más del repo, aplica las exclusiones del scope | gasta tu cuota de Claude |

Para que un modelo chico rinda, runa decide con código todo lo que se puede decidir con código: si
el archivo es un servicio HTTP, una CLI o una librería (imports y rutas), de dónde viene el input
(`request.args`, `req.query`…) y qué tipos de regla no pagan. Al modelo solo le pregunta si el bug
es real, con un JSON schema que se valida antes de escribir nada.

runa **nunca** usa una clave de API de Anthropic: el motor Claude saca las variables de API del
entorno y no corre si `claude auth status` no dice que el login es con suscripción.

## Arquitectura

```
 repo ──► Semgrep (capa 1: patrones) ──► parser ──► SQLite (datos/runa.db)
                                                          │
                     ┌────────────────────────────────────┤
                     ▼                                    ▼
        revisión IA (capa 2)                    reporte HTML (sin servidor)
        modelo local (Ollama) o Claude Code     + export al bug-bounty-assistant
                     ▲                                    ▲
                     └──────── web local (NiceGUI) ───────┘   misma runa.db
```

| Parte | Tecnología | Rol |
|---|---|---|
| Escáner | Semgrep 1.188 | SAST por patrones, reglas de la comunidad |
| Almacenamiento | SQLite | Hallazgos, programas, scope, reglas silenciadas, cola del batch |
| IA (local) | Ollama + `qwen2.5-coder:7b` | Real / falso positivo / dudoso, sin internet |
| IA (Claude) | Claude Code (`claude -p`) | Revisión a fondo con la skill `revisar-hallazgos` |
| Interfaz | NiceGUI 3.18 | Web local |

La web no tiene lógica propia: llama a las mismas funciones que la consola, sobre la misma base.

```
runa/
├── runa/
│   ├── __main__.py      # consola (runa <carpeta>, listar, marcar, revisar, web, …)
│   ├── escaneo.py       # corre Semgrep
│   ├── hallazgos.py     # parser de la salida de Semgrep + deduplicado (puro)
│   ├── base.py          # capa SQLite (migra sola las columnas nuevas)
│   ├── bandejas.py      # bandeja principal / secundaria
│   ├── ia.py            # elige el motor de IA; motor Claude (claude -p)
│   ├── ia_local.py      # motor local (Ollama)
│   ├── scope_h1.py      # CSV de scope de HackerOne (puro)
│   ├── corrida.py       # Run: clonar + escanear
│   ├── batch.py         # Batch Run
│   ├── reporte.py       # reporte HTML (puro)
│   ├── exportar.py      # export al assistant
│   ├── web.py           # interfaz NiceGUI (solo dibuja)
│   └── …
├── objetivo-vulnerable/ # objetivo de prueba local con bugs plantados
├── ejemplos/            # CSV de scope reales de HackerOne (los usan los tests)
├── tests/               # tests unitarios
├── runa.bat             # lanzador para Windows
├── SPEC.md              # especificación y decisiones de diseño
└── PRUEBAS.md           # guía detallada de pruebas manuales
```

## Requisitos

- Windows (el lanzador y las instrucciones son para Windows; el código Python debería andar en otros
  sistemas con `python -m runa`, pero no está probado)
- Python 3.10 (con el lanzador `py`)
- git (para clonar repos desde la web)
- Opcional, IA local: [Ollama](https://ollama.com) con `ollama pull qwen2.5-coder:7b`
- Opcional, IA con Claude: [Claude Code](https://claude.com/claude-code) logueado con una suscripción

## Instalación (Windows, PowerShell)

```powershell
git clone https://github.com/hackhive174-cloud/runa.git
cd runa
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`runa.bat` usa el `.venv` directo; no hace falta activarlo.

## Uso

```powershell
# 1) Escanear una carpeta (guarda en datos\runa.db y arma reportes\runa-<repo>.html)
.\runa.bat objetivo-vulnerable

# 2) Revisar los hallazgos nuevos con la IA local (Ollama tiene que estar abierto)
.\runa.bat revisar --bandeja todas

# 3) Ver el resultado
.\runa.bat listar
.\runa.bat reporte --ocultar-fp

# O todo desde la web (http://127.0.0.1:8090, Ctrl+C para cerrarla)
.\runa.bat web
```

| Comando | Para qué |
|---|---|
| `runa <carpeta>` | escanear con Semgrep y guardar los hallazgos |
| `runa listar` / `runa marcar <id> --estado E` | ver los hallazgos / triage a mano |
| `runa revisar` | revisión con la IA local (Ollama) |
| `runa contexto` / `runa aplicar <json>` | lo que lee / escribe la skill de Claude |
| `runa reporte` | regenerar el reporte HTML |
| `runa reglas` | estadísticas por regla, silenciar las ruidosas |
| `runa org --programa P --org O` | repos públicos de una organización del scope |
| `runa exportar --programa P` | exportar los `confirmado` |
| `runa borrar` | limpiar hallazgos o cerrar un programa terminado |
| `runa web` | la web local |

Cada comando tiene `--help`.

La web y Ollama escuchan solo en `127.0.0.1`. Semgrep corre con `--metrics=off`. `datos/`, `repos/`
y `reportes/` están fuera de git, porque pueden tener código y secretos de terceros.

## Tests

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```

No necesitan red, ni Ollama, ni navegador (la web se prueba con el usuario simulado de NiceGUI).
Hay dos pruebas opcionales de punta a punta con las herramientas de verdad:

```powershell
$env:RUNA_TEST_SEMGREP=1   # Semgrep real sobre objetivo-vulnerable (baja las reglas)
$env:RUNA_TEST_OLLAMA=1    # revisión real con el modelo local (lenta: ~13 min)
```

## Integración con el assistant

runa puede leer el scope de los programas y exportar hallazgos a una carpeta compañera de bug
bounty: lee `scope/<programa>.scope.json` y escribe cada `confirmado` en
`findings/<programa>/runa-<id>/` (`finding.json` + `codigo.txt`). Solo se exportan los repos que
están en el scope del programa. Por defecto busca una carpeta hermana llamada `bug-bounty-assistant`
al lado de la carpeta del proyecto; `runa exportar --assistant <ruta>` la cambia. Si la carpeta no
existe, los botones relacionados te lo avisan.

## Documentación

- [SPEC.md](SPEC.md) – qué hace runa, decisiones de diseño y detalle de cada módulo.
- [PRUEBAS.md](PRUEBAS.md) – cómo probar cada funcionalidad y resultados medidos.
- [CLAUDE.md](CLAUDE.md) – instrucciones para trabajar en el repo con Claude Code.

## Licencia

[MIT](LICENSE) © 2026 Rodrigo Berón
