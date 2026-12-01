r"""
ablacion2.py - batería de pruebas de la transcripción, con control de sesgo

Cada audio de pruebas\set_pruebas.json tiene un "uso":
  - AJUSTE:     de ahí salieron el estilo, los hotwords y las correcciones (puede estar "aprendido").
  - VALIDACIÓN: nunca se usó para ajustar nada. Se reporta en dos columnas: VALID-MIC (grabaciones
                con el micrófono de la PC) y CONTROL (videos: otras voces, otra calidad).
REGLA: un cambio se acepta solo si mejora (o no empeora) la VALIDACIÓN. Si mejora el AJUSTE pero no la
validación, es sesgo.

Partes:
  1. MODELO: una cosa por vez respecto de la base (estilo, contexto, hotwords y cada categoría,
     placebos, modelo pelado, normalización del volumen).
  2. CORRECCIONES: todas las combinaciones de reglas de correcciones.json, por grupo, y cada regla
     sola (dónde arregla y dónde rompe).
  3. CONFIANZA: descartar las palabras en las que el modelo dudó (umbrales 0.02 / 0.05 / 0.1 / 0.2).
     Prueba si sirve para sacar palabras inventadas sin perder palabras buenas.
  4. ROBUSTEZ A DISTINTAS VOCES: simula voz baja (-12 y -6 dB) y voz fuerte que satura (+6 dB) sobre
     las grabaciones de VALIDACIÓN del micrófono, con y sin normalización del volumen por software.

Transcribe como en vivo (ventanas de ~25-30 s cortadas en pausas). Sin correcciones en la parte 1.
CACHÉ en pruebas\cache\ (con la confianza de cada palabra): si se agrega un guion nuevo solo se
transcribe ese; si se cambia una regla de correcciones no hace falta el modelo.

Uso:
  python pruebas\ablacion2.py                -> todo (la primera vez: ~2 h; después, solo lo nuevo)
  python pruebas\ablacion2.py --rapido       -> solo la base + partes 2 y 3
  python pruebas\ablacion2.py --solo guion9  -> solo los audios cuyo guion contenga "guion9"
  python pruebas\ablacion2.py --sin-robustez -> salta la parte 4
Resultado: pruebas\ablacion2_resultados.txt
No arranca si hay otra prueba de Python corriendo (regla: una prueba por vez).
"""
import difflib
import hashlib
import itertools
import json
import os
import sys
import time

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
sys.path.insert(0, RAIZ)

import procesamiento
from correcciones import aplicar_correcciones, cargar_correcciones
from grabacion import cortar_en_ventanas
from procesamiento import SAMPLERATE, cargar_estilo, cargar_wav
from wer import normalizar

CACHE = os.path.join(AQUI, "cache")
SALIDA = os.path.join(AQUI, "ablacion2_resultados.txt")
VERSION_CACHE = 2                    # 2 = guarda la confianza de cada palabra

ESTILO_PLACEBO = ("El cielo estuvo despejado toda la semana. Los árboles del parque ya florecieron. "
                  "La biblioteca abre de lunes a viernes. El tren pasa cada media hora. "
                  "Las montañas se ven a lo lejos. El río crece en primavera.")
HW_PLACEBO = "Rodrigo, Estela, Martiniano, Cooperativa Algarrobo, vestuario, bulones, tornería, engranajes"
MAX_REGLAS_COMBINACIONES = 10
UMBRALES_CONFIANZA = [0.02, 0.05, 0.1, 0.2]
CONDICIONES_VOZ = [(-12, "voz muy baja"), (-6, "voz baja"), (+6, "voz fuerte que satura")]
COLUMNAS = [("ajuste", "AJUSTE"), ("valid_mic", "VALID-MIC"), ("control", "CONTROL")]


# ---------------- Datos ----------------
def cargar_set():
    with open(os.path.join(AQUI, "set_pruebas.json"), encoding="utf-8") as f:
        pruebas = json.load(f)["pruebas"]
    if "--solo" in sys.argv:
        filtro = sys.argv[sys.argv.index("--solo") + 1]
        pruebas = [p for p in pruebas if filtro in p["guion"] or filtro in p["audio"]]
    for p in pruebas:
        with open(os.path.join(RAIZ, p["guion"]), encoding="utf-8") as f:
            p["referencia"] = " ".join(l.strip() for l in f if l.strip())
        p["columna"] = "ajuste" if p.get("uso") == "ajuste" else ("valid_mic" if p["grupo"] == "microfono" else "control")
    return pruebas


def categorias_hotwords():
    with open(os.path.join(RAIZ, "hotwords.json"), encoding="utf-8") as f:
        datos = json.load(f)
    return {k: v for k, v in datos.items() if not k.startswith("_")}


def reglas_correcciones():
    with open(os.path.join(RAIZ, "correcciones.json"), encoding="utf-8") as f:
        crudas = json.load(f).get("correcciones", [])
    compiladas = cargar_correcciones()
    return [(r.get("id", f"regla{i + 1}"), r.get("grupo", "-"), c[0], c[1])
            for i, (r, c) in enumerate(zip(crudas, compiladas))]


# ---------------- Configuraciones ----------------
def configuraciones():
    cats = categorias_hotwords()
    def hw(sin=None):
        return ", ".join(p for k, lista in cats.items() if k != sin for p in lista) or None
    base = {"estilo": cargar_estilo(), "hotwords": hw(), "contexto": True, "normalizar": False}
    confs = [("base", base)]
    if "--rapido" not in sys.argv:
        confs += [
            ("sin estilo", {**base, "estilo": ""}),
            ("estilo PLACEBO", {**base, "estilo": ESTILO_PLACEBO}),
            ("sin contexto", {**base, "contexto": False}),
            ("sin hotwords", {**base, "hotwords": None}),
            ("hotwords PLACEBO", {**base, "hotwords": HW_PLACEBO}),
            ("pelado (sin estilo ni hotwords)", {**base, "estilo": "", "hotwords": None}),
            ("con normalización de volumen", {**base, "normalizar": True}),
        ]
        confs += [(f"hotwords sin '{k}'", {**base, "hotwords": hw(sin=k)}) for k in cats]
    return confs


def huella(cfg, ganancia_db=0):
    datos = {**cfg, "ganancia_db": ganancia_db, "version": VERSION_CACHE}
    return hashlib.sha1(json.dumps(datos, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


# ---------------- Audio ----------------
def con_ganancia(audio, db):
    """Simula otra voz: más baja (db < 0) o más fuerte que satura (db > 0, se recorta en ±1)."""
    return np.clip(audio * (10 ** (db / 20)), -1.0, 1.0).astype(np.float32) if db else audio


def normalizar_volumen(ventana, objetivo_db=-20.0, pico_max=0.95, ganancia_max_db=24.0):
    """Lleva la voz de la ventana a un nivel parecido sin importar cuán fuerte se habló.
    Mide el volumen solo en los bloques con voz y sube (o baja) hasta el objetivo, sin pasar del
    pico máximo (para no saturar) ni subir más de 24 dB (para no amplificar ruido de más)."""
    n = len(ventana) // 1024
    if n == 0:
        return ventana
    rms = np.sqrt(np.mean(ventana[:n * 1024].reshape(n, 1024) ** 2, axis=1))
    voz = rms[rms > 0.003]
    if len(voz) == 0:
        return ventana
    nivel = float(np.median(voz))
    ganancia = 10 ** ((objetivo_db - 20 * np.log10(nivel)) / 20)
    pico = float(np.max(np.abs(ventana))) or 1.0
    ganancia = min(ganancia, pico_max / pico, 10 ** (ganancia_max_db / 20))
    return (ventana * ganancia).astype(np.float32)


# ---------------- Transcripción (con caché) ----------------
def transcribir_como_en_vivo(modelo, audio, cfg):
    textos, palabras = [], []
    for ventana in cortar_en_ventanas(audio):
        if cfg.get("normalizar"):
            ventana = normalizar_volumen(ventana)
        contexto = " ".join(textos[-2:])[-300:] if cfg["contexto"] else ""
        prompt = " ".join(p for p in (cfg["estilo"], contexto) if p) or None
        segs, _ = modelo.transcribe(ventana, language="es", beam_size=1, vad_filter=True,
                                    hotwords=cfg["hotwords"], initial_prompt=prompt, word_timestamps=True)
        partes = []
        for s in segs:
            partes.append(s.text.strip())
            palabras.extend([w.word, round(w.probability, 3)] for w in (s.words or []))
        textos.append(" ".join(partes))          # SIN correcciones: se prueban aparte
    return {"texto": " ".join(textos), "palabras": palabras}


def ruta_cache(cfg, prueba, ganancia_db=0):
    carpeta = os.path.join(CACHE, huella(cfg, ganancia_db))
    return carpeta, os.path.join(carpeta, prueba["audio"].replace("/", "_").replace("\\", "_") + ".json")


def en_cache(cfg, prueba, ganancia_db=0):
    _, archivo = ruta_cache(cfg, prueba, ganancia_db)
    return os.path.exists(archivo) and os.path.getmtime(archivo) >= os.path.getmtime(os.path.join(RAIZ, prueba["audio"]))


def transcripcion(cfg, prueba, estado, ganancia_db=0, modelo=None):
    carpeta, archivo = ruta_cache(cfg, prueba, ganancia_db)
    os.makedirs(carpeta, exist_ok=True)
    ruta_audio = os.path.join(RAIZ, prueba["audio"])
    if en_cache(cfg, prueba, ganancia_db):
        with open(archivo, encoding="utf-8") as f:
            return json.load(f)
    if modelo is None:
        if estado.get("modelo") is None:
            estado["modelo"] = procesamiento.obtener_modelo()
        modelo = estado["modelo"]
    audio = con_ganancia(cargar_wav(ruta_audio), ganancia_db)
    res = transcribir_como_en_vivo(modelo, audio, cfg)
    with open(archivo, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    with open(os.path.join(carpeta, "config.json"), "w", encoding="utf-8") as f:
        json.dump({**cfg, "ganancia_db": ganancia_db}, f, ensure_ascii=False, indent=1)
    estado["transcriptas"] = estado.get("transcriptas", 0) + 1
    return res


# ---------------- Medición ----------------
def errores(texto, referencia):
    a, b = normalizar(texto), normalizar(referencia)
    e = 0
    for op, b1, b2, a1, a2 in difflib.SequenceMatcher(None, b, a, autojunk=False).get_opcodes():
        if op != "equal":
            e += max(b2 - b1, a2 - a1)
    return e, len(b)


def aplicar(texto, reglas):
    return aplicar_correcciones(texto, [(p, r) for _, _, p, r in reglas])


def por_columna(pruebas, textos, reglas=()):
    """{columna: (errores, palabras)} sumando los audios de cada columna."""
    tot = {c: [0, 0] for c, _ in COLUMNAS}
    for p in pruebas:
        e, n = errores(aplicar(textos[p["guion"]], reglas), p["referencia"])
        tot[p["columna"]][0] += e
        tot[p["columna"]][1] += n
    return tot


def fmt(tot):
    return " | ".join(f"{tot[c][0]:>3}/{tot[c][1]:<4} {tot[c][0] / tot[c][1] * 100 if tot[c][1] else 0:4.1f}%"
                      for c, _ in COLUMNAS)


def encabezado(titulo, ancho=36):
    return f"{titulo:{ancho}} " + " | ".join(f"{n:>15}" for _, n in COLUMNAS)


def combinaciones(reglas):
    if len(reglas) <= MAX_REGLAS_COMBINACIONES:
        for k in range(len(reglas) + 1):
            yield from itertools.combinations(reglas, k)
    else:
        yield ()
        for r in reglas:
            yield (r,)
        for r in reglas:
            yield tuple(x for x in reglas if x is not r)
        yield tuple(reglas)


def sin_dudosas(res, umbral):
    return "".join(w for w, p in res["palabras"] if p >= umbral)


# ---------------- Principal ----------------
if __name__ == "__main__":
    otros =os.popen('tasklist /FI "IMAGENAME eq python.exe" /NH').read().count("python.exe")
    if otros > 2:
        print("Hay otra prueba de Python corriendo. Regla: una prueba por vez. Salgo.")
        sys.exit(1)

    pruebas = cargar_set()
    reglas = reglas_correcciones()
    estado, lineas = {}, []
    def log(m=""):
        print(m, flush=True); lineas.append(m)

    log(f"Ablación 2 - {time.strftime('%Y-%m-%d %H:%M')}")
    for c, n in COLUMNAS:
        log(f"  {n:10}: {', '.join(p['guion'] for p in pruebas if p['columna'] == c) or '-'}")
    log(f"Reglas: {', '.join(i + '[' + g + ']' for i, g, _, _ in reglas) or 'ninguna'}")
    log("REGLA: se acepta un cambio solo si mejora (o no empeora) VALID-MIC y CONTROL.")

    # ---- Parte 1 ----
    log("\n=== PARTE 1: MODELO (sin correcciones). Cada fila cambia UNA cosa respecto de la base ===")
    log(encabezado("configuración") + " | por guion")
    resultados = {}
    for nombre, cfg in configuraciones():
        t = time.perf_counter()
        res = {p["guion"]: transcripcion(cfg, p, estado) for p in pruebas}
        resultados[nombre] = res
        textos = {g: r["texto"] for g, r in res.items()}
        detalle = " ".join(f"{p['guion'].replace('guion', 'g').replace('.txt', '')}:{errores(textos[p['guion']], p['referencia'])[0]}"
                           for p in pruebas)
        log(f"{nombre:36} {fmt(por_columna(pruebas, textos))} | {detalle}  ({time.perf_counter() - t:.0f} s)")

    base = {g: r["texto"] for g, r in resultados["base"].items()}

    # ---- Parte 2 ----
    log("\n=== PARTE 2: CORRECCIONES sobre la base ===")
    if not reglas:
        log("No hay reglas en correcciones.json.")
    else:
        filas = []
        for combo in combinaciones(reglas):
            tot = por_columna(pruebas, base, combo)
            filas.append((tot["valid_mic"][0] + tot["control"][0], tot["ajuste"][0], len(combo), combo, tot))
        filas.sort(key=lambda x: (x[0], x[1], x[2]))
        log(encabezado("combinación de reglas"))
        for _, _, _, combo, tot in filas:
            log(f"{(' + '.join(i for i, _, _, _ in combo) or '(ninguna)'):36} {fmt(tot)}")
        log(f"-> Mejor por VALIDACIÓN (si empata: menos errores de ajuste y menos reglas): "
            f"{' + '.join(i for i, _, _, _ in filas[0][3]) or '(ninguna)'}")
        log("\nCada regla por separado (errores que arregla - que agrega, por guion):")
        for r in reglas:
            otras = tuple(x for x in reglas if x is not r)
            detalle, ayuda_valid, ayuda_ajuste, rompe = [], 0, 0, False
            for p in pruebas:
                sin = errores(base[p["guion"]], p["referencia"])[0]
                con = errores(aplicar(base[p["guion"]], (r,)), p["referencia"])[0]
                sin_ella = errores(aplicar(base[p["guion"]], otras), p["referencia"])[0]
                con_todas = errores(aplicar(base[p["guion"]], reglas), p["referencia"])[0]
                if p["columna"] == "ajuste":
                    ayuda_ajuste += sin - con
                else:
                    ayuda_valid += sin - con
                rompe = rompe or con > sin or con_todas > sin_ella
                if sin != con:
                    detalle.append(f"{p['guion'].replace('.txt', '')}:{sin - con:+d}")
            if rompe:
                veredicto = "⚠ ROMPE en algún guion"
            elif ayuda_valid > 0:
                veredicto = "✓ ayuda en VALIDACIÓN"
            elif ayuda_ajuste > 0:
                veredicto = "~ solo ayuda en AJUSTE (posible sesgo: falta confirmar con guiones nuevos)"
            else:
                veredicto = "· no hace nada (¿innecesaria?)"
            log(f"  {r[0]:12} [{r[1]}]  ajuste {ayuda_ajuste:+d}  validación {ayuda_valid:+d}  "
                f"{' '.join(detalle) or '(sin efecto)'}  {veredicto}")

    # ---- Parte 3 ----
    log("\n=== PARTE 3: CONFIANZA. Descartar palabras en las que el modelo dudó ===")
    log(encabezado("umbral (se descarta si confianza <)"))
    log(f"{'(no descartar nada)':36} {fmt(por_columna(pruebas, base))}")
    for u in UMBRALES_CONFIANZA:
        textos = {g: sin_dudosas(r, u) for g, r in resultados["base"].items()}
        descartadas = sum(1 for r in resultados["base"].values() for _, p in r["palabras"] if p < u)
        log(f"{f'< {u} ({descartadas} palabras)':36} {fmt(por_columna(pruebas, textos))}")

    # ---- Parte 4 ----
    if "--sin-robustez" not in sys.argv and "--rapido" not in sys.argv:
        log("\n=== PARTE 4: ROBUSTEZ A DISTINTAS VOCES (grabaciones VALID-MIC, simuladas) ===")
        vm = [p for p in pruebas if p["columna"] == "valid_mic"]
        cfg_base = configuraciones()[0][1]
        log(f"{'condición':36} {'sin normalizar':>16} | {'con normalización':>18}")
        for db, nombre in [(0, "voz original")] + CONDICIONES_VOZ:
            celdas = []
            for norm in (False, True):
                cfg = {**cfg_base, "normalizar": norm}
                e = n = 0
                for p in vm:
                    r = transcripcion(cfg, p, estado, ganancia_db=db)
                    ee, nn = errores(r["texto"], p["referencia"])
                    e += ee; n += nn
                celdas.append(f"{e:>3}/{n:<4} {e / n * 100 if n else 0:4.1f}%")
            log(f"{f'{nombre} ({db:+d} dB)':36} {celdas[0]:>16} | {celdas[1]:>18}")

    log(f"\nTranscripciones nuevas: {estado.get('transcriptas', 0)} (el resto, de la caché: {CACHE})")
    with open(SALIDA, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    print(f"\nResultado en {SALIDA}")
