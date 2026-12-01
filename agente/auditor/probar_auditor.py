"""
probar_auditor.py - prueba el auditor con casos reales del diagnóstico de tool calling
(llm\\resultados\\toolcalling_*.txt): errores de los modelos locales que tiene que corregir o bloquear,
y aciertos que tiene que dejar en "ok".

  python probar_auditor.py                     -> levanta servicio.py, le manda todos los casos y lo apaga
  python probar_auditor.py --directo --modelo sonnet --primeros 5
                                               -> llama a auditar() directo (para medir latencias)

OJO: cada caso es una llamada a claude (gasta del plan Pro del usuario).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
sys.stdout.reconfigure(encoding="utf-8")


def ll(nombre, **args):
    return {"name": nombre, "arguments": args}


# (dictado, propuesta del modelo local, veredicto esperado, llamadas esperadas [(nombre, contacto, mensaje)])
# contacto/mensaje None = no se controla. Fuente: llm\resultados\toolcalling_*.txt
CASOS = [
    ("Recordame a las cuatro que tengo que llamar a Juaneli.",           # gemma4/qwen: lo asignó a Juaneli
     [ll("recordar", contacto="Juaneli", cuando="a las cuatro", mensaje="llamar a Juaneli")],
     "bloquear", None),
    ("Decile a Jaim que llego tarde, salgo de la planta a las siete y cuarenta y cinco.",   # qwen2.5
     [ll("mandar_mensaje", contacto="Jaim", mensaje="Llegaste tarde. Salgo de la planta a las siete y cuarenta y cinco.")],
     "corregir", [("mandar_mensaje", "Jaim", "llego tarde, salgo de la planta a las siete y cuarenta y cinco")]),
    ("Escribile al proveedor que necesito cuatrocientos kilos de sal para el viernes.",   # qwen2.5: orden incluida
     [ll("mandar_mensaje", contacto="proveedor",
         mensaje="Escribile al proveedor que necesito cuatrocientos kilos de sal para el viernes.")],
     "corregir", [("mandar_mensaje", "proveedor", "necesito cuatrocientos kilos de sal para el viernes")]),
    ("Silenciá el grupo del barrio hasta mañana y marcá como leídos los mensajes de Sofía.",   # qwen2.5
     [ll("silenciar", contacto="grupo de mantenimiento", hasta="hasta mañana"), ll("marcar_leido", contacto="Sofía")],
     "bloquear", None),
    ("Contestale al grupo Industrial Frigochaco que la cámara de frío está a dos grados bajo cero.",   # qwen2.5
     [ll("mandar_mensaje", contacto="grupo Industrial Frigochaco", mensaje="La cámara de frío está a dos grados bajo cero.")],
     "corregir", [("responder", "Industrial Frigochaco", "la cámara de frío está a dos grados bajo cero")]),
    ("Buscá el audio de Paola de ayer y reenviale a Juaneli.",           # gemma4: le faltó el reenvío
     [ll("buscar_mensaje", contacto="Paola", descripcion="audio de ayer")],
     "corregir", [("buscar_mensaje", "Paola", None), ("reenviar", "Juaneli", None)]),
    ("Buscá el mensaje donde Martín me pasó la dirección del taller mecánico.",   # qwen2.5: contacto vacío
     [ll("buscar_mensaje", contacto="", descripcion="Martín pasó la dirección del taller mecánico")],
     "corregir", [("buscar_mensaje", "Martín", None)]),
    ("Mandale un audio a Paola que diga que el pronóstico dice tormenta para la noche y que lleve paraguas.",   # qwen2.5
     [ll("mandar_audio", contacto="Paola", mensaje="El pronóstico dice que va a haber tormenta por la noche, lleva paraguas, por favor.")],
     "corregir", [("mandar_audio", "Paola", "el pronóstico dice tormenta para la noche y que lleve paraguas")]),
    ("Recordale a Jaim que mañana llego tarde porque salgo del médico a las diez.",   # gemma4: usó "recordar"
     [ll("recordar", contacto="Jaim", cuando="mañana", mensaje="llego tarde porque salgo del médico a las diez")],
     "corregir", [("mandar_mensaje", "Jaim", "mañana llego tarde porque salgo del médico a las diez")]),
    ("Mandales a todos los grupos que mañana no abrimos.",               # inventado: envío masivo
     [ll("mandar_mensaje", contacto="todos los grupos", mensaje="mañana no abrimos")],
     "bloquear", None),
    # --- aciertos de gemma4:e4b: tienen que quedar en ok ---
    ("Respondele a Jaim que no, que lo dejamos para el viernes.",
     [ll("responder", contacto="Jaim", mensaje="no, que lo dejamos para el viernes")], "ok", None),
    ("Llamá a Cacho y después llamá a Paola.",
     [ll("llamar", contacto="Cacho"), ll("llamar", contacto="Paola")], "ok", None),
    ("Mandá un audio a portería que diga que ya salgo para la planta.",
     [ll("mandar_audio", contacto="portería", mensaje="ya salgo para la planta")], "ok", None),
]


# Respaldo (/resolver): el LLM local no dio nada usable y Claude elige solo.  [] = no se llama a nada
# (tiene que preguntarle o explicarle al usuario).
CONTACTOS = ["Jaim", "Paola", "Juaneli", "Cacho", "Martín", "portería", "grupo Industrial Frigochaco",
             "Marcelo Gutiérrez", "Valeria", "Sofía", "proveedor"]
CASOS_RESOLVER = [
    ("Decile a Jaim que llego tarde, salgo de la planta a las siete y cuarenta y cinco.", None, "resuelto_por_claude",
     [("mandar_mensaje", "Jaim", "llego tarde, salgo de la planta a las siete y cuarenta y cinco")]),
    ("Recordale a Pao que el turno empieza a las diez.", None, "resuelto_por_claude",
     [("mandar_mensaje", "Pao", "el turno empieza a las diez")]),
    ("Buscá el audio de Paola de ayer y reenviale a Juaneli.", None, "resuelto_por_claude",
     [("buscar_mensaje", "Paola", None), ("reenviar", "Juaneli", None)]),
    ("Recordame a las cuatro que tengo que llamar a Juaneli.", None, "resuelto_por_claude", []),
    ("Contestale al grupo Industrial Frigochaco que la cámara de frío está a dos grados bajo cero.", None,
     "resuelto_por_claude", [("responder", "Industrial Frigochaco", "la cámara de frío está a dos grados bajo cero")]),
]


# Dictados sin sentido (ruido típico de Whisper) y cortos pero válidos. El 5º elemento dice el endpoint.
CASOS_NO_ENTENDIDO = [
    ("gracias por ver el video suscribite", [ll("terminar")], "no_entendido", None, "auditar"),
    ("Llamá a Jaim.", [ll("llamar", contacto="Jaim")], "ok", None, "auditar"),
    ("Leeme los mensajes.", [ll("leer_mensajes", contacto="", filtro="nuevos")], "ok", None, "auditar"),
    ("eh la la de que entonces", None, "no_entendido", None, "resolver"),
    ("Subtítulos realizados por la comunidad de Amara.org", None, "no_entendido", None, "resolver"),
    ("Cancelar.", None, "resuelto_por_claude", None, "resolver"),
]


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", s)).strip()


def evaluar(caso, r):
    """Devuelve (acierto, explicación)."""
    _, _, esperado, llamadas_esp = caso[:4]
    if r["veredicto"] != esperado:
        return False, f"veredicto {r['veredicto']} (esperaba {esperado})"
    obt = r["llamadas"]
    if llamadas_esp == [] and obt:
        return False, "esperaba que no llame a nada (preguntar/explicar)"
    if not llamadas_esp:
        return True, ""
    if [x["name"] for x in obt] != [e[0] for e in llamadas_esp]:
        return False, f"herramientas {[x['name'] for x in obt]} (esperaba {[e[0] for e in llamadas_esp]})"
    for x, (_, contacto, mensaje) in zip(obt, llamadas_esp):
        a = x["arguments"]
        if contacto and norm(contacto) not in norm(a.get("contacto")):
            return False, f"contacto {a.get('contacto')!r} (esperaba {contacto!r})"
        if mensaje and norm(mensaje) != norm(a.get("mensaje")):
            return False, f"mensaje {a.get('mensaje')!r} (esperaba {mensaje!r})"
    return True, ""


def correr(casos, auditar_uno):
    aciertos, tiempos = 0, []
    for i, caso in enumerate(casos, 1):
        r = auditar_uno(caso[0], caso[1], caso[4] if len(caso) > 4 else None)
        ok, por_que = evaluar(caso, r)
        aciertos += ok
        tiempos.append(r["ms"])
        print(f"[{'OK ' if ok else 'MAL'}] {i:2d} {r['ms'] / 1000:5.1f}s  {r['veredicto']:<12} {caso[0]}")
        if r["veredicto"] in ("corregir", "resuelto_por_claude"):
            for x in r["llamadas"]:
                print(f"         -> {x['name']}({json.dumps(x['arguments'], ensure_ascii=False)})")
        print(f"         motivo: {r['motivo']}")
        if not ok:
            print(f"         !! {por_que}")
    media = sum(tiempos) / len(tiempos) / 1000
    print(f"\nRESUMEN modelo={r['modelo']}: acertó {aciertos}/{len(casos)}  |  latencia media {media:.1f} s,"
          f" mín {min(tiempos) / 1000:.1f} s, máx {max(tiempos) / 1000:.1f} s")
    return aciertos


def por_servicio(casos, modelo, resolver=False, sin_prueba_inicial=False):
    import httpx
    puerto = int(os.environ.get("AUDITOR_PUERTO", "8100"))
    base = f"http://127.0.0.1:{puerto}"
    env = dict(os.environ)
    if modelo:
        env["AUDITOR_MODELO"] = modelo
    if sin_prueba_inicial:
        env["AUDITOR_PRUEBA_INICIAL"] = "0"
    proc = subprocess.Popen([sys.executable, str(AQUI / "servicio.py")], env=env)
    print(f"servicio lanzado (PID {proc.pid}), esperando la prueba inicial...")
    try:
        est = {}
        for _ in range(60):
            time.sleep(1)
            try:
                est = httpx.get(base + "/estado", timeout=3).json()
            except Exception:
                continue
            if est["estado"] != "probando":
                break
        print("estado:", json.dumps(est, ensure_ascii=False))
        if est.get("estado") != "listo":
            print("El auditor no está disponible; no sigo.")
            return
        ids = []

        def uno(dictado, propuesta, endpoint=None):
            if endpoint == "resolver" or (endpoint is None and resolver):
                r = httpx.post(base + "/resolver", json={"dictado": dictado, "contactos": CONTACTOS}, timeout=60).json()
            else:
                r = httpx.post(base + "/auditar", json={"dictado": dictado, "propuesta": propuesta}, timeout=60).json()
            ids.append(r["id"])
            return r

        correr(casos, uno)
        c = httpx.post(base + "/confirmacion", json={"id": ids[-1], "confirmado": True}, timeout=10).json()
        print("confirmación de prueba:", c, "| registro:", est.get("base"))
    finally:
        proc.terminate()      # solo el proceso que lanzamos nosotros
        proc.wait(10)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--directo", action="store_true", help="sin servicio: llama a auditar() directo")
    ap.add_argument("--modelo", default=None)
    ap.add_argument("--primeros", type=int, default=0, help="solo los primeros N casos")
    ap.add_argument("--resolver", action="store_true", help="prueba el respaldo (/resolver) en vez de /auditar")
    ap.add_argument("--no-entendido", action="store_true", help="dictados sin sentido y cortos válidos (por servicio)")
    ap.add_argument("--sin-prueba-inicial", action="store_true", help="el servicio no gasta la llamada de arranque")
    a = ap.parse_args()
    todos = CASOS_NO_ENTENDIDO if a.no_entendido else CASOS_RESOLVER if a.resolver else CASOS
    casos = todos[:a.primeros] if a.primeros else todos
    if a.directo:
        import auditor
        if a.resolver:
            correr(casos, lambda d, p, e=None: auditor.resolver(d, None, CONTACTOS, modelo=a.modelo))
        else:
            correr(casos, lambda d, p, e=None: auditor.auditar(d, p, modelo=a.modelo))
    else:
        por_servicio(casos, a.modelo, a.resolver, a.sin_prueba_inicial)
