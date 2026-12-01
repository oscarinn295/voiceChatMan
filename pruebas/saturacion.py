r"""
saturacion.py - ¿cuánto satura el micrófono en cada grabación? (no usa el modelo)

Saturar = la señal llega al máximo (±1.0) y se recorta: la forma de la onda se deforma y Whisper
puede confundir palabras. Para cada grabación muestra cuántos tramos saturan y dónde.

Uso:  python pruebas\saturacion.py 2026-11-29\20-31-07.wav 2026-11-29\21-01-36.wav ...
"""
import sys
sys.path.insert(0, __file__.rsplit("\\", 2)[0])
import numpy as np
from procesamiento import SAMPLERATE, cargar_wav

for archivo in sys.argv[1:]:
    audio = cargar_wav(archivo)
    saturadas = np.abs(audio) >= 0.99
    # Agrupamos en tramos de 0.1 s para ver dónde pasa
    tramo = SAMPLERATE // 10
    con_sat = [i * 0.1 for i in range(len(audio) // tramo) if saturadas[i * tramo:(i + 1) * tramo].any()]
    voz = np.abs(audio) > 0.02
    print(f"{archivo}: {len(audio) / SAMPLERATE:.1f} s | muestras saturadas: {saturadas.sum()} "
          f"({saturadas.sum() / max(voz.sum(), 1) * 100:.2f}% de la voz) | tramos de 0.1 s con saturación: "
          f"{len(con_sat)}")
    if con_sat:
        print("    en: " + ", ".join(f"{t:.1f}" for t in con_sat[:40]) + (" ..." if len(con_sat) > 40 else ""))
