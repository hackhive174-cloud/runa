# objetivo-vulnerable/app.py
# App Flask CHIQUITA con bugs PLANTADOS A PROPÓSITO para probar runa.
# NO usar en ningún lado. No hace falta ni instalar Flask: runa solo la lee.

import sqlite3

from flask import Flask, request

app = Flask(__name__)


@app.route("/usuario")
def buscar_usuario():
    # BUG PLANTADO #1 — Inyección SQL:
    # el parámetro "nombre" va pegado directo en la consulta con un f-string.
    nombre = request.args.get("nombre")
    conexion = sqlite3.connect("usuarios.db")
    cursor = conexion.cursor()
    cursor.execute(f"SELECT * FROM usuarios WHERE nombre = '{nombre}'")
    return str(cursor.fetchall())


@app.route("/saludo")
def saludo():
    # BUG PLANTADO #2 — XSS reflejado:
    # lo que manda el usuario vuelve en el HTML sin escapar.
    nombre = request.args.get("nombre", "")
    return "<h1>Hola " + nombre + "</h1>"


if __name__ == "__main__":
    app.run(debug=True)
