r"""
voz/calibrar.py - la calibración completa, a mano (la corre calibrar.exe). Guarda todo en
agente\datos\calibracion.json, que después agente.exe usa como base en cada arranque.

  1. Volumen de entrada del micrófono (como ..\setup.ps1, por defecto 80%).
  2. Ruido de fondo: 3 s de silencio -> umbral de voz (4 veces el ruido; mínimo 0.015, como transcribir1.py).
  3. Prueba de voz: decís una frase, se mide el nivel y si satura (picos en 1.0: con eso Whisper
     confunde palabras). Si hace falta, se cambia el volumen y se repite.
  4. Prueba de parlantes: la voz de Windows y tu propia grabación por los parlantes.

Uso: (con el Python del proyecto)  venv\Scripts\python.exe agente\voz\calibrar.py
"""
import json
import os
import subprocess
import sys
import time

import numpy as np
import sounddevice as sd

AGENTE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROYECTO = os.path.dirname(AGENTE)
sys.path.insert(0, PROYECTO)
sys.path.insert(0, os.path.join(AGENTE, "comun"))
import voz  # noqa: E402
from grabacion import SAMPLERATE, medir_ruido, rms  # noqa: E402

CALIBRACION = os.path.join(AGENTE, "datos", "calibracion.json")
UMBRAL_MINIMO = 0.015       # igual que transcribir1.py


def preguntar(texto, defecto=""):
    try:
        r = input(f"{texto} [{defecto}]: ").strip()
    except EOFError:
        r = ""
    return r or defecto


def volumen(v=None):
    args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            os.path.join(AGENTE, "comun", "microfono.ps1")]
    if v is not None:
        args += ["-Volumen", str(int(v))]
    r = subprocess.run(args, capture_output=True, text=True)
    salida = (r.stdout or r.stderr).strip()
    partes = salida.split()
    if partes and partes[0] == "VOLUMEN":
        return int(partes[-1]), salida
    return None, salida


def main():
    print("=== Calibración del agente de linkgestion ===\n")
    anterior = {}
    if os.path.exists(CALIBRACION):
        with open(CALIBRACION, encoding="utf-8") as f:
            anterior = json.load(f)
        print(f"Calibración anterior: {anterior.get('fecha')}  (volumen {anterior.get('volumen_microfono')}%, "
              f"umbral {anterior.get('umbral')})\n")
    try:
        entrada = sd.query_devices(kind="input")["name"]
        salida = sd.query_devices(kind="output")["name"]
    except Exception as e:
        print("No encuentro el micrófono o los parlantes:", e)
        return 1
    print(f"Micrófono: {entrada}\nParlantes: {salida}\n")

    # 1. volumen del micrófono
    actual, _ = volumen()
    print(f"1) Volumen de entrada del micrófono: ahora {actual}%.")
    vol = int(preguntar("   ¿A cuánto lo pongo? (80 recomendado: con 98 saturaba)", str(anterior.get("volumen_microfono", 80))))
    vol, detalle = volumen(vol)
    print("  ", detalle)

    # 2. ruido de fondo
    input("\n2) Ruido de fondo: hacé silencio y apretá Enter (mide 3 segundos)...")
    ruido = medir_ruido(3.0)
    umbral = max(UMBRAL_MINIMO, ruido * 4)
    print(f"   Ruido: {ruido:.4f}  ->  umbral de voz: {umbral:.4f}")
    if ruido == 0.0:
        print("   OJO: el micrófono no da nada de señal. ¿Está silenciado?")

    # 3. prueba de voz (se repite hasta que quede bien o digas que sí)
    while True:
        input("\n3) Prueba de voz: apretá Enter y decí con tu voz normal (5 s): "
              "\"Mandale un mensaje a Pao que ya salgo para la planta\"")
        grabado = sd.rec(int(SAMPLERATE * 5), samplerate=SAMPLERATE, channels=1, dtype="float32")
        sd.wait()
        audio = grabado.flatten()
        bloques = [audio[i:i + 1024] for i in range(0, len(audio), 1024)]
        con_voz = [b for b in bloques if rms(b) >= umbral]
        voz_rms = float(np.sqrt(np.mean(np.concatenate(con_voz) ** 2))) if con_voz else 0.0
        pico = float(np.max(np.abs(audio)))
        saturados = int(np.sum(np.abs(audio) >= 0.99))
        print(f"   Nivel de voz {voz_rms:.3f}, pico {pico:.2f}, muestras saturadas {saturados}, "
              f"{len(con_voz) * 1024 / SAMPLERATE:.1f} s con voz")
        sugerencia = None
        if saturados > 0:
            sugerencia = max(30, vol - 10)
            print(f"   SATURA: conviene bajar el volumen a {sugerencia}%.")
        elif voz_rms < umbral * 2:
            sugerencia = min(100, vol + 10)
            print(f"   Muy bajo (casi no se distingue del ruido): conviene subirlo a {sugerencia}%.")
        else:
            print("   Bien.")
        if sugerencia is None or preguntar("   ¿Cambio el volumen y repito? (s/n)", "s").lower() != "s":
            break
        vol, detalle = volumen(sugerencia)
        print("  ", detalle)

    # 4. parlantes
    print("\n4) Parlantes: vas a escuchar la voz de la computadora y después tu grabación.")
    voz.decir("Hola, estoy probando los parlantes.")
    sd.play(audio, SAMPLERATE)
    sd.wait()
    parlantes = preguntar("   ¿Escuchaste las dos cosas bien? (s/n)", "s").lower() == "s"

    datos = {"fecha": time.strftime("%Y-%m-%d %H:%M:%S"), "volumen_microfono": vol, "ruido": round(ruido, 5),
             "umbral": round(umbral, 5), "voz_rms": round(voz_rms, 4), "voz_pico": round(pico, 3),
             "saturo": saturados > 0, "parlantes_ok": parlantes, "microfono": entrada, "parlantes": salida}
    os.makedirs(os.path.dirname(CALIBRACION), exist_ok=True)
    with open(CALIBRACION, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    print(f"\nListo. Guardado en {CALIBRACION}")
    voz.cerrar()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCalibración cancelada (no se guardó nada).")
        sys.exit(1)
