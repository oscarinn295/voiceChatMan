r"""
Prueba de transcribir3.py sin micrófono: el micrófono se reemplaza por un .wav que se entrega a
velocidad real. Uso: python pruebas\simular_transcribir3.py audio.wav guion.txt carpeta_salida
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
import grabacion
import transcribir1
import transcribir2
import transcribir3
from procesamiento import SAMPLERATE, cargar_wav, crear_modelo

archivo, guion, salida = sys.argv[1], sys.argv[2], sys.argv[3]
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
transcribir1.USAR_CORRECCIONES = False
transcribir1.PALABRAS_CON_TIEMPO = True
transcribir2.GUION = os.path.abspath(guion)
for _ in range(transcribir1.CANTIDAD_MODELOS):
    transcribir1.MODELOS.put(crear_modelo())

transcribir3.analizar(transcribir1.escuchar_y_transcribir(umbral=0.015))
