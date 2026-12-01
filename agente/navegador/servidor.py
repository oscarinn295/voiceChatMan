r"""
navegador/servidor.py - WhatsApp Web en un Chromium propio y VISIBLE (Playwright), en el escritorio real.

Para qué:
  - MANDAR MENSAJES de texto (POST /enviar) con ritmo humano: el mouse se mueve de verdad (pyautogui,
    con curva y duración al azar) y el tipeo va letra por letra con demoras variables (Playwright).
    No hay parches "stealth" ni se falsifica nada del navegador: solo se hace a velocidad de persona.
  - LLAMADAS (POST /llamar, POST /cortar), que whatsmeow no puede hacer.

La sesión queda guardada en datos\perfil-navegador (se escanea el QR de WhatsApp Web una vez, en la
ventana de Chromium). Escucha en 127.0.0.1:8090 y lo usa SOLO la API principal.
Respuestas: {"ok": true, "resultado": ...} o error HTTP con {"detail": "..."}.

ANTI ENVÍO MASIVO (segundo control, independiente del de la API): un destinatario por pedido, el chat
tiene que tener mensajes del otro lado a la vista, 20 s entre envíos, 10 por hora, 40 por día y el
mismo texto a 2 chats como mucho en 24 h. Además, si el chat que se abrió no es el pedido, NO manda.

OJO: los selectores de WhatsApp Web cambian sin aviso; si algo deja de andar, mirar GET /captura y
ajustar los SELECTORES de más abajo.
"""
import asyncio
import io
import json
import math
import os
import random
import re
import time
import unicodedata
from contextlib import asynccontextmanager

import pyautogui
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from playwright.async_api import async_playwright
from pydantic import BaseModel

pyautogui.FAILSAFE = False          # que no se corte si el mouse queda en una esquina
pyautogui.PAUSE = 0                 # las pausas las manejamos nosotros
WA = "https://web.whatsapp.com"
AQUI = os.path.dirname(os.path.abspath(__file__))
DATOS = os.environ.get("DATOS_DIR", os.path.join(os.path.dirname(AQUI), "datos"))
PERFIL = os.environ.get("PERFIL", os.path.join(DATOS, "perfil-navegador"))
REGISTRO = os.path.join(DATOS, "envios_navegador.json")
BOTON_LLAMAR = re.compile(r"llamada de voz|voice call|^llamar$", re.I)
BOTON_VIDEO = re.compile(r"videollamada|video call", re.I)
BOTON_CORTAR = re.compile(r"finalizar|colgar|terminar llamada|end call|leave call", re.I)

SELECTORES = {
    "lista": "#pane-side",
    "buscador": "#side [contenteditable='true'], #side input[type='text'], #side [role='textbox']",
    "resultado_titulo": "#pane-side span[title]",
    "encabezado": "#main header",
    "entrantes": "#main .message-in, #main [data-pre-plain-text]",
    "redactar": "#main footer [contenteditable='true']",
}

# Topes del navegador (iguales a los de la API; la configuración solo los puede bajar)
MIN_SEGUNDOS = max(20, int(os.environ.get("ENVIO_MIN_SEGUNDOS", "20") or 20))
MAX_HORA = min(10, int(os.environ.get("ENVIO_MAX_HORA", "10") or 10))
MAX_DIA = min(40, int(os.environ.get("ENVIO_MAX_DIA", "40") or 40))
MISMO_TEXTO_MAX_CHATS = 2

E = {}
candado = asyncio.Lock()            # una acción por vez sobre la pantalla


@asynccontextmanager
async def vida(app):
    pw = await async_playwright().start()
    ctx = await pw.chromium.launch_persistent_context(
        PERFIL, headless=False, no_viewport=True, locale="es-AR",
        # Piloto 2026-11-30: cada mensaje que llegaba hacía ruido (sonido de WhatsApp Web + aviso de
        # Windows). Sin permiso de notificaciones y con el audio de Chromium apagado. El micrófono
        # (notas de voz) sigue andando. OJO: si algún día se usan llamadas por acá, sacar --mute-audio.
        permissions=["microphone", "camera"],
        args=["--start-maximized", "--use-fake-ui-for-media-stream", "--mute-audio",
              "--disable-notifications"])
    await ctx.grant_permissions(["microphone", "camera"], origin=WA)
    pagina = ctx.pages[0] if ctx.pages else await ctx.new_page()
    await pagina.goto(WA)
    E.update(pw=pw, ctx=ctx, p=pagina)
    yield
    await ctx.close()
    await pw.stop()


app = FastAPI(title="linkgestion - navegador", lifespan=vida)


def ok(resultado=None):
    return {"ok": True, "resultado": resultado}


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def digitos(s):
    return re.sub(r"\D", "", s or "")


async def vinculado():
    return await E["p"].locator(SELECTORES["lista"]).count() > 0


async def exigir_vinculado():
    if not await vinculado():
        raise HTTPException(409, "WhatsApp Web no está vinculado: escaneá el QR en la ventana de Chromium")


# ---------- ritmo humano ----------

async def pausa(a, b):
    await asyncio.sleep(random.uniform(a, b))


async def a_pantalla(locator):
    """Centro (con un poco de azar) del elemento, en píxeles de PANTALLA (para pyautogui)."""
    caja = await locator.bounding_box()
    if not caja:
        return None
    v = await E["p"].evaluate("""() => ({sx: window.screenX, sy: window.screenY, ow: window.outerWidth,
                                      oh: window.outerHeight, iw: window.innerWidth, ih: window.innerHeight,
                                      dpr: window.devicePixelRatio})""")
    borde = max(0, (v["ow"] - v["iw"]) / 2)                  # borde lateral de la ventana
    arriba = max(0, v["oh"] - v["ih"] - borde)               # barra de título + pestañas + dirección
    x = v["sx"] + borde + caja["x"] + caja["width"] * random.uniform(0.3, 0.7)
    y = v["sy"] + arriba + caja["y"] + caja["height"] * random.uniform(0.35, 0.65)
    return x * v["dpr"], y * v["dpr"]


def mover_como_persona(x, y):
    """Movimiento real del mouse: curva de Bézier con un punto de control al azar, más rápido en el
    medio que en las puntas, en 0,35-1,1 s."""
    x0, y0 = pyautogui.position()
    dist = math.hypot(x - x0, y - y0)
    cx = (x0 + x) / 2 + random.uniform(-0.25, 0.25) * dist
    cy = (y0 + y) / 2 + random.uniform(-0.25, 0.25) * dist
    duracion = random.uniform(0.35, 1.1)
    pasos = max(12, int(duracion * 60))
    for i in range(1, pasos + 1):
        t = i / pasos
        t = t * t * (3 - 2 * t)                              # suave al arrancar y al llegar
        px = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t ** 2 * x
        py = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t ** 2 * y
        pyautogui.moveTo(px, py)
        time.sleep(duracion / pasos)
    pyautogui.moveTo(x, y)


def traer_ventana():
    """Piloto 2026-11-30: el cursor iba hacia el ícono de la barra de tareas porque la ventana de
    WhatsApp Web no estaba al frente (y el clic terminaba haciéndolo Playwright). Antes de mover el
    mouse: la ventana al frente y maximizada, así pyautogui hace el clic de verdad."""
    try:
        import pygetwindow
        ventanas = [w for w in pygetwindow.getAllWindows() if "WhatsApp" in w.title and "Chromium" in w.title]
        if not ventanas:
            return False
        v = ventanas[0]
        if v.isMinimized:
            v.restore()
        if not v.isMaximized:
            v.maximize()
        try:
            v.activate()
        except Exception:
            # Windows a veces no deja robar el foco: un Alt suelto lo destraba
            pyautogui.press("alt")
            v.activate()
        time.sleep(0.4)
        return True
    except Exception:
        return False


async def clic_humano(locator, verificar):
    """Clic con el mouse de verdad; si después `verificar()` no da bien (ventana tapada, coordenadas
    corridas), se hace el clic de Playwright."""
    destino = await a_pantalla(locator)
    if destino:
        await asyncio.to_thread(mover_como_persona, *destino)
        await pausa(0.08, 0.25)
        await asyncio.to_thread(pyautogui.click)
        await pausa(0.25, 0.6)
        if await verificar():
            return "mouse"
    await locator.click()
    await pausa(0.25, 0.6)
    if await verificar():
        return "playwright"
    return None


async def tipear_como_persona(texto):
    """Letra por letra, 50-160 ms entre teclas, pausas en espacios y signos, y de vez en cuando una
    pausa de "pensar". Los saltos de línea van con Shift+Enter (Enter solo mandaría el mensaje)."""
    k = E["p"].keyboard
    for ch in texto:
        if ch == "\n":
            await k.press("Shift+Enter")
        else:
            await k.insert_text(ch) if ord(ch) > 0x7E else await k.type(ch)
        espera = random.uniform(0.05, 0.16)
        if ch == " ":
            espera += random.uniform(0.03, 0.12)
        elif ch in ",.;:!?¿¡":
            espera += random.uniform(0.15, 0.45)
        if random.random() < 0.03:
            espera += random.uniform(0.6, 1.6)               # "pensando"
        await asyncio.sleep(espera)


async def es_foco(selector):
    return await E["p"].evaluate("""(sel) => { const a = document.activeElement;
                                    return !!a && [...document.querySelectorAll(sel)].some(e => e === a || e.contains(a)); }""",
                                 selector)


# ---------- registro anti-masivo propio del navegador ----------

def leer_registro():
    try:
        with open(REGISTRO, encoding="utf-8") as f:
            return [e for e in json.load(f) if e["t"] > time.time() - 86400]
    except (OSError, ValueError):
        return []


def controlar_limites(chat, texto):
    reg = leer_registro()
    expl = " (límite anti-envío-masivo del navegador: es a propósito)"
    ahora = time.time()
    if reg and ahora - max(e["t"] for e in reg) < MIN_SEGUNDOS:
        raise HTTPException(429, f"pasaron menos de {MIN_SEGUNDOS} s desde el último envío{expl}")
    if sum(e["t"] > ahora - 3600 for e in reg) >= MAX_HORA:
        raise HTTPException(429, f"ya van {MAX_HORA} envíos en la última hora{expl}")
    if len(reg) >= MAX_DIA:
        raise HTTPException(429, f"ya van {MAX_DIA} envíos en el día{expl}")
    tn = norm(texto)
    otros = {e["chat"] for e in reg if e["texto"] == tn and e["chat"] != chat}
    if len(otros) >= MISMO_TEXTO_MAX_CHATS:
        raise HTTPException(429, f"ese mismo texto ya se mandó a {len(otros)} chats hoy{expl}")


def anotar_envio(chat, texto):
    reg = leer_registro() + [{"t": time.time(), "chat": chat, "texto": norm(texto)}]
    os.makedirs(DATOS, exist_ok=True)
    with open(REGISTRO, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False)


# ---------- endpoints ----------

class Telefono(BaseModel):
    telefono: str
    video: bool = False


class Envio(BaseModel):
    busqueda: str               # lo que se escribe en el buscador de chats
    titulo: str = ""            # cómo TIENE que llamarse el chat abierto (nombre agendado o del grupo)
    telefono: str = ""          # si no está agendado, se verifica por el número
    texto: str


class Clic(BaseModel):
    x: int
    y: int


class Teclas(BaseModel):
    teclas: list[str]


@app.get("/estado")
async def estado():
    return ok({"vinculado": await vinculado(), "url": E["p"].url})


@app.get("/qr")
async def qr():
    """El QR de WhatsApp Web como PNG (para la página /vincular de la API). 404 si no hay."""
    if await vinculado():
        raise HTTPException(404, "WhatsApp Web ya está vinculado")
    lienzo = E["p"].locator("canvas").first
    if not await lienzo.count():
        raise HTTPException(404, "todavía no apareció el QR de WhatsApp Web")
    try:
        png = await lienzo.screenshot(timeout=5000)
    except Exception as e:
        raise HTTPException(404, f"no pude sacar el QR: {e}")
    return Response(png, media_type="image/png")


@app.get("/captura")
async def captura():
    """Foto de la pantalla (sirve para escanear el QR de WhatsApp Web y para ver qué pasó)."""
    img = await asyncio.to_thread(pyautogui.screenshot)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png")


async def chat_abierto_es(e: Envio):
    enc = E["p"].locator(SELECTORES["encabezado"])
    if not await enc.count():
        return False
    titulos = [await t.get_attribute("title") or "" for t in await enc.locator("span[title]").all()]
    texto = " ".join(titulos) + " " + (await enc.first.inner_text())
    if e.titulo and norm(e.titulo) in [norm(t) for t in titulos] + [norm(texto.split("\n")[0])]:
        return True
    tel = digitos(e.telefono)
    return bool(tel) and not e.titulo and digitos(texto).endswith(tel[-8:])


@app.post("/enviar")
async def enviar(e: Envio):
    """Busca el chat por nombre, lo abre, VERIFICA que el encabezado sea el destinatario y recién ahí
    escribe y manda. Si algo no cierra, Escape y error: nunca se manda al chat equivocado."""
    texto = (e.texto or "").strip()
    if not texto or not (e.busqueda or "").strip():
        raise HTTPException(400, "falta el destinatario o el texto")
    if re.search(r"[,;]", e.busqueda) and not e.titulo:
        raise HTTPException(400, "un destinatario por envío")
    chat = norm(e.titulo) or digitos(e.telefono)
    capturas = []

    async def captura(paso):
        """Foto de la página en cada paso (feedback del piloto): datos\\capturas\\<fecha>\\<hora>_<paso>.png"""
        try:
            carpeta = os.path.join(DATOS, "capturas", time.strftime("%Y-%m-%d"))
            os.makedirs(carpeta, exist_ok=True)
            ruta = os.path.join(carpeta, f"{time.strftime('%H-%M-%S')}_{len(capturas) + 1}_{paso}.png")
            await E["p"].screenshot(path=ruta)
            capturas.append(ruta)
        except Exception:
            pass

    async def fallar(codigo, motivo):
        await captura("error")
        raise HTTPException(codigo, f"{motivo} (capturas: {', '.join(capturas)})")

    async with candado:
        await exigir_vinculado()
        controlar_limites(chat, texto)
        p = E["p"]
        await p.bring_to_front()
        await asyncio.to_thread(traer_ventana)
        await captura("inicio")

        # 1. abrir el chat. Con número: por el número (único; piloto 2026-11-30: buscando por nombre,
        #    WhatsApp Web repite el título en varios elementos del MISMO resultado y daba "3 chats").
        if digitos(e.telefono):
            try:
                await abrir(e.telefono)
            except HTTPException as x:
                await fallar(x.status_code, x.detail)
            await pausa(0.8, 1.6)
        else:
            buscador = p.locator(SELECTORES["buscador"]).first
            if not await buscador.count():
                await fallar(500, "no encontré el buscador de chats de WhatsApp Web")
            if not await clic_humano(buscador, lambda: es_foco(SELECTORES["buscador"])):
                await fallar(500, "no pude poner el cursor en el buscador")
            await p.keyboard.press("Control+A")
            await p.keyboard.press("Backspace")
            await tipear_como_persona(e.busqueda.strip())
            await pausa(1.2, 2.2)
            await captura("busqueda")
            # el mismo chat aparece en varios elementos: se agrupa por fila (listitem) antes de contar
            filas = {}
            for t in await p.locator(SELECTORES["resultado_titulo"]).all():
                if norm(await t.get_attribute("title") or "") == norm(e.titulo):
                    fila = t.locator("xpath=ancestor::*[@role='listitem' or @role='row'][1]")
                    clave = (await fila.inner_text()) if await fila.count() else str(len(filas))
                    filas.setdefault(clave, t)
            if len(filas) != 1:
                await p.keyboard.press("Escape")
                await fallar(404, f"hay {len(filas)} chats distintos llamados '{e.titulo}': no mando nada")
            if not await clic_humano(next(iter(filas.values())), lambda: chat_abierto_es(e)):
                await p.keyboard.press("Escape")
                await fallar(409, "el chat que se abrió no es el pedido: no mando nada")
        await captura("chat_abierto")

        # 2. segundo control anti-masivo: tiene que haber conversación del otro lado
        if not await p.locator(SELECTORES["entrantes"]).count():
            await fallar(403, "ese chat no tiene mensajes recibidos a la vista: solo mando a chats con "
                              "conversación previa (anti-envío-masivo)")

        # 3. escribir y mandar
        caja = p.locator(SELECTORES["redactar"]).first
        if not await clic_humano(caja, lambda: es_foco(SELECTORES["redactar"])):
            await fallar(500, "no pude poner el cursor en el cuadro de texto")
        await pausa(0.3, 0.9)
        await tipear_como_persona(texto)
        await captura("escrito")
        if e.titulo and not digitos(e.telefono) and not await chat_abierto_es(e):
            await p.keyboard.press("Control+A")
            await p.keyboard.press("Backspace")
            await fallar(409, "cambió el chat mientras escribía: no mando nada")
        await pausa(0.6, 1.5)
        await p.keyboard.press("Enter")
        anotar_envio(chat, texto)
        await pausa(0.8, 1.5)
        await captura("enviado")
        return ok({"enviado": True, "chat": e.titulo or e.telefono, "capturas": capturas})


# ---------- nota de voz por WhatsApp Web (regla del usuario: todo lo que escribe sale por la pantalla) ----------
# WhatsApp Web graba con el micrófono real de la PC: clic en el micrófono (pyautogui), el usuario habla,
# ESPACIO -> pausa; "sí" -> enviar; "cancelar" -> eliminar. Sale como nota de voz real.
BOTON_MIC = re.compile(r"mensaje de voz|voice message|grabar|record", re.I)
BOTON_PAUSA = re.compile(r"pausar|pause|detener|stop", re.I)
BOTON_ELIMINAR = re.compile(r"eliminar|borrar|descartar|delete|discard|cancel", re.I)
BOTON_ENVIAR = re.compile(r"^(enviar|send)$", re.I)
AUDIO = {"activo": False, "chat": "", "desde": 0.0}


class Destino(BaseModel):
    telefono: str = ""          # persona: abre el chat por número (único)
    titulo: str = ""            # grupo: nombre exacto


async def _hay(nombre):
    return await E["p"].get_by_role("button", name=nombre).count() > 0


async def _capturar(paso):
    try:
        carpeta = os.path.join(DATOS, "capturas", time.strftime("%Y-%m-%d"))
        os.makedirs(carpeta, exist_ok=True)
        ruta = os.path.join(carpeta, f"{time.strftime('%H-%M-%S')}_audio_{paso}.png")
        await E["p"].screenshot(path=ruta)
        return ruta
    except Exception:
        return ""


async def _abrir_destino(d: Destino):
    p = E["p"]
    if digitos(d.telefono):
        await abrir(d.telefono)
    elif d.titulo:
        buscador = p.locator(SELECTORES["buscador"]).first
        if not await clic_humano(buscador, lambda: es_foco(SELECTORES["buscador"])):
            raise HTTPException(500, "no pude usar el buscador de chats")
        await p.keyboard.press("Control+A")
        await p.keyboard.press("Backspace")
        await tipear_como_persona(d.titulo)
        await pausa(1.2, 2.2)
        filas = {}
        for t in await p.locator(SELECTORES["resultado_titulo"]).all():
            if norm(await t.get_attribute("title") or "") == norm(d.titulo):
                fila = t.locator("xpath=ancestor::*[@role='listitem' or @role='row'][1]")
                filas.setdefault((await fila.inner_text()) if await fila.count() else str(len(filas)), t)
        if len(filas) != 1:
            await p.keyboard.press("Escape")
            raise HTTPException(404, f"hay {len(filas)} chats distintos llamados '{d.titulo}': no grabo nada")
        await clic_humano(next(iter(filas.values())), lambda: _hay(BOTON_MIC))
    else:
        raise HTTPException(400, "falta el número o el nombre del grupo")
    await pausa(0.6, 1.2)
    if not await p.locator(SELECTORES["entrantes"]).count():
        raise HTTPException(403, "ese chat no tiene mensajes recibidos a la vista: solo mando a chats con "
                                 "conversación previa (anti-envío-masivo)")


async def _clic_boton(nombre, despues=None):
    b = E["p"].get_by_role("button", name=nombre)
    if not await b.count():
        return False
    return await clic_humano(b.first, despues or (lambda: _true()))


async def _true():
    return True


@app.post("/audio/grabar")
async def audio_grabar(d: Destino):
    """Abre el chat y arranca la grabación de una nota de voz en WhatsApp Web."""
    async with candado:
        await exigir_vinculado()
        chat = digitos(d.telefono) or norm(d.titulo)
        controlar_limites(chat, f"[audio {time.time()}]")
        await E["p"].bring_to_front()
        await asyncio.to_thread(traer_ventana)
        if AUDIO["activo"]:                                   # una grabación vieja colgada: se descarta
            await _clic_boton(BOTON_ELIMINAR)
            AUDIO["activo"] = False
        await _abrir_destino(d)
        if not await _hay(BOTON_MIC):
            c = await _capturar("sin_microfono")
            raise HTTPException(500, f"no encontré el botón del micrófono en WhatsApp Web (captura: {c})")
        # UN solo clic en el micrófono (sin reintento: en ese mismo lugar aparece "Enviar"), y después
        # se espera hasta 3 s a que WhatsApp Web muestre "Pausar grabación" (piloto: la verificación
        # inmediata fallaba aunque ya estaba grabando).
        await _clic_boton(BOTON_MIC, lambda: _true())
        for _ in range(15):
            if await _hay(BOTON_PAUSA):
                break
            await asyncio.sleep(0.2)
        else:
            c = await _capturar("no_arranco")
            raise HTTPException(500, f"no arrancó la grabación en WhatsApp Web (captura: {c})")
        # Piloto 2026-11-30: el foco quedaba en "Cancelar" y el ESPACIO del usuario (para terminar)
        # lo apretaba y eliminaba el audio. Se le saca el foco a todo en la página.
        try:
            await E["p"].evaluate("() => { if (document.activeElement) document.activeElement.blur(); }")
        except Exception:
            pass
        AUDIO.update(activo=True, chat=chat, desde=time.time())
        return ok({"grabando": True, "captura": await _capturar("grabando")})


@app.post("/audio/detener")
async def audio_detener():
    """ESPACIO: pausa la grabación (queda lista para enviar o eliminar). Si no se puede pausar, la elimina:
    nunca queda grabando mientras el usuario contesta '¿Confirmar envío?'."""
    async with candado:
        if not AUDIO["activo"]:
            raise HTTPException(409, "no hay ninguna grabación en curso")
        segundos = time.time() - AUDIO["desde"]
        if not await _clic_boton(BOTON_PAUSA):
            await _clic_boton(BOTON_ELIMINAR)
            AUDIO["activo"] = False
            c = await _capturar("no_pauso")
            raise HTTPException(500, f"no pude pausar la grabación: la eliminé (captura: {c})")
        return ok({"segundos": round(segundos, 1), "captura": await _capturar("pausado")})


@app.post("/audio/enviar")
async def audio_enviar():
    async with candado:
        if not AUDIO["activo"]:
            raise HTTPException(409, "no hay ninguna nota de voz lista para mandar")
        if not await _clic_boton(BOTON_ENVIAR):            # un solo clic: nunca dos envíos
            c = await _capturar("no_envio")
            raise HTTPException(500, f"no pude apretar enviar en WhatsApp Web (captura: {c})")
        for _ in range(15):                                 # que desaparezca la barra de grabación
            if not await _hay(BOTON_PAUSA) and not await _hay(re.compile(r"reanudar|resume", re.I)):
                break
            await asyncio.sleep(0.2)
        anotar_envio(AUDIO["chat"], f"[audio {time.time()}]")
        AUDIO["activo"] = False
        await pausa(0.8, 1.5)
        return ok({"enviado": True, "captura": await _capturar("enviado")})


@app.post("/audio/descartar")
async def audio_descartar():
    async with candado:
        if AUDIO["activo"]:
            await _clic_boton(BOTON_ELIMINAR)
            AUDIO["activo"] = False
        return ok({"descartado": True, "captura": await _capturar("descartado")})


@app.get("/diagnostico/botones")
async def diagnostico_botones():
    """Nombres y estado de los botones del pie del chat (para ajustar selectores)."""
    p = E["p"]
    datos = await p.evaluate("""() => [...document.querySelectorAll('#main button, #main [role=button], #main [aria-label], #main span[data-icon]')]
        .filter(b => b.getBoundingClientRect().top > window.innerHeight * 0.8)
        .map(b => ({tag: b.tagName, aria: b.getAttribute('aria-label'), icon: b.getAttribute('data-icon'),
                    disabled: b.disabled || b.getAttribute('aria-disabled'), title: b.getAttribute('title')}))""")
    mic = await p.evaluate("""async () => { try { const s = await navigator.mediaDevices.getUserMedia({audio: true});
        s.getTracks().forEach(t => t.stop()); return 'ok'; } catch (e) { return String(e); } }""")
    return ok({"botones": datos, "microfono": mic})


async def _no_hay(nombre):
    return not await _hay(nombre)


async def abrir(telefono):
    await exigir_vinculado()
    tel = re.sub(r"\D", "", telefono)
    if not tel:
        raise HTTPException(400, "falta el número")
    p = E["p"]
    await p.goto(f"{WA}/send?phone={tel}")
    try:
        await p.locator(SELECTORES["redactar"]).first.wait_for(timeout=30000)
    except Exception:
        raise HTTPException(504, "no se abrió el chat (¿el número está bien?)")
    return p


@app.post("/llamar")
async def llamar(t: Telefono):
    async with candado:
        p = await abrir(t.telefono)
        boton = p.get_by_role("button", name=BOTON_VIDEO if t.video else BOTON_LLAMAR)
        if await boton.count() == 0:
            raise HTTPException(501, "no encontré el botón de llamada en WhatsApp Web (mirá /navegador/captura)")
        await clic_humano(boton.first, lambda: asyncio.sleep(0, result=True))
        return ok({"llamando": t.telefono})


@app.post("/cortar")
async def cortar():
    async with candado:
        for pg in E["ctx"].pages:              # la llamada puede abrir otra ventana
            b = pg.get_by_role("button", name=BOTON_CORTAR)
            if await b.count():
                await b.first.click()
                return ok({"cortada": True})
        raise HTTPException(404, "no hay ninguna llamada en curso")


# ---- control de pantalla de reserva (NO se le dan al LLM; para una persona que mira /captura) ----

@app.post("/clic")
async def clic(c: Clic):
    async with candado:
        await asyncio.to_thread(pyautogui.click, c.x, c.y)
        return ok()


@app.post("/teclas")
async def teclas(t: Teclas):
    async with candado:
        await asyncio.to_thread(pyautogui.hotkey, *t.teclas)
        return ok()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("NAVEGADOR_PUERTO", "8090")))
