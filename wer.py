"""
wer.py - medir qué tan fiel es una transcripción

WER (word error rate): porcentaje de palabras mal transcriptas.
Se cuenta cuántas palabras hay que cambiar, agregar o borrar para pasar del texto obtenido al
correcto (distancia de edición por palabras) y se divide por la cantidad de palabras del correcto.
WER 0% = perfecto. 2.3% en una frase de 43 palabras = 1 palabra errada.

Antes de comparar se normaliza: minúsculas, sin puntuación, sin tildes y con los números pasados
a palabras, para que "diga." contra "diga:", "Había" contra "habia" o "3" contra "tres" no cuenten
como error. "beta2" se separa en "beta" + "dos". Las muletillas ("eh", "mmm") se ignoran.

La referencia es un .txt con el mismo nombre que el audio: prueba3.wav -> prueba3.txt
Lo usan bench.py y procesamiento.py.
"""

import os
import re
import unicodedata

# --- Números a palabras (0 a 999.999.999), sin librerías ---
# Del 0 al 29 en español casi todos son irregulares, así que van directo en el diccionario.
UNIDADES = {
    0: "cero", 1: "uno", 2: "dos", 3: "tres", 4: "cuatro", 5: "cinco", 6: "seis", 7: "siete",
    8: "ocho", 9: "nueve", 10: "diez", 11: "once", 12: "doce", 13: "trece", 14: "catorce",
    15: "quince", 16: "dieciséis", 17: "diecisiete", 18: "dieciocho", 19: "diecinueve",
    20: "veinte", 21: "veintiuno", 22: "veintidós", 23: "veintitrés", 24: "veinticuatro",
    25: "veinticinco", 26: "veintiséis", 27: "veintisiete", 28: "veintiocho", 29: "veintinueve",
}
DECENAS = {3: "treinta", 4: "cuarenta", 5: "cincuenta", 6: "sesenta", 7: "setenta",
           8: "ochenta", 9: "noventa"}
CENTENAS = {1: "ciento", 2: "doscientos", 3: "trescientos", 4: "cuatrocientos", 5: "quinientos",
            6: "seiscientos", 7: "setecientos", 8: "ochocientos", 9: "novecientos"}


def numero_a_palabras(n):
    if n < 30:
        return UNIDADES[n]
    if n < 100:                                   # 45 -> cuarenta y cinco
        d, u = divmod(n, 10)
        return DECENAS[d] + (" y " + UNIDADES[u] if u else "")
    if n < 1000:                                  # 100 es "cien", 101 es "ciento uno"
        if n == 100:
            return "cien"
        c, resto = divmod(n, 100)
        return CENTENAS[c] + (" " + numero_a_palabras(resto) if resto else "")
    if n < 1_000_000:                             # 1000 -> mil, 21000 -> veintiún mil
        miles, resto = divmod(n, 1000)
        cabeza = "mil" if miles == 1 else apocopar(numero_a_palabras(miles)) + " mil"
        return cabeza + (" " + numero_a_palabras(resto) if resto else "")
    millones, resto = divmod(n, 1_000_000)        # 1 -> un millón, 2 -> dos millones
    cabeza = "un millón" if millones == 1 else apocopar(numero_a_palabras(millones)) + " millones"
    return cabeza + (" " + numero_a_palabras(resto) if resto else "")


def apocopar(palabras):
    # Delante de "mil" o "millones", "uno" pasa a "un": "veintiún mil", "treinta y un millones"
    return re.sub(r"veintiuno$", "veintiún", re.sub(r"\buno$", "un", palabras))


def numeros_a_palabras(texto):
    texto = re.sub(r"(?<=\d)[.,](?=\d{3}\b)", "", texto)                    # 1.500 -> 1500
    texto = re.sub(r"(?<=[^\W\d])(?=\d)|(?<=\d)(?=[^\W\d])", " ", texto)    # beta2 -> beta 2
    return re.sub(r"\d{1,9}", lambda m: " " + numero_a_palabras(int(m.group())) + " ", texto)


def normalizar(texto):
    texto = numeros_a_palabras(texto.lower())
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")   # saca tildes
    # Género de los números: Whisper escribe "230" y numero_a_palabras lo pasa siempre en masculino
    # ("doscientos treinta"), pero se puede haber dicho "doscientas treinta medias reses".
    # No es un error de transcripción, así que comparamos las centenas siempre en masculino.
    texto = re.sub(r"cientas\b", "cientos", texto)
    palabras = re.sub(r"[^\w\s]", " ", texto).split()
    # Muletillas ("eh", "ehh", "em", "mmm", "ah", "ajá"): Whisper las saca a propósito, y para el asistente
    # no aportan nada. Se ignoran en los dos textos, así no cuentan como error.
    return [p for p in palabras if not MULETILLA.fullmatch(p)]


MULETILLA = re.compile(r"e+h+|e+m+|m+|m+h+m+|a+h+|a+j+a+|u+h+")   # eh, em, mmm, mhm, ah, ajá, uh


def wer(obtenido, correcto):
    a, b = normalizar(obtenido), normalizar(correcto)
    fila = list(range(len(b) + 1))
    for i, pa in enumerate(a, 1):
        anterior, fila[0] = fila[0], i
        for j, pb in enumerate(b, 1):
            anterior, fila[j] = fila[j], min(fila[j] + 1, fila[j - 1] + 1, anterior + (pa != pb))
    return fila[-1] / max(len(b), 1)


def diferencias(obtenido, correcto):
    """
    Qué palabras cambió, y dónde. Devuelve (faltan, sobran):
    - faltan: lo que se dijo y no salió (o salió distinto)
    - sobran: lo que salió en su lugar (o de más)

    Usa difflib (viene con Python): alinea las dos frases palabra por palabra, como un "diff", así
    cada cambio aparece en su lugar. Por ejemplo "un audio" -> "un mensaje" se detecta aunque
    "audio" aparezca en otra parte del texto.
    """
    import difflib
    a, b = normalizar(obtenido), normalizar(correcto)
    faltan, sobran = [], []
    for operacion, b1, b2, a1, a2 in difflib.SequenceMatcher(None, b, a, autojunk=False).get_opcodes():
        if operacion != "equal":
            faltan.extend(b[b1:b2])
            sobran.extend(a[a1:a2])
    return faltan, sobran


def cargar_referencia(archivo_audio):
    """Devuelve el texto del .txt con el mismo nombre que el audio, o None si no existe."""
    ruta = os.path.splitext(archivo_audio)[0] + ".txt"
    if not os.path.exists(ruta):
        return None
    with open(ruta, encoding="utf-8") as f:
        return f.read().strip()
