"""
bench.py - cuánto le podemos exigir a large-v3-turbo en esta PC

Criterio: hasta 30 s de procesamiento está bien; lo que manda es la fidelidad.
Por eso no comparamos modelos más chicos que turbo: comparamos turbo con distintas
configuraciones que usan más recursos para transcribir mejor.

Mide el "factor de tiempo real" (RTF) = lo que tarda / lo que dura el audio.

Fase 1 (opcional): cantidad de hilos. Ya medida: 10 hilos es lo mejor (con 12 no mejora).
Fase 2: turbo con distintas configuraciones. Cada una cambia una cosa respecto de la base.

Uso:
  python bench.py                        -> fase 2 con 10 hilos, sobre prueba2.wav
  python bench.py --fase1                -> además mide los hilos
  python bench.py --audio otro.wav       -> otro archivo
Cada medición: 1 corrida de calentamiento que no cuenta + mejor de 2.
Si existe el .txt con el mismo nombre que el audio, también calcula el WER (ver wer.py).
Resultados también en bench_resultados.txt

Resultados del 2026-11-29: ver la sección 7 de use-faster-whisper.md
"""

import os
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import sys
import time

import psutil
from faster_whisper import WhisperModel

from procesamiento import SAMPLERATE, cargar_hotwords, cargar_wav   # importar no carga el modelo
from wer import cargar_referencia, wer

HILOS = 10
LIMITE_S = 30
ARCHIVO = sys.argv[sys.argv.index("--audio") + 1] if "--audio" in sys.argv else "prueba2.wav"

BAJA, NORMAL = psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.NORMAL_PRIORITY_CLASS
proceso = psutil.Process()
proceso.nice(BAJA)

salida = open("bench_resultados.txt", "w", encoding="utf-8")
def log(msg=""):
    print(msg, flush=True)
    salida.write(msg + "\n")
    salida.flush()


audio = cargar_wav(ARCHIVO)
duracion = len(audio) / SAMPLERATE
BASE = dict(language="es", beam_size=1, vad_filter=True)


# WER contra el .txt con el mismo nombre que el audio (ver wer.py)
REFERENCIA = cargar_referencia(ARCHIVO)

def calidad(texto):
    return f"WER={wer(texto, REFERENCIA) * 100:4.1f}%" if REFERENCIA else ""


def correr(modelo, opciones):
    t = time.perf_counter()
    segs, _ = modelo.transcribe(audio, **{**BASE, **opciones})
    texto = " ".join(s.text.strip() for s in segs)   # acá pasa la transcripción de verdad
    return time.perf_counter() - t, texto


def medir(modelo, opciones, repeticiones=2):
    correr(modelo, opciones)                         # calentamiento, no cuenta
    tiempos, texto = [], ""
    for _ in range(repeticiones):
        t, texto = correr(modelo, opciones)
        tiempos.append(t)
    return min(tiempos), texto


log(f"Audio: {ARCHIVO}, {duracion:.1f} s | CPU: {psutil.cpu_count(logical=False)} núcleos, "
    f"{psutil.cpu_count()} hilos | límite {LIMITE_S} s")
log(f"Referencia: {REFERENCIA}" if REFERENCIA else "Sin referencia (.txt): no se calcula WER")

# ---------- Fase 1 (opcional): hilos ----------
if "--fase1" in sys.argv:
    log("\n=== Fase 1: turbo beam 1, variando hilos ===")
    mejor_t = None
    for hilos in [4, 6, 8, 10, 12]:
        m = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8", cpu_threads=hilos)
        t, _ = medir(m, {})
        log(f"hilos={hilos:2}  {t:6.2f} s  RTF={t / duracion:.2f}")
        if mejor_t is None or t < mejor_t:
            HILOS, mejor_t = hilos, t
        del m
    log(f"Más rápido: {HILOS} hilos")

# ---------- Fase 2: turbo con distintas configuraciones ----------
log(f"\n=== Fase 2: large-v3-turbo, {HILOS} hilos ===")
turbo = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8", cpu_threads=HILOS)
HOTWORDS = cargar_hotwords(turbo)
log(f"Hotwords (hotwords.json): {HOTWORDS or '(ninguno)'}")

# (nombre, opciones extra, prioridad del proceso)
# La base NO usa hotwords, para ver cuánto aportan. Lo que usa procesamiento.py es "base + hotwords".
VARIANTES = [
    ("base: beam 1",                 {},                                      BAJA),
    ("base + hotwords",              {"hotwords": HOTWORDS},                  BAJA),
    ("prioridad normal",             {},                                      NORMAL),
    ("beam 5",                       {"beam_size": 5},                        BAJA),
    ("beam 10",                      {"beam_size": 10},                       BAJA),
    ("beam 5 + patience 2",          {"beam_size": 5, "patience": 2},         BAJA),
    ("beam 5 + best_of 10",          {"beam_size": 5, "best_of": 10},         BAJA),
    ("beam 5 sin VAD",               {"beam_size": 5, "vad_filter": False},   BAJA),
    ("beam 5 + palabras con tiempo", {"beam_size": 5, "word_timestamps": True}, BAJA),
]

base_t = None
for nombre, opciones, prioridad in VARIANTES:
    proceso.nice(prioridad)
    try:
        t, texto = medir(turbo, opciones)
        base_t = base_t or t
        ok = "OK" if t <= LIMITE_S else "SE PASA"
        log(f"{nombre:30} {t:6.2f} s  RTF={t / duracion:.2f}  ({(t / base_t - 1) * 100:+.0f}% vs base)  "
            f"{calidad(texto)}  {ok}")
        log(f"    {texto}")
    except Exception as e:
        log(f"{nombre:30} ERROR: {type(e).__name__}: {e}")
proceso.nice(BAJA)

log("\nListo.")
salida.close()
