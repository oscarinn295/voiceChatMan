"""
comparar_wer.py - probar ideas para bajar el WER sobre una grabación del guion

Toma una grabación de transcribir2.py (o cualquier .wav) y la transcribe con varias configuraciones,
mostrando el WER de cada una contra guion.txt. Cada variante cambia UNA cosa, así se ve qué aporta.

Uso:  python comparar_wer.py 2026-11-29/19-37-30.wav
      python comparar_wer.py 2026-11-29/19-37-30.wav --guion otro_guion.txt
Resultados también en comparar_wer_resultados.txt
"""

import os
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import sys
import time

from correcciones import aplicar_correcciones
from procesamiento import cargar_estilo, cargar_hotwords, cargar_wav, obtener_modelo
from wer import diferencias, wer

CARPETA = os.path.dirname(os.path.abspath(__file__))
archivo = sys.argv[1]
guion = sys.argv[sys.argv.index("--guion") + 1] if "--guion" in sys.argv else os.path.join(CARPETA, "guion.txt")

with open(guion, encoding="utf-8") as f:
    referencia = " ".join(l.strip() for l in f if l.strip())

audio = cargar_wav(archivo)
modelo = obtener_modelo()
HW = cargar_hotwords(modelo)

# Formas del voseo rioplatense que Whisper "neutraliza" (Llamá -> Llamada, Escribile -> Escribí la)
VOSEO = ("Respondele, Escribile, Reenviale, Mandá, Llamá a, Cortá, Buscá, Marcá, Silenciá, Borrá, "
         "Leeme, Recordame, Abrí")
# Ejemplo de estilo (estilo.txt): le muestra a Whisper cómo se escriben estos comandos
PROMPT = cargar_estilo()

# (nombre, opciones de transcribe, ¿aplicar correcciones.json después?)
# Descartadas con el guion 1: voseo en hotwords (21.8%, loops), voseo + prompt (12.3%), beam 5 (sin cambio).
# Medido con el guion 2: actual 9.7%, + correcciones 6.7%, + prompt 3.7%, + prompt + correcciones 2.2%.
# Ahora la base es prompt + correcciones (lo que usa procesamiento.py) y se prueba qué más ayuda.
VARIANTES = [
    ("base: prompt + correcciones",        dict(hotwords=HW, initial_prompt=PROMPT), True),
    ("+ hotwords llego, salgo",            dict(hotwords=HW + ", llego, salgo", initial_prompt=PROMPT), True),
    ("+ beam 5",                           dict(hotwords=HW, initial_prompt=PROMPT, beam_size=5), True),
    ("+ beam 5 + hotwords llego, salgo",   dict(hotwords=HW + ", llego, salgo", initial_prompt=PROMPT,
                                                beam_size=5), True),
]

salida = open(os.path.join(CARPETA, "comparar_wer_resultados.txt"), "w", encoding="utf-8")
def log(msg=""):
    print(msg, flush=True)
    salida.write(msg + "\n")
    salida.flush()

log(f"Audio: {archivo} | Guion: {guion}")
cache = {}   # las variantes "+ correcciones" reusan la transcripción de la anterior: no transcribe dos veces
for nombre, extra, corregir in VARIANTES:
    opciones = dict(language="es", beam_size=1, vad_filter=True)
    opciones.update(extra)
    clave = repr(sorted(opciones.items()))
    t = time.perf_counter()
    if clave not in cache:
        segs, _ = modelo.transcribe(audio, **opciones)
        cache[clave] = " ".join(s.text.strip() for s in segs)
    texto = cache[clave]
    if corregir:
        texto = aplicar_correcciones(texto)
    faltan, sobran = diferencias(texto, referencia)
    log(f"\n{nombre:32} {time.perf_counter() - t:5.1f} s  WER={wer(texto, referencia) * 100:4.1f}%")
    log(f"    faltan: {faltan}")
    log(f"    sobran: {sobran}")
    log(f"    texto:  {texto}")
salida.close()
