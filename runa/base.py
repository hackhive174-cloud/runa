"""Capa SQLite de runa. Python puro (sqlite3 de la biblioteca estándar).

Una sola tabla, `hallazgos`, con el esquema del protocolo del SPEC + campos de apoyo.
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
    estado       TEXT NOT NULL DEFAULT 'nuevo',  -- nuevo / revisado / confirmado / falso-positivo
    nota_ia      TEXT NOT NULL DEFAULT '',
    origen_repo  TEXT NOT NULL,
    -- Campos de apoyo (no son del protocolo, ayudan al reporte y a la IA)
    linea_fin    INTEGER,
    mensaje      TEXT,            -- explicación de Semgrep de la regla principal
    reglas       TEXT,            -- todas las reglas que dispararon en este bug
    escaneado_en TEXT             -- fecha/hora del último escaneo que lo vio
);
"""

# Campos que se actualizan al re-escanear. estado y nota_ia NO están:
# lo que marcaste a mano o escribió la IA no se pisa.
CAMPOS_DEL_ESCANEO = ["archivo", "linea", "regla", "severidad", "categoria", "fragmento",
                      "origen_repo", "linea_fin", "mensaje", "reglas", "escaneado_en"]


def conectar(ruta=None):
    """Abre (y crea si hace falta) la base. Devuelve filas como dict-like."""
    ruta = Path(ruta or RUTA_BASE)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    conexion = sqlite3.connect(ruta)
    conexion.row_factory = sqlite3.Row
    conexion.executescript(ESQUEMA)
    return conexion


def guardar(conexion, hallazgos):
    """Inserta los hallazgos; si el id ya existe, actualiza todo menos estado y nota_ia.

    Devuelve (nuevos, actualizados).
    """
    ahora = datetime.now().isoformat(timespec="seconds")
    nuevos = actualizados = 0
    for h in hallazgos:
        fila = dict(h, escaneado_en=ahora)
        existe = conexion.execute("SELECT 1 FROM hallazgos WHERE id = ?", (fila["id"],)).fetchone()
        if existe:
            asignaciones = ", ".join(f"{c} = :{c}" for c in CAMPOS_DEL_ESCANEO)
            conexion.execute(f"UPDATE hallazgos SET {asignaciones} WHERE id = :id", fila)
            actualizados += 1
        else:
            columnas = ["id", "estado", "nota_ia"] + CAMPOS_DEL_ESCANEO
            conexion.execute(
                f"INSERT INTO hallazgos ({', '.join(columnas)}) "
                f"VALUES ({', '.join(':' + c for c in columnas)})",
                fila,
            )
            nuevos += 1
    conexion.commit()
    return nuevos, actualizados


def listar(conexion, origen_repo=None):
    """Devuelve los hallazgos (como dicts), de más grave a menos grave."""
    orden = ("CASE severidad WHEN 'crítica' THEN 0 WHEN 'alta' THEN 1 WHEN 'media' THEN 2 "
             "WHEN 'baja' THEN 3 ELSE 4 END, archivo, linea")
    if origen_repo:
        # Se compara por nombre de repo (sin el @commit)
        filas = conexion.execute(
            f"SELECT * FROM hallazgos WHERE origen_repo = ? OR origen_repo LIKE ? ORDER BY {orden}",
            (origen_repo, origen_repo.split("@")[0] + "@%"),
        )
    else:
        filas = conexion.execute(f"SELECT * FROM hallazgos ORDER BY {orden}")
    return [dict(f) for f in filas]
