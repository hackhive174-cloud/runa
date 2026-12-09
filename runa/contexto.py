"""Contexto de los hallazgos para la revisión IA (Fase 4). Lógica pura, sin red ni API.

Arma un texto en Markdown con cada hallazgo pendiente y MÁS código alrededor que el
fragmento guardado (por defecto 20 líneas arriba y abajo), leído del archivo real.
Ese texto lo lee Claude Code dentro del skill `revisar-hallazgos`: la IA es Claude Code
con la suscripción del usuario, runa no llama a ninguna API.
"""

from pathlib import Path

from runa import scope_h1

# Líneas de código arriba y abajo del bug que se muestran a la IA
LINEAS_ALREDEDOR = 20


def codigo_alrededor(h, alrededor):
    """Lee el archivo real y devuelve (texto, aviso). Las líneas del bug van marcadas con '>>'.

    Si no se puede leer (base vieja sin `carpeta`, archivo movido), se usa el fragmento
    guardado y se avisa para que la IA lo tenga en cuenta.
    """
    carpeta = h.get("carpeta")
    if not carpeta:
        return h.get("fragmento", ""), "sin ruta del repo (re-escaneá para que runa la guarde)"
    ruta = Path(carpeta) / h["archivo"]
    try:
        lineas = ruta.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return h.get("fragmento", ""), f"no pude leer {ruta} (¿se movió o borró el repo?)"

    desde = max(1, h["linea"] - alrededor)
    hasta = min(len(lineas), (h.get("linea_fin") or h["linea"]) + alrededor)
    bug_desde, bug_hasta = h["linea"], h.get("linea_fin") or h["linea"]
    texto = "\n".join(
        f"{'>>' if bug_desde <= n <= bug_hasta else '  '}{n:>5} | {lineas[n - 1]}"
        for n in range(desde, hasta + 1)
    )
    return texto, ""


def _lenguaje(archivo):
    """Etiqueta del bloque de código Markdown según la extensión (solo para que se lea mejor)."""
    extension = Path(archivo).suffix.lower()
    return {".py": "python", ".js": "javascript", ".ts": "typescript", ".java": "java",
            ".php": "php", ".rb": "ruby", ".go": "go", ".jsx": "jsx", ".tsx": "tsx",
            ".cs": "csharp", ".sh": "bash", ".yml": "yaml", ".yaml": "yaml"}.get(extension, "")


def _seccion_alcance(hallazgos, alcance):
    """'Alcance según el scope': la instruction de HackerOne de cada repo (Fase 6c).

    `alcance` = {nombre_repo: [(programa, origen, texto)]} (ver scope_h1.instrucciones_de).
    Va una sola vez arriba, para no repetir textos largos en cada hallazgo.
    """
    repos = sorted({(h.get("origen_repo") or "").split("@")[0] for h in hallazgos})
    lineas = []
    for repo in repos:
        for programa, origen, texto in (alcance or {}).get(repo, []):
            if origen == scope_h1.REPO:
                lineas.append(f"- **{repo}** — programa `{programa}`: **asset propio, en scope** "
                              "(los bugs del código de este repo valen).")
                if texto:
                    lineas.append("  Instruction del repo (sus exclusiones SÍ se aplican):\n  > "
                                  + texto.replace("\n", "\n  > "))
                else:
                    lineas.append("  Sin instruction propia: no tiene exclusiones particulares.")
            elif origen == scope_h1.ORG_EXTRA:
                lineas.append(f"  Fila de la org entera (programa `{programa}`): este repo está listado APARTE, "
                              "así que las exclusiones de la org (ej. 'bugs en el código') **NO** se aplican a él. "
                              "De la org solo vale que suma alcance (ej. problemas de configuración / GitHub "
                              "Actions en .github/workflows también se reportan):\n  > "
                              + texto.replace("\n", "\n  > "))
            else:
                lineas.append(f"- **{repo}** — programa `{programa}`: **NO está listado como repo**; solo lo "
                              "cubre la fila de la org entera, y vale SOLO lo que dice (lo demás, fuera de "
                              "alcance):\n  > " + texto.replace("\n", "\n  > "))
    if not lineas:
        return ""
    return ("\n## Alcance según el scope de HackerOne\n\n"
            "Lo que el programa dice que está (o no) en scope. Un bug REAL fuera de este alcance "
            "es **no-paga** (real, pero no se paga); si no es real, falso-positivo. Decilo en la nota.\n\n" + "\n".join(lineas) + "\n")


def _linea_bandeja(h):
    if not h.get("bandeja"):
        return ""
    motivo = f" ({h['motivo_bandeja']})" if h.get("motivo_bandeja") else ""
    meta = ", ".join(f"{n} {h[c]}" for n, c in (("subcategory", "subcategoria"), ("confidence", "confianza"),
                                                 ("likelihood", "probabilidad"), ("impact", "impacto")) if h.get(c))
    return f"- **bandeja:** {h['bandeja']}{motivo}" + (f" · metadata de la regla: {meta}" if meta else "") + "\n"


def hallazgo_a_markdown(h, alrededor=LINEAS_ALREDEDOR):
    """Un solo hallazgo en Markdown, para el botón "Copiar .md" del detalle (lógica pura).

    Reúne lo mismo que muestra el panel: datos, nota IA y el código alrededor leído del
    archivo real. Si el archivo no se puede leer, usa el fragmento y lo avisa (codigo_alrededor).
    """
    codigo, aviso = codigo_alrededor(h, alrededor)
    otras = [r for r in (h.get("reglas") or "").split(", ") if r and r != h["regla"]]
    ruta_completa = str(Path(h["carpeta"]) / h["archivo"]) if h.get("carpeta") else h["archivo"]
    datos = [
        f"- **id:** `{h['id']}`",
        f"- **archivo:** `{ruta_completa}` (líneas {h['linea']}-{h.get('linea_fin') or h['linea']})",
        f"- **severidad:** {h['severidad']} (Semgrep dijo: {h.get('severidad_semgrep') or h['severidad']})",
        f"- **estado:** {h['estado']}",
    ]
    linea_b = _linea_bandeja(h).rstrip("\n")
    if linea_b:
        datos.append(linea_b)
    datos.append(f"- **regla:** `{h['regla']}`" + (f" (+{len(otras)} reglas más: {', '.join(otras)})" if otras else ""))
    if h.get("origen_repo"):
        datos.append(f"- **repo:** {h['origen_repo']}")
    if h.get("mensaje"):
        datos.append(f"- **mensaje de Semgrep:** {h['mensaje']}")
    if aviso:
        datos.append(f"- **AVISO:** {aviso}")
    bloques = [
        f"# {h['categoria']} en {h['archivo']}:{h['linea']}",
        "\n".join(datos),
        "## Nota IA\n\n" + (h.get("nota_ia") or "(sin nota todavía)"),
        f"## Código\n\n```{_lenguaje(h['archivo'])}\n{codigo}\n```",
    ]
    return "\n\n".join(bloques) + "\n"


def armar(hallazgos, alrededor=LINEAS_ALREDEDOR, alcance=None, fuera_de_bandeja=0, bandeja=None):
    """Devuelve el Markdown con todos los hallazgos, listo para que lo lea la IA.

    `alcance` (opcional): instruction del scope por repo, ver _seccion_alcance.
    `fuera_de_bandeja`: cuántos quedaron afuera por la bandeja (se avisa, nunca "desaparecen").
    """
    aviso_bandeja = ""
    if fuera_de_bandeja:
        aviso_bandeja = (f"\n> Bandeja {bandeja}: {fuera_de_bandeja} hallazgo(s) más quedaron afuera "
                         f"(bandeja secundaria: reglas audit, confianza LOW o reglas silenciadas). "
                         f"Para incluirlos: `--bandeja todas`.\n")
    if not hallazgos:
        return "No hay hallazgos pendientes con esos filtros.\n" + aviso_bandeja

    partes = [f"# runa — {len(hallazgos)} hallazgo(s) para revisar\n" + aviso_bandeja,
              _seccion_alcance(hallazgos, alcance)]
    for i, h in enumerate(hallazgos, start=1):
        codigo, aviso = codigo_alrededor(h, alrededor)
        otras = [r for r in (h.get("reglas") or "").split(", ") if r and r != h["regla"]]
        ruta_completa = str(Path(h["carpeta"]) / h["archivo"]) if h.get("carpeta") else h["archivo"]
        partes.append(f"""
---

## {i}. `{h['id']}` — {h['categoria']} en {h['archivo']}:{h['linea']}

- **id:** `{h['id']}`
- **archivo:** `{ruta_completa}` (líneas {h['linea']}-{h.get('linea_fin') or h['linea']})
- **severidad actual:** {h['severidad']} (Semgrep dijo: {h.get('severidad_semgrep') or h['severidad']})
- **estado:** {h['estado']}
{_linea_bandeja(h)}- **regla:** `{h['regla']}`{f" (+{len(otras)} reglas más: {', '.join(otras)})" if otras else ""}
- **repo:** {h.get('origen_repo', '')}
- **mensaje de Semgrep:** {h.get('mensaje', '')}
{f"- **nota anterior:** {h['nota_ia']}" if h.get('nota_ia') else ""}
{f"- **AVISO:** {aviso}" if aviso else ""}

```{_lenguaje(h['archivo'])}
{codigo}
```
""")
    return "".join(partes)
