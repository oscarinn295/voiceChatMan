"""
Compara estilos (initial_prompt) en los guiones confiables 3-8, sin correcciones.
- Guiones 3, 4, 5 (grabaciones con micrófono): en vivo simulado, como transcribir1.py.
- Guiones 6, 7, 8 (videos): archivo entero, como procesamiento.py.
Uso: validar_estilos.py carpeta_salida
"""
import sys, time
sys.path.insert(0, r"C:\Users\cacho\Desktop\linkgestion")
import numpy as np
import grabacion
import procesamiento
import transcribir1
from procesamiento import SAMPLERATE, cargar_wav, crear_modelo, transcribir
from wer import diferencias, normalizar, wer

salida = sys.argv[1]
L = r"C:\Users\cacho\Desktop\linkgestion"
EN_VIVO = [(rf"{L}\2026-11-29\20-31-07.wav", rf"{L}\guion3.txt"),
           (rf"{L}\2026-11-29\21-01-36.wav", rf"{L}\guion4.txt"),
           (rf"{L}\2026-11-29\22-12-06.wav", rf"{L}\guion5.txt")]
ARCHIVOS = [(rf"{L}\guion6.wav", rf"{L}\guion6.txt"),
            (rf"{L}\guion7.wav", rf"{L}\guion7.txt"),
            (rf"{L}\guion8.wav", rf"{L}\guion8.txt")]

ESTILOS = {
    "actual (del guion 1 + ampliado)": procesamiento.cargar_estilo(),
    "sin estilo": "",
    # Armado solo con lo que falló en los guiones 3+: Leeme, Decile, Reenviale, Recordale, Avisale,
    # Fijate. Sin "Respondele" ni "al grupo", que podrían estar empujando errores.
    "nuevo (guiones 3+)": "Leeme el último mensaje. Decile que sí. Reenviale el audio. "
                          "Recordale la reunión. Avisale que llego tarde. Fijate si salgo hoy.",
}

estado = {}
class MicrofonoFalso:
    def __init__(self, **kwargs):
        self.pos = 0
    def __enter__(self):
        self.inicio = time.perf_counter()
        return self
    def __exit__(self, *a):
        pass
    def read(self, n):
        audio = estado["audio"]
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
for _ in range(transcribir1.CANTIDAD_MODELOS):
    transcribir1.MODELOS.put(crear_modelo())
modelo_archivos = transcribir1.MODELOS.queue[0]

def ref_de(guion):
    return " ".join(l.strip() for l in open(guion, encoding="utf-8") if l.strip())

for nombre, estilo in ESTILOS.items():
    procesamiento.cargar_estilo = lambda estilo=estilo: estilo
    total_err = total_pal = 0
    for audio_path, guion in EN_VIVO + ARCHIVOS:
        ref = ref_de(guion)
        if (audio_path, guion) in EN_VIVO:
            estado["audio"] = cargar_wav(audio_path)
            time.sleep(15)
            texto = transcribir1.escuchar_y_transcribir(umbral=0.015)["texto"]
        else:
            texto = transcribir(cargar_wav(audio_path), modelo=modelo_archivos, mostrar=False,
                                corregir=False).replace("\n", " ")
        n = len(normalizar(ref)); e = round(wer(texto, ref) * n)
        total_err += e; total_pal += n
        faltan, sobran = diferencias(texto, ref)
        g = guion.split("\\")[-1]
        print(f">>> {nombre:32} {g:11} {e:2} errores / {n}  faltan={faltan} sobran={sobran}", flush=True)
    print(f"=== {nombre:32} TOTAL {total_err} errores / {total_pal} palabras = {total_err / total_pal * 100:.1f}%",
          flush=True)
