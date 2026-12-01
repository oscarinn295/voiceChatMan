"""
diagnostico.py - ver POR QUÉ falla una palabra: ¿es el audio o es el modelo?

Para cada palabra que salió distinta del guion:
1. La ubica en el audio (tiempos por palabra de Whisper, alineados con el guion).
2. Recorta ese pedazo (con un poco de contexto antes y después) y lo guarda como .wav, para escucharlo.
3. Dibuja una imagen del pedazo: arriba el volumen (rojo donde satura), abajo el espectrograma
   (la "huella" de la voz: más brillante = más energía en esa frecuencia), con la palabra marcada.
4. Retranscribe solo ese pedazo con variantes, para ver cuál lo acierta.

Todo queda en una carpeta  diag_<nombre del audio>/ :
    error_01.wav, error_01.png, ...   y   resumen.txt

Sin librerías nuevas: la imagen se arma con numpy y se guarda como PNG a mano (zlib + struct,
que vienen con Python).

Uso:  python diagnostico.py 2026-11-29/22-12-06.wav guion5.txt
"""

import os
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import difflib
import struct
import sys
import zlib

import numpy as np
from scipy.io.wavfile import write

from procesamiento import (MODELO, SAMPLERATE, cargar_estilo, cargar_hotwords, cargar_wav,
                           crear_modelo, obtener_modelo)
from wer import normalizar

CONTEXTO_S = 2.0       # segundos de audio antes y después de la palabra
OPCIONES = dict(language="es", beam_size=1, vad_filter=True)


# ---------- PNG sin librerías ----------
def guardar_png(ruta, rgb):
    """rgb: array (alto, ancho, 3) de uint8. Escribe un PNG válido con zlib + struct."""
    alto, ancho, _ = rgb.shape
    crudo = b"".join(b"\x00" + rgb[y].tobytes() for y in range(alto))   # 0 = sin filtro por fila
    def bloque(tipo, datos):
        return (struct.pack(">I", len(datos)) + tipo + datos
                + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF))
    with open(ruta, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(bloque(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)))
        f.write(bloque(b"IDAT", zlib.compress(crudo, 9)))
        f.write(bloque(b"IEND", b""))


def color(valores):
    """0..1 -> negro, azul, rojo, amarillo, blanco (como una cámara térmica)."""
    puntos = np.array([[0, 0, 0], [40, 0, 120], [200, 30, 30], [250, 200, 0], [255, 255, 255]], float)
    x = np.clip(valores, 0, 1) * (len(puntos) - 1)
    i = np.minimum(x.astype(int), len(puntos) - 2)
    t = (x - i)[..., None]
    return (puntos[i] * (1 - t) + puntos[i + 1] * t).astype(np.uint8)


def imagen(audio, inicio_marca, fin_marca, ruta):
    """Volumen + espectrograma del pedazo, con la palabra marcada entre dos líneas verdes."""
    hop, n_fft = 160, 512                                   # 10 ms por columna, ventanas de 32 ms
    cuadros = [audio[i:i + n_fft] for i in range(0, len(audio) - n_fft, hop)]
    if not cuadros:
        return
    espectro = np.abs(np.fft.rfft(np.array(cuadros) * np.hanning(n_fft), axis=1))   # (tiempo, freq)
    espectro = espectro[:, :160]                            # hasta 5 kHz: donde está la voz
    db = 20 * np.log10(espectro + 1e-6)
    db = (db - (db.max() - 70)) / 70                        # 70 dB de rango visible
    spec = color(db.T[::-1])                                # frecuencias graves abajo
    spec = np.repeat(spec, 2, axis=0)                       # 320 px de alto

    ancho = spec.shape[1]
    vol = np.zeros((80, ancho, 3), np.uint8) + 25
    for x in range(ancho):
        trozo = audio[x * hop:x * hop + n_fft]
        pico = float(np.max(np.abs(trozo))) if len(trozo) else 0
        h = int(min(pico, 1) * 78)
        vol[80 - h:, x] = (220, 40, 40) if pico >= 0.99 else (90, 200, 90)   # rojo = saturado

    img = np.vstack([vol, np.zeros((4, ancho, 3), np.uint8), spec])
    for t, col in ((inicio_marca, (0, 255, 0)), (fin_marca, (0, 255, 0))):
        x = int(t * SAMPLERATE / hop)
        if 0 <= x < ancho:
            img[:, max(0, x - 1):x + 1] = col
    guardar_png(ruta, img)


# ---------- Ubicar los errores ----------
def palabras_con_tiempo(modelo, audio):
    """Transcribe con tiempos por palabra; devuelve [(palabra normalizada, inicio, fin), ...]."""
    segs, _ = modelo.transcribe(audio, word_timestamps=True, hotwords=cargar_hotwords(modelo),
                                initial_prompt=cargar_estilo(), **OPCIONES)
    lista = []
    for s in segs:
        for w in s.words:
            for token in normalizar(w.word):    # "342" -> "trescientos cuarenta y dos": mismo tiempo
                lista.append((token, w.start, w.end))
    return lista


def errores(obtenido, referencia):
    """Alinea con difflib y devuelve cada diferencia con su tiempo aproximado."""
    a = [p for p, _, _ in obtenido]
    b = normalizar(referencia)
    lista = []
    for op, b1, b2, a1, a2 in difflib.SequenceMatcher(None, b, a, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        # Tiempo: el de las palabras transcriptas en ese lugar. Si Whisper no escribió nada ahí
        # (la palabra faltó), el hueco entre la palabra anterior y la siguiente.
        if a2 > a1:
            inicio, fin = obtenido[a1][1], obtenido[a2 - 1][2]
        else:
            inicio = obtenido[a1 - 1][2] if a1 > 0 else 0.0
            fin = obtenido[a1][1] if a1 < len(obtenido) else inicio
        lista.append({"dijo": " ".join(b[b1:b2]) or "(nada)", "salio": " ".join(a[a1:a2]) or "(nada)",
                      "contexto": " ".join(b[max(0, b1 - 3):b2 + 3]), "inicio": inicio, "fin": max(fin, inicio)})
    return lista


def transcribir_pedazo(modelo, pedazo, estilo=True, hotwords=True):
    segs, _ = modelo.transcribe(pedazo, hotwords=cargar_hotwords(modelo) if hotwords else None,
                                initial_prompt=cargar_estilo() if estilo else None, **OPCIONES)
    return " ".join(normalizar(" ".join(s.text for s in segs)))


if __name__ == "__main__":
    archivo, guion = sys.argv[1], sys.argv[2]
    with open(guion, encoding="utf-8") as f:
        referencia = " ".join(l.strip() for l in f if l.strip())
    audio = cargar_wav(archivo)
    carpeta = "diag_" + os.path.splitext(os.path.basename(archivo))[0]
    os.makedirs(carpeta, exist_ok=True)

    # Un solo modelo cargado a la vez: primero todo con turbo, después se libera turbo y recién ahí
    # se carga large-v3 (antes estaban los dos en memoria al mismo tiempo).
    import gc
    import procesamiento
    turbo = obtener_modelo()
    print("Ubicando las palabras...")
    lista = errores(palabras_con_tiempo(turbo, audio), referencia)
    print(f"{len(lista)} diferencias. Transcribiendo los pedazos con turbo...")

    pedazos, variantes = [], []
    for n, e in enumerate(lista, 1):
        a = max(0, int((e["inicio"] - CONTEXTO_S) * SAMPLERATE))
        b = min(len(audio), int((e["fin"] + CONTEXTO_S) * SAMPLERATE))
        pedazo = audio[a:b]
        pedazos.append(pedazo)
        write(os.path.join(carpeta, f"error_{n:02}.wav"), SAMPLERATE, pedazo)
        imagen(pedazo, e["inicio"] - a / SAMPLERATE, e["fin"] - a / SAMPLERATE,
               os.path.join(carpeta, f"error_{n:02}.png"))
        # ¿El estilo empuja el error?
        variantes.append({"turbo (actual)": transcribir_pedazo(turbo, pedazo),
                          "turbo sin estilo": transcribir_pedazo(turbo, pedazo, estilo=False)})

    print("Liberando turbo y cargando large-v3...")
    del turbo
    procesamiento._modelo = None
    gc.collect()
    procesamiento.MODELO = "large-v3"
    large = crear_modelo()
    procesamiento.MODELO = MODELO
    # ¿Un modelo más grande lo distingue?
    for n, pedazo in enumerate(pedazos):
        variantes[n]["large-v3 sin estilo"] = transcribir_pedazo(large, pedazo, estilo=False)

    lineas = [f"Audio: {archivo} | Guion: {guion} | {len(lista)} diferencias\n"]
    for n, e in enumerate(lista, 1):
        pico = float(np.max(np.abs(audio[int(e["inicio"] * SAMPLERATE):int(e["fin"] * SAMPLERATE) + 1])))
        lineas.append(f"error_{n:02}  {e['inicio']:6.1f}-{e['fin']:.1f} s  dijo '{e['dijo']}'  salió '{e['salio']}'"
                      f"  (pico {pico:.2f}{' SATURADO' if pico >= 0.99 else ''})")
        lineas.append(f"    contexto: ...{e['contexto']}...")
        for nombre, texto in variantes[n - 1].items():
            acierta = all(p in texto.split() for p in e["dijo"].split()) if e["dijo"] != "(nada)" else \
                      not any(p in texto.split() for p in e["salio"].split())
            lineas.append(f"    {'OK ' if acierta else '   '}{nombre:30} {texto}")
        print("\n".join(lineas[-5:]), flush=True)

    with open(os.path.join(carpeta, "resumen.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    print(f"\nListo: {carpeta}/resumen.txt, más un .wav y un .png por error.")
