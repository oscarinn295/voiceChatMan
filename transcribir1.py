"""
transcribir1.py - asistente: apretás ESPACIO, hablás, y transcribe mientras hablás

Qué hace:
1. Inicializa todo UNA sola vez: carga 2 modelos de Whisper y los hotwords, mide el ruido de fondo
   y pregraba las frases de la voz ("te escucho", "¿En qué te puedo ayudar?").
2. Dice "¿En qué te puedo ayudar?".
3. Espera a que apretes ESPACIO (ESC para salir).
4. Dice "te escucho" y empieza a grabar.
5. Graba por ventanas de ~30 s (grabar4() de grabacion.py). Cada ventana que se completa se
   transcribe en segundo plano MIENTRAS seguís hablando, y el .wav se va guardando por ventanas.
6. A los 2 s de silencio empieza a transcribir la última ventana "por adelantado".
   Si a los 5 s seguís callado, la grabación termina y ese adelanto ya lleva 3 s de ventaja.
   Si volviste a hablar, se descarta y sigue normal.
7. Junta todo y guarda en la carpeta de hoy:  2026-11-29/18-52-07.wav  y  2026-11-29/18-52-07.txt
8. Vuelve al paso 3. Los modelos ya están cargados, así que cada vuelta es rápida.

Uso:  python transcribir1.py
(transcribir2.py usa este mismo asistente y además calcula el WER contra guion.txt)

Medido (2026-11-29) con prueba4.wav (39.5 s) simulando el micrófono a velocidad real, con la versión
de 1 modelo y sin adelanto: el texto estuvo listo 11.3 s después de callarte (todo junto al final
hubieran sido ~23 s), con la misma calidad (WER 3.0%).
Piso: una ventana tarda ~11 s, dure 2 o 30 s (el encoder procesa 30 s fijos).

Ojo: el .txt que guarda tiene el mismo nombre que el .wav. procesamiento.py y bench.py usan un .txt
con ese nombre como REFERENCIA para el WER, así que no los uses para medir estas grabaciones
(compararía la transcripción contra sí misma y siempre daría 0%).
"""

import msvcrt            # viene con Python en Windows: leer teclas sin tener que apretar Enter
import os
import queue
import subprocess
import tempfile
import threading
import time
import wave              # viene con Python: escribir .wav de a pedazos
import winsound          # viene con Python en Windows: reproducir un .wav
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import numpy as np

from grabacion import grabar4, medir_ruido
from procesamiento import SAMPLERATE, cargar_hotwords, crear_modelo, transcribir

# Las carpetas por fecha se crean al lado de este script, no donde estés parado en la terminal
CARPETA_BASE = os.path.dirname(os.path.abspath(__file__))

SILENCIO_PARA_CORTAR_S = 4.0    # segundos callado para dar por terminada la grabación (5 -> 4 en el piloto del 2026-11-30, pedido del usuario)
                                # (probamos 2 s: cortaba en medio del dictado, las pausas entre
                                # comandos llegan a 1.9-2.0 s)
ESPERA_INICIAL_S = 5.0          # margen para empezar a hablar después de "te escucho"
ADELANTO_S = 2.0                # a este silencio arranca la última ventana por adelantado (None = no)
                                # 2 s: más largo que una pausa normal entre comandos (hasta 1.9 s),
                                # así no se dispara en cada pausa y se descarta
ADELANTO_SOLO_CON_CPU_LIBRE = True   # el adelanto solo arranca si no hay otra transcripción corriendo
MAXIMO_GRABACION_S = 3600.0     # tope de seguridad: 1 hora
UMBRAL_MINIMO = 0.015           # nunca considerar "voz" algo más bajo que esto
CANTIDAD_MODELOS = 2            # 1 para la ventana normal + 1 libre para el adelanto o la última
CONTEXTO_VENTANAS = 0           # cuántas ventanas anteriores se pasan como contexto. 0 desde el
                                # 2026-11-30: en la batería, sin contexto dio menos errores en ajuste
                                # (10->9), validación (14->11) y control (8->7). Con contexto, un error
                                # de una ventana se arrastraba a la siguiente. Antes era 2.
CONTEXTO_MAX_CARACTERES = 300   # ~75-100 tokens: deja lugar a los hotwords y a lo que escribe Whisper
USAR_CORRECCIONES = True        # aplicar correcciones.json (transcribir2.py lo apaga para medir el WER crudo)
PALABRAS_CON_TIEMPO = False     # pedir el tiempo de cada palabra (~4% más lento; lo prende transcribir3.py)

TECLA_ESPACIO = " "
TECLA_ESC = "\x1b"


"""
La voz de Windows, pregrabada.

Windows trae un sintetizador de voz (SAPI) con voces en español: Sabina (México) y Helena (España).
Lo usamos con un VBScript cortito que corre con cscript, así no hay que instalar ninguna librería.

Como las frases son siempre las mismas, al inicializar las grabamos una vez a un .wav
(el VBScript, si le pasás una ruta, guarda la voz en ese archivo en vez de reproducirla).
Después solo reproducimos el .wav con winsound: no hay que esperar que arranque cscript.
Medido: decir "te escucho" en vivo tardaba ~2.5 s.

Elige la voz por idioma: 80A = español de México (Sabina); si no está, C0A = España (Helena).
"""
CARPETA_VOZ = os.path.join(tempfile.gettempdir(), "linkgestion_voz")
VBS_DECIR = os.path.join(CARPETA_VOZ, "decir.vbs")
CODIGO_VBS = (
    'Set v = CreateObject("SAPI.SpVoice")\n'
    'Set vs = v.GetVoices("Language=80A")\n'
    'If vs.Count = 0 Then Set vs = v.GetVoices("Language=C0A")\n'
    'If vs.Count > 0 Then Set v.Voice = vs.Item(0)\n'
    'If WScript.Arguments.Count > 1 Then\n'
    '  Set fs = CreateObject("SAPI.SpFileStream")\n'
    '  fs.Format.Type = 22\n'                       # 22 = 22 kHz, 16 bits, mono
    '  fs.Open WScript.Arguments(1), 3\n'           # 3 = crear para escribir
    '  Set v.AudioOutputStream = fs\n'
    '  v.Speak WScript.Arguments(0)\n'
    '  fs.Close\n'
    'Else\n'
    '  v.Speak WScript.Arguments(0)\n'
    'End If\n'
)
FRASES = {"ayuda": "¿En qué te puedo ayudar?", "escucho": "te escucho"}


def pregrabar_voz():
    os.makedirs(CARPETA_VOZ, exist_ok=True)
    with open(VBS_DECIR, "w", encoding="ascii") as f:
        f.write(CODIGO_VBS)
    for clave, frase in FRASES.items():
        subprocess.run(["cscript", "//nologo", VBS_DECIR, frase, os.path.join(CARPETA_VOZ, clave + ".wav")],
                       check=False)


def decir(clave):
    # SND_FILENAME: es un archivo. Sin SND_ASYNC, espera a que termine (así no grabamos la voz).
    winsound.PlaySound(os.path.join(CARPETA_VOZ, clave + ".wav"), winsound.SND_FILENAME)


"""
Los modelos.

¿Por qué 2? Una transcripción no se puede frenar a la mitad. Si arrancamos la última ventana por
adelantado y resulta que seguías hablando, ese trabajo queda ocupando un modelo ~11 s.
Con un segundo modelo libre, la ventana de verdad no tiene que esperar a ese trabajo inútil.
También ayuda cuando terminás de hablar justo después de un corte de ventana: la última arranca en
el modelo libre en vez de esperar a que termine la anterior.

Los modelos viven en una cola: el que necesita uno lo saca, transcribe y lo devuelve.
Cuando los dos trabajan a la vez se reparten la CPU (cada uno va más lento), pero pasa poco:
casi siempre trabaja uno solo.
"""
MODELOS = queue.Queue()


"""
Inicializar: todo lo lento o lo que se hace una sola vez.
"""
def inicializar():
    print("Inicializando...")
    pregrabar_voz()
    for _ in range(CANTIDAD_MODELOS):
        MODELOS.put(crear_modelo())
    print(f"Hotwords: {cargar_hotwords(MODELOS.queue[0]) or '(ninguno)'}")

    # Ruido de fondo: 1 segundo en silencio. El umbral de "voz" queda en 4 veces el ruido,
    # así en una habitación ruidosa no confunde el ruido con que estás hablando.
    print("Midiendo el ruido de fondo: 1 segundo de silencio, por favor...")
    ruido = medir_ruido(1.0)
    umbral = max(UMBRAL_MINIMO, ruido * 4)
    print(f"Ruido de fondo: {ruido:.4f}  ->  umbral de voz: {umbral:.4f}")
    return umbral


"""
Transcribir una ventana con el primer modelo libre.

El contexto es el texto de las 2 ventanas anteriores (los últimos 300 caracteres), así Whisper
mantiene la continuidad. Si todavía no terminaron (porque se están transcribiendo en paralelo),
usa lo que haya. Los 300 caracteres son a propósito: el contexto, los hotwords y lo que escribe
Whisper comparten un espacio de 448 tokens.
"""
class TextoConPalabras(str):
    """Un texto que además lleva sus palabras con tiempo (lo usa transcribir3.py).
    Se comporta como un str normal: se puede unir, imprimir, guardar."""
    palabras = ()


def transcribir_ventana(numero, audio, textos, etiqueta="ventana", inicio_s=0.0):
    # inicio_s: en qué segundo de la grabación empieza esta ventana (para ubicar cada palabra)
    anteriores = [textos[n] for n in range(numero - CONTEXTO_VENTANAS, numero) if n in textos]
    contexto = " ".join(anteriores)[-CONTEXTO_MAX_CARACTERES:] or None
    modelo = MODELOS.get()                   # espera hasta que haya un modelo libre
    try:
        inicio = time.perf_counter()
        palabras = [] if PALABRAS_CON_TIEMPO else None
        texto = transcribir(audio, contexto=contexto, modelo=modelo, mostrar=False,
                            corregir=USAR_CORRECCIONES, palabras=palabras)
        texto = TextoConPalabras(texto.replace("\n", " ").strip())
        if palabras:
            texto.palabras = [(a + inicio_s, b + inicio_s, w, p) for a, b, w, p in palabras]
        print(f"   ({etiqueta} {numero}: {len(audio) / SAMPLERATE:.1f} s de audio, "
              f"transcripta en {time.perf_counter() - inicio:.1f} s)")
        return texto
    finally:
        MODELOS.put(modelo)                  # lo devolvemos aunque haya fallado


"""
.wav que se va escribiendo por ventanas.

Con audios largos conviene no esperar al final: si algo falla a los 20 minutos, lo grabado hasta
ahí ya está en el disco. El módulo wave actualiza el encabezado del archivo en cada escritura,
así el .wav es válido en todo momento. Lo guardamos en int16 (lo clásico de un .wav, la mitad
de tamaño que float32); cargar_wav() de procesamiento.py lo lee igual.
"""
def abrir_wav(ruta):
    archivo = wave.open(ruta, "wb")
    archivo.setnchannels(1)
    archivo.setsampwidth(2)          # 2 bytes = 16 bits
    archivo.setframerate(SAMPLERATE)
    return archivo


def escribir_wav(archivo, audio):
    archivo.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())


"""
Una vuelta: grabar (transcribiendo en paralelo), juntar, guardar.
Devuelve un diccionario con lo que pasó (lo usa transcribir2.py), o None si no hablaste.
"""
def escuchar_y_transcribir(umbral, aviso=True):
    # aviso=False (pedido del usuario, 2026-11-30): en las repreguntas del agente (¿a quién?, el mensaje,
    # ¿confirmar envío?) no se dice "te escucho": el micrófono igual se despierta en silencio.
    # La carpeta se calcula en cada vuelta: si pasás la medianoche, las nuevas van a la del día nuevo
    ahora = datetime.now()
    carpeta = os.path.join(CARPETA_BASE, ahora.strftime("%Y-%m-%d"))
    os.makedirs(carpeta, exist_ok=True)       # si ya existe, no pasa nada

    # Guiones en la hora (18-52-07) porque Windows no permite ":" en nombres de archivo
    nombre = ahora.strftime("%H-%M-%S")
    ruta_wav = os.path.join(carpeta, nombre + ".wav")
    ruta_txt = os.path.join(carpeta, nombre + ".txt")

    textos = {}                               # número de ventana -> texto (lo llenan los trabajos)
    trabajos = {}                             # número de ventana -> trabajo en curso
    adelanto = None                           # (número de ventana, trabajo) del último adelanto
    hubo_voz = False
    duracion = 0.0
    pool = ThreadPoolExecutor(max_workers=CANTIDAD_MODELOS + 1)

    cortes = []                               # segundos donde se cortó cada ventana

    def lanzar(numero, audio, etiqueta="ventana"):
        # duracion = lo grabado ANTES de esta ventana = el segundo donde empieza
        return pool.submit(transcribir_ventana, numero, audio, textos, etiqueta, duracion)

    wav = abrir_wav(ruta_wav)
    # "te escucho" se dice con el micrófono ya abierto (antes=...): así, si arrancás a hablar
    # apenas termina, el micrófono ya está despierto y no se pierde la primera palabra.
    for evento in grabar4(umbral=umbral, silencio_s=SILENCIO_PARA_CORTAR_S,
                          espera_inicial_s=ESPERA_INICIAL_S, maximo_s=MAXIMO_GRABACION_S,
                          adelanto_s=ADELANTO_S,
                          antes=(lambda: decir("escucho")) if aviso else (lambda: time.sleep(0.3)),
                          conservar_previo_s=1.5):    # por si arrancás a hablar durante "te escucho"
        numero, audio = evento["numero"], evento["audio"]

        if evento["tipo"] == "adelanto":
            # Solo si NINGÚN modelo está trabajando: dos modelos no suman CPU, se la reparten.
            # Medido: un adelanto descartado corriendo junto a una ventana real la hizo tardar
            # 17.9 s en vez de ~11. Con esta regla el adelanto solo usa CPU que estaba ociosa.
            if ADELANTO_SOLO_CON_CPU_LIBRE:
                libre = MODELOS.qsize() == CANTIDAD_MODELOS
            else:
                libre = MODELOS.qsize() > 0 and (adelanto is None or adelanto[1].done())
            if libre:
                adelanto = (numero, lanzar(numero, audio, "adelanto"))
            continue

        # "ventana" o "fin": va al .wav
        escribir_wav(wav, audio)
        hubo_voz = hubo_voz or evento["con_voz"]

        if evento["con_voz"]:
            if evento["igual_al_adelanto"] and adelanto and adelanto[0] == numero:
                trabajos[numero] = adelanto[1]    # el adelanto ya tiene todo lo que dijiste
                print(f"   (ventana {numero}: uso el adelanto)")
            else:
                trabajos[numero] = lanzar(numero, audio)
        duracion += len(audio) / SAMPLERATE
        if evento["tipo"] == "ventana":
            cortes.append(duracion)
        if not evento["con_voz"]:
            continue                          # ventana de puro silencio: nada que transcribir
        # Cuando termina, el texto queda disponible como contexto para las siguientes
        trabajos[numero].add_done_callback(lambda t, n=numero: textos.__setitem__(n, t.result()))

    # Terminó de grabar: esperamos lo que falte
    fin_grabacion = time.perf_counter()
    wav.close()
    for numero in sorted(trabajos):
        textos[numero] = trabajos[numero].result()
    pool.shutdown(wait=False)                 # un adelanto descartado puede seguir: no lo esperamos
    espera = time.perf_counter() - fin_grabacion

    if not hubo_voz:
        os.remove(ruta_wav)
        print("No escuché nada, no guardo ni transcribo.")
        return None

    texto = " ".join(textos[n] for n in sorted(trabajos) if textos[n])
    with open(ruta_txt, "w", encoding="utf-8") as f:
        f.write(texto + "\n")

    print(f"Listo {espera:.1f} s después de que te callaste.")
    print(f"\nTexto: {texto}")
    print(f"Guardado: {ruta_wav}")
    print(f"          {ruta_txt}")
    # Palabras con tiempo (solo si PALABRAS_CON_TIEMPO), de las ventanas que se usaron, en orden
    palabras = [p for n in sorted(trabajos) for p in getattr(textos[n], "palabras", ())]
    return {"texto": texto, "carpeta": carpeta, "nombre": nombre, "ruta_wav": ruta_wav,
            "ruta_txt": ruta_txt, "duracion_s": duracion, "espera_s": espera,
            "ventanas": len(trabajos), "cortes": cortes, "palabras": palabras}


"""
Esperar una tecla.

msvcrt.getwch() se queda esperando hasta que apretás una tecla y la devuelve, sin necesidad de Enter.
Antes vaciamos las teclas que se hayan apretado mientras grababa o transcribía,
así un ESPACIO viejo no dispara otra grabación sin querer.
"""
def esperar_tecla():
    while msvcrt.kbhit():
        msvcrt.getwch()
    return msvcrt.getwch()


"""
El bucle del asistente.
al_terminar (opcional): una función que recibe el diccionario de cada vuelta. transcribir2.py la usa
para calcular el WER.
"""
def main(al_terminar=None):
    umbral = inicializar()
    decir("ayuda")

    try:
        while True:
            print("\nApretá ESPACIO para hablar, ESC para salir.")
            tecla = esperar_tecla()
            if tecla == TECLA_ESC:
                break
            if tecla == TECLA_ESPACIO:
                resultado = escuchar_y_transcribir(umbral)
                if resultado and al_terminar:
                    al_terminar(resultado)
    except KeyboardInterrupt:
        pass  # Ctrl+C también sirve para salir
    print("Chau.")


if __name__ == "__main__":
    main()
