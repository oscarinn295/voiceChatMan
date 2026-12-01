"""
registro.py - guarda cada auditoría en PostgreSQL (tabla `auditorias`) o, si la base no está, en
agente\\logs\\auditorias.jsonl. Sirve para revisar después los errores del LLM local y del auditor.
"""
import json
import os
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

AGENTE = Path(__file__).resolve().parent.parent
JSONL = AGENTE / "logs" / "auditorias.jsonl"
_candado = threading.Lock()

CREAR = """
CREATE TABLE IF NOT EXISTS auditorias (
    id                     BIGSERIAL PRIMARY KEY,
    fecha                  TIMESTAMPTZ NOT NULL DEFAULT now(),
    dictado                TEXT NOT NULL,
    propuesta              JSONB NOT NULL,
    veredicto              TEXT NOT NULL,
    llamadas               JSONB NOT NULL,
    motivo                 TEXT,
    ms                     INTEGER,
    modelo                 TEXT,
    confirmado_por_usuario BOOLEAN NULL
);
CREATE INDEX IF NOT EXISTS auditorias_veredicto_idx ON auditorias (veredicto, fecha DESC);
"""


def _leer_env():
    datos = {}
    ruta = AGENTE / ".env"
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8", errors="replace").splitlines():
            linea = linea.strip()
            if linea and not linea.startswith("#") and "=" in linea:
                k, v = linea.split("=", 1)
                datos[k.strip()] = v.strip().strip('"').strip("'")
    return datos


def url_base():
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    env = _leer_env()
    if env.get("DATABASE_URL") and "PW" not in env["DATABASE_URL"]:
        return env["DATABASE_URL"]
    pw = env.get("POSTGRES_PASSWORD", "")
    puerto = env.get("PG_PUERTO", "5433")
    return f"postgresql://linkgestion:{pw}@127.0.0.1:{puerto}/linkgestion"


def _conectar():
    """Un reintento corto por si la base se está reiniciando; si no, el llamador cae al .jsonl."""
    import psycopg
    try:
        return psycopg.connect(url_base(), connect_timeout=3, autocommit=True)
    except psycopg.OperationalError:
        time.sleep(0.5)
        return psycopg.connect(url_base(), connect_timeout=3, autocommit=True)


def preparar():
    """Crea la tabla si no existe. Devuelve 'postgres' o 'jsonl (motivo)'."""
    try:
        with _conectar() as c:
            c.execute(CREAR)
        return "postgres"
    except Exception as e:
        return f"jsonl ({type(e).__name__}: {str(e).splitlines()[0][:120] if str(e) else ''})"


def _al_jsonl(fila):
    JSONL.parent.mkdir(parents=True, exist_ok=True)
    with _candado, open(JSONL, "a", encoding="utf-8") as f:
        f.write(json.dumps(fila, ensure_ascii=False) + "\n")


def guardar(dictado, propuesta, resultado):
    """Guarda una auditoría. Devuelve el id (número si fue a la base, 'j-...' si fue al .jsonl)."""
    try:
        with _conectar() as c:
            fila = c.execute(
                "INSERT INTO auditorias (dictado, propuesta, veredicto, llamadas, motivo, ms, modelo) "
                "VALUES (%s, %s::jsonb, %s, %s::jsonb, %s, %s, %s) RETURNING id",
                (dictado, json.dumps(propuesta, ensure_ascii=False), resultado["veredicto"],
                 json.dumps(resultado["llamadas"], ensure_ascii=False), resultado.get("motivo"),
                 resultado.get("ms"), resultado.get("modelo"))).fetchone()
            return fila[0]
    except Exception as e:
        ident = "j-" + uuid.uuid4().hex[:12]
        resultado = {**resultado, "error_base": f"{type(e).__name__}: {str(e)[:200]}"}
        _al_jsonl({"tipo": "auditoria", "id": ident, "fecha": datetime.now().isoformat(timespec="seconds"),
                   "dictado": dictado, "propuesta": propuesta, "veredicto": resultado["veredicto"],
                   "llamadas": resultado["llamadas"], "motivo": resultado.get("motivo"),
                   "ms": resultado.get("ms"), "modelo": resultado.get("modelo"), "confirmado_por_usuario": None,
                   "error_base": resultado["error_base"]})
        return ident


def confirmar(ident, confirmado):
    """Marca si el usuario confirmó (de voz) la acción auditada. Devuelve True si encontró el registro."""
    if isinstance(ident, str) and ident.startswith("j-"):
        _al_jsonl({"tipo": "confirmacion", "id": ident, "confirmado": bool(confirmado),
                   "fecha": datetime.now().isoformat(timespec="seconds")})
        return True
    try:
        with _conectar() as c:
            cur = c.execute("UPDATE auditorias SET confirmado_por_usuario = %s WHERE id = %s",
                            (bool(confirmado), int(ident)))
            return cur.rowcount > 0
    except Exception:
        _al_jsonl({"tipo": "confirmacion", "id": ident, "confirmado": bool(confirmado),
                   "fecha": datetime.now().isoformat(timespec="seconds")})
        return True


def leer_todas(veredictos=None):
    """Lee las auditorías (de la base y del .jsonl), las más nuevas primero."""
    filas = []
    try:
        with _conectar() as c:
            cur = c.execute("SELECT id, fecha, dictado, propuesta, veredicto, llamadas, motivo, ms, modelo, "
                            "confirmado_por_usuario FROM auditorias ORDER BY fecha DESC")
            cols = [d.name for d in cur.description]
            for r in cur.fetchall():
                d = dict(zip(cols, r))
                d["fecha"] = d["fecha"].isoformat(timespec="seconds")
                filas.append(d)
    except Exception:
        pass
    if JSONL.exists():
        confirmaciones, propias = {}, []
        for linea in JSONL.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                d = json.loads(linea)
            except Exception:
                continue
            if d.get("tipo") == "confirmacion":
                confirmaciones[str(d["id"])] = d["confirmado"]
            elif d.get("tipo") == "auditoria":
                propias.append(d)
        for d in propias:
            d["confirmado_por_usuario"] = confirmaciones.get(d["id"], d.get("confirmado_por_usuario"))
            d.pop("tipo", None)
            filas.append(d)
        filas.sort(key=lambda d: d["fecha"], reverse=True)
    if veredictos:
        filas = [f for f in filas if f["veredicto"] in veredictos]
    return filas
