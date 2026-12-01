r"""
servicio.py - el auditor como servicio HTTP (FastAPI) en 127.0.0.1:8100 (AUDITOR_PUERTO).

  GET  /estado        -> {"estado": "probando" | "listo" | "no disponible: motivo", ...}
  POST /auditar       {dictado, propuesta: [{name, arguments}], herramientas?}
                      -> {veredicto: ok|corregir|bloquear|sin_auditar, llamadas, motivo, ms, modelo, id}
  POST /resolver      {dictado, herramientas?, contactos?: [nombres]}   (tool calling de RESPALDO)
                      -> {veredicto: resuelto_por_claude|sin_resolver, llamadas, motivo, ms, modelo, id}
                      Si llamadas = [], motivo trae la pregunta para el usuario (o por qué no se hace).
  POST /confirmacion  {id, confirmado} -> marca si el usuario confirmó la acción

Una llamada a Claude por vez (cola): si llegan dos juntas, la segunda espera; nunca corren dos claude
en paralelo. Al arrancar hace una auditoría cortita de prueba (pre-calienta y deja /estado en "listo").
Correr:  agente\venv\Scripts\python.exe agente\auditor\servicio.py
"""
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional, Union

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import auditor  # noqa: E402
import registro  # noqa: E402

PUERTO = int(os.environ.get("AUDITOR_PUERTO", "8100"))
FALLAS_DE_CUENTA = ("sesión de Claude Code", "límite del plan", "no encuentro claude.exe")

_cola = threading.Lock()          # una llamada a claude por vez
_estado = {"estado": "probando", "detalle": "", "base": "?", "desde": time.strftime("%Y-%m-%d %H:%M:%S"),
           "auditorias": 0, "resoluciones": 0, "ms_ultima": None}


class Pedido(BaseModel):
    dictado: str
    propuesta: list[dict[str, Any]] = []
    herramientas: Optional[list[Any]] = None


class PedidoResolver(BaseModel):
    dictado: str
    herramientas: Optional[list[Any]] = None
    contactos: Optional[list[str]] = None


class Confirmacion(BaseModel):
    id: Union[int, str]
    confirmado: bool


def _prueba_inicial():
    """Una auditoría cortita al arrancar, para saber si claude anda (sesión iniciada, plan con cupo)."""
    _estado["base"] = registro.preparar()
    if not Path(auditor.CLAUDE).exists():
        _estado["estado"] = f"no disponible: no encuentro claude.exe en {auditor.CLAUDE}"
        return
    if os.environ.get("AUDITOR_PRUEBA_INICIAL", "1") == "0":     # para pruebas: no gasta una llamada
        _estado["estado"] = "listo"
        _estado["detalle"] = "sin prueba inicial (AUDITOR_PRUEBA_INICIAL=0)"
        return
    with _cola:
        r = auditor.auditar("Llamá a Cacho.", [{"name": "llamar", "arguments": {"contacto": "Cacho"}}])
    _estado["ms_ultima"] = r["ms"]
    if r["veredicto"] == "sin_auditar":
        _estado["estado"] = f"no disponible: {r['motivo']}"
    else:
        _estado["estado"] = "listo"
        _estado["detalle"] = f"prueba inicial: {r['veredicto']} en {r['ms']} ms"


def _seguir_estado(r, fallo):
    """El estado sigue a la realidad: si se cortó la sesión o se acabó el cupo, lo decimos; si volvió, también."""
    _estado["ms_ultima"] = r["ms"]
    if r["veredicto"] == fallo and any(s in r["motivo"] for s in FALLAS_DE_CUENTA):
        _estado["estado"] = f"no disponible: {r['motivo']}"
    elif r["veredicto"] != fallo:
        _estado["estado"] = "listo"


@asynccontextmanager
async def _vida(app):
    threading.Thread(target=_prueba_inicial, daemon=True).start()
    yield


app = FastAPI(title="Auditor de tool calling - linkgestion", lifespan=_vida)


@app.get("/estado")
def estado():
    return {**_estado, "modelo": auditor.MODELO, "esfuerzo": auditor.ESFUERZO, "claude": auditor.CLAUDE,
            "timeout_s": auditor.TIMEOUT_S, "ocupado": _cola.locked()}


@app.post("/auditar")
def auditar(p: Pedido):
    propuesta = [x for x in (auditor._normalizar_llamada(ll) for ll in p.propuesta) if x]
    with _cola:
        r = auditor.auditar(p.dictado, propuesta, p.herramientas)
    _estado["auditorias"] += 1
    _seguir_estado(r, "sin_auditar")
    r["id"] = registro.guardar(p.dictado, propuesta, r)
    return r


@app.post("/resolver")
def resolver(p: PedidoResolver):
    with _cola:
        r = auditor.resolver(p.dictado, p.herramientas, p.contactos)
    _estado["resoluciones"] += 1
    _seguir_estado(r, "sin_resolver")
    r["id"] = registro.guardar(p.dictado, [], r)      # propuesta = [] (el LLM local no dio nada usable)
    return r


@app.post("/confirmacion")
def confirmacion(c: Confirmacion):
    if not registro.confirmar(c.id, c.confirmado):
        raise HTTPException(404, f"no encontré la auditoría {c.id}")
    return {"ok": True, "id": c.id, "confirmado": c.confirmado}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PUERTO, log_level="warning")
