"""
analisis_audio.py - estadísticas, espectrograma y análisis de errores de una grabación

Lo usan grabar_y_analizar.py (solo graba y analiza) y transcribir3.py (además cruza cada palabra
errada con el audio). No usa el modelo y no necesita librerías nuevas: numpy y lo que trae Python.

- estadisticas(audio): duración, voz/silencio, volumen, picos, saturación, ruido de fondo,
  relación señal/ruido, pausas.
- espectrograma(audio, ruta, ...): imagen de TODA la grabación. Arriba el volumen (rojo donde
  satura), abajo el espectrograma (más brillante = más energía; abajo los graves, arriba los agudos,
  hasta 5 kHz que es donde está la voz). Líneas celestes = cortes de ventana; magenta = errores.
- analizar_errores(...): por cada palabra errada, qué pasaba en el audio en ese momento y una
  causa probable.
"""

import difflib

import numpy as np

from diagnostico import color, guardar_png, imagen
from procesamiento import SAMPLERATE
from wer import normalizar

BLOQUE = 1024                       # 64 ms, igual que el micrófono del asistente
UMBRAL_VOZ = 0.015                  # igual que grabacion.py
SATURADO = 0.99


def db(x):
    return 20 * np.log10(max(float(x), 1e-6))


def rms_por_bloque(audio):
    n = len(audio) // BLOQUE
    if n == 0:
        return np.array([0.0])
    return np.sqrt(np.mean(audio[:n * BLOQUE].reshape(n, BLOQUE) ** 2, axis=1))


def estadisticas(audio):
    """Números para saber si la grabación es buena para transcribir."""
    seg = BLOQUE / SAMPLERATE
    rms = rms_por_bloque(audio)
    voz = rms >= UMBRAL_VOZ
    saturadas = np.abs(audio) >= SATURADO
    # Tramos de 0.1 s con alguna muestra saturada
    tramo = SAMPLERATE // 10
    tramos_sat = [i * 0.1 for i in range(len(audio) // tramo) if saturadas[i * tramo:(i + 1) * tramo].any()]
    # Pausas: silencios de 0.4 s o más entre voz
    pausas, actual = [], 0
    for v in voz:
        if not v:
            actual += 1
        else:
            if actual * seg >= 0.4:
                pausas.append(actual * seg)
            actual = 0
    ruido = np.percentile(rms, 10)
    nivel_voz = np.median(rms[voz]) if voz.any() else 0.0
    return {
        "duracion_s": len(audio) / SAMPLERATE,
        "voz_s": float(voz.sum() * seg),
        "silencio_s": float((~voz).sum() * seg),
        "pico": float(np.max(np.abs(audio))) if len(audio) else 0.0,
        "voz_dbfs": db(nivel_voz),
        "ruido_dbfs": db(ruido),
        "senal_ruido_db": db(nivel_voz) - db(ruido),
        "muestras_saturadas": int(saturadas.sum()),
        "pct_voz_saturada": float(saturadas.sum() / max((np.abs(audio) > 0.02).sum(), 1) * 100),
        "tramos_saturados": tramos_sat,
        "pausas": len(pausas),
        "pausa_media_s": float(np.mean(pausas)) if pausas else 0.0,
        "pausa_max_s": float(max(pausas)) if pausas else 0.0,
        "dc_offset": float(np.mean(audio)) if len(audio) else 0.0,
    }


def texto_estadisticas(e):
    def evaluar():
        avisos = []
        if e["tramos_saturados"]:
            avisos.append(f"SATURA en {len(e['tramos_saturados'])} lugares: bajar el volumen de entrada "
                          f"(.\\setup.ps1 -VolumenMicrofono 65) o hablar más lejos")
        if e["voz_dbfs"] < -35:
            avisos.append("la voz está baja: subir el volumen de entrada o acercarse")
        if e["senal_ruido_db"] < 20:
            avisos.append("mucho ruido de fondo para la voz que hay")
        if abs(e["dc_offset"]) > 0.01:
            avisos.append("el micrófono tiene un desplazamiento de continua (raro; revisar el micrófono)")
        return avisos or ["la grabación se ve bien para transcribir"]
    lineas = [
        f"Duración: {e['duracion_s']:.1f} s  (voz {e['voz_s']:.1f} s, silencio {e['silencio_s']:.1f} s)",
        f"Volumen de la voz: {e['voz_dbfs']:.1f} dBFS  |  ruido de fondo: {e['ruido_dbfs']:.1f} dBFS  |  "
        f"señal/ruido: {e['senal_ruido_db']:.1f} dB",
        f"Pico: {e['pico']:.2f}  |  muestras saturadas: {e['muestras_saturadas']} "
        f"({e['pct_voz_saturada']:.2f}% de la voz)  |  tramos de 0.1 s con saturación: {len(e['tramos_saturados'])}",
        f"Pausas de 0.4 s o más: {e['pausas']} (media {e['pausa_media_s']:.1f} s, máxima {e['pausa_max_s']:.1f} s)",
    ]
    if e["tramos_saturados"]:
        lineas.append("Satura en (s): " + ", ".join(f"{t:.1f}" for t in e["tramos_saturados"][:30])
                      + (" ..." if len(e["tramos_saturados"]) > 30 else ""))
    lineas.append("Evaluación: " + "; ".join(evaluar()))
    return "\n".join(lineas)


def espectrograma(audio, ruta, cortes=(), errores=(), columnas_por_s=25, alto=320):
    """Imagen de toda la grabación. errores: lista de (inicio_s, fin_s)."""
    hop = SAMPLERATE // columnas_por_s                      # 640 muestras = 40 ms por columna
    n_fft = 512
    cuadros = [audio[i:i + n_fft] for i in range(0, max(len(audio) - n_fft, 1), hop)]
    cuadros = [c for c in cuadros if len(c) == n_fft] or [np.zeros(n_fft, np.float32)]
    espectro = np.abs(np.fft.rfft(np.array(cuadros) * np.hanning(n_fft), axis=1))[:, :160]   # hasta 5 kHz
    nivel = 20 * np.log10(espectro + 1e-6)
    nivel = (nivel - (nivel.max() - 70)) / 70
    spec = np.repeat(color(nivel.T[::-1]), alto // 160, axis=0)
    ancho = spec.shape[1]

    vol = np.zeros((80, ancho, 3), np.uint8) + 25
    for x in range(ancho):
        trozo = audio[x * hop:(x + 1) * hop]
        pico = float(np.max(np.abs(trozo))) if len(trozo) else 0.0
        h = int(min(pico, 1) * 78)
        vol[80 - h:, x] = (220, 40, 40) if pico >= SATURADO else (90, 200, 90)

    img = np.vstack([vol, np.zeros((4, ancho, 3), np.uint8), spec])
    # Marca de cada segundo (abajo, cada 5 s más larga), para poder ubicar tiempos
    for s in range(int(len(audio) / SAMPLERATE) + 1):
        x = s * columnas_por_s
        if x < ancho:
            img[-(12 if s % 5 == 0 else 5):, x] = (255, 255, 255)
    for t in cortes:
        x = int(t * columnas_por_s)
        if 0 <= x < ancho:
            img[:, x] = (0, 200, 255)                        # celeste: corte de ventana
    for a, b in errores:
        x1, x2 = int(a * columnas_por_s), max(int(b * columnas_por_s), int(a * columnas_por_s) + 1)
        img[:6, max(0, x1):min(ancho, x2 + 1)] = (255, 0, 255)   # magenta arriba: dónde hubo error
        for x in (x1, x2):
            if 0 <= x < ancho:
                img[84:, x] = (255, 0, 255)
    guardar_png(ruta, img)


def _tokens_con_tiempo(palabras):
    """[(inicio, fin, palabra, prob)] -> tokens normalizados con su tiempo (como en el WER)."""
    lista = []
    for a, b, w, p in palabras:
        for t in normalizar(w):
            lista.append((t, a, b, p))
    return lista


def analizar_errores(palabras, referencia, audio, cortes=()):
    """Cruza cada diferencia con el guion con lo que pasaba en el audio en ese momento."""
    tok = _tokens_con_tiempo(palabras)
    obtenido = [t for t, _, _, _ in tok]
    esperado = normalizar(referencia)
    rms = rms_por_bloque(audio)
    voz = rms >= UMBRAL_VOZ
    nivel_voz = np.median(rms[voz]) if voz.any() else 1e-6
    seg = BLOQUE / SAMPLERATE
    lista = []
    for op, b1, b2, a1, a2 in difflib.SequenceMatcher(None, esperado, obtenido, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if a2 > a1:
            ini, fin = tok[a1][1], tok[a2 - 1][2]
            prob = min(p for _, _, _, p in tok[a1:a2])
        else:   # la palabra falta: el hueco entre la anterior y la siguiente
            ini = tok[a1 - 1][2] if a1 > 0 else 0.0
            fin = tok[a1][1] if a1 < len(tok) else ini
            prob = None
        fin = max(fin, ini)
        trozo = audio[int(ini * SAMPLERATE):int(fin * SAMPLERATE) + 1]
        pico = float(np.max(np.abs(trozo))) if len(trozo) else 0.0
        nivel = float(np.sqrt(np.mean(trozo ** 2))) if len(trozo) else 0.0
        # Pausa antes: bloques en silencio justo antes del error
        i = int(ini / seg) - 1
        pausa = 0
        while i >= 0 and not voz[i]:
            pausa += 1; i -= 1
        pausa_s = pausa * seg
        corte_cerca = min((abs(c - ini) for c in cortes), default=99.0)
        # Causa probable (la primera que aplique, de la más concreta a la más general)
        if pico >= SATURADO:
            causa = "audio saturado justo ahí"
        elif corte_cerca < 0.6:
            causa = f"cae en un corte de ventana ({corte_cerca:.1f} s)"
        elif a2 == a1 and pausa_s > 1.0:
            causa = "se perdió una palabra al arrancar después de una pausa"
        elif nivel and db(nivel) < db(nivel_voz) - 12:
            causa = "volumen bajo en esa palabra"
        elif prob is not None and prob < 0.5:
            causa = "el modelo dudó (confianza baja): audio limpio pero ambiguo"
        elif ini < 0.5 or pausa_s > 0.8:
            causa = "inicio de comando (poco contexto para el modelo)"
        else:
            causa = "error del modelo con audio limpio"
        lista.append({
            "dijo": " ".join(esperado[b1:b2]) or "(nada)",
            "salio": " ".join(obtenido[a1:a2]) or "(nada)",
            "contexto": " ".join(esperado[max(0, b1 - 3):b2 + 3]),
            "inicio": ini, "fin": fin, "pico": pico,
            "nivel_rel_db": (db(nivel) - db(nivel_voz)) if nivel else None,
            "pausa_antes_s": pausa_s, "corte_cerca_s": corte_cerca, "prob": prob, "causa": causa,
        })
    return lista


def recortes_de_errores(audio, errores, carpeta, contexto_s=1.5):
    """Un .png (y un .wav para escuchar) por error, como diagnostico.py."""
    import os
    from scipy.io.wavfile import write
    os.makedirs(carpeta, exist_ok=True)
    for n, e in enumerate(errores, 1):
        a = max(0, int((e["inicio"] - contexto_s) * SAMPLERATE))
        b = min(len(audio), int((e["fin"] + contexto_s) * SAMPLERATE))
        write(os.path.join(carpeta, f"error_{n:02}.wav"), SAMPLERATE, audio[a:b])
        imagen(audio[a:b], e["inicio"] - a / SAMPLERATE, e["fin"] - a / SAMPLERATE,
               os.path.join(carpeta, f"error_{n:02}.png"))
