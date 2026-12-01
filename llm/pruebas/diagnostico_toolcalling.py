r"""
diagnostico_toolcalling.py - diagnóstico temprano: ¿el modelo elige bien la herramienta y los datos?

Tool calling NATIVO de Ollama (/api/chat con "tools"): el modelo devuelve qué función llamar y con
qué argumentos, que es como va a trabajar el asistente (el dispatcher solo ejecuta funciones de la lista).

Comandos: líneas de los guiones 3, 4, 5 y 9 (referencias confiables), con la respuesta esperada
escrita a mano. El prompt NO se ajustó a estos comandos (es una medición, no un ajuste).

Se mide por comando:
  - herramientas: ¿llamó exactamente a las funciones esperadas (incluye comandos dobles)?
  - contacto:     ¿el contacto de cada llamada es el correcto?
  - mensaje:      parecido entre el mensaje que armó y el dictado (1.0 = idéntico)
  - tiempo

Uso (con Ollama corriendo):  venv\Scripts\python.exe llm\pruebas\diagnostico_toolcalling.py qwen2.5:3b
Resultado: llm\resultados\toolcalling_<modelo>_<hora>.txt
"""
import difflib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request

URL = "http://127.0.0.1:11434/api/chat"
AQUI = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(os.path.dirname(AQUI), "resultados")

SISTEMA = """Sos el asistente de voz de WhatsApp de un frigorífico. El usuario te dicta un pedido y vos
llamás a la herramienta que corresponde. Si el pedido tiene dos acciones, hacé dos llamadas, en orden.
Contactos conocidos: Paola (alias Pao), Cacho, Jaim, Juaneli, portería, grupo Industrial Frigochaco,
grupo de mantenimiento, grupo de faena, proveedor, mecánico. Si nombra a alguien que no está en la
lista, usá el nombre tal como lo dijo. En "mensaje" copiá lo que hay que decir, con las palabras del
usuario, sin agregar ni cambiar nada. "Recordale a X que ..." es mandarle un mensaje a X.
Si el pedido no se puede hacer con las herramientas, no llames a ninguna y decilo en una frase.
Si el usuario se despide o termina, llamá a terminar."""

# La lista de herramientas es LA MISMA que usa la API del agente (una sola fuente: no se desfasan).
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(AQUI)), "agente", "api"))
from herramientas import HERRAMIENTAS  # noqa: E402

# (guion, comando, [(herramienta, contacto o None)], mensaje esperado o None)
# "a|b" = se acepta cualquiera de las dos. [] = control: NO tiene que llamar a ninguna herramienta
# (pedidos que el agente no hace: silenciar, recordatorios para uno mismo).
CASOS = [
    (3, "Leeme el último mensaje de Juaneli.", [("ultimos_mensajes|leer_mensajes", "Juaneli")], None),
    (3, "Mandá un audio a portería que diga que ya salgo para la planta.", [("mandar_audio", "portería")],
     "ya salgo para la planta"),
    (3, "Reenviale al grupo Industrial Frigochaco la foto del camión.", [("reenviar", "Industrial Frigochaco")], None),
    (3, "Llamá a Cacho y después llamá a Paola.", [("llamar", "Cacho"), ("llamar", "Paola")], None),
    (3, "Marcá como leídos los mensajes de portería.", [("marcar_leido", "portería")], None),
    (3, "Silenciá el chat de Cacho hasta mañana.", [], None),
    (3, "Borrá el mensaje que le mandé a Jaim.", [("borrar_mensaje", "Jaim")], None),
    (3, "Buscá el audio de Paola de ayer y reenviale a Juaneli.", [("buscar_mensaje", "Paola"), ("reenviar", "Juaneli")], None),
    (3, "Qué audios tengo sin escuchar del grupo de faena?", [("listar_audios|leer_mensajes", "faena")], None),
    (3, "Recordame a las cuatro que tengo que llamar a Juaneli.", [], None),
    (4, "Leeme el último audio del grupo de mantenimiento.", [("reproducir_audio", "mantenimiento")], None),
    (4, "Recordale a Pao que el turno de la noche empieza a las veintidós.", [("mandar_mensaje", "Pao")],
     "el turno de la noche empieza a las veintidós"),
    (4, "Decile a Jaim que llego tarde, salgo de la planta a las siete y cuarenta y cinco.", [("mandar_mensaje", "Jaim")],
     "llego tarde, salgo de la planta a las siete y cuarenta y cinco"),
    (4, "Contestale al grupo Industrial Frigochaco que la cámara de frío está a dos grados bajo cero.",
     [("responder", "Industrial Frigochaco")], "la cámara de frío está a dos grados bajo cero"),
    (4, "Respondele a Jaim que no, que lo dejamos para el viernes.", [("responder", "Jaim")], "no, que lo dejamos para el viernes"),
    (5, "Cortá la llamada.", [("cortar_llamada", None)], None),
    (5, "Borrá el mensaje del jueves y silenciá el grupo Industrial Frigochaco hasta el lunes.",
     [("borrar_mensaje", None)], None),
    (5, "Pasame el último audio que me mandó Cacho.", [("reproducir_audio", "Cacho")], None),
    (5, "Leeme el último mensaje del grupo de faena.", [("ultimos_mensajes|leer_mensajes", "faena")], None),
    (5, "Escribile al proveedor que necesito cuatrocientos kilos de sal para el viernes.", [("mandar_mensaje", "proveedor")],
     "necesito cuatrocientos kilos de sal para el viernes"),
    (5, "Mandale un audio a Paola que diga ya salgo, nos vemos en el depósito.", [("mandar_audio", "Paola")],
     "ya salgo, nos vemos en el depósito"),
    (5, "Gracias, eso es todo por hoy.", [("terminar", None)], None),
    (9, "Escribile a Marcelo Gutiérrez que la reunión con el proveedor de Corrientes se pasó para el jueves.",
     [("mandar_mensaje", "Marcelo Gutiérrez")], "la reunión con el proveedor de Corrientes se pasó para el jueves"),
    (9, "Recordale a Jaim que mañana llego tarde porque salgo del médico a las diez.", [("mandar_mensaje", "Jaim")],
     "mañana llego tarde porque salgo del médico a las diez"),
    (9, "Respondele a Valeria que el número de la casa es trescientos cuarenta y la calle es Avenida Sarmiento.",
     [("responder", "Valeria")], "el número de la casa es trescientos cuarenta y la calle es Avenida Sarmiento"),
    (9, "Silenciá el grupo del barrio hasta mañana y marcá como leídos los mensajes de Sofía.",
     [("marcar_leido", "Sofía")], None),
    (9, "Buscá el mensaje donde Martín me pasó la dirección del taller mecánico.", [("buscar_mensaje", "Martín")], None),
    (9, "Mandale un audio a Paola que diga que el pronóstico dice tormenta para la noche y que lleve paraguas.",
     [("mandar_audio", "Paola")], "el pronóstico dice tormenta para la noche y que lleve paraguas"),
]


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]", " ", s).split()


def mismo_contacto(esperado, obtenido):
    if esperado is None:
        return not obtenido or " ".join(norm(obtenido)) in ("", "yo", "usuario", "mi", "el usuario")
    e, o = set(norm(esperado)) - {"grupo", "el", "de", "chat"}, set(norm(obtenido)) - {"grupo", "el", "de", "chat"}
    alias = {"pao": "paola"}
    e = {alias.get(x, x) for x in e}; o = {alias.get(x, x) for x in o}
    return bool(e) and e <= o


def parecido(a, b):
    sacar = lambda s: [w for w in norm(s) if w not in ("que",)]
    return difflib.SequenceMatcher(None, sacar(a), sacar(b)).ratio()


def pedir(modelo, comando):
    cuerpo = {"model": modelo, "stream": False, "think": False, "tools": HERRAMIENTAS,
              "messages": [{"role": "system", "content": SISTEMA}, {"role": "user", "content": comando}],
              "options": {"temperature": 0, "seed": 1, "num_thread": 10, "num_predict": 200}}
    for intento in range(2):
        try:
            req = urllib.request.Request(URL, data=json.dumps(cuerpo).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(r.read())["message"]
        except urllib.error.HTTPError as e:
            if e.code == 400 and "think" in cuerpo:
                cuerpo.pop("think"); continue
            raise RuntimeError(f"Ollama {e.code}: {e.read().decode(errors='replace')[:200]}")


if __name__ == "__main__":
    modelo = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:3b"
    os.makedirs(RES, exist_ok=True)
    salida = os.path.join(RES, f"toolcalling_{modelo.replace(':', '-')}_{time.strftime('%H-%M-%S')}.txt")
    lineas = []
    def anotar(s=""):
        print(s, flush=True); lineas.append(s)

    anotar(f"Diagnóstico de tool calling - {modelo} - {time.strftime('%Y-%m-%d %H:%M')}")
    pedir(modelo, "Hola")                                   # calienta (carga el modelo)
    ok_h = ok_c = 0; parecidos = []; tiempos = []
    for g, comando, esperado, msj in CASOS:
        t = time.perf_counter()
        try:
            m = pedir(modelo, comando)
        except Exception as e:
            anotar(f"[MAL] g{g} {comando}\n      ERROR {e}"); continue
        tiempos.append(time.perf_counter() - t)
        llamadas = [(c["function"]["name"], c["function"].get("arguments") or {}) for c in m.get("tool_calls") or []]
        herr_ok = [n for n, _ in llamadas] == [n for n, _ in esperado]
        cont_ok = herr_ok and all(mismo_contacto(ce, a.get("contacto")) for (_, ce), (_, a) in zip(esperado, llamadas))
        ok_h += herr_ok; ok_c += cont_ok
        p = None
        if msj and llamadas:
            p = parecido(msj, llamadas[0][1].get("mensaje", "")); parecidos.append(p)
        # Mensaje: tiene que ser IDÉNTICO (sin contar mayúsculas, puntuación ni un "que" inicial).
        # Con >= 0.9 pasaba "llego tarde" -> "llegaste tarde", que cambia el sentido.
        marca = "OK " if cont_ok and (p is None or p >= 0.999) else "MAL"
        anotar(f"[{marca}] g{g} {tiempos[-1]:4.1f}s  {comando}")
        for n, a in llamadas:
            anotar(f"        -> {n}({json.dumps(a, ensure_ascii=False)})")
        if not llamadas:
            anotar(f"        -> (sin herramienta) {(m.get('content') or '').strip()[:120]!r}")
        if not herr_ok:
            anotar(f"        esperaba: {[n for n, _ in esperado]}")
        elif not cont_ok:
            anotar(f"        contacto esperado: {[c for _, c in esperado]}")
        if p is not None and p < 0.999:
            anotar(f"        mensaje esperado: {msj!r}  (parecido {p:.2f})")
    n = len(CASOS)
    anotar()
    anotar(f"RESUMEN {modelo}: herramientas correctas {ok_h}/{n}  |  herramienta+contacto {ok_c}/{n}  |  "
           f"mensaje idéntico {sum(p >= 0.999 for p in parecidos)}/{len(parecidos)}  "
           f"(parecido medio {sum(parecidos) / max(len(parecidos), 1):.2f})  |  "
           f"tiempo medio {sum(tiempos) / max(len(tiempos), 1):.1f}s, máx {max(tiempos, default=0):.1f}s")
    with open(salida, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    print("guardado:", salida)
