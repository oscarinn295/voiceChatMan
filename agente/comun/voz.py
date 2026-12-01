r"""
comun/voz.py - la voz de Windows para el agente (solo biblioteca estándar: lo usan la API y el
asistente de voz, que corren con Pythons distintos).

  decir("Hola Cacho")              dice el texto y espera a que termine
  sintetizar("texto", "x.wav")     graba la voz a un .wav (para mandar_audio)
  reproducir("audio.ogg")          reproduce un archivo por los parlantes (ffplay -nodisp -autoexit)

Usa System.Speech con "Microsoft Sabina Desktop" (es-MX) si está. Para no pagar el arranque de
PowerShell (~1 s) en cada frase, deja UN PowerShell abierto (comun\decir.ps1 -Servidor) y le pasa
cada texto en un archivo UTF-8 (así las tildes y la ñ llegan bien).

Con la variable VOZ=0 no suena nada (para las pruebas): solo se anota en DICHO lo que se habría dicho.
"""
import os
import subprocess
import tempfile
import threading
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(AQUI, "decir.ps1")
CARPETA = os.path.join(tempfile.gettempdir(), "linkgestion_agente_voz")
SIN_VENTANA = 0x08000000                       # CREATE_NO_WINDOW: que no aparezca una consola
DICHO = []                                     # lo último que se dijo (para pruebas y para /voz/dicho)

_candado = threading.Lock()
_proceso = None


def activa():
    return os.environ.get("VOZ", "1") != "0"


def _anotar(que):
    DICHO.append(que)
    del DICHO[:-50]


def _servidor():
    """El PowerShell que habla. Si se murió, se levanta otro."""
    global _proceso
    if _proceso is None or _proceso.poll() is not None:
        _proceso = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SCRIPT, "-Servidor"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", creationflags=SIN_VENTANA)
        _proceso.stdout.readline()             # "VOZ Microsoft Sabina Desktop"
    return _proceso


def _hablar(texto, wav=""):
    os.makedirs(CARPETA, exist_ok=True)
    ruta = os.path.join(CARPETA, f"{os.getpid()}-{time.time_ns()}.txt")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(texto)
    try:
        with _candado:
            for intento in range(2):
                try:
                    p = _servidor()
                    p.stdin.write(f"{ruta}|{wav}\n")
                    p.stdin.flush()
                    respuesta = p.stdout.readline().strip()
                    if respuesta == "LISTO":
                        return True
                    if respuesta.startswith("ERROR"):
                        print("voz:", respuesta, flush=True)
                        return False
                except (OSError, ValueError):
                    pass
                cerrar()                       # se cortó: reintenta con un PowerShell nuevo
            return False
    finally:
        try:
            os.remove(ruta)
        except OSError:
            pass


def decir(texto):
    texto = (texto or "").strip()
    if not texto:
        return
    _anotar(("decir", texto))
    if activa():
        _hablar(texto)


def sintetizar(texto, wav):
    """Graba la voz de Windows diciendo el texto a un .wav."""
    _anotar(("sintetizar", texto))
    return _hablar(texto, wav)


def reproducir(archivo):
    _anotar(("reproducir", archivo))
    if not activa():
        return True
    r = subprocess.run(["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", archivo],
                       creationflags=SIN_VENTANA)
    return r.returncode == 0


def cerrar():
    global _proceso
    if _proceso is not None:
        try:
            _proceso.stdin.write("SALIR\n")
            _proceso.stdin.flush()
            _proceso.wait(3)
        except Exception:
            try:
                _proceso.kill()                # es nuestro (lo lanzamos acá): se puede matar
            except Exception:
                pass
        _proceso = None


if __name__ == "__main__":
    import sys
    decir(" ".join(sys.argv[1:]) or "Hola Cacho, ¿cómo andás? Probando la voz con tildes y eñes: año, camión.")
    cerrar()
