r"""
api/revisar_sombra.py - ¿qué tan seguido el LLM local (gemma4:e4b, en modo sombra) propone lo mismo
que Claude? Muestra el % de coincidencia y los casos distintos (tabla sombra_llm).

Uso:  agente\venv\Scripts\python.exe agente\api\revisar_sombra.py [--dias 7] [--todos]
"""
import argparse
import json
import os
import sys
from urllib.parse import quote

import psycopg
from psycopg.rows import dict_row

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
AGENTE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def url_base():
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    env = {}
    for l in open(os.path.join(AGENTE, ".env"), encoding="utf-8-sig"):
        if "=" in l and not l.strip().startswith("#"):
            k, v = l.strip().split("=", 1)
            env[k.strip()] = v.strip()
    return (f"postgresql://linkgestion:{quote(env['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:"
            f"{env.get('PG_PUERTO', '5433')}/linkgestion")


def corto(llamadas):
    return "; ".join(f"{l['herramienta']}({', '.join(f'{k}={v!r}' for k, v in (l.get('argumentos') or {}).items())})"
                     for l in (llamadas or [])) or "(nada)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=7)
    ap.add_argument("--todos", action="store_true", help="mostrar también los que coinciden")
    a = ap.parse_args()
    with psycopg.connect(url_base(), row_factory=dict_row) as c:
        filas = c.execute("SELECT * FROM sombra_llm WHERE fecha > now() - make_interval(days => %s) ORDER BY id",
                          (a.dias,)).fetchall()
    if not filas:
        print(f"No hay registros de sombra en los últimos {a.dias} días.")
        return 0
    iguales = sum(bool(f["coincide"]) for f in filas)
    ms = [f["ms_local"] for f in filas if f["ms_local"] is not None]
    print(f"Últimos {a.dias} días: {len(filas)} pedidos, el LLM local coincidió con Claude en {iguales} "
          f"({100 * iguales / len(filas):.0f}%). Tiempo local medio: {sum(ms) / max(len(ms), 1) / 1000:.1f} s\n")
    for f in filas:
        if f["coincide"] and not a.todos:
            continue
        print(f"[{'IGUAL' if f['coincide'] else 'DISTINTO'}] {f['fecha']:%d/%m %H:%M}  «{f['dictado']}»")
        print(f"    Claude ({f['veredicto_claude']}): {corto(f['llamadas_claude'])}")
        print(f"    local:  {corto(f['propuesta_local'])}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
