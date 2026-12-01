"""
grabar_y_analizar.py - grabar una toma y ver al instante si sirve para transcribir

No usa el modelo de Whisper: solo graba y analiza. Sirve para probar el micrófono (volumen,
saturación, ruido) antes de grabar un guion de verdad.

Qué hace:
1. Graba igual que el asistente: arranca al toque, corta solo después de 5 s de silencio.
2. Guarda en la carpeta de hoy, con la hora como nombre:
     2026-11-30/toma_07-45-12.wav              el audio
     2026-11-30/toma_07-45-12.png              espectrograma de toda la toma
     2026-11-30/toma_07-45-12_audio.txt        estadísticas y evaluación
3. Muestra las estadísticas en pantalla.

Uso:  python grabar_y_analizar.py
      python grabar_y_analizar.py mi_nombre     -> guarda como 2026-11-30/mi_nombre.wav, etc.
"""

import os
import sys
from datetime import datetime

import numpy as np
from scipy.io.wavfile import write

from analisis_audio import espectrograma, estadisticas, texto_estadisticas
from grabacion import grabar4
from procesamiento import SAMPLERATE

CARPETA_BASE = os.path.dirname(os.path.abspath(__file__))


def main():
    ahora = datetime.now()
    carpeta = os.path.join(CARPETA_BASE, ahora.strftime("%Y-%m-%d"))
    os.makedirs(carpeta, exist_ok=True)
    nombre = sys.argv[1] if len(sys.argv) > 1 else "toma_" + ahora.strftime("%H-%M-%S")
    base = os.path.join(carpeta, nombre)

    input("Apretá Enter y hablá (corta solo después de 5 s de silencio)...")
    partes = []
    for evento in grabar4(silencio_s=5.0, espera_inicial_s=5.0, adelanto_s=None):
        if evento["tipo"] in ("ventana", "fin"):
            partes.append(evento["audio"])
    audio = np.concatenate(partes) if partes else np.zeros(0, np.float32)
    if len(audio) == 0:
        print("No se grabó nada.")
        return

    write(base + ".wav", SAMPLERATE, (np.clip(audio, -1, 1) * 32767).astype(np.int16))
    e = estadisticas(audio)
    espectrograma(audio, base + ".png")
    texto = texto_estadisticas(e)
    with open(base + "_audio.txt", "w", encoding="utf-8") as f:
        f.write(f"Grabación: {base}.wav\n{texto}\n")

    print("\n" + texto)
    print(f"\nGuardado: {base}.wav, .png y _audio.txt")


if __name__ == "__main__":
    main()
