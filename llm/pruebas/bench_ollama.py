r"""
bench_ollama.py - velocidad de un modelo en Ollama (Fase 3 de plan_de_pruebas.md)

Le pide al modelo lo mismo que le va a pedir el asistente: un prompt de ~300 tokens (acciones,
contactos y un comando) y una respuesta corta en JSON. Ollama informa por sí mismo cuánto tardó en
cada parte, así que no hay que medir a mano:
  - carga:        cargar el modelo en memoria (solo la primera vez)
  - lectura:      procesar el prompt (tokens/s de "prompt")
  - generación:   escribir la respuesta (tokens/s al generar)
  - 1er token:    lectura + lo que tarda en arrancar a escribir

Corre cada caso 3 veces y se queda con la del medio. La primera corrida de cada modelo se descarta
(incluye la carga). No ejecuta nada: solo mide.

Uso (con Ollama corriendo):
  python llm\pruebas\bench_ollama.py qwen2.5:3b qwen3.5:4b --hilos 10 12
Resultados: se agregan a llm\resultados\velocidad.jsonl y se muestran en pantalla.
"""
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request

URL = "http://127.0.0.1:11434/api/generate"
AQUI = os.path.dirname(os.path.abspath(__file__))
RESULTADOS = os.path.join(os.path.dirname(AQUI), "resultados", "velocidad.jsonl")

# Prompt de ejemplo con el tamaño y la forma del que va a usar el asistente.
# PREFIJO: la parte fija (siempre igual). Después va el comando, que cambia en cada pedido.
# Ollama guarda en caché el prefijo: la primera vez lee todo ("frío"); después, solo el comando nuevo.
PREFIJO = """Sos el asistente de voz de WhatsApp de un frigorífico. Convertí el comando en JSON.
Acciones posibles: mandar_mensaje, mandar_audio, leer_mensajes, responder, reenviar, llamar,
cortar_llamada, recordar, silenciar, marcar_leido, buscar_mensaje, borrar_mensaje.
Contactos: Paola (alias Pao), Cacho, Jaim, Juaneli, portería, grupo Industrial Frigochaco,
grupo de mantenimiento, grupo de faena, proveedor, mecánico.
Formato: {"accion": "...", "contacto": "... o null", "mensaje": "... o null", "cuando": "... o null"}
Reglas: elegí la acción y el contacto SOLO de las listas. Si el comando no dice mensaje, mensaje es
null. Si dice una hora o un día, va en "cuando". No agregues texto fuera del JSON.
Ejemplo: "Mandale un mensaje a Pao que diga que llego tarde" ->
{"accion": "mandar_mensaje", "contacto": "Pao", "mensaje": "llego tarde", "cuando": null}

"""
# Comandos distintos (líneas de los guiones 3+), uno por corrida
COMANDOS = [
    "Recordale a Jaim que mañana llego tarde porque salgo del médico a las diez.",
    "Mandale un mensaje a Pao que diga que salgo en cinco minutos.",
    "Escribile a portería que el camión de las siete llega con veinte minutos de retraso.",
    "Silenciá el grupo Industrial Frigochaco hasta el lunes.",
]
def prompt_con(comando):
    return PREFIJO + f'Comando: "{comando}"\nJSON:'
PROMPT = prompt_con(COMANDOS[0])   # el que usan bench_openvino.py (prompt completo)


def _enviar(cuerpo):
    req = urllib.request.Request(URL, data=json.dumps(cuerpo).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())


def pedir(modelo, hilos, prompt=PROMPT):
    cuerpo = {"model": modelo, "prompt": prompt, "stream": False, "think": False,
              "options": {"num_thread": hilos, "temperature": 0, "num_predict": 60, "seed": 1}}
    t = time.perf_counter()
    try:
        d = _enviar(cuerpo)
    except urllib.error.HTTPError as e:
        # qwen2.5 no tiene modo "pensar": si Ollama rechaza el campo "think", se reintenta sin él
        if e.code == 400 and "think" in cuerpo:
            cuerpo.pop("think")
            t = time.perf_counter()
            d = _enviar(cuerpo)
        else:
            raise RuntimeError(f"Ollama respondió {e.code}: {e.read().decode(errors='replace')[:200]}")
    total = time.perf_counter() - t
    s = lambda ns: ns / 1e9
    return {
        "carga_s": s(d.get("load_duration", 0)),
        "prompt_tokens": d.get("prompt_eval_count", 0),
        "lectura_s": s(d.get("prompt_eval_duration", 0)),
        "lectura_tok_s": d.get("prompt_eval_count", 0) / max(s(d.get("prompt_eval_duration", 1)), 1e-9),
        "salida_tokens": d.get("eval_count", 0),
        "generacion_tok_s": d.get("eval_count", 0) / max(s(d.get("eval_duration", 1)), 1e-9),
        "total_s": total,
        "respuesta": d.get("response", "").strip(),
    }


if __name__ == "__main__":
    args = sys.argv[1:]
    hilos = [10, 12]
    if "--hilos" in args:
        i = args.index("--hilos")
        hilos = [int(x) for x in args[i + 1:]]
        args = args[:i]
    modelos = args or ["qwen2.5:3b"]
    os.makedirs(os.path.dirname(RESULTADOS), exist_ok=True)

    print(f"{'modelo':12} {'hilos':>5} {'caso':13} {'leídos':>7} {'lectura':>11} {'genera':>11} {'total':>7}  respuesta",
          flush=True)
    for modelo in modelos:
        for h in hilos:
            # Descargar el modelo de memoria: así el "frío" lee el prompt entero sin caché
            try:
                _enviar({"model": modelo, "keep_alive": 0})
            except Exception:
                pass
            filas = []
            frio = pedir(modelo, h, prompt_con(COMANDOS[0]))          # carga + prompt entero
            filas.append(("frío", frio))
            nuevos = [pedir(modelo, h, prompt_con(c)) for c in COMANDOS[1:]]   # prefijo en caché
            filas.append(("comando nuevo", sorted(nuevos, key=lambda r: r["total_s"])[1]))
            for caso, r in filas:
                print(f"{modelo:12} {h:>5} {caso:13} {r['prompt_tokens']:>6}t {r['lectura_tok_s']:7.1f} t/s "
                      f"{r['generacion_tok_s']:7.1f} t/s {r['total_s']:6.1f}s  {r['respuesta'][:70]}", flush=True)
                with open(RESULTADOS, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"fecha": time.strftime("%Y-%m-%d %H:%M"), "motor": "ollama", "dispositivo": "CPU",
                                        "modelo": modelo, "hilos": h, "caso": caso, **r,
                                        "nota": os.environ.get("NOTA_BENCH", "PC tranquila")},
                                       ensure_ascii=False) + "\n")
