"""Capa SQLite de runa. Python puro (sqlite3 de la biblioteca estándar).

Tablas:
- `hallazgos`: el esquema del protocolo del SPEC + campos de apoyo.
- `programas` y `scope` (Fase 6b): lo importado de los CSV de scope de HackerOne.
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from runa.config import RUTA_BASE

ESQUEMA = """
CREATE TABLE IF NOT EXISTS hallazgos (
    -- Campos del protocolo (SPEC.md): contrato estable entre capas
    id           TEXT PRIMARY KEY,
    archivo      TEXT NOT NULL,
    linea        INTEGER NOT NULL,
    regla        TEXT NOT NULL,
    severidad    TEXT NOT NULL,   -- info / baja / media / alta / crítica
    categoria    TEXT NOT NULL,
    fragmento    TEXT NOT NULL,
    estado       TEXT NOT NULL DEFAULT 'nuevo',  -- nuevo / revisado / confirmado / no-paga / falso-positivo
    nota_ia      TEXT NOT NULL DEFAULT '',
    origen_repo  TEXT NOT NULL,
    -- Campos de apoyo (no son del protocolo, ayudan al reporte y a la IA)
    linea_fin    INTEGER,
    mensaje      TEXT,            -- explicación de Semgrep de la regla principal
    reglas       TEXT,            -- todas las reglas que dispararon en este bug
    escaneado_en TEXT,            -- fecha/hora del último escaneo que lo vio
    carpeta      TEXT,            -- ruta absoluta de la carpeta escaneada (para leer el código)
    severidad_semgrep  TEXT,      -- la severidad original de Semgrep (nunca se cambia a mano)
    severidad_ajustada INTEGER NOT NULL DEFAULT 0,  -- 1 = la cambió la IA o una persona
    -- Metadata de la regla de Semgrep (bandejas). NULL = la regla no lo dice
    subcategoria TEXT,            -- vuln / audit (si son varias, con coma)
    confianza    TEXT,            -- LOW / MEDIUM / HIGH
    probabilidad TEXT,            -- likelihood
    impacto      TEXT             -- impact
);

-- Reglas silenciadas a mano ("silenciada") o reactivadas ("reactivada": el silenciado
-- automático por ruidosa ya no la toca). Ver runa/bandejas.py y `runa reglas`.
CREATE TABLE IF NOT EXISTS reglas_silenciadas (
    regla   TEXT PRIMARY KEY,     -- check_id de Semgrep
    modo    TEXT NOT NULL,        -- silenciada / reactivada
    cuando  TEXT
);

-- Batch Run (runa/batch.py): cola persistente de repos por tandas. Sobrevive a cerrar la web:
-- lo que no quedó listo / error / salteado se retoma desde donde quedó.
CREATE TABLE IF NOT EXISTS cola (
    clave         TEXT PRIMARY KEY,  -- owner/repo
    owner         TEXT NOT NULL,
    repo          TEXT NOT NULL,
    programa      TEXT NOT NULL DEFAULT '',
    orden         INTEGER NOT NULL DEFAULT 0,   -- en qué orden se tildó / agregó
    tamano_kb     INTEGER,           -- "size" de la API de GitHub; NULL = todavía no se sabe
    tanda         INTEGER,           -- 1, 2, ...; NULL = todavía no se armaron las tandas
    estado        TEXT NOT NULL DEFAULT 'pendiente',
    motivo        TEXT NOT NULL DEFAULT '',
    agregado_en   TEXT,
    empezado_en   TEXT,
    escaneado_en  TEXT,              -- Semgrep terminó: al retomar no se vuelve a escanear
    terminado_en  TEXT,
    actualizado_en TEXT
);

-- Fase 6b: programas de bug bounty y su scope (de los CSV de HackerOne)
CREATE TABLE IF NOT EXISTS programas (
    nombre       TEXT PRIMARY KEY,   -- ej: vercel (sale del nombre del CSV, editable)
    archivo      TEXT,               -- nombre del CSV importado
    importado_en TEXT
);
CREATE TABLE IF NOT EXISTS scope (
    programa     TEXT NOT NULL REFERENCES programas(nombre) ON DELETE CASCADE,
    identifier   TEXT NOT NULL,      -- tal cual el CSV (URL del repo, dominio, ...)
    asset_type   TEXT NOT NULL,      -- SOURCE_CODE, URL, WILDCARD, OTHER...
    tipo         TEXT NOT NULL,      -- repo / org / no-runa / sin-formato (ver scope_h1)
    owner        TEXT NOT NULL DEFAULT '',
    repo         TEXT NOT NULL DEFAULT '',
    paga         INTEGER NOT NULL,   -- 1 = eligible_for_bounty y eligible_for_submission
    instruction  TEXT NOT NULL DEFAULT '',
    max_severity TEXT NOT NULL DEFAULT '',
    url_origen   TEXT NOT NULL DEFAULT '',  -- de dónde salió la URL: identifier / instruction / org
    PRIMARY KEY (programa, identifier)
);
"""

# Columnas agregadas después de la Fase 1. Una base vieja no las tiene:
# conectar() las suma solas (ALTER TABLE), sin perder nada de lo que ya está.
COLUMNAS_AGREGADAS = {
    "carpeta": "TEXT",
    "severidad_semgrep": "TEXT",
    "severidad_ajustada": "INTEGER NOT NULL DEFAULT 0",
    "subcategoria": "TEXT",       # bandejas: metadata de la regla (NULL en bases viejas)
    "confianza": "TEXT",
    "probabilidad": "TEXT",
    "impacto": "TEXT",
}

# Metadata de la regla que trae el parser (puede faltar: queda NULL)
CAMPOS_METADATA = ["subcategoria", "confianza", "probabilidad", "impacto"]

# Severidades válidas (de menor a mayor). Igual que hallazgos.SEVERIDADES;
# está repetida acá para que base.py no dependa del parser.
SEVERIDADES = ["info", "baja", "media", "alta", "crítica"]

# Estados posibles de un hallazgo (protocolo del SPEC). "nuevo" es el inicial.
# - confirmado: real Y reportable (lo único que exporta `runa exportar`)
# - no-paga:    real, pero ningún programa lo paga (fuera de alcance, clase de bug excluida)
# - falso-positivo: no es real
ESTADOS = ["nuevo", "revisado", "confirmado", "no-paga", "falso-positivo"]


class ErrorMarcar(Exception):
    """El id no existe, es ambiguo, o el estado/severidad no es válido."""


# Campos que se actualizan al re-escanear. estado, nota_ia y severidad_ajustada NO están:
# lo que marcaste a mano o escribió la IA no se pisa. `severidad` es especial (ver guardar).
CAMPOS_DEL_ESCANEO = ["archivo", "linea", "regla", "categoria", "fragmento",
                      "origen_repo", "linea_fin", "mensaje", "reglas", "escaneado_en",
                      "carpeta", "severidad_semgrep", "subcategoria", "confianza",
                      "probabilidad", "impacto"]


def conectar(ruta=None):
    """Abre (y crea si hace falta) la base. Devuelve filas como dict-like."""
    ruta = Path(ruta or RUTA_BASE)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(ruta)
    conexion.row_factory = sqlite3.Row
    conexion.executescript(ESQUEMA)
    _migrar(conexion)
    return conexion


def _migrar(conexion):
    """Suma las columnas nuevas a una base creada con una versión anterior de runa."""
    existentes = {fila["name"] for fila in conexion.execute("PRAGMA table_info(hallazgos)")}
    for columna, tipo in COLUMNAS_AGREGADAS.items():
        if columna not in existentes:
            conexion.execute(f"ALTER TABLE hallazgos ADD COLUMN {columna} {tipo}")
    # Bases viejas: la severidad que tienen es la de Semgrep
    conexion.execute("UPDATE hallazgos SET severidad_semgrep = severidad WHERE severidad_semgrep IS NULL")
    # Scope importado antes de leer URLs en instruction: todas salían del identifier
    if "url_origen" not in {fila["name"] for fila in conexion.execute("PRAGMA table_info(scope)")}:
        conexion.execute("ALTER TABLE scope ADD COLUMN url_origen TEXT NOT NULL DEFAULT ''")
        conexion.execute("UPDATE scope SET url_origen = 'identifier' WHERE tipo IN ('repo', 'org')")
        conexion.execute("UPDATE scope SET url_origen = 'org' WHERE tipo = 'repo-de-org'")
    conexion.commit()


def guardar(conexion, hallazgos):
    """Inserta los hallazgos; si el id ya existe, actualiza todo menos estado y nota_ia.

    La severidad: si la ajustó la IA o una persona (severidad_ajustada = 1) se respeta;
    si no, se actualiza con la de Semgrep. La de Semgrep queda siempre en severidad_semgrep.

    Devuelve (nuevos, actualizados).
    """
    ahora = datetime.now().isoformat(timespec="seconds")
    nuevos = actualizados = 0
    for h in hallazgos:
        fila = dict(h, escaneado_en=ahora, severidad_semgrep=h["severidad"],
                    carpeta=h.get("carpeta"))
        for campo in CAMPOS_METADATA:
            fila.setdefault(campo, None)
        existe = conexion.execute("SELECT 1 FROM hallazgos WHERE id = ?", (fila["id"],)).fetchone()
        if existe:
            asignaciones = ", ".join(f"{c} = :{c}" for c in CAMPOS_DEL_ESCANEO)
            conexion.execute(
                f"UPDATE hallazgos SET {asignaciones}, "
                f"severidad = CASE WHEN severidad_ajustada = 1 THEN severidad ELSE :severidad END "
                f"WHERE id = :id", fila)
            actualizados += 1
        else:
            columnas = ["id", "estado", "nota_ia", "severidad"] + CAMPOS_DEL_ESCANEO
            conexion.execute(
                f"INSERT INTO hallazgos ({', '.join(columnas)}) "
                f"VALUES ({', '.join(':' + c for c in columnas)})",
                fila,
            )
            nuevos += 1
    conexion.commit()
    return nuevos, actualizados


# ---------------------------------------------------------------- programas y scope (Fase 6b)

def guardar_programa(conexion, programa, filas, archivo=""):
    """Guarda (o reemplaza) un programa con su scope. `filas` = scope_h1.leer_csv(...).

    Re-importar el mismo programa reemplaza su scope entero (el CSV nuevo manda).
    Si un identifier viene repetido en el CSV, queda el último.
    """
    ahora = datetime.now().isoformat(timespec="seconds")
    conexion.execute("DELETE FROM scope WHERE programa = ?", (programa,))
    conexion.execute(
        "INSERT INTO programas (nombre, archivo, importado_en) VALUES (?, ?, ?) "
        "ON CONFLICT(nombre) DO UPDATE SET archivo = excluded.archivo, importado_en = excluded.importado_en",
        (programa, archivo, ahora))
    for f in filas:
        conexion.execute(
            "INSERT OR REPLACE INTO scope (programa, identifier, asset_type, tipo, owner, repo, paga, "
            "instruction, max_severity, url_origen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (programa, f["identifier"], f["asset_type"], f["tipo"], f["owner"], f["repo"],
             1 if f["paga"] else 0, f["instruction"], f["max_severity"], f.get("url_origen", "")))
    conexion.commit()


def borrar_programa(conexion, programa, ids_hallazgos=()):
    """Saca un programa, su scope y (si se pasan) esos hallazgos, en UNA transacción:
    si algo falla, no se borra nada. Devuelve cuántos hallazgos borró.

    Qué hallazgos son del programa lo decide limpieza.plan_programa (Cerrar programa).
    """
    with conexion:
        borrados = _borrar_ids(conexion, ids_hallazgos)
        conexion.execute("DELETE FROM scope WHERE programa = ?", (programa,))
        conexion.execute("DELETE FROM programas WHERE nombre = ?", (programa,))
    return borrados


def agregar_repos_de_org(conexion, programa, org, repos):
    """Guarda en el scope de `programa` los repos elegidos al expandir la org `org`
    (tipo repo-de-org: heredan "paga" y max_severity de la fila de la org).

    Los que ya están en el scope de ese programa (listados aparte o agregados antes) se saltean.
    Devuelve cuántos agregó.
    """
    from runa import scope_h1   # import acá: base no depende de scope_h1 para lo demás
    filas = listar_scope(conexion, programa)
    org_fila = next((f for f in filas if f["tipo"] == scope_h1.ORG and f["owner"] == org.lower()), None)
    if org_fila is None:
        raise ValueError(f"La org '{org}' no está en el scope de {programa}.")
    ya = {(f["owner"], f["repo"]) for f in filas if f["tipo"] in scope_h1.CLONABLES}
    agregados = 0
    with conexion:
        for repo in repos:
            f = scope_h1.fila_de_org(org_fila, repo)
            if (f["owner"], f["repo"]) in ya:
                continue
            conexion.execute(
                "INSERT OR IGNORE INTO scope (programa, identifier, asset_type, tipo, owner, repo, paga, "
                "instruction, max_severity, url_origen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (programa, f["identifier"], f["asset_type"], f["tipo"], f["owner"], f["repo"],
                 1 if f["paga"] else 0, f["instruction"], f["max_severity"], f["url_origen"]))
            ya.add((f["owner"], f["repo"]))
            agregados += 1
    return agregados


def listar_programas(conexion):
    return [dict(f) for f in conexion.execute("SELECT * FROM programas ORDER BY nombre")]


def listar_scope(conexion, programa=None):
    """Filas de scope (como dicts, con paga como bool), de uno o de todos los programas."""
    if programa:
        filas = conexion.execute("SELECT * FROM scope WHERE programa = ? ORDER BY tipo, identifier", (programa,))
    else:
        filas = conexion.execute("SELECT * FROM scope ORDER BY programa, tipo, identifier")
    return [dict(f, paga=bool(f["paga"])) for f in filas]


def scopes_por_programa(conexion):
    """{programa: [filas]}: lo que espera scope_h1.unir_repos."""
    resultado = {p["nombre"]: [] for p in listar_programas(conexion)}
    for f in listar_scope(conexion):
        resultado.setdefault(f["programa"], []).append(f)
    return resultado


def listar(conexion, origen_repo=None, estados=None, severidades=None):
    """Devuelve los hallazgos (como dicts), de más grave a menos grave.

    Filtros opcionales (si vienen vacíos, no filtran):
      origen_repo  nombre del repo (se compara sin el @commit)
      estados      lista, ej ["confirmado", "nuevo"]
      severidades  lista, ej ["alta", "crítica"]
    """
    condiciones, parametros = [], []
    if origen_repo:
        nombre = origen_repo.split("@")[0]
        condiciones.append("(origen_repo = ? OR origen_repo LIKE ?)")
        parametros += [nombre, nombre + "@%"]
    if estados:
        condiciones.append(f"estado IN ({', '.join('?' * len(estados))})")
        parametros += list(estados)
    if severidades:
        condiciones.append(f"severidad IN ({', '.join('?' * len(severidades))})")
        parametros += list(severidades)

    donde = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
    orden = ("CASE severidad WHEN 'crítica' THEN 0 WHEN 'alta' THEN 1 WHEN 'media' THEN 2 "
             "WHEN 'baja' THEN 3 ELSE 4 END, archivo, linea")
    filas = conexion.execute(f"SELECT * FROM hallazgos {donde} ORDER BY {orden}", parametros)
    return [dict(f) for f in filas]


def borrar_hallazgos(conexion, ids):
    """Borra esos hallazgos de la base (limpiar el historial al terminar de analizar).

    No toca los programas/scope, los reportes HTML ni lo exportado al assistant.
    Devuelve cuántos borró. No se puede deshacer.
    """
    with conexion:
        return _borrar_ids(conexion, ids)


def _borrar_ids(conexion, ids):
    """DELETE de esos ids, SIN commit (lo hace quien llama, dentro de su transacción)."""
    ids = list(dict.fromkeys(ids))
    borrados = 0
    for i in range(0, len(ids), 500):              # de a tandas: SQLite limita los parámetros
        tanda = ids[i:i + 500]
        cursor = conexion.execute(f"DELETE FROM hallazgos WHERE id IN ({', '.join('?' * len(tanda))})", tanda)
        borrados += cursor.rowcount
    return borrados


def buscar_id(conexion, id_o_prefijo):
    """Encuentra el id completo a partir del id o de su comienzo (ej: '2535' -> '2535744e5026').

    Así no hace falta copiar los 12 caracteres. Si el comienzo coincide con más de
    un hallazgo, o con ninguno, es un error (no adivinamos).
    """
    texto = (id_o_prefijo or "").strip().lower()
    if len(texto) < 4:
        raise ErrorMarcar(f"id '{id_o_prefijo}' muy corto: usá al menos 4 caracteres.")
    filas = conexion.execute("SELECT id FROM hallazgos WHERE id LIKE ?", (texto + "%",)).fetchall()
    if not filas:
        raise ErrorMarcar(f"No hay ningún hallazgo con id '{id_o_prefijo}'. Mirá los ids con: runa listar")
    if len(filas) > 1:
        candidatos = ", ".join(f["id"] for f in filas)
        raise ErrorMarcar(f"El id '{id_o_prefijo}' es ambiguo ({candidatos}). Escribí más caracteres.")
    return filas[0]["id"]


def marcar(conexion, id_o_prefijo, estado=None, nota=None, severidad=None):
    """Cambia estado, nota_ia y/o severidad de UN hallazgo. Devuelve (id completo, fila anterior).

    Lo que no se pasa (None) no se toca. Todo sobrevive a los re-escaneos:
    guardar() nunca toca estado ni nota_ia, y respeta la severidad ajustada.
    """
    if estado is None and nota is None and severidad is None:
        raise ErrorMarcar("No hay nada que cambiar: pasá --estado, --nota y/o --severidad.")
    if estado is not None and estado not in ESTADOS:
        raise ErrorMarcar(f"Estado '{estado}' no válido. Opciones: {', '.join(ESTADOS)}")
    if severidad is not None and severidad not in SEVERIDADES:
        raise ErrorMarcar(f"Severidad '{severidad}' no válida. Opciones: {', '.join(SEVERIDADES)}")

    id_completo = buscar_id(conexion, id_o_prefijo)
    anterior = dict(conexion.execute("SELECT * FROM hallazgos WHERE id = ?", (id_completo,)).fetchone())
    if estado is not None:
        conexion.execute("UPDATE hallazgos SET estado = ? WHERE id = ?", (estado, id_completo))
    if nota is not None:
        conexion.execute("UPDATE hallazgos SET nota_ia = ? WHERE id = ?", (nota.strip(), id_completo))
    if severidad is not None:
        conexion.execute("UPDATE hallazgos SET severidad = ?, severidad_ajustada = 1 WHERE id = ?",
                         (severidad, id_completo))
    conexion.commit()
    return id_completo, anterior
