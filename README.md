# runa

> 🇪🇸 [Versión en español](README.es.md)

**runa** is a static source code analyzer (SAST) for bug bounty work, written in Python. It scans
a repository with [Semgrep](https://semgrep.dev), stores every finding in SQLite, and then has an
AI review each one to separate real, reportable bugs from false positives — with a local model
(free, offline) or with Claude Code. Everything runs on your machine, with a local web UI.

> ⚠️ **Ethical use only.** runa is a tool for analyzing code **you own** or code you have
> **explicit authorization** to analyze (for example, repositories in scope of a bug bounty
> program). Respect each program's scope, and never test credentials found in code against real
> services without permission. You are solely responsible for how you use this software.

"runa" (Spanish for *rune*): deciphering the symbols in the code to reveal what's hidden. It is the
static sibling of [mirador](https://github.com/hackhive174-cloud/mirador), which works on live HTTP
traffic.

## Features

All of these are available from the CLI (`runa.bat`) and from the web UI
(`http://127.0.0.1:8090`), with **Hallazgos** (findings), **Scope + Run** and **Mis reportes**
(my reports) tabs:

- **Scan** – Semgrep with the `p/default`, `p/secrets` and `p/nodejsscan` packs, deduplicated
  (several rules hitting the same lines become one finding). Examples, docs, tests and fixtures
  are skipped by default (they rarely pay); `--todo` scans everything.
- **Inboxes** – noise is separated *before* the AI: `audit` rules, `LOW` confidence rules and
  rules that are almost always false positives in your own history go to a secondary inbox.
  Rules can also be muted by hand (`runa reglas`).
- **AI review** – each finding is read with ±20 lines of real code and ends up in one state:

  | State | Meaning |
  |---|---|
  | `confirmado` | real **and** reportable |
  | `no-paga` | real, but no program would pay for it (hardening, debug mode, CSRF without impact, out of scope…) |
  | `falso-positivo` | not real |
  | `revisado` | unsure: the note says exactly which file and function to check |

  Two engines, chosen from the ⚙ settings panel and remembered (see [AI engines](#ai-engines)).
- **HackerOne scope** – import a program's scope CSV: runa lists the GitHub repos in it, which ones
  pay and what the program says about each (that text is passed to the AI). Whole organizations
  (`github.com/<org>`) can be expanded into their public repos.
- **Run / Batch Run** – clone (`--depth 1`) and scan one or many repos. Batch Run goes in batches,
  smallest first, with an AI review between batches; the queue is saved in the database and can
  be resumed after a pause or a crash.
- **Manual triage** – change state, severity and note from the CLI or the web. Adjusted severities,
  states and notes survive re-scans.
- **HTML report** – a single self-contained file (no JavaScript, no external resources, every piece
  of scanned code escaped), regenerated from the database at any time.
- **Export** – `confirmado` findings are exported to a companion bug bounty assistant folder, and
  "Generar reporte" (generate report) drafts the write-up with Claude (see
  [Assistant integration](#assistant-integration)).
- **Cleanup** – close a finished program: cloned repos, findings, scope and reports, in one step.

Also included:

- **`objetivo-vulnerable/`** – a tiny project with **intentionally planted** bugs (SQL injection,
  XSS, hardcoded secrets) and a planted false positive, to try runa without touching anyone
  else's code. The "secrets" in it are fake.
- **`ejemplos/`** – real (public) HackerOne scope CSVs used by the tests.
- **`.claude/skills/revisar-hallazgos/`** – the Claude Code skill used by the Claude engine.

## AI engines

| Engine | How | Pros | Cons |
|---|---|---|---|
| **Local** (default) | [Ollama](https://ollama.com) on `127.0.0.1`, `qwen2.5-coder:7b` | free, no usage limit, scanned code **never leaves your PC** | slower (~1.5 min per finding on a laptop without a GPU) and less accurate: **review `confirmado` findings before reporting** |
| **Claude** | Claude Code in headless mode (`claude -p`) running the `revisar-hallazgos` skill, with your **subscription** | better reasoning, can read more of the repo, applies scope exclusions | uses your Claude quota |

To make a small model useful, runa decides in code whatever can be decided in code: whether the
file is an HTTP service, a CLI or a library (imports and routes), where the input comes from
(`request.args`, `req.query`…), and which rule types don't pay. The model is only asked whether the
bug is real, through a JSON schema that is validated before anything is written.

runa **never** uses an Anthropic API key: the Claude engine strips API variables from the
environment and refuses to run unless `claude auth status` reports a subscription login.

## Architecture

```
 repo ──► Semgrep (layer 1: patterns) ──► parser ──► SQLite (datos/runa.db)
                                                          │
                     ┌────────────────────────────────────┤
                     ▼                                    ▼
        AI review (layer 2)                     HTML report (no server)
        local model (Ollama) or Claude Code     + export to bug-bounty-assistant
                     ▲                                    ▲
                     └──────── local web UI (NiceGUI) ────┘   same runa.db
```

| Part | Technology | Role |
|---|---|---|
| Scanner | Semgrep 1.188 | Pattern-based SAST, community rules |
| Storage | SQLite | Findings, programs, scope, muted rules, batch queue |
| AI (local) | Ollama + `qwen2.5-coder:7b` | Real / false positive / unsure, offline |
| AI (Claude) | Claude Code (`claude -p`) | Deep review with the `revisar-hallazgos` skill |
| UI | NiceGUI 3.18 | Local web interface |

The web UI has no logic of its own: it calls the same functions as the CLI, on the same database.

```
runa/
├── runa/
│   ├── __main__.py      # CLI (runa <folder>, listar, marcar, revisar, web, …)
│   ├── escaneo.py       # runs Semgrep
│   ├── hallazgos.py     # Semgrep output parser + deduplication (pure)
│   ├── base.py          # SQLite layer (migrates new columns on its own)
│   ├── bandejas.py      # primary / secondary inbox
│   ├── ia.py            # picks the AI engine; Claude engine (claude -p)
│   ├── ia_local.py      # local engine (Ollama)
│   ├── scope_h1.py      # HackerOne scope CSV (pure)
│   ├── corrida.py       # Run: clone + scan
│   ├── batch.py         # Batch Run
│   ├── reporte.py       # HTML report (pure)
│   ├── exportar.py      # export to the assistant
│   ├── web.py           # NiceGUI UI (drawing only)
│   └── …
├── objetivo-vulnerable/ # local test target with planted bugs
├── ejemplos/            # real HackerOne scope CSVs (used by tests)
├── tests/               # unit tests
├── runa.bat             # Windows launcher
├── SPEC.md              # spec and design decisions (Spanish)
└── PRUEBAS.md           # detailed manual test guide (Spanish)
```

## Requirements

- Windows (the launcher and instructions target Windows; the Python code itself should be portable
  via `python -m runa`, but it is untested elsewhere)
- Python 3.10 (via the `py` launcher)
- git (to clone repos from the web UI)
- Optional, local AI: [Ollama](https://ollama.com) with `ollama pull qwen2.5-coder:7b`
- Optional, Claude AI: [Claude Code](https://claude.com/claude-code) logged in with a subscription

## Installation (Windows, PowerShell)

```powershell
git clone https://github.com/hackhive174-cloud/runa.git
cd runa
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`runa.bat` uses `.venv` directly; there is no need to activate it.

## Running

```powershell
# 1) Scan a folder (stores findings in datos\runa.db and writes reportes\runa-<repo>.html)
.\runa.bat objetivo-vulnerable

# 2) Review the new findings with the local AI (Ollama must be running)
.\runa.bat revisar --bandeja todas

# 3) Look at the results
.\runa.bat listar
.\runa.bat reporte --ocultar-fp

# Or do everything from the web UI (http://127.0.0.1:8090, Ctrl+C to stop)
.\runa.bat web
```

| Command | What it does |
|---|---|
| `runa <folder>` | scan with Semgrep and store the findings |
| `runa listar` / `runa marcar <id> --estado S` | list findings / triage by hand |
| `runa revisar` | review with the local AI (Ollama) |
| `runa contexto` / `runa aplicar <json>` | what the Claude skill reads / writes |
| `runa reporte` | regenerate the HTML report |
| `runa reglas` | per-rule statistics, mute noisy rules |
| `runa org --programa P --org O` | public repos of an organization in scope |
| `runa exportar --programa P` | export `confirmado` findings |
| `runa borrar` | clear findings or close a finished program |
| `runa web` | local web UI |

Every command has `--help`. Command names and output are in Spanish.

The web UI and Ollama listen only on `127.0.0.1`. Semgrep runs with `--metrics=off`. `datos/`,
`repos/` and `reportes/` are git-ignored, because they can contain third-party code and secrets.

## Running the tests

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -t . -v
```

The tests need no network, no Ollama and no browser (the web UI is tested with NiceGUI's simulated
user). Two optional end-to-end tests run the real tools:

```powershell
$env:RUNA_TEST_SEMGREP=1   # real Semgrep scan of objetivo-vulnerable (downloads rules)
$env:RUNA_TEST_OLLAMA=1    # real local model review (slow: ~13 min)
```

## Assistant integration

runa can read program scopes from, and export findings to, a companion bug bounty assistant
folder: it reads `scope/<program>.scope.json` and writes each `confirmado` finding to
`findings/<program>/runa-<id>/` (`finding.json` + `codigo.txt`). Only repos in the program's scope
are exported. By default it looks for a sibling folder named `bug-bounty-assistant` next to the
project folder; `runa exportar --assistant <path>` overrides it. If the folder doesn't exist, the
related buttons simply tell you so.

## License

[MIT](LICENSE) © 2026 Rodrigo Berón
