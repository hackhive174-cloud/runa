// objetivo-vulnerable/cli.js
// FALSO POSITIVO PLANTADO A PROPÓSITO (acá NO hay bug): herramienta de línea de comandos
// que corre el propio usuario en su máquina.
// Semgrep (regla njsscan regex_injection_dos) marca la línea del split como "RegExp con datos
// del usuario", pero ahí no hay ninguna RegExp: `sep` es path.sep, una constante ("/" o "\").
// La revisión IA tiene que darlo como FALSO-POSITIVO sin salir a buscar regex en otro lado.

const { relative, sep } = require("path");

function esCarpetaSuelta(path, cwd, extra) {
  const primerSegmento = relative(cwd, path).split(sep)[0] ?? "";
  if (primerSegmento.startsWith(".")) return false;
  return !extra;
}

// La ruta la escribe el mismo usuario al correr: node cli.js <carpeta>
console.log(esCarpetaSuelta(process.argv[2] || ".", process.cwd(), undefined));
