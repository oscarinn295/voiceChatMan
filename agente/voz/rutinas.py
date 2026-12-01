"""Rutinas centrales del asistente de voz: mandar mensaje, llamar y mandar audio.

Son diálogos fijos (una máquina de estados), deterministas y sin LLM. El contrato que comparten
este módulo, sus pruebas y agente.exe está en CONTRATO_RUTINAS.md (al lado de este archivo).

Este módulo es Python puro y NO hace E/S: no habla, no graba, no llama a ningún servicio. Lo único
que hace es devolver "acciones" (Decir, Escuchar, Ejecutar, ...) que agente.exe ejecuta en orden,
y recibir lo que dijo el usuario (o un Evento) en `Conversacion.paso`.

Uso:
    conv = Conversacion(resolver)          # resolver(nombre) -> Contacto | Ambiguo | NoEncontrado
    acciones = conv.empezar(texto)         # None: no es rutina central, va al LLM (/pedido)
    acciones = conv.paso(entrada)          # str o Evento, hasta recibir Fin()

------------------------------------------------------------------------------------------------
REGLA EXACTA para decidir si un pedido es rutina central (si no, `empezar` devuelve None)
------------------------------------------------------------------------------------------------
El texto se normaliza (minúsculas, sin tildes, sin muletillas tipo "eh"/"em"; la puntuación se
conserva solo como separador: coma, punto y coma, dos puntos). Al PRINCIPIO se saltean saludos y
relleno ("che", "bueno", "hola", "a ver", "por favor"...) y modales ("quiero", "necesito",
"tengo que", "podés", "me podrías", "quiero que"...). Lo que queda tiene que ARRANCAR con una de
estas formas; si no, es None:

  AUDIO (se mira primero, porque "mensaje de voz" es audio):
    [mandar|mandale|enviá|pasale|grabá|grabale...] [un|otro] (audio|audito|mensaje de voz|
    nota de voz|mensaje de audio) [a|al|para <contacto>]
    o sin verbo: [un] (audio|nota de voz|mensaje de voz) (a|para) <contacto>
    o "mandale a <contacto> un audio".
    -> Si después del contacto viene contenido dictado ("...a Pao diciendo que llego tarde"), es
       None: eso es un audio sintetizado de un texto, lo arma el LLM (mandar_audio con mensaje).

  LLAMADA:
    (llamá|llamar|llamalo|llamala|llamame|llamale|marcale) (a|al) <contacto>   ["llamá"/"llamar" solos: pregunta]
    (hacer|hacé|haceme|hacele) (una llamada|un llamado) [(a|al|con|para) <contacto>]
    (comunicame|comunicarme|conectame) con <contacto>
    devolvele la llamada a <contacto>;   una llamada (a|para) <contacto>
    -> "llamalo"/"llamame"/"comunicame" SIN contacto son None (dependen del contexto).
    -> Videollamadas, "llamadas perdidas", "atendé" y demás: None.

  MENSAJE:
    A) (mandar|mandale|mandá|enviale|enviá|escribile|pasale...) [un|otro] (mensaje|mensajito|
       whatsapp|texto|mensaje de texto) [por whatsapp] [(a|al|para) <contacto>] [que|diciendo|: <mensaje>]
       o sin verbo: [un] mensaje (a|para) <contacto> ...
       o "mandale a <contacto> un mensaje ..."
       OJO: con artículo definido ("mandale EL mensaje de ayer", "los mensajes") NO es rutina:
       eso es reenviar o leer algo que ya existe -> None.
    B) Verbos de dictado: decile, avisale, recordale, escribile, ponele (y decirle, avisarle, dile...)
       [(a|al|para) <contacto>] [que|diciendo|: <mensaje>]. Sin contacto pregunta a quién.
    C) respondele / contestale (a|al) <contacto> (que|diciendo|:) <mensaje>   (con mensaje obligatorio;
       "respondele a Jaim" solo, o sin contacto, es None: lo resuelve el LLM con la herramienta responder).
    D) mandale / enviale (a|al) <contacto> (que|diciendo|:) <mensaje>   ("mandale a Cacho la foto" es None).

  Siempre None:
    - Cualquier otro verbo al principio: leeme, reenviale, buscá, mostrame, borrá, preguntale, etc.
    - Varios destinatarios ("a Pao y a Jaim"), salvo que exista un contacto con ese nombre exacto.
------------------------------------------------------------------------------------------------
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Union


# ======================================================================================
# Lo que devuelve el resolver de contactos
# ======================================================================================

@dataclass
class Contacto:
    """Un contacto (o grupo) de WhatsApp ya identificado."""
    nombre: str
    jid: str = ""
    es_grupo: bool = False


@dataclass
class Ambiguo:
    """El nombre dicho puede ser más de un contacto. `opciones`: Contacto o nombres (str)."""
    opciones: list = field(default_factory=list)


@dataclass
class NoEncontrado:
    """No hay ningún contacto con ese nombre."""
    nombre: str = ""


# ======================================================================================
# Acciones (lo que agente.exe tiene que hacer) y eventos (lo que le devuelve a paso())
# ======================================================================================

@dataclass
class Decir:
    """Decir este texto en voz alta."""
    texto: str


@dataclass
class Escuchar:
    """Esperar ESPACIO, decir "te escucho", grabar, transcribir y pasarle el texto a paso()."""


@dataclass
class Ejecutar:
    """POST /ejecutar con confirmado=true. El resultado vuelve como Evento("RESULTADO", ok=, error=)."""
    herramienta: str
    argumentos: dict = field(default_factory=dict)


@dataclass
class GrabarHastaEspacio:
    """Grabar el micrófono en `destino` hasta ESPACIO; después Evento("GRABACION_LISTA", ruta=, segundos=)."""
    destino: str


@dataclass
class EsperarEspacioDuranteLlamada:
    """Durante la llamada, ESPACIO = cortar: el agente llama a paso(Evento("ESPACIO"))."""


@dataclass
class Fin:
    """Terminó la rutina: se vuelve a esperar ESPACIO para un pedido nuevo."""


@dataclass
class Evento:
    """Algo que pasó afuera: "ESPACIO", "GRABACION_LISTA" (ruta, segundos) o "RESULTADO" (ok, error)."""
    tipo: str
    ruta: Optional[str] = None
    segundos: Optional[float] = None
    ok: Optional[bool] = None
    error: Optional[str] = None


Accion = Union[Decir, Escuchar, Ejecutar, GrabarHastaEspacio, EsperarEspacioDuranteLlamada, Fin]
Resolver = Callable[[str], Union[Contacto, Ambiguo, NoEncontrado]]


# ======================================================================================
# Normalización (igual criterio que wer.py: minúsculas, sin tildes, sin muletillas)
# ======================================================================================

# Muletillas, como en wer.py: eh, em, mmm, mhm, ah, ajá, uh.
MULETILLA = re.compile(r"e+h+|e+m+|m+|m+h+m+|a+h+|a+j+a+|u+h+")

# Palabras sueltas o signos que nos importan. La coma, el punto y coma y los dos puntos se usan
# como separadores ("Decile a Pao: llego tarde").
_RE_TOKEN = re.compile(r"\w+|[,;:]")


def sin_tildes(texto: str) -> str:
    """Minúsculas y sin tildes ("Sí" -> "si", "Portería" -> "porteria")."""
    t = unicodedata.normalize("NFD", (texto or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def normalizar(texto: str) -> list[str]:
    """Palabras normalizadas, sin puntuación ni muletillas (como wer.normalizar, sin números)."""
    return [p for p in re.sub(r"[^\w\s]", " ", sin_tildes(texto)).split() if not MULETILLA.fullmatch(p)]


@dataclass
class _Tok:
    n: str      # forma normalizada (o el signo: "," ";" ":")
    ini: int    # posición en el texto ORIGINAL
    fin: int

    @property
    def signo(self) -> bool:
        return self.n in (",", ";", ":")


def _tokens(texto: str) -> list[_Tok]:
    """Tokens del texto con su posición en el original (así el mensaje se corta del original)."""
    salida = []
    for m in _RE_TOKEN.finditer(texto or ""):
        n = sin_tildes(m.group())
        if MULETILLA.fullmatch(n):
            continue
        salida.append(_Tok(n, m.start(), m.end()))
    return salida


def _frase(toks: list[_Tok], i: int, frases) -> Optional[int]:
    """Si en la posición i arranca alguna de las frases, devuelve dónde termina (la más larga)."""
    mejor = None
    for f in frases:
        ps = f.split()
        if [t.n for t in toks[i:i + len(ps)]] == ps and (mejor is None or i + len(ps) > mejor):
            mejor = i + len(ps)
    return mejor


def _saltear_signos(toks: list[_Tok], i: int) -> int:
    while i < len(toks) and toks[i].signo:
        i += 1
    return i


# ======================================================================================
# Vocabulario
# ======================================================================================

# Relleno del principio de un pedido o de una respuesta.
RELLENO_INICIAL = ["che", "bueno", "hola", "ey", "oye", "oi", "oime", "mira", "escucha", "escuchame",
                   "a ver", "por favor", "porfa", "asistente", "ok", "okey", "listo", "este", "y", "ahora"]
# Modales: "quiero mandar", "necesito mandarle", "me podés llamar a"...
MODALES = ["quiero", "quisiera", "queria", "necesito", "necesitaria", "tengo que", "hay que", "vamos a",
           "voy a", "podes", "podrias", "me podes", "me podrias", "puedo", "me gustaria", "dejame",
           "haceme el favor de", "me haces el favor de", "ayudame a", "quiero que", "necesito que",
           "queria que", "podes ahora", "ahora"]

# Verbos para "mandar algo" (mensaje o audio).
VERBOS_ENVIO = ["mandar", "mandarle", "mandale", "manda", "mande", "mandes", "le mandes", "le mande",
                "enviar", "enviarle", "enviale", "envia", "envie", "envies", "le envies", "le envie",
                "escribir", "escribirle", "escribile", "escribi", "escribas", "le escribas",
                "pasale", "pasarle", "pasa", "hacer", "hacele", "hacerle", "haceme"]
# Verbos que solo sirven para audio.
VERBOS_GRABAR = ["grabar", "grabale", "grabarle", "graba", "grabes", "le grabes", "grabame"]

SUST_AUDIO = ["audio", "audito", "audios", "mensaje de voz", "mensajito de voz", "nota de voz",
              "mensaje de audio", "audio de voz", "mensaje de whatsapp de voz", "grabacion"]
SUST_MENSAJE = ["mensaje", "mensajito", "whatsapp", "wasap", "wpp", "texto", "msj",
                "mensaje de texto", "mensaje de whatsapp", "mensajito de texto"]
ARTICULO_INDEF = ["un", "otro", "un nuevo"]
POR_WHATSAPP = ["por whatsapp", "por wasap", "por wpp", "por el whatsapp", "de whatsapp"]

# Verbos de dictado (rutina 1, forma B): "decile a Pao que ...".
VERBOS_DICTADO = ["decile", "decirle", "dile", "deci", "le digas", "le decis", "digas", "ponele", "ponerle", "pone",
                  "avisale", "avisarle", "avisa", "le avises", "avises",
                  "recordale", "recordarle", "le recuerdes", "recorda",
                  "escribile", "escribirle", "le escribas"]
VERBOS_RESPUESTA = ["respondele", "responderle", "contestale", "contestarle", "le respondas", "le contestes"]
VERBOS_ENVIO_DIRECTO = ["mandale", "mandarle", "le mandes", "enviale", "enviarle", "le envies"]

# Lo que se saca del PRINCIPIO del mensaje dictado (contrato): verbos de orden...
VERBOS_PREFIJO_MENSAJE = ["deci", "decile", "decirle", "dile", "mandale", "manda", "mandar", "mandarle",
                          "enviale", "envia", "enviarle", "respondele", "contestale", "recordale",
                          "avisale", "escribile", "ponele", "pone", "decile un mensaje",
                          "mandale un mensaje", "enviale un mensaje", "escribile un mensaje",
                          "ponele un mensaje", "mandale un mensajito"]
# ... y su "que".
CONECTORES = ["que", "que diga", "que diga que", "que le diga que", "que le digas que", "diciendo",
              "diciendo que", "diciendole", "diciendole que"]
# Separan el contacto del mensaje.
SEPARADORES = {"que", "diciendo", "diciendole", ",", ";", ":"}

# Introducen el contacto.
INTRO_CONTACTO = ["a", "al", "para", "para el", "para la", "a la", "a el", "con", "con la", "con el",
                  "con los", "a los", "a las", "para los", "para las", "es para", "es a", "se lo mando a"]
ARTICULOS = ["la", "el", "los", "las"]
# Relleno que puede quedar pegado al final del nombre: "a Jaim por favor".
RELLENO_FINAL = ["por favor", "porfa", "gracias", "nomas", "ahora", "ya", "ahora mismo", "urgente",
                 "che", "dale"] + POR_WHATSAPP

# Confirmaciones y cancelaciones (contrato, más algunas variantes naturales).
# "respondele" y "beep": así transcribía Whisper "confirmar" y "sí" en el piloto del 2026-11-30
# (pedido del usuario). Solo cuentan en el paso de confirmar.
PALABRAS_SI = {"si", "dale", "confirmo", "confirmar", "confirma", "mandalo", "envialo", "enviar", "ok",
               "respondele", "beep", "bip",
               "okey", "okay", "deuna", "correcto", "mandala", "enviala", "mandar", "manda", "envia",
               "listo", "perfecto", "joya", "confirmado", "afirmativo", "exacto", "claro", "obvio",
               "estabien", "deacuerdo", "repetimos", "repeti", "repetila", "grabala", "otra"}
PALABRAS_NO = {"cancelar", "cancela", "cancelalo", "cancelala", "no", "nada", "deja", "dejalo", "dejala",
               "olvidate", "olvidalo", "para", "nah", "negativo", "cancelado", "cancelo"}
CANCELAR_FUERTE = {"cancelar", "cancela", "cancelalo", "cancelala", "cancelo"}
RELLENO_DECISION = {"por", "favor", "porfa", "nomas", "todo", "eso", "asi", "esta", "bien", "gracias",
                    "este", "che", "bueno", "ya", "ahi", "lo", "la", "quiero", "mejor", "mandarlo",
                    "enviarlo", "ahora", "y", "mismo", "vez"}

SI, NO = "si", "no"


def _decision(texto: str) -> Optional[str]:
    """"si", "no" o None (no se entendió). Mezclas como "sí, no" no se entienden, salvo "cancelar"."""
    palabras = " ".join(normalizar(texto))
    for frase, junta in (("de una", "deuna"), ("esta bien", "estabien"), ("de acuerdo", "deacuerdo")):
        palabras = re.sub(rf"\b{frase}\b", junta, palabras)
    ps = palabras.split()
    if not ps:
        return None
    if any(p in CANCELAR_FUERTE for p in ps):
        return NO                                   # "cancelar" gana siempre
    if any(p not in PALABRAS_SI | PALABRAS_NO | RELLENO_DECISION for p in ps):
        return None
    hay_si, hay_no = any(p in PALABRAS_SI for p in ps), any(p in PALABRAS_NO for p in ps)
    if hay_si == hay_no:
        return None
    return SI if hay_si else NO


# ======================================================================================
# Interpretación del pedido inicial
# ======================================================================================

MENSAJE, LLAMADA, AUDIO = "mensaje", "llamada", "audio"


@dataclass
class _Pedido:
    rutina: str
    toks: list
    # Tramo del contacto [c_ini, c_fin) en toks (None: no lo dijo).
    c_ini: Optional[int] = None
    c_fin: Optional[int] = None
    achicar: bool = False           # sin separador: se puede achicar el nombre y el resto es el mensaje
    cola: Optional[int] = None      # dónde arranca el mensaje dictado (desde un separador)


def _saltear_relleno(toks, i, listas, maximo=4):
    for _ in range(maximo):
        i = _saltear_signos(toks, i)
        k = None
        for lista in listas:
            k2 = _frase(toks, i, lista)
            if k2 is not None and (k is None or k2 > k):
                k = k2
        if k is None:
            break
        i = k
    return _saltear_signos(toks, i)


def _hasta_separador(toks, i):
    j = i
    while j < len(toks) and toks[j].n not in SEPARADORES:
        j += 1
    return j


def _recortar_final(toks, ini, fin):
    """Saca relleno pegado al final del nombre ("a Jaim por favor")."""
    cambio = True
    while cambio and fin > ini:
        cambio = False
        for f in RELLENO_FINAL:
            ps = f.split()
            if fin - len(ps) > ini and [t.n for t in toks[fin - len(ps):fin]] == ps:
                fin -= len(ps)
                cambio = True
                break
    return fin


def _tramo_contacto(toks, i, intro_obligatoria=True):
    """Desde i: [a|al|para|con] [la|el] <nombre> hasta un separador. Devuelve (ini, fin, sep) o None."""
    k = _frase(toks, i, INTRO_CONTACTO)
    if k is None:
        if intro_obligatoria:
            return None
        k = i
    k = _frase(toks, k, ARTICULOS) or k
    fin = _hasta_separador(toks, k)
    if fin == k:
        return None
    return k, _recortar_final(toks, k, fin), fin


def _sustantivo(toks, i, sustantivos):
    """[un|otro] (audio|mensaje...) [por whatsapp]; devuelve dónde termina o None."""
    j = _frase(toks, i, ARTICULO_INDEF) or i
    k = _frase(toks, j, sustantivos)
    if k is None:
        return None
    return _frase(toks, k, POR_WHATSAPP) or k


def _contacto_antes_de_sustantivo(toks, i, sustantivos):
    """"mandale a Pao un audio": devuelve (c_ini, c_fin, dónde termina el sustantivo) o None."""
    t = _tramo_contacto(toks, i)
    if t is None:
        return None
    ini, _, sep = t
    for medio in range(ini + 1, sep):
        fin_sust = _sustantivo(toks, medio, sustantivos)
        if fin_sust is not None and toks[medio].n in ("un", "otro") + tuple(s.split()[0] for s in sustantivos):
            fin_sust = _saltear_signos(toks, fin_sust)
            if fin_sust == len(toks) or fin_sust == sep or toks[fin_sust].n in SEPARADORES:
                return ini, medio, fin_sust
    return None


def _interpretar(texto: str) -> Optional[_Pedido]:
    """Decide si el texto es una de las 3 rutinas (regla en el docstring del módulo)."""
    toks = _tokens(texto)
    i = _saltear_relleno(toks, 0, [RELLENO_INICIAL])
    i = _saltear_relleno(toks, i, [MODALES, RELLENO_INICIAL])
    if i >= len(toks):
        return None
    return _interpretar_audio(toks, i) or _interpretar_llamada(toks, i) or _interpretar_mensaje(toks, i)


def _tras_sustantivo(rutina, toks, j, permite_dictado):
    """Lo que viene después de "un audio"/"un mensaje": nada, contacto y/o mensaje."""
    j = _saltear_signos(toks, j)
    if j >= len(toks):
        return _Pedido(rutina, toks)
    if toks[j].n in SEPARADORES:                    # "mandá un mensaje que diga ..." (sin contacto)
        return _Pedido(rutina, toks, cola=j) if permite_dictado else None
    t = _tramo_contacto(toks, j)
    if t is None:
        return None
    ini, fin, sep = t
    if sep >= len(toks):
        return _Pedido(rutina, toks, ini, fin, achicar=permite_dictado)
    return _Pedido(rutina, toks, ini, fin, cola=sep)


def _interpretar_audio(toks, i):
    verbo = _frase(toks, i, VERBOS_ENVIO + VERBOS_GRABAR)
    if verbo is not None:
        j = _sustantivo(toks, verbo, SUST_AUDIO)
        if j is None:
            r = _contacto_antes_de_sustantivo(toks, verbo, SUST_AUDIO)
            if r is None:
                return None
            ini, fin, j = r
            j = _saltear_signos(toks, j)
            p = _Pedido(AUDIO, toks, ini, _recortar_final(toks, ini, fin))
            return p if j >= len(toks) or _sin_contenido(toks, j) else None
    else:
        j = _sustantivo(toks, i, SUST_AUDIO)
        if j is None or _frase(toks, j, INTRO_CONTACTO) is None:
            return None
    p = _tras_sustantivo(AUDIO, toks, j, permite_dictado=False)
    if p is None:
        return None
    if p.cola is not None and not _sin_contenido(toks, p.cola):
        return None                                 # audio con texto dictado: lo arma el LLM
    p.cola = None
    return p


def _sin_contenido(toks, j):
    """True si desde j solo hay separadores/relleno (nada que dictar)."""
    j = _saltear_signos(toks, j)
    while j < len(toks):
        k = _frase(toks, j, RELLENO_FINAL)
        if k is None:
            return False
        j = _saltear_signos(toks, k)
    return True


VERBOS_LLAMAR_A = ["llama", "llamar", "llamalo", "llamala", "llamame", "llamale", "llamarlo", "llamarla",
                   "llamarle", "llames", "lo llames", "la llames", "le llames", "marcale", "marcarle",
                   "devolvele la llamada", "devolverle la llamada", "devolve la llamada"]
VERBOS_LLAMAR_SOLOS = ["llama", "llamar", "llames"]        # sin contacto: preguntan a quién
VERBOS_COMUNICAR = ["comunicame", "comunicarme", "conectame", "conectarme", "comunicate"]
VERBOS_HACER = ["hacer", "hace", "haceme", "hacele", "hacerle", "hagas", "me hagas", "le hagas", "hagamos"]
SUST_LLAMADA = ["una llamada", "un llamado", "una llamadita", "llamada"]


def _interpretar_llamada(toks, i):
    def con_contacto(j, intro_obligatoria=True):
        j = _saltear_signos(toks, j)
        t = _tramo_contacto(toks, j, intro_obligatoria)
        if t is None:
            return None
        ini, fin, sep = t
        if sep < len(toks) and toks[sep].n != "que" and not _sin_contenido(toks, sep):
            return None                             # "llamá a Pao, y después..." -> mejor el LLM
        return _Pedido(LLAMADA, toks, ini, fin)

    k = _frase(toks, i, VERBOS_HACER)
    if k is not None:
        j = _frase(toks, k, SUST_LLAMADA)
        if j is None:
            return None
        j = _frase(toks, j, POR_WHATSAPP) or j
        if _saltear_signos(toks, j) >= len(toks):
            return _Pedido(LLAMADA, toks)
        return con_contacto(j)
    k = _frase(toks, i, VERBOS_LLAMAR_A)
    if k is not None:
        if _saltear_signos(toks, k) >= len(toks) or _sin_contenido(toks, k):
            return _Pedido(LLAMADA, toks) if toks[k - 1].n in VERBOS_LLAMAR_SOLOS else None
        k = _frase(toks, k, POR_WHATSAPP) or k
        return con_contacto(k)
    k = _frase(toks, i, VERBOS_COMUNICAR)
    if k is not None:
        if _frase(toks, k, ["con"]) is None:
            return None
        return con_contacto(k)
    k = _frase(toks, i, ["una llamada", "llamada"])
    if k is not None and _frase(toks, k, ["a", "al", "para", "con"]) is not None:
        return con_contacto(k)
    return None


def _interpretar_mensaje(toks, i):
    # A) "mandale un mensaje (a X) (que ...)"
    verbo = _frase(toks, i, VERBOS_ENVIO)
    if verbo is not None:
        j = _sustantivo(toks, verbo, SUST_MENSAJE)
        if j is not None:
            return _tras_sustantivo(MENSAJE, toks, j, permite_dictado=True)
        r = _contacto_antes_de_sustantivo(toks, verbo, SUST_MENSAJE)
        if r is not None:                           # "mandale a Pao un mensaje que diga ..."
            ini, fin, j = r
            j = _saltear_signos(toks, j)
            return _Pedido(MENSAJE, toks, ini, _recortar_final(toks, ini, fin),
                           cola=j if j < len(toks) else None)
    else:
        j = _sustantivo(toks, i, SUST_MENSAJE)
        if j is not None and _frase(toks, j, INTRO_CONTACTO) is not None:
            return _tras_sustantivo(MENSAJE, toks, j, permite_dictado=True)

    # B) "decile a Pao que ...", C) "respondele a Jaim que ...", D) "mandale a Cacho que ..."
    for verbos, pide_contacto, pide_mensaje in ((VERBOS_DICTADO, False, False),
                                                (VERBOS_RESPUESTA, True, True),
                                                (VERBOS_ENVIO_DIRECTO, True, True)):
        k = _frase(toks, i, verbos)
        if k is None:
            continue
        k = _saltear_signos(toks, k)
        if k >= len(toks) or _sin_contenido(toks, k):
            return None if (pide_contacto or pide_mensaje) else _Pedido(MENSAJE, toks)
        if toks[k].n in SEPARADORES:                # "decile que llego tarde" (sin contacto)
            if pide_contacto:
                return None
            return _Pedido(MENSAJE, toks, cola=k)
        t = _tramo_contacto(toks, k)
        if t is None:
            return None
        ini, fin, sep = t
        if sep >= len(toks):                        # "escribile a Juaneli" (sin mensaje)
            return None if pide_mensaje else _Pedido(MENSAJE, toks, ini, fin)
        if pide_mensaje and _sin_contenido(toks, sep):
            return None
        return _Pedido(MENSAJE, toks, ini, fin, cola=sep)
    return None


# ======================================================================================
# Extracción del mensaje (del texto ORIGINAL)
# ======================================================================================

def _extraer_mensaje(original: str, toks: list, i: int, nombres: set, con_verbo: bool = True):
    """Saca del principio (desde el token i) las palabras de orden, "a <contacto>" y el "que".

    Devuelve (para_leer, final): para_leer es el texto tal cual quedó; final tiene la primera letra en
    mayúscula. Nunca se toca nada del medio ni del final (se respeta la puntuación original).
    Devuelve ("", "") si no quedó mensaje.
    """
    j = _saltear_relleno(toks, i, [["che", "bueno", "este", "y"]], maximo=2) if con_verbo else i
    if con_verbo:
        k = _frase(toks, j, VERBOS_PREFIJO_MENSAJE)
        if k is not None:
            j = _saltear_signos(toks, k)
    # "a <contacto>" repetido ("Decile a Juaneli que ...")
    k = _frase(toks, j, ["a", "al", "para", "a la", "a el", "para la"])
    if k is not None:
        k = _frase(toks, k, ARTICULOS) or k
        m = k
        while m < len(toks) and toks[m].n in nombres:
            m += 1
        if m > k:
            j = _saltear_signos(toks, m)
    j = _saltear_signos(toks, j)
    k = _frase(toks, j, CONECTORES)
    if k is not None:
        j = _saltear_signos(toks, k)
    if j >= len(toks):
        return "", ""
    ini = toks[j].ini
    while ini > 0 and original[ini - 1] in "¿¡":   # "Decile: ¿venís?" conserva el "¿"
        ini -= 1
    texto = original[ini:].strip()
    if len(texto) >= 2 and texto[0] in "\"“«'" and texto[-1] in "\"”»'":
        texto = texto[1:-1].strip()
    if not re.search(r"\w", texto):
        return "", ""
    return texto, _mayuscula_inicial(texto)


def _mayuscula_inicial(texto: str) -> str:
    for pos, c in enumerate(texto):
        if c.isalpha():
            return texto[:pos] + c.upper() + texto[pos + 1:]
    return texto


def _para_leer(texto: str) -> str:
    """"llego tarde." -> "llego tarde." para meterlo en una frase (sin puntos dobles)."""
    t = texto.rstrip(" .,;:…")
    return t if t.endswith(("?", "!")) else t + "."


def _palabras_nombre(*nombres) -> set:
    salida = {"la", "el", "grupo", "de", "del"}
    for n in nombres:
        salida.update(normalizar(n or ""))
    return salida


# ======================================================================================
# La conversación (máquina de estados)
# ======================================================================================

_PEDIR_CONTACTO = "pedir_contacto"
_ELEGIR = "elegir_ambiguo"
_PEDIR_MENSAJE = "pedir_mensaje"
_CONFIRMAR = "confirmar"
_RES_ENVIO = "esperando_resultado_envio"
_RES_LLAMAR = "esperando_resultado_llamar"
_EN_LLAMADA = "en_llamada"
_RES_CORTAR = "esperando_resultado_cortar"
_GRABANDO = "grabando"
_REPETIR = "repetir_grabacion_vacia"
_FIN = "fin"

MAX_FALLOS_CONTACTO = 2     # "después de 2 intentos fallidos, cancela"
MAX_REPREGUNTAS = 2         # "No te entendí..." 2 veces; a la tercera, cancela


class Conversacion:
    """Una rutina en curso. Se crea una por pedido (o se reusa: `empezar` arranca de cero).

    `resolver(nombre)` devuelve Contacto, Ambiguo u NoEncontrado. Si el resolver tira una excepción
    (por ejemplo, la API no responde), se deja pasar: es un error del agente, no un "no lo encontré".

    `descartar`: después de cancelar un audio, la ruta de la grabación que agente.exe tiene que borrar
    (el contrato no tiene una acción para borrar, y este módulo no toca archivos).
    """

    def __init__(self, resolver: Resolver, carpeta_audios: str = ""):
        self.resolver = resolver
        self.carpeta_audios = carpeta_audios
        self._reiniciar()

    # ---------------------------------------------------------------- API pública

    def empezar(self, texto: str) -> Optional[list]:
        """Arranca una rutina. None si el texto no es una de las 3 rutinas centrales."""
        self._reiniciar()
        p = _interpretar(texto or "")
        if p is None:
            return None
        self.rutina = p.rutina
        original = texto
        if p.c_ini is None:                         # no dijo a quién
            if p.cola is not None:
                self._guardar_mensaje(original, p.toks, p.cola, con_verbo=False)
            self.estado = _PEDIR_CONTACTO
            return [Decir(self._pregunta_contacto()), Escuchar()]

        dicho, r, usados = self._resolver_tramo(original, p.toks, p.c_ini, p.c_fin, p.achicar)
        if r is None:
            return None                             # varios destinatarios: que lo explique el LLM
        self.dicho = dicho
        if p.rutina == MENSAJE:
            if p.cola is not None:
                self._guardar_mensaje(original, p.toks, p.cola, con_verbo=False, contacto=r)
            elif usados is not None and usados < p.c_fin and not _sin_contenido(p.toks, usados):
                # "mandale un mensaje a Pao llego tarde": el resto, después del nombre, es el mensaje
                self._guardar_mensaje(original, p.toks, usados, con_verbo=False, contacto=r)
        return self._con_resultado(r)

    def paso(self, entrada: Union[str, Evento]) -> list:
        """Lo que dijo el usuario (str) o un Evento. Devuelve las acciones siguientes."""
        if self.estado == _FIN:
            return [Fin()]
        if isinstance(entrada, Evento):
            return self._evento(entrada)
        texto = "" if entrada is None else str(entrada)
        if self.estado in (_PEDIR_CONTACTO, _ELEGIR, _PEDIR_MENSAJE, _CONFIRMAR, _REPETIR):
            return getattr(self, "_en_" + self.estado)(texto)
        # Estamos esperando un evento (grabando, en llamada, resultado): el texto no cambia nada.
        return []

    @property
    def terminada(self) -> bool:
        return self.estado == _FIN

    # ---------------------------------------------------------------- estado

    def _reiniciar(self):
        self.estado = None
        self.rutina = None
        self.contacto: Optional[Contacto] = None
        self.dicho = ""
        self.mensaje = ""            # el mensaje final (con mayúscula), lo que se manda
        self.mensaje_leido = ""      # tal cual se dictó, para leerlo
        self.opciones: list = []
        self.ruta = None
        self.segundos = 0
        self.descartar = None
        self.fallos_contacto = 0
        self.fallos_mensaje = 0
        self.fallos_confirmar = 0
        self.fallos_elegir = 0
        self.fallos_repetir = 0

    def _nombre(self) -> str:
        return self.contacto.nombre if self.contacto else self.dicho

    def _pregunta_contacto(self) -> str:
        return {MENSAJE: "¿A quién le querés mandar el mensaje?",
                LLAMADA: "¿A quién querés llamar?",
                AUDIO: "¿A quién le querés mandar el audio?"}[self.rutina]

    def _cancelar(self, antes: str = "") -> list:
        texto = "Llamada cancelada." if self.rutina == LLAMADA else "Envío cancelado."
        if self.rutina == AUDIO and self.ruta:
            self.descartar = self.ruta
        self.estado = _FIN
        return [Decir(f"{antes} {texto}".strip()), Fin()]

    def _terminar(self, texto: str) -> list:
        self.estado = _FIN
        return [Decir(texto), Fin()]

    # ---------------------------------------------------------------- contactos

    def _resolver(self, nombre: str):
        r = self.resolver(nombre)
        if isinstance(r, (Contacto, Ambiguo, NoEncontrado)):
            return r
        return NoEncontrado(nombre)

    def _resolver_tramo(self, original, toks, ini, fin, achicar=False):
        """Busca el contacto del tramo [ini, fin). Devuelve (dicho, resultado, tokens usados hasta).

        Prueba el nombre completo y, si empieza con "grupo", también sin esa palabra. Con `achicar`
        (pedido sin separador, "mandale un mensaje a Pao llego tarde") prueba nombres más cortos.
        Resultado None: hay varios destinatarios ("Pao y Jaim") que no son un contacto.
        """
        def texto(a, b):
            return original[toks[a].ini:toks[b - 1].fin]

        def probar(a, b):
            variantes = [a]
            if toks[a].n in ("grupo", "chat") and b - a > 1:
                variantes.append(_frase(toks, a + 1, ["de", "del", "de la", "de los"]) or a + 1)
            for v in variantes:
                if v < b:
                    r = self._resolver(texto(v, b))
                    if not isinstance(r, NoEncontrado):
                        return texto(v, b), r
            return None

        dicho = texto(ini, fin)
        encontrado = probar(ini, fin)
        if encontrado:
            return encontrado[0], encontrado[1], fin
        if any(t.n == "y" for t in toks[ini:fin]):
            return dicho, None, None
        if achicar:
            for b in range(fin - 1, ini, -1):
                encontrado = probar(ini, b)
                if encontrado:
                    return encontrado[0], encontrado[1], b
        return dicho, NoEncontrado(dicho), fin

    def _con_resultado(self, r) -> list:
        if isinstance(r, Contacto):
            return self._seguir_con(r)
        if isinstance(r, Ambiguo) and len(r.opciones) > 1:
            self.opciones = list(r.opciones)
            self.estado = _ELEGIR
            return [Decir(self._pregunta_cual()), Escuchar()]
        if isinstance(r, Ambiguo) and r.opciones:
            return self._con_resultado(self._a_contacto(r.opciones[0]))
        nombre = (r.nombre if isinstance(r, NoEncontrado) and r.nombre else "") or self.dicho
        return self._fallo_contacto(f"No encontré a {nombre} en tus contactos.")

    def _fallo_contacto(self, motivo: str) -> list:
        self.fallos_contacto += 1
        if self.fallos_contacto >= MAX_FALLOS_CONTACTO:
            return self._cancelar(motivo)
        self.estado = _PEDIR_CONTACTO
        return [Decir(f"{motivo} {self._pregunta_contacto()}"), Escuchar()]

    def _a_contacto(self, opcion):
        return opcion if isinstance(opcion, Contacto) else self._resolver(str(opcion))

    def _nombre_opcion(self, opcion) -> str:
        return opcion.nombre if isinstance(opcion, Contacto) else str(opcion)

    def _pregunta_cual(self) -> str:
        nombres = [self._nombre_opcion(o) for o in self.opciones]
        lista = ", ".join(nombres[:-1]) + " o " + nombres[-1]
        return f"¿A cuál? {lista}."

    def _seguir_con(self, c: Contacto) -> list:
        self.contacto = c
        if self.rutina == MENSAJE:
            if self.mensaje:
                return self._pedir_confirmacion()
            self.estado = _PEDIR_MENSAJE
            return [Decir(f"Decime qué mensaje le querés mandar a {c.nombre}, o decí cancelar."), Escuchar()]
        if self.rutina == LLAMADA:
            if c.es_grupo:
                return self._terminar("No se puede llamar a un grupo.")
            self.estado = _RES_LLAMAR
            return [Decir(f"Llamando a {c.nombre}."), Ejecutar("llamar", {"contacto": c.nombre})]
        return self._grabar()

    # ---------------------------------------------------------------- pasos con texto

    def _en_pedir_contacto(self, texto: str) -> list:
        if _decision(texto) == NO:
            return self._cancelar()
        toks = _tokens(texto)
        i = _saltear_relleno(toks, 0, [RELLENO_INICIAL, ["no", "mejor", "perdon", "es", "seria"]])
        t = _tramo_contacto(toks, i, intro_obligatoria=False) if i < len(toks) else None
        if t is None:
            return self._fallo_contacto("No te entendí.")
        ini, fin, sep = t
        dicho, r, _ = self._resolver_tramo(texto, toks, ini, fin)
        if r is None:
            return self._fallo_contacto("De a un contacto por vez.")
        self.dicho = dicho
        if self.rutina == MENSAJE and not self.mensaje and sep < len(toks):
            self._guardar_mensaje(texto, toks, sep, con_verbo=False, contacto=r)   # "a Pao que llego tarde"
        return self._con_resultado(r)

    def _en_elegir_ambiguo(self, texto: str) -> list:
        if _decision(texto) == NO:
            return self._cancelar()
        elegido = self._elegir(texto)
        if elegido is None:
            self.fallos_elegir += 1
            if self.fallos_elegir > MAX_REPREGUNTAS:
                return self._cancelar()
            return [Decir("No te entendí. " + self._pregunta_cual()), Escuchar()]
        return self._con_resultado(elegido)

    def _elegir(self, texto: str):
        ps = normalizar(texto)
        ordinales = {"primero": 0, "primera": 0, "segundo": 1, "segunda": 1, "tercero": 2, "tercera": 2,
                     "cuarto": 3, "cuarta": 3, "ultimo": -1, "ultima": -1}
        vacias = {"a", "al", "el", "la", "de", "del", "con", "para", "que", "es", "grupo", "no", "mejor",
                  "este", "ese", "esa", "por", "favor", "uno", "una"}
        resto = [p for p in ps if p not in vacias]
        if len(resto) == 1 and resto[0] in ordinales:
            pos = ordinales[resto[0]]
            if pos < len(self.opciones):
                return self._a_contacto(self.opciones[pos])
        if not resto:
            return None
        buscado = set(resto)
        coinciden = [o for o in self.opciones if buscado <= set(normalizar(self._nombre_opcion(o)))]
        if len(coinciden) == 1:
            return self._a_contacto(coinciden[0])
        if coinciden:
            return None
        # No es ninguna de las opciones: capaz dijo otro contacto ("no, a Jaim").
        toks = _tokens(texto)
        i = _saltear_relleno(toks, 0, [RELLENO_INICIAL, ["no", "mejor", "es"]])
        t = _tramo_contacto(toks, i, intro_obligatoria=False) if i < len(toks) else None
        if t is None:
            return None
        r = self._resolver(texto[toks[t[0]].ini:toks[t[1] - 1].fin])
        return r if isinstance(r, Contacto) else None

    def _en_pedir_mensaje(self, texto: str) -> list:
        if _decision(texto) == NO:
            return self._cancelar()
        if not self._guardar_mensaje(texto, _tokens(texto), 0, con_verbo=True, contacto=self.contacto):
            self.fallos_mensaje += 1
            if self.fallos_mensaje > MAX_REPREGUNTAS:
                return self._cancelar()
            return [Decir(f"No te entendí. Decime qué mensaje le querés mandar a {self._nombre()}, "
                          "o decí cancelar."), Escuchar()]
        return self._pedir_confirmacion()

    def _en_confirmar(self, texto: str) -> list:
        d = _decision(texto)
        if d == NO:
            return self._cancelar()
        if d == SI:
            self.estado = _RES_ENVIO
            if self.rutina == MENSAJE:
                return [Ejecutar("mandar_mensaje", {"contacto": self.contacto.nombre, "mensaje": self.mensaje})]
            return [Ejecutar("mandar_audio", {"contacto": self.contacto.nombre, "archivo": self.ruta})]
        if self.rutina == MENSAJE and self._es_correccion(texto):
            return self._pedir_confirmacion()
        self.fallos_confirmar += 1
        if self.fallos_confirmar > MAX_REPREGUNTAS:
            return self._cancelar()
        return [Decir("No te entendí. ¿Confirmar envío? Decí sí o cancelar."), Escuchar()]

    def _es_correccion(self, texto: str) -> bool:
        """En la confirmación, "no, decile que llego a las diez" cambia el mensaje (y se vuelve a leer)."""
        toks = _tokens(texto)
        i = _saltear_relleno(toks, 0, [["no", "mejor", "perdon", "che", "bueno", "este", "y", "mejor no"]])
        if _frase(toks, i, VERBOS_PREFIJO_MENSAJE + VERBOS_DICTADO) is None:
            return False
        anterior = (self.mensaje, self.mensaje_leido)
        if self._guardar_mensaje(texto, toks, i, con_verbo=True, contacto=self.contacto):
            return True
        self.mensaje, self.mensaje_leido = anterior
        return False

    def _en_repetir_grabacion_vacia(self, texto: str) -> list:
        d = _decision(texto)
        if d == SI:
            return self._grabar()
        if d == NO:
            return self._cancelar()
        self.fallos_repetir += 1
        if self.fallos_repetir > MAX_REPREGUNTAS:
            return self._cancelar()
        return [Decir("No te entendí. ¿La repetimos? Decí sí o no."), Escuchar()]

    # ---------------------------------------------------------------- mensajes y audio

    def _guardar_mensaje(self, original, toks, i, con_verbo, contacto=None) -> bool:
        nombre = contacto.nombre if isinstance(contacto, Contacto) else ""
        leido, final = _extraer_mensaje(original, toks, i, _palabras_nombre(nombre, self.dicho), con_verbo)
        if not final:
            return False
        self.mensaje_leido, self.mensaje = leido, final
        return True

    def _pedir_confirmacion(self) -> list:
        self.estado = _CONFIRMAR
        self.fallos_confirmar = 0
        return [Decir(f"El mensaje para {self.contacto.nombre} dice: {_para_leer(self.mensaje_leido)} "
                      "¿Confirmar envío?"), Escuchar()]

    def _destino(self) -> str:
        nombre = "-".join(normalizar(self.contacto.nombre)) or "contacto"
        return os.path.join(self.carpeta_audios, f"audio-para-{nombre}.wav")

    def _grabar(self) -> list:
        self.estado = _GRABANDO
        self.ruta = None
        return [Decir(f"Iniciando grabación de audio para {self.contacto.nombre}. Apretá espacio para terminar."),
                GrabarHastaEspacio(self._destino())]

    # ---------------------------------------------------------------- eventos

    def _evento(self, ev: Evento) -> list:
        tipo = (ev.tipo or "").upper()
        n = self._nombre()
        if tipo == "RESULTADO":
            error = (str(ev.error).strip().rstrip(".") if ev.error else "")
            detalle = f": {error}." if error else "."
            if self.estado == _RES_ENVIO:
                que = "mensaje" if self.rutina == MENSAJE else "audio"
                if ev.ok:
                    return self._terminar(f"Listo, {que} enviado a {n}.")
                return self._terminar(f"No pude mandar el {que} a {n}{detalle}")
            if self.estado == _RES_LLAMAR:
                if ev.ok:
                    self.estado = _EN_LLAMADA
                    return [EsperarEspacioDuranteLlamada()]
                return self._terminar(f"No pude llamar a {n}{detalle}")
            if self.estado == _RES_CORTAR:
                if ev.ok:
                    return self._terminar("Llamada terminada.")
                return self._terminar(f"No pude cortar la llamada{detalle}")
            return []
        if tipo == "ESPACIO" and self.estado in (_EN_LLAMADA, _RES_LLAMAR):
            self.estado = _RES_CORTAR
            return [Ejecutar("cortar_llamada", {})]
        if tipo == "GRABACION_LISTA" and self.estado == _GRABANDO:
            self.ruta = ev.ruta or self._destino()
            segundos = float(ev.segundos or 0)
            if segundos < 1:
                self.estado = _REPETIR
                self.fallos_repetir = 0
                self.descartar = self.ruta
                return [Decir("La grabación quedó vacía. ¿La repetimos?"), Escuchar()]
            self.descartar = None
            self.segundos = max(1, int(segundos + 0.5))
            self.estado = _CONFIRMAR
            self.fallos_confirmar = 0
            unidad = "segundo" if self.segundos == 1 else "segundos"
            return [Decir(f"Audio para {n} de {self.segundos} {unidad}. ¿Confirmar envío?"), Escuchar()]
        return []


# ======================================================================================
# Simulación por consola
# ======================================================================================

def resolver_de_ejemplo(nombre: str):
    """Resolver falso para probar: mismo criterio que la API (palabras sin tildes, sin 'grupo/el/la')."""
    agenda = [
        (Contacto("Juaneli", "5491111111111@s.whatsapp.net"), ["Juaneli"]),
        (Contacto("Jaim", "5491122222222@s.whatsapp.net"), ["Jaim"]),
        (Contacto("Paola", "5491133333333@s.whatsapp.net"), ["Paola", "Pao"]),
        (Contacto("Cacho", "5491144444444@s.whatsapp.net"), ["Cacho"]),
        (Contacto("Portería", "5491155555555@s.whatsapp.net"), ["Portería"]),
        (Contacto("Industrial Frigochaco", "120363000000000000@g.us", es_grupo=True), ["Industrial Frigochaco"]),
        (Contacto("Juan Pérez", "5491166666666@s.whatsapp.net"), ["Juan Pérez"]),
        (Contacto("Juan Gómez", "5491177777777@s.whatsapp.net"), ["Juan Gómez"]),
    ]
    vacias = {"grupo", "el", "la", "los", "las", "de", "del", "chat", "al", "a"}

    def pal(s):
        return [w for w in normalizar(s) if w not in vacias]

    buscado = pal(nombre)
    if not buscado:
        return NoEncontrado(nombre)
    exactos = [c for c, ns in agenda if any(pal(n) == buscado for n in ns)]
    candidatos = exactos or [c for c, ns in agenda if any(set(buscado) <= set(pal(n)) for n in ns)]
    if len(candidatos) == 1:
        return candidatos[0]
    if candidatos:
        return Ambiguo(candidatos)
    return NoEncontrado(nombre)


def _mostrar(acciones):
    for a in acciones:
        print("   ->", a)


def _simular():
    print("Simulación de rutinas. Escribí lo que dirías (vacío para salir).")
    print("Eventos: ENTER solo cuando graba/llama = ESPACIO; al grabar te pregunta cuántos segundos.")
    conv = Conversacion(resolver_de_ejemplo, carpeta_audios="audios")
    while True:
        try:
            texto = input("\nVos: ").strip()
        except EOFError:
            return
        if not texto:
            return
        acciones = conv.empezar(texto)
        if acciones is None:
            print("   -> None (no es rutina central: va al LLM)")
            continue
        while True:
            _mostrar(acciones)
            if not acciones or isinstance(acciones[-1], Fin):
                break
            ultima = acciones[-1]
            if isinstance(ultima, Escuchar):
                acciones = conv.paso(input("Vos: "))
            elif isinstance(ultima, Ejecutar):
                print("   (se ejecuta y sale bien)")
                acciones = conv.paso(Evento("RESULTADO", ok=True))
            elif isinstance(ultima, GrabarHastaEspacio):
                s = input("   ¿Cuántos segundos grabaste? ").strip() or "0"
                acciones = conv.paso(Evento("GRABACION_LISTA", ruta=ultima.destino, segundos=float(s)))
            elif isinstance(ultima, EsperarEspacioDuranteLlamada):
                input("   (en llamada; ENTER = ESPACIO para cortar) ")
                acciones = conv.paso(Evento("ESPACIO"))
            else:
                break


if __name__ == "__main__":
    _simular()


# ---------------------------------------------------------------------------------------------------
# Tolerancia a cómo transcribe Whisper (piloto 2026-11-30). Si el texto tal cual no es una rutina:
#  1) "Mandar audio. Acacho." / "Mandar un mensaje. A Jaim.": un punto entre la orden y el nombre, y
#     a veces la "a" pegada al nombre -> se prueba "Mandar audio a <nombre>" (y sin la "a" pegada si
#     así aparece el contacto).
#  2) "Ahí está. Mandar audio.": algo dicho antes del pedido -> se prueba desde cada oración siguiente.
_ORDEN_SUELTA = re.compile(
    r"^(.*?\b(?:mand\w*|envi\w*|grab\w*|escrib\w*)\s+(?:un\s+|una\s+)?"
    r"(?:audio|mensaje(?:\s+de\s+voz)?|nota\s+de\s+voz|mensajito))[\s.,;:!?¡¿]+(?:a\s+|al\s+|para\s+)?(.+)$",
    re.I)
_empezar_tal_cual = Conversacion.empezar


def _empezar_tolerante(self, texto):
    acciones = _empezar_tal_cual(self, texto)
    if acciones is not None or not (texto or "").strip():
        return acciones
    candidatos = []
    m = _ORDEN_SUELTA.search(texto.strip())
    if m:
        orden, resto = m.group(1), m.group(2).strip(" .,;:!?¡¿")
        if resto:
            pegada = re.match(r"(?i)a(\w{3,}.*)$", resto)
            if pegada and not isinstance(self.resolver(resto), Contacto) \
                    and isinstance(self.resolver(pegada.group(1)), Contacto):
                candidatos.append(f"{orden} a {pegada.group(1)}")
            candidatos.append(f"{orden} a {resto}")
    partes = re.split(r"(?<=[.!?])\s+", texto.strip())
    for i in range(1, min(len(partes), 4)):
        candidatos.append(" ".join(partes[i:]))
    for c in candidatos:
        acciones = _empezar_tal_cual(self, c)
        if acciones is not None:
            return acciones
    return None


Conversacion.empezar = _empezar_tolerante