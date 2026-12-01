"""
procesamiento.py - transcribir audio con faster-whisper (solo CPU)

Un par de conceptos antes de arrancar:

- Whisper quiere el audio en un formato bien concreto: mono, 16000 Hz y float32 (entre -1.0 y 1.0).
  Es justo lo que graba grabar2() en grabacion.py, así que esos audios entran directo.
- El modelo es lo pesado: cargarlo tarda varios segundos y ocupa RAM (~1.1 GB el large-v3-turbo).
  Por eso se carga UNA sola vez y después se reutiliza para todos los audios.
  La primera vez, además, se descarga de internet (~1.6 GB) y queda guardado en la PC.
- compute_type="int8": el modelo hace las cuentas con números enteros chiquitos en vez de decimales.
  En CPU es lo más rápido y la diferencia de calidad casi no se nota.
- VAD (vad_filter=True): detecta los silencios y los saltea. Menos audio que procesar = más rápido.
  Además es imprescindible: sin VAD, en el benchmark turbo inventó "1 1 1 1..." en un silencio.
- beam_size: cuántas "versiones" de la frase evalúa en paralelo antes de elegir la mejor.
  En el benchmark, beam 5 y 10 dieron exactamente el mismo texto que beam 1 y tardaron más,
  así que usamos 1.

Configuración elegida con bench.py (detalle en la sección 7 de use-faster-whisper.md):
large-v3-turbo, int8, 10 hilos, beam 1, VAD, prioridad baja, hotwords desde hotwords.json.
Resultados:
- "Tres tristes tigres..." (29.1 s): ~12 s de procesamiento, 1 palabra errada de 43 (WER 2.3%).
- prueba3.wav, comandos con nombres (26.0 s): ~12 s, WER 11.1% sin hotwords -> 0% con hotwords.
- prueba4.wav, comandos largos (39.5 s, 2 ventanas): ~23 s, WER 3.0% (66 de 67 palabras bien;
  el único error es "retirarlo tuyo" por "retirar lo tuyo", que suena igual).
  Con transcribir1.py, que transcribe mientras grabás, el texto está listo ~11 s después de callarte.

Uso:
  python procesamiento.py               -> transcribe prueba3.wav
  python procesamiento.py otro.wav      -> transcribe el archivo que le digas
Si existe un .txt con el mismo nombre que el audio, también calcula el WER (ver wer.py).
"""

import os
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")   # aviso de Windows, no afecta

import time

import numpy as np
import psutil
from faster_whisper import WhisperModel
from scipy.io.wavfile import read
from scipy.signal import resample_poly

SAMPLERATE = 16000   # lo mismo que en grabacion.py
MODELO = "large-v3-turbo"
CPU_THREADS = 10     # medido: 10 es lo más rápido; con 12 no mejora y así quedan 2 hilos libres


"""
Cargar el modelo, una sola vez.

La primera vez que alguien pide el modelo, lo cargamos y lo guardamos en _modelo.
Las siguientes veces devolvemos el mismo, sin volver a cargarlo.
Así, si otro script importa este archivo solo para usar cargar_wav (como bench.py),
no paga los segundos de carga ni la RAM del modelo.
"""
_modelo = None

def crear_modelo():
    """Carga un modelo nuevo. transcribir1.py lo usa para tener un segundo modelo en paralelo."""
    # Prioridad baja: el script usa toda la CPU que esté libre, pero si otro programa la
    # necesita, Windows le da prioridad a ese. Así transcribimos a fondo sin que la PC se cuelgue.
    # (Medido: con prioridad normal tarda lo mismo, así que no perdemos nada.)
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    print(f"Cargando el modelo {MODELO}...")
    modelo = WhisperModel(MODELO, device="cpu", compute_type="int8", cpu_threads=CPU_THREADS)
    print("Modelo listo.")
    return modelo

def obtener_modelo():
    global _modelo
    if _modelo is None:
        _modelo = crear_modelo()
    return _modelo


"""
Leer un .wav y dejarlo en el formato que quiere Whisper.

scipy nos devuelve el samplerate y el array de números, igual que lo guardamos en grabacion.py.
Pero un .wav puede venir de distintas formas, así que lo acomodamos:
- Si es estéreo (como el de grabar1), promediamos los 2 canales y queda mono.
- Si es int16 (enteros de -32768 a 32767), lo dividimos por 32768 y queda entre -1.0 y 1.0.
- Si no está a 16000 Hz (por ejemplo una grabación vieja a 44100 Hz), lo convertimos.
  resample_poly recalcula el audio a la nueva frecuencia sin que cambie cómo suena.

Ojo: no usamos decode_audio() de faster-whisper ni le pasamos la ruta del archivo a transcribe(),
porque con la versión instalada de av (19) falla. Siempre le pasamos el array ya cargado.
"""
def cargar_wav(filename):
    samplerate, audio = read(filename)

    if audio.ndim == 2:          # forma (frames, canales) -> estéreo
        audio = audio.mean(axis=1)

    if audio.dtype == np.int16:
        audio = audio / 32768.0

    audio = audio.astype(np.float32)

    if samplerate != SAMPLERATE:
        audio = resample_poly(audio, SAMPLERATE, samplerate).astype(np.float32)

    return audio


"""
Hotwords: las palabras que Whisper tiene que reconocer bien (nombres, grupos, lugares).

Las guardamos en hotwords.json, separadas por categoría para que sea fácil de editar.
Acá las juntamos todas en un solo texto, "Paola, Pao, Cacho, ...", que es lo que pide faster-whisper.
Se pasan en cada ventana de 30 s y no obligan al modelo: lo inclinan hacia esas palabras.

Medido: con "Paola, Pao, Industrial Frigochaco, portería" el WER de prueba3.wav bajó de 11.1% a 0%
(sin hotwords salía "Paula", "Pau", "Frigo Chaco") y no tardó más.

El archivo se lee cada vez que transcribimos, así que si lo editás no hace falta reiniciar nada.
Límite: faster-whisper usa como mucho ~223 tokens de hotwords y corta el resto, por eso avisamos.
"""
import json

ARCHIVO_HOTWORDS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hotwords.json")
LIMITE_TOKENS_HOTWORDS = 223

def cargar_hotwords(modelo=None):
    # modelo: si otro script ya tiene su propio modelo cargado (como bench.py), lo usamos para
    # contar tokens y así no cargamos otro. Si no, usamos el de este archivo.
    # modelo=False: no contar tokens (para no cargar un modelo solo para eso).
    if not os.path.exists(ARCHIVO_HOTWORDS):
        return None
    with open(ARCHIVO_HOTWORDS, encoding="utf-8") as f:
        datos = json.load(f)
    palabras = []
    for clave, lista in datos.items():
        if not clave.startswith("_"):      # "_ayuda" y similares son comentarios
            palabras.extend(lista)
    if not palabras:
        return None
    texto = ", ".join(palabras)

    if modelo is False:
        return texto

    # Contamos los tokens con el mismo tokenizer del modelo, para avisar si nos pasamos
    tokens = len((modelo or obtener_modelo()).hf_tokenizer.encode(" " + texto).ids)
    if tokens >= LIMITE_TOKENS_HOTWORDS:
        print(f"Ojo: los hotwords tienen {tokens} tokens y el límite es ~{LIMITE_TOKENS_HOTWORDS}. "
              "Lo que sobra se corta.")
    return texto


"""
Transcribir: le pasamos el array y nos devuelve el texto.

transcribe() devuelve "segments", que son los pedacitos de texto con su tiempo de inicio y fin.
Ojo: segments es un generador, o sea que la transcripción de verdad recién pasa cuando
recorremos los segmentos en el for. Antes de eso no hizo nada todavía.
"""
"""
contexto (opcional, lo usa transcribir1.py al transcribir por ventanas): texto de lo que se dijo
antes (las ventanas anteriores). Va como initial_prompt, así Whisper sabe de qué venía la cosa y
mantiene la continuidad entre ventanas.

Probamos también chunk_length (achicar la ventana de 30 s para audios cortos) y no sirve: un
comando de 2 s tardó ~11 s con 30, 20, 15 y 10. faster-whisper igual rellena cada ventana hasta 30 s
antes de pasársela al encoder, que es lo que más tarda.
"""
"""
modelo (opcional): con qué modelo transcribir. Si no se pasa, el de obtener_modelo().
mostrar: si imprime cada segmento. transcribir1.py lo apaga porque transcribe varias ventanas a la
vez y los prints se mezclarían.
"""
"""
Estilo (estilo.txt): una frase de ejemplo escrita como hablamos ("Llamá a Juaneli. Escribile a
portería..."). Va adelante del initial_prompt, así Whisper ve cómo se escribe el voseo y no lo
"corrige" a la forma neutra. Medido con el guion 2: WER 9.7% -> 3.7%.
Ojo: NO poner verbos sueltos en los hotwords; eso hizo que el modelo entrara en loop (21.8%).

Correcciones (correcciones.json, ver correcciones.py): reglas para errores que Whisper repite
siempre igual ("reenviarle a" -> "reenviale a"). Se aplican al texto final.
Medido con el guion 2: estilo + correcciones = WER 2.2%.

Los dos archivos se leen en cada transcripción: se pueden editar sin reiniciar nada.
"""
from correcciones import aplicar_correcciones

ARCHIVO_ESTILO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "estilo.txt")

def cargar_estilo():
    if not os.path.exists(ARCHIVO_ESTILO):
        return ""
    with open(ARCHIVO_ESTILO, encoding="utf-8") as f:
        return f.read().strip()


def transcribir(audio, contexto=None, modelo=None, mostrar=True, corregir=True, palabras=None):
    # corregir=False: sin correcciones.json (para medir el WER "crudo" del modelo)
    # palabras: si se pasa una lista, se le agregan las palabras con su tiempo y la confianza del
    #   modelo: (inicio_s, fin_s, palabra, probabilidad). Lo usa transcribir3.py para cruzar cada
    #   error con el audio. Cuesta ~4% más de tiempo, por eso es opcional.
    modelo = modelo or obtener_modelo()
    # initial_prompt = estilo + lo que se dijo antes (si hay). El estilo va primero para que el
    # contexto, que es lo más reciente, quede pegado al audio nuevo.
    prompt = " ".join(p for p in (cargar_estilo(), contexto) if p) or None
    segments, info = modelo.transcribe(audio, language="es", beam_size=1, vad_filter=True,
                                       hotwords=cargar_hotwords(modelo), initial_prompt=prompt,
                                       word_timestamps=palabras is not None)
    lineas = []
    for s in segments:
        if palabras is not None:
            palabras.extend((w.start, w.end, w.word, w.probability) for w in (s.words or []))
        texto = aplicar_correcciones(s.text.strip()) if corregir else s.text.strip()
        if mostrar:
            print(f"[{s.start:6.1f}s -> {s.end:6.1f}s] {texto}")
        lineas.append(texto)
    return "\n".join(lineas)


# Esto corre solo si ejecutamos el archivo directamente (python procesamiento.py),
# no cuando lo importamos desde otro script.
if __name__ == "__main__":
    import sys
    from wer import cargar_referencia, diferencias, wer

    archivo = sys.argv[1] if len(sys.argv) > 1 else "prueba3.wav"
    audio = cargar_wav(archivo)
    duracion = len(audio) / SAMPLERATE
    obtener_modelo()   # cargamos antes de medir, así el tiempo es solo el de transcribir
    print(f"Hotwords: {cargar_hotwords() or '(ninguno)'}")
    print(f"{archivo}: {duracion:.1f} segundos. Transcribiendo...")

    inicio = time.perf_counter()
    texto = transcribir(audio)
    demora = time.perf_counter() - inicio

    # Factor de tiempo real: menos de 1 = tardó menos de lo que dura el audio
    print(f"Tardó {demora:.1f} s (factor tiempo real: {demora / duracion:.2f})")

    # Si hay un .txt con lo que se dijo de verdad, vemos qué tan fiel fue
    referencia = cargar_referencia(archivo)
    if referencia:
        faltan, sobran = diferencias(texto, referencia)
        print(f"WER: {wer(texto, referencia) * 100:.1f}%  (faltan: {faltan or '-'}, sobran: {sobran or '-'})")

    with open("transcripcion.txt", "w", encoding="utf-8") as f:
        f.write(texto + "\n")
    print("Guardado en transcripcion.txt")

    # Si querés transcribir directo lo que grabás, sin pasar por el .wav:
    #   from grabacion import grabar2
    #   print(transcribir(grabar2()))
