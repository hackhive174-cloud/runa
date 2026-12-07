"""Convertir la salida JSON de Semgrep en hallazgos con el esquema del protocolo.

Lógica pura (sin base, sin subprocess): fácil de testear.

Protocolo (SPEC.md): id, archivo, linea, regla, severidad, categoria, fragmento,
estado, nota_ia, origen_repo. Además guardamos campos de apoyo: linea_fin,
mensaje y reglas (todas las reglas del grupo).

Pasos:
  1. Cada resultado de Semgrep se vuelve un "disparo" (una regla en un rango de líneas).
  2. Los disparos del MISMO archivo cuyos rangos se pisan se agrupan: es el mismo bug
     visto por varias reglas (ej: la SQLi de app.py dispara 5 reglas).
  3. Cada grupo es UN hallazgo.
"""

import hashlib
import re
from collections import Counter
from pathlib import Path, PurePath

from runa import bandejas
from runa.config import LINEAS_CONTEXTO, MAX_LINEAS_PARA_AGRUPAR

# Orden de severidades del protocolo (de menor a mayor)
SEVERIDADES = ["info", "baja", "media", "alta", "crítica"]

# Severidad de Semgrep -> severidad del protocolo.
# "crítica" no la pone Semgrep: queda para el ajuste de la revisión IA (Fase 4).
SEVERIDAD_SEMGREP = {"ERROR": "alta", "WARNING": "media", "INFO": "baja"}

# Palabras en el nombre de la regla -> categoría. Se mira PRIMERO porque la
# metadata de algunas reglas viene mal (ej: tainted-sql-string dice "Mass Assignment").
# El orden importa: se usa la primera que aparezca.
PALABRAS_CATEGORIA = [
    ("nosql", "inyección NoSQL"),
    ("sql", "inyección SQL"),
    ("xss", "XSS"),
    ("html", "XSS"),
    ("path-traversal", "path traversal"),
    ("path_traversal", "path traversal"),
    ("ssrf", "SSRF"),
    ("ssti", "SSTI"),
    ("template-injection", "SSTI"),
    ("command", "inyección de comandos"),
    ("subprocess", "inyección de comandos"),
    ("deserializ", "deserialización insegura"),
    ("pickle", "deserialización insegura"),
    ("xxe", "XXE"),
    ("open-redirect", "open redirect"),
    ("open_redirect", "open redirect"),
    ("csrf", "CSRF"),
    ("csurf", "CSRF"),
    ("secret", "secretos hardcodeados"),
    ("password", "secretos hardcodeados"),
    ("api-key", "secretos hardcodeados"),
    ("aws-access", "secretos hardcodeados"),
    ("token", "secretos hardcodeados"),
    ("debug", "código de depuración activo"),
]

# Número de CWE -> categoría (segunda opción, si el nombre de la regla no dice nada)
CWE_CATEGORIA = {
    89: "inyección SQL", 943: "inyección NoSQL", 79: "XSS", 22: "path traversal",
    78: "inyección de comandos", 77: "inyección de comandos", 918: "SSRF",
    1336: "SSTI", 94: "inyección de código", 95: "inyección de código",
    502: "deserialización insegura", 611: "XXE", 601: "open redirect", 352: "CSRF",
    798: "secretos hardcodeados", 259: "secretos hardcodeados",
    489: "código de depuración activo", 327: "criptografía débil", 328: "criptografía débil",
}


# ---------------------------------------------------------------- 1. disparos

def _ruta_relativa(ruta):
    """'.\\src\\app.py' o './src/app.py' -> 'src/app.py' (siempre con /)."""
    partes = [p for p in PurePath(ruta.replace("\\", "/")).parts if p not in (".", "")]
    return "/".join(partes)


def _numeros_cwe(cwe):
    """La metadata cwe viene como texto o lista ('CWE-89: ...', 'cwe-89'). Devuelve [89]."""
    textos = cwe if isinstance(cwe, list) else [cwe or ""]
    return [int(n) for t in textos for n in re.findall(r"cwe-(\d+)", str(t), re.IGNORECASE)]


def categoria_de(regla, metadata):
    """Decide la categoría de UN disparo: nombre de regla > CWE > clase de Semgrep > 'otro'."""
    nombre = regla.lower()
    for palabra, categoria in PALABRAS_CATEGORIA:
        if palabra in nombre:
            return categoria
    for numero in _numeros_cwe(metadata.get("cwe")):
        if numero in CWE_CATEGORIA:
            return CWE_CATEGORIA[numero]
    clases = metadata.get("vulnerability_class") or []
    if clases and clases[0] != "Other":
        return clases[0]
    return "otro"


def disparos_de(salida_semgrep):
    """Pasa cada resultado crudo de Semgrep a un dict simple (un 'disparo')."""
    disparos = []
    for r in salida_semgrep.get("results", []):
        extra = r.get("extra", {})
        metadata = extra.get("metadata", {})
        disparos.append({
            "archivo": _ruta_relativa(r["path"]),
            "inicio": r["start"]["line"],
            "fin": r["end"]["line"],
            "regla": r["check_id"],
            "severidad": SEVERIDAD_SEMGREP.get(extra.get("severity", ""), "info"),
            "categoria": categoria_de(r["check_id"], metadata),
            "mensaje": (extra.get("message") or "").strip(),
            **metadata_de(metadata),
        })
    return disparos


def _texto(valor):
    """La metadata viene como texto o lista (subcategory: ["vuln"]). None si no está."""
    if isinstance(valor, list):
        valor = ",".join(str(v) for v in valor if v)
    valor = str(valor).strip() if valor is not None else ""
    return valor or None


def metadata_de(metadata):
    """subcategory / confidence / likelihood / impact de Semgrep -> campos de runa (None si faltan)."""
    sub = _texto(metadata.get("subcategory"))
    return {
        "subcategoria": sub.lower() if sub else None,
        "confianza": (_texto(metadata.get("confidence")) or "").upper() or None,
        "probabilidad": (_texto(metadata.get("likelihood")) or "").upper() or None,
        "impacto": (_texto(metadata.get("impact")) or "").upper() or None,
    }


# ---------------------------------------------------------------- 2. agrupar

def agrupar(disparos):
    """Agrupa disparos del mismo archivo cuyos rangos de líneas se pisan.

    Ej: [16-19] y [19-19] en app.py -> un grupo. Un rango de más de
    MAX_LINEAS_PARA_AGRUPAR líneas queda solo (si no, se "comería" bugs distintos).
    """
    grupos = []
    por_archivo = {}
    for d in disparos:
        por_archivo.setdefault(d["archivo"], []).append(d)

    for archivo in sorted(por_archivo):
        actual, fin_actual = None, None
        for d in sorted(por_archivo[archivo], key=lambda d: (d["inicio"], d["fin"])):
            es_grande = d["fin"] - d["inicio"] + 1 > MAX_LINEAS_PARA_AGRUPAR
            if actual is not None and not es_grande and d["inicio"] <= fin_actual:
                actual.append(d)                      # se pisa con el grupo: mismo bug
                fin_actual = max(fin_actual, d["fin"])
            else:
                actual, fin_actual = [d], d["fin"]    # arranca un grupo nuevo
                grupos.append(actual)
            if es_grande:
                actual, fin_actual = None, None       # nadie se suma a un rango gigante
    return grupos


# ---------------------------------------------------------------- 3. hallazgo

def _fragmento(carpeta, archivo, inicio, fin):
    """Lee las líneas del bug (+ contexto) del archivo real, con número de línea.

    Semgrep sin login devuelve 'requires login' en vez del código: por eso lo leemos acá.
    """
    try:
        texto = (Path(carpeta) / archivo).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lineas = texto.splitlines()
    desde = max(1, inicio - LINEAS_CONTEXTO)
    hasta = min(len(lineas), fin + LINEAS_CONTEXTO)
    return "\n".join(f"{n:>4} | {lineas[n - 1]}" for n in range(desde, hasta + 1))


def id_de(nombre_repo, archivo, linea, categoria):
    """Id estable: el mismo bug en el mismo repo da el mismo id en cada escaneo.

    Así re-escanear no duplica ni pisa lo que ya marcaste (estado, nota_ia).
    """
    clave = f"{nombre_repo}|{archivo}|{linea}|{categoria}"
    return hashlib.sha1(clave.encode("utf-8")).hexdigest()[:12]


def hallazgo_de_grupo(grupo, carpeta, origen_repo):
    """Arma UN hallazgo del protocolo a partir de un grupo de disparos."""
    # El disparo "principal" es el de rango más angosto (el más preciso);
    # si empatan, el más severo. De ahí salen la línea y la regla.
    principal = min(grupo, key=lambda d: (d["fin"] - d["inicio"],
                                          -SEVERIDADES.index(d["severidad"]),
                                          d["inicio"]))
    # Severidad del grupo: la más alta de sus disparos
    severidad = max((d["severidad"] for d in grupo), key=SEVERIDADES.index)
    # Categoría: la que más se repite (empate: gana la del principal)
    conteo = Counter(d["categoria"] for d in grupo)
    categoria = max(conteo, key=lambda c: (conteo[c], c == principal["categoria"]))

    inicio = min(d["inicio"] for d in grupo)
    fin = max(d["fin"] for d in grupo)
    reglas = sorted({d["regla"] for d in grupo})
    # Metadata para la bandeja: la de la regla más confiable del grupo (no esconder un bug
    # que vio una regla `vuln` porque otra regla del mismo grupo es `audit`)
    confiable = bandejas.mas_confiable(grupo)
    nombre_repo = origen_repo.split("@")[0]   # sin el commit: el id no cambia entre commits

    return {
        "id": id_de(nombre_repo, principal["archivo"], principal["inicio"], categoria),
        "archivo": principal["archivo"],
        "linea": principal["inicio"],
        "linea_fin": fin,
        "regla": principal["regla"],
        "severidad": severidad,
        "categoria": categoria,
        "fragmento": _fragmento(carpeta, principal["archivo"], inicio, fin),
        "estado": "nuevo",
        "nota_ia": "",
        "origen_repo": origen_repo,
        "mensaje": principal["mensaje"],
        "reglas": ", ".join(reglas),
        "carpeta": str(Path(carpeta).resolve()),   # para que la IA pueda leer el archivo entero
        **{c: confiable.get(c) for c in ("subcategoria", "confianza", "probabilidad", "impacto")},
    }


def hallazgos_de(salida_semgrep, carpeta, origen_repo):
    """Todo junto: salida cruda de Semgrep -> lista de hallazgos deduplicados."""
    grupos = agrupar(disparos_de(salida_semgrep))
    return [hallazgo_de_grupo(g, carpeta, origen_repo) for g in grupos]
