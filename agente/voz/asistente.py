r"""
voz/asistente.py - el asistente de voz que corre agente.exe (con el Python del proyecto, el que tiene
Whisper). Reutiliza TODO el pipeline de ..\transcribir1.py: mismos modelos (large-v3-turbo int8),
mismas opciones, grabación por ventanas, hotwords y correcciones. No se duplica nada: se importa.

  1. Carga Whisper en segundo plano. Si whatsmeow o WhatsApp Web no están vinculados, lo dice,
     abre http://127.0.0.1:8000/vincular (los dos QR) y espera hasta que estén los dos.
  2. Calibración rápida: volumen del micrófono y umbral desde datos\calibracion.json (la hace
     calibrar.exe), 1 s de ruido de fondo, y chequeo de micrófono y parlantes.
  3. Pide a la API el arranque (libreta, mensajes sin leer, historial lento), dice "¿En qué te
     puedo ayudar?" y espera ESPACIO. ESPACIO sirve solo para eso; para cerrar: cerrar la ventana.
  4. ESPACIO: "te escucho", graba y transcribe, y manda el texto a POST /pedido. La API ejecuta y
     contesta en voz. Si pide confirmación ("¿Confirmás?"), se aprieta ESPACIO otra vez y se
     contesta: "sí", "dale", "confirmo" confirman; cualquier otra cosa cancela.

OJO: ESPACIO y ESC se leen de ESTA ventana (como transcribir1.py): tiene que tener el foco.

Modo prueba sin micrófono:
  python voz\asistente.py --texto "leeme los últimos mensajes de Pao" [--confirmar si|no]
  (no carga Whisper; si algo pide confirmación, por defecto se CANCELA.)
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import unicodedata
import re
import urllib.error
import urllib.parse
import urllib.request

AGENTE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROYECTO = os.path.dirname(AGENTE)
sys.path.insert(0, PROYECTO)
sys.path.insert(0, os.path.join(AGENTE, "comun"))
import voz  # noqa: E402

API = os.environ.get("API_URL", "http://127.0.0.1:8000")
TOKEN = os.environ.get("API_TOKEN", "")
DATOS = os.path.join(AGENTE, "datos")
CALIBRACION = os.path.join(DATOS, "calibracion.json")
PRIMER_INICIO = os.path.join(DATOS, "primer_inicio.flag")
SI = {"si", "dale", "confirmo", "confirmado", "confirmar", "correcto", "mandalo", "hacelo", "ok", "okey", "listo",
      "respondele", "beep", "bip"}   # cómo transcribe Whisper "confirmar" y "sí" (piloto 2026-11-30)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


def api(ruta, datos=None, timeout=600):
    cuerpo = None if datos is None else json.dumps(datos, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(API + ruta, data=cuerpo, method="POST" if datos is not None else "GET",
                                 headers={"Content-Type": "application/json; charset=utf-8", "x-token": TOKEN})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


NAVEGADOR = os.environ.get("NAVEGADOR_URL", "http://127.0.0.1:8090")


def navegador(ruta, datos=None, timeout=120):
    """Llama al navegador (WhatsApp Web). Devuelve (ok, detalle)."""
    cuerpo = json.dumps(datos or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(NAVEGADOR + ruta, data=cuerpo, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return True, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return False, json.loads(e.read().decode("utf-8")).get("detail", str(e))
        except Exception:
            return False, str(e)
    except Exception as e:
        return False, str(e)


def volver_a_la_consola():
    """El navegador se pone al frente para que el mouse haga los clics; después hay que devolverle el
    foco a ESTA ventana, que es la que escucha el ESPACIO (si no, el ESPACIO le llega a WhatsApp Web y
    aprieta el botón que tenga el foco, por ejemplo "Cancelar" del audio)."""
    try:
        import ctypes
        u32 = ctypes.windll.user32
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if not hwnd:
            return
        u32.keybd_event(0x12, 0, 0, 0)            # Alt apretado y soltado: Windows deja cambiar el foco
        u32.keybd_event(0x12, 0, 2, 0)
        u32.ShowWindow(hwnd, 9)                   # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
    except Exception as e:
        log("no pude volver a la ventana del agente:", e)


def grabar_en_whatsapp_web(contacto):
    """Regla del usuario (2026-11-30): el audio sale por la pantalla. WhatsApp Web graba la nota de voz
    con el micrófono real (clic en el micrófono con pyautogui) hasta que se apriete ESPACIO; queda en
    pausa hasta la confirmación. Devuelve ("whatsapp-web", segundos) o ("", 0) si no se pudo."""
    import msvcrt
    jid = getattr(contacto, "jid", "") or ""
    destino = {"titulo": contacto.nombre} if getattr(contacto, "es_grupo", False) else {"telefono": jid.split("@")[0]}
    ok, detalle = navegador("/audio/grabar", destino, timeout=120)
    log("audio/grabar:", ok, detalle)
    volver_a_la_consola()                         # el ESPACIO para terminar tiene que llegar acá
    if not ok:
        voz.decir("No pude empezar a grabar en WhatsApp Web.")
        return "", 0.0
    while msvcrt.kbhit():                         # que un ESPACIO viejo no corte al toque
        msvcrt.getwch()
    inicio = time.time()
    while not (msvcrt.kbhit() and msvcrt.getwch() == " "):
        time.sleep(0.05)
        if time.time() - inicio > 600:
            break
    ok, detalle = navegador("/audio/detener", {}, timeout=60)
    log("audio/detener:", ok, detalle)
    volver_a_la_consola()
    if not ok:
        voz.decir("No pude terminar la grabación en WhatsApp Web, la eliminé.")
        return "", 0.0
    return "whatsapp-web", time.time() - inicio


def esperar_api(segundos=240):
    fin = time.time() + segundos
    while time.time() < fin:
        try:
            return api("/salud", timeout=15)
        except (urllib.error.URLError, OSError, ValueError):
            time.sleep(1.5)
    return None


def esperar_voz():
    try:
        api("/voz/esperar", {}, timeout=700)
    except Exception:
        pass


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9 ]", " ", s).split()


CANCELAR = {"cancelar", "cancela", "cancelo", "no", "nada", "deja", "dejalo", "olvidate"}
MULETILLAS = {"eh", "em", "este", "bueno", "ah"}


def es_solo_cancelar(texto):
    """"Cancelar." dicho suelto, sin ninguna rutina ni confirmación en curso: no hay nada que cancelar
    (no tiene que ir al LLM, que lo tomaba como 'terminar')."""
    w = [x for x in norm(texto) if x not in MULETILLAS]
    return len(w) == 1 and w[0] in CANCELAR


def es_si(texto):
    w = norm(texto)
    return bool(w) and w[0] != "no" and any(x in SI for x in w)


# ---------- calibración rápida ----------

def leer_calibracion():
    try:
        with open(CALIBRACION, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def poner_volumen(volumen):
    r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        os.path.join(AGENTE, "comun", "microfono.ps1"), "-Volumen", str(int(volumen))],
                       capture_output=True, text=True, creationflags=0x08000000)
    return (r.stdout or r.stderr).strip()


def calibrar_rapido():
    """Volumen del micrófono, ruido de fondo -> umbral, micrófono y parlantes. Devuelve el umbral."""
    import sounddevice as sd
    from grabacion import medir_ruido
    import transcribir1

    base = leer_calibracion()
    avisos = []
    volumen = base.get("volumen_microfono", 80)
    log("micrófono:", poner_volumen(volumen))
    try:
        sd.query_devices(kind="input")
    except Exception:
        avisos.append("No encuentro el micrófono.")
    try:
        sd.query_devices(kind="output")
    except Exception:
        avisos.append("No encuentro los parlantes.")
    try:
        ruido = medir_ruido(1.0)
    except Exception as e:
        log("no pude medir el ruido:", e)
        ruido = base.get("ruido", 0.003)
        avisos.append("No pude usar el micrófono.")
    if ruido == 0.0:
        avisos.append("El micrófono no da señal: fijate que no esté silenciado.")
    elif base.get("ruido") and ruido > 3 * base["ruido"] and ruido > 0.01:
        avisos.append("Hay más ruido de fondo que cuando calibramos.")
    umbral = max(transcribir1.UMBRAL_MINIMO, ruido * 4, base.get("umbral_minimo", 0))
    log(f"ruido de fondo {ruido:.4f} (calibrado {base.get('ruido', '-')}) -> umbral {umbral:.4f}")
    os.makedirs(DATOS, exist_ok=True)
    with open(os.path.join(DATOS, "calibracion_ultima.json"), "w", encoding="utf-8") as f:
        json.dump({"fecha": time.strftime("%Y-%m-%d %H:%M:%S"), "ruido": ruido, "umbral": umbral,
                   "volumen_microfono": volumen, "avisos": avisos}, f, ensure_ascii=False, indent=2)
    return umbral, avisos


# ---------- el bucle ----------

def pedir(texto, confirmar_con=None):
    """Manda el dictado a la API, espera a que termine de hablar y resuelve la confirmación.
    confirmar_con: función que devuelve True/False (sí/no) cuando la API pregunta "¿Confirmás?"."""
    log("pedido:", texto)
    try:
        r = api("/pedido", {"texto": texto})
    except Exception as e:
        log("la API no contestó:", e)
        voz.decir("Perdón, no pude hablar con el agente.")
        return {"ok": False, "error": str(e)}
    log("respuesta:", json.dumps({k: r.get(k) for k in ("ok", "decir", "necesita_confirmacion", "segundos")},
                                 ensure_ascii=False))
    esperar_voz()
    while r.get("necesita_confirmacion"):
        si = bool(confirmar_con()) if confirmar_con else False
        log("confirmación:", "sí" if si else "no")
        r = api("/confirmar", {"id": r["id"], "si": si})
        log("resultado:", json.dumps({k: r.get(k) for k in ("ok", "decir", "error")}, ensure_ascii=False))
        esperar_voz()
    return r


def vinculacion(esperar=True):
    """Si whatsmeow o WhatsApp Web no están vinculados: lo dice, abre la página con los dos QR y
    espera (avisando cada tanto) hasta que estén los dos. esperar=False: solo avisa (modo prueba)."""
    try:
        e = api("/vincular/estado", timeout=20)
    except Exception as ex:
        log("no pude ver si WhatsApp está vinculado:", ex)
        return False
    if e.get("listo"):
        log("WhatsApp y WhatsApp Web vinculados.")
        return True
    log("falta vincular:", json.dumps(e))
    voz.decir("Tenés que vincular WhatsApp: escaneá los dos códigos con el teléfono.")
    if not esperar:
        return False
    try:
        os.startfile(API + "/vincular")             # el navegador predeterminado
    except OSError as ex:
        log("no pude abrir la página:", ex, "- abrila a mano:", API + "/vincular")
    ultimo_aviso = time.time()
    while True:
        time.sleep(3)
        try:
            e = api("/vincular/estado", timeout=20)
        except Exception:
            continue
        if e.get("listo"):
            voz.decir("Listo, WhatsApp quedó vinculado.")
            return True
        if time.time() - ultimo_aviso > 90:
            falta = " y ".join(n for n, k in (("el servicio del agente", "whatsapp"), ("WhatsApp Web", "web"))
                               if e.get(k) is not True)
            voz.decir(f"Todavía falta vincular {falta}. Los códigos están en la página que abrí.")
            ultimo_aviso = time.time()


def avisar_auditor(salud):
    if salud and salud.get("auditor") != "ok":
        log("auditor:", salud.get("auditor"))
        # Claude es el que entiende los pedidos libres: sin él quedan las rutinas fijas
        voz.decir("Claude no está disponible: por ahora solo funcionan mandar un mensaje, llamar y mandar un audio.")


# ---------- rutinas centrales (voz\rutinas.py, ver CONTRATO_RUTINAS.md; lo hace otro agente) ----------

try:
    import rutinas                                # mandar mensaje, llamada, mandar audio: diálogos fijos
except Exception as _e:                           # si todavía no existe o tiene un error, todo va a /pedido
    rutinas = None
    _ERROR_RUTINAS = repr(_e)
else:
    _ERROR_RUTINAS = None

MEDIA = os.path.join(AGENTE, "media")


def resolver_libreta(nombre):
    """El resolver que usan las rutinas: la libreta de la API."""
    r = api("/contactos/resolver?nombre=" + urllib.parse.quote(nombre or ""), timeout=20)
    hacer = lambda c: rutinas.Contacto(c["nombre"], c["jid"], c["es_grupo"])
    if "contacto" in r:
        return hacer(r["contacto"])
    if "ambiguos" in r:
        return rutinas.Ambiguo([hacer(c) for c in r["ambiguos"]])
    return rutinas.NoEncontrado(nombre)


def ruta_grabacion(destino=None):
    """Las grabaciones para mandar van SIEMPRE a agente\\media (la API no manda nada de otro lado)."""
    nombre = os.path.basename(destino) if destino else f"audio_{time.strftime('%Y%m%d-%H%M%S')}.wav"
    os.makedirs(MEDIA, exist_ok=True)
    return os.path.join(MEDIA, nombre)


def segundos_wav(ruta):
    import wave
    try:
        with wave.open(ruta) as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return 0.0


def correr_rutina(texto, escuchar, grabar, esperar_corte):
    """Si el texto es una rutina central, la corre entera y devuelve True. Si no, False (-> /pedido).
    escuchar() -> str ; grabar(destino) -> (ruta, segundos) ; esperar_corte() vuelve al apretar ESPACIO."""
    if rutinas is None:
        return False
    conv = rutinas.Conversacion(resolver_libreta, carpeta_audios=MEDIA)
    try:
        return _correr(conv, texto, escuchar, grabar, esperar_corte)
    finally:
        borrar_descartado(conv)


def borrar_descartado(conv):
    """Si la rutina canceló un audio, se borra esa grabación (solo si está en agente\\media)."""
    ruta = getattr(conv, "descartar", None)
    if ruta == "whatsapp-web":                    # la nota de voz está en pausa en WhatsApp Web: se elimina ahí
        ok, detalle = navegador("/audio/descartar", {}, timeout=60)
        log("audio/descartar:", ok, detalle)
        volver_a_la_consola()
        conv.descartar = None
        return
    if ruta and os.path.abspath(ruta).startswith(os.path.abspath(MEDIA) + os.sep) and os.path.exists(ruta):
        try:
            os.remove(ruta)
            log("grabación descartada:", ruta)
        except OSError as e:
            log("no pude borrar la grabación:", e)
        conv.descartar = None


def _correr(conv, texto, escuchar, grabar, esperar_corte):
    try:
        acciones = conv.empezar(texto)
    except Exception as e:                        # la rutina falló antes de hacer nada: que lo resuelva /pedido
        log("rutinas.empezar falló:", repr(e))
        return False
    if acciones is None:
        return False
    log("rutina:", texto)
    cola = list(acciones)
    while cola:
        a = cola.pop(0)
        tipo = type(a).__name__
        entrada = None
        if tipo == "Decir":
            esperar_voz()
            voz.decir(a.texto)
        elif tipo == "Escuchar":
            entrada = escuchar() or ""
            log("respuesta:", entrada)
        elif tipo == "Ejecutar":
            argumentos = dict(a.argumentos or {})
            elegido = getattr(conv, "contacto", None)       # el contacto que eligió la rutina: por jid, sin re-resolver
            if "contacto" in argumentos and getattr(elegido, "jid", ""):
                argumentos["jid"] = elegido.jid
            try:
                r = api("/ejecutar", {"herramienta": a.herramienta, "argumentos": argumentos, "confirmado": True})
            except Exception as e:
                r = {"ok": False, "error": f"no pude hablar con el agente ({e})"}
            volver_a_la_consola()                 # después de usar WhatsApp Web, el ESPACIO vuelve acá
            log("ejecutar:", a.herramienta, json.dumps({k: r.get(k) for k in ("ok", "error")}, ensure_ascii=False))
            entrada = rutinas.Evento("RESULTADO", ok=bool(r.get("ok")), error=r.get("error"))
        elif tipo == "GrabarHastaEspacio":
            # regla del usuario: el audio lo graba y lo manda WhatsApp Web (la pantalla), no Python
            ruta, segundos = grabar_en_whatsapp_web(getattr(conv, "contacto", None))
            entrada = rutinas.Evento("GRABACION_LISTA", ruta=ruta, segundos=segundos)
        elif tipo == "EsperarEspacioDuranteLlamada":
            esperar_corte()
            entrada = rutinas.Evento("ESPACIO")
        elif tipo == "Fin":
            return True
        else:
            log("acción de rutina desconocida:", tipo)
        if entrada is not None:
            cola = list(conv.paso(entrada) or []) + cola   # lo nuevo primero, después lo que quedaba
            borrar_descartado(conv)
    return True


def grabar_hasta_espacio(destino=None):
    """Graba el micrófono hasta que se apriete ESPACIO (máximo 10 minutos). Devuelve (ruta, segundos)."""
    import msvcrt
    import wave
    import numpy as np
    import sounddevice as sd
    from procesamiento import SAMPLERATE
    ruta = ruta_grabacion(destino)
    while msvcrt.kbhit():                         # que un ESPACIO viejo no corte la grabación al toque
        msvcrt.getwch()
    bloques = []
    with sd.InputStream(samplerate=SAMPLERATE, channels=1, dtype="float32") as s:
        while len(bloques) * 1024 < SAMPLERATE * 600:
            data, _ = s.read(1024)
            bloques.append(data)
            if msvcrt.kbhit() and msvcrt.getwch() == " ":
                break
    audio = np.concatenate(bloques).flatten() if bloques else np.zeros(0, dtype=np.float32)
    with wave.open(ruta, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLERATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    segundos = len(audio) / SAMPLERATE
    log(f"grabación: {ruta} ({segundos:.1f} s)")
    return ruta, segundos


def modo_texto(texto, confirmar, respuestas=()):
    salud = esperar_api()
    if not salud:
        log("la API no levantó")
        return 2
    vinculacion(esperar=False)
    avisar_auditor(salud)
    try:
        a = api("/arranque", {})
        log("arranque:", json.dumps({"libreta": a.get("libreta") if isinstance(a.get("libreta"), str) else "ok",
                                     "decir": a.get("decir")}, ensure_ascii=False))
        esperar_voz()
    except Exception as e:
        log("arranque falló:", e)
    if _ERROR_RUTINAS:
        log("rutinas no disponibles (todo va a /pedido):", _ERROR_RUTINAS)
    pendientes = list(respuestas)

    def escuchar_simulado():                      # las respuestas de --respuestas, en orden
        esperar_voz()
        return pendientes.pop(0) if pendientes else "cancelar"

    def grabar_simulado(destino=None):            # sin micrófono: un audio con la voz de Windows
        ruta = ruta_grabacion(destino)
        voz.sintetizar("Esto es un audio de prueba del agente.", ruta)
        return ruta, segundos_wav(ruta)

    if es_solo_cancelar(texto):
        voz.decir("No hay nada para cancelar.")
        log("no hay nada para cancelar")
        return 0
    if correr_rutina(texto, escuchar_simulado, grabar_simulado, lambda: time.sleep(2)):
        esperar_voz()
        log("rutina terminada")
        return 0
    r = pedir(texto, confirmar_con=lambda: confirmar == "si")
    print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
    return 0 if r.get("ok") else 1


def modo_voz():
    import transcribir1
    from procesamiento import cargar_hotwords, crear_modelo

    # Las grabaciones de cada pedido van a agente\datos\grabaciones (no a las carpetas del proyecto)
    transcribir1.CARPETA_BASE = os.path.join(DATOS, "grabaciones")
    transcribir1.FRASES["confirmar"] = "Si querés que lo haga, apretá espacio y decí sí."
    transcribir1.FRASES["no_entendi"] = "No te escuché. Apretá espacio y probá de nuevo."

    # Whisper tarda en cargar: arranca ya, en otro hilo, mientras se vincula y se calibra
    def cargar_whisper():
        transcribir1.pregrabar_voz()
        for _ in range(transcribir1.CANTIDAD_MODELOS):
            transcribir1.MODELOS.put(crear_modelo())
        log("hotwords:", cargar_hotwords(transcribir1.MODELOS.queue[0]) or "(ninguno)")
    hilo = threading.Thread(target=cargar_whisper, daemon=True)
    hilo.start()

    salud = esperar_api()
    if not salud:
        voz.decir("El agente no levantó. Mirá los logs.")
        return 2
    vinculacion(esperar=True)                    # hasta que estén vinculados los dos
    avisar_auditor(salud)
    primera_vez = os.path.exists(PRIMER_INICIO)  # lo deja borrar_datos.exe (o una instalación nueva)
    if primera_vez:
        # Circuito de primera vez: la calibración COMPLETA (la de calibrar.exe), a mano, en esta ventana
        voz.decir("Es la primera vez: vamos a calibrar el micrófono y los parlantes. Seguí las instrucciones en la pantalla.")
        try:
            import calibrar
            calibrar.main()
        except Exception as e:
            log("la calibración completa falló:", repr(e))
    umbral, avisos = calibrar_rapido()
    for a in avisos:
        voz.decir(a)
    try:
        r = api("/arranque", {})                 # libreta + hotwords del usuario, sin leer, historial lento
        esperar_voz()
        if primera_vez and isinstance(r.get("libreta"), dict):
            os.remove(PRIMER_INICIO)             # vinculado, calibrado y con libreta: listo
            log("primer inicio completo")
    except Exception as e:
        log("arranque falló:", e)
    hilo.join()
    transcribir1.decir("ayuda")

    def escuchar(aviso=False):                    # sin "te escucho" (pedido del usuario, 2026-11-30)
        r = transcribir1.escuchar_y_transcribir(umbral, aviso=aviso) or {}
        texto = r.get("texto", "").strip()
        if not texto and r.get("ruta_wav"):
            # Piloto 2026-11-30: un "sí" corto (~0,3 s) lo descartaba el VAD y quedaba vacío.
            # Se retranscribe la MISMA grabación sin VAD, con un modelo ya cargado (no hay que repetir).
            texto = retranscribir_sin_vad(r["ruta_wav"])
            log("retranscripción sin VAD:", texto or "(vacía)")
        # La grabación ahora incluye el final de "te escucho" (para no perder tu primera sílaba):
        # si Whisper transcribió la voz de la compu, se saca del principio.
        sin_aviso = re.sub(r"^\s*(te\s+)?escucho[\s.,;:!¡¿?…-]*", "", texto, flags=re.I)
        if sin_aviso != texto:
            log("saqué el 'te escucho' de la compu:", texto, "->", sin_aviso)
        return sin_aviso.strip()

    def retranscribir_sin_vad(ruta):
        import procesamiento
        modelo = transcribir1.MODELOS.get()
        try:
            segmentos, _ = modelo.transcribe(procesamiento.cargar_wav(ruta), language="es", beam_size=1,
                                             vad_filter=False, condition_on_previous_text=False,
                                             without_timestamps=True,
                                             initial_prompt="Sí. Confirmar. Cancelar. Dale. No.")
            return " ".join(s.text.strip() for s in segmentos).strip()
        except Exception as e:
            log("no pude retranscribir:", e)
            return ""
        finally:
            transcribir1.MODELOS.put(modelo)

    def confirmar():
        transcribir1.decir("confirmar")
        log("Para confirmar: ESPACIO y decí 'sí'. Otra tecla = no.")
        if transcribir1.esperar_tecla() != transcribir1.TECLA_ESPACIO:
            return False
        respuesta = escuchar(aviso=False)             # repregunta: sin "te escucho"
        log("respuesta a la confirmación:", respuesta)
        return es_si(respuesta)

    def esperar_espacio():
        while transcribir1.esperar_tecla() != transcribir1.TECLA_ESPACIO:
            pass

    def escuchar_rutina():                        # Escuchar(): ESPACIO, "te escucho", grabar, transcribir
        esperar_voz()
        log("ESPACIO para contestar.")
        esperar_espacio()
        return escuchar(aviso=False)                  # repregunta de la rutina: sin "te escucho"

    if _ERROR_RUTINAS:
        log("rutinas no disponibles (todo va a /pedido):", _ERROR_RUTINAS)

    # ESPACIO sirve SOLO para que el agente escuche (y para contestar un "¿Confirmás?"); adentro de
    # una rutina además termina una grabación o corta una llamada. Las demás teclas no hacen nada.
    # Para cerrar el agente: cerrar esta ventana.
    while True:
        log("Apretá ESPACIO para hablar.")
        esperar_espacio()
        texto = escuchar()
        for _ in range(3):
            if not texto:
                transcribir1.decir("no_entendi")
                break
            if es_solo_cancelar(texto):
                voz.decir("No hay nada para cancelar.")
                break
            # 1) rutinas centrales (diálogos fijos); 2) si no es una, el LLM local + auditor (/pedido)
            if correr_rutina(texto, escuchar_rutina, grabar_hasta_espacio, esperar_espacio):
                break
            r = pedir(texto, confirmar_con=confirmar)
            if not r.get("no_entendido"):
                break
            texto = escuchar()        # "No entendí, repetilo por favor": vuelve a escuchar sin esperar ESPACIO


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--texto", help="saltear la grabación y mandar este pedido")
    ap.add_argument("--confirmar", choices=["si", "no"], default="no", help="(con --texto) respuesta a '¿Confirmás?'")
    ap.add_argument("--respuestas", default="", help="(con --texto) respuestas a las preguntas de una rutina, separadas por |")
    a = ap.parse_args()
    try:
        respuestas = [x.strip() for x in a.respuestas.split("|") if x.strip()]
        return modo_texto(a.texto, a.confirmar, respuestas) if a.texto else modo_voz()
    except KeyboardInterrupt:
        return 0
    finally:
        voz.cerrar()


if __name__ == "__main__":
    sys.exit(main())
