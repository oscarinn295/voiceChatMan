r"""
pruebas/probar_api.py - prueba de punta a punta de la API del agente SIN WhatsApp real y SIN modelos.

  1. Arranca PostgreSQL si no está corriendo (y al final lo detiene SOLO si lo arrancó esta prueba).
  2. Arranca pruebas\servicios_falsos.py (whatsapp :18080, navegador :18090 y Ollama :18011, falsos)
     y la API (uvicorn :18000) con VOZ=0, HISTORIAL_LENTO=0, HOTWORDS_JSON en una COPIA temporal
     (nunca el hotwords.json real) y DATOS_DIR/MEDIA_DIR en una carpeta temporal.
  3. Carga mensajes de prueba (contactos con prefijo "PRUEBA "), prueba cada caso y mira lo que
     llegó a los servicios falsos y a la base.
  4. Borra todo lo que creó (contactos, mensajes, envíos, chats y acciones de la prueba).

No toca los servicios reales (8000/8080/8090/11434). Imprime OK/MAL por caso; sale con 1 si algo falla.

Uso:  venv\Scripts\python.exe pruebas\probar_api.py
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import psycopg
from psycopg.rows import dict_row

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)                                   # agente\
PROYECTO = os.path.dirname(RAIZ)
PG_BIN = os.path.join(RAIZ, "motores", "pgsql", "bin")
PG_DATOS = os.path.join(RAIZ, "datos", "postgres")
P_API, P_WA, P_NAV, P_OLL, P_AUD = 18000, 18080, 18090, 18011, 18100
API, WA, NAV, OLL, AUD = (f"http://127.0.0.1:{p}" for p in (P_API, P_WA, P_NAV, P_OLL, P_AUD))
CORRIDA = uuid.uuid4().hex[:6]
HOTWORDS_REAL = os.path.join(PROYECTO, "hotwords.json")

ZOILO = ("PRUEBA Zoilo Quiroga", "5490000777001@s.whatsapp.net")
MARTA = ("PRUEBA Marta Benitez", "5490000777002@s.whatsapp.net")
ASADO = ("PRUEBA Grupo Asado", "120363000000777003@g.us")
SINCHAT = ("PRUEBA Nuevo Sinchat", "5490000777008@s.whatsapp.net")
YO = "5490000777999@s.whatsapp.net"
ESPERADAS = {"mandar_mensaje", "mandar_audio", "responder", "leer_mensajes", "ultimos_mensajes", "listar_audios",
             "reproducir_audio", "reenviar", "llamar", "cortar_llamada", "marcar_leido", "buscar_mensaje",
             "borrar_mensaje", "terminar"}


def leer_env():
    env = {}
    with open(os.path.join(RAIZ, ".env"), encoding="utf-8-sig") as f:
        for linea in f:
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                k, v = linea.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def puerto_ocupado(p):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", p)) == 0


def esperar(url, segundos=60):
    fin = time.time() + segundos
    while time.time() < fin:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    return False


class Prueba:
    def __init__(self, db_url):
        self.db_url = db_url
        self.resultados = []
        self.http = httpx.Client(timeout=60)

    def sql(self, q, *params, uno=False):
        with psycopg.connect(self.db_url, row_factory=dict_row, autocommit=True) as c:
            cur = c.execute(q, params)
            if cur.description is None:
                return None
            return cur.fetchone() if uno else cur.fetchall()

    def post(self, ruta, datos):
        r = self.http.post(API + ruta, json=datos)
        try:
            return r.json()
        except ValueError:
            return {"ok": False, "error": f"HTTP {r.status_code}: {r.text[:300]}"}

    def ejecutar(self, herramienta, **argumentos):
        return self.post("/ejecutar", {"herramienta": herramienta, "argumentos": argumentos})

    def confirmar(self, r, si=True):
        assert r.get("necesita_confirmacion") and r.get("id"), f"esperaba confirmación: {r}"
        return self.post("/confirmar", {"id": r["id"], "si": si})

    def llm(self, *mensajes, rechazar_think=False):
        self.http.post(OLL + "/falso/ollama", json={"respuestas": list(mensajes), "rechazar_think": rechazar_think})

    def auditor(self, respuesta, fallar=False):
        self.http.post(AUD + "/falso/auditor", json={"respuesta": respuesta, "fallar": fallar})

    def recibidos(self, servicio=None, ruta=None):
        todos = self.http.get(WA + "/recibidos").json()
        return [x for x in todos if (servicio is None or x["servicio"] == servicio) and (ruta is None or x["ruta"] == ruta)]

    def vaciar(self):
        self.http.delete(WA + "/recibidos")

    def liberar_envios(self):
        """Corre para atrás los envíos de la prueba (para no esperar 20 s reales entre caso y caso)."""
        self.sql("UPDATE envios SET fecha = fecha - interval '2 hours' WHERE chat_jid LIKE '54900007%%' OR chat_jid LIKE '1203630000007%%'")

    def caso(self, nombre, f):
        try:
            detalle = f()
            self.resultados.append((nombre, True, detalle or ""))
            print(f"[OK ] {nombre}" + (f"  -> {detalle}" if detalle else ""), flush=True)
        except AssertionError as e:
            self.resultados.append((nombre, False, str(e)))
            print(f"[MAL] {nombre}\n      {e}", flush=True)
        except Exception as e:
            self.resultados.append((nombre, False, repr(e)))
            print(f"[MAL] {nombre}\n      {traceback.format_exc()}", flush=True)


def llamada(nombre, **args):
    return {"function": {"name": nombre, "arguments": args}}


def main():
    env = leer_env()
    puerto = env.get("PG_PUERTO", "5433")
    db_url = f"postgresql://linkgestion:{quote(env['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:{puerto}/linkgestion"
    for p in (P_API, P_WA, P_NAV, P_OLL, P_AUD):
        if puerto_ocupado(p):
            print(f"El puerto {p} ya está ocupado: cerrá lo que lo use y volvé a probar.")
            return 1

    hash_real = hashlib.sha256(open(HOTWORDS_REAL, "rb").read()).hexdigest()
    tmp = tempfile.mkdtemp(prefix="linkgestion_prueba_")
    hotwords = os.path.join(tmp, "hotwords.json")
    shutil.copy(HOTWORDS_REAL, hotwords)
    original = json.load(open(hotwords, encoding="utf-8"))
    media = os.path.join(tmp, "media")
    logs = os.path.join(tmp, "logs")
    os.makedirs(logs)

    # --- PostgreSQL ---
    pg_propio = False
    estado_pg = subprocess.run([os.path.join(PG_BIN, "pg_isready.exe"), "-h", "127.0.0.1", "-p", puerto, "-q"])
    corriendo = subprocess.run([os.path.join(PG_BIN, "pg_ctl.exe"), "status", "-D", PG_DATOS],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if estado_pg.returncode != 0 and (corriendo or puerto_ocupado(int(puerto))):
        print("PostgreSQL ya está arrancando (no es mío): espero, y no lo voy a detener.")
        for _ in range(60):
            if subprocess.run([os.path.join(PG_BIN, "pg_isready.exe"), "-h", "127.0.0.1", "-p", puerto, "-q"]).returncode == 0:
                break
            time.sleep(1)
    elif estado_pg.returncode != 0:
        print("Arranco PostgreSQL para la prueba...")
        r = subprocess.run([os.path.join(PG_BIN, "pg_ctl.exe"), "start", "-w", "-t", "60", "-D", PG_DATOS, "-l",
                            os.path.join(RAIZ, "logs", "postgres_pruebas.log"), "-o", f"-p {puerto}"],
                           creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode != 0:
            print("No arrancó PostgreSQL")
            return 1
        pg_propio = True

    py = os.path.join(RAIZ, "venv", "Scripts", "python.exe")
    hijos = []
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", DATABASE_URL=db_url, VOZ="0",
                   HISTORIAL_LENTO="0", PRECALENTAR="0", HOTWORDS_JSON=hotwords, DATOS_DIR=tmp, MEDIA_DIR=media,
                   WHATSAPP_URL=WA, NAVEGADOR_URL=NAV, OLLAMA_URL=OLL, AUDITOR_URL=AUD, API_TOKEN="",
                   ENVIO_MIN_SEGUNDOS="5", ENVIO_MAX_HORA="99", ENVIO_MAX_DIA="999",   # intentan aflojar: no deben poder
                   # Estas pruebas verifican el envío por el navegador y la sombra. En el piloto el envío va
                   # por whatsmeow (ENVIO=whatsmeow) y la sombra está apagada: ver probar_envio_whatsmeow.
                   ENVIO="navegador", SOMBRA="1")
    p = Prueba(db_url)
    try:
        hijos.append(subprocess.Popen([py, os.path.join(AQUI, "servicios_falsos.py"), "--media", media],
                                      stdout=open(os.path.join(logs, "falsos.log"), "w"), stderr=subprocess.STDOUT))
        hijos.append(subprocess.Popen([py, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(P_API)],
                                      cwd=os.path.join(RAIZ, "api"), env=entorno,
                                      stdout=open(os.path.join(logs, "api.log"), "w", encoding="utf-8"),
                                      stderr=subprocess.STDOUT))
        if not (esperar(WA + "/estado") and esperar(API + "/herramientas")):
            print("No levantaron la API o los falsos. Log de la API:")
            print(open(os.path.join(logs, "api.log"), encoding="utf-8", errors="replace").read()[-3000:])
            return 1
        id_acciones = p.sql("SELECT coalesce(max(id), 0) AS n FROM acciones", uno=True)["n"]

        # --- datos de prueba: mensajes y dos contactos manuales sin número ---
        ahora = datetime.now(timezone.utc)
        def msj(n, chat, rem, tipo, texto, minutos, de_mi=False, segundos=None, leido=False):
            p.sql("INSERT INTO mensajes (id, chat_jid, remitente_jid, de_mi, tipo, texto, fecha, leido, segundos) "
                  "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", f"PRUEBA-{CORRIDA}-{n}", chat, rem, de_mi, tipo, texto,
                  ahora - timedelta(minutes=minutos), leido, segundos)
        msj(1, ZOILO[1], ZOILO[1], "texto", "El camión llega a las tres", 50)
        msj(2, ZOILO[1], ZOILO[1], "audio", None, 40, segundos=15)
        msj(3, ZOILO[1], ZOILO[1], "audio", None, 30, segundos=42)
        msj(4, ZOILO[1], ZOILO[1], "texto", "¿Me confirmás el remito?", 20)
        msj(5, ZOILO[1], YO, "texto", "Ya te lo mando", 10, de_mi=True, leido=True)
        msj(6, MARTA[1], MARTA[1], "texto", "Hola, ¿cómo va?", 25)
        msj(7, ASADO[1], MARTA[1], "texto", "¿Quién trae el carbón?", 15)
        msj(8, "5490000777007@s.whatsapp.net", "5490000777007@s.whatsapp.net", "texto", "Besos", 60, leido=True)
        p.sql("INSERT INTO contactos (nombre, alias, es_grupo) VALUES ('PRUEBA Rogelio', '{Roge}', false), "
              "('PRUEBA Ernesto', '{}', false), ('PRUEBA Sinnumero Gimenez', '{}', false)")

        # ================= libreta + hotwords =================
        sinc = {}
        def libreta():
            sinc.update(p.post("/contactos/sincronizar", {}))
            assert sinc.get("contactos_whatsapp", 0) >= 49, sinc
            assert any("PRUEBA Rogelio" in f for f in sinc["fusionados"]), f"Rogelio no se fusionó: {sinc['fusionados']}"
            assert "PRUEBA Ernesto" in sinc["para_revisar"], "Ernesto (2 coincidencias) no tenía que fusionarse"
            k = p.sql("SELECT * FROM contactos WHERE jid = '5490000777006@s.whatsapp.net'", uno=True)
            assert "PRUEBA Rogelio" in k["alias"] and "Roge" in k["alias"], k["alias"]
            assert not p.sql("SELECT 1 FROM contactos WHERE nombre = 'PRUEBA Rogelio' AND jid IS NULL")
            md = open(os.path.join(tmp, "libreta_contactos.md"), encoding="utf-8").read()
            assert "PRUEBA Zoilo Quiroga" in md and "Zoilo Q" in md, "falta Zoilo en la libreta .md"
            js = json.load(open(os.path.join(tmp, "libreta_contactos.json"), encoding="utf-8"))
            assert any(x["nombre"] == "PRUEBA Grupo Asado" and x["es_grupo"] for x in js)
            return f"{sinc['contactos_whatsapp']} de WhatsApp, fusionados {sinc['fusionados']}"
        p.caso("libreta: upsert por jid, fusión de manuales con UNA coincidencia, .md y .json", libreta)

        def hotwords_ok():
            d = json.load(open(hotwords, encoding="utf-8"))
            for k, v in original.items():
                assert d.get(k) == v, f"cambió la clave manual {k!r}"
            cw, gw = d.get("contactos_whatsapp"), d.get("grupos_whatsapp")
            assert cw and cw[0] == "PRUEBA Zoilo Quiroga", f"el de más mensajes tenía que ir primero: {cw[:3]}"
            assert "PRUEBA Tía Marta" in cw, f"emoji sin limpiar: {[x for x in cw if 'Tía' in x]}"
            assert gw == ["PRUEBA Grupo Asado"], gw
            assert "_whatsapp" in d and "2026" in d["_whatsapp"] or str(datetime.now().year) in d["_whatsapp"]
            total = len(", ".join(w for k, v in d.items() if not k.startswith("_") for w in v))
            assert total <= 550, f"se pasó del límite: {total} caracteres"
            assert len(cw) < 48, "entraron todos: el límite no cortó"
            assert hashlib.sha256(open(HOTWORDS_REAL, "rb").read()).hexdigest() == hash_real, "¡tocó el hotwords.json REAL!"
            return f"{len(cw)} contactos + {len(gw)} grupo, {total} caracteres en total (límite 550)"
        p.caso("hotwords: claves separadas, respeta las manuales y el límite, limpia emojis, no toca el real", hotwords_ok)

        # ================= herramientas =================
        def lista():
            nombres = {h["function"]["name"] for h in p.http.get(API + "/herramientas").json()}
            assert nombres == ESPERADAS, f"sobran {nombres - ESPERADAS}, faltan {ESPERADAS - nombres}"
            return f"{len(nombres)} herramientas"
        p.caso("GET /herramientas: las 14", lista)

        for nombre in ("silenciar", "recordar", "inventada"):
            def desconocida(nombre=nombre):
                r = p.ejecutar(nombre, contacto=ZOILO[0])
                assert not r["ok"] and "herramienta desconocida" in r["error"], r
            p.caso(f"herramienta '{nombre}' -> error 'herramienta desconocida'", desconocida)

        def t_ultimos():
            r = p.ejecutar("ultimos_mensajes", contacto=ZOILO[0], cantidad="3")
            assert r["ok"], r
            d = r["decir"]
            assert "Los últimos 3 mensajes de PRUEBA Zoilo Quiroga" in d, d
            assert "PRUEBA Zoilo Quiroga, hoy a las" in d and "¿Me confirmás el remito?" in d, d
            assert "Vos, hoy a las" in d and "mandó un audio de 42 segundos" in d, d
            return d[:140] + "..."
        p.caso("ultimos_mensajes: devuelve el texto a decir ('Fulano, hoy a las HH:MM: ...')", t_ultimos)

        def t_leer():
            r = p.ejecutar("leer_mensajes")
            assert r["ok"] and r["resultado"]["cantidad"] >= 5, r
            assert "El camión llega a las tres" in r["decir"] and "en PRUEBA Grupo Asado" in r["decir"], r["decir"]
            r2 = p.ejecutar("leer_mensajes", contacto=ZOILO[0])
            assert "No hay mensajes nuevos" in r2["decir"], "después de leerlos, ya no son nuevos"
            return r["decir"][:120] + "..."
        p.caso("leer_mensajes: los nuevos, en voz, y quedan como escuchados", t_leer)

        def t_audios():
            r = p.ejecutar("listar_audios", contacto=ZOILO[0])
            assert r["ok"] and r["resultado"]["cantidad"] == 2, r
            assert "tengo 2 audios" in r["decir"] and "de 42 segundos" in r["decir"] and "de 15 segundos" in r["decir"], r["decir"]
            return r["decir"]
        p.caso("listar_audios: devuelve el texto a decir", t_audios)

        def t_reproducir():
            p.vaciar()
            r = p.ejecutar("reproducir_audio", contacto=ZOILO[0], cual="el anteúltimo")
            assert r["ok"], r
            assert p.recibidos("whatsapp", "/descargar")[0]["datos"]["id"] == f"PRUEBA-{CORRIDA}-2"
            time.sleep(0.5)
            dicho = p.http.get(API + "/voz/dicho").json()
            assert ["reproducir", r["resultado"]["reproduciendo"]] in dicho, dicho[-3:]
            assert any(x[0] == "decir" and "mandó un audio de 15 segundos" in x[1] for x in dicho), dicho[-3:]
            return "bajado con /descargar y reproducido (ffplay, en VOZ=0 solo se anota)"
        p.caso("reproducir_audio: baja el audio con el mensaje crudo y lo reproduce", t_reproducir)

        def t_buscar():
            r = p.ejecutar("buscar_mensaje", contacto=ZOILO[0], descripcion="lo del camión")
            assert r["ok"] and r["resultado"]["cantidad"] == 1 and "camión" in r["decir"], r
        p.caso("buscar_mensaje", t_buscar)

        def t_llamar():
            p.vaciar()
            r = p.ejecutar("llamar", contacto=ZOILO[0])
            assert r["ok"] and p.recibidos("navegador", "/llamar")[0]["datos"]["telefono"] == "5490000777001", r
            r = p.ejecutar("cortar_llamada")
            assert r["ok"] and p.recibidos("navegador", "/cortar"), r
            r = p.ejecutar("llamar", contacto=ASADO[0])
            assert not r["ok"] and "grupo" in r["error"], r
        p.caso("llamar y cortar_llamada (por el navegador); a un grupo no", t_llamar)

        def t_marcar():
            p.vaciar()
            r = p.ejecutar("marcar_leido", contacto=MARTA[0])
            assert r["ok"] and r["resultado"]["marcados"] == 1 and p.recibidos("whatsapp", "/marcar_leido"), r
        p.caso("marcar_leido", t_marcar)

        def t_terminar():
            r = p.ejecutar("terminar")
            assert r["ok"] and r["resultado"]["fin"], r
        p.caso("terminar", t_terminar)

        def t_mandar():
            p.vaciar()
            p.liberar_envios()
            r = p.ejecutar("mandar_mensaje", contacto=ZOILO[0], mensaje="Mañana paso a buscar el remito")
            assert r["ok"] and r["necesita_confirmacion"] and "¿Confirmás?" in r["decir"], r
            assert not p.recibidos("navegador", "/enviar"), "¡mandó sin confirmar!"
            c = p.confirmar(r)
            assert c["ok"], c
            e = p.recibidos("navegador", "/enviar")
            assert len(e) == 1 and e[0]["datos"]["texto"] == "Mañana paso a buscar el remito", e
            assert e[0]["datos"]["titulo"] == ZOILO[0] and e[0]["datos"]["busqueda"] == ZOILO[0], e[0]["datos"]
            return "confirmado y mandado por el navegador con el texto exacto"
        p.caso("mandar_mensaje: pide confirmación, manda por el NAVEGADOR el texto exacto", t_mandar)

        def t_veinte():
            r = p.ejecutar("mandar_mensaje", contacto=MARTA[0], mensaje="Otra cosa")
            assert not r["ok"] and "esperar" in r["error"] and "20 segundos" in r["error"], r
            return r["error"]
        p.caso("límite: 20 s entre envíos (aunque la config pida 5)", t_veinte)

        def t_cancelar():
            p.liberar_envios()
            p.vaciar()
            r = p.ejecutar("responder", contacto=MARTA[0], mensaje="Todo bien")
            c = p.confirmar(r, si=False)
            assert c["ok"] and c.get("cancelado") and not p.recibidos("navegador", "/enviar"), c
            r = p.ejecutar("responder", contacto=MARTA[0], mensaje="Todo bien por acá")
            assert r["necesita_confirmacion"], r
            c = p.confirmar(r)
            e = p.recibidos("navegador", "/enviar")
            assert c["ok"] and e and e[-1]["datos"]["texto"] == "Todo bien por acá", (c, e)
        p.caso("responder: 'no' cancela y no manda; 'sí' manda", t_cancelar)

        def t_audio():
            p.liberar_envios()
            p.vaciar()
            r = p.ejecutar("mandar_audio", contacto=ZOILO[0], mensaje="Ya salgo para la planta")
            c = p.confirmar(r)
            e = p.recibidos("whatsapp", "/enviar_archivo")
            assert c["ok"] and e and e[0]["datos"]["tipo"] == "audio" and e[0]["datos"]["jid"] == ZOILO[1], (c, e)
        p.caso("mandar_audio: confirmación y envío del audio (voz sintética)", t_audio)

        def t_reenviar():
            p.liberar_envios()
            p.vaciar()
            r = p.ejecutar("reenviar", contacto=MARTA[0], que="el audio")
            c = p.confirmar(r)
            e = p.recibidos("whatsapp", "/enviar_archivo")
            assert c["ok"] and e and e[0]["datos"]["reenviado"] and e[0]["datos"]["jid"] == MARTA[1], (c, e)
        p.caso("reenviar un audio (lo baja y lo manda como reenviado)", t_reenviar)

        def t_borrar():
            p.vaciar()
            r = p.ejecutar("borrar_mensaje", contacto=ZOILO[0], descripcion="el último")
            assert r["necesita_confirmacion"], r
            c = p.confirmar(r)
            b = p.recibidos("whatsapp", "/borrar")
            assert c["ok"] and b and b[0]["datos"]["id"] == f"PRUEBA-{CORRIDA}-5", (c, b)
        p.caso("borrar_mensaje: confirmación y borrado", t_borrar)

        # ================= contactos =================
        def t_desconocido():
            r = p.ejecutar("mandar_mensaje", contacto="Fulanito Inexistente", mensaje="hola")
            assert not r["ok"] and "no conozco" in r["error"], r
        p.caso("contacto desconocido -> error", t_desconocido)

        def t_ambiguo():
            r = p.ejecutar("ultimos_mensajes", contacto="Ernesto")
            assert not r["ok"] and "puede ser" in r["error"] and "PRUEBA Ernesto Ruiz" in r["error"], r
            return r["error"]
        p.caso("contacto ambiguo -> pregunta cuál", t_ambiguo)

        def t_sinjid():
            r = p.ejecutar("mandar_mensaje", contacto="PRUEBA Sinnumero Gimenez", mensaje="hola")
            assert not r["ok"] and "no tengo su número" in r["error"], r
        p.caso("contacto sin jid -> error", t_sinjid)

        def t_varios():
            r = p.ejecutar("mandar_mensaje", contacto=f"{ZOILO[0]} y {MARTA[0]}", mensaje="hola")
            assert not r["ok"] and "de a un contacto" in r["error"], r
            r = p.ejecutar("mandar_mensaje", contacto=[ZOILO[0], MARTA[0]], mensaje="hola")
            assert not r["ok"] and "de a un contacto" in r["error"], r
        p.caso("varios destinatarios en una acción -> error (anti-masivo)", t_varios)

        # ================= anti-envío-masivo =================
        def t_sinchat():
            p.liberar_envios()
            r = p.ejecutar("mandar_mensaje", contacto=SINCHAT[0], mensaje="hola")
            assert not r["ok"] and "conversación previa" in r["error"] and "a propósito" in r["error"], r
            return r["error"]
        p.caso("límite: chat sin conversación previa -> bloqueado", t_sinchat)

        def t_mismo_texto():
            texto = f"Promo especial {CORRIDA}"
            for c in (ZOILO, MARTA):
                p.liberar_envios()
                r = p.confirmar(p.ejecutar("mandar_mensaje", contacto=c[0], mensaje=texto))
                assert r["ok"], r
            p.liberar_envios()
            p.sql("UPDATE envios SET fecha = now() - interval '2 hours' WHERE texto_norm LIKE %s",
                  f"promo especial {CORRIDA}")
            r = p.ejecutar("mandar_mensaje", contacto=ASADO[0], mensaje=texto)
            assert not r["ok"] and "mismo texto" in r["error"], r
            return r["error"]
        p.caso("límite: el mismo texto a un 3er chat en 24 h -> bloqueado", t_mismo_texto)

        def t_por_hora():
            p.liberar_envios()
            for i in range(10):
                p.sql("INSERT INTO envios (herramienta, chat_jid, texto_norm, fecha) VALUES "
                      "('mandar_mensaje', %s, %s, now() - make_interval(mins => %s))", ZOILO[1], f"relleno {i}", 5 + i * 3)
            r = p.ejecutar("mandar_mensaje", contacto=MARTA[0], mensaje="uno más")
            assert not r["ok"] and "máximo (10)" in r["error"], r
            return r["error"]
        p.caso("límite: 10 por hora (aunque la config pida 99)", t_por_hora)

        def t_reconfirmar():
            p.liberar_envios()
            p.vaciar()
            r = p.ejecutar("mandar_mensaje", contacto=ZOILO[0], mensaje="Control al confirmar")
            p.sql("INSERT INTO envios (herramienta, chat_jid, texto_norm) VALUES ('mandar_mensaje', %s, 'otro')", MARTA[1])
            c = p.confirmar(r)
            assert not c["ok"] and "esperar" in c["error"] and not p.recibidos("navegador", "/enviar"), c
        p.caso("límite: se vuelve a controlar al confirmar", t_reconfirmar)

        def t_navegador_limites():
            os.environ["DATOS_DIR"] = tmp
            sys.path.insert(0, os.path.join(RAIZ, "navegador"))
            import servidor
            from fastapi import HTTPException
            servidor.controlar_limites("zoilo", "hola")
            servidor.anotar_envio("zoilo", "hola")
            try:
                servidor.controlar_limites("marta", "otra cosa")
                raise AssertionError("el navegador no frenó los 20 s")
            except HTTPException as e:
                assert e.status_code == 429
            reg = [{"t": time.time() - 3000 + i, "chat": c, "texto": "mismo"} for i, c in enumerate(("a", "b"))]
            json.dump(reg, open(servidor.REGISTRO, "w", encoding="utf-8"))
            try:
                servidor.controlar_limites("c", "mismo")
                raise AssertionError("el navegador no frenó el mismo texto a 3 chats")
            except HTTPException as e:
                assert "mismo texto" in e.detail
            assert servidor.MIN_SEGUNDOS >= 20 and servidor.MAX_HORA <= 10 and servidor.MAX_DIA <= 40
        p.caso("navegador: su propio control anti-masivo (20 s, mismo texto)", t_navegador_limites)

        # ================= /pedido: Claude (/resolver falso) decide; el LLM local, en sombra =================
        def claude(*llamadas_, veredicto="resuelto_por_claude", motivo="", id_=None):
            p.http.post(AUD + "/falso/resolver", json={"respuesta": {
                "veredicto": veredicto, "motivo": motivo, "id": id_, "ms": 5,
                "llamadas": [{"name": n, "arguments": a} for n, a in llamadas_]}})

        def t_fiel():
            p.liberar_envios()
            p.vaciar()
            dictado = f"Decile a {ZOILO[0]} que llego tarde, salgo de la planta a las siete y cuarenta y cinco."
            claude(("mandar_mensaje", {"contacto": ZOILO[0], "mensaje": "Llegaste tarde, salgo de la planta a las siete y cuarenta"}))
            r = p.post("/pedido", {"texto": dictado})
            assert r.get("necesita_confirmacion") and r["claude"]["veredicto"] == "resuelto_por_claude", r
            esperado = "Llego tarde, salgo de la planta a las siete y cuarenta y cinco"
            assert r["llamadas"][0]["argumentos"]["mensaje"] == esperado, r["llamadas"]
            assert esperado in r["decir"] and r["decir"].endswith("¿Confirmás?"), r["decir"]
            pedido = p.recibidos("auditor", "/resolver")[0]["datos"]
            assert pedido["dictado"] == dictado and len(pedido["herramientas"]) == 14 and pedido["contactos"], pedido
            assert not p.recibidos("auditor", "/auditar"), "el camino principal ya no usa /auditar"
            c = p.confirmar(r)
            e = p.recibidos("navegador", "/enviar")
            assert c["ok"] and e[0]["datos"]["texto"] == esperado, (c, e)
            return f"«{esperado}»"
        p.caso("/pedido: Claude decide, texto fiel al dictado, confirmación de voz, manda", t_fiel)

        def t_que_diga():
            p.liberar_envios()
            claude(("mandar_audio", {"contacto": MARTA[0], "mensaje": "Ya salgo a la planta"}))
            r = p.post("/pedido", {"texto": f"Mandale un audio a {MARTA[0]} que diga que ya salgo para la planta."})
            m = r["llamadas"][0]["argumentos"]["mensaje"]
            assert m == "Ya salgo para la planta", m
            p.confirmar(r, si=False)
            return m
        p.caso("/pedido: saca 'que diga que' del principio", t_que_diga)

        def t_dos_llamadas():
            p.liberar_envios()
            p.vaciar()
            claude(("ultimos_mensajes", {"contacto": MARTA[0], "cantidad": "1"}),
                   ("mandar_mensaje", {"contacto": MARTA[0], "mensaje": "dale, nos vemos"}))
            r = p.post("/pedido", {"texto": f"Leeme lo último de {MARTA[0]} y decile dale, nos vemos"})
            assert r["necesita_confirmacion"] and "Hola, ¿cómo va?" in r["decir"], r
            c = p.confirmar(r)
            assert c["ok"] and p.recibidos("navegador", "/enviar")[-1]["datos"]["texto"] == "Dale, nos vemos", c
        p.caso("/pedido: dos acciones en orden (leer y después mandar con confirmación)", t_dos_llamadas)

        def t_recordar():
            claude(("recordar", {"contacto": ZOILO[0], "mensaje": "x"}))
            r = p.post("/pedido", {"texto": "Recordame algo"})
            assert not r["ok"] and "herramienta desconocida" in r["resultados"][0]["error"], r
        p.caso("/pedido: si viene 'recordar' -> herramienta desconocida", t_recordar)

        def t_controles():
            p.liberar_envios()
            claude(("mandar_mensaje", {"contacto": SINCHAT[0], "mensaje": "hola"}))
            r = p.post("/pedido", {"texto": "Mandale hola al nuevo"})
            assert not r["ok"] and "conversación previa" in r["decir"], r
            claude(("mandar_mensaje", {"contacto": f"{ZOILO[0]} y {MARTA[0]}", "mensaje": "hola"}))
            r = p.post("/pedido", {"texto": "Mandale hola a los dos"})
            assert not r["ok"] and "de a un contacto" in r["decir"].lower(), r
        p.caso("/pedido: lo que decide Claude pasa por TODOS los controles (anti-masivo, contactos)", t_controles)

        def t_motivo():
            claude(veredicto="resuelto_por_claude", motivo="¿A quién se lo mando?")
            r = p.post("/pedido", {"texto": "Mandale que ya voy"})
            assert not r["ok"] and r["decir"] == "¿A quién se lo mando?", r
        p.caso("/pedido: sin llamadas y con motivo -> dice el motivo (la pregunta)", t_motivo)

        def t_no_entendido():
            p.vaciar()
            claude(veredicto="no_entendido", motivo="la transcripción no tiene sentido")
            r = p.post("/pedido", {"texto": "mandale ñam ñam a la tostadora azul"})
            assert r.get("no_entendido") and r["decir"] == "No entendí, repetilo por favor." and not r.get("id"), r
            assert not p.recibidos("navegador", "/enviar")
        p.caso("/pedido: 'no_entendido' -> no ejecuta nada y pide repetir", t_no_entendido)

        def t_sin_resolver():
            p.vaciar()
            claude(veredicto="sin_resolver", motivo="límite del plan alcanzado")
            r = p.post("/pedido", {"texto": f"Decile a {ZOILO[0]} que voy"})
            assert not r["ok"] and r["decir"] == "No puedo procesar ese pedido ahora, probá de nuevo en un rato.", r
            p.http.post(AUD + "/falso/resolver", json={"respuesta": None})          # caído (404)
            r = p.post("/pedido", {"texto": f"Decile a {ZOILO[0]} que voy"})
            assert not r["ok"] and r["decir"].startswith("No puedo procesar") and not p.recibidos("navegador", "/enviar"), r
        p.caso("/pedido: sin_resolver o Claude caído -> 'No puedo procesar ese pedido ahora' y no hace nada", t_sin_resolver)

        def t_confirmacion_claude():
            p.liberar_envios()
            p.vaciar()
            claude(("mandar_mensaje", {"contacto": ZOILO[0], "mensaje": "ya voy"}), id_=4242)
            r = p.post("/pedido", {"texto": f"Decile a {ZOILO[0]} que ya voy"})
            p.confirmar(r, si=False)
            time.sleep(0.8)
            c = p.recibidos("auditor", "/confirmacion")
            assert c and c[-1]["datos"] == {"id": 4242, "confirmado": False}, c
        p.caso("después de cada confirmación de voz se le manda POST /confirmacion {id, confirmado}", t_confirmacion_claude)

        def t_sombra():
            p.vaciar()
            dictado = f"Leeme lo último de {ZOILO[0]} ({CORRIDA}-a)"
            # local IGUAL a Claude (y el falso rechaza "think": se prueba el reintento sin think)
            p.llm({"role": "assistant", "content": "", "tool_calls": [llamada("ultimos_mensajes", contacto=ZOILO[0])]},
                  rechazar_think=True)
            claude(("ultimos_mensajes", {"contacto": ZOILO[0]}))
            r = p.post("/pedido", {"texto": dictado})
            assert r["ok"], r
            # local DISTINTO, con efecto: se guarda y NUNCA se ejecuta
            dictado2 = f"Leeme lo último de {MARTA[0]} ({CORRIDA}-b)"
            time.sleep(1.5)
            p.llm({"role": "assistant", "content": "", "tool_calls": [llamada("mandar_mensaje", contacto=MARTA[0], mensaje="hola")]})
            claude(("ultimos_mensajes", {"contacto": MARTA[0]}))
            r = p.post("/pedido", {"texto": dictado2})
            assert r["ok"] and not r.get("necesita_confirmacion"), r
            time.sleep(2)
            filas = {f["dictado"]: f for f in p.sql("SELECT * FROM sombra_llm WHERE dictado LIKE %s", f"%({CORRIDA}-%")}
            assert filas.get(dictado) and filas[dictado]["coincide"] is True, filas
            assert filas.get(dictado2) and filas[dictado2]["coincide"] is False, filas
            assert filas[dictado2]["propuesta_local"][0]["herramienta"] == "mandar_mensaje"
            assert not p.recibidos("navegador", "/enviar"), "¡se ejecutó la propuesta local!"
            body = p.recibidos("ollama", "/api/chat")[-1]["datos"]
            assert "Recordale a X que" in body["messages"][0]["content"] and body["options"]["temperature"] == 0
            assert body["model"] == "gemma4:e4b" and len(body["tools"]) == 14
            assert len(p.recibidos("ollama", "/api/chat")) == 3, "no reintentó sin think"
            return "coincide=True / coincide=False guardados; la local no se ejecutó"
        p.caso("MODO SOMBRA: el LLM local propone, se guarda en sombra_llm (coincide) y nunca se ejecuta", t_sombra)

        # ================= lo que usan las rutinas (voz\rutinas.py) =================
        def t_resolver():
            r = p.http.get(API + "/contactos/resolver", params={"nombre": ZOILO[0]}).json()
            assert r["contacto"]["jid"] == ZOILO[1] and r["contacto"]["es_grupo"] is False, r
            r = p.http.get(API + "/contactos/resolver", params={"nombre": "Ernesto"}).json()
            assert len(r["ambiguos"]) == 3, r
            r = p.http.get(API + "/contactos/resolver", params={"nombre": "Nadie Nunca"}).json()
            assert r["no_encontrado"] == "Nadie Nunca", r
        p.caso("GET /contactos/resolver: contacto / ambiguos / no_encontrado", t_resolver)

        def t_confirmado():
            p.liberar_envios()
            p.vaciar()
            r = p.post("/ejecutar", {"herramienta": "mandar_mensaje", "confirmado": True,
                                     "argumentos": {"contacto": ZOILO[0], "mensaje": "Llego tarde"}})
            e = p.recibidos("navegador", "/enviar")
            assert r["ok"] and e and e[0]["datos"]["texto"] == "Llego tarde", r
            r = p.post("/ejecutar", {"herramienta": "mandar_mensaje", "confirmado": True,
                                     "argumentos": {"contacto": MARTA[0], "mensaje": "otra"}})
            assert not r["ok"] and "esperar" in r["error"], "confirmado=true no se saltea los límites"
            p.liberar_envios()
            p.vaciar()
            r = p.post("/ejecutar", {"herramienta": "mandar_mensaje", "confirmado": True,      # por jid (rutinas)
                                     "argumentos": {"contacto": "Ernesto", "jid": MARTA[1], "mensaje": "Por jid"}})
            e = p.recibidos("navegador", "/enviar")
            assert r["ok"] and e[0]["datos"]["titulo"] == MARTA[0], (r, e)
            r = p.post("/ejecutar", {"herramienta": "llamar", "argumentos": {"contacto": "x", "jid": "5490000000000@s.whatsapp.net"}})
            assert not r["ok"] and "no conozco" in r["error"], "un jid que no está en la libreta no sirve"
        p.caso("/ejecutar confirmado=true (rutina ya confirmó): manda directo, con los límites", t_confirmado)

        def t_audio_grabado():
            p.liberar_envios()
            p.vaciar()
            os.makedirs(media, exist_ok=True)
            ruta = os.path.join(media, "audio_prueba.wav")
            open(ruta, "wb").write(b"RIFF-falso")
            r = p.post("/ejecutar", {"herramienta": "mandar_audio", "confirmado": True,
                                     "argumentos": {"contacto": MARTA[0], "archivo": ruta}})
            e = p.recibidos("whatsapp", "/enviar_archivo")
            assert r["ok"] and e and e[0]["datos"]["archivo"] == ruta and e[0]["datos"]["tipo"] == "audio", r
            p.liberar_envios()
            r = p.post("/ejecutar", {"herramienta": "mandar_audio", "confirmado": True,
                                     "argumentos": {"contacto": MARTA[0], "archivo": HOTWORDS_REAL}})
            assert not r["ok"] and "carpeta media" in r["error"], r
        p.caso("mandar_audio con la grabación del usuario (solo de agente\\media)", t_audio_grabado)

        def t_vincular():
            e = p.http.get(API + "/vincular/estado").json()
            assert e == {"whatsapp": True, "web": True, "listo": True}, e
            h = p.http.get(API + "/vincular")
            assert h.status_code == 200 and "/whatsapp/qr" in h.text and "/navegador/qr" in h.text and "podés cerrar" in h.text
        p.caso("/vincular: página con los dos QR y estado", t_vincular)

        def t_arranque():
            r = p.post("/arranque", {})
            assert "sin_leer" in r and r["decir"].startswith(("Tenés", "No tenés")), r
            return r["decir"]
        p.caso("/arranque: libreta + resumen de no leídos", t_arranque)

    finally:
        # --- limpieza ---
        try:
            jids = [c["jid"] for c in p.sql("SELECT jid FROM contactos WHERE nombre LIKE 'PRUEBA %%' AND jid IS NOT NULL")]
            jids += [ZOILO[1], MARTA[1], ASADO[1]]
            p.sql("DELETE FROM mensajes WHERE id LIKE %s OR chat_jid = ANY(%s)", f"PRUEBA-{CORRIDA}-%", jids)
            p.sql("DELETE FROM envios WHERE chat_jid = ANY(%s)", jids)
            p.sql("DELETE FROM chats WHERE jid = ANY(%s)", jids)
            p.sql("DELETE FROM contactos WHERE nombre LIKE 'PRUEBA %%' OR 'PRUEBA Rogelio' = ANY(alias) OR jid = ANY(%s)", jids)
            if "id_acciones" in locals():
                p.sql("DELETE FROM acciones WHERE id > %s", id_acciones)
            p.sql("DELETE FROM sombra_llm WHERE dictado LIKE %s OR dictado LIKE '%%PRUEBA %%'", f"%({CORRIDA}-%")
            quedan = p.sql("SELECT count(*) AS n FROM contactos WHERE nombre LIKE 'PRUEBA%%'", uno=True)["n"]
            print(f"\nLimpieza hecha (contactos PRUEBA que quedan: {quedan}).")
        except Exception as e:
            print("Ojo, la limpieza falló:", e)
        for h in hijos:
            h.kill()                                       # son nuestros: los lanzó esta prueba
            h.wait()
        if pg_propio:
            subprocess.run([os.path.join(PG_BIN, "pg_ctl.exe"), "stop", "-D", PG_DATOS, "-m", "fast", "-w"],
                           creationflags=0x08000000, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(tmp, ignore_errors=True)

    bien = sum(ok for _, ok, _ in p.resultados)
    print(f"\nRESULTADO: {bien}/{len(p.resultados)} casos bien")
    return 0 if bien == len(p.resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
