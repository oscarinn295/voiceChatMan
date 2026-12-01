r"""
pruebas/servicios_falsos.py - imita a whatsapp, al navegador y a Ollama para probar la API sin
WhatsApp real y sin cargar ningún modelo (no manda nada a nadie).

  whatsapp falso  (127.0.0.1:18080): /estado /contactos /grupos /qr /enviar_archivo /marcar_leido
                                     /borrar /historial /descargar
  navegador falso (127.0.0.1:18090): /estado /enviar /llamar /cortar
  ollama falso    (127.0.0.1:18011): /api/version /api/chat  (contesta lo que se le cargue con
                                     POST /falso/ollama {"respuestas": [message, ...], "rechazar_think": true})
  auditor falso   (127.0.0.1:18100): /estado /auditar  (por defecto "ok"; POST /falso/auditor
                                     {"respuesta": {...}} o {"fallar": true})

Responden igual que los reales: {"ok": true, "resultado": ...}; los errores del navegador son
HTTP 4xx con {"detail": "..."} (como FastAPI) y los de whatsapp {"ok": false, "error": "..."}.

En los tres puertos:  GET /recibidos (todos los pedidos, en orden)  DELETE /recibidos (vacía)

Uso:  venv\Scripts\python.exe pruebas\servicios_falsos.py [--media CARPETA]
"""
import argparse
import asyncio
import itertools
import os
import time

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

RECIBIDOS = []                      # compartida por los tres servicios
ids = itertools.count(1)
estado = {"llamada": None, "media": "."}
OLLAMA = {"respuestas": [], "rechazar_think": False}

# La libreta falsa (todo con prefijo PRUEBA; jids que no existen)
CONTACTOS = [
    {"jid": "5490000777001@s.whatsapp.net", "agendado": "PRUEBA Zoilo Quiroga", "nombre_pila": "PRUEBA",
     "nombre_propio": "Zoilo Q", "empresa": ""},
    {"jid": "5490000777002@s.whatsapp.net", "agendado": "PRUEBA Marta Benitez", "nombre_pila": "PRUEBA",
     "nombre_propio": "", "empresa": ""},
    {"jid": "5490000777004@s.whatsapp.net", "agendado": "PRUEBA Ernesto Ruiz", "nombre_pila": "PRUEBA",
     "nombre_propio": "", "empresa": ""},
    {"jid": "5490000777005@s.whatsapp.net", "agendado": "PRUEBA Ernesto Lopez", "nombre_pila": "PRUEBA",
     "nombre_propio": "", "empresa": ""},
    {"jid": "5490000777006@s.whatsapp.net", "agendado": "PRUEBA Rogelio Fernandez", "nombre_pila": "PRUEBA",
     "nombre_propio": "", "empresa": ""},
    {"jid": "5490000777007@s.whatsapp.net", "agendado": "PRUEBA Tía Marta 🌸✨", "nombre_pila": "PRUEBA",
     "nombre_propio": "", "empresa": ""},
    {"jid": "5490000777008@s.whatsapp.net", "agendado": "PRUEBA Nuevo Sinchat", "nombre_pila": "PRUEBA",
     "nombre_propio": "", "empresa": ""},
    {"jid": "5490000777009@s.whatsapp.net", "agendado": "", "nombre_pila": "", "nombre_propio": "PRUEBA Solo Pushname",
     "empresa": ""},
] + [  # relleno: muchos nombres largos, para probar que no se pasa el límite de las hotwords
    {"jid": f"54900007781{i:02d}@s.whatsapp.net", "agendado": f"PRUEBA Relleno Nombre Bastante Largo {i:02d}",
     "nombre_pila": "PRUEBA", "nombre_propio": "", "empresa": ""} for i in range(40)
]
GRUPOS = [{"jid": "120363000000777003@g.us", "nombre": "PRUEBA Grupo Asado", "participantes": 5}]


def ok(resultado=None):
    return {"ok": True, "resultado": resultado}


async def anotar(servicio, request):
    try:
        datos = await request.json()
    except Exception:
        datos = None
    RECIBIDOS.append({"n": len(RECIBIDOS) + 1, "servicio": servicio, "metodo": request.method,
                      "ruta": request.url.path, "datos": datos, "hora": time.time()})
    return datos or {}


def comunes(app):
    @app.get("/recibidos")
    def recibidos():
        return RECIBIDOS

    @app.delete("/recibidos")
    def vaciar():
        RECIBIDOS.clear()
        return ok({"vaciado": True})


# ---------------- whatsapp ----------------
wa = FastAPI(title="whatsapp FALSO")
comunes(wa)


def wa_error(msg):
    return JSONResponse({"ok": False, "error": msg}, status_code=400)


@wa.get("/estado")
async def wa_estado(request: Request):
    await anotar("whatsapp", request)
    return ok({"conectado": True, "vinculado": True, "numero": "5490000777999", "falso": True})


@wa.get("/contactos")
async def wa_contactos(request: Request):
    await anotar("whatsapp", request)
    return ok([dict(c, es_grupo=False) for c in CONTACTOS])


@wa.get("/grupos")
async def wa_grupos(request: Request):
    await anotar("whatsapp", request)
    return ok(GRUPOS)


@wa.get("/qr")
async def wa_qr(request: Request):
    await anotar("whatsapp", request)
    return JSONResponse({"detail": "no hay QR: servicio falso"}, status_code=404)


@wa.post("/enviar_archivo")
async def wa_enviar_archivo(request: Request):
    d = await anotar("whatsapp", request)
    if not d.get("jid") or not d.get("archivo"):
        return wa_error("falta jid o archivo")
    if d.get("tipo") not in ("audio", "imagen", "video", "documento"):
        return wa_error(f"tipo desconocido: {d.get('tipo')!r}")
    return ok({"id": f"FALSO-{next(ids)}"})


@wa.post("/marcar_leido")
async def wa_marcar_leido(request: Request):
    d = await anotar("whatsapp", request)
    return ok({"marcados": len(d.get("mensajes") or [])})


@wa.post("/borrar")
async def wa_borrar(request: Request):
    d = await anotar("whatsapp", request)
    if not d.get("chat") or not d.get("id"):
        return wa_error("falta chat o id")
    return ok({"borrado": True})


@wa.post("/historial")
async def wa_historial(request: Request):
    d = await anotar("whatsapp", request)
    return ok({"pedido": True, "chat": d.get("chat")})


@wa.post("/descargar")
async def wa_descargar(request: Request):
    d = await anotar("whatsapp", request)
    ruta = os.path.join(estado["media"], f"{d.get('id')}.ogg")
    os.makedirs(estado["media"], exist_ok=True)
    with open(ruta, "wb") as f:
        f.write(b"OggS-falso")
    return ok({"archivo": ruta})


# ---------------- navegador ----------------
nav = FastAPI(title="navegador FALSO")
comunes(nav)


@nav.get("/estado")
async def nav_estado(request: Request):
    await anotar("navegador", request)
    return ok({"vinculado": True, "url": "https://web.whatsapp.com (falso)"})


@nav.post("/enviar")
async def nav_enviar(request: Request):
    d = await anotar("navegador", request)
    if not (d.get("busqueda") and d.get("texto")):
        raise HTTPException(400, "falta el destinatario o el texto")
    return ok({"enviado": True, "chat": d.get("titulo") or d.get("telefono")})


@nav.post("/llamar")
async def nav_llamar(request: Request):
    d = await anotar("navegador", request)
    if not str(d.get("telefono") or "").strip():
        raise HTTPException(400, "falta el número")
    estado["llamada"] = d["telefono"]
    return ok({"llamando": d["telefono"]})


@nav.post("/cortar")
async def nav_cortar(request: Request):
    await anotar("navegador", request)
    if not estado["llamada"]:
        raise HTTPException(404, "no hay ninguna llamada en curso")
    estado["llamada"] = None
    return ok({"cortada": True})


# ---------------- ollama ----------------
oll = FastAPI(title="ollama FALSO")
comunes(oll)


@oll.get("/api/version")
async def oll_version():
    return {"version": "falso"}


@oll.post("/falso/ollama")
async def oll_cargar(request: Request):
    d = await request.json()
    OLLAMA["respuestas"] = list(d.get("respuestas") or [])
    OLLAMA["rechazar_think"] = bool(d.get("rechazar_think"))
    return ok()


@oll.post("/api/chat")
async def oll_chat(request: Request):
    d = await anotar("ollama", request)
    if OLLAMA["rechazar_think"] and "think" in d:
        return JSONResponse({"error": "think not supported (falso)"}, status_code=400)
    m = OLLAMA["respuestas"].pop(0) if OLLAMA["respuestas"] else {"role": "assistant", "content": "No sé."}
    return {"model": d.get("model"), "message": m, "done": True}


# ---------------- auditor ----------------
aud = FastAPI(title="auditor FALSO")
comunes(aud)
AUDITOR = {"respuesta": None, "fallar": False}


@aud.get("/estado")
async def aud_estado():
    return {"ok": True, "falso": True}


@aud.post("/falso/auditor")
async def aud_cargar(request: Request):
    d = await request.json()
    AUDITOR["respuesta"], AUDITOR["fallar"] = d.get("respuesta"), bool(d.get("fallar"))
    return ok()


@aud.post("/falso/resolver")
async def aud_cargar_resolver(request: Request):
    AUDITOR["resolver"] = (await request.json()).get("respuesta")
    return ok()


@aud.post("/resolver")
async def aud_resolver(request: Request):
    await anotar("auditor", request)
    r = AUDITOR.get("resolver")
    if not r:
        return JSONResponse({"detail": "sin respaldo (falso)"}, status_code=404)
    return r


@aud.post("/auditar")
async def aud_auditar(request: Request):
    d = await anotar("auditor", request)
    if AUDITOR["fallar"]:
        return JSONResponse({"detail": "auditor roto (falso)"}, status_code=500)
    if AUDITOR["respuesta"]:
        return dict(AUDITOR["respuesta"], id=next(ids))
    return {"veredicto": "ok", "llamadas": d.get("propuesta"), "motivo": "", "ms": 1, "id": next(ids)}


@aud.post("/confirmacion")
async def aud_confirmacion(request: Request):
    d = await anotar("auditor", request)
    return {"ok": True, "id": d.get("id"), "confirmado": d.get("confirmado")}


async def principal(p_wa, p_nav, p_oll, p_aud):
    servidores = [uvicorn.Server(uvicorn.Config(a, host="127.0.0.1", port=p, log_level="warning"))
                  for a, p in ((wa, p_wa), (nav, p_nav), (oll, p_oll), (aud, p_aud))]
    print(f"falsos: whatsapp {p_wa}, navegador {p_nav}, ollama {p_oll}, auditor {p_aud}", flush=True)
    await asyncio.gather(*(s.serve() for s in servidores))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--whatsapp", type=int, default=18080)
    ap.add_argument("--navegador", type=int, default=18090)
    ap.add_argument("--ollama", type=int, default=18011)
    ap.add_argument("--auditor", type=int, default=18100)
    ap.add_argument("--media", default=".")
    a = ap.parse_args()
    estado["media"] = a.media
    asyncio.run(principal(a.whatsapp, a.navegador, a.ollama, a.auditor))
