"""
transcribir4.py - prueba de transcripción SOLO con los guiones de videos de YouTube, SIN hotwords.

Por qué: con una voz nueva (piloto 2026-11-30) la transcripción empeoró y sospechamos de las
hotwords y del estilo (Whisper llegó a copiar textual "Mandá un mensaje al grupo." del estilo).
Los videos no dependen de quién habla en la PC ni del micrófono: sirven de base neutral.

- Guiones: 6, 7, 8 y 10 (audio .wav bajado de YouTube + texto ya CORREGIDO a mano en cada guionN.txt).
- SIN hotwords. Cada video se transcribe dos veces con el MISMO modelo (uno por vez, nunca en paralelo):
    A) con el estilo actual (estilo.txt)       B) sin estilo (sin initial_prompt)
- Sin correcciones de postprocesado (WER crudo). Las muletillas no cuentan (como siempre, wer.py).
- Por cada video y variante: WER, qué falta/sobra, espectrograma y causa probable de cada error
  (lo mismo que transcribir3.py).

Uso:   venv\\Scripts\\python.exe transcribir4.py
Salida: pruebas\\transcribir4\\<fecha_hora>\\  (resumen.txt + un reporte, imagen y recortes por video)
"""
import os
import sys
import time

import procesamiento
from analisis_audio import analizar_errores, espectrograma, recortes_de_errores
from procesamiento import cargar_wav
from wer import diferencias, normalizar, wer

CARPETA = os.path.dirname(os.path.abspath(__file__))
VIDEOS = [6, 7, 8, 10]                      # los guiones que vienen de YouTube
VARIANTES = {"con_estilo": lambda: procesamiento.cargar_estilo() or None,
             "sin_estilo": lambda: None}


def transcribir_sin_hotwords(modelo, audio, prompt):
    segmentos, _ = modelo.transcribe(audio, language="es", beam_size=1, vad_filter=True,
                                     hotwords=None, initial_prompt=prompt, word_timestamps=True)
    palabras, lineas = [], []
    for s in segmentos:
        palabras.extend((w.start, w.end, w.word, w.probability) for w in (s.words or []))
        lineas.append(s.text.strip())
    return "\n".join(lineas), palabras


def main():
    salida = os.path.join(CARPETA, "pruebas", "transcribir4", time.strftime("%Y-%m-%d_%H-%M-%S"))
    os.makedirs(salida, exist_ok=True)
    print("Cargando el modelo (uno solo)...")
    modelo = procesamiento.obtener_modelo()
    filas = []
    for n in VIDEOS:
        wav, txt = os.path.join(CARPETA, f"guion{n}.wav"), os.path.join(CARPETA, f"guion{n}.txt")
        if not (os.path.exists(wav) and os.path.exists(txt)):
            print(f"guion{n}: falta el .wav o el .txt, lo salteo")
            continue
        with open(txt, encoding="utf-8") as f:
            referencia = f.read()
        audio = cargar_wav(wav)
        total = len(normalizar(referencia))
        for nombre, prompt_de in VARIANTES.items():
            t0 = time.perf_counter()
            texto, palabras = transcribir_sin_hotwords(modelo, audio, prompt_de())
            seg = time.perf_counter() - t0
            error = wer(texto, referencia)
            faltan, sobran = diferencias(texto, referencia)
            errores = analizar_errores(palabras, referencia, audio, [])
            base = os.path.join(salida, f"guion{n}_{nombre}")
            espectrograma(audio, base + ".png", cortes=[], errores=[(e["inicio"], e["fin"]) for e in errores])
            recortes_de_errores(audio, errores, base)
            lineas = [f"guion{n} ({nombre}, SIN hotwords) - {seg:.1f} s", "",
                      f"WER crudo: {error * 100:.1f}%  ({round(error * total)} errores en {total} palabras)",
                      f"Faltan (o salieron distinto): {faltan or '-'}",
                      f"Sobran (o salieron en su lugar): {sobran or '-'}", "", "=== ERRORES ==="]
            for i, e in enumerate(errores, 1):
                lineas.append(f"error_{i:02} {e['inicio']:.1f}-{e['fin']:.1f} s  dijo '{e['dijo']}' -> salió "
                              f"'{e['salio']}'  | causa probable: {e['causa']}")
            lineas += ["", f"Referencia:\n{referencia}", "", f"Transcripción:\n{texto}"]
            with open(base + ".txt", "w", encoding="utf-8") as f:
                f.write("\n".join(lineas) + "\n")
            filas.append((n, nombre, error, round(error * total), total, seg))
            print(f"guion{n:<3} {nombre:11} WER {error * 100:5.1f}%  ({round(error * total)}/{total})  {seg:5.1f} s")

    resumen = ["transcribir4 - videos de YouTube, SIN hotwords, sin correcciones", "",
               f"{'guion':7} {'variante':11} {'WER':>6} {'errores':>9} {'tiempo':>7}"]
    resumen += [f"guion{n:<2} {v:11} {e * 100:5.1f}% {er:>4}/{t:<4} {s:6.1f}s" for n, v, e, er, t, s in filas]
    for v in VARIANTES:
        err = sum(f[3] for f in filas if f[1] == v)
        tot = sum(f[4] for f in filas if f[1] == v)
        if tot:
            resumen.append(f"TOTAL {v:11} {err / tot * 100:5.1f}% {err:>4}/{tot}")
    with open(os.path.join(salida, "resumen.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(resumen) + "\n")
    print("\n" + "\n".join(resumen[2:]))
    print(f"\nReportes en: {salida}")


if __name__ == "__main__":
    sys.exit(main())
