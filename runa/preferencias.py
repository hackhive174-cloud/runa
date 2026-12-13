"""Preferencias del usuario que se recuerdan entre usos (hoy: el motor de la IA). Sin NiceGUI.

Se guardan en datos/preferencias.json (datos/ está fuera de git). Las lee cualquier parte de runa:
la web (tuerca de Configuración), el Run, el Batch Run y la consola. Por eso no van en
app.storage de NiceGUI, que solo existe con la web abierta.

El modo oscuro sí queda en app.storage.general: es solo de la web.
"""

import json

from runa import config

RUTA = config.RAIZ / "datos" / "preferencias.json"

MOTORES = {"local": "Modelo local (Ollama)", "claude": "Claude (claude -p, suscripción)"}


def _leer_todo(ruta=None):
    try:
        datos = json.loads((ruta or RUTA).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}          # no existe o está roto: valores por defecto
    return datos if isinstance(datos, dict) else {}


def leer(clave, defecto=None, ruta=None):
    return _leer_todo(ruta).get(clave, defecto)


def guardar(clave, valor, ruta=None):
    ruta = ruta or RUTA
    datos = _leer_todo(ruta)
    datos[clave] = valor
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def motor_ia(ruta=None):
    """'local' o 'claude'. Lo guardado gana; si no hay nada (o algo raro), config.IA_MOTOR ('local')."""
    motor = leer("ia_motor", None, ruta)
    return motor if motor in MOTORES else config.IA_MOTOR


def guardar_motor_ia(motor, ruta=None):
    if motor not in MOTORES:
        raise ValueError(f"Motor de IA '{motor}' no válido. Opciones: {', '.join(MOTORES)}")
    guardar("ia_motor", motor, ruta)
