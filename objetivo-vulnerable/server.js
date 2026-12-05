// objetivo-vulnerable/server.js
// Servidor Express CHIQUITO con bugs PLANTADOS A PROPÓSITO para probar runa.
// No hace falta instalar nada: runa solo lee el archivo.

const express = require("express");
const mysql = require("mysql");

const app = express();
const db = mysql.createConnection({ host: "localhost", user: "root" });

// BUG PLANTADO #4 — Inyección SQL (JS): el id va concatenado a la consulta.
app.get("/producto", (req, res) => {
  const id = req.query.id;
  db.query("SELECT * FROM productos WHERE id = " + id, (err, filas) => {
    res.json(filas);
  });
});

// BUG PLANTADO #5 — XSS reflejado (JS): se devuelve el parámetro sin escapar.
app.get("/buscar", (req, res) => {
  const q = req.query.q;
  res.send("<p>Resultados para: " + q + "</p>");
});

app.listen(3000);
