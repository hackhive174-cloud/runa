"""Bandejas: separar el ruido de Semgrep ANTES de la revisión IA. Sin NiceGUI.

Cada hallazgo cae en una de dos bandejas (nada se borra, solo se ordena):

- PRINCIPAL: lo que vale la pena revisar. La regla es de tipo `vuln` (o no dice) y su
  confianza es MEDIUM/HIGH (o no dice). Si falta metadata, va acá: preferimos no perder nada.
- SECUNDARIA: reglas de auditoría (`audit`: "mirá esto", no "esto es un bug"), confianza LOW,
  o una regla silenciada (a mano, o automática por ruidosa).

Silenciado automático ("aprender del historial"): si una regla tiene al menos
SILENCIO_MIN_REVISADOS hallazgos revisados y SILENCIO_MIN_FP o más fueron falso-positivo, sus
hallazgos en estado "nuevo" van a SECUNDARIA con motivo "regla ruidosa". Lo ya revisado no cambia
de bandeja (un confirmado de una regla ruidosa sigue a la vista).

`runa reglas --reactivar` deshace el silencio (manual o automático) y queda guardado en la tabla
`reglas_silenciadas` (modo "reactivada"), así el automático no la vuelve a silenciar.

La bandeja NO se guarda en la base: se calcula al leer (depende del historial, que cambia).
"""

from datetime import datetime

from runa import base
from runa.config import CONFIANZA_PRINCIPAL, SILENCIO_MIN_FP, SILENCIO_MIN_REVISADOS

PRINCIPAL, SECUNDARIA, TODAS = "principal", "secundaria", "todas"
BANDEJAS = [PRINCIPAL, SECUNDARIA, TODAS]

MANUAL, AUTO, REACTIVADA = "manual", "auto", "reactivada"

# Orden de confianza para elegir, en un grupo de reglas, la "más confiable"
_RANGO_CONFIANZA = {"HIGH": 0, "MEDIUM": 1, "": 2, "LOW": 3}


class ErrorReglas(Exception):
    """La regla no existe en la base, o el texto coincide con varias."""


# ---------------------------------------------------------------- por metadata (pura)

def subcategorias(texto):
    """'vuln' / 'audit' / 'vuln,audit' / None -> ['vuln'] ..."""
    return [s.strip().lower() for s in (texto or "").split(",") if s.strip()]


def por_metadata(subcategoria, confianza):
    """(bandeja, motivo) según la metadata de la regla. Sin metadata: PRINCIPAL."""
    subs = subcategorias(subcategoria)
    if "audit" in subs and "vuln" not in subs:
        return SECUNDARIA, "regla de auditoría (audit)"
    conf = (confianza or "").strip().upper()
    if conf and conf not in CONFIANZA_PRINCIPAL:
        return SECUNDARIA, f"confianza baja ({conf})"
    return PRINCIPAL, ""


def mas_confiable(disparos):
    """En un grupo (varias reglas vieron el mismo bug), el disparo que manda para la bandeja:
    primero los que irían a PRINCIPAL, y entre ellos el de mayor confianza.
    Así una SQLi que vio una regla `vuln` no se esconde porque otra regla del grupo es `audit`."""
    def clave(d):
        bandeja, _ = por_metadata(d.get("subcategoria"), d.get("confianza"))
        return (bandeja != PRINCIPAL, _RANGO_CONFIANZA.get((d.get("confianza") or "").upper(), 2))
    return min(disparos, key=clave)


# ---------------------------------------------------------------- historial por regla

def estadisticas(conexion):
    """Por regla (check_id), sobre TODOS los repos de la base. Ordenado por % FP (mayor primero).

    revisados = estado distinto de "nuevo"; reales = confirmado + no-paga (los dos son bugs reales;
    no_paga dice cuántos de esos no se pagan); fp = falso-positivo.
    """
    filas = conexion.execute("""
        SELECT regla, COUNT(*) AS total,
               SUM(estado != 'nuevo') AS revisados,
               SUM(estado IN ('confirmado', 'no-paga')) AS reales,
               SUM(estado = 'no-paga') AS no_paga,
               SUM(estado = 'falso-positivo') AS fp
        FROM hallazgos GROUP BY regla""").fetchall()
    guardadas = _guardadas(conexion)
    resultado = []
    for f in filas:
        r = dict(f)
        r["pct_fp"] = round(100 * r["fp"] / r["revisados"]) if r["revisados"] else None
        r["silencio"] = _silencio(r, guardadas.get(r["regla"]))
        resultado.append(r)
    # Reglas silenciadas a mano que hoy no tienen hallazgos: también se listan
    for regla, modo in guardadas.items():
        if regla not in {r["regla"] for r in resultado}:
            resultado.append({"regla": regla, "total": 0, "revisados": 0, "reales": 0, "no_paga": 0, "fp": 0,
                              "pct_fp": None, "silencio": MANUAL if modo == "silenciada" else REACTIVADA})
    resultado.sort(key=lambda r: (r["pct_fp"] is None, -(r["pct_fp"] or 0), -r["revisados"], r["regla"]))
    return resultado


def es_ruidosa(revisados, fp):
    """El umbral del silenciado automático (config.SILENCIO_MIN_REVISADOS / SILENCIO_MIN_FP)."""
    return revisados >= SILENCIO_MIN_REVISADOS and fp / revisados >= SILENCIO_MIN_FP


def _silencio(stats, modo_guardado):
    """'' (activa) / manual / auto / reactivada."""
    if modo_guardado == "silenciada":
        return MANUAL
    if modo_guardado == "reactivada":
        return REACTIVADA
    return AUTO if es_ruidosa(stats["revisados"], stats["fp"]) else ""


def _guardadas(conexion):
    return {f["regla"]: f["modo"] for f in conexion.execute("SELECT regla, modo FROM reglas_silenciadas")}


def silenciadas(conexion):
    """{regla: motivo} de las reglas silenciadas hoy (manuales + automáticas, sin las reactivadas)."""
    resultado = {}
    for r in estadisticas(conexion):
        if r["silencio"] == MANUAL:
            resultado[r["regla"]] = "regla silenciada a mano (runa reglas --reactivar la vuelve)"
        elif r["silencio"] == AUTO:
            resultado[r["regla"]] = (f"regla ruidosa ({r['pct_fp']}% falsos positivos en "
                                     f"{r['revisados']} revisados)")
    return resultado


# ---------------------------------------------------------------- aplicar a una lista

def anotar(conexion, hallazgos):
    """Le agrega a cada hallazgo (dict) sus claves `bandeja` y `motivo_bandeja`. Devuelve la lista."""
    calladas = silenciadas(conexion)
    for h in hallazgos:
        bandeja, motivo = por_metadata(h.get("subcategoria"), h.get("confianza"))
        if bandeja == PRINCIPAL and h.get("estado", "nuevo") == "nuevo" and h.get("regla") in calladas:
            bandeja, motivo = SECUNDARIA, calladas[h["regla"]]
        h["bandeja"], h["motivo_bandeja"] = bandeja, motivo
    return hallazgos


def filtrar(hallazgos, bandeja=TODAS):
    """Los de esa bandeja (ya anotados). TODAS = sin filtro."""
    if not bandeja or bandeja == TODAS:
        return list(hallazgos)
    return [h for h in hallazgos if h.get("bandeja") == bandeja]


def listar(conexion, origen_repo=None, estados=None, severidades=None, bandeja=TODAS):
    """base.listar + bandejas. Devuelve (los de esa bandeja, cuántos quedaron afuera)."""
    todos = anotar(conexion, base.listar(conexion, origen_repo, estados, severidades))
    elegidos = filtrar(todos, bandeja)
    return elegidos, len(todos) - len(elegidos)


# ---------------------------------------------------------------- silenciar / reactivar

def resolver_regla(conexion, texto):
    """check_id completo a partir del id o de su final (ej. 'regex_injection_dos')."""
    texto = (texto or "").strip()
    if not texto:
        raise ErrorReglas("Falta la regla (check_id).")
    conocidas = {f["regla"] for f in conexion.execute("SELECT DISTINCT regla FROM hallazgos")}
    conocidas |= set(_guardadas(conexion))
    if texto in conocidas:
        return texto
    candidatas = sorted(r for r in conocidas if r.endswith("." + texto))
    if len(candidatas) == 1:
        return candidatas[0]
    if candidatas:
        raise ErrorReglas(f"'{texto}' coincide con varias reglas: {', '.join(candidatas)}. Escribí el check_id completo.")
    raise ErrorReglas(f"No hay ninguna regla '{texto}' en la base. Mirá la lista con: runa reglas")


def _guardar(conexion, regla, modo):
    with conexion:
        conexion.execute(
            "INSERT INTO reglas_silenciadas (regla, modo, cuando) VALUES (?, ?, ?) "
            "ON CONFLICT(regla) DO UPDATE SET modo = excluded.modo, cuando = excluded.cuando",
            (regla, modo, datetime.now().isoformat(timespec="seconds")))


def silenciar(conexion, texto):
    """Silenciado manual: los 'nuevo' de esa regla van a SECUNDARIA. Devuelve el check_id."""
    regla = resolver_regla(conexion, texto)
    _guardar(conexion, regla, "silenciada")
    return regla


def reactivar(conexion, texto):
    """Deshace el silencio (manual o automático). Devuelve (check_id, estaba_silenciada)."""
    regla = resolver_regla(conexion, texto)
    estaba = regla in silenciadas(conexion)
    _guardar(conexion, regla, "reactivada")
    return regla, estaba
