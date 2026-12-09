"""Batch Run: escanear muchos repos solo, por tandas, con revisión IA entre tanda y tanda. Sin NiceGUI.

Cómo funciona:
1. **Cola persistente** (tabla `cola` de runa.db): un renglón por repo con su tamaño, su tanda y su
   estado. Si cerrás la web, se corta la luz o la IA llega al límite de uso, la cola queda guardada y
   "Retomar" sigue desde donde quedó.
2. **Tandas:** antes de clonar se pregunta el tamaño a la API de GitHub ("size", en KB; usa
   GITHUB_TOKEN si existe). Se ordena de chico a grande y se arma de a `tamano_tanda` (3). Los que
   pasan el umbral (150 MB) van solos, cada uno en su tanda, al final. Los repos que no pagan
   (eligible_for_bounty = false) se saltean.
3. **Cada tanda:** clonar (--depth 1) + Semgrep cada repo (corrida.py, lo mismo que el Run). Cuando
   termina la tanda: revisión IA de cada repo con la skill revisar-hallazgos (claude -p con la
   suscripción, ia.py; NUNCA API), solo la bandeja principal: bandejas y reglas silenciadas ya se
   aplican solas, y la skill agrupa los hallazgos repetidos de la misma regla.
4. **Si la IA falla o llega al límite de uso:** la tanda queda "pausado" con el motivo y el batch para
   sin perder nada (lo escaneado ya está en la base).

Estados de un repo en la cola:
pendiente → clonando → escaneando → escaneado → revisando-ia → listo
y además: error (no se pudo clonar / escanear), salteado (no paga, cancelado), pausado (para retomar).
"escaneado" = Semgrep terminó y espera que termine el resto de la tanda para pasar a la IA.
"""

import re
import time
from contextlib import contextmanager
from datetime import datetime

from runa import bandejas, base, corrida, escaneo, github_org, ia, limpieza, reporte, trabajos
from runa.config import TANDA_TAMANO, TANDA_UMBRAL_MB

NOMBRE_TRABAJO = "Batch Run"

PENDIENTE, CLONANDO, ESCANEANDO, ESCANEADO, REVISANDO = "pendiente", "clonando", "escaneando", "escaneado", "revisando-ia"
LISTO, ERROR, SALTEADO, PAUSADO = "listo", "error", "salteado", "pausado"
ESTADOS = [PENDIENTE, CLONANDO, ESCANEANDO, ESCANEADO, REVISANDO, LISTO, ERROR, SALTEADO, PAUSADO]
FINALES = (LISTO, ERROR, SALTEADO)

MOTIVO_NO_PAGA = "no paga (eligible_for_bounty = false)"


def _ahora():
    return datetime.now().isoformat(timespec="seconds")


def carpeta_de(fila):
    """Nombre de la carpeta clonada = nombre del repo en runa.db (owner__repo)."""
    return f"{fila['owner']}__{fila['repo']}"


# ---------------------------------------------------------------- la cola en runa.db

def leer_cola(conexion):
    """Renglones de la cola en el orden en que se corren: por tanda, y adentro de chico a grande."""
    filas = conexion.execute(
        "SELECT * FROM cola ORDER BY tanda IS NULL, tanda, tamano_kb IS NULL, tamano_kb, orden").fetchall()
    return [dict(f) for f in filas]


def pendientes(filas):
    """Los que todavía no terminaron (lo que haría "Retomar")."""
    return [f for f in filas if f["estado"] not in FINALES]


def armar_cola(conexion, repos):
    """Reemplaza la cola por estos repos. `repos` = filas de panel.repos_para_run (owner, repo, clave,
    paga, programas). Los que no pagan entran como "salteado". Devuelve cuántos se van a correr."""
    ahora = _ahora()
    with conexion:
        conexion.execute("DELETE FROM cola")
        for orden, r in enumerate(repos):
            paga = r.get("paga") in ("sí", True, 1)
            conexion.execute(
                "INSERT INTO cola (clave, owner, repo, programa, orden, estado, motivo, agregado_en, actualizado_en) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["clave"], r["owner"], r["repo"], r.get("programas", ""), orden,
                 PENDIENTE if paga else SALTEADO, "" if paga else MOTIVO_NO_PAGA, ahora, ahora))
    return sum(1 for f in leer_cola(conexion) if f["estado"] == PENDIENTE)


def poner(conexion, clave, estado, motivo=None, **campos):
    """Cambia el estado de un repo de la cola (y los campos de fecha que se pasen)."""
    if estado not in ESTADOS:
        raise ValueError(f"estado de cola no válido: {estado}")
    asignar = ["estado = ?", "actualizado_en = ?"]
    valores = [estado, _ahora()]
    if motivo is not None:
        asignar.append("motivo = ?")
        valores.append(motivo)
    for campo, valor in campos.items():
        if campo not in ("tamano_kb", "tanda", "empezado_en", "escaneado_en", "terminado_en"):
            raise ValueError(campo)
        asignar.append(f"{campo} = ?")
        valores.append(valor)
    with conexion:
        conexion.execute(f"UPDATE cola SET {', '.join(asignar)} WHERE clave = ?", (*valores, clave))


def cancelar_cola(conexion, motivo="cancelado"):
    """Lo que no terminó pasa a "salteado" (Cancelar con el batch parado). Devuelve cuántos."""
    filas = pendientes(leer_cola(conexion))
    for f in filas:
        poner(conexion, f["clave"], SALTEADO, motivo)
    return len(filas)


def no_escaneados(filas_run, repos_con_hallazgos):
    """Para "Todos los pendientes": repos del scope que pagan, sin clonar y sin hallazgos en la base."""
    return [r for r in filas_run
            if r.get("paga") == "sí" and not r.get("clonado")
            and carpeta_de(r) not in repos_con_hallazgos]


# ---------------------------------------------------------------- tandas (lógica pura)

def armar_tandas(filas, tamano_tanda=TANDA_TAMANO, umbral_mb=TANDA_UMBRAL_MB, primera=1):
    """{clave: número de tanda}. `filas`: [{clave, tamano_kb (None = no se sabe), orden}].

    - Chicos (tamaño conocido, hasta el umbral), de chico a grande, de a `tamano_tanda`.
    - Los de tamaño desconocido (GitHub no contestó), después, en tandas comunes.
    - Los que pasan el umbral: solos, de chico a grande, al final.
    """
    tamano_tanda = max(1, int(tamano_tanda))
    umbral_kb = float(umbral_mb) * 1024
    chicos = sorted((f for f in filas if f["tamano_kb"] is not None and f["tamano_kb"] <= umbral_kb),
                    key=lambda f: (f["tamano_kb"], f["clave"]))
    sin_dato = sorted((f for f in filas if f["tamano_kb"] is None), key=lambda f: (f.get("orden", 0), f["clave"]))
    grandes = sorted((f for f in filas if f["tamano_kb"] is not None and f["tamano_kb"] > umbral_kb),
                     key=lambda f: (f["tamano_kb"], f["clave"]))
    tandas, numero = {}, primera
    for grupo in (chicos, sin_dato):
        for i in range(0, len(grupo), tamano_tanda):
            for f in grupo[i:i + tamano_tanda]:
                tandas[f["clave"]] = numero
            numero += 1
    for f in grandes:
        tandas[f["clave"]] = numero
        numero += 1
    return tandas


def texto_tamano(kb):
    if kb is None:
        return "?"
    return f"{kb / 1024:.1f} MB" if kb >= 1024 else f"{kb} KB"


# ---------------------------------------------------------------- contador y resumen

def contador(conexion):
    """Números de arriba del panel: repos listos, hallazgos, no-paga, FP y los 🟢 confirmados
    (de los repos de la cola)."""
    filas = leer_cola(conexion)
    cuenta = {"repos": len([f for f in filas if f["estado"] != SALTEADO]),
              "listos": sum(1 for f in filas if f["estado"] == LISTO),
              "hallazgos": 0, "no-paga": 0, "falso-positivo": 0, "confirmados": []}
    for f in filas:
        if f["estado"] == SALTEADO:
            continue
        for h in base.listar(conexion, carpeta_de(f)):
            cuenta["hallazgos"] += 1
            if h["estado"] in ("no-paga", "falso-positivo"):
                cuenta[h["estado"]] += 1
            elif h["estado"] == "confirmado":
                cuenta["confirmados"].append(h)
    return cuenta


def texto_contador(c):
    return (f"{c['listos']}/{c['repos']} repos listos · {c['hallazgos']} hallazgos · "
            f"no-paga {c['no-paga']} · FP {c['falso-positivo']} · 🟢 {len(c['confirmados'])} confirmados")


def enlace(h):
    """Link al hallazgo dentro de su reporte HTML (la web sirve reportes/ en /reportes)."""
    return f"/reportes/{reporte.nombre_archivo(h['origen_repo'])}#h-{h['id']}"


def resumen_final(conexion):
    c = contador(conexion)
    lineas = ["Batch terminado: " + texto_contador(c)]
    for f in leer_cola(conexion):
        if f["estado"] in (ERROR, PAUSADO) or (f["estado"] == SALTEADO and f["motivo"] != MOTIVO_NO_PAGA):
            lineas.append(f"  {f['estado']}: {f['clave']} — {f['motivo']}")
    if c["confirmados"]:
        lineas.append("🟢 Confirmados (reales y reportables):")
        for h in c["confirmados"]:
            lineas.append(f"  🟢 {h['id']} · {carpeta_de_origen(h)} · {h['archivo']}:{h['linea']} · "
                          f"{h['severidad']} · {h['categoria']} → reportes/{reporte.nombre_archivo(h['origen_repo'])}#h-{h['id']}")
    else:
        lineas.append("Ningún 🟢 confirmado en esta cola.")
    return "\n".join(lineas)


def carpeta_de_origen(h):
    return (h.get("origen_repo") or "").split("@")[0]


# ---------------------------------------------------------------- el trabajo

@contextmanager
def _base(ruta_base):
    """Conexión corta por operación: la web lee la misma base mientras el batch corre."""
    conexion = base.conectar(ruta_base)
    try:
        yield conexion
    finally:
        conexion.close()


def _consultar_tamanos(ctx, ruta_base, filas, tamano_de):
    """Pregunta a GitHub el tamaño de cada repo (un pedido por repo). Si se acaba el límite o no hay
    red, deja el resto sin dato (van en tandas comunes después de los chicos) y sigue."""
    sin_red = False
    for f in filas:
        ctx.chequear()
        if sin_red:
            break
        try:
            kb = tamano_de(f["owner"], f["repo"])
        except FileNotFoundError:
            with _base(ruta_base) as conexion:
                poner(conexion, f["clave"], ERROR, "no existe en GitHub (o es privado)")
            ctx.log(f"  {f['clave']}: no existe en GitHub (o es privado): se saltea.")
            continue
        except github_org.ErrorGitHub as error:
            ctx.log(f"  Tamaños: {error} Los que faltan van en tandas comunes, sin ordenar por tamaño.")
            sin_red = True
            continue
        f["tamano_kb"] = kb
        with _base(ruta_base) as conexion:
            poner(conexion, f["clave"], f["estado"], tamano_kb=kb)
        ctx.log(f"  {f['clave']}: {texto_tamano(kb)}")


def preparar(ctx, ruta_base, tamano_tanda=TANDA_TAMANO, umbral_mb=TANDA_UMBRAL_MB, tamano_de=None):
    """Si hay repos sin tanda: tamaños (API de GitHub) + armar las tandas. Al retomar no hace nada."""
    with _base(ruta_base) as conexion:
        filas = leer_cola(conexion)
    sin_tanda = [f for f in pendientes(filas) if f["tanda"] is None]
    if not sin_tanda:
        return
    ctx.log(f"Preguntando a GitHub el tamaño de {len(sin_tanda)} repo(s)...")
    _consultar_tamanos(ctx, ruta_base, [f for f in sin_tanda if f["tamano_kb"] is None],
                       tamano_de or github_org.tamano_repo)
    with _base(ruta_base) as conexion:
        filas = leer_cola(conexion)
        sin_tanda = [f for f in pendientes(filas) if f["tanda"] is None]
        primera = max([f["tanda"] for f in filas if f["tanda"] is not None] or [0]) + 1
        for clave, tanda in armar_tandas(sin_tanda, tamano_tanda, umbral_mb, primera).items():
            fila = next(f for f in sin_tanda if f["clave"] == clave)
            poner(conexion, clave, fila["estado"], tanda=tanda)
        filas = leer_cola(conexion)
    for numero in sorted({f["tanda"] for f in pendientes(filas)}):
        de_la_tanda = [f for f in filas if f["tanda"] == numero and f["estado"] not in FINALES]
        ctx.log(f"  Tanda {numero}: " + ", ".join(f"{f['clave']} ({texto_tamano(f['tamano_kb'])})" for f in de_la_tanda))


def _fallo_de_ia(resultado):
    """None si la IA terminó bien; si no, el motivo (límite de uso, máximo de vueltas, error)."""
    if not resultado:
        return "Claude no devolvió resultado"
    if not resultado.get("is_error") and resultado.get("subtype") == "success":
        return None
    texto = str(resultado.get("result") or resultado.get("subtype") or "error").strip()
    if re.search(r"limit|límite", texto, re.IGNORECASE):
        return f"límite de uso de la IA: {texto[:300]}"
    return f"la IA no terminó ({resultado.get('subtype')}): {texto[:300]}"


def _revisar(ctx, fila, carpeta, ruta_base):
    """Revisión IA de UN repo (bandeja principal). Devuelve el motivo de pausa, o None si salió bien."""
    with _base(ruta_base) as conexion:
        nuevos, secundarios = bandejas.listar(conexion, carpeta.name, ["nuevo"], bandeja=bandejas.PRINCIPAL)
    if not nuevos:
        ctx.log(f"  {fila['clave']}: nada 'nuevo' en la bandeja principal: no hace falta la IA.")
        return None
    ctx.log(f"  {fila['clave']}: revisión IA de {len(nuevos)} nuevo(s) (bandeja principal; "
            f"{secundarios} en la secundaria quedan para después)...")
    try:
        resultado = ia.revisar(ctx, repo=carpeta.name, carpetas=[str(carpeta)], ruta_base=ruta_base)
    except ia.ErrorIA as error:
        return str(error)
    return _fallo_de_ia(resultado)


def _cerrar_repo(ctx, fila, carpeta, ruta_base, carpeta_repos, borrar_sin_confirmados):
    """Repo terminado: reporte HTML al día, conteo de confirmados y (opcional) borrar el clon."""
    with _base(ruta_base) as conexion:
        lista, secundarios = bandejas.listar(conexion, carpeta.name, bandeja=bandejas.PRINCIPAL)
        confirmados = base.listar(conexion, carpeta.name, ["confirmado"])
        total = len(base.listar(conexion, carpeta.name))
    reporte.escribir(lista, nombre_repo=carpeta.name, secundarios=secundarios)
    motivo = f"{total} hallazgos, 🟢 {len(confirmados)} confirmados"
    if borrar_sin_confirmados and not confirmados and carpeta.is_dir():
        limpieza.borrar_ruta(carpeta, [carpeta_repos or corrida.CARPETA_REPOS])
        motivo += " (clon borrado: sin confirmados)"
    with _base(ruta_base) as conexion:
        poner(conexion, fila["clave"], LISTO, motivo, terminado_en=_ahora())
    ctx.log(f"  ✓ {fila['clave']}: {motivo}")


def _pausar_tanda(ctx, ruta_base, filas, motivo):
    with _base(ruta_base) as conexion:
        for f in filas:
            poner(conexion, f["clave"], PAUSADO, motivo)
    ctx.log(f"PAUSADO: {motivo}\nLo escaneado ya está en la base. Cuando se pueda, apretá Retomar.")


def correr(ctx, ruta_base=None, carpeta_repos=None, url_base=corrida.URL_GITHUB, revisar=True,
           borrar_sin_confirmados=False, tamano_tanda=TANDA_TAMANO, umbral_mb=TANDA_UMBRAL_MB, tamano_de=None):
    """El trabajo del botón Batch Run (y de Retomar: la misma función sigue lo que no terminó).

    Devuelve "terminado" o "pausado".
    """
    preparar(ctx, ruta_base, tamano_tanda, umbral_mb, tamano_de)
    with _base(ruta_base) as conexion:
        filas = leer_cola(conexion)
    total = max([f["tanda"] or 0 for f in filas] or [0])
    numeros = sorted({f["tanda"] for f in pendientes(filas) if f["tanda"] is not None})
    actual = []     # los repos de la tanda en curso (para pausar si cortan)
    try:
        for numero in numeros:
            with _base(ruta_base) as conexion:
                actual = [f for f in leer_cola(conexion) if f["tanda"] == numero and f["estado"] not in FINALES]
            ctx.log(f"══ Tanda {numero}/{total}: " + ", ".join(f["clave"] for f in actual))
            inicio = time.monotonic()

            # 1. Clonar + Semgrep (los que no se escanearon todavía)
            for f in actual:
                if f["escaneado_en"]:
                    continue
                ctx.chequear()
                ctx.progreso(numero - 1, total, f"tanda {numero}/{total} · {f['clave']} · clonando")
                with _base(ruta_base) as conexion:
                    poner(conexion, f["clave"], CLONANDO, "", empezado_en=_ahora())
                try:
                    carpeta = corrida.clonar_o_actualizar(ctx, f["owner"], f["repo"], carpeta_repos, url_base)
                    ctx.chequear()
                    ctx.progreso(numero - 1, total, f"tanda {numero}/{total} · {f['clave']} · escaneando")
                    with _base(ruta_base) as conexion:
                        poner(conexion, f["clave"], ESCANEANDO)
                    r = corrida.escanear_y_guardar(ctx, carpeta, ruta_base)
                except (corrida.ErrorCorrida, escaneo.ErrorEscaneo) as error:
                    ctx.log(f"ERROR en {f['clave']}: {error}")
                    with _base(ruta_base) as conexion:
                        poner(conexion, f["clave"], ERROR, str(error)[:300], terminado_en=_ahora())
                    f["estado"] = ERROR
                    continue
                f["escaneado_en"] = _ahora()
                with _base(ruta_base) as conexion:
                    poner(conexion, f["clave"], ESCANEADO, f"{r['hallazgos']} hallazgos", escaneado_en=f["escaneado_en"])

            # 2. Revisión IA de la tanda (bandeja principal), de a un repo
            for i, f in enumerate(actual):
                if f["estado"] == ERROR or not f["escaneado_en"]:
                    continue
                ctx.chequear()
                carpeta = corrida.carpeta_repo(f["owner"], f["repo"], carpeta_repos)
                if revisar:
                    ctx.progreso(numero - 1, total, f"tanda {numero}/{total} · {f['clave']} · revisando con IA")
                    with _base(ruta_base) as conexion:
                        poner(conexion, f["clave"], REVISANDO)
                    motivo = _revisar(ctx, f, carpeta, ruta_base)
                    if motivo:
                        _pausar_tanda(ctx, ruta_base, [x for x in actual[i:] if x["estado"] != ERROR], motivo)
                        ctx.progreso(numero - 1, total, f"tanda {numero}/{total} · pausado")
                        return PAUSADO
                _cerrar_repo(ctx, f, carpeta, ruta_base, carpeta_repos, borrar_sin_confirmados)
                f["estado"] = LISTO
            segundos = round(time.monotonic() - inicio)
            ctx.log(f"Tanda {numero}/{total} terminada ({segundos // 60} min {segundos % 60:02d} s).")
            actual = []
    except trabajos.Cancelado:
        with _base(ruta_base) as conexion:
            if ctx.motivo_corte == "pausa":
                for f in actual:
                    if f["estado"] not in FINALES:
                        poner(conexion, f["clave"], PAUSADO, "pausado por vos")
                ctx.log("Batch pausado: lo escaneado quedó guardado. Retomar sigue desde acá.")
            else:
                n = cancelar_cola(conexion)
                ctx.log(f"Batch cancelado: {n} repo(s) sin terminar quedan como salteado.")
        raise
    ctx.progreso(total, total, "terminado")
    with _base(ruta_base) as conexion:
        ctx.log(resumen_final(conexion))
    return "terminado"
