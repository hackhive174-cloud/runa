"""Configuración compartida de runa: rutas y reglas de Semgrep. Python puro."""

from pathlib import Path

# Carpeta raíz del proyecto (la que tiene SPEC.md)
RAIZ = Path(__file__).resolve().parent.parent

# Base SQLite por defecto. datos/ está en .gitignore (puede tener secretos ajenos).
RUTA_BASE = RAIZ / "datos" / "runa.db"

# Paquetes de reglas de Semgrep. Los tres juntos encuentran los 5 bugs plantados
# en objetivo-vulnerable/ (ver PRUEBAS.md, Fase 0): con p/default solo NO alcanza.
REGLAS = ["p/default", "p/secrets", "p/nodejsscan"]

# Carpetas/archivos que Semgrep NO escanea por defecto (--exclude, a cualquier profundidad):
# ejemplos, documentación y tests casi nunca pagan en bug bounty (ej. better-auth los deja fuera
# de scope) y suman muchísimo tiempo y ruido. `runa <carpeta> --todo` escanea todo igual.
EXCLUIR_RUIDO = ("examples", "example", "docs", "test", "tests", "__tests__", "e2e",
                 "fixtures", "__fixtures__", "*.md", "*.mdx")

# Bandejas (runa/bandejas.py): separar el ruido de Semgrep antes de la revisión IA.
# Confianza de la regla (metadata de Semgrep) que alcanza para la bandeja PRINCIPAL.
CONFIANZA_PRINCIPAL = ("MEDIUM", "HIGH")
# Silenciado automático: una regla con al menos tantos hallazgos revisados y esta proporción
# (o más) de falsos positivos manda sus hallazgos "nuevo" a la bandeja SECUNDARIA.
SILENCIO_MIN_REVISADOS = 5
SILENCIO_MIN_FP = 0.90

# Rangos de más de estas líneas no se agrupan con otros hallazgos
# (ver hallazgos.agrupar): un rango gigante "se comería" bugs distintos.
MAX_LINEAS_PARA_AGRUPAR = 10

# Líneas de contexto arriba y abajo del bug que se guardan en "fragmento"
LINEAS_CONTEXTO = 1

# Carpeta del bug-bounty-assistant (hermano de runa dentro de hackhive/).
# `runa exportar` escribe en <assistant>/findings/<programa>/ y lee <assistant>/scope/.
CARPETA_ASSISTANT = RAIZ.parent / "bug-bounty-assistant"

# Batch Run (runa/batch.py): repos por tanda y tamaño (según GitHub) desde el que un repo va
# solo, en una tanda propia al final. Los dos se pueden cambiar en la web antes de armar la cola.
TANDA_TAMANO = 3
TANDA_UMBRAL_MB = 150

# Puerto de la web local (Fase 6): http://127.0.0.1:PUERTO_WEB
# (mirador usa 8080 y 8081; runa va aparte para poder tener las dos abiertas)
PUERTO_WEB = 8090
