"""
grabacion.py - grabar audio del micrófono con sounddevice

Un par de conceptos antes de arrancar:

- samplerate (frecuencia de muestreo): cuántas veces por segundo se mide el sonido, en Hz.
  Usamos 16000 porque es justo lo que espera Whisper; grabar a más es gastar de gusto.
- channels: 1 = mono, 2 = estéreo. Para transcribir voz alcanza y sobra con mono.
- frames: cada "foto" del sonido. 1 segundo a 16000 Hz = 16000 frames.
- dtype: cómo se guarda cada medición.
    "int16"   -> números enteros entre -32768 y 32767 (lo clásico de un .wav)
    "float32" -> números decimales entre -1.0 y 1.0 (lo que le gusta a Whisper)

Lo que grabamos es simplemente un array de numpy.
Con scipy.io.wavfile.write convertimos ese array en un archivo .wav.
"""

import numpy as np
import sounddevice as sd
from scipy.io.wavfile import write

SAMPLERATE = 16000  # 16 kHz: lo que pide Whisper


"""
Primer intento: grabar una duración fija.

sd.rec necesita saber de antemano cuántos frames grabar, por eso el int(samplerate * duration):
5 segundos a 16000 Hz = 80000 frames.
Sirve para probar la librería, pero en la app real no sabemos cuánto va a durar lo que
alguien dice, así que este queda como ejemplo.
"""
def grabar1(filename, duration, samplerate=SAMPLERATE):
    print(f"Grabando {duration} segundos...")
    # sd.rec arranca a grabar y vuelve enseguida (graba "de fondo")
    audio_data = sd.rec(int(samplerate * duration), samplerate=samplerate, channels=2, dtype="int16")
    sd.wait()  # acá sí esperamos a que termine la grabación
    write(filename, samplerate, audio_data)
    print(f"Listo, guardado en {filename}")
    return audio_data


"""
Segundo intento: grabar hasta que digamos basta.

La idea: abrimos un "chorro" de audio (InputStream) y vamos leyendo de a bloques de 1024 frames
(unos 64 milisegundos cada uno). Cada bloque lo guardamos en una lista.
Cuando apretamos Ctrl+C se corta el bucle, pegamos todos los bloques en un solo array
y listo: tenemos la grabación completa.

Grabamos en mono y float32 a 16 kHz: exactamente el formato que Whisper acepta directo,
así que este array después se lo podemos pasar tal cual, sin pasar por un archivo.
"""
def grabar2(filename=None, samplerate=SAMPLERATE):
    bloques = []
    print("Grabando... apretá Ctrl+C para cortar.")
    with sd.InputStream(samplerate=samplerate, channels=1, dtype="float32") as stream:
        try:
            while True:
                # read devuelve el bloque y un aviso "overflow": True si se perdió audio
                # porque no leímos a tiempo (no debería pasar, pero conviene saberlo)
                data, overflow = stream.read(1024)
                if overflow:
                    print("Ojo: se perdió un pedacito de audio")
                bloques.append(data)
        except KeyboardInterrupt:
            pass  # Ctrl+C: no es un error, es nuestra forma de decir "basta"

    # Cada bloque viene con forma (1024, 1): 1024 frames de 1 canal.
    # concatenate los pega uno detrás de otro y flatten lo deja como una tira simple de números.
    audio = np.concatenate(bloques).flatten()
    print(f"Grabaste {len(audio) / samplerate:.1f} segundos.")

    # Guardar en .wav es opcional: sirve para escucharlo o para debug
    if filename:
        write(filename, samplerate, audio)
        print(f"Guardado en {filename}")

    return audio  # devolvemos el array para usarlo directo (por ejemplo, con Whisper)


"""
Tercer intento: grabar hasta que te quedes callado.

Misma idea que grabar2 (leer de a bloques y pegarlos al final), pero en vez de esperar Ctrl+C,
miramos qué tan fuerte suena cada bloque y cortamos solos cuando hay silencio un buen rato.

¿Cómo sabemos si un bloque es silencio? Con el RMS ("volumen promedio"): elevamos cada número al
cuadrado, sacamos el promedio y la raíz. Un bloque con voz da algo como 0.05-0.3; uno en silencio,
algo como 0.001-0.01. Si el RMS está por debajo de "umbral", contamos ese bloque como silencio.

Cada bloque de 1024 frames a 16000 Hz dura 0.064 s, así que 5 segundos de silencio son unos
78 bloques seguidos. Si alguien habla en el medio, el contador vuelve a cero.

Si no decís nada desde el principio, también corta a los "silencio_s" segundos.
"maximo_s" es un tope de seguridad, por si el umbral quedó mal y nunca detecta silencio.
"""
def rms(bloque):
    return float(np.sqrt(np.mean(bloque ** 2)))


def medir_ruido(segundos=1.0, samplerate=SAMPLERATE):
    """Graba un ratito en silencio y devuelve el RMS del ruido de fondo de la habitación."""
    datos = sd.rec(int(samplerate * segundos), samplerate=samplerate, channels=1, dtype="float32")
    sd.wait()
    return rms(datos)


def grabar3(filename=None, umbral=0.015, silencio_s=5.0, maximo_s=300.0, samplerate=SAMPLERATE):
    bloques = []
    tam_bloque = 1024
    bloques_de_silencio = 0
    limite_silencio = int(silencio_s * samplerate / tam_bloque)   # 5 s -> 78 bloques
    limite_total = int(maximo_s * samplerate / tam_bloque)
    hubo_voz = False

    print(f"Grabando... corto solo después de {silencio_s:.0f} s de silencio.")
    with sd.InputStream(samplerate=samplerate, channels=1, dtype="float32") as stream:
        while True:
            data, overflow = stream.read(tam_bloque)
            if overflow:
                print("Ojo: se perdió un pedacito de audio")
            bloques.append(data)

            if rms(data) < umbral:
                bloques_de_silencio += 1        # otro bloque callado
            else:
                bloques_de_silencio = 0         # habló: el contador vuelve a cero
                hubo_voz = True

            if bloques_de_silencio >= limite_silencio:
                break
            if len(bloques) >= limite_total:
                print(f"Llegué al máximo de {maximo_s:.0f} s, corto acá.")
                break

    audio = np.concatenate(bloques).flatten()
    print(f"Grabaste {len(audio) / samplerate:.1f} segundos.")

    if filename and hubo_voz:
        write(filename, samplerate, audio)
        print(f"Guardado en {filename}")

    # Devolvemos también si hubo voz, para no transcribir (ni guardar) una grabación vacía
    return audio, hubo_voz


"""
Cuarto intento: grabar por ventanas, para ir transcribiendo mientras seguís hablando.

Whisper trabaja de a ventanas de 30 s. En vez de esperar a que termines para pasarle todo,
vamos "entregando" cada ventana apenas se completa, y el que la recibe (transcribir1.py)
la puede ir transcribiendo mientras se graba la siguiente.

La lógica de cortar está en CortadorDeVentanas: le vas pasando bloques de audio y te devuelve
"eventos". Así la misma lógica sirve para el micrófono (grabar4) y para un archivo ya grabado
(cortar_en_ventanas, que usa transcribir_archivo.py).

Eventos (diccionarios con "tipo"):
- "ventana":  se completó la ventana número N, acá está su audio.
- "adelanto": hace "adelanto_s" segundos (1 s) que estás callado. Puede que hayas terminado:
              acá está la ventana actual tal como está, por si querés ir transcribiéndola ya.
              Si volvés a hablar, ese adelanto no sirve (y se avisa en el evento final).
- "fin":      terminó la grabación; acá está la última ventana.
              "igual_al_adelanto" = True si no hablaste desde el último adelanto: ese adelanto
              ya tiene todo lo que dijiste (lo que vino después es silencio).

¿Dónde corta cada ventana? Para no partir una palabra al medio:
- desde los "pausa_desde_s" segundos (25) busca una pausa de verdad ("pausa_minima_s", 0.4 s
  seguidos en silencio) y corta ahí;
- si no hubo ninguna pausa, corta igual a los "ventana_s" segundos (30), el máximo de Whisper.

¿Cuándo termina? Después de "silencio_s" segundos seguidos sin voz (2 s). Pero antes de que
empieces a hablar te da más margen, "espera_inicial_s" (5 s): si no, al tardar un poquito en
arrancar después de "te escucho", cortaría antes de que digas nada.
"maximo_s" es un tope de seguridad (1 hora).
"""
class CortadorDeVentanas:
    def __init__(self, umbral=0.015, silencio_s=2.0, espera_inicial_s=5.0, ventana_s=30.0,
                 pausa_desde_s=25.0, maximo_s=3600.0, adelanto_s=1.0, samplerate=SAMPLERATE,
                 tam_bloque=1024, pausa_minima_s=0.4):
        self.umbral = umbral
        self.seg_por_bloque = tam_bloque / samplerate          # 0.064 s
        # Para cortar una ventana hace falta una pausa de verdad (0.4 s = 6 bloques), no un bloque
        # suelto en silencio. Con 1 bloque cortó entre "bajo" y "cero" (guion 4): "cero" quedó al
        # principio de la ventana siguiente y Whisper se lo comió.
        self.bloques_pausa_minima = max(1, round(pausa_minima_s / self.seg_por_bloque))
        # Los límites quedan en cantidad de bloques (2 s -> 31.25 bloques). Sin int() para que
        # también acepten float("inf") = "sin límite" (lo usa cortar_en_ventanas).
        self.limite_silencio = silencio_s / self.seg_por_bloque
        self.limite_espera = espera_inicial_s / self.seg_por_bloque
        self.limite_adelanto = int(adelanto_s / self.seg_por_bloque) if adelanto_s else None
        self.limite_total = maximo_s / self.seg_por_bloque
        self.ventana_s, self.pausa_desde_s, self.maximo_s = ventana_s, pausa_desde_s, maximo_s

        self.ventana_actual = []
        self.numero = 1                  # número de la ventana que se está llenando
        self.bloques_de_silencio = 0
        self.total_bloques = 0
        self.hubo_voz = False            # ¿se habló en algún momento?
        self.ventana_con_voz = False     # ¿se habló en la ventana actual?
        self.adelanto_pendiente = False  # ¿hay un adelanto de esta ventana y no hablaste desde entonces?
        self.terminado = False

    def agregar(self, bloque):
        eventos = []
        self.ventana_actual.append(bloque)
        self.total_bloques += 1

        callado = rms(bloque) < self.umbral
        if callado:
            self.bloques_de_silencio += 1
        else:
            self.bloques_de_silencio = 0
            self.hubo_voz = self.ventana_con_voz = True
            self.adelanto_pendiente = False       # volviste a hablar: el adelanto ya no sirve

        # ¿Terminó? Antes de la primera palabra el margen es espera_inicial_s; después, silencio_s.
        limite = self.limite_silencio if self.hubo_voz else self.limite_espera
        if self.bloques_de_silencio >= limite or self.total_bloques >= self.limite_total:
            if self.total_bloques >= self.limite_total:
                print(f"Llegué al máximo de {self.maximo_s:.0f} s, corto acá.")
            eventos.append({"tipo": "fin", "numero": self.numero, "audio": self._audio(),
                            "con_voz": self.ventana_con_voz, "igual_al_adelanto": self.adelanto_pendiente})
            self.terminado = True
            return eventos

        # ¿Ya llevás un rato callado? Avisamos una vez por cada silencio, por si terminaste.
        if (self.limite_adelanto and self.hubo_voz and self.ventana_con_voz
                and self.bloques_de_silencio == self.limite_adelanto):
            eventos.append({"tipo": "adelanto", "numero": self.numero, "audio": self._audio()})
            self.adelanto_pendiente = True

        # ¿Se completó una ventana? La entregamos y empezamos otra.
        # Desde los 25 s, cortamos en la primera pausa de verdad; a los 30 s, cortamos sí o sí.
        dur_ventana = len(self.ventana_actual) * self.seg_por_bloque
        en_pausa = self.bloques_de_silencio >= self.bloques_pausa_minima
        if dur_ventana >= self.ventana_s or (dur_ventana >= self.pausa_desde_s and en_pausa):
            eventos.append({"tipo": "ventana", "numero": self.numero, "audio": self._audio(),
                            "con_voz": self.ventana_con_voz, "igual_al_adelanto": self.adelanto_pendiente})
            self.numero += 1
            self.ventana_actual = []
            self.ventana_con_voz = False
            self.adelanto_pendiente = False
        return eventos

    def _audio(self):
        return np.concatenate(self.ventana_actual).flatten()

    def segundos(self):
        return self.total_bloques * self.seg_por_bloque


"""
grabar4: el cortador alimentado con el micrófono. Es un generador: va entregando los eventos
a medida que pasan, y termina con el evento "fin".

latency="high" le pide a la placa de sonido un buffer más grande: mientras la CPU está ocupada
transcribiendo, el audio se va guardando ahí y no se pierde.

antes (opcional): una función que se llama con el micrófono YA abierto, antes de empezar a grabar.
transcribir1.py la usa para decir "te escucho". ¿Por qué? Al abrir el micrófono, los primeros
bloques llegan en cero mientras "se despierta". Si lo abríamos después de "te escucho" y arrancabas
a hablar enseguida, se perdía la primera palabra (pasó con "Leeme" en el guion 3).
Mientras corre "antes", un hilo va leyendo y tirando el audio (es la voz de la compu), así el buffer
no se llena; cuando termina, la grabación arranca con el micrófono ya despierto.
"""
def grabar4(samplerate=SAMPLERATE, antes=None, conservar_previo_s=0.0, **opciones):
    # conservar_previo_s (piloto 2026-11-30): si el usuario empieza a hablar mientras la compu todavía
    # dice "te escucho", lo que dijo se tiraba ("Confirmar" quedó en "Ma."). Se guardan los últimos
    # N segundos de ese rato y van al principio de la grabación; el "te escucho" que se cuele en el
    # texto lo saca quien transcribe (agente\voz\asistente.py).
    import threading
    cortador = CortadorDeVentanas(samplerate=samplerate, **opciones)
    segundos_silencio = cortador.limite_silencio * cortador.seg_por_bloque
    previo = []
    with sd.InputStream(samplerate=samplerate, channels=1, dtype="float32", latency="high") as stream:
        if antes:
            listo = threading.Event()
            def descartar():
                while not listo.is_set():
                    data, _ = stream.read(256)   # la voz de la compu (y quizás el principio del usuario)
                    if conservar_previo_s:
                        previo.append(data.copy())
            hilo = threading.Thread(target=descartar, daemon=True)
            hilo.start()
            antes()
            listo.set()
            hilo.join()
        if previo:
            audio_previo = np.concatenate(previo)[-int(conservar_previo_s * samplerate):]
            cortador.ventana_actual.append(audio_previo)
            if rms(audio_previo[-int(0.3 * samplerate):]) >= cortador.umbral:   # seguías hablando
                cortador.hubo_voz = cortador.ventana_con_voz = True
        print(f"Grabando... corto solo después de {segundos_silencio:.0f} s de silencio.")
        while not cortador.terminado:
            data, overflow = stream.read(1024)
            if overflow:
                print("Ojo: se perdió un pedacito de audio")
            yield from cortador.agregar(data)
    print(f"Grabaste {cortador.segundos():.1f} segundos.")


"""
cortar_en_ventanas: lo mismo, pero con un audio que ya está grabado (un array).
Devuelve la lista de ventanas, cortadas en pausas igual que en vivo. Sin tope de silencio:
un archivo largo tiene pausas largas en el medio y no queremos que corte ahí.
"""
def cortar_en_ventanas(audio, umbral=0.015, ventana_s=30.0, pausa_desde_s=25.0, samplerate=SAMPLERATE):
    cortador = CortadorDeVentanas(umbral=umbral, silencio_s=float("inf"), espera_inicial_s=float("inf"),
                                  ventana_s=ventana_s, pausa_desde_s=pausa_desde_s,
                                  maximo_s=float("inf"), adelanto_s=None, samplerate=samplerate)
    ventanas = []
    for i in range(0, len(audio), 1024):
        for evento in cortador.agregar(audio[i:i + 1024].reshape(-1, 1)):
            ventanas.append(evento["audio"])
    if cortador.ventana_actual:
        ventanas.append(cortador._audio())
    return ventanas


# Esto corre solo si ejecutamos el archivo directamente (python grabacion.py),
# no cuando lo importamos desde otro script.
if __name__ == "__main__":
    import sys
    # python grabacion.py              -> graba en prueba2.wav
    # python grabacion.py largo.wav    -> graba en el archivo que le digas
    nombre = sys.argv[1] if len(sys.argv) > 1 else "prueba4.wav"
    # grabar1("prueba.wav", 5)   # descomentá para probar la grabación de duración fija
    grabar2(nombre)
