"""
correcciones.py - arreglar después de transcribir los errores que Whisper repite siempre igual

Whisper "neutraliza" el voseo rioplatense: "Reenviale" sale "reenviarle", "Llamá a Juaneli" sale
"Llamada Juaneli". Como el asistente usa un vocabulario de comandos cerrado, esos errores son
predecibles y se pueden corregir con reglas fijas, guardadas en correcciones.json.

Cada regla es una expresión regular (regex): "buscar" es el patrón y "reemplazar" lo que va en su
lugar. Se aplican sin distinguir mayúsculas, pero si la palabra original empezaba con mayúscula,
el reemplazo también ("Reenviarle" -> "Reenviale").

Ojo: solo reglas para errores fijos. Palabras reales como "llevo" o "salvo" no se corrigen, porque
pueden aparecer de verdad en un mensaje.

El archivo se lee cada vez, así que si lo editás no hace falta reiniciar nada.
"""

import json
import os
import re

ARCHIVO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "correcciones.json")


def cargar_correcciones():
    if not os.path.exists(ARCHIVO):
        return []
    with open(ARCHIVO, encoding="utf-8") as f:
        datos = json.load(f)
    reglas = []
    for regla in datos.get("correcciones", []):
        # IGNORECASE, salvo que el patrón dependa de una mayúscula (como "llamada (?=[A-Z])"):
        # para esos, la primera palabra se compara sin distinguir y el resto tal cual.
        sensible = "A-Z" in regla["buscar"]
        patron = regla["buscar"]
        if sensible:
            # "\\bllamada (?=[A-Z...])" -> "\\b[Ll]lamada (?=[A-Z...])"
            patron = re.sub(r"\\b([a-záéíóúñ])", lambda m: f"\\b[{m.group(1).upper()}{m.group(1)}]", patron, count=1)
            reglas.append((re.compile(patron), regla["reemplazar"]))
        else:
            reglas.append((re.compile(patron, re.IGNORECASE), regla["reemplazar"]))
    return reglas


def aplicar_correcciones(texto, reglas=None):
    reglas = cargar_correcciones() if reglas is None else reglas
    for patron, reemplazo in reglas:
        def reemplazar(m, reemplazo=reemplazo):
            nuevo = m.expand(reemplazo)
            # Si el original empezaba con mayúscula, el reemplazo también
            if m.group(0)[:1].isupper():
                nuevo = nuevo[:1].upper() + nuevo[1:]
            return nuevo
        texto = patron.sub(reemplazar, texto)
    return texto


if __name__ == "__main__":
    pruebas = [
        "Reenviarle a Pao el último audio",
        "escríbela a Cacho que llevo",
        "Escribí a la portería que el camión",
        "Llamada Juaneli. Cortá la llamada y llamá a Jaim",
        "Mandó una foto de la planilla",
        "Marca como he leído el chat",
        "hay que reenviarle el mail",          # este SÍ cambia: es el costo de la regla
        "la llamada de ayer",                  # no cambia: no sigue un nombre
    ]
    for p in pruebas:
        print(f"{p!r:45} -> {aplicar_correcciones(p)!r}")
