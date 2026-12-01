"""
transcribir2.py - el mismo asistente de transcribir1.py, pero para debugging: calcula el WER

Es exactamente transcribir1.py (ESPACIO, hablás, transcribe mientras hablás, guarda .wav y .txt),
y además, después de cada grabación, compara lo transcripto con el guion y guarda el resultado:

    2026-11-29/18-52-07.wav            el audio
    2026-11-29/18-52-07.txt            lo que transcribió
    2026-11-29/wer_18-52-07.txt        WER, palabras que faltan y sobran, tiempos

Para probar: leé el guion en voz alta, de corrido, con pausas normales entre comandos.
La grabación termina recién con 5 segundos de silencio.

USAR_CORRECCIONES = False: mide el WER "crudo" del modelo, sin correcciones.json (el estilo y los
hotwords sí se usan, porque van adentro de Whisper). El reporte muestra además cuánto daría el
mismo texto con las correcciones aplicadas, solo como dato.

Uso:  python transcribir2.py      -> compara contra guion9.txt
(para usar otro guion, cambiá GUION acá abajo)
"""

import os

import transcribir1
from correcciones import aplicar_correcciones
from wer import diferencias, normalizar, wer

CARPETA = os.path.dirname(os.path.abspath(__file__))
# El guion se puede elegir con la variable GUION (por ejemplo GUION=guion11.txt para la voz nueva).
GUION = os.path.join(CARPETA, os.environ.get("GUION", "guion9.txt"))
USAR_CORRECCIONES = False


def cargar_guion():
    # Cada línea del guion es un comando; para comparar los juntamos en un solo texto
    with open(GUION, encoding="utf-8") as f:
        return " ".join(linea.strip() for linea in f if linea.strip())


def calcular_wer(resultado):
    referencia = cargar_guion()
    texto = resultado["texto"]
    error = wer(texto, referencia)
    faltan, sobran = diferencias(texto, referencia)
    palabras = len(normalizar(referencia))

    # Solo como dato: el mismo texto con las correcciones aplicadas
    if USAR_CORRECCIONES:
        linea_correcciones = "Correcciones: aplicadas"
    else:
        error_corr = wer(aplicar_correcciones(texto), referencia)
        linea_correcciones = (f"Correcciones: NO aplicadas (con correcciones daría "
                              f"{error_corr * 100:.1f}%, solo como dato)")

    reporte = (
        f"Audio: {resultado['ruta_wav']}\n"
        f"Duración: {resultado['duracion_s']:.1f} s en {resultado['ventanas']} ventana(s)\n"
        f"Espera después de callarte: {resultado['espera_s']:.1f} s\n"
        f"{linea_correcciones}\n"
        f"\n"
        f"WER: {error * 100:.1f}%  ({round(error * palabras)} errores en {palabras} palabras)\n"
        f"Faltan (o salieron distinto): {faltan or '-'}\n"
        f"Sobran (o salieron en su lugar): {sobran or '-'}\n"
        f"\n"
        f"Referencia ({os.path.basename(GUION)}):\n{referencia}\n"
        f"\n"
        f"Transcripción:\n{texto}\n"
    )
    ruta = os.path.join(resultado["carpeta"], f"wer_{resultado['nombre']}.txt")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(reporte)

    print(f"\nWER: {error * 100:.1f}%  faltan={faltan or '-'}  sobran={sobran or '-'}")
    print(linea_correcciones)
    print(f"Reporte: {ruta}")


if __name__ == "__main__":
    transcribir1.USAR_CORRECCIONES = USAR_CORRECCIONES
    transcribir1.main(al_terminar=calcular_wer)
