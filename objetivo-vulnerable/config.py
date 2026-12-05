# objetivo-vulnerable/config.py
# BUG PLANTADO #3 — Secretos hardcodeados en el código.
# Todas estas claves son FALSAS: inventadas a mano, con el formato de AWS.
# (No usamos las de ejemplo de la doc de AWS porque Semgrep las ignora a propósito.)

AWS_ACCESS_KEY_ID = "AKIAZ3X7Q2M5N8P4R6T1"
AWS_SECRET_ACCESS_KEY = "q8Vf2LmZ9xTr4Kp1Wn7Yc3Hb6Jd0Gs5Ae8Ru2Io"

# Clave de firma de sesiones de Flask escrita a mano en el código
SECRET_KEY = "super-secreto-123"


def configurar(app):
    app.config["SECRET_KEY"] = "super-secreto-123"
