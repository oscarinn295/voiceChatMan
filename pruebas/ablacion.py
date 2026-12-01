r"""
ablacion.py - qué aporta de verdad cada cosa al WER, y qué lo sesga

Saca o pone UNA cosa por vez respecto de la base y mide:
- WER en las grabaciones con micrófono (guiones 3, 4, 5): donde se ajustó todo.
- WER en el grupo de CONTROL (guiones 6, 7, 8, videos): nada se ajustó para ellos. Si algo
  mejora las grabaciones pero empeora el control, está sesgando, no mejorando.
- Errores en palabras que están en el prompt (estilo + hotwords) contra palabras que no están.
  Si solo bajan los errores en las del prompt, el modelo está "copiando" el prompt.
- Inventos: palabras que el modelo agrega sin que se hayan dicho.

Transcribe igual que transcribir1.py en vivo (ventanas de ~25-30 s cortadas en pausas, con las 2
anteriores como contexto) pero sin esperar el tiempo real. Sin correcciones salvo donde se indica.

Uso:  python pruebas\ablacion.py
"""
import difflib
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import procesamiento
from correcciones import aplicar_correcciones
from grabacion import cortar_en_ventanas
from procesamiento import cargar_estilo, cargar_wav, obtener_modelo
from wer import normalizar

L = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MICROFONO = [("2026-11-29/20-31-07.wav", "guion3.txt"), ("2026-11-29/21-01-36.wav", "guion4.txt"),
             ("2026-11-29/22-12-06.wav", "guion5.txt")]
CONTROL = [("guion6.wav", "guion6.txt"), ("guion7.wav", "guion7.txt"), ("guion8.wav", "guion8.txt")]

HW_ACTUAL = procesamiento.cargar_hotwords(modelo=False)
HW_SIN_RUBRO = HW_ACTUAL.replace(", medias reses, frigorífico, remito, desposte", "")
ESTILO_ACTUAL = cargar_estilo()
ESTILO_NUEVO = ("Leeme el último mensaje. Decile que sí. Reenviale el audio. Recordale la reunión. "
                "Avisale que llego tarde. Fijate si salgo hoy.")
# Placebos: mismo largo aproximado, contenido que no tiene nada que ver con los guiones
ESTILO_PLACEBO = ("El cielo estuvo despejado toda la semana. Los árboles del parque ya florecieron. "
                  "La biblioteca abre de lunes a viernes. El tren pasa cada media hora. "
                  "Las montañas se ven a lo lejos. El río crece en primavera.")
HW_PLACEBO = "Rodrigo, Estela, Martiniano, Cooperativa Algarrobo, vestuario, bulones, tornería, engranajes"

BASE = dict(estilo=ESTILO_ACTUAL, hotwords=HW_ACTUAL, contexto=True, corregir=False)
CONFIGS = [
    ("base (todo como hoy, sin correcciones)", {}),
    ("sin estilo", dict(estilo="")),
    ("estilo PLACEBO", dict(estilo=ESTILO_PLACEBO)),
    ("estilo nuevo (guiones 3+)", dict(estilo=ESTILO_NUEVO)),
    ("sin hotwords", dict(hotwords=None)),
    ("hotwords sin 'rubro'", dict(hotwords=HW_SIN_RUBRO)),
    ("hotwords PLACEBO", dict(hotwords=HW_PLACEBO)),
    ("sin contexto entre ventanas", dict(contexto=False)),
    ("sin estilo ni hotwords (modelo pelado)", dict(estilo="", hotwords=None)),
    ("base + correcciones", dict(corregir=True)),
]


def transcribir_como_en_vivo(modelo, audio, cfg):
    textos = []
    for ventana in cortar_en_ventanas(audio):
        contexto = " ".join(textos[-2:])[-300:] if cfg["contexto"] else ""
        prompt = " ".join(p for p in (cfg["estilo"], contexto) if p) or None
        segs, _ = modelo.transcribe(ventana, language="es", beam_size=1, vad_filter=True,
                                    hotwords=cfg["hotwords"], initial_prompt=prompt)
        texto = " ".join(s.text.strip() for s in segs)
        textos.append(aplicar_correcciones(texto) if cfg["corregir"] else texto)
    return " ".join(textos)


def contar(obtenido, referencia, vocab_prompt):
    """Errores totales, errores en palabras del prompt / del resto, e inventos (inserciones)."""
    a, b = normalizar(obtenido), normalizar(referencia)
    err = err_prompt = err_resto = inventos = 0
    n_prompt = sum(1 for p in b if p in vocab_prompt)
    for op, b1, b2, a1, a2 in difflib.SequenceMatcher(None, b, a, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        dichas = b[b1:b2]
        err += max(b2 - b1, a2 - a1)
        if op == "insert":
            inventos += a2 - a1
        for p in dichas:
            if p in vocab_prompt:
                err_prompt += 1
            else:
                err_resto += 1
        if op == "replace" and (a2 - a1) > (b2 - b1):
            inventos += (a2 - a1) - (b2 - b1)
    return err, len(b), err_prompt, n_prompt, err_resto, len(b) - n_prompt, inventos


def ref_de(guion):
    with open(os.path.join(L, guion), encoding="utf-8") as f:
        return " ".join(l.strip() for l in f if l.strip())


if __name__ == "__main__":
    modelo = obtener_modelo()
    audios = {a: cargar_wav(os.path.join(L, a)) for a, _ in MICROFONO + CONTROL}
    # Vocabulario del prompt: palabras del estilo y hotwords ACTUALES (para medir el "copiado")
    vocab = set(normalizar(ESTILO_ACTUAL + " " + HW_ACTUAL)) - {"a", "el", "la", "de", "que", "un", "al"}

    salida = open(os.path.join(L, "pruebas", "ablacion_resultados.txt"), "w", encoding="utf-8")
    def log(m):
        print(m, flush=True); salida.write(m + "\n"); salida.flush()

    log(f"{'configuración':42} {'MIC err/pal':>12} {'WER':>6} | {'CONTROL':>8} {'WER':>6} | "
        f"{'pal.prompt':>10} {'resto':>8} | inventos")
    for nombre, cambios in CONFIGS:
        cfg = {**BASE, **cambios}
        t = time.perf_counter()
        tot = {"mic": [0, 0], "ctl": [0, 0]}
        ep = np_ = er = nr = inv = 0
        detalle = []
        for grupo, lista in (("mic", MICROFONO), ("ctl", CONTROL)):
            for audio, guion in lista:
                texto = transcribir_como_en_vivo(modelo, audios[audio], cfg)
                e, n, a1, a2, a3, a4, i = contar(texto, ref_de(guion), vocab)
                tot[grupo][0] += e; tot[grupo][1] += n
                if grupo == "mic":
                    ep += a1; np_ += a2; er += a3; nr += a4
                inv += i
                detalle.append(f"{guion}:{e}")
        m, c = tot["mic"], tot["ctl"]
        log(f"{nombre:42} {m[0]:>5}/{m[1]:<6} {m[0] / m[1] * 100:5.1f}% | {c[0]:>3}/{c[1]:<4} "
            f"{c[0] / c[1] * 100:5.1f}% | {ep:>3}/{np_:<5} {er:>3}/{nr:<5} | {inv:>3}   "
            f"({' '.join(detalle)}; {time.perf_counter() - t:.0f} s)")
    salida.close()
