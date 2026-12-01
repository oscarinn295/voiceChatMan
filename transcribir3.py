"""
transcribir3.py - transcribir2.py + análisis del audio de cada error

Hereda todo de transcribir2.py (el asistente: ESPACIO, hablás, transcribe mientras hablás; compara
contra el mismo guion; WER crudo, sin correcciones) y además, por cada toma, genera:

    2026-11-30/07-52-10.wav                  el audio
    2026-11-30/07-52-10.txt                  lo que transcribió
    2026-11-30/prueba_07-52-10.txt           WER + estadísticas del audio + análisis de cada error
    2026-11-30/prueba_07-52-10.png           espectrograma de toda la toma (errores en magenta,
                                             cortes de ventana en celeste, saturación en rojo)
    2026-11-30/prueba_07-52-10/error_NN.png  imagen de cada error (y error_NN.wav para escucharlo)

El análisis cruza cada palabra errada con el audio de ese momento: si satura, si cae en un corte de
ventana, si es el arranque de un comando, si el volumen es bajo, cuánta confianza tenía el modelo,
y da una causa probable.

Para ubicar cada palabra en el audio, el asistente le pide a Whisper el tiempo de cada palabra
(PALABRAS_CON_TIEMPO): cuesta ~4% más de tiempo de transcripción, por eso solo se prende acá.

Uso:  python transcribir3.py          (compara contra el guion de transcribir2.GUION)
"""

import os

import transcribir1
import transcribir2
from analisis_audio import (analizar_errores, espectrograma, estadisticas, recortes_de_errores,
                            texto_estadisticas)
from correcciones import aplicar_correcciones
from procesamiento import cargar_wav
from wer import diferencias, normalizar, wer


def analizar(resultado):
    referencia = transcribir2.cargar_guion()
    texto = resultado["texto"]
    error = wer(texto, referencia)
    faltan, sobran = diferencias(texto, referencia)
    palabras_ref = len(normalizar(referencia))
    error_corr = wer(aplicar_correcciones(texto), referencia)

    audio = cargar_wav(resultado["ruta_wav"])
    stats = estadisticas(audio)
    errores = analizar_errores(resultado["palabras"], referencia, audio, resultado["cortes"])

    base = os.path.join(resultado["carpeta"], f"prueba_{resultado['nombre']}")
    espectrograma(audio, base + ".png", cortes=resultado["cortes"],
                  errores=[(e["inicio"], e["fin"]) for e in errores])
    recortes_de_errores(audio, errores, base)

    # Resumen de causas
    causas = {}
    for e in errores:
        causas[e["causa"]] = causas.get(e["causa"], 0) + 1

    lineas = [
        f"Audio: {resultado['ruta_wav']}",
        f"Guion: {os.path.basename(transcribir2.GUION)}",
        f"Duración: {resultado['duracion_s']:.1f} s en {resultado['ventanas']} ventana(s); "
        f"cortes en: {', '.join(f'{c:.1f}' for c in resultado['cortes']) or '-'} s",
        f"Espera después de callarte: {resultado['espera_s']:.1f} s",
        "",
        "=== WER ===",
        f"WER crudo (sin correcciones): {error * 100:.1f}%  "
        f"({round(error * palabras_ref)} errores en {palabras_ref} palabras)",
        f"Con correcciones daría: {error_corr * 100:.1f}% (solo como dato)",
        f"Faltan (o salieron distinto): {faltan or '-'}",
        f"Sobran (o salieron en su lugar): {sobran or '-'}",
        "",
        "=== AUDIO ===",
        texto_estadisticas(stats),
        "",
        "=== ANÁLISIS DE CADA ERROR ===",
        "(imagen y audio de cada uno en la carpeta " + os.path.basename(base) + "\\)",
    ]
    for n, e in enumerate(errores, 1):
        nivel = f"{e['nivel_rel_db']:+.0f} dB respecto de la voz" if e["nivel_rel_db"] is not None else "-"
        prob = f"{e['prob']:.2f}" if e["prob"] is not None else "-"
        lineas += [
            f"error_{n:02}  {e['inicio']:6.1f}-{e['fin']:.1f} s   dijo '{e['dijo']}'  ->  salió '{e['salio']}'",
            f"    contexto: ...{e['contexto']}...",
            f"    pico {e['pico']:.2f}{' (SATURADO)' if e['pico'] >= 0.99 else ''} | volumen {nivel} | "
            f"pausa antes {e['pausa_antes_s']:.1f} s | corte de ventana a {e['corte_cerca_s']:.1f} s | "
            f"confianza del modelo {prob}",
            f"    causa probable: {e['causa']}",
        ]
    lineas += ["", "=== RESUMEN DE CAUSAS ==="]
    lineas += [f"  {n:2}  {c}" for c, n in sorted(causas.items(), key=lambda x: -x[1])] or ["  (sin errores)"]
    lineas += ["", f"Referencia:\n{referencia}", "", f"Transcripción:\n{texto}"]

    with open(base + ".txt", "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")

    print(f"\nWER: {error * 100:.1f}%  ({round(error * palabras_ref)} errores)")
    for c, n in sorted(causas.items(), key=lambda x: -x[1]):
        print(f"  {n:2}  {c}")
    print(f"Reporte: {base}.txt  (+ {os.path.basename(base)}.png y la carpeta {os.path.basename(base)}\\)")


if __name__ == "__main__":
    transcribir1.USAR_CORRECCIONES = transcribir2.USAR_CORRECCIONES   # igual que transcribir2: crudo
    transcribir1.PALABRAS_CON_TIEMPO = True
    transcribir1.main(al_terminar=analizar)
