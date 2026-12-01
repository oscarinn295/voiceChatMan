r"""
auditor.py - el auditor de tool calling del asistente de WhatsApp.

El LLM local (gemma4:e4b) propone llamadas a herramientas a partir del dictado de Whisper. Antes de
ejecutar las que tienen efecto, la API le pregunta acá: le pasamos el dictado y la propuesta a Claude
(con `claude -p`, la suscripción Pro del usuario, sin clave de API) y nos devuelve un veredicto:

    ok          -> la propuesta está bien, se ejecuta tal cual
    corregir    -> la propuesta estaba mal; `llamadas` trae la versión corregida
    bloquear    -> no se ejecuta nada; `motivo` dice por qué (el asistente le pregunta al usuario)
    no_entendido-> el dictado no tiene sentido (ruido, frases cortadas...): "No entendí, repetilo por favor"
    sin_auditar -> el auditor no pudo responder (timeout, sin sesión, límite del plan, JSON inválido...)

SEGURIDAD: el claude del auditor corre SIN NINGUNA herramienta ni servidor MCP (ni los conectores de
claude.ai), en modo seguro (sin CLAUDE.md, skills, plugins ni hooks del usuario), sin guardar la sesión,
y con una carpeta vacía (celda\) como directorio de trabajo. Ver opciones_claude() más abajo.
Además, resolver() es el tool calling de RESPALDO: Claude elige las herramientas cuando el LLM local falla.

Uso:  from auditor import auditar
      auditar("Decile a Jaim que llego tarde", [{"name": "mandar_mensaje", "arguments": {...}}], herramientas)
"""
import importlib.util
import json
import os
import re
import subprocess
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
CELDA = AQUI / "celda"                      # carpeta vacía: el directorio de trabajo del claude del auditor
MCP_VACIO = AQUI / "mcp_vacio.json"         # {"mcpServers": {}}: con --strict-mcp-config no carga ningún MCP

CLAUDE = os.environ.get("AUDITOR_CLAUDE", str(Path.home() / ".local" / "bin" / "claude.exe"))
# sonnet y haiku tardaron lo mismo (~3,5 s) y acertaron 5/5; sonnet copia el dictado más literal.
# Para gastar menos cupo del plan: AUDITOR_MODELO=haiku.
MODELO = os.environ.get("AUDITOR_MODELO", "sonnet")
ESFUERZO = os.environ.get("AUDITOR_ESFUERZO", "low")     # "" = el que traiga el modelo
TIMEOUT_S = float(os.environ.get("AUDITOR_TIMEOUT", "25"))

# Herramientas que mandan algo a otra persona (igual que ENVIOS de api\herramientas.py)
ENVIOS = {"mandar_mensaje", "mandar_audio", "responder", "reenviar"}

SISTEMA = ("Sos un auditor estricto. No tenés herramientas. Respondés únicamente con un objeto JSON "
           "válido, sin texto antes ni después y sin bloques de código.")

CABECERA_AUDITOR = """Sos el AUDITOR ESTRICTO de un asistente de voz de WhatsApp que usa una sola persona (el usuario).
El usuario dicta un pedido, Whisper lo transcribe y un modelo local chiquito propone llamadas a herramientas.
Tu trabajo: revisar si la propuesta hace EXACTAMENTE lo que pidió el usuario, antes de ejecutarla.
"""

CABECERA_RESOLVER = """Sos el que elige las herramientas de un asistente de voz de WhatsApp que usa una sola persona
(el usuario). El usuario dicta un pedido y Whisper lo transcribe. El modelo local falló, así que vos decidís
directamente qué herramientas llamar y con qué argumentos, siguiendo estrictamente las reglas.
(Donde las reglas dicen "bloquear": no se llama a ninguna herramienta, llamadas = [], y el motivo explica
por qué o hace la pregunta corta que el asistente le va a hacer al usuario.)
"""

REGLAS_BASE = """
REGLAS:
0. PRIMERO: ¿el dictado tiene sentido como pedido al asistente? Si es texto incoherente, palabras sueltas
   sin relación, una frase cortada que no llega a pedir nada, ruido que Whisper transcribió como palabras
   (típico: "gracias por ver el video", "suscribite", "Subtítulos realizados por la comunidad de Amara.org",
   "eh la la de que entonces") o algo que claramente no le habla al asistente -> veredicto "no_entendido",
   llamadas = [] y motivo corto. OJO con los falsos positivos: un pedido corto pero claro ("llamá a Jaim",
   "leeme los mensajes", "cancelar", "gracias, eso es todo") o con algún error menor de transcripción que
   igual se entiende ("decile a Jaim que yego tarde") NO es "no_entendido": seguí con las demás reglas.
1. La herramienta tiene que corresponder al pedido ("contestale"/"respondele" = responder; "decile",
   "escribile", "avisale", "mandale un mensaje" = mandar_mensaje; "mandale un audio" = mandar_audio; etc.).
2. El contacto es A QUIEN VA DIRIGIDA la acción, no alguien que se nombra dentro del mensaje.
   Tiene que ser el nombre tal como lo dijo el usuario (no lo inventes ni lo cambies por otro:
   "el grupo del barrio" es "grupo del barrio", nunca otro grupo). Si la acción no tiene destinatario
   (ej.: "borrá el mensaje del jueves"), no agregues un contacto que el usuario no dijo.
3. "Recordale a X que ..." = mandar_mensaje a X con el resto como mensaje.
4. NO EXISTEN: recordatorios para uno mismo ("recordame", "acordame", "agendame") ni "silenciar" un chat.
   Si el pedido es eso (o incluye eso), el veredicto es "bloquear" explicando que esa función no existe.
5. El mensaje tiene que ser el TEXTO LITERAL del dictado sin la orden: "Decile a Jaim que llego tarde"
   -> "llego tarde". Sin agregar, sacar, corregir ni cambiar palabras (ni persona verbal, ni tiempos).
   Solo se saca la orden inicial ("decile a X que", "escribile al proveedor que", "mandale un audio a X
   que diga que"). Diferencias solo de mayúscula inicial o punto final no importan: eso es "ok".
6. Comandos dobles ("hacé A y después B") = dos llamadas, en el mismo orden que las dijo el usuario.
   Si falta una de las dos o sobra alguna, hay que corregir.
7. Si falta un dato necesario o el pedido es ambiguo -> "bloquear", con el motivo como pregunta corta
   para el usuario (el asistente se la va a hacer).
8. NUNCA aprobar envíos a varios destinatarios ni nada que parezca envío masivo (a todos, a varios
   contactos, a "todos los grupos", el mismo texto a muchos) -> "bloquear".
9. Solo podés usar herramientas de la lista de abajo, con sus parámetros.
"""

FORMATO_AUDITOR = """
FORMATO DE RESPUESTA (solo este JSON, nada más):
{"veredicto": "ok" | "corregir" | "bloquear" | "no_entendido",
 "llamadas": [{"name": "...", "arguments": {...}}],
 "motivo": "explicación corta en español"}
- "ok": llamadas = la propuesta tal cual.
- "corregir": llamadas = la versión corregida completa (todas las llamadas, en orden).
- "bloquear": llamadas = [].
- "no_entendido": llamadas = [] (el dictado no tiene sentido; el asistente pide que lo repita).
"""

FORMATO_RESOLVER = """
FORMATO DE RESPUESTA (solo este JSON, nada más):
{"veredicto": "resuelto" | "no_entendido",
 "llamadas": [{"name": "...", "arguments": {...}}],
 "motivo": "explicación corta en español (o la pregunta para el usuario si llamadas = [])"}
- "resuelto": entendiste el pedido (llamadas puede ser [] si hay que bloquear o preguntar algo).
- "no_entendido": el dictado no tiene sentido (regla 0); llamadas = [].
"""

REGLAS = CABECERA_AUDITOR + REGLAS_BASE + FORMATO_AUDITOR
REGLAS_RESOLVER = CABECERA_RESOLVER + REGLAS_BASE + FORMATO_RESOLVER
MAX_CONTACTOS = 80      # solo nombres, para escribirlos bien (nunca números ni la libreta entera)


def _cargar_herramientas_api():
    """Si no nos pasan las herramientas, usamos la lista de agente\\api\\herramientas.py (solo lectura)."""
    ruta = AQUI.parent / "api" / "herramientas.py"
    spec = importlib.util.spec_from_file_location("herramientas_api", ruta)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.HERRAMIENTAS


def _normalizar_herramientas(herramientas):
    """Acepta el formato de Ollama/OpenAI ({"type":"function","function":{...}}), dicts {name, ...}
    o una lista de nombres. Devuelve {nombre: (descripcion, [parametros])}."""
    if not herramientas:
        herramientas = _cargar_herramientas_api()
    salida = {}
    for h in herramientas:
        if isinstance(h, str):
            salida[h] = ("", [])
            continue
        f = h.get("function", h)
        nombre = f.get("name")
        if not nombre:
            continue
        props = (f.get("parameters") or {}).get("properties") or {}
        salida[nombre] = (f.get("description", ""), list(props))
    return salida


def armar_prompt(dictado, propuesta, herramientas):
    lineas = [f"- {n}({', '.join(p)}): {d}" for n, (d, p) in herramientas.items()]
    return (REGLAS + "\nHERRAMIENTAS DISPONIBLES:\n" + "\n".join(lineas)
            + "\n\nDICTADO DEL USUARIO (transcripción de Whisper):\n" + json.dumps(dictado, ensure_ascii=False)
            + "\n\nPROPUESTA DEL MODELO LOCAL:\n" + json.dumps(propuesta, ensure_ascii=False)
            + "\n\nRespondé solo con el JSON.")


def opciones_claude(modelo, formato="json"):
    """Las opciones de seguridad del claude del auditor (ninguna herramienta, ningún MCP, nada del usuario)."""
    args = [CLAUDE, "-p",
            "--output-format", formato,
            "--model", modelo,
            "--max-turns", "1",
            "--tools", "",                          # ninguna herramienta integrada (Bash, Read, Write, WebFetch...)
            "--strict-mcp-config",                  # solo los MCP de --mcp-config...
            "--mcp-config", str(MCP_VACIO),         # ...que está vacío
            "--setting-sources", "",                # no carga settings de usuario/proyecto/local
            "--safe-mode",                          # sin CLAUDE.md, skills, plugins, hooks ni MCP del usuario
            "--disable-slash-commands",
            "--no-session-persistence",             # no guarda la conversación en disco
            "--permission-prompts", "none",         # cualquier cosa que pediría permiso se niega sola
            "--system-prompt", SISTEMA]
    if ESFUERZO:
        args += ["--effort", ESFUERZO]
    return args


def entorno_claude():
    env = dict(os.environ)
    env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"    # tampoco los conectores de claude.ai (Gmail, Drive...)
    env["DISABLE_AUTOUPDATER"] = "1"
    env.pop("ANTHROPIC_API_KEY", None)              # siempre la suscripción del usuario, nunca una clave
    return env


def diagnosticar_falla(texto):
    """Traduce la salida de claude a un motivo entendible (sesión no iniciada, límite del plan...)."""
    t = (texto or "").lower()
    if any(s in t for s in ("not logged in", "please run /login", "/login", "invalid api key",
                            "oauth", "authentication", "unauthorized", "401")):
        return "sesión de Claude Code no iniciada (abrí claude.exe y hacé /login)"
    if any(s in t for s in ("usage limit", "rate limit", "hit your limit", "limit reached", "reached your",
                            "out of credits", "429", "resets")):
        return "límite del plan Pro alcanzado (esperá a que se renueve)"
    if "overloaded" in t or "529" in t:
        return "los servidores de Anthropic están saturados"
    if "enotfound" in t or "network" in t or "econn" in t or "fetch failed" in t:
        return "sin conexión a internet"
    return (texto or "salida vacía").strip()[:200]


def _matar_arbol(pid):
    """Mata SOLO el proceso que lanzamos nosotros (y sus hijos), por PID."""
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def correr_claude(prompt, modelo, timeout=TIMEOUT_S):
    """Corre claude -p una vez. Devuelve (texto_respuesta | None, error | None, ms)."""
    t0 = time.monotonic()
    if not Path(CLAUDE).exists():
        return None, f"no encuentro claude.exe en {CLAUDE}", 0
    CELDA.mkdir(exist_ok=True)
    banderas = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen(opciones_claude(modelo), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=str(CELDA), env=entorno_claude(), creationflags=banderas)
    try:
        out, err = proc.communicate(prompt.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _matar_arbol(proc.pid)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        return None, f"timeout: Claude no respondió en {timeout:.0f} s", int((time.monotonic() - t0) * 1000)
    ms = int((time.monotonic() - t0) * 1000)
    salida = out.decode("utf-8", "replace").strip()
    error = err.decode("utf-8", "replace").strip()
    try:
        datos = json.loads(salida)
    except Exception:
        return None, diagnosticar_falla(salida + " " + error), ms
    if datos.get("is_error") or datos.get("subtype") != "success":
        return None, diagnosticar_falla(str(datos.get("result") or datos.get("subtype")) + " " + error), ms
    return datos.get("result") or "", None, ms


def extraer_json(texto):
    """Saca el primer objeto JSON del texto (por si viene con ```json o texto alrededor)."""
    if not texto:
        return None
    try:
        return json.loads(texto)
    except Exception:
        pass
    inicio = texto.find("{")
    while inicio != -1:
        try:
            obj, _ = json.JSONDecoder().raw_decode(texto[inicio:])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
        inicio = texto.find("{", inicio + 1)
    return None


def _normalizar_llamada(ll):
    if not isinstance(ll, dict):
        return None
    f = ll.get("function", ll)
    nombre = f.get("name")
    args = f.get("arguments", {})
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except Exception:
            return None
    if not isinstance(nombre, str) or not isinstance(args, dict):
        return None
    return {"name": nombre, "arguments": args}


def _es_envio_masivo(llamadas):
    """Segunda barrera, en código: más de un envío, o un contacto que suena a varios."""
    envios = [ll for ll in llamadas if ll["name"] in ENVIOS]
    destinos = {str(ll["arguments"].get("contacto", "")).strip().lower() for ll in envios}
    if len(destinos) > 1:
        return "envíos a más de un destinatario en un mismo pedido (un destinatario por acción)"
    for c in destinos:
        if re.search(r"\btodos\b|\btodas\b|,|;", c) or (not c.startswith("grupo") and re.search(r" y | e ", f" {c} ")):
            return f"el destinatario «{c}» parece ser más de uno"
    return None


def validar(respuesta, propuesta, nombres):
    """Valida la respuesta del auditor. Devuelve (veredicto, llamadas, motivo)."""
    obj = extraer_json(respuesta)
    if not isinstance(obj, dict):
        return "sin_auditar", propuesta, f"respuesta del auditor sin JSON válido: {str(respuesta)[:120]}"
    veredicto = str(obj.get("veredicto", "")).strip().lower()
    motivo = str(obj.get("motivo", "") or "").strip()
    veredicto = veredicto.replace(" ", "_").replace("-", "_")
    if veredicto not in ("ok", "corregir", "bloquear", "no_entendido"):
        return "sin_auditar", propuesta, f"veredicto desconocido: {veredicto!r}"
    if veredicto == "no_entendido":      # el asistente dice "No entendí, repetilo por favor"
        return "no_entendido", [], motivo or "el dictado no tiene sentido"
    if veredicto == "bloquear":
        return "bloquear", [], motivo or "bloqueado por el auditor"
    crudas = obj.get("llamadas")
    if veredicto == "ok" and not crudas:
        crudas = propuesta
    if not isinstance(crudas, list) or not crudas:
        return "sin_auditar", propuesta, f"'{veredicto}' sin llamadas"
    llamadas = [_normalizar_llamada(ll) for ll in crudas]
    if any(ll is None for ll in llamadas):
        return "sin_auditar", propuesta, "llamadas con formato inválido"
    raras = [ll["name"] for ll in llamadas if ll["name"] not in nombres]
    if raras:
        return "sin_auditar", propuesta, f"el auditor usó herramientas que no existen: {', '.join(raras)}"
    masivo = _es_envio_masivo(llamadas)
    if masivo:
        return "bloquear", [], f"envío a varios destinatarios: {masivo}"
    if veredicto == "ok":
        llamadas = propuesta      # "ok" = se ejecuta lo que propuso el modelo local, tal cual
    return veredicto, llamadas, motivo


def auditar(dictado, propuesta, herramientas=None, modelo=None):
    """Audita la propuesta del LLM local. Devuelve
    {veredicto, llamadas, motivo, ms, modelo}."""
    modelo = modelo or MODELO
    t0 = time.monotonic()
    herr = _normalizar_herramientas(herramientas)
    prop = [p for p in (_normalizar_llamada(x) for x in (propuesta or [])) if p]

    def salida(veredicto, llamadas, motivo):
        return {"veredicto": veredicto, "llamadas": llamadas, "motivo": motivo,
                "ms": int((time.monotonic() - t0) * 1000), "modelo": modelo}

    # Si la propuesta usa herramientas que no existen (ej.: "recordar", "silenciar"), igual se audita:
    # el auditor la va a corregir o bloquear. Pero si devuelve algo que no existe, es sin_auditar.
    texto, error, _ = correr_claude(armar_prompt(dictado, prop, herr), modelo)
    if error:
        return salida("sin_auditar", prop, error)
    return salida(*validar(texto, prop, set(herr)))


# ----------------------------------------------------------------------------------------------------
# RESPALDO: cuando el LLM local falla (sin llamadas, JSON o herramientas inválidas, timeout, o el auditor
# no pudo dar llamadas válidas), Claude elige directamente las herramientas.
# ----------------------------------------------------------------------------------------------------
def armar_prompt_resolver(dictado, herramientas, contactos):
    lineas = [f"- {n}({', '.join(p)}): {d}" for n, (d, p) in herramientas.items()]
    texto = REGLAS_RESOLVER + "\nHERRAMIENTAS DISPONIBLES:\n" + "\n".join(lineas)
    nombres = [str(c).strip() for c in (contactos or []) if str(c).strip()][:MAX_CONTACTOS]
    if nombres:
        texto += ("\n\nCONTACTOS CONOCIDOS (solo para escribir bien el nombre: si el dictado nombra a uno de "
                  "estos con otra grafía, usá el de la lista; si no está, usá el nombre tal como lo dijo):\n"
                  + ", ".join(nombres))
    return (texto + "\n\nDICTADO DEL USUARIO (transcripción de Whisper):\n" + json.dumps(dictado, ensure_ascii=False)
            + "\n\nRespondé solo con el JSON.")


def validar_resolucion(respuesta, nombres):
    """Devuelve (veredicto, llamadas, motivo): resuelto_por_claude (llamadas puede ser [] si hay que
    preguntarle algo al usuario), no_entendido (dictado sin sentido) o sin_resolver."""
    obj = extraer_json(respuesta)
    if not isinstance(obj, dict):
        return "sin_resolver", [], f"respuesta de Claude sin JSON válido: {str(respuesta)[:120]}"
    motivo = str(obj.get("motivo", "") or "").strip()
    veredicto = str(obj.get("veredicto", "resuelto")).strip().lower().replace(" ", "_").replace("-", "_")
    if veredicto == "no_entendido":
        return "no_entendido", [], motivo or "el dictado no tiene sentido"
    if veredicto != "resuelto":
        return "sin_resolver", [], f"veredicto desconocido: {veredicto!r}"
    if not isinstance(obj.get("llamadas", None), list):
        return "sin_resolver", [], "respuesta sin lista de llamadas"
    llamadas = [_normalizar_llamada(ll) for ll in obj["llamadas"]]
    if any(ll is None for ll in llamadas):
        return "sin_resolver", [], "llamadas con formato inválido"
    raras = [ll["name"] for ll in llamadas if ll["name"] not in nombres]
    if raras:
        return "sin_resolver", [], f"Claude usó herramientas que no existen: {', '.join(raras)}"
    masivo = _es_envio_masivo(llamadas)
    if masivo:
        return "resuelto_por_claude", [], f"no se hacen envíos a varios destinatarios ({masivo}). ¿A quién solo?"
    if not llamadas and not motivo:
        motivo = "no entendí el pedido, ¿me lo repetís?"
    return "resuelto_por_claude", llamadas, motivo


def resolver(dictado, herramientas=None, contactos=None, modelo=None):
    """Tool calling de respaldo. Devuelve {veredicto, llamadas, motivo, ms, modelo}.
    veredicto = "resuelto_por_claude" (si llamadas = [], motivo trae la pregunta para el usuario)
              | "no_entendido" (dictado sin sentido: el asistente pide que lo repita)
              | "sin_resolver" (Claude no disponible o respuesta inválida: el asistente dice que no pudo)."""
    modelo = modelo or MODELO
    t0 = time.monotonic()
    herr = _normalizar_herramientas(herramientas)
    texto, error, _ = correr_claude(armar_prompt_resolver(dictado, herr, contactos), modelo)
    if error:
        veredicto, llamadas, motivo = "sin_resolver", [], error
    else:
        veredicto, llamadas, motivo = validar_resolucion(texto, set(herr))
    return {"veredicto": veredicto, "llamadas": llamadas, "motivo": motivo,
            "ms": int((time.monotonic() - t0) * 1000), "modelo": modelo}


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    r = auditar("Decile a Jaim que llego tarde.",
                [{"name": "mandar_mensaje", "arguments": {"contacto": "Jaim", "mensaje": "Llegaste tarde."}}])
    print(json.dumps(r, ensure_ascii=False, indent=2))
