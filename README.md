# runa

**Análisis estático de código (SAST) para bug bounty, con revisión por IA.**

runa escanea el código fuente de un repositorio con [Semgrep](https://semgrep.dev), guarda los
hallazgos en una base SQLite y después los revisa con IA para separar los bugs reales de los
falsos positivos. Todo corre en tu máquina, con una web local para manejarlo.

> "runa": descifrar los símbolos del código para revelar lo oculto.

Es parte de **hackhive**. Su hermana, *mirador*, hace la parte dinámica (tráfico HTTP); runa es la
estática: lee los archivos del repo, caja blanca.

---

## Cómo funciona

```
 repo ──► Semgrep (capa 1: patrones) ──► SQLite (datos/runa.db) ──► reporte HTML
                                              │
                                              ▼
                         IA (capa 2): ¿es real?, ¿lo paga un programa?
                         · modelo local con Ollama (por defecto, sin costo)
                         · o Claude Code con tu suscripción
```

1. **Capa 1 — Semgrep:** pasada ancha y rápida con los packs `p/default`, `p/secrets` y
   `p/nodejsscan`. Saltea ejemplos, docs y tests, que casi nunca pagan.
2. **Bandejas:** separa el ruido antes de la IA. Las reglas de auditoría, las de confianza baja y
   las que en tu historial dan casi siempre falso positivo van a una bandeja secundaria.
3. **Capa 2 — IA:** lee cada hallazgo con el código alrededor y lo deja en un estado:

   | Estado | Significa |
   |---|---|
   | `confirmado` | real **y** reportable |
   | `no-paga` | real, pero un programa no lo pagaría (hardening, debug, CSRF sin impacto, fuera de scope…) |
   | `falso-positivo` | no es real |
   | `revisado` | dudoso: la nota dice qué archivo y función falta mirar |

4. **Salida:** reporte HTML de un solo archivo (sin JS, con todo el código escapado) y export de
   los `confirmado` para armar el reporte del bug bounty.

## Funcionalidades

- **Scope de HackerOne:** importás el CSV de scope de un programa y runa muestra qué repos pagan,
  cuáles no y qué dice el programa sobre cada uno. También lista los repos públicos de una
  organización entera de GitHub.
- **Run y Batch Run:** clonar (`--depth 1`) y escanear uno o muchos repos, por tandas, de chico a
  grande, con revisión IA entre tanda y tanda. La cola se guarda y se puede retomar.
- **Triage a mano** desde la consola o la web: marcar estado, severidad y nota.
- **Web local** (NiceGUI) en `http://127.0.0.1:8090`, con modo oscuro y un panel de configuración
  para elegir el motor de la IA.

## Requisitos

- **Windows** (runa se usa con `runa.bat`; el código es Python y debería andar en otros sistemas
  corriendo `python -m runa`, pero no está probado).
- **Python 3.10**
- **git** (para clonar repos desde la web)
- **Opcional — IA local:** [Ollama](https://ollama.com) con un modelo de código:
  ```powershell
  ollama pull qwen2.5-coder:7b
  ```
- **Opcional — IA con Claude:** [Claude Code](https://claude.com/claude-code) con una suscripción
  (runa **nunca** usa una clave de API).

## Instalación

```powershell
git clone https://github.com/hackhive174-cloud/runa.git
cd runa
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Uso rápido

```powershell
# 1. Escanear una carpeta (guarda en datos\runa.db y arma reportes\runa-<repo>.html)
.\runa.bat objetivo-vulnerable

# 2. Revisar los hallazgos nuevos con la IA local (Ollama tiene que estar abierto)
.\runa.bat revisar --bandeja todas

# 3. Ver el resultado
.\runa.bat listar
.\runa.bat reporte --ocultar-fp

# O todo desde la web
.\runa.bat web
```

`objetivo-vulnerable/` es un mini proyecto con bugs **plantados a propósito** (SQLi, XSS, secretos
hardcodeados) para probar runa sin tocar repos reales. Los "secretos" que tiene son falsos.

### Comandos

| Comando | Para qué |
|---|---|
| `runa <carpeta>` | escanear con Semgrep y guardar los hallazgos |
| `runa listar` / `runa marcar <id> --estado E` | ver los hallazgos y marcarlos a mano |
| `runa revisar` | revisión con la IA local (Ollama) |
| `runa contexto` / `runa aplicar <json>` | lo que lee y lo que escribe la IA de Claude |
| `runa reporte` | regenerar el reporte HTML |
| `runa reglas` | estadísticas por regla, silenciar las ruidosas |
| `runa org --programa P --org O` | repos públicos de una organización del scope |
| `runa exportar --programa P` | exportar los `confirmado` para el reporte |
| `runa borrar` | limpiar hallazgos o cerrar un programa terminado |
| `runa web` | la web local |

Cada comando tiene `--help`.

## IA: local o Claude

Se elige en la **tuerca ⚙ de la web** y se recuerda entre usos.

- **Modelo local (por defecto):** Ollama en `127.0.0.1`. No tiene costo ni límite de uso, y el
  código escaneado **no sale de tu PC**. Es más lento (~1,5 min por hallazgo en una laptop sin GPU)
  y menos fino que Claude: **mirá los `confirmado` antes de reportarlos.** Para que un modelo chico
  rinda, runa decide con código lo que se puede decidir con código (si el archivo es un servidor,
  de dónde viene el input, qué reglas no pagan) y al modelo solo le pregunta si el bug es real.
- **Claude:** corre la skill `revisar-hallazgos` con Claude Code y tu suscripción. Razona mejor,
  puede leer más archivos del repo y aplica las exclusiones del scope, pero gasta tu cuota.

## Seguridad y privacidad

- La web escucha **solo en `127.0.0.1`**; Ollama, también.
- Semgrep corre con `--metrics=off` (sin telemetría).
- `datos/`, `repos/` y `reportes/` **no van a git**: pueden tener código y secretos de terceros.
- El reporte HTML y la web **nunca ejecutan** el código escaneado: todo se escapa.

## Uso responsable

runa es para **bug bounty, auditorías autorizadas y tus propios proyectos**. Escaneá solo código
que tengas permiso de analizar, respetá el scope de cada programa y no pruebes credenciales
encontradas contra servicios reales sin autorización.

## Documentación

- [SPEC.md](SPEC.md) — qué hace runa, decisiones de diseño y detalle de cada módulo.
- [PRUEBAS.md](PRUEBAS.md) — cómo probar cada funcionalidad y resultados medidos.
- [CLAUDE.md](CLAUDE.md) — instrucciones para trabajar en el repo con Claude Code.

## Tests

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```

Sin red ni Ollama. Hay dos pruebas opcionales de punta a punta: `$env:RUNA_TEST_SEMGREP=1`
(Semgrep de verdad, usa red) y `$env:RUNA_TEST_OLLAMA=1` (el modelo local de verdad, tarda).
