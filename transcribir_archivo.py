"""
transcribir_archivo.py - transcribir un archivo largo que ya está grabado, lo más rápido posible

En vivo (transcribir1.py) lo que importa es cuánto esperás después de callarte, y eso ya está
resuelto transcribiendo mientras hablás. Con un archivo ya grabado no hay "mientras": importa el
tiempo TOTAL. Una hora de audio son ~120 ventanas x ~12 s = ~24 minutos con un solo modelo.

Tres formas de hacerlo, para medir cuál conviene en esta PC:
- secuencial: todo el archivo de una con un modelo (lo de siempre).
- paralelo:   cortamos en ventanas (en pausas, igual que en vivo) y 2 modelos transcriben
              ventanas a la vez, cada uno con la mitad de los hilos.
- batched:    BatchedInferencePipeline de faster-whisper: procesa varias ventanas juntas en
              un solo modelo. Con audios cortos no ganó nada; con muchas ventanas puede ser distinto.

Uso:
  python transcribir_archivo.py largo.wav                 -> los 3 modos, compara tiempos y WER
  python transcribir_archivo.py largo.wav --modo paralelo -> solo ese
Si existe largo.txt (referencia), calcula el WER de cada modo.
Guarda la transcripción en largo.transcripcion_<modo>.txt (no pisa la referencia).
"""

import os
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import sys
import time
from concurrent.futures import ThreadPoolExecutor

import psutil
from faster_whisper import BatchedInferencePipeline, WhisperModel

from grabacion import cortar_en_ventanas
from procesamiento import CPU_THREADS, MODELO, SAMPLERATE, cargar_hotwords, cargar_wav
from wer import cargar_referencia, diferencias, wer

OPCIONES = dict(language="es", beam_size=1, vad_filter=True)


def secuencial(audio, hotwords):
    modelo = WhisperModel(MODELO, device="cpu", compute_type="int8", cpu_threads=CPU_THREADS)
    t = time.perf_counter()
    segs, _ = modelo.transcribe(audio, hotwords=hotwords, **OPCIONES)
    texto = " ".join(s.text.strip() for s in segs)
    return texto, time.perf_counter() - t


def paralelo(audio, hotwords, cantidad=2):
    # Cada modelo con su parte de los hilos, así no se pisan (10 hilos / 2 = 5 cada uno)
    hilos = max(1, CPU_THREADS // cantidad)
    modelos = [WhisperModel(MODELO, device="cpu", compute_type="int8", cpu_threads=hilos)
               for _ in range(cantidad)]
    ventanas = cortar_en_ventanas(audio)

    def trabajo(i):
        modelo = modelos[i % cantidad]      # ventana 0 al modelo 0, 1 al 1, 2 al 0...
        segs, _ = modelo.transcribe(ventanas[i], hotwords=hotwords, **OPCIONES)
        return " ".join(s.text.strip() for s in segs)

    t = time.perf_counter()
    # Un hilo por modelo: cada uno toma ventanas alternadas, en orden
    with ThreadPoolExecutor(max_workers=cantidad) as pool:
        textos = list(pool.map(trabajo, range(len(ventanas))))
    return " ".join(x for x in textos if x), time.perf_counter() - t


def batched(audio, hotwords, batch_size=4):
    modelo = WhisperModel(MODELO, device="cpu", compute_type="int8", cpu_threads=CPU_THREADS)
    pipeline = BatchedInferencePipeline(model=modelo)
    t = time.perf_counter()
    segs, _ = pipeline.transcribe(audio, hotwords=hotwords, batch_size=batch_size, **OPCIONES)
    texto = " ".join(s.text.strip() for s in segs)
    return texto, time.perf_counter() - t


MODOS = {"secuencial": secuencial, "paralelo": paralelo, "batched": batched}


if __name__ == "__main__":
    archivo = sys.argv[1]
    modos = [sys.argv[sys.argv.index("--modo") + 1]] if "--modo" in sys.argv else list(MODOS)

    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    audio = cargar_wav(archivo)
    duracion = len(audio) / SAMPLERATE
    referencia = cargar_referencia(archivo)

    hotwords = cargar_hotwords(modelo=False)   # False: sin contar tokens, así no carga un modelo extra
    print(f"{archivo}: {duracion:.1f} s ({len(cortar_en_ventanas(audio))} ventanas)")
    print(f"Hotwords: {hotwords or '(ninguno)'}\n")

    for modo in modos:
        texto, demora = MODOS[modo](audio, hotwords)
        linea = f"{modo:10} {demora:6.1f} s  (RTF {demora / duracion:.2f})"
        if referencia:
            faltan, sobran = diferencias(texto, referencia)
            linea += f"  WER={wer(texto, referencia) * 100:4.1f}%  faltan={faltan} sobran={sobran}"
        print(linea, flush=True)
        salida = os.path.splitext(archivo)[0] + f".transcripcion_{modo}.txt"
        with open(salida, "w", encoding="utf-8") as f:
            f.write(texto + "\n")
