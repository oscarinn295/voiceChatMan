"""
Prueba las rutinas centrales (agente/voz/rutinas.py) contra variantes.json.

La referencia es agente/voz/CONTRATO_RUTINAS.md. Cada diálogo se corre con un resolver de prueba
(los "contactos" del JSON) y se compara turno a turno:
- dice_contiene: fragmentos que tienen que aparecer en lo que dice el agente en ese turno
  (normalizado: minúsculas, sin tildes ni puntuación, números en palabras).
- ejecuta: la herramienta y los argumentos del Ejecutar del turno. El mensaje se compara EXACTO salvo
  la mayúscula inicial y la puntuación final; el contacto puede venir como nombre, jid o Contacto.
  Un Ejecutar en un turno que no lo espera es un error.
- accion: la última acción del turno (o una lista de alternativas).
- devuelve_none: empezar() tiene que devolver None (no es rutina central).
- no_ejecuta (en el diálogo): no se ejecuta nada en todo el diálogo.

Si un turno termina en Ejecutar y el turno siguiente no es un evento RESULTADO, se manda solo
RESULTADO ok=true y lo que devuelve se junta con ese turno.

Uso:
    agente\\venv\\Scripts\\python.exe agente\\pruebas\\rutinas\\probar_rutinas.py [--solo ID[,ID...]] [-v]
Sale con código 1 si algo falla.
"""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import traceback
import unicodedata
from collections import defaultdict
from pathlib import Path

AQUI = Path(__file__).resolve().parent
VOZ = AQUI.parent.parent / "voz"
sys.path.insert(0, str(VOZ))

# ---------------------------------------------------------------- normalización

UNIDADES = ["cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez",
            "once", "doce", "trece", "catorce", "quince", "dieciseis", "diecisiete", "dieciocho",
            "diecinueve", "veinte", "veintiuno", "veintidos", "veintitres", "veinticuatro", "veinticinco",
            "veintiseis", "veintisiete", "veintiocho", "veintinueve"]
DECENAS = ["", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa"]
CENTENAS = ["", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos", "seiscientos",
            "setecientos", "ochocientos", "novecientos"]


def numero_a_palabras(n):
    if n < 30:
        return UNIDADES[n]
    if n < 100:
        d, u = divmod(n, 10)
        return DECENAS[d] + (" y " + UNIDADES[u] if u else "")
    if n < 1000:
        if n == 100:
            return "cien"
        c, r = divmod(n, 100)
        return CENTENAS[c] + (" " + numero_a_palabras(r) if r else "")
    return str(n)


def normalizar(texto):
    """Minúsculas, sin tildes ni puntuación, números en palabras (como el contrato / wer.py)."""
    texto = str(texto).lower()
    texto = re.sub(r"\d+", lambda m: " " + numero_a_palabras(int(m.group())) + " ", texto)
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    texto = re.sub(r"[^\w]+", " ", texto)
    return " ".join(texto.split())


def normalizar_mensaje(texto):
    """Para comparar el mensaje: exacto salvo la mayúscula inicial y la puntuación final."""
    t = str(texto).strip()
    t = re.sub(r"[\s.,;:!?¡¿…]+$", "", t)
    return t[:1].lower() + t[1:]


MULETILLAS = {"eh", "ehh", "em", "emm", "este", "mmm", "mm"}
PREFIJOS = {"a", "al", "el", "la", "los", "las", "de", "del", "grupo", "chat", "contacto"}

# ---------------------------------------------------------------- resolver de prueba


def crear_resolver(mod, contactos):
    objetos = []
    for c in contactos:
        obj = mod.Contacto(c["nombre"], c["jid"], c["es_grupo"])
        claves = [normalizar(c["nombre"])] + [normalizar(a) for a in c.get("alias", [])]
        objetos.append((obj, claves))
    llamadas = []

    def resolver(nombre):
        llamadas.append(nombre)
        palabras = normalizar(nombre).split()
        while palabras and (palabras[0] in MULETILLAS or palabras[0] in PREFIJOS):
            palabras.pop(0)
        q = " ".join(palabras)
        if not q:
            return mod.NoEncontrado(nombre)
        for obj, claves in objetos:
            if q in claves:
                return obj
        set_q = set(palabras)
        cand = [obj for obj, claves in objetos if any(set_q <= set(k.split()) for k in claves)]
        if len(cand) == 1:
            return cand[0]
        if len(cand) > 1:
            return mod.Ambiguo(cand)
        return mod.NoEncontrado(str(nombre).strip())

    resolver.llamadas = llamadas
    return resolver


# ---------------------------------------------------------------- helpers de acciones


def tipo(a):
    return type(a).__name__


def describir(acciones):
    partes = []
    for a in acciones:
        t = tipo(a)
        if t == "Decir":
            partes.append(f'Decir("{getattr(a, "texto", "?")}")')
        elif t == "Ejecutar":
            partes.append(f"Ejecutar({getattr(a, 'herramienta', '?')}, {getattr(a, 'argumentos', '?')!r})")
        else:
            partes.append(f"{t}()")
    return "[" + ", ".join(partes) + "]"


def contacto_coincide(valor, nombre_esperado, contactos):
    esperado = next((c for c in contactos if c["nombre"] == nombre_esperado), None)
    validos = {normalizar(nombre_esperado)}
    if esperado:
        validos.add(normalizar(esperado["jid"]))
    if hasattr(valor, "nombre") or hasattr(valor, "jid"):
        return normalizar(getattr(valor, "nombre", "")) in validos or normalizar(getattr(valor, "jid", "")) in validos
    if isinstance(valor, dict):
        return normalizar(valor.get("nombre", "")) in validos or normalizar(valor.get("jid", "")) in validos
    return normalizar(valor) in validos


def comparar_ejecutar(ej, esperado, contactos, tmp):
    errores = []
    if getattr(ej, "herramienta", None) != esperado["herramienta"]:
        errores.append(f"herramienta: esperado {esperado['herramienta']!r}, obtenido {getattr(ej, 'herramienta', None)!r}")
        return errores
    args = getattr(ej, "argumentos", None) or {}
    if not isinstance(args, dict):
        return [f"argumentos no es un dict: {args!r}"]
    for clave, valor in esperado["argumentos"].items():
        if clave not in args:
            errores.append(f"falta el argumento {clave!r} (obtenido {args!r})")
            continue
        obt = args[clave]
        if clave == "contacto":
            ok = contacto_coincide(obt, valor, contactos)
        elif clave == "mensaje":
            ok = normalizar_mensaje(obt) == normalizar_mensaje(valor)
        elif clave == "archivo":
            ok = os.path.normcase(os.path.normpath(str(obt))) == os.path.normcase(os.path.normpath(valor.replace("{tmp}", tmp)))
            valor = valor.replace("{tmp}", tmp)
        else:
            ok = obt == valor
        if not ok:
            errores.append(f"argumento {clave}: esperado {valor!r}, obtenido {obt!r}")
    return errores


# ---------------------------------------------------------------- correr un diálogo


def construir_entrada(mod, turno, tmp):
    if "usuario" in turno:
        return turno["usuario"]
    ev = turno["evento"]
    if ev == "ESPACIO":
        return mod.Evento("ESPACIO")
    if ev == "GRABACION_LISTA":
        ruta = turno["ruta"].replace("{tmp}", tmp)
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        Path(ruta).write_bytes(b"OggS-prueba")
        return mod.Evento("GRABACION_LISTA", ruta=ruta, segundos=turno["segundos"])
    if ev == "RESULTADO":
        return mod.Evento("RESULTADO", ok=turno["ok"], error=turno.get("error"))
    raise ValueError(f"evento desconocido: {ev}")


def etiqueta(turno):
    if "usuario" in turno:
        return f'"{turno["usuario"]}"'
    if turno["evento"] == "GRABACION_LISTA":
        return f"GRABACION_LISTA({turno['segundos']} s)"
    if turno["evento"] == "RESULTADO":
        return f"RESULTADO(ok={turno['ok']})"
    return turno["evento"]


def correr_dialogo(mod, dialogo, contactos, verbose=False):
    errores = []
    traza = []
    tmp = tempfile.mkdtemp(prefix="rutinas_")
    try:
        resolver = crear_resolver(mod, contactos)
        conv = mod.Conversacion(resolver)
        turnos = dialogo["turnos"]
        terminado = False
        total_ejecutar = 0
        for i, turno in enumerate(turnos):
            n = i + 1
            if terminado:
                errores.append(f"turno {n} {etiqueta(turno)}: la rutina ya terminó (Fin) y quedan turnos")
                break
            entrada = construir_entrada(mod, turno, tmp)
            if i == 0:
                acciones = conv.empezar(entrada)
                if turno.get("devuelve_none"):
                    if acciones is not None:
                        errores.append(f"turno 1 {etiqueta(turno)}: esperado None (no es rutina), obtenido {describir(acciones)}")
                    traza.append(f"  1 {etiqueta(turno)} -> {acciones if acciones is None else describir(acciones)}")
                    continue
                if acciones is None:
                    errores.append(f"turno 1 {etiqueta(turno)}: empezar() devolvió None (no reconoció la rutina)")
                    break
            else:
                acciones = conv.paso(entrada)
                if acciones is None:
                    errores.append(f"turno {n} {etiqueta(turno)}: paso() devolvió None")
                    break
            acciones = list(acciones)
            siguiente = turnos[i + 1] if i + 1 < len(turnos) else None
            auto = 0
            while acciones and tipo(acciones[-1]) == "Ejecutar" and not (
                    siguiente and siguiente.get("evento") == "RESULTADO") and auto < 3:
                auto += 1
                mas = conv.paso(mod.Evento("RESULTADO", ok=True, error=None))
                acciones += list(mas or [])
            traza.append(f"  {n} {etiqueta(turno)} -> {describir(acciones)}")

            dicho = " " + " ".join(normalizar(getattr(a, "texto", "")) for a in acciones if tipo(a) == "Decir") + " "
            for frag in turno.get("dice_contiene", []):
                # "cancel*" = cualquier palabra que empiece con "cancel" (cancelado, cancelada...)
                buscado = " " + normalizar(frag[:-1]) if frag.endswith("*") else " " + normalizar(frag) + " "
                if buscado not in dicho:
                    errores.append(f"turno {n} {etiqueta(turno)}: no dijo \"{frag}\"; dijo \"{dicho.strip()}\"")

            ejecutados = [a for a in acciones if tipo(a) == "Ejecutar"]
            total_ejecutar += len(ejecutados)
            esp = turno.get("ejecuta")
            if esp:
                if len(ejecutados) != 1:
                    errores.append(f"turno {n} {etiqueta(turno)}: esperado 1 Ejecutar({esp['herramienta']}), "
                                   f"obtenido {len(ejecutados)}: {describir(acciones)}")
                else:
                    for e in comparar_ejecutar(ejecutados[0], esp, contactos, tmp):
                        errores.append(f"turno {n} {etiqueta(turno)}: {e}")
            elif ejecutados:
                errores.append(f"turno {n} {etiqueta(turno)}: ejecutó sin esperarse: {describir(ejecutados)}")

            acc = turno.get("accion")
            if acc:
                validas = acc if isinstance(acc, list) else [acc]
                ultima = tipo(acciones[-1]) if acciones else "(nada)"
                if ultima not in validas:
                    errores.append(f"turno {n} {etiqueta(turno)}: acción final esperada {'/'.join(validas)}, "
                                   f"obtenida {ultima}: {describir(acciones)}")
            if any(tipo(a) == "Fin" for a in acciones):
                terminado = True
        if dialogo.get("no_ejecuta") and total_ejecutar:
            errores.append(f"el diálogo no tenía que ejecutar nada y ejecutó {total_ejecutar} vez/veces")
    except Exception:
        tb = traceback.format_exc().strip().splitlines()
        errores.append("excepción: " + " | ".join(l.strip() for l in tb[-3:]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return errores, traza


# ---------------------------------------------------------------- main


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--solo", help="IDs a correr, separados por coma (también acepta prefijos: msg_wh_)")
    p.add_argument("-v", "--verbose", action="store_true", help="muestra las acciones de cada turno")
    p.add_argument("--variantes", default=str(AQUI / "variantes.json"))
    a = p.parse_args()

    try:
        import rutinas as mod
    except Exception as e:
        print(f"No se pudo importar {VOZ / 'rutinas.py'}: {e!r}")
        return 2

    with open(a.variantes, encoding="utf-8") as f:
        datos = json.load(f)
    dialogos = datos["dialogos"]
    if a.solo:
        pedidos = [s.strip() for s in a.solo.split(",") if s.strip()]
        dialogos = [d for d in dialogos if any(d["id"] == s or d["id"].startswith(s) for s in pedidos)]
        if not dialogos:
            print(f"No hay diálogos con id {a.solo}")
            return 2

    resumen = defaultdict(lambda: [0, 0])
    fallos = []
    for d in dialogos:
        errores, traza = correr_dialogo(mod, d, datos["contactos"], a.verbose)
        clave = (d["rutina"], d["tipo"])
        resumen[clave][1] += 1
        if errores:
            fallos.append(d["id"])
            print(f"MAL {d['id']} [{d['rutina']}/{d['tipo']}]" + (f"  ({d['nota']})" if d.get("nota") else ""))
            for e in errores:
                print(f"    - {e}")
            print("    acciones:")
            for t in traza:
                print("    " + t)
        else:
            resumen[clave][0] += 1
            print(f"OK  {d['id']}")
            if a.verbose:
                for t in traza:
                    print("    " + t)

    print("\nResumen por rutina y tipo (OK/total):")
    por_rutina = defaultdict(lambda: [0, 0])
    for (r, t), (ok, tot) in sorted(resumen.items()):
        print(f"  {r:14s} {t:12s} {ok:3d}/{tot:<3d}")
        por_rutina[r][0] += ok
        por_rutina[r][1] += tot
    print()
    for r, (ok, tot) in sorted(por_rutina.items()):
        print(f"  {r:14s} {ok:3d}/{tot}")
    total_ok = sum(v[0] for v in resumen.values())
    total = sum(v[1] for v in resumen.values())
    print(f"\nTOTAL {total_ok}/{total}" + (f"  — fallan: {', '.join(fallos)}" if fallos else "  — todo OK"))
    return 1 if fallos else 0


if __name__ == "__main__":
    sys.exit(main())
