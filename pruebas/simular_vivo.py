"""
Prueba de punta a punta de transcribir1 + transcribir2 sin micrófono:
el micrófono se reemplaza por un .wav que se entrega a velocidad real.
Uso: simular_transcribir2.py archivo.wav referencia.txt carpeta_salida
"""
import sys, time
sys.path.insert(0, r"C:\Users\cacho\Desktop\linkgestion")
import numpy as np
import grabacion
import transcribir1
import transcribir2
from procesamiento import SAMPLERATE, cargar_wav, crear_modelo
from scipy.io.wavfile import read

archivo, referencia, salida = sys.argv[1], sys.argv[2], sys.argv[3]
audio = cargar_wav(archivo)


class MicrofonoFalso:
    def __init__(self, **kwargs):
        self.pos = 0
    def __enter__(self):
        self.inicio = time.perf_counter()
        return self
    def __exit__(self, *a):
        pass
    def read(self, n):
        objetivo = self.inicio + (self.pos + n) / SAMPLERATE
        espera = objetivo - time.perf_counter()
        if espera > 0:
            time.sleep(espera)
        bloque = audio[self.pos:self.pos + n]
        if len(bloque) < n:
            bloque = np.concatenate([bloque, np.zeros(n - len(bloque), dtype=np.float32)])
        self.pos += n
        return bloque.reshape(-1, 1), False


grabacion.sd.InputStream = MicrofonoFalso
transcribir1.decir = lambda clave: None
transcribir1.CARPETA_BASE = salida
transcribir2.GUION = referencia
for _ in range(transcribir1.CANTIDAD_MODELOS):
    transcribir1.MODELOS.put(crear_modelo())

resultado = transcribir1.escuchar_y_transcribir(umbral=0.015)
transcribir2.calcular_wer(resultado)

# El .wav escrito por ventanas tiene que durar lo mismo que lo grabado
sr, guardado = read(resultado["ruta_wav"])
print(f"\n.wav guardado: {sr} Hz, {guardado.dtype}, {len(guardado) / sr:.1f} s "
      f"(grabado: {resultado['duracion_s']:.1f} s)")
