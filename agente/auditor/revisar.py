r"""
revisar.py - muestra los casos en que el auditor corrigió o bloqueó al LLM local, para estudiarlos
(dictado, propuesta del LLM local, corrección, motivo) y los exporta a un .jsonl.

  python revisar.py                    -> corregir + bloquear (y sin_auditar con --todos)
  python revisar.py --todos --salida C:\ruta\casos.jsonl
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")
import registro  # noqa: E402


def llamadas_txt(llamadas):
    if not llamadas:
        return "(nada)"
    return "; ".join(f"{x['name']}({json.dumps(x.get('arguments', {}), ensure_ascii=False)})" for x in llamadas)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--todos", action="store_true", help="incluir también sin_auditar")
    ap.add_argument("--salida", default=str(registro.AGENTE / "logs" / "auditorias_revisar.jsonl"))
    a = ap.parse_args()
    # resuelto_por_claude = el LLM local falló y resolvió Claude (también sirve para estudiar)
    veredictos = {"corregir", "bloquear", "resuelto_por_claude", "no_entendido"} | ({"sin_auditar", "sin_resolver"} if a.todos else set())
    filas = registro.leer_todas(veredictos)
    conf = {True: "sí", False: "NO", None: "?"}
    for f in filas:
        print(f"#{f['id']}  {f['fecha']}  {f['veredicto'].upper()}  ({f.get('modelo')}, {f.get('ms')} ms,"
              f" confirmó: {conf.get(f.get('confirmado_por_usuario'), '?')})")
        print(f"   dictado:    {f['dictado']}")
        print(f"   LLM local:  {llamadas_txt(f['propuesta'])}")
        print(f"   auditor:    {llamadas_txt(f['llamadas'])}")
        print(f"   motivo:     {f.get('motivo')}\n")
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    with open(a.salida, "w", encoding="utf-8") as s:
        for f in filas:
            s.write(json.dumps(f, ensure_ascii=False, default=str) + "\n")
    print(f"{len(filas)} casos. Exportados a {a.salida}")
