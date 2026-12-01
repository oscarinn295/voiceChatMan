"""Transcribe un .wav con la configuración actual (sin correcciones) y calcula el WER contra un guion.
Uso: transcribir_guion.py audio.wav guion.txt"""
import sys, time
sys.path.insert(0, r"C:\Users\cacho\Desktop\linkgestion")
from procesamiento import cargar_wav, transcribir
from wer import diferencias, normalizar, wer

audio = cargar_wav(sys.argv[1])
ref = " ".join(l.strip() for l in open(sys.argv[2], encoding="utf-8") if l.strip())
t = time.perf_counter()
texto = transcribir(audio, corregir=False).replace("\n", " ")
print(f"tardó {time.perf_counter() - t:.1f} s")
e = wer(texto, ref)
faltan, sobran = diferencias(texto, ref)
print(f"Texto: {texto}")
print(f"WER: {e * 100:.1f}% ({round(e * len(normalizar(ref)))} errores en {len(normalizar(ref))} palabras)")
print(f"faltan: {faltan}\nsobran: {sobran}")
