"""Trabajos en segundo plano para la web (Fase 6b; lo reusan 6c y 6d). Sin NiceGUI.

Regla del SPEC: **un trabajo a la vez**, en segundo plano, con log en pantalla y botón
Cancelar. Un trabajo es una función `funcion(ctx)` que corre en un hilo aparte; con
`ctx` escribe en el log, corre comandos (que se pueden matar al cancelar) y pregunta
si lo cancelaron.

El gestor es uno solo para toda la web (GESTOR): si abrís dos pestañas del navegador,
las dos ven el mismo trabajo y no se pueden lanzar dos a la vez.
"""

import os
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime

MAX_LINEAS = 5000   # el log guarda las últimas N líneas (un clone enorme no llena la memoria)

ESPERANDO, CORRIENDO, TERMINADO, ERROR, CANCELADO = "esperando", "corriendo", "terminado", "error", "cancelado"


class Cancelado(Exception):
    """Lo lanza ctx.chequear() cuando apretaron Cancelar."""


class Ocupado(Exception):
    """Ya hay un trabajo corriendo."""


class Contexto:
    """Lo que recibe la función del trabajo."""

    def __init__(self, trabajo):
        self._trabajo = trabajo

    def log(self, texto):
        self._trabajo._agregar(texto)

    @property
    def cancelado(self):
        return self._trabajo._cancelar.is_set()

    @property
    def motivo_corte(self):
        """Con qué motivo lo cortaron (ej. "pausa" del Batch Run); None = Cancelar común."""
        return self._trabajo.motivo_corte

    def chequear(self):
        """Corta el trabajo (Cancelado) si apretaron Cancelar. Llamarlo entre pasos."""
        if self.cancelado:
            raise Cancelado()

    def registrar(self, proceso):
        """Anota el proceso que está corriendo, para poder matarlo si cancelan."""
        self._trabajo._proceso = proceso
        if self.cancelado:
            _matar(proceso)

    def abortar(self):
        """Corta el trabajo desde adentro (igual que apretar Cancelar)."""
        self._trabajo.cancelar()

    def progreso(self, hechos, total, texto=""):
        """Progreso general (ej. repo 2 de 18): la web lo muestra como barra."""
        self._trabajo.progreso = (hechos, total, texto)

    @contextmanager
    def latido(self, texto, cada=60):
        """Mientras corre un paso largo y mudo (Semgrep), escribe en el log cada `cada` segundos
        "texto: sigue (N min)", para que se vea que no está trabado."""
        fin = threading.Event()
        inicio = time.monotonic()

        def latir():
            while not fin.wait(cada):
                minutos = int((time.monotonic() - inicio) // 60)
                self.log(f"  … {texto}: sigue trabajando ({minutos} min)")

        hilo = threading.Thread(target=latir, name="runa-latido", daemon=True)
        hilo.start()
        try:
            yield
        finally:
            fin.set()
            hilo.join(5)

    def correr(self, comando, cwd=None, env=None, formatear=None):
        """Corre un comando mostrando su salida en el log, línea por línea. Devuelve el código.

        `formatear(linea)`: opcional, convierte cada línea en el texto a mostrar (None = no mostrar).
        Si cancelan mientras corre, se mata el proceso (y sus hijos) y se lanza Cancelado.
        """
        self.chequear()
        with subprocess.Popen(
                comando, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proceso:
            self.registrar(proceso)
            for linea in proceso.stdout:
                if not linea.strip():
                    continue
                if formatear is None:
                    self.log("  " + linea.rstrip())
                else:
                    texto = formatear(linea)
                    if texto:
                        self.log(texto)
            codigo = proceso.wait()
        self._trabajo._proceso = None
        self.chequear()
        return codigo


def _matar(proceso):
    """Mata el proceso y sus hijos (Semgrep y git lanzan otros procesos)."""
    if proceso.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proceso.pid)],
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        proceso.kill()


class Trabajo:
    def __init__(self, nombre, funcion):
        self.nombre = nombre
        self.estado = ESPERANDO
        self.lineas = []
        self.resultado = None
        self.progreso = None      # (hechos, total, texto) si el trabajo lo informa
        self.inicio = None
        self.fin = None
        self._funcion = funcion
        self._cancelar = threading.Event()
        self.motivo_corte = None
        self._proceso = None
        self._candado = threading.Lock()
        self._hilo = None

    def _agregar(self, texto):
        hora = datetime.now().strftime("%H:%M:%S")
        with self._candado:
            for linea in str(texto).splitlines() or [""]:
                self.lineas.append(f"[{hora}] {linea}")
            del self.lineas[:-MAX_LINEAS]

    def texto_log(self):
        with self._candado:
            return "\n".join(self.lineas)

    @property
    def activo(self):
        return self.estado in (ESPERANDO, CORRIENDO)

    def duracion(self):
        """'12 min 05 s' desde que arrancó (o hasta que terminó)."""
        if not self.inicio:
            return ""
        segundos = int(((self.fin or datetime.now()) - self.inicio).total_seconds())
        return f"{segundos // 60} min {segundos % 60:02d} s"

    def iniciar(self):
        self.estado, self.inicio = CORRIENDO, datetime.now()
        self._hilo = threading.Thread(target=self._correr, name=f"runa-{self.nombre}", daemon=True)
        self._hilo.start()

    def _correr(self):
        ctx = Contexto(self)
        try:
            self.resultado = self._funcion(ctx)
            self.estado = CANCELADO if self._cancelar.is_set() else TERMINADO
        except Cancelado:
            self.estado = CANCELADO
        except Exception as error:   # cualquier error queda en el log, la web no se cae
            self._agregar(f"ERROR: {error}")
            self.estado = ERROR
        finally:
            self.fin = datetime.now()
            if self.estado == CANCELADO and self.motivo_corte == "pausa":
                self._agregar("Pausado.")
            else:
                self._agregar({TERMINADO: "Listo.", CANCELADO: "Cancelado.", ERROR: "Terminó con error."}
                              .get(self.estado, self.estado))

    def cancelar(self, motivo=None):
        """Corta el trabajo y mata el proceso que esté corriendo. `motivo` lo lee el trabajo
        (ctx.motivo_corte) para saber qué hacer al cortarse (ej. "pausa" = dejar para retomar)."""
        if not self.activo:
            return
        self.motivo_corte = motivo
        self._agregar("Pausando..." if motivo == "pausa" else "Cancelando...")
        self._cancelar.set()
        if self._proceso is not None:
            _matar(self._proceso)

    def esperar(self, segundos=None):
        """Para los tests y la CLI: espera a que termine."""
        if self._hilo:
            self._hilo.join(segundos)


class Gestor:
    """Uno solo para toda la web: garantiza un trabajo a la vez."""

    def __init__(self):
        self.actual = None
        self._candado = threading.Lock()

    def lanzar(self, nombre, funcion):
        with self._candado:
            if self.actual is not None and self.actual.activo:
                raise Ocupado(f"Ya hay un trabajo corriendo: {self.actual.nombre}. Esperá o cancelalo.")
            self.actual = Trabajo(nombre, funcion)
            self.actual.iniciar()
            return self.actual

    @property
    def ocupado(self):
        return self.actual is not None and self.actual.activo


GESTOR = Gestor()
