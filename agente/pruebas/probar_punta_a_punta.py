r"""
pruebas/probar_punta_a_punta.py - el circuito completo del asistente SIN micrófono y SIN WhatsApp real:

  voz\asistente.py --texto "..." --respuestas "..."   (el mismo código que corre agente.exe)
     -> rutinas.py (mandar mensaje, llamada, audio)  o  /pedido (LLM + auditor)
     -> API de prueba en :18000 -> whatsapp y navegador FALSOS (:18080 / :18090): no sale nada real.

  - LLM: el Ollama real (127.0.0.1:11434, gemma4:e4b) si está andando; si no, el falso.
  - Auditor: el real (127.0.0.1:8100) si está "listo" (gasta 1-2 llamadas a Claude); si no, el falso.
  - Contactos y mensajes de prueba con prefijo "PRUEBA " en la base real; se borran al final.
  - No toca los servicios reales (8000/8080/8090) ni detiene PostgreSQL si no lo arrancó.

Uso:  agente\venv\Scripts\python.exe agente\pruebas\probar_punta_a_punta.py
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import psycopg
from psycopg.rows import dict_row

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
PROYECTO = os.path.dirname(RAIZ)
PY_AGENTE = os.path.join(RAIZ, "venv", "Scripts", "python.exe")
PY_PROYECTO = os.path.join(PROYECTO, "venv", "Scripts", "python.exe")
MEDIA = os.path.join(RAIZ, "media")
API, WA, OLL_FALSO, AUD_FALSO = "http://127.0.0.1:18000", "http://127.0.0.1:18080", "http://127.0.0.1:18011", "http://127.0.0.1:18100"
CORRIDA = uuid.uuid4().hex[:6]
ZOILO = ("PRUEBA Zoilo Quiroga", "5490000777001@s.whatsapp.net")
MARTA = ("PRUEBA Marta Benitez", "5490000777002@s.whatsapp.net")


def leer_env():
    env = {}
    for l in open(os.path.join(RAIZ, ".env"), encoding="utf-8-sig"):
        if "=" in l and not l.strip().startswith("#"):
            k, v = l.strip().split("=", 1)
            env[k.strip()] = v.strip()
    return env


def anda(url, prueba=lambda r: r.status_code == 200):
    try:
        return prueba(httpx.get(url, timeout=3))
    except Exception:
        return False


def esperar(url, s=60):
    fin = time.time() + s
    while time.time() < fin:
        if anda(url, lambda r: r.status_code < 500):
            return True
        time.sleep(0.5)
    return False


def main():
    env = leer_env()
    db = f"postgresql://linkgestion:{quote(env['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:{env.get('PG_PUERTO', '5433')}/linkgestion"
    sql = lambda q, *p: psycopg.connect(db, row_factory=dict_row, autocommit=True).execute(q, p)
    if not anda("http://127.0.0.1:" + env.get("PG_PUERTO", "5433"), lambda r: True) and \
            subprocess.run([os.path.join(RAIZ, "motores", "pgsql", "bin", "pg_isready.exe"), "-h", "127.0.0.1",
                            "-p", env.get("PG_PUERTO", "5433"), "-q"]).returncode != 0:
        print("PostgreSQL no está andando: arrancalo (o corré agente.exe) y volvé a probar.")
        return 1

    llm_real = anda("http://127.0.0.1:11434/api/tags",
                    lambda r: any(m["name"].startswith("gemma4:e4b") for m in r.json().get("models", [])))
    aud_real = anda("http://127.0.0.1:8100/estado", lambda r: r.json().get("estado") == "listo")
    print(f"LLM: {'gemma4:e4b REAL' if llm_real else 'falso'} | auditor: {'REAL (Claude)' if aud_real else 'falso'}")

    tmp = tempfile.mkdtemp(prefix="linkgestion_e2e_")
    shutil.copy(os.path.join(PROYECTO, "hotwords.json"), os.path.join(tmp, "hotwords.json"))
    hijos, resultados = [], []
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8", DATABASE_URL=db, VOZ="0", HISTORIAL_LENTO="0",
                   PRECALENTAR="1" if llm_real else "0", HOTWORDS_JSON=os.path.join(tmp, "hotwords.json"),
                   DATOS_DIR=tmp, MEDIA_DIR=MEDIA, WHATSAPP_URL=WA, NAVEGADOR_URL="http://127.0.0.1:18090",
                   OLLAMA_URL="http://127.0.0.1:11434" if llm_real else OLL_FALSO,
                   AUDITOR_URL="http://127.0.0.1:8100" if aud_real else AUD_FALSO, API_TOKEN="")
    http = httpx.Client(timeout=30)
    try:
        hijos.append(subprocess.Popen([PY_AGENTE, os.path.join(AQUI, "servicios_falsos.py"), "--media", MEDIA],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        hijos.append(subprocess.Popen([PY_AGENTE, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "18000"],
                                      cwd=os.path.join(RAIZ, "api"), env=entorno,
                                      stdout=open(os.path.join(tmp, "api.log"), "w", encoding="utf-8"), stderr=subprocess.STDOUT))
        assert esperar(WA + "/estado") and esperar(API + "/herramientas"), "no levantaron la API o los falsos"

        # datos de prueba: la libreta falsa + mensajes recibidos (conversación previa)
        http.post(API + "/contactos/sincronizar")
        ahora = datetime.now(timezone.utc)
        for i, (jid, texto, mins) in enumerate([(ZOILO[1], "¿Venís hoy a la planta?", 30), (ZOILO[1], "El camión ya salió", 20),
                                               (MARTA[1], "Hola, ¿cómo va?", 25)]):
            sql("INSERT INTO mensajes (id, chat_jid, remitente_jid, de_mi, tipo, texto, fecha) VALUES (%s,%s,%s,false,'texto',%s,%s)",
                f"PRUEBA-{CORRIDA}-{i}", jid, jid, texto, ahora - timedelta(minutes=mins))

        def liberar():
            sql("UPDATE envios SET fecha = fecha - interval '2 hours' WHERE chat_jid LIKE '54900007%%'")
            http.delete(WA + "/recibidos")

        def asistente(texto, respuestas="", confirmar="no"):
            liberar()
            r = subprocess.run([PY_PROYECTO, os.path.join(RAIZ, "voz", "asistente.py"), "--texto", texto,
                                "--respuestas", respuestas, "--confirmar", confirmar],
                               cwd=PROYECTO, env=dict(os.environ, PYTHONIOENCODING="utf-8", VOZ="0", API_URL=API),
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=400)
            return r.stdout + r.stderr, http.get(WA + "/recibidos").json()

        def caso(nombre, f):
            try:
                detalle = f()
                resultados.append(True)
                print(f"[OK ] {nombre}" + (f"  -> {detalle}" if detalle else ""), flush=True)
            except AssertionError as e:
                resultados.append(False)
                print(f"[MAL] {nombre}\n      {e}", flush=True)

        def solo(rec, servicio, ruta):
            return [x for x in rec if x["servicio"] == servicio and x["ruta"] == ruta]

        def r1():
            salida, rec = asistente(f"Decile a {ZOILO[0]} que llego tarde a la reunión", "sí")
            e = solo(rec, "navegador", "/enviar")
            assert "rutina:" in salida, "no entró a la rutina:\n" + salida[-800:]
            assert len(e) == 1 and e[0]["datos"]["texto"] == "Llego tarde a la reunión" and e[0]["datos"]["titulo"] == ZOILO[0], \
                f"{e}\n{salida[-800:]}"
            return "«Llego tarde a la reunión» por el navegador (falso)"
        caso("rutina 1 directa: 'Decile a X que ...' -> confirma -> manda", r1)

        def r1b():
            salida, rec = asistente("Quiero mandar un mensaje", f"a {MARTA[0]}|decile que ya salgo para allá|sí")
            e = solo(rec, "navegador", "/enviar")
            assert len(e) == 1 and e[0]["datos"]["titulo"] == MARTA[0] and "ya salgo para allá" in e[0]["datos"]["texto"].lower(), \
                f"{e}\n{salida[-1200:]}"
            return e[0]["datos"]["texto"]
        caso("rutina 1 con preguntas: a quién / qué / confirmar", r1b)

        def r1c():
            salida, rec = asistente(f"Decile a {ZOILO[0]} que llego tarde", "cancelar")
            assert not solo(rec, "navegador", "/enviar"), f"¡mandó después de cancelar!\n{salida[-800:]}"
        caso("rutina 1: 'cancelar' no manda nada", r1c)

        def r2():
            salida, rec = asistente(f"Llamá a {ZOILO[0]}")
            assert solo(rec, "navegador", "/llamar") and solo(rec, "navegador", "/cortar"), f"{rec}\n{salida[-800:]}"
            return "llamar -> (ESPACIO simulado) -> cortar"
        caso("rutina 2: llamada y corte", r2)

        def r3():
            antes = set(glob.glob(os.path.join(MEDIA, "*.wav")))
            salida, rec = asistente(f"Mandale un audio a {MARTA[0]}", "sí")
            e = solo(rec, "whatsapp", "/enviar_archivo")
            assert len(e) == 1 and e[0]["datos"]["tipo"] == "audio" and e[0]["datos"]["jid"] == MARTA[1], f"{e}\n{salida[-1000:]}"
            ruta = e[0]["datos"]["archivo"]
            assert ruta.startswith(MEDIA) and os.path.exists(ruta), ruta
            os.remove(ruta)
            return f"grabación {os.path.basename(ruta)} (voz sintética) mandada por whatsmeow (falso)"
        caso("rutina 3: grabar audio -> confirmar -> mandar", r3)

        def r3b():
            antes = set(glob.glob(os.path.join(MEDIA, "*.wav")))
            salida, rec = asistente(f"Mandale un audio a {ZOILO[0]}", "cancelar")
            assert not solo(rec, "whatsapp", "/enviar_archivo"), "¡mandó el audio cancelado!"
            nuevos = set(glob.glob(os.path.join(MEDIA, "*.wav"))) - antes
            assert not nuevos, f"quedó la grabación descartada: {nuevos}\n{salida[-800:]}"
        caso("rutina 3: 'cancelar' no manda y BORRA la grabación", r3b)

        def c1():
            salida, rec = asistente("Cancelar.")
            assert "no hay nada para cancelar" in salida and not [x for x in rec if x["ruta"] in ("/enviar", "/llamar", "/enviar_archivo")], salida[-500:]
        caso("'Cancelar.' suelto -> 'No hay nada para cancelar' (no va al LLM)", c1)

        def claude_falso(nombre, args):
            if not aud_real:
                http.post(AUD_FALSO + "/falso/resolver", json={"respuesta": {"veredicto": "resuelto_por_claude", "id": 1,
                                                                             "llamadas": [{"name": nombre, "arguments": args}]}})

        def llm_lectura():
            claude_falso("ultimos_mensajes", {"contacto": ZOILO[0]})
            salida, rec = asistente(f"Leeme los últimos mensajes de {ZOILO[0]}")
            assert "El camión ya salió" in salida and '"herramienta": "ultimos_mensajes"' in salida, salida[-1500:]
            seg = next((l for l in salida.splitlines() if '"segundos"' in l), "")
            return f"ultimos_mensajes OK ({seg.strip()})"
        caso("pedido libre (lectura): Claude elige la herramienta y se dice el resultado", llm_lectura)

        def llm_envio():
            claude_falso("responder", {"contacto": MARTA[0], "mensaje": "mañana paso"})
            salida, rec = asistente(f"Respondele a {MARTA[0]} que mañana paso a buscar los remitos", "sí", confirmar="si")
            e = solo(rec, "navegador", "/enviar")
            assert len(e) == 1 and e[0]["datos"]["titulo"] == MARTA[0] and "mañana paso" in e[0]["datos"]["texto"].lower(), \
                f"{e}\n{salida[-1500:]}"
            return f"«{e[0]['datos']['texto']}» ({'rutina' if 'rutina:' in salida else 'Claude /resolver'})"
        caso("pedido con efecto: rutina o Claude + confirmación de voz -> manda (al navegador falso)", llm_envio)

        def sombra_guardada():
            time.sleep(3 if not llm_real else 25)
            filas = list(sql("SELECT dictado, coincide, ms_local FROM sombra_llm WHERE dictado LIKE '%%PRUEBA %%'"))
            if not llm_real:
                return "Ollama no está: la sombra se saltea sin error"
            assert filas, "no se guardó la sombra"
            return "; ".join(f"coincide={f['coincide']} ({f['ms_local']} ms)" for f in filas)
        caso("modo sombra: gemma4:e4b propone en paralelo y se guarda (sin ejecutar)", sombra_guardada)
    finally:
        for h in hijos:
            h.kill()
            h.wait()
        try:
            sql("DELETE FROM mensajes WHERE id LIKE %s OR chat_jid LIKE '54900007%%' OR chat_jid LIKE '1203630000007%%'", f"PRUEBA-{CORRIDA}-%")
            sql("DELETE FROM envios WHERE chat_jid LIKE '54900007%%' OR chat_jid LIKE '1203630000007%%'")
            sql("DELETE FROM chats WHERE jid LIKE '54900007%%' OR jid LIKE '1203630000007%%'")
            sql("DELETE FROM acciones WHERE argumentos::text LIKE '%%PRUEBA%%' OR argumentos::text LIKE '%%54900007%%'")
            sql("DELETE FROM contactos WHERE nombre LIKE 'PRUEBA %%' OR jid LIKE '54900007%%' OR jid LIKE '1203630000007%%'")
            sql("DELETE FROM sombra_llm WHERE dictado LIKE '%%PRUEBA %%' OR dictado = 'Cancelar.'")
            if aud_real:
                sql("DO $$ BEGIN IF to_regclass('public.auditorias') IS NOT NULL THEN "
                    "DELETE FROM auditorias WHERE dictado LIKE '%PRUEBA %'; END IF; END $$")
            print("Limpieza hecha.")
        except Exception as e:
            print("Ojo, la limpieza falló:", e)
        for f in glob.glob(os.path.join(MEDIA, "PRUEBA-*")) + glob.glob(os.path.join(MEDIA, "audio-para-prueba-*")):
            os.remove(f)
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nRESULTADO: {sum(resultados)}/{len(resultados)} casos bien")
    return 0 if all(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
