r"""
api/main.py - la API del agente: lo ÚNICO que llama el asistente de voz.

  POST /pedido               {"texto": "..."}  el dictado (ya transcripto; las rutinas fijas de
                             voz\rutinas.py se resuelven antes, en el asistente):
                               1. Claude decide las herramientas: POST AUDITOR_URL/resolver
                                  (resuelto_por_claude / no_entendido / sin_resolver)
                               2. se ejecutan, con TODOS los controles (contactos, límites, confirmación)
                               en paralelo, MODO SOMBRA: el LLM local (gemma4:e4b) propone lo suyo, se
                               guarda en sombra_llm y nunca se ejecuta (api\revisar_sombra.py)
  GET  /vincular             página con los dos QR (whatsmeow y WhatsApp Web)   GET /vincular/estado
  POST /confirmar            {"id": "...", "si": true}   respuesta a un "¿Confirmás?"
  POST /ejecutar             {"herramienta": "...", "argumentos": {...}}   una herramienta directa
  GET  /herramientas         la lista que se le da al LLM (herramientas.py)
  POST /arranque             al iniciar: libreta de contactos + mensajes sin leer + historial lento
  POST /contactos/sincronizar   libreta desde WhatsApp -> base, datos\libreta_contactos.md/.json y hotwords.json
  GET  /contactos            GET /acciones   GET /salud   GET /historial/estado
  POST /voz/esperar          espera a que la voz termine de hablar (el asistente no graba encima)
  GET  /voz/dicho            lo último que se dijo (para pruebas)
  GET  /whatsapp/qr          QR para vincular whatsmeow
  GET  /navegador/captura    foto de la pantalla

Reglas de seguridad (el LLM se equivoca: ver llm/resultados/toolcalling_*.txt):
  - Solo se ejecutan herramientas de la lista (herramientas.py). Cualquier otra cosa, error.
  - Los contactos se buscan en la base: si no existe, es ambiguo o no tiene número, error con
    sugerencias (el asistente se lo dice al usuario), nunca se adivina.
  - El texto de los mensajes se toma LITERAL del dictado (el LLM cambia palabras).
  - Lo que tiene efecto (mandar, responder, reenviar, borrar) SIEMPRE pide confirmación:
    devuelve un id y se ejecuta solo con POST /confirmar.
  - ENVÍO MASIVO IMPOSIBLE POR DISEÑO (ver limites_envio): un destinatario por acción, solo chats con
    conversación previa, 20 s entre envíos, 10 por hora, 40 por día, el mismo texto a 2 chats como
    mucho en 24 h. Topes duros en el código: la configuración solo puede BAJARLOS.
  - Todo queda registrado en la tabla acciones.

Arranque: lo levanta agente.exe (uvicorn en 127.0.0.1:8000).
"""
import difflib
import json
import os
import random
import re
import sys
import threading
import time
import unicodedata
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from herramientas import ENVIOS, HERRAMIENTAS, NOMBRES

AQUI = os.path.dirname(os.path.abspath(__file__))
AGENTE = os.path.dirname(AQUI)
PROYECTO = os.path.dirname(AGENTE)
sys.path.insert(0, os.path.join(AGENTE, "comun"))
import voz  # noqa: E402  (comun\voz.py: la voz de Windows)

DB = ConnectionPool(os.environ["DATABASE_URL"], kwargs={"row_factory": dict_row, "autocommit": True},
                    min_size=1, max_size=6, open=True)
WA = os.environ.get("WHATSAPP_URL", "http://127.0.0.1:8080")
NAV = os.environ.get("NAVEGADOR_URL", "http://127.0.0.1:8090")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
LLM_MODELO = os.environ.get("LLM_MODELO", "gemma4:e4b")
AUDITOR = os.environ.get("AUDITOR_URL", "http://127.0.0.1:8100")
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "90"))   # si el LLM local se cuelga, va al respaldo
TOKEN = os.environ.get("API_TOKEN", "")
ZONA = ZoneInfo(os.environ.get("ZONA", "America/Argentina/Buenos_Aires"))
DATOS = os.environ.get("DATOS_DIR", os.path.join(AGENTE, "datos"))
MEDIA = os.environ.get("MEDIA_DIR", os.path.join(AGENTE, "media"))
HOTWORDS = os.environ.get("HOTWORDS_JSON", os.path.join(PROYECTO, "hotwords.json"))
MIGRACIONES = os.path.join(AGENTE, "db", "migraciones.sql")
HISTORIAL_LENTO = os.environ.get("HISTORIAL_LENTO", "1") != "0"
# Todo lo que tiene efecto pide confirmación SIEMPRE (no es configurable a propósito).
CONFIRMAR = ENVIOS | {"borrar_mensaje"}


def _tope(nombre, defecto, maximo=None, minimo=None):
    """Límite configurable que SOLO se puede hacer más estricto que el tope del código."""
    try:
        v = int(os.environ.get(nombre, defecto))
    except ValueError:
        v = defecto
    if maximo is not None:
        v = min(v, maximo)
    if minimo is not None:
        v = max(v, minimo)
    return v


# ---- topes duros anti-envío-masivo ----
ENVIO_MIN_SEGUNDOS = _tope("ENVIO_MIN_SEGUNDOS", 20, minimo=20)     # se puede subir, nunca bajar de 20
ENVIO_MAX_HORA = _tope("ENVIO_MAX_HORA", 10, maximo=10)             # se puede bajar, nunca pasar de 10
ENVIO_MAX_DIA = _tope("ENVIO_MAX_DIA", 40, maximo=40)
MISMO_TEXTO_MAX_CHATS = 2                                           # el mismo texto, a 2 chats como mucho en 24 h
HOTWORDS_MAX_CARACTERES = _tope("HOTWORDS_MAX_CARACTERES", 550, maximo=550)   # ~223 tokens de Whisper

http = httpx.Client(timeout=90)
memoria = {"ultimo_encontrado": None, "audios": {}}   # lo último leído/buscado ("reenviale eso", "el 2")
pendientes = {}                                       # id -> confirmación pendiente
candado_pendientes = threading.Lock()
historial = {"activo": False, "pedidos": 0, "ultimo": None, "proximo": None, "error": None}


@asynccontextmanager
async def vida(app):
    migrar()
    hilo_voz.start()
    # Modo sombra APAGADO por defecto (piloto 2026-11-30): gemma cargando le quitaba la CPU a Whisper
    # (2,5 s de audio tardaron 27 s en transcribirse). Se prende con SOMBRA=1.
    if os.environ.get("SOMBRA", "0") == "1":
        threading.Thread(target=_precalentar, args=(24,), daemon=True).start()
    threading.Thread(target=chequeo_periodico, daemon=True).start()
    yield
    voz.cerrar()


CHEQUEO_MINUTOS = float(os.environ.get("CHEQUEO_MINUTOS", "30"))


def chequeo_periodico():
    """Pedido del usuario (piloto 2026-11-30): mientras el agente corre, cada 30 minutos un chequeo
    general. Vuelve a leer de whatsmeow todos los contactos y grupos (si alguien cambió de nombre o
    hay contactos nuevos, se actualiza la base), rehace la libreta y las hotwords. Los mensajes y
    chats ya se guardan solos al llegar (whatsmeow)."""
    # Justo después de vincular, los contactos llegan de a poco: chequeos a los 2, 5 y 10 minutos, y
    # después cada CHEQUEO_MINUTOS.
    esperas = [2, 3, 5]
    while True:
        time.sleep((esperas.pop(0) if esperas else CHEQUEO_MINUTOS) * 60)
        try:
            if servicio(WA, "/estado", timeout=10).get("vinculado"):
                r = sincronizar_libreta()
                print(f"[{datetime.now(ZONA):%H:%M}] chequeo general: {json.dumps(r, ensure_ascii=False, default=str)[:300]}",
                      flush=True)
        except Exception as e:
            print(f"[{datetime.now(ZONA):%H:%M}] chequeo general falló: {e}", flush=True)


app = FastAPI(title="linkgestion - agente", lifespan=vida)


class Fallo(Exception):
    """Error que se le explica al usuario (contacto desconocido, falta un dato, límite, etc.)."""


class Plan:
    """Lo que va a hacer una herramienta: un resumen (para confirmar), la función que lo hace y,
    si manda algo a alguien, a quién y qué (para los límites anti-envío-masivo)."""
    def __init__(self, resumen, hacer, envio=None):
        self.resumen, self.hacer, self.envio = resumen, hacer, envio


def control(token):
    if TOKEN and token != TOKEN:
        raise HTTPException(401, "token inválido")


ESCRITURAS_WHATSMEOW = {"/enviar_texto", "/enviar_archivo", "/marcar_leido", "/borrar"}


def servicio(base, ruta, datos=None, timeout=90):
    # Regla del usuario (2026-11-30): whatsmeow es SOLO LECTURA; todo lo que escribe sale por la
    # pantalla (navegador). Hasta que audio, reenviar archivos, marcar leído y borrar estén hechos
    # por el navegador, quedan bloqueados acá.
    if base == WA and ruta in ESCRITURAS_WHATSMEOW:
        raise Fallo("eso todavía no lo puedo hacer: por ahora solo mando mensajes de texto")
    try:
        r = http.post(base + ruta, json=datos, timeout=timeout) if datos is not None else http.get(base + ruta, timeout=timeout)
    except httpx.HTTPError as e:
        nombre = "WhatsApp" if base == WA else "el navegador" if base == NAV else base
        raise Fallo(f"{nombre} no está disponible ({type(e).__name__})")
    try:
        d = r.json()
    except ValueError:
        raise Fallo(f"{ruta}: respuesta inválida ({r.status_code})")
    if r.status_code >= 400 or (isinstance(d, dict) and d.get("ok") is False):
        raise Fallo(d.get("error") or d.get("detail") or r.text[:200])
    return d.get("resultado", d) if isinstance(d, dict) else d


def consulta(sql, *params, uno=False):
    with DB.connection() as c:
        cur = c.execute(sql, params)
        if cur.description is None:
            return None
        return cur.fetchone() if uno else cur.fetchall()


def migrar():
    """db\\migraciones.sql al arrancar (whatsapp.exe hace lo mismo: el candado evita que se pisen)."""
    with open(MIGRACIONES, encoding="utf-8") as f:
        sql = f.read()
    with DB.connection() as c:
        c.execute("SELECT pg_advisory_lock(424242)")
        try:
            c.execute(sql)
        finally:
            c.execute("SELECT pg_advisory_unlock(424242)")


# ---------- la voz: una cola en un hilo (así la API contesta sin esperar a que termine de hablar) ----------

cola_voz = []
hay_voz = threading.Condition()
hablando = {"si": False}


def _trabajar_voz():
    while True:
        with hay_voz:
            while not cola_voz:
                hablando["si"] = False
                hay_voz.notify_all()
                hay_voz.wait()
            que, valor = cola_voz.pop(0)
            hablando["si"] = True
        try:
            voz.reproducir(valor) if que == "reproducir" else voz.decir(valor)
        except Exception as e:
            print("voz:", e, flush=True)


hilo_voz = threading.Thread(target=_trabajar_voz, daemon=True)


def decir(texto, que="decir"):
    if not texto:
        return
    with hay_voz:
        cola_voz.append((que, texto))
        hablando["si"] = True
        hay_voz.notify_all()


def voz_libre(timeout=120):
    fin = time.time() + timeout
    with hay_voz:
        while (cola_voz or hablando["si"]) and time.time() < fin:
            hay_voz.wait(0.5)
    return not (cola_voz or hablando["si"])


# ---------- contactos ----------

def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9 ]", " ", s).split()


VACIAS = {"grupo", "el", "la", "los", "las", "de", "del", "chat", "al", "a"}


def palabras(s):
    return [w for w in norm(s) if w not in VACIAS]


def nombres_de(f):
    return [n for n in [f["nombre"], *(f["alias"] or []), f.get("nombre_agendado"), f.get("nombre_propio"),
                        f.get("empresa")] if n]


def resolver(nombre, obligatorio=True):
    """Nombre dicho por el usuario -> fila de contactos. Nunca adivina: si duda, error."""
    if not (nombre or "").strip():
        if obligatorio:
            raise Fallo("me falta a quién")
        return None
    if isinstance(nombre, (list, tuple)) or re.search(r"[,;]| y ", str(nombre)):
        # Nunca más de un destinatario por acción (anti-envío-masivo)
        if len(re.split(r"[,;]| y ", str(nombre))) > 1 and not _existe_tal_cual(str(nombre)):
            raise Fallo("de a un contacto por vez: no hago acciones para varios destinatarios juntos "
                        "(es a propósito, para que no se pueda mandar en masa)")
    tipo, valor = buscar_contacto(nombre)
    if tipo == "uno":
        if not valor["jid"]:
            raise Fallo(f"conozco a {valor['nombre']} pero no tengo su número o grupo cargado")
        return valor
    if tipo == "varios":
        opciones = sorted({f["nombre"] for f in valor})
        raise Fallo(f"'{nombre}' puede ser {', '.join(opciones[:-1])} o {opciones[-1]}: ¿cuál?" if len(opciones) > 1
                    else f"hay {len(valor)} contactos que se llaman {opciones[0]}: decime el apellido")
    raise Fallo(f"no conozco a '{nombre}'" + (f"; ¿quisiste decir {' o '.join(valor)}?" if valor else ""))


def buscar_contacto(nombre):
    """("uno", fila) | ("varios", [filas]) | ("ninguno", [sugerencias]). Acepta también un jid."""
    nombre = str(nombre or "").strip()
    if re.fullmatch(r"[\d-]+@(s\.whatsapp\.net|g\.us)", nombre):
        f = consulta("SELECT * FROM contactos WHERE jid = %s", nombre, uno=True)
        return ("uno", f) if f else ("ninguno", [])
    filas = consulta("SELECT * FROM contactos")
    buscado = palabras(nombre)
    if not buscado:
        return "ninguno", []
    formas = [(f, palabras(n)) for f in filas for n in nombres_de(f)]
    exactos = {f["id"]: f for f, p in formas if p == buscado}
    candidatos = exactos or {f["id"]: f for f, p in formas if p and (set(buscado) <= set(p) or set(p) <= set(buscado))}
    if not candidatos:
        # Piloto 2026-11-30: "Mari" no encontraba a "Marina" ni a "Mariii". Tercer intento: cada palabra
        # dicha (de 3 letras o más) es el COMIENZO de alguna palabra del nombre. Si hay varios, se pregunta.
        def empieza(p):
            return all(len(b) >= 3 and any(w.startswith(b) for w in p) for b in buscado)
        candidatos = {f["id"]: f for f, p in formas if p and empieza(p)}
    if not candidatos:
        # Cuarto intento: por cómo SUENA (Whisper escribió "Gacho chimi" por "Cacho Schmidt").
        fb = [fonetica(b) for b in buscado]

        def suena(p):
            fp = [fonetica(w) for w in p]
            return all(len(b) >= 3 and any(w == b or w.startswith(b) for w in fp) for b in fb)
        candidatos = {f["id"]: f for f, p in formas if p and suena(p)}
    if not candidatos and buscado and re.fullmatch(r"a[a-z]{3,}", buscado[0]):
        # Último intento: Whisper pega la "a" al nombre ("a Cacho" -> "Acacho"). Solo si con la "a"
        # no apareció nadie de ninguna forma (así "Adela" o "Ana" no se tocan).
        return buscar_contacto(" ".join([buscado[0][1:], *buscado[1:]]))
    if len(candidatos) == 1:
        return "uno", next(iter(candidatos.values()))
    if len(candidatos) > 1:
        return "varios", list(candidatos.values())
    por_texto = {" ".join(p): f["nombre"] for f, p in formas if p}
    parecidos = difflib.get_close_matches(" ".join(buscado), list(por_texto), n=3, cutoff=0.6)
    return "ninguno", sorted({por_texto[p] for p in parecidos})


def fonetica(palabra):
    """Clave de pronunciación en castellano para comparar nombres mal transcriptos:
    gacho/cacho/kacho -> kacho; schmidt/chmid -> chmid; vero/bero; yamil/llamil; hernan/ernan."""
    w = palabra.lower()
    for a, b in (("sch", "ch"), ("sh", "ch"), ("qu", "k"), ("ll", "y"), ("v", "b"), ("z", "s"), ("w", "u")):
        w = w.replace(a, b)
    w = re.sub(r"c(?=[ei])", "s", w)
    w = re.sub(r"g(?=[ei])", "j", w)
    w = w.replace("ch", "\x00")                    # proteger "ch" antes de tocar la c y la h
    w = re.sub(r"[cgq]", "k", w).replace("h", "").replace("\x00", "ch")
    return re.sub(r"(.)\1+", r"\1", w)            # letras repetidas: una sola


def _existe_tal_cual(nombre):
    """Grupos como 'Juan y Ana' existen: la coma o la 'y' solo son varios si no hay uno así."""
    b = palabras(nombre)
    return any(palabras(n) == b for f in consulta("SELECT * FROM contactos") for n in nombres_de(f))


def corto(f):
    """El nombre para decir en voz: el más corto de los conocidos (Paola, alias Pao -> 'Pao')."""
    if not f:
        return ""
    opciones = [n for n in [f["nombre"], *(f["alias"] or [])] if n and len(n) >= 3 and not re.search(r"\d{5}", n)]
    return min(opciones, key=len) if opciones else f["nombre"]


def telefono(c):
    if c["es_grupo"] or not c["jid"].endswith("@s.whatsapp.net"):
        raise Fallo(f"{c['nombre']} es un grupo: no se puede llamar")
    return c["jid"].split("@")[0]


def requerido(texto, que="el mensaje"):
    if not (texto or "").strip():
        raise Fallo(f"me falta {que}")
    return texto.strip()


def destino_navegador(c):
    """Lo que el navegador busca en WhatsApp Web y el título que TIENE que tener el chat abierto."""
    tel = "" if c["es_grupo"] else c["jid"].split("@")[0]
    titulo = c.get("nombre_agendado") or c["nombre"]
    if not c["es_grupo"] and not c.get("nombre_agendado"):
        titulo = ""                 # no agendado: WhatsApp Web muestra el número; se verifica por teléfono
    return {"busqueda": c.get("nombre_agendado") or (c["nombre"] if c["es_grupo"] else tel) or c["nombre"],
            "titulo": titulo, "telefono": tel}


# ---------- anti-envío-masivo ----------

def texto_normal(t):
    return " ".join(norm(t))


def limites_envio(jid, texto, nombre):
    """Tira Fallo si este envío rompe alguna regla. Se controla al armar el pedido Y otra vez justo
    antes de mandar (y el navegador vuelve a controlar por su cuenta)."""
    expl = " Es a propósito: el agente no puede mandar mensajes en masa."
    previa = consulta("SELECT count(*) AS n FROM mensajes WHERE chat_jid = %s AND NOT de_mi", jid, uno=True)["n"]
    if not previa:
        raise Fallo(f"con {nombre} no hay ninguna conversación previa guardada: solo mando a chats donde ya "
                    f"me escribieron." + expl)
    u = consulta("SELECT max(fecha) AS f, count(*) FILTER (WHERE fecha > now() - interval '1 hour') AS hora, "
                 "count(*) FILTER (WHERE fecha > now() - interval '1 day') AS dia FROM envios", uno=True)
    if u["f"] is not None:
        pasaron = (datetime.now(u["f"].tzinfo) - u["f"]).total_seconds()
        if pasaron < ENVIO_MIN_SEGUNDOS:
            raise Fallo(f"tengo que esperar {int(ENVIO_MIN_SEGUNDOS - pasaron) + 1} segundos más: entre un envío y "
                        f"otro pasan al menos {ENVIO_MIN_SEGUNDOS} segundos." + expl)
    if u["hora"] >= ENVIO_MAX_HORA:
        raise Fallo(f"ya mandé {u['hora']} en la última hora, que es el máximo ({ENVIO_MAX_HORA})." + expl)
    if u["dia"] >= ENVIO_MAX_DIA:
        raise Fallo(f"ya mandé {u['dia']} hoy, que es el máximo ({ENVIO_MAX_DIA} por día)." + expl)
    tn = texto_normal(texto)
    if tn:
        otros = consulta("SELECT count(DISTINCT chat_jid) AS n FROM envios WHERE texto_norm = %s AND chat_jid <> %s "
                         "AND fecha > now() - interval '1 day'", tn, jid, uno=True)["n"]
        if otros >= MISMO_TEXTO_MAX_CHATS:
            raise Fallo(f"ese mismo texto ya lo mandé a {otros} chats en las últimas 24 horas, y más de "
                        f"{MISMO_TEXTO_MAX_CHATS} no se puede." + expl)


def registrar_envio(herramienta, jid, texto):
    consulta("INSERT INTO envios (herramienta, chat_jid, texto_norm) VALUES (%s, %s, %s)",
             herramienta, jid, texto_normal(texto))


# ---------- cómo se dicen las cosas ----------

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
DIAS_N = [" ".join(norm(d)) for d in DIAS]


def cuando(fecha):
    f = fecha.astimezone(ZONA)
    hoy = datetime.now(ZONA).date()
    hora = f"{f.hour}:{f.minute:02d}"
    if f.date() == hoy:
        return f"hoy a las {hora}"
    if f.date() == hoy - timedelta(days=1):
        return f"ayer a las {hora}"
    if (hoy - f.date()).days < 7:
        return f"el {DIAS[f.weekday()]} a las {hora}"
    return f"el {f.day}/{f.month} a las {hora}"


TIPOS = {"foto": "imagen", "fotos": "imagen", "imagen": "imagen", "audio": "audio", "audios": "audio",
         "pdf": "documento", "planilla": "documento", "archivo": "documento", "documento": "documento",
         "video": "video"}
CON_NOMBRES = """SELECT m.*, k.id AS chat_id, k.nombre AS chat_nombre, k.alias AS chat_alias, k.es_grupo AS chat_grupo,
                        k2.nombre AS rem_nombre, k2.alias AS rem_alias
                 FROM mensajes m LEFT JOIN contactos k ON k.jid = m.chat_jid
                                 LEFT JOIN contactos k2 ON k2.jid = m.remitente_jid"""


def _quien(m):
    if m["de_mi"]:
        return "Vos"
    if m["rem_nombre"]:
        return corto({"nombre": m["rem_nombre"], "alias": m["rem_alias"]})
    if m["chat_nombre"] and not m["chat_grupo"]:
        return corto({"nombre": m["chat_nombre"], "alias": m["chat_alias"]})
    return "+" + m["remitente_jid"].split("@")[0]


def frase(m, con_chat=True):
    """Un mensaje como se dice en voz alta: "Pao, hoy a las 10:32: ...", "Pao mandó un audio de 15 segundos"."""
    quien, cuando_ = _quien(m), cuando(m["fecha"])
    if con_chat and m["chat_grupo"] and m["chat_nombre"]:
        quien = f"{quien}, en {m['chat_nombre']}"
    if m["tipo"] == "texto":
        texto = (m["texto"] or "").strip()
        return f"{quien}, {cuando_}: {texto}" + ("" if re.search(r"[.?!…]$", texto) else ".")
    verbo = "mandaste" if m["de_mi"] else "mandó"
    if m["tipo"] == "audio":
        dur = f" de {m['segundos']} segundos" if m.get("segundos") else ""
        return f"{quien} {verbo} un audio{dur}, {cuando_}."
    que = {"imagen": "una foto", "video": "un video", "documento": "un archivo"}.get(m["tipo"], "un mensaje")
    detalle = f": {m['texto']}" if m["texto"] else "."
    return f"{quien} {verbo} {que}, {cuando_}{detalle}"


def para_leer(m):
    return {"id": m["id"], "de": "yo" if m["de_mi"] else _quien(m), "chat": m["chat_nombre"] or m["chat_jid"],
            "tipo": m["tipo"], "texto": m["texto"], "archivo": m["archivo"], "segundos": m.get("segundos"),
            "fecha": m["fecha"].astimezone(ZONA).strftime("%Y-%m-%d %H:%M")}


def describir(m):
    que = {"texto": "el mensaje", "audio": "el audio", "imagen": "la foto", "video": "el video",
           "documento": "el archivo"}.get(m["tipo"], "el mensaje")
    detalle = f" «{m['texto'][:50]}»" if m["texto"] else ""
    return f"{que} de {_quien(m)} {cuando(m['fecha'])}{detalle}"


def buscar(contacto="", descripcion="", limite=5):
    cond, params = [], []
    if contacto:
        c = resolver(contacto)
        cond.append("(m.chat_jid = %s OR m.remitente_jid = %s)")
        params += [c["jid"], c["jid"]]
    ws = palabras(descripcion)
    tipos = sorted({TIPOS[w] for w in ws if w in TIPOS})
    if tipos:
        cond.append("m.tipo = ANY(%s)")
        params.append(tipos)
    if "ayer" in ws:
        cond.append("m.fecha >= date_trunc('day', now()) - interval '1 day' AND m.fecha < date_trunc('day', now())")
    cond.append("m.tipo <> 'borrado'")
    filas = consulta(f"{CON_NOMBRES} WHERE {' AND '.join(cond)} ORDER BY m.fecha DESC LIMIT 300", *params)
    claves = [w for w in ws if w not in TIPOS and w != "ayer" and len(w) > 3]
    if claves:
        puntos = lambda m: sum(w in norm(m["texto"] or "") for w in claves)
        filas = sorted((m for m in filas if puntos(m)), key=puntos, reverse=True)
    return filas[:limite]


def numero(texto, defecto, maximo):
    t = " ".join(norm(texto))
    pal = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
           "ocho": 8, "nueve": 9, "diez": 10, "quince": 15, "veinte": 20}
    m = re.search(r"\d+", t)
    n = int(m.group()) if m else next((v for k, v in pal.items() if k in t.split()), defecto)
    return max(1, min(n, maximo))


def archivo_local(m):
    """La ruta del archivo de un mensaje; si no está bajado, se lo pide a whatsapp (con el mensaje crudo)."""
    if m["archivo"] and os.path.exists(m["archivo"]):
        return m["archivo"]
    r = servicio(WA, "/descargar", {"id": m["id"]}, timeout=120)
    return r["archivo"]


# ---------- herramientas (una función por cada una de herramientas.py) ----------

ENVIO = "navegador"   # regla del usuario: los mensajes SIEMPRE salen por la pantalla; whatsmeow es solo lectura


def enviar_texto(c, texto, reenviado=False):
    """Regla del usuario (2026-11-30): se manda SIEMPRE por WhatsApp Web con pyautogui + Playwright.
    whatsmeow es solo de lectura. El "atajo" a cada chat sale de la base que llena whatsmeow: para
    una persona, su número (abre el chat exacto por número); para un grupo, su nombre exacto."""
    return servicio(NAV, "/enviar", dict(destino_navegador(c), texto=texto), timeout=180)


def _plan_texto(herramienta, contacto, mensaje, prefijo):
    c, m = resolver(contacto), requerido(mensaje)
    limites_envio(c["jid"], m, c["nombre"])

    def hacer():
        limites_envio(c["jid"], m, c["nombre"])          # otra vez: pudo pasar tiempo desde el pedido
        r = enviar_texto(c, m)
        registrar_envio(herramienta, c["jid"], m)
        return {"enviado": True, "via": ENVIO, "detalle": r, "decir": f"Listo, se lo mandé a {corto(c)}."}
    return Plan(f"{prefijo} {corto(c)}: «{m}»", hacer, envio=(c["jid"], m))


def t_mandar_mensaje(contacto="", mensaje="", **_):
    return _plan_texto("mandar_mensaje", contacto, mensaje, "Le mando a")


def t_responder(contacto="", mensaje="", **_):
    c = resolver(contacto)
    u = consulta(f"{CON_NOMBRES} WHERE m.chat_jid = %s AND NOT m.de_mi ORDER BY m.fecha DESC LIMIT 1", c["jid"], uno=True)
    plan = _plan_texto("responder", contacto, mensaje, "Le respondo a")
    if u:
        plan.resumen = plan.resumen.replace(":", f" (a lo que mandó {cuando(u['fecha'])}):", 1)
    return plan


def t_mandar_audio(contacto="", mensaje="", archivo="", **_):
    c = resolver(contacto)
    if archivo == "whatsapp-web":
        # Regla del usuario: el audio sale por la pantalla. La nota de voz ya la grabó WhatsApp Web
        # (rutina "mandar un audio", con el micrófono real) y está en pausa: enviar = clic en Enviar.
        limites_envio(c["jid"], "", c["nombre"])

        def hacer_web():
            limites_envio(c["jid"], "", c["nombre"])
            r = servicio(NAV, "/audio/enviar", {}, timeout=60)
            registrar_envio("mandar_audio", c["jid"], "")
            return {"enviado": True, "via": "navegador", "detalle": r, "decir": f"Listo, le mandé el audio a {corto(c)}."}
        return Plan(f"Le mando a {corto(c)} tu nota de voz", hacer_web, envio=(c["jid"], ""))
    if archivo:
        # La grabación del propio usuario (rutina "mandar un audio"): tiene que estar en agente\media
        ruta = os.path.abspath(archivo)
        if os.path.commonpath([ruta, os.path.abspath(MEDIA)]) != os.path.abspath(MEDIA) or not os.path.exists(ruta):
            raise Fallo("el audio tiene que ser una grabación de la carpeta media del agente")
        limites_envio(c["jid"], "", c["nombre"])

        def hacer_grabacion():
            limites_envio(c["jid"], "", c["nombre"])
            r = servicio(WA, "/enviar_archivo", {"jid": c["jid"], "archivo": ruta, "tipo": "audio"}, timeout=180)
            registrar_envio("mandar_audio", c["jid"], "")
            return {"enviado": True, "whatsapp": r, "decir": f"Listo, le mandé el audio a {corto(c)}."}
        return Plan(f"Le mando a {corto(c)} tu grabación", hacer_grabacion, envio=(c["jid"], ""))
    m = requerido(mensaje, "lo que tiene que decir el audio")
    limites_envio(c["jid"], m, c["nombre"])

    def hacer():
        limites_envio(c["jid"], m, c["nombre"])
        os.makedirs(MEDIA, exist_ok=True)
        wav = os.path.join(MEDIA, f"voz-{datetime.now():%Y%m%d-%H%M%S}.wav")
        if voz.activa() and not voz.sintetizar(m, wav):
            raise Fallo("no pude grabar el audio con la voz de Windows")
        r = servicio(WA, "/enviar_archivo", {"jid": c["jid"], "archivo": wav, "tipo": "audio"}, timeout=180)
        registrar_envio("mandar_audio", c["jid"], m)
        return {"enviado": True, "whatsapp": r, "decir": f"Listo, le mandé el audio a {corto(c)}."}
    return Plan(f"Le mando a {corto(c)} un audio con la voz de la computadora que dice: «{m}»", hacer, envio=(c["jid"], m))


def t_leer_mensajes(contacto="", filtro="", **_):
    f = norm(filtro)
    cond, params = ["NOT m.de_mi", "m.tipo <> 'borrado'"], []
    c = resolver(contacto) if contacto else None
    if c:
        cond.append("m.chat_jid = %s")
        params.append(c["jid"])
    if "audio" in f or "audios" in f or "escuchar" in f:
        cond.append("m.tipo = 'audio'")
    if "ultimo" in f:
        limite = 1
    elif "esta" in f and "manana" in f:
        cond.append("m.fecha >= date_trunc('day', now()) AND extract(hour FROM m.fecha AT TIME ZONE %s) < 13")
        params.append(str(ZONA))
        limite = 20
    else:
        cond += ["NOT m.leido", "NOT m.escuchado"]
        limite = 10
    total = consulta(f"SELECT count(*) AS n FROM ({CON_NOMBRES} WHERE {' AND '.join(cond)}) x", *params, uno=True)["n"]
    filas = consulta(f"{CON_NOMBRES} WHERE {' AND '.join(cond)} ORDER BY m.fecha DESC LIMIT {limite}", *params)
    if filas:
        memoria["ultimo_encontrado"] = filas[0]

    def hacer():
        if not filas:
            de = f" de {corto(c)}" if c else ""
            return {"cantidad": 0, "mensajes": [], "decir": f"No hay mensajes nuevos{de}."}
        partes = [frase(m, con_chat=not c) for m in reversed(filas)]
        if total > len(filas):
            partes.insert(0, f"Tenés {total} mensajes; te leo los {len(filas)} más nuevos.")
        consulta("UPDATE mensajes SET escuchado = true WHERE id = ANY(%s)", [m["id"] for m in filas])
        return {"cantidad": len(filas), "mensajes": [para_leer(m) for m in reversed(filas)], "decir": " ".join(partes)}
    return Plan(None, hacer)


def t_ultimos_mensajes(contacto="", cantidad="", **_):
    c = resolver(contacto)
    n = numero(cantidad, 5, 20)
    filas = consulta(f"{CON_NOMBRES} WHERE m.chat_jid = %s AND m.tipo <> 'borrado' ORDER BY m.fecha DESC LIMIT %s",
                     c["jid"], n)
    if filas:
        memoria["ultimo_encontrado"] = filas[0]

    def hacer():
        if not filas:
            return {"cantidad": 0, "mensajes": [], "decir": f"No tengo mensajes guardados de {corto(c)}."}
        intro = f"Los últimos {len(filas)} mensajes de {corto(c)}." if len(filas) > 1 else ""
        decir_ = " ".join([intro] + [frase(m, con_chat=False) for m in reversed(filas)]).strip()
        return {"cantidad": len(filas), "mensajes": [para_leer(m) for m in reversed(filas)], "decir": decir_}
    return Plan(None, hacer)


def t_listar_audios(contacto="", cantidad="", **_):
    c = resolver(contacto)
    n = numero(cantidad, 10, 30)
    filas = consulta(f"{CON_NOMBRES} WHERE m.chat_jid = %s AND m.tipo = 'audio' ORDER BY m.fecha DESC LIMIT %s",
                     c["jid"], n)
    memoria["audios"][c["jid"]] = filas

    def hacer():
        if not filas:
            return {"cantidad": 0, "audios": [], "decir": f"No tengo audios de {corto(c)}."}
        cuenta = "un audio" if len(filas) == 1 else f"{len(filas)} audios"
        partes = [f"De {corto(c)} tengo {cuenta}, del más nuevo al más viejo."]
        for i, m in enumerate(filas, 1):
            dur = f", de {m['segundos']} segundos" if m.get("segundos") else ""
            de = "" if c["es_grupo"] is False else f" de {_quien(m)}"
            partes.append(f"{i}{de}, {cuando(m['fecha'])}{dur}.")
        return {"cantidad": len(filas), "audios": [para_leer(m) for m in filas], "decir": " ".join(partes)}
    return Plan(None, hacer)


def t_reproducir_audio(contacto="", cual="", **_):
    c = resolver(contacto)
    filas = memoria["audios"].get(c["jid"]) or consulta(
        f"{CON_NOMBRES} WHERE m.chat_jid = %s AND m.tipo = 'audio' ORDER BY m.fecha DESC LIMIT 30", c["jid"])
    if not filas:
        raise Fallo(f"no tengo audios de {corto(c)}")
    w = norm(cual)
    if "anteultimo" in w or "penultimo" in w:
        elegido = filas[1] if len(filas) > 1 else None
    elif "ayer" in w:
        ayer = datetime.now(ZONA).date() - timedelta(days=1)
        elegido = next((m for m in filas if m["fecha"].astimezone(ZONA).date() == ayer), None)
    elif re.search(r"\d", " ".join(w)) or any(x in w for x in ("uno", "dos", "tres", "cuatro", "cinco", "primero",
                                                                  "segundo", "tercero")):
        orden = {"primero": 1, "segundo": 2, "tercero": 3}
        i = next((v for k, v in orden.items() if k in w), None) or numero(cual, 1, len(filas))
        elegido = filas[i - 1] if i <= len(filas) else None
    else:
        elegido = filas[0]
    if elegido is None:
        raise Fallo(f"no encontré ese audio de {corto(c)} ({cual})")

    def hacer():
        ruta = archivo_local(elegido)
        aviso = frase(elegido, con_chat=False)
        decir(aviso)
        decir(ruta, "reproducir")
        return {"reproduciendo": ruta, "decir": "", "dicho": aviso}
    return Plan(None, hacer)


def t_reenviar(contacto="", que="", **_):
    c = resolver(contacto)
    m = memoria["ultimo_encontrado"]
    tipos_pedidos = {TIPOS[w] for w in palabras(que) if w in TIPOS}
    if m is None or (tipos_pedidos and m["tipo"] not in tipos_pedidos):
        encontrados = buscar("", que, limite=1)
        m = encontrados[0] if encontrados else None
    if m is None:
        raise Fallo(f"no encontré {que or 'qué reenviar'}")
    texto = m["texto"] or ""
    limites_envio(c["jid"], texto or m["id"], c["nombre"])
    if m["tipo"] == "texto":
        def hacer():
            limites_envio(c["jid"], texto, c["nombre"])
            r = enviar_texto(c, texto, reenviado=True)
            registrar_envio("reenviar", c["jid"], texto)
            return {"enviado": True, "via": ENVIO, "detalle": r, "decir": f"Listo, se lo reenvié a {corto(c)}."}
    elif m["tipo"] in ("audio", "imagen", "video", "documento"):
        def hacer():
            limites_envio(c["jid"], texto or m["id"], c["nombre"])
            ruta = archivo_local(m)
            r = servicio(WA, "/enviar_archivo", {"jid": c["jid"], "archivo": ruta, "tipo": m["tipo"],
                                                 "texto": texto, "reenviado": True}, timeout=180)
            registrar_envio("reenviar", c["jid"], texto or m["id"])
            return {"enviado": True, "whatsapp": r, "decir": f"Listo, se lo reenvié a {corto(c)}."}
    else:
        raise Fallo("ese mensaje no se puede reenviar")
    return Plan(f"Le reenvío a {corto(c)} {describir(m)}", hacer, envio=(c["jid"], texto))


def t_llamar(contacto="", **_):
    c = resolver(contacto)
    tel = telefono(c)

    def hacer():
        r = servicio(NAV, "/llamar", {"telefono": tel}, timeout=120)
        return {"llamando": r, "decir": f"Llamando a {corto(c)}."}
    return Plan(None, hacer)


def t_cortar_llamada(**_):
    return Plan(None, lambda: dict(servicio(NAV, "/cortar", {}) or {}, decir="Corté la llamada."))


def t_marcar_leido(contacto="", **_):
    c = resolver(contacto)
    filas = consulta("SELECT id, remitente_jid FROM mensajes WHERE chat_jid = %s AND NOT leido AND NOT de_mi", c["jid"])

    def hacer():
        if not filas:
            return {"marcados": 0, "decir": f"No había mensajes sin leer de {corto(c)}."}
        servicio(WA, "/marcar_leido", {"chat": c["jid"], "mensajes": [{"id": f["id"], "remitente": f["remitente_jid"]}
                                                                       for f in filas]})
        consulta("UPDATE mensajes SET leido = true WHERE id = ANY(%s)", [f["id"] for f in filas])
        return {"marcados": len(filas), "decir": f"Listo, marqué como leídos los mensajes de {corto(c)}."}
    return Plan(None, hacer)


def t_buscar_mensaje(contacto="", descripcion="", **_):
    filas = buscar(contacto, descripcion)
    if filas:
        memoria["ultimo_encontrado"] = filas[0]

    def hacer():
        if not filas:
            return {"cantidad": 0, "mensajes": [], "decir": "No encontré nada parecido."}
        return {"cantidad": len(filas), "mensajes": [para_leer(m) for m in filas],
                "decir": "Encontré " + frase(filas[0])}
    return Plan(None, hacer)


def t_borrar_mensaje(contacto="", descripcion="", **_):
    cond, params = ["m.de_mi", "m.tipo <> 'borrado'"], []
    if contacto:
        c = resolver(contacto)
        cond.append("m.chat_jid = %s")
        params.append(c["jid"])
    ws = palabras(descripcion)
    dia = next((i for i, d in enumerate(DIAS_N) if d in ws), None)
    if dia is not None:
        cond.append("extract(isodow FROM m.fecha) = %s")
        params.append(dia + 1)
    tipos = sorted({TIPOS[w] for w in ws if w in TIPOS})
    if tipos:
        cond.append("m.tipo = ANY(%s)")
        params.append(tipos)
    m = consulta(f"{CON_NOMBRES} WHERE {' AND '.join(cond)} ORDER BY m.fecha DESC LIMIT 1", *params, uno=True)
    if not m:
        raise Fallo("no encontré ese mensaje entre los que mandaste")

    def hacer():
        servicio(WA, "/borrar", {"chat": m["chat_jid"], "id": m["id"]})
        return {"borrado": True, "decir": "Listo, lo borré."}
    return Plan(f"Borro para todos {describir(m)}, en el chat de {m['chat_nombre'] or m['chat_jid']}", hacer)


def t_terminar(**_):
    return Plan(None, lambda: {"fin": True, "decir": "Listo. Cuando me necesites, apretá espacio."})


FUNCIONES = {n: globals()["t_" + n] for n in NOMBRES}


# ---------- ejecutar una llamada (con confirmación si tiene efecto) ----------

def registrar(herramienta, argumentos, confirmado, ok, salida, ms):
    try:
        consulta("INSERT INTO acciones (herramienta, argumentos, confirmado, ok, salida, duracion_ms) "
                 "VALUES (%s, %s, %s, %s, %s, %s)", herramienta, Jsonb(argumentos or {}), confirmado, ok,
                 Jsonb(salida, dumps=lambda o: json.dumps(o, default=str, ensure_ascii=False)), ms)
    except Exception as e:                     # el registro no debe tirar abajo la acción
        print("no pude registrar la acción:", e, flush=True)


def preparar(herramienta, argumentos):
    """Arma el Plan (sin ejecutar nada). Fallo si la herramienta no existe o faltan datos."""
    if herramienta not in FUNCIONES:
        raise Fallo(f"herramienta desconocida: {herramienta}")
    for k, v in (argumentos or {}).items():
        if isinstance(v, (list, tuple)) and k == "contacto":
            raise Fallo("de a un contacto por vez: no hago acciones para varios destinatarios juntos "
                        "(es a propósito, para que no se pueda mandar en masa)")
    args = {k: str(v) for k, v in (argumentos or {}).items() if v is not None}
    if args.get("jid"):
        # La rutina ya eligió el contacto: se usa su jid directo (tiene que estar en la libreta igual)
        if not re.fullmatch(r"[\d-]+@(s\.whatsapp\.net|g\.us)", args["jid"]):
            raise Fallo("jid inválido")
        args["contacto"] = args.pop("jid")
    return FUNCIONES[herramienta](**args)


def ejecutar_una(herramienta, argumentos, siguientes=(), dictado="", confirmado=False, confirmar_todo=False,
                 id_auditoria=None):
    """Prepara y, si no hace falta confirmar, ejecuta. Devuelve un dict con "decir".
    confirmado=True: ya se confirmó por voz en una rutina (voz\\rutinas.py): se ejecuta directo,
    pero con TODOS los demás controles (contacto, límites anti-masivo, otra vez al mandar).
    confirmar_todo=True (el auditor no pudo revisar): también se confirma lo que tiene efecto y
    normalmente no pide confirmación (llamar)."""
    t0 = time.perf_counter()
    try:
        plan = preparar(herramienta, argumentos)
        pedir_ok = herramienta in CONFIRMAR or (confirmar_todo and herramienta in CON_EFECTO)
        if pedir_ok and not confirmado:
            id_ = uuid.uuid4().hex[:10]
            with candado_pendientes:
                for k in [k for k, p in pendientes.items() if p["vence"] < time.time()]:
                    pendientes.pop(k)
                pendientes[id_] = {"herramienta": herramienta, "argumentos": argumentos, "plan": plan,
                                   "siguientes": list(siguientes), "dictado": dictado, "vence": time.time() + 300,
                                   "confirmar_todo": confirmar_todo, "id_auditoria": id_auditoria}
            resumen = plan.resumen or f"Voy a {herramienta.replace('_', ' ')} ({', '.join(str(v) for v in argumentos.values())})"
            salida = {"ok": True, "necesita_confirmacion": True, "id": id_, "resumen": resumen,
                      "decir": f"{resumen}. ¿Confirmás?"}
            registrar(herramienta, argumentos, False, True, salida, int((time.perf_counter() - t0) * 1000))
            return salida
        resultado = plan.hacer()
        salida = {"ok": True, "resultado": resultado, "decir": (resultado or {}).get("decir", "")}
    except Fallo as e:
        salida = {"ok": False, "error": str(e), "decir": str(e)[:1].upper() + str(e)[1:]}
    except Exception as e:                     # algo inesperado: se avisa, no se cae la API
        print(f"error en {herramienta}:", repr(e), flush=True)
        salida = {"ok": False, "error": f"error interno: {e}", "decir": "Uy, algo salió mal. Mirá el log de la API."}
    registrar(herramienta, argumentos, confirmado, salida["ok"], salida, int((time.perf_counter() - t0) * 1000))
    return salida


# ---------- el LLM (tool calling con Ollama) ----------

SISTEMA = """Sos el asistente de voz de WhatsApp de {usuario}. El usuario te dicta un
pedido y vos llamás a la herramienta que corresponde. Si el pedido tiene dos acciones, hacé dos llamadas, en orden.
Contactos conocidos: {contactos}. Si nombra a alguien que no está en la lista, usá el nombre tal como lo dijo.
Cada llamada es para UN solo contacto. En "mensaje" copiá lo que hay que decir, con las palabras del usuario, sin
agregar ni cambiar nada. 'Recordale a X que ...' es mandarle un mensaje a X. Si el pedido no se puede hacer con las
herramientas, no llames a ninguna y decilo en una frase. Llamá a terminar SOLO si el usuario se despide
explícitamente ("chau", "gracias, eso es todo", "nada más por hoy"); "cancelar" o "no" sueltos no son terminar."""


def nombre_usuario():
    """El nombre de la cuenta vinculada (datos\\usuario.json, lo escribe whatsapp.exe)."""
    try:
        with open(os.path.join(DATOS, "usuario.json"), encoding="utf-8") as f:
            return json.load(f).get("nombre") or "la persona que lo usa"
    except (OSError, ValueError):
        return "la persona que lo usa"


def contactos_para_llm(n=40):
    filas = consulta("""SELECT k.nombre, k.alias, count(m.id) AS n FROM contactos k
                        LEFT JOIN mensajes m ON m.chat_jid = k.jid
                        GROUP BY k.id ORDER BY count(m.id) DESC, k.origen = 'manual' DESC, k.nombre LIMIT %s""", n)
    partes = []
    for f in filas:
        alias = [a for a in (f["alias"] or []) if a and a != f["nombre"]][:2]
        partes.append(f["nombre"] + (f" (alias {', '.join(alias)})" if alias else ""))
    return ", ".join(partes) or "(ninguno cargado)"


def llamar_llm(texto):
    cuerpo = {"model": LLM_MODELO, "stream": False, "think": False, "tools": HERRAMIENTAS, "keep_alive": "30m",
              "messages": [{"role": "system", "content": SISTEMA.format(contactos=contactos_para_llm(),
                                                                        usuario=nombre_usuario())},
                           {"role": "user", "content": texto}],
              "options": {"temperature": 0, "seed": 1, "num_predict": 300,
                          "num_thread": int(os.environ.get("LLM_HILOS", "10"))}}   # como el diagnóstico
    for _ in range(2):
        try:
            r = http.post(OLLAMA + "/api/chat", json=cuerpo, timeout=LLM_TIMEOUT)
        except httpx.HTTPError as e:
            raise Fallo(f"el modelo de lenguaje no está disponible ({type(e).__name__})")
        if r.status_code == 400 and "think" in cuerpo:
            cuerpo.pop("think")                        # modelos que no aceptan "think": reintento sin
            continue
        if r.status_code >= 400:
            raise Fallo(f"el modelo de lenguaje dio error {r.status_code}: {r.text[:150]}")
        return r.json().get("message") or {}
    raise Fallo("el modelo de lenguaje no aceptó el pedido")


# ---- "fiel al dictado": el texto del mensaje sale del dictado, no de lo que reescribió el LLM ----

PREFIJOS = [["que", "diga", "que"], ["que", "le", "diga", "que"], ["que", "diga"], ["diciendo", "que"],
            ["diciendole", "que"], ["que"]]
VERBOS_PEDIDO = {"llama", "decile", "mandale", "leeme", "escribile", "respondele", "contestale", "reenviale", "borra",
                 "marca", "busca", "corta", "avisale", "recordale", "despues", "tambien"}


def fiel_al_dictado(dictado, mensaje_llm, umbral=0.6):
    """El tramo literal del dictado que mejor coincide con lo que armó el LLM (si se parece >= 0.6)."""
    crudas = re.findall(r"\S+", dictado or "")
    normales = [" ".join(norm(w)) for w in crudas]
    objetivo = norm(mensaje_llm)
    if not crudas or not objetivo:
        return mensaje_llm
    n = len(objetivo)
    mejor, mejor_r = None, 0.0
    for i in range(len(crudas)):
        for j in range(i + max(1, n // 2), min(len(crudas), i + 2 * n + 3) + 1):
            tramo = [w for w in normales[i:j] if w]
            r = difflib.SequenceMatcher(None, tramo, objetivo).ratio()
            if r > mejor_r + 1e-9 or (abs(r - mejor_r) < 1e-9 and mejor and (j - i) > (mejor[1] - mejor[0])):
                mejor, mejor_r = (i, j), r
    if not mejor or mejor_r < umbral:
        return mensaje_llm
    i, j = mejor
    # El LLM suele recortar puntas ("llego tarde..." -> "tarde..."): se estira el tramo hasta los
    # bordes naturales del dictado. Para atrás, hasta el "que" (o ":") de "decile que ...", si está a
    # 3 palabras o menos. Para adelante, hasta el fin de la oración, si son 3 palabras o menos y no
    # empieza otro pedido ("... y llamá a Pao").
    for k in range(i - 1, max(-1, i - 4), -1):
        if normales[k] == "que" or crudas[k].endswith(":"):
            i = k + (1 if crudas[k].endswith(":") else 0)
            break
        if re.search(r"[.?!]$", crudas[k]):
            break
    if not re.search(r"[.?!]$", crudas[j - 1]):
        fin = next((k + 1 for k in range(j, min(len(crudas), j + 3)) if re.search(r"[.?!]$", crudas[k])),
                   len(crudas) if len(crudas) - j <= 3 else None)
        extra = normales[j:fin] if fin else []
        otro_pedido = any(a == "y" and b in VERBOS_PEDIDO for a, b in zip(extra, extra[1:]))
        if fin and not otro_pedido:
            j = fin
    for p in PREFIJOS:                                 # "que diga que ya salgo" -> "ya salgo"
        if normales[i:i + len(p)] == p and j - i > len(p):
            i += len(p)
            break
    texto = " ".join(crudas[i:j]).strip(" ,;:")
    texto = re.sub(r"[.]+$", "", texto)                # el punto final del dictado no va
    return texto[:1].upper() + texto[1:] if texto else mensaje_llm


CON_MENSAJE = {"mandar_mensaje", "responder", "mandar_audio"}


def proponer_llamadas(texto):
    """Qué herramientas propone el LLM LOCAL, con los argumentos ya acomodados (el "mensaje" literal
    del dictado). No ejecuta NADA. Hoy solo la usa el MODO SOMBRA (sombra())."""
    m = llamar_llm(texto)
    llamadas = []
    for c in m.get("tool_calls") or []:
        f = c.get("function") or {}
        args = f.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        nombre = f.get("name", "")
        if nombre in CON_MENSAJE and args.get("mensaje"):
            args = dict(args, mensaje_llm=args["mensaje"], mensaje=fiel_al_dictado(texto, str(args["mensaje"])))
        llamadas.append({"herramienta": nombre, "argumentos": args})
    return llamadas, (m.get("content") or "").strip()


# ---- Claude (agente\auditor\, POST /resolver) es el que DECIDE las herramientas ----

CON_EFECTO = ENVIOS | {"borrar_mensaje", "llamar"}
NO_PUEDO = "No puedo procesar ese pedido ahora, probá de nuevo en un rato."


def corregidas(d, dictado):
    """Las llamadas que devuelve Claude, en el formato interno (y fieles al dictado)."""
    salida = []
    for c in d.get("llamadas") or []:
        f = c.get("function") or c
        nombre, args = f.get("name", ""), f.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if nombre in CON_MENSAJE and args.get("mensaje"):
            args = dict(args, mensaje=fiel_al_dictado(dictado, str(args["mensaje"])))
        salida.append({"herramienta": nombre, "argumentos": args})
    return salida


def resolver_claude(dictado, timeout=45):
    """EL tool calling principal: POST AUDITOR_URL/resolver (Claude Code). Lo que devuelve pasa por
    TODOS los controles (contactos, anti-masivo, confirmación de voz en los envíos).
    Devuelve (llamadas, respuesta): llamadas = [] si no hay; la respuesta trae veredicto
    (resuelto_por_claude | sin_resolver | no_entendido) y el motivo (la pregunta para el usuario)."""
    contactos = [x.strip() for x in contactos_para_llm(60).split(",") if x.strip()][:80]
    try:
        r = http.post(AUDITOR + "/resolver", json={"dictado": dictado, "herramientas": HERRAMIENTAS,
                                                   "contactos": contactos}, timeout=timeout)
        r.raise_for_status()
        d = r.json()
        return (corregidas(d, dictado) if d.get("veredicto") == "resuelto_por_claude" or "veredicto" not in d
                else []), d
    except (httpx.HTTPError, ValueError) as e:
        print("Claude (/resolver) no disponible:", type(e).__name__, flush=True)
        return [], {"veredicto": "sin_resolver", "motivo": f"/resolver no respondió ({type(e).__name__})"}


# ---- MODO SOMBRA: el LLM local propone lo suyo para el mismo dictado, se guarda y NUNCA se ejecuta ----

def _clave_llamada(ll):
    a = ll.get("argumentos") or {}
    return (ll.get("herramienta"), " ".join(palabras(a.get("contacto", ""))), texto_normal(a.get("mensaje", "")))


def sombra(dictado, llamadas_claude, respuesta_claude):
    """En otro hilo: pide al LLM local (gemma4:e4b) su propuesta y la compara con la de Claude.
    Si Ollama no está, se saltea sin error. Ver api\\revisar_sombra.py."""
    if os.environ.get("SOMBRA", "0") != "1":
        return
    t0 = time.perf_counter()
    try:
        locales, _ = proponer_llamadas(dictado)
    except Exception as e:                     # Ollama apagado, colgado, etc.: no importa
        print("sombra salteada:", e, flush=True)
        return
    ms = int((time.perf_counter() - t0) * 1000)
    limpiar = lambda ls: [{"herramienta": l["herramienta"], "argumentos": {k: v for k, v in l["argumentos"].items()
                                                                          if k != "mensaje_llm"}} for l in ls]
    coincide = [_clave_llamada(l) for l in locales] == [_clave_llamada(l) for l in llamadas_claude]
    try:
        consulta("INSERT INTO sombra_llm (dictado, propuesta_local, llamadas_claude, veredicto_claude, coincide, ms_local) "
                 "VALUES (%s, %s, %s, %s, %s, %s)", dictado, Jsonb(limpiar(locales)), Jsonb(limpiar(llamadas_claude)),
                 (respuesta_claude or {}).get("veredicto"), coincide, ms)
    except Exception as e:
        print("no pude guardar la sombra:", e, flush=True)


def avisar_confirmacion(id_auditoria, confirmado):
    """POST AUDITOR_URL/confirmacion después de cada confirmación de voz (en otro hilo: no demora)."""
    if id_auditoria is None:
        return
    def mandar():
        try:
            http.post(AUDITOR + "/confirmacion", json={"id": id_auditoria, "confirmado": confirmado}, timeout=10)
        except httpx.HTTPError:
            pass
    threading.Thread(target=mandar, daemon=True).start()


def ejecutar_llamadas(llamadas, dictado="", confirmar_todo=False, id_auditoria=None):
    """PASO 2 de /pedido: ejecuta en orden. La primera que necesita confirmación corta y queda
    pendiente (las que siguen se ejecutan después de confirmar)."""
    resultados, frases = [], []
    for i, ll in enumerate(llamadas):
        args = {k: v for k, v in ll["argumentos"].items() if k != "mensaje_llm"}
        r = ejecutar_una(ll["herramienta"], args, siguientes=llamadas[i + 1:], dictado=dictado,
                         confirmar_todo=confirmar_todo, id_auditoria=id_auditoria)
        resultados.append(dict(r, herramienta=ll["herramienta"], argumentos=ll["argumentos"]))
        if r.get("decir"):
            frases.append(r["decir"])
        if r.get("necesita_confirmacion"):
            return {"ok": True, "necesita_confirmacion": True, "id": r["id"], "resultados": resultados,
                    "decir": " ".join(frases)}
        if not r["ok"]:
            break                                      # si una falla, no seguimos con las otras
    ok = bool(resultados) and all(r["ok"] for r in resultados)
    return {"ok": ok, "necesita_confirmacion": False, "resultados": resultados, "decir": " ".join(frases),
            "fin": any((r.get("resultado") or {}).get("fin") for r in resultados)}


# ---------- endpoints ----------

class Pedido(BaseModel):
    herramienta: str
    argumentos: dict = {}
    confirmado: bool = False          # True = ya confirmado por voz en una rutina (la API no habla)


class Dictado(BaseModel):
    texto: str


class Confirmacion(BaseModel):
    id: str
    si: bool


@app.get("/herramientas")
def herramientas():
    return HERRAMIENTAS


@app.post("/ejecutar")
def ejecutar(p: Pedido, x_token: str = Header("")):
    control(x_token)
    r = ejecutar_una(p.herramienta, p.argumentos, confirmado=p.confirmado)
    if not p.confirmado:                       # en las rutinas, la que habla es la rutina
        decir(r.get("decir"))
    return r


@app.get("/contactos/resolver")
def contactos_resolver(nombre: str = ""):
    """Para las rutinas: {contacto} | {ambiguos: [...]} | {no_encontrado, sugerencias}."""
    # Piloto 2026-11-30: la rutina decía el número entero ("+549XXXXXXXXXX") porque "nombre" quedó con
    # el número al renombrar el contacto. Lo que se DICE es siempre un nombre; el número nunca.
    def para_decir(f):
        for n in (f.get("nombre_agendado"), f.get("nombre_propio"), f["nombre"], corto(f)):
            if n and not re.fullmatch(r"\+?[\d\s-]+", n.strip()):
                return n.strip()
        return corto(f) or "ese contacto"
    corta = lambda f: {"nombre": para_decir(f), "jid": f["jid"], "es_grupo": f["es_grupo"], "corto": corto(f)}
    tipo, valor = buscar_contacto(nombre)
    if tipo == "uno":
        return {"contacto": corta(valor)}
    if tipo == "varios":
        return {"ambiguos": [corta(f) for f in valor]}
    return {"no_encontrado": nombre, "sugerencias": valor}


@app.post("/pedido")
def pedido(d: Dictado, x_token: str = Header("")):
    control(x_token)
    texto = (d.texto or "").strip()
    if not texto:
        return {"ok": False, "error": "no llegó texto", "decir": "No te escuché."}
    t0 = time.perf_counter()
    # 1. Claude decide las herramientas (las rutinas fijas ya las resolvió antes el asistente)
    llamadas, claude = resolver_claude(texto)
    veredicto = claude.get("veredicto")
    # 2. modo sombra: el LLM local, en otro hilo, solo para registrar (nunca se ejecuta)
    threading.Thread(target=sombra, args=(texto, llamadas, claude), daemon=True).start()
    if veredicto == "no_entendido":
        r = NO_ENTENDIDO(claude)
    elif veredicto not in ("resuelto_por_claude", None) or (veredicto is None and not llamadas):
        r = {"ok": False, "llamadas": [], "decir": NO_PUEDO, "motivo": claude.get("motivo")}   # sin_resolver, caído, sin cupo
    elif not llamadas:
        r = {"ok": False, "llamadas": [], "decir": claude.get("motivo") or "No entendí qué hacer. ¿Me lo repetís?"}
    else:
        # 3. ejecutar con TODOS los controles (contactos, anti-masivo, confirmación de voz en los envíos)
        r = ejecutar_llamadas(llamadas, texto, id_auditoria=claude.get("id"))
        r["llamadas"] = llamadas
    r["claude"] = {k: claude.get(k) for k in ("veredicto", "motivo", "ms", "id")}
    r["segundos"] = round(time.perf_counter() - t0, 1)
    decir(r.get("decir"))
    return r


def NO_ENTENDIDO(d):
    """La transcripción no tiene sentido: no se ejecuta nada y el asistente vuelve a escuchar solo."""
    return {"ok": False, "no_entendido": True, "llamadas": [], "motivo": d.get("motivo"),
            "decir": "No entendí, repetilo por favor."}


@app.post("/confirmar")
def confirmar(c: Confirmacion, x_token: str = Header("")):
    control(x_token)
    with candado_pendientes:
        p = pendientes.pop(c.id, None)
    if not p or p["vence"] < time.time():
        r = {"ok": False, "error": "no hay nada pendiente con ese id (o venció)", "decir": "Eso ya venció; pedímelo de nuevo."}
        decir(r["decir"])
        return r
    avisar_confirmacion(p.get("id_auditoria"), c.si)          # el auditor anota si el usuario confirmó
    if not c.si:
        r = {"ok": True, "cancelado": True, "decir": "Listo, no lo hago."}
        registrar(p["herramienta"], p["argumentos"], False, True, r, 0)
        decir(r["decir"])
        return r
    t0 = time.perf_counter()
    try:
        resultado = p["plan"].hacer()
        r = {"ok": True, "resultado": resultado, "decir": (resultado or {}).get("decir", "Listo.")}
    except Fallo as e:
        r = {"ok": False, "error": str(e), "decir": f"No se pudo: {e}"}
    registrar(p["herramienta"], p["argumentos"], True, r["ok"], r, int((time.perf_counter() - t0) * 1000))
    if r["ok"] and p["siguientes"]:
        siguiente = ejecutar_llamadas(p["siguientes"], p["dictado"], confirmar_todo=p.get("confirmar_todo", False),
                                      id_auditoria=p.get("id_auditoria"))
        siguiente["decir"] = " ".join(x for x in (r["decir"], siguiente.get("decir")) if x)
        siguiente["anterior"] = r
        r = siguiente
    decir(r.get("decir"))
    return r


@app.post("/voz/esperar")
def voz_esperar(segundos: int = 120):
    return {"libre": voz_libre(min(segundos, 600))}


@app.get("/voz/dicho")
def voz_dicho():
    return [list(x) for x in voz.DICHO]


@app.get("/salud")
def salud():
    estado = {}
    try:
        consulta("SELECT 1")
        estado["db"] = "ok"
    except Exception as e:
        estado["db"] = f"error: {e}"
    for nombre, base in (("whatsapp", WA), ("navegador", NAV)):
        try:
            estado[nombre] = servicio(base, "/estado", timeout=5)
        except Exception as e:
            estado[nombre] = f"error: {e}"
    try:
        estado["ollama"] = "ok" if http.get(OLLAMA + "/api/version", timeout=3).status_code == 200 else "error"
    except httpx.HTTPError as e:
        estado["ollama"] = f"error: {type(e).__name__}"
    try:
        a = http.get(AUDITOR + "/estado", timeout=3).json()
        # "listo" o "probando" (la prueba inicial todavía corre) = anda; "no disponible: motivo" = no
        estado["auditor"] = "ok" if a.get("estado") in ("listo", "probando") or a.get("ok") else a.get("estado", "error")
    except (httpx.HTTPError, ValueError) as e:
        estado["auditor"] = f"no disponible ({type(e).__name__})"
    estado["historial"] = historial
    return estado


# ---------- libreta de contactos ----------

def limpiar_nombre(s):
    """Sin emojis ni símbolos raros: letras, números, espacios y . ' - &"""
    s = "".join(ch if (unicodedata.category(ch)[0] in "LN" or ch in " .'-&") else " " for ch in (s or ""))
    s = re.sub(r"\s+", " ", s).strip(" .-'&")
    return s[:40]


class Contacto(BaseModel):
    nombre: str
    alias: list[str] = []
    telefono: str = ""      # 5493624000000 (con código de país, sin + ni espacios)
    jid: str = ""           # o directamente el jid (grupos: ...@g.us)
    es_grupo: bool = False


@app.get("/contactos")
def contactos():
    return consulta("SELECT * FROM contactos ORDER BY nombre")


@app.post("/contactos")
def guardar_contacto(c: Contacto, x_token: str = Header("")):
    control(x_token)
    jid = c.jid or (re.sub(r"\D", "", c.telefono) + "@s.whatsapp.net" if c.telefono else None)
    es_grupo = c.es_grupo or bool(jid and jid.endswith("@g.us"))
    if jid:
        return consulta("""INSERT INTO contactos (nombre, alias, jid, es_grupo) VALUES (%s, %s, %s, %s)
                           ON CONFLICT (jid) DO UPDATE SET nombre = EXCLUDED.nombre, alias = EXCLUDED.alias
                           RETURNING *""", c.nombre, c.alias, jid, es_grupo, uno=True)
    return consulta("INSERT INTO contactos (nombre, alias, es_grupo) VALUES (%s, %s, %s) RETURNING *",
                    c.nombre, c.alias, es_grupo, uno=True)


def sincronizar_libreta():
    """WhatsApp -> tabla contactos (upsert por jid) -> libreta_contactos.md/.json -> hotwords.json."""
    cambio_cuenta = revisar_cambio_de_cuenta()
    wa = servicio(WA, "/contactos")
    try:
        grupos = servicio(WA, "/grupos")
    except Fallo:
        grupos = []
    entradas = []
    for x in wa:
        nombre = limpiar_nombre(x.get("agendado") or x.get("nombre_propio") or x.get("empresa")
                                or x.get("nombre_historial")) or "+" + x["jid"].split("@")[0]
        entradas.append(dict(x, nombre=nombre, es_grupo=bool(x.get("es_grupo"))))
    for g in grupos:
        entradas = [e for e in entradas if e["jid"] != g["jid"]]
        entradas.append({"jid": g["jid"], "nombre": limpiar_nombre(g.get("nombre")) or g["jid"], "agendado": "",
                         "nombre_pila": "", "nombre_propio": "", "empresa": "", "es_grupo": True})
    nuevos = 0
    for e in entradas:
        r = consulta("""INSERT INTO contactos (nombre, alias, jid, es_grupo, nombre_agendado, nombre_propio, nombre_pila,
                                               empresa, origen, actualizado)
                        VALUES (%s, '{}', %s, %s, NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''), NULLIF(%s, ''), 'whatsapp', now())
                        ON CONFLICT (jid) DO UPDATE SET
                            nombre = CASE WHEN contactos.origen = 'manual' THEN contactos.nombre ELSE EXCLUDED.nombre END,
                            es_grupo = EXCLUDED.es_grupo,
                            nombre_agendado = COALESCE(EXCLUDED.nombre_agendado, contactos.nombre_agendado),
                            nombre_propio = COALESCE(EXCLUDED.nombre_propio, contactos.nombre_propio),
                            nombre_pila = COALESCE(EXCLUDED.nombre_pila, contactos.nombre_pila),
                            empresa = COALESCE(EXCLUDED.empresa, contactos.empresa), actualizado = now()
                        RETURNING (xmax = 0) AS nuevo""",
                     e["nombre"], e["jid"], e["es_grupo"], limpiar_nombre(e.get("agendado")),
                     limpiar_nombre(e.get("nombre_propio")), limpiar_nombre(e.get("nombre_pila")),
                     limpiar_nombre(e.get("empresa")), uno=True)
        nuevos += bool(r and r["nuevo"])

    # Contactos que ya no están en WhatsApp (los borraste del teléfono): afuera. Solo si la lista que llegó
    # es completa (justo después de vincular, whatsmeow todavía no recibió todos y no hay que borrar nada).
    sacados = 0
    existentes = consulta("SELECT count(*) AS n FROM contactos WHERE origen = 'whatsapp'", uno=True)["n"]
    if entradas and len(entradas) >= 0.7 * existentes:
        r = consulta("DELETE FROM contactos WHERE origen = 'whatsapp' AND NOT (jid = ANY(%s)) RETURNING id",
                     [e["jid"] for e in entradas])
        sacados = len(r or [])
    # Los manuales sin número (de una instalación vieja) no sirven para nada: afuera.
    consulta("DELETE FROM contactos WHERE origen = 'manual' AND jid IS NULL")

    # Los manuales sin número (init.sql: Paola, Jaim...) se fusionan como alias si hay UNA sola coincidencia
    fusionados, para_revisar = [], {}
    wa_filas = consulta("SELECT * FROM contactos WHERE origen = 'whatsapp' AND jid IS NOT NULL")
    for k in consulta("SELECT * FROM contactos WHERE jid IS NULL"):
        nombres_k = [palabras(n) for n in [k["nombre"], *(k["alias"] or [])]]
        coinciden = [w for w in wa_filas if w["es_grupo"] == k["es_grupo"]
                     and any(n and any(set(n) <= set(palabras(x)) for x in nombres_de(w)) for n in nombres_k)]
        if len(coinciden) == 1:
            w = coinciden[0]
            alias = list(dict.fromkeys([*(w["alias"] or []), k["nombre"], *(k["alias"] or [])]))
            consulta("UPDATE contactos SET alias = %s WHERE id = %s", alias, w["id"])
            consulta("UPDATE recordatorios SET contacto_id = %s WHERE contacto_id = %s", w["id"], k["id"])
            consulta("DELETE FROM contactos WHERE id = %s", k["id"])
            fusionados.append(f"{k['nombre']} -> {w['nombre']}")
        else:
            para_revisar[k["nombre"]] = [f"{w['nombre']} ({w['jid']})" for w in coinciden[:5]] or "sin coincidencias"

    libreta = escribir_libreta()
    hw = actualizar_hotwords()
    return {"contactos_whatsapp": len(entradas), "nuevos": nuevos, "sacados": sacados, "cambio_de_cuenta": cambio_cuenta,
            "fusionados": fusionados, "para_revisar": para_revisar, "libreta": libreta, "hotwords": hw}


def restaurar_por_defecto():
    """hotwords.json y estilo.txt vuelven a los de agente\\defecto (sin nombres de ningún usuario); la
    sincronización agrega enseguida los contactos de la cuenta nueva."""
    import shutil
    for nombre, destino in (("hotwords.json", HOTWORDS), ("estilo.txt", os.path.join(PROYECTO, "estilo.txt"))):
        origen = os.path.join(AGENTE, "defecto", nombre)
        if os.path.exists(origen):
            shutil.copyfile(origen, destino)


def revisar_cambio_de_cuenta():
    """Si se vinculó OTRA cuenta de WhatsApp (otro número), se borra todo lo de la anterior: contactos,
    chats, mensajes y envíos. Así no quedan mezclados ni como hotwords. Devuelve la cuenta nueva o None."""
    try:
        numero = (servicio(WA, "/estado", timeout=10) or {}).get("numero") or ""
    except Fallo:
        return None
    if not numero:
        return None
    archivo = os.path.join(DATOS, "cuenta.json")
    anterior = ""
    try:
        with open(archivo, encoding="utf-8") as fh:
            anterior = json.load(fh).get("numero", "")
    except (OSError, ValueError):
        pass
    if anterior == numero:
        return None
    if anterior:
        for tabla in ("mensajes", "chats", "envios", "contactos"):
            try:
                consulta(f"DELETE FROM {tabla}")
            except Exception as e:
                print(f"no pude vaciar {tabla}: {e}", flush=True)
        print(f"Cuenta nueva ({numero}, antes {anterior}): borré los datos de la cuenta anterior", flush=True)
        restaurar_por_defecto()
    os.makedirs(DATOS, exist_ok=True)
    with open(archivo, "w", encoding="utf-8") as fh:
        json.dump({"numero": numero, "desde": f"{datetime.now(ZONA):%Y-%m-%d %H:%M}"}, fh)
    return numero


def filas_libreta():
    return consulta("""SELECT k.*, count(m.id) AS mensajes FROM contactos k LEFT JOIN mensajes m ON m.chat_jid = k.jid
                       GROUP BY k.id ORDER BY count(m.id) DESC, k.nombre""")


def escribir_libreta():
    os.makedirs(DATOS, exist_ok=True)
    filas = filas_libreta()
    md = os.path.join(DATOS, "libreta_contactos.md")
    js = os.path.join(DATOS, "libreta_contactos.json")
    celda = lambda s: str(s or "").replace("|", "/")
    lineas = [f"# Libreta de contactos ({datetime.now(ZONA):%Y-%m-%d %H:%M})", "",
              "La arma el agente sola desde WhatsApp. Ordenada por cantidad de mensajes guardados.", "",
              "| Nombre | Alias | Agendado como | Nombre propio | Empresa | Tipo | Número / grupo | Mensajes |",
              "|---|---|---|---|---|---|---|---|"]
    for f in filas:
        numero_ = (f["jid"] or "(sin número)").split("@")[0]
        lineas.append("| " + " | ".join(celda(x) for x in [f["nombre"], ", ".join(f["alias"] or []), f["nombre_agendado"],
                                                            f["nombre_propio"], f["empresa"],
                                                            "grupo" if f["es_grupo"] else "persona", numero_,
                                                            f["mensajes"]]) + " |")
    with open(md, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lineas) + "\n")
    with open(js, "w", encoding="utf-8") as fh:
        json.dump([{k: f[k] for k in ("nombre", "alias", "jid", "es_grupo", "nombre_agendado", "nombre_propio",
                                      "nombre_pila", "empresa", "origen", "mensajes")} for f in filas],
                  fh, ensure_ascii=False, indent=2)
    return {"md": md, "json": js, "cantidad": len(filas)}


CLAVES_WA = ("contactos_whatsapp", "grupos_whatsapp")


def actualizar_hotwords():
    """Los nombres de WhatsApp más usados pasan a hotwords.json, en claves propias, sin tocar las
    manuales y sin pasar el límite total (~550 caracteres = ~223 tokens de Whisper)."""
    if not os.path.exists(HOTWORDS):
        return {"error": f"no existe {HOTWORDS}"}
    with open(HOTWORDS, encoding="utf-8") as fh:
        datos = json.load(fh)
    manuales = [w for k, v in datos.items() if not k.startswith("_") and k not in CLAVES_WA and isinstance(v, list)
                for w in v]
    conocidos = {" ".join(norm(w)) for w in manuales}
    largo = len(", ".join(manuales))
    personas, grupos = [], []
    for f in filas_libreta():
        if not f["jid"] or f["origen"] != "whatsapp":
            continue
        nombre = limpiar_nombre(f["nombre_agendado"] or f["nombre"] or f["nombre_propio"])
        clave = " ".join(norm(nombre))
        if len(nombre) < 2 or not re.search(r"[^\W\d_]", nombre) or clave in conocidos:
            continue
        # Piloto 2026-11-30: nombres de grupos largos, números y "Aaa" en las hotwords hicieron alucinar
        # a Whisper (salió hasta texto en coreano). Solo personas, nombres cortos, sin dígitos, sin
        # letras repetidas tipo "Aaa"/"Mariii", hasta 3 palabras, y como mucho 12.
        if (f["es_grupo"] or re.search(r"\d", nombre) or len(nombre) > 22 or len(nombre.split()) > 3
                or re.search(r"(.)\1\1", nombre.lower()) or len(personas) >= 12):
            continue
        costo = len(nombre) + 2                        # ", " entre palabra y palabra
        if largo + costo > HOTWORDS_MAX_CARACTERES:
            continue                                   # no entra: prueba con el siguiente (más corto)
        largo += costo
        conocidos.add(clave)
        (grupos if f["es_grupo"] else personas).append(nombre)
    nuevo = {k: v for k, v in datos.items() if k not in CLAVES_WA and k != "_whatsapp"}
    nuevo["contactos_whatsapp"] = personas
    nuevo["grupos_whatsapp"] = grupos
    nuevo["_whatsapp"] = (f"contactos_whatsapp y grupos_whatsapp los escribe el agente (libreta de WhatsApp, "
                          f"{datetime.now(ZONA):%Y-%m-%d %H:%M}), los más usados primero. No editarlas a mano: se pisan. "
                          f"Total hasta ~{HOTWORDS_MAX_CARACTERES} caracteres contando las claves manuales "
                          f"(~223 tokens de Whisper). Cambiar hotwords cambia el WER.")
    cambio = {k: datos.get(k) for k in CLAVES_WA} != {k: nuevo[k] for k in CLAVES_WA}
    if cambio or "_whatsapp" not in datos:
        temporal = HOTWORDS + ".tmp"
        with open(temporal, "w", encoding="utf-8") as fh:
            json.dump(nuevo, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(temporal, HOTWORDS)
    total = len(", ".join(w for k, v in nuevo.items() if not k.startswith("_") and isinstance(v, list) for w in v))
    return {"archivo": HOTWORDS, "personas": len(personas), "grupos": len(grupos), "caracteres": total,
            "cambio": cambio}


@app.post("/contactos/sincronizar")
def sincronizar(x_token: str = Header("")):
    control(x_token)
    try:
        return sincronizar_libreta()
    except Fallo as e:
        raise HTTPException(503, str(e))


# ---------- arranque: libreta + sin leer + historial lento ----------

def resumen_sin_leer():
    filas = consulta(f"""SELECT coalesce(k.nombre, m.chat_jid) AS chat, k.alias, count(*) AS n
                         FROM mensajes m LEFT JOIN contactos k ON k.jid = m.chat_jid
                         WHERE NOT m.leido AND NOT m.escuchado AND NOT m.de_mi AND m.tipo <> 'borrado'
                         GROUP BY 1, 2 ORDER BY 3 DESC""")
    total = sum(f["n"] for f in filas)
    if not total:
        return {"total": 0, "chats": [], "decir": "No tenés mensajes nuevos."}
    nombres = [corto({"nombre": f["chat"], "alias": f["alias"]}) for f in filas[:3]]
    de = ", ".join(nombres[:-1]) + (" y " if len(nombres) > 1 else "") + nombres[-1]
    mas = f" y {len(filas) - 3} chats más" if len(filas) > 3 else ""
    return {"total": total, "chats": [dict(chat=f["chat"], n=f["n"]) for f in filas],
            "decir": f"Tenés {total} {'mensaje nuevo' if total == 1 else 'mensajes nuevos'} de {de}{mas}."}


@app.post("/arranque")
def arranque(x_token: str = Header("")):
    control(x_token)
    r = {}
    try:
        wa = servicio(WA, "/estado", timeout=10)
        r["whatsapp"] = wa
        if wa.get("vinculado"):
            r["libreta"] = sincronizar_libreta()
        else:
            r["libreta"] = "WhatsApp no está vinculado: escaneá el QR en http://127.0.0.1:8000/whatsapp/qr"
    except Fallo as e:
        r["libreta"] = f"no se pudo: {e}"
    r["sin_leer"] = resumen_sin_leer()
    # Precalentar el LLM con el MISMO prompt (sistema + herramientas): Ollama guarda ese comienzo y el
    # primer pedido de verdad tarda segundos en vez de ~40 s (medido 2026-11-30 en esta PC).
    if os.environ.get("SOMBRA", "0") == "1":                 # sin sombra no se usa el LLM local
        threading.Thread(target=lambda: _precalentar(), daemon=True).start()
    if HISTORIAL_LENTO and not historial["activo"]:
        threading.Thread(target=historial_lento, daemon=True).start()
    r["decir"] = r["sin_leer"]["decir"]
    return r


def _precalentar(intentos=1):
    if os.environ.get("PRECALENTAR", "1") == "0":
        return
    for i in range(intentos):
        t0 = time.perf_counter()
        try:
            llamar_llm("Hola")
            print(f"LLM precalentado en {time.perf_counter() - t0:.1f} s", flush=True)
            return
        except Exception as e:
            if i == intentos - 1:
                print("no pude precalentar el LLM:", e, flush=True)
            time.sleep(5)


def historial_lento():
    """En segundo plano y LENTO a propósito: pide la última semana de UN chat por vez, con pausas
    al azar de 30 a 120 s entre pedidos (para no llamar la atención de WhatsApp)."""
    historial["activo"] = True
    try:
        while True:
            try:
                vinculado = servicio(WA, "/estado", timeout=10).get("vinculado")
            except Fallo:
                vinculado = False
            chat = None
            if vinculado:
                chat = consulta("""SELECT x.jid FROM (SELECT chat_jid AS jid, min(fecha) AS desde FROM mensajes
                                                      GROUP BY chat_jid) x
                                   LEFT JOIN chats c ON c.jid = x.jid
                                   WHERE x.desde > now() - interval '7 days'
                                     AND (c.historial_pedido IS NULL OR c.historial_pedido < now() - interval '1 day')
                                     AND x.jid NOT LIKE '%%@broadcast' AND x.jid NOT LIKE '%%@newsletter'
                                   ORDER BY x.desde DESC LIMIT 1""", uno=True)
            if chat:
                try:
                    servicio(WA, "/historial", {"chat": chat["jid"], "cantidad": 50}, timeout=30)
                    historial["pedidos"] += 1
                    historial["error"] = None
                except Fallo as e:
                    historial["error"] = str(e)
                consulta("""INSERT INTO chats (jid, historial_pedido) VALUES (%s, now())
                            ON CONFLICT (jid) DO UPDATE SET historial_pedido = now()""", chat["jid"])
                historial["ultimo"] = chat["jid"]
                pausa = random.uniform(30, 120)
            else:
                pausa = 600                            # nada pendiente (o no vinculado): mirar en 10 minutos
            historial["proximo"] = (datetime.now(ZONA) + timedelta(seconds=pausa)).strftime("%H:%M:%S")
            time.sleep(pausa)
    finally:
        historial["activo"] = False


@app.get("/historial/estado")
def historial_estado():
    return historial


@app.get("/acciones")
def acciones(n: int = 20):
    return consulta("SELECT * FROM acciones ORDER BY id DESC LIMIT %s", min(n, 200))


@app.get("/whatsapp/qr")
def qr():
    try:
        r = http.get(WA + "/qr", timeout=10)
    except httpx.HTTPError as e:
        raise HTTPException(503, f"whatsapp no está disponible: {e}")
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    return Response(r.content, media_type="image/png")


@app.get("/navegador/qr")
def qr_web():
    try:
        r = http.get(NAV + "/qr", timeout=15)
    except httpx.HTTPError as e:
        raise HTTPException(503, f"el navegador no está disponible: {e}")
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    return Response(r.content, media_type="image/png")


@app.get("/vincular/estado")
def vincular_estado():
    """¿Están vinculados whatsmeow y WhatsApp Web? (lo mira el asistente y la página /vincular)"""
    estado = {}
    for nombre, base in (("whatsapp", WA), ("web", NAV)):
        try:
            estado[nombre] = bool(servicio(base, "/estado", timeout=5).get("vinculado"))
        except Fallo:
            estado[nombre] = None                      # el servicio no contesta (todavía)
    estado["listo"] = estado["whatsapp"] is True and estado["web"] is True
    return estado


PAGINA_VINCULAR = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vincular WhatsApp</title>
<style>
 body{font-family:Segoe UI,Arial,sans-serif;background:#f4f6f5;color:#1b1f1d;margin:0;padding:24px}
 h1{font-size:22px;margin:0 0 6px} p{margin:4px 0 16px;color:#46504b}
 .fila{display:flex;gap:24px;flex-wrap:wrap} .caja{background:#fff;border-radius:12px;padding:18px;flex:1;min-width:300px;
 box-shadow:0 1px 4px rgba(0,0,0,.08)} .caja h2{font-size:17px;margin:0 0 8px}
 .qr{width:300px;height:300px;display:flex;align-items:center;justify-content:center;background:#fafafa;border:1px solid #e3e6e4}
 .qr img{max-width:100%;max-height:100%} .ok{color:#137a3a;font-weight:600;font-size:18px}
 ol{padding-left:20px;color:#46504b} #listo{display:none;margin-top:20px;font-size:20px;color:#137a3a;font-weight:600}
</style></head><body>
<h1>Vincular WhatsApp con el agente</h1>
<p>Hay que escanear <b>los dos</b> códigos con el teléfono: en WhatsApp, <b>Configuración &rsaquo; Dispositivos vinculados
&rsaquo; Vincular un dispositivo</b>. Esta página se actualiza sola.</p>
<div class="fila">
 <div class="caja"><h2>1. Servicio del agente (lectura de mensajes)</h2><div class="qr" id="qr1">esperando el código...</div>
  <div id="e1"></div></div>
 <div class="caja"><h2>2. WhatsApp Web (para mandar mensajes y llamar)</h2><div class="qr" id="qr2">esperando el código...</div>
  <div id="e2"></div></div>
</div>
<div id="listo">Listo, podés cerrar esta ventana.</div>
<script>
function poner(id, url, vinculado, servicio) {
  const caja = document.getElementById('qr' + id), estado = document.getElementById('e' + id);
  if (vinculado === true) { caja.innerHTML = '<span class="ok">vinculado &#10003;</span>'; estado.textContent = ''; return; }
  if (vinculado === null) { caja.textContent = 'el servicio todavía no arrancó...'; return; }
  const img = new Image();
  img.onload = () => { caja.innerHTML = ''; caja.appendChild(img); };
  img.onerror = () => { caja.textContent = 'esperando el código...'; };
  img.src = url + '?t=' + Date.now();
  estado.textContent = 'Escaneá este código con el teléfono.';
}
async function mirar() {
  try {
    const e = await (await fetch('/vincular/estado', {cache: 'no-store'})).json();
    poner(1, '/whatsapp/qr', e.whatsapp); poner(2, '/navegador/qr', e.web);
    document.getElementById('listo').style.display = e.listo ? 'block' : 'none';
  } catch (err) {}
}
mirar(); setInterval(mirar, 3000);
</script></body></html>"""


@app.get("/vincular")
def vincular():
    return Response(PAGINA_VINCULAR, media_type="text/html; charset=utf-8")


@app.get("/navegador/captura")
def captura():
    try:
        r = http.get(NAV + "/captura", timeout=20)
    except httpx.HTTPError as e:
        raise HTTPException(503, f"el navegador no está disponible: {e}")
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.text)
    return Response(r.content, media_type="image/png")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("API_PUERTO", "8000")))
