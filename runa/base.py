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

# Estados posibles de un hallazgo (protocolo del SPEC). "nuevo" es el inicial.
ESTADOS = ["nuevo", "revisado", "confirmado", "falso-positivo"]


class ErrorMarcar(Exception):
    """El id no existe, es ambiguo, o el estado no es válido."""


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


def marcar(conexion, id_o_prefijo, estado):
    """Cambia el estado de UN hallazgo. Devuelve (id completo, estado anterior).

    Este cambio sobrevive a los re-escaneos: guardar() nunca toca `estado`.
    """
    if estado not in ESTADOS:
        raise ErrorMarcar(f"Estado '{estado}' no válido. Opciones: {', '.join(ESTADOS)}")
    id_completo = buscar_id(conexion, id_o_prefijo)
    anterior = conexion.execute("SELECT estado FROM hallazgos WHERE id = ?",
                                (id_completo,)).fetchone()["estado"]
    conexion.execute("UPDATE hallazgos SET estado = ? WHERE id = ?", (estado, id_completo))
    conexion.commit()
    return id_completo, anterior
