# Genera agente/pruebas/rutinas/variantes.json (generador auxiliar, no es parte del entregable)
import json

SALIDA = r"C:\Users\cacho\Desktop\linkgestion\agente\pruebas\rutinas\variantes.json"

CONTACTOS = [
    {"nombre": "Juaneli", "jid": "5493624000001@s.whatsapp.net", "es_grupo": False, "alias": []},
    {"nombre": "Jaim", "jid": "5493624000002@s.whatsapp.net", "es_grupo": False, "alias": []},
    {"nombre": "Paola", "jid": "5493624000003@s.whatsapp.net", "es_grupo": False, "alias": ["Pao"]},
    {"nombre": "Cacho", "jid": "5493624000004@s.whatsapp.net", "es_grupo": False, "alias": []},
    {"nombre": "Portería", "jid": "5493624000005@s.whatsapp.net", "es_grupo": False, "alias": []},
    {"nombre": "Industrial Frigochaco", "jid": "120363000000000001@g.us", "es_grupo": True, "alias": ["Frigochaco"]},
    {"nombre": "Mantenimiento", "jid": "120363000000000002@g.us", "es_grupo": True, "alias": []},
    {"nombre": "Juan Pérez", "jid": "5493624000006@s.whatsapp.net", "es_grupo": False, "alias": []},
    {"nombre": "Juan Gómez", "jid": "5493624000007@s.whatsapp.net", "es_grupo": False, "alias": []},
]

D = []


def dialogo(id, rutina, tipo, turnos, nota=None, no_ejecuta=False):
    d = {"id": id, "rutina": rutina, "tipo": tipo}
    if nota:
        d["nota"] = nota
    d["turnos"] = turnos
    if no_ejecuta:
        d["no_ejecuta"] = True
    D.append(d)


def T(base, dice=None, ejecuta=None, accion=None):
    if dice:
        base["dice_contiene"] = dice
    if ejecuta:
        base["ejecuta"] = ejecuta
    if accion:
        base["accion"] = accion
    return base


def U(texto, **k):
    return T({"usuario": texto}, **k)


def ESP(**k):
    return T({"evento": "ESPACIO"}, **k)


def GRAB(ruta, seg, **k):
    return T({"evento": "GRABACION_LISTA", "ruta": ruta, "segundos": seg}, **k)


def RES(ok, error=None, **k):
    b = {"evento": "RESULTADO", "ok": ok}
    if error:
        b["error"] = error
    return T(b, **k)


# ---------- textos esperados (normalizados) ----------
QUIEN_MSG = "a quien le queres mandar el mensaje"
QUIEN_LLAMAR = "a quien queres llamar"
QUIEN_AUDIO = "a quien le queres mandar el audio"
CANCEL = "envio cancelado"
AMBIGUO = "a cual juan perez o juan gomez"
NO_ENTENDI = "no te entendi confirmar envio deci si o cancelar"
GRUPO = "no se puede llamar a un grupo"
VACIA = "la grabacion quedo vacia la repetimos"


def pide_msg(n):
    return f"decime que mensaje le queres mandar a {n} o deci cancelar"


def lectura(n, m):
    return [f"el mensaje para {n} dice {m}", "confirmar envio"]


def no_encontre(x):
    return f"no encontre a {x} en tus contactos"


def ej_msg(n, m):
    return {"herramienta": "mandar_mensaje", "argumentos": {"contacto": n, "mensaje": m}}


def ej_llamar(n):
    return {"herramienta": "llamar", "argumentos": {"contacto": n}}


EJ_CORTAR = {"herramienta": "cortar_llamada", "argumentos": {}}


def ej_audio(n, ruta):
    return {"herramienta": "mandar_audio", "argumentos": {"contacto": n, "archivo": ruta}}


def confirmar_msg(n, m, palabra="sí"):
    return U(palabra, ejecuta=ej_msg(n, m), dice=[f"listo mensaje enviado a {n}"], accion="Fin")


def directo_msg(texto, n, m, conf="sí"):
    """Pedido con todo junto: lectura + confirmación + envío."""
    return [U(texto, dice=lectura(n, m), accion="Escuchar"), confirmar_msg(n, m, conf)]


def llamada_desde(texto, n):
    return [U(texto, dice=[f"llamando a {n}"], ejecuta=ej_llamar(n), accion="EsperarEspacioDuranteLlamada"),
            ESP(ejecuta=EJ_CORTAR, dice=["llamada terminada"], accion="Fin")]


def grabando(texto, n):
    return U(texto, dice=[f"iniciando grabacion de audio para {n}", "apreta espacio para terminar"],
             accion="GrabarHastaEspacio")


def audio_completo(n, ruta, seg, conf="sí"):
    return [GRAB(ruta, seg, dice=[f"audio para {n} de {seg} segundos", "confirmar envio"], accion="Escuchar"),
            U(conf, ejecuta=ej_audio(n, ruta), dice=[f"listo audio enviado a {n}"], accion="Fin")]


# =====================================================================
# RUTINA 1: MANDAR MENSAJE
# =====================================================================
R = "mandar_mensaje"

# --- repregunta ---
rep = [
    ("quiero mandar un mensaje", "a Juaneli", "Juaneli", "decile que llego tarde", "llego tarde", "sí", None),
    ("mandar un mensaje", "Jaim", "Jaim", "que revise la planilla de faena antes del mediodía",
     "revise la planilla de faena antes del mediodía", "confirmar", None),
    ("mandale un mensaje", "a Pao", "Paola", "avisale que el pedido llega el viernes",
     "el pedido llega el viernes", "dale", "Pao es alias de Paola: el agente nombra al contacto como lo devuelve el resolver (Paola)."),
    ("Necesito mandar un mensaje.", "A portería.", "Portería", "Decile que el camión de las seis ya salió.",
     "el camión de las seis ya salió", "Mandalo.", None),
    ("quiero mandar un mensaje", "al grupo Industrial Frigochaco", "Industrial Frigochaco",
     "que la cámara de frío está a dos grados bajo cero", "la cámara de frío está a dos grados bajo cero", "okey",
     "A un grupo SÍ se le puede mandar mensaje."),
    ("mandar un mensaje", "al grupo de mantenimiento", "Mantenimiento",
     "que diga que revisen la caldera antes del mediodía", "revisen la caldera antes del mediodía", "de una",
     "Grupo: se puede mandar mensaje. Se saca 'que diga que' del principio."),
    ("quiero mandar un mensaje", "Cacho", "Cacho", "que diga la factura mil novecientos doce está paga",
     "la factura mil novecientos doce está paga", "ok", "'que diga' sin el segundo 'que'."),
    ("mandar un mensaje", "a Jaim", "Jaim", "contestale que no puedo ir", "no puedo ir", "sí",
     "Frontera: el mensaje contiene 'no' pero no es una respuesta de cancelar (no es la frase entera)."),
    ("mandar un mensaje", "a Paola", "Paola", "recordale que el turno de la noche empieza a las veintidós",
     "el turno de la noche empieza a las veintidós", "enviar", None),
]
for i, (t0, t1, n, t2, m, conf, nota) in enumerate(rep, 1):
    dialogo(f"msg_rep_{i:02d}", R, "repregunta", [
        U(t0, dice=[QUIEN_MSG], accion="Escuchar"),
        U(t1, dice=[pide_msg(n)], accion="Escuchar"),
        U(t2, dice=lectura(n, m), accion="Escuchar"),
        confirmar_msg(n, m, conf)], nota)

# con contacto y sin mensaje
rep2 = [
    ("Mandale un mensaje a Juaneli", "Juaneli", "llego tarde", "llego tarde", "si",
     "El mensaje dictado sin palabra de orden queda igual."),
    ("che, mandale un mensajito a Pao", "Paola", "Decile que salgo en cinco minutos.", "salgo en cinco minutos", "Sí.",
     "Frase rioplatense natural con diminutivo 'mensajito'."),
    ("Mandale un mensaje a Cacho.", "Cacho", "Escribile que revise el desposte antes del mediodía.",
     "revise el desposte antes del mediodía", "correcto", None),
    ("Quiero mandarle un mensaje a Jaim", "Jaim", "diciendo que llego en quince minutos", "llego en quince minutos",
     "envialo", "Frontera: 'mandarle' (no está literal en el contrato) con contacto; se saca 'diciendo que'."),
    ("Escribile a Pao.", "Paola", "que el lunes no puedo", "el lunes no puedo", "confirmo",
     "Frontera: palabra de orden + contacto sin mensaje: tiene que preguntar solo el mensaje."),
    ("Mandale un mensaje al grupo de mantenimiento", "Mantenimiento",
     "ponele que el compresor de la cámara dos hace un ruido raro", "el compresor de la cámara dos hace un ruido raro",
     "confirmá", "Grupo (guion9). Se saca 'ponele que'."),
    ("Mandale un mensaje a Juaneli", "Juaneli", "Decile a Juaneli que llego tarde", "llego tarde", "sí",
     "Se saca 'a <contacto>' si se repite al dictar (contrato)."),
    ("Mandale un mensaje a Pao", "Paola", "Decile a Pao que llego tarde", "llego tarde", "dale",
     "Se repite el contacto con el alias (Pao) al dictar: también se saca."),
]
for i, (t0, n, t1, m, conf, nota) in enumerate(rep2, 1):
    dialogo(f"msg_rep_c{i:02d}", R, "repregunta", [
        U(t0, dice=[pide_msg(n)], accion="Escuchar"),
        U(t1, dice=lectura(n, m), accion="Escuchar"),
        confirmar_msg(n, m, conf)], nota)

# --- directas ---
dir_ = [
    ("Decile a Juaneli que llego tarde", "Juaneli", "llego tarde", "sí", "Ejemplo literal del contrato."),
    ("Mandale un mensaje a Juaneli que diga que llego tarde", "Juaneli", "llego tarde", "sí", "Ejemplo literal del contrato."),
    ("Recordale a Pao que el turno empieza a las diez", "Paola", "el turno empieza a las diez", "sí", "Ejemplo literal del contrato."),
    ("Decile a Juaneli que diga que llego tarde", "Juaneli", "llego tarde", "dale", "Ejemplo literal del contrato."),
    ("Respondele a Juaneli que llego a las ocho y media.", "Juaneli", "llego a las ocho y media", "sí", "guion3"),
    ("Escribile a Pao que el pedido llega el viernes.", "Paola", "el pedido llega el viernes", "sí", "guion3"),
    ("Escribile a Jaim que revise la planilla de faena antes del mediodía.", "Jaim",
     "revise la planilla de faena antes del mediodía", "confirmar", "guion3"),
    ("Mandale un mensaje a Pao que diga que salgo en cinco minutos.", "Paola", "salgo en cinco minutos", "sí", "guion3"),
    ("Respondele a portería que el camión de las seis ya salió.", "Portería", "el camión de las seis ya salió", "sí", "guion3"),
    ("Decile a Jaim que llego tarde, salgo de la planta a las siete y cuarenta y cinco.", "Jaim",
     "llego tarde, salgo de la planta a las siete y cuarenta y cinco", "sí",
     "guion4. La coma y el 'a las siete' del medio no se tocan."),
    ("Avisale a portería que el camión del frigorífico trae doscientas treinta medias reses.", "Portería",
     "el camión del frigorífico trae doscientas treinta medias reses", "sí", "guion4"),
    ("Contestale al grupo Industrial Frigochaco que la cámara de frío está a dos grados bajo cero.",
     "Industrial Frigochaco", "la cámara de frío está a dos grados bajo cero", "sí", "guion4. Grupo: sí se puede."),
    ("Mandá un mensaje al grupo de mantenimiento que diga que revisen la caldera antes del mediodía.",
     "Mantenimiento", "revisen la caldera antes del mediodía", "sí", "guion5. Grupo."),
    ("Respondele a Jaim que no, que lo dejamos para el viernes.", "Jaim", "no, que lo dejamos para el viernes", "sí",
     "guion4. Frontera: el mensaje empieza con 'no': NO es cancelar; solo se saca el primer 'que'."),
    ("Contestale a Jaim que sí, que salgo en cinco minutos y llego a la planta antes de las ocho.", "Jaim",
     "sí, que salgo en cinco minutos y llego a la planta antes de las ocho", "dale",
     "guion5. Frontera: el mensaje empieza con 'sí': NO confirma solo; igual hay que leerlo y pedir confirmación."),
    ("Escribile a Pao que el pedido llega el miércoles y que salgo para el depósito a las nueve.", "Paola",
     "el pedido llega el miércoles y que salgo para el depósito a las nueve", "sí",
     "guion5. El 'y que' del medio no se toca (solo se saca del PRINCIPIO)."),
    ("Mandá un mensaje a Pao que diga que llego en diez minutos, salgo de la oficina recién ahora.", "Paola",
     "llego en diez minutos, salgo de la oficina recién ahora", "sí", "guion5"),
    ("Decile a Cacho que la factura mil novecientos doce está paga.", "Cacho", "la factura mil novecientos doce está paga",
     "sí", "guion5"),
    ("Enviale a Paola que salgo en diez minutos.", "Paola", "salgo en diez minutos", "sí", None),
    ("Mandá un mensaje al chat de portería que diga salgo en diez minutos.", "Portería", "salgo en diez minutos", "sí",
     "guion4. Frontera: 'al chat de portería' es el contacto Portería; 'que diga' sin segundo 'que'."),
    ("Ponele a Cacho que mañana no vengo.", "Cacho", "mañana no vengo", "sí", "Palabra de orden 'ponele'."),
    ("Avisale a Juaneli que el mecánico llega el sábado a las diez.", "Juaneli", "el mecánico llega el sábado a las diez",
     "sí", "guion5"),
    ("Recordale a Jaim que mañana llego tarde porque salgo del médico a las diez.", "Jaim",
     "mañana llego tarde porque salgo del médico a las diez", "sí", "guion9"),
    ("Escribile a Juan Pérez que la reunión con el proveedor se pasó para el jueves.", "Juan Pérez",
     "la reunión con el proveedor se pasó para el jueves", "sí", "Nombre y apellido completo: no es ambiguo."),
]
for i, (t0, n, m, conf, nota) in enumerate(dir_, 1):
    dialogo(f"msg_dir_{i:02d}", R, "directa", directo_msg(t0, n, m, conf), nota)

# éxito con RESULTADO explícito
dialogo("msg_dir_res_ok", R, "directa", [
    U("Decile a Cacho que ya llegó el camión", dice=lectura("Cacho", "ya llegó el camión"), accion="Escuchar"),
    U("sí", ejecuta=ej_msg("Cacho", "ya llegó el camión")),
    RES(True, dice=["listo mensaje enviado a cacho"], accion="Fin")],
    "RESULTADO ok=true explícito: después del Ejecutar la rutina espera el resultado y recién ahí dice 'Listo'.")

# --- cancelaciones ---
dialogo("msg_can_quien", R, "cancelacion", [
    U("quiero mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
    U("cancelar", dice=[CANCEL], accion="Fin")], no_ejecuta=True)
dialogo("msg_can_quien_para", R, "cancelacion", [
    U("Mandar un mensaje.", dice=[QUIEN_MSG], accion="Escuchar"),
    U("Pará.", dice=[CANCEL], accion="Fin")], "Whisper: 'Pará.' con tilde y punto.", no_ejecuta=True)
dialogo("msg_can_mensaje", R, "cancelacion", [
    U("Mandale un mensaje a Juaneli", dice=[pide_msg("Juaneli")], accion="Escuchar"),
    U("Cancelá.", dice=[CANCEL], accion="Fin")], no_ejecuta=True)
dialogo("msg_can_mensaje_mulet", R, "cancelacion", [
    U("quiero mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
    U("a Cacho", dice=[pide_msg("Cacho")], accion="Escuchar"),
    U("Este, cancelar.", dice=[CANCEL], accion="Fin")], "Muletilla 'este' antes de cancelar.", no_ejecuta=True)
dialogo("msg_can_confirma_no", R, "cancelacion", [
    U("Decile a Jaim que llego tarde", dice=lectura("Jaim", "llego tarde"), accion="Escuchar"),
    U("no", dice=[CANCEL], accion="Fin")], no_ejecuta=True)
dialogo("msg_can_confirma_nada", R, "cancelacion", [
    U("Escribile a Pao que el pedido llega el viernes", dice=lectura("Paola", "el pedido llega el viernes"), accion="Escuchar"),
    U("Nada, dejá.", dice=[CANCEL], accion="Fin")], "Dos palabras de cancelar juntas.", no_ejecuta=True)
dialogo("msg_can_confirma_cancelar_rep", R, "cancelacion", [
    U("mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
    U("a Paola", dice=[pide_msg("Paola")], accion="Escuchar"),
    U("decile que salgo ahora", dice=lectura("Paola", "salgo ahora"), accion="Escuchar"),
    U("cancelar", dice=[CANCEL], accion="Fin")], no_ejecuta=True)
dialogo("msg_can_ambiguo", R, "cancelacion", [
    U("Decile a Juan que llego tarde", dice=[AMBIGUO], accion="Escuchar"),
    U("cancelar", dice=[CANCEL], accion="Fin")], "Cancelar en la pregunta de contacto ambiguo.", no_ejecuta=True)
dialogo("msg_can_no_encontrado", R, "cancelacion", [
    U("quiero mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
    U("a Ramiro", dice=[no_encontre("Ramiro"), QUIEN_MSG], accion="Escuchar"),
    U("olvidate", dice=[CANCEL], accion="Fin")], "Cancelar después de un contacto no encontrado.", no_ejecuta=True)
dialogo("msg_can_no_entendi", R, "cancelacion", [
    U("Decile a Juaneli que llego tarde", dice=lectura("Juaneli", "llego tarde"), accion="Escuchar"),
    U("qué hora es", dice=[NO_ENTENDI], accion="Escuchar"),
    U("Deja.", dice=[CANCEL], accion="Fin")], "Cancelar después de una confirmación no entendida.", no_ejecuta=True)

# --- errores ---
dialogo("msg_err_noenc_1", R, "error", [
    U("quiero mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
    U("a Ramiro", dice=[no_encontre("Ramiro"), QUIEN_MSG], accion="Escuchar"),
    U("a Juaneli", dice=[pide_msg("Juaneli")], accion="Escuchar"),
    U("decile que llego tarde", dice=lectura("Juaneli", "llego tarde"), accion="Escuchar"),
    confirmar_msg("Juaneli", "llego tarde")], "Contacto no encontrado 1 vez, al segundo intento sí.")
dialogo("msg_err_noenc_2", R, "error", [
    U("mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
    U("a Ramiro", dice=[no_encontre("Ramiro"), QUIEN_MSG], accion="Escuchar"),
    U("a Pirulo", dice=["cancel*"], accion="Fin")], "2 intentos fallidos: cancela.", no_ejecuta=True)
dialogo("msg_err_noenc_2_directa", R, "error", [
    U("Escribile a Ramiro que llego tarde", dice=[no_encontre("Ramiro"), QUIEN_MSG], accion="Escuchar"),
    U("a Pirulo", dice=["cancel*"], accion="Fin")],
    "El primer intento fallido viene en el pedido directo; el segundo cancela.", no_ejecuta=True)
dialogo("msg_err_ambiguo_directa", R, "error", [
    U("Decile a Juan que llego tarde", dice=[AMBIGUO], accion="Escuchar"),
    U("Juan Gómez", dice=lectura("Juan Gómez", "llego tarde"), accion="Escuchar"),
    confirmar_msg("Juan Gómez", "llego tarde")],
    "Ambiguo en pedido directo: al elegir, el mensaje ya dictado se conserva (no se vuelve a preguntar).")
dialogo("msg_err_ambiguo_rep", R, "error", [
    U("quiero mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
    U("a Juan", dice=[AMBIGUO], accion="Escuchar"),
    U("Pérez", dice=[pide_msg("Juan Pérez")], accion="Escuchar"),
    U("que mañana no hay turno", dice=lectura("Juan Pérez", "mañana no hay turno"), accion="Escuchar"),
    confirmar_msg("Juan Pérez", "mañana no hay turno")], "Ambiguo respondido solo con el apellido.")
dialogo("msg_err_noentendi_1", R, "error", [
    U("Decile a Juaneli que llego tarde", dice=lectura("Juaneli", "llego tarde"), accion="Escuchar"),
    U("qué hora es", dice=[NO_ENTENDI], accion="Escuchar"),
    confirmar_msg("Juaneli", "llego tarde")])
dialogo("msg_err_noentendi_2", R, "error", [
    U("Avisale a Cacho que revise el desposte", dice=lectura("Cacho", "revise el desposte"), accion="Escuchar"),
    U("eh, no sé", dice=[NO_ENTENDI], accion="Escuchar"),
    U("pará que lo pienso", dice=[NO_ENTENDI], accion="Escuchar"),
    confirmar_msg("Cacho", "revise el desposte", "sí")],
    "2 no entendidos y después sí. Frontera: 'no sé' y 'pará que lo pienso' tienen palabras de cancelar pero no son solo eso.")
dialogo("msg_err_noentendi_3", R, "error", [
    U("Decile a Jaim que llego tarde", dice=lectura("Jaim", "llego tarde"), accion="Escuchar"),
    U("mañana", dice=[NO_ENTENDI], accion="Escuchar"),
    U("el martes", dice=[NO_ENTENDI], accion="Escuchar"),
    U("qué cosa", dice=["cancel*"], accion="Fin")], "A la tercera respuesta no entendida, cancela.", no_ejecuta=True)
dialogo("msg_err_resultado", R, "error", [
    U("Decile a Juaneli que llego tarde", dice=lectura("Juaneli", "llego tarde"), accion="Escuchar"),
    U("sí", ejecuta=ej_msg("Juaneli", "llego tarde")),
    RES(False, "WhatsApp no responde", dice=["whatsapp no responde"], accion="Fin")],
    "Si /ejecutar falla, la rutina dice el error.")

# --- whisper ---
wh = [
    ("msg_wh_01", [U("Quiero mandar un mensaje.", dice=[QUIEN_MSG], accion="Escuchar"),
                   U("Eh, a Juaneli.", dice=[pide_msg("Juaneli")], accion="Escuchar"),
                   U("Decile que llego tarde.", dice=lectura("Juaneli", "llego tarde"), accion="Escuchar"),
                   confirmar_msg("Juaneli", "llego tarde", "Sí.")], "Mayúsculas, punto final y muletilla 'Eh,'."),
    ("msg_wh_02", [U("Mandar un mensaje.", dice=[QUIEN_MSG], accion="Escuchar"),
                   U("Em, a Pao.", dice=[pide_msg("Paola")], accion="Escuchar"),
                   U("Que diga que salgo en cinco.", dice=lectura("Paola", "salgo en cinco"), accion="Escuchar"),
                   confirmar_msg("Paola", "salgo en cinco", "si")], "'si' sin tilde."),
    ("msg_wh_03", directo_msg("Decile, a Juaneli, que llego tarde.", "Juaneli", "llego tarde", "Sí."), "Comas raras."),
    ("msg_wh_04", directo_msg("Mandale un mensaje a Cacho, que diga que revise el desposte.", "Cacho",
                              "revise el desposte", "Dale."), "Coma antes de 'que diga que'."),
    ("msg_wh_05", [U("Mandale un mensaje a Jaim.", dice=[pide_msg("Jaim")], accion="Escuchar"),
                   U("Decile, que llego en diez minutos.", dice=lectura("Jaim", "llego en diez minutos"), accion="Escuchar"),
                   confirmar_msg("Jaim", "llego en diez minutos", "Eh, sí.")], "Coma después de la palabra de orden; 'Eh, sí.'"),
    ("msg_wh_06", directo_msg("Decí a Pao que ya salgo.", "Paola", "ya salgo"), "Palabra de orden 'decí'."),
    ("msg_wh_07", directo_msg("Deci a Juaneli que llego tarde", "Juaneli", "llego tarde", "si"), "'deci' sin tilde."),
    ("msg_wh_08", directo_msg("Decirle a Jaim que llego tarde.", "Jaim", "llego tarde", "Confirmar."), "'decirle'."),
    ("msg_wh_09", directo_msg("Decíle a Cacho que mañana no hay faena.", "Cacho", "mañana no hay faena"), "'decíle' con tilde rara."),
    ("msg_wh_10", directo_msg("Mandále a Paola que salgo ahora.", "Paola", "salgo ahora", "Mandálo."), "'mandále' y 'mandálo'."),
    ("msg_wh_11", directo_msg("Envíale a Cacho que ya llegó el camión.", "Cacho", "ya llegó el camión", "Envialo."), "'envíale'."),
    ("msg_wh_12", directo_msg("Enviá un mensaje a portería que diga que abran el portón.", "Portería",
                              "abran el portón", "OK."), "'enviá un mensaje ... que diga que'."),
    ("msg_wh_13", directo_msg("Respondele a Pao diciendo que llego a las nueve.", "Paola", "llego a las nueve",
                              "Okey."), "'diciendo que'."),
    ("msg_wh_14", directo_msg("Mandá un mensaje a Juaneli diciendo que la reunión se pasó para el jueves.", "Juaneli",
                              "la reunión se pasó para el jueves", "De una."), "'mandá un mensaje ... diciendo que'."),
    ("msg_wh_15", directo_msg("Escribile al grupo industrial Frigochaco, que el camión trae ciento ochenta medias reses.",
                              "Industrial Frigochaco", "el camión trae ciento ochenta medias reses", "Correcto."),
     "guion5 con coma rara y minúscula en el nombre del grupo."),
    ("msg_wh_16", [U("Mandale un mensaje a Pao", dice=[pide_msg("Paola")], accion="Escuchar"),
                   U("Que el pedido llega el viernes.", dice=lectura("Paola", "el pedido llega el viernes"), accion="Escuchar"),
                   confirmar_msg("Paola", "el pedido llega el viernes", "Okey.")], None),
    ("msg_wh_17", directo_msg("Decile a Jaim que llego tarde", "Jaim", "llego tarde", "Sí, dale."),
     "Frontera: confirmación con dos palabras de 'sí' juntas ('Sí, dale.')."),
    ("msg_wh_18", [U("quiero mandar un mensaje", dice=[QUIEN_MSG], accion="Escuchar"),
                   U("A Juan.", dice=[AMBIGUO], accion="Escuchar"),
                   U("Eh, Juan Gómez.", dice=[pide_msg("Juan Gómez")], accion="Escuchar"),
                   U("que llego tarde", dice=lectura("Juan Gómez", "llego tarde"), accion="Escuchar"),
                   confirmar_msg("Juan Gómez", "llego tarde", "sí")], "Ambiguo con muletilla y punto."),
    ("msg_wh_19", directo_msg("Contestale a Cacho que mañana no vengo.", "Cacho", "mañana no vengo", "Confirmá."), None),
    ("msg_wh_20", directo_msg("Avisale a portería que diga que el camión de las siete llega con veinte minutos de retraso.",
                              "Portería", "el camión de las siete llega con veinte minutos de retraso"),
     "Palabra de orden + 'que diga que'."),
    ("msg_wh_21", directo_msg("Eh, decile a Juaneli que llego tarde.", "Juaneli", "llego tarde"),
     "Muletilla al principio del pedido: se ignora al reconocer la rutina."),
    ("msg_wh_22", [U("Mandale un mensaje a Juaneli", dice=[pide_msg("Juaneli")], accion="Escuchar"),
                   U("Decile a Juaneli, que diga que llego tarde.", dice=lectura("Juaneli", "llego tarde"), accion="Escuchar"),
                   confirmar_msg("Juaneli", "llego tarde", "sí")], "Contacto repetido con coma y 'que diga que'."),
]
for id_, turnos, nota in wh:
    dialogo(id_, R, "whisper", turnos, nota)

# =====================================================================
# RUTINA 2: LLAMADA
# =====================================================================
R = "llamada"
for i, (t0, t1, n, nota) in enumerate([
    ("Quiero hacer una llamada", "a Jaim", "Jaim", "Ejemplo literal del contrato."),
    ("hacer una llamada", "Cacho", "Cacho", None),
    ("Necesito hacer una llamada", "a Pao", "Paola", "Alias Pao."),
    ("quiero hacer una llamada", "a Juan Pérez", "Juan Pérez", None),
], 1):
    dialogo(f"lla_rep_{i:02d}", R, "repregunta",
            [U(t0, dice=[QUIEN_LLAMAR], accion="Escuchar")] + llamada_desde(t1, n), nota)

for i, (t0, n, nota) in enumerate([
    ("Llamá a Jaim", "Jaim", "Ejemplo literal del contrato."),
    ("Llamalo a Jaim", "Jaim", "Ejemplo literal del contrato."),
    ("Quiero llamar a Jaim", "Jaim", "Ejemplo literal del contrato."),
    ("necesito llamar a Jaim", "Jaim", "Rioplatense natural."),
    ("Llamá a Juaneli.", "Juaneli", "guion5"),
    ("Llamá a Cacho.", "Cacho", None),
    ("Che, llamá a portería.", "Portería", None),
    ("Quiero llamar a Paola.", "Paola", None),
    ("Llamá a Juan Gómez", "Juan Gómez", None),
    ("Llamá a Pao", "Paola", "Alias."),
], 1):
    dialogo(f"lla_dir_{i:02d}", R, "directa", llamada_desde(t0, n), nota)

dialogo("lla_can_quien", R, "cancelacion", [
    U("Quiero hacer una llamada", dice=[QUIEN_LLAMAR], accion="Escuchar"),
    U("cancelar", dice=["cancel*"], accion="Fin")],
    "El contrato no fija el texto de cancelación de la llamada: se pide solo que diga algo con 'cancel...' (fragmento 'cancel*').", no_ejecuta=True)
dialogo("lla_can_quien_no", R, "cancelacion", [
    U("hacer una llamada", dice=[QUIEN_LLAMAR], accion="Escuchar"),
    U("No.", dice=["cancel*"], accion="Fin")], no_ejecuta=True)
dialogo("lla_can_ambiguo", R, "cancelacion", [
    U("Llamá a Juan", dice=[AMBIGUO], accion="Escuchar"),
    U("Cancelá.", dice=["cancel*"], accion="Fin")], no_ejecuta=True)
dialogo("lla_can_noenc", R, "cancelacion", [
    U("Llamá a Ramiro", dice=[no_encontre("Ramiro")], accion="Escuchar"),
    U("dejá", dice=["cancel*"], accion="Fin")], no_ejecuta=True)

dialogo("lla_err_grupo_dir", R, "error", [
    U("Llamá al grupo de mantenimiento.", dice=[GRUPO], accion=["Fin", "Escuchar"])],
    "No se puede llamar a un grupo. El contrato no dice si después termina o vuelve a preguntar: se aceptan las dos.",
    no_ejecuta=True)
dialogo("lla_err_grupo_rep", R, "error", [
    U("Quiero hacer una llamada", dice=[QUIEN_LLAMAR], accion="Escuchar"),
    U("al grupo Industrial Frigochaco", dice=[GRUPO], accion=["Fin", "Escuchar"])],
    "Grupo elegido en la repregunta.", no_ejecuta=True)
dialogo("lla_err_grupo_frigochaco", R, "error", [
    U("Llamá a Frigochaco", dice=[GRUPO], accion=["Fin", "Escuchar"])],
    "El alias de un grupo también es grupo.", no_ejecuta=True)
dialogo("lla_err_noenc_1", R, "error", [
    U("Llamá a Ramiro", dice=[no_encontre("Ramiro")], accion="Escuchar")] + llamada_desde("a Jaim", "Jaim"),
    "No encontrado 1 vez (el contrato lo define en la rutina 1; se espera lo mismo acá).")
dialogo("lla_err_noenc_2", R, "error", [
    U("Quiero hacer una llamada", dice=[QUIEN_LLAMAR], accion="Escuchar"),
    U("a Ramiro", dice=[no_encontre("Ramiro")], accion="Escuchar"),
    U("a Pirulo", dice=["cancel*"], accion="Fin")], "2 intentos fallidos: cancela.", no_ejecuta=True)
dialogo("lla_err_ambiguo", R, "error", [
    U("Llamá a Juan", dice=[AMBIGUO], accion="Escuchar")] + llamada_desde("Juan Gómez", "Juan Gómez"))
dialogo("lla_err_resultado", R, "error", [
    U("Llamá a Jaim", dice=["llamando a jaim"], ejecuta=ej_llamar("Jaim")),
    RES(False, "No se pudo conectar la llamada", dice=["no se pudo conectar la llamada"], accion="Fin")],
    "La llamada falla: dice el error y termina.")

for i, (turnos, nota) in enumerate([
    (llamada_desde("Llamá a Jaim.", "Jaim"), "Punto final."),
    (llamada_desde("Eh, llamá a Cacho.", "Cacho"), "Muletilla al principio."),
    ([U("Quiero hacer una llamada.", dice=[QUIEN_LLAMAR], accion="Escuchar")] + llamada_desde("Este, a Pao.", "Paola"),
     "Muletilla 'este' y alias."),
    ([U("Hacer una llamada", dice=[QUIEN_LLAMAR], accion="Escuchar")] + llamada_desde("Eh, a Juaneli.", "Juaneli"),
     "Ejemplo de Whisper del contrato."),
    (llamada_desde("Llama a portería", "Portería"), "'Llama' sin tilde."),
    ([U("Llamá a Juan.", dice=[AMBIGUO], accion="Escuchar")] + llamada_desde("Eh, Pérez.", "Juan Pérez"),
     "Ambiguo respondido con muletilla y apellido."),
    (llamada_desde("Che, necesito llamar a Jaim.", "Jaim"), None),
], 1):
    dialogo(f"lla_wh_{i:02d}", R, "whisper", turnos, nota)

# =====================================================================
# RUTINA 3: MANDAR AUDIO
# =====================================================================
R = "mandar_audio"
k = 0


def ruta():
    global k
    k += 1
    return "{tmp}/audio_%02d.ogg" % k


for i, (t0, t1, n, seg, conf, nota) in enumerate([
    ("quiero mandar un audio", "a Paola", "Paola", 12, "sí", "Ejemplo literal del contrato."),
    ("mandar un audio", "a Cacho", "Cacho", 7, "dale", None),
    ("Quiero mandar un audio.", "A portería.", "Portería", 5, "Sí.", None),
    ("mandar un audio", "al grupo de mantenimiento", "Mantenimiento", 20, "confirmar", "A un grupo SÍ se le puede mandar audio."),
    ("Necesito mandar un audio", "Eh, a Juaneli.", "Juaneli", 9, "si", None),
    ("quiero mandar un audio", "al grupo Industrial Frigochaco", "Industrial Frigochaco", 15, "ok", "Grupo."),
], 1):
    r = ruta()
    dialogo(f"aud_rep_{i:02d}", R, "repregunta",
            [U(t0, dice=[QUIEN_AUDIO], accion="Escuchar"), grabando(t1, n)] + audio_completo(n, r, seg, conf), nota)

for i, (t0, n, seg, conf, nota) in enumerate([
    ("Mandale un audio a Paola", "Paola", 12, "sí", "Ejemplo literal del contrato."),
    ("grabale un audio a Paola", "Paola", 10, "sí", "Rioplatense: 'grabale'."),
    ("Mandá un audio a portería.", "Portería", 6, "sí", None),
    ("Mandale un audio al grupo Industrial Frigochaco.", "Industrial Frigochaco", 30, "sí", "Grupo."),
    ("Che, mandale un audio a Jaim.", "Jaim", 4, "mandalo", None),
    ("Quiero mandarle un audio a Cacho.", "Cacho", 8, "sí", "Frontera: 'mandarle'."),
    ("Mandale un audio a Pao", "Paola", 11, "envialo", "Alias."),
    ("Enviale un audio a Juaneli", "Juaneli", 3, "sí", None),
    ("Mandale un audio al grupo de mantenimiento", "Mantenimiento", 25, "sí", "Grupo."),
], 1):
    r = ruta()
    dialogo(f"aud_dir_{i:02d}", R, "directa", [grabando(t0, n)] + audio_completo(n, r, seg, conf), nota)

r = ruta()
dialogo("aud_dir_res_ok", R, "directa", [
    grabando("Mandale un audio a Cacho", "Cacho"),
    GRAB(r, 6, dice=["audio para cacho de 6 segundos", "confirmar envio"], accion="Escuchar"),
    U("sí", ejecuta=ej_audio("Cacho", r)),
    RES(True, dice=["listo audio enviado a cacho"], accion="Fin")], "RESULTADO ok=true explícito.")

dialogo("aud_can_quien", R, "cancelacion", [
    U("quiero mandar un audio", dice=[QUIEN_AUDIO], accion="Escuchar"),
    U("cancelar", dice=["cancel*"], accion="Fin")], no_ejecuta=True)
r = ruta()
dialogo("aud_can_confirma", R, "cancelacion", [
    grabando("Mandale un audio a Paola", "Paola"),
    GRAB(r, 12, dice=["audio para paola de 12 segundos"], accion="Escuchar"),
    U("cancelar", dice=[CANCEL], accion="Fin")], "Ejemplo literal del contrato.", no_ejecuta=True)
r = ruta()
dialogo("aud_can_confirma_no", R, "cancelacion", [
    grabando("Mandale un audio a Cacho", "Cacho"),
    GRAB(r, 5, dice=["audio para cacho de 5 segundos"], accion="Escuchar"),
    U("No.", dice=[CANCEL], accion="Fin")], no_ejecuta=True)
r = ruta()
dialogo("aud_can_vacia_no", R, "cancelacion", [
    grabando("Mandale un audio a Jaim", "Jaim"),
    GRAB(r, 0.4, dice=[VACIA], accion="Escuchar"),
    U("no", dice=["cancel*"], accion="Fin")], "Grabación vacía y no se repite.", no_ejecuta=True)
dialogo("aud_can_ambiguo", R, "cancelacion", [
    U("Mandale un audio a Juan", dice=[AMBIGUO], accion="Escuchar"),
    U("cancelar", dice=["cancel*"], accion="Fin")], no_ejecuta=True)
r = ruta()
dialogo("aud_can_olvidate", R, "cancelacion", [
    U("mandar un audio", dice=[QUIEN_AUDIO], accion="Escuchar"),
    grabando("a Pao", "Paola"),
    GRAB(r, 14, dice=["audio para paola de 14 segundos"], accion="Escuchar"),
    U("Olvidate.", dice=[CANCEL], accion="Fin")], no_ejecuta=True)

r1, r2 = ruta(), ruta()
dialogo("aud_err_vacia_repite", R, "error", [
    grabando("Mandale un audio a Paola", "Paola"),
    GRAB(r1, 0.4, dice=[VACIA], accion="Escuchar"),
    U("sí", accion="GrabarHastaEspacio")] + audio_completo("Paola", r2, 8),
    "Grabación de menos de 1 s: se repite y se manda la SEGUNDA grabación.")
r1, r2 = ruta(), ruta()
dialogo("aud_err_vacia_cero", R, "error", [
    U("quiero mandar un audio", dice=[QUIEN_AUDIO], accion="Escuchar"),
    grabando("a Cacho", "Cacho"),
    GRAB(r1, 0, dice=[VACIA], accion="Escuchar"),
    U("dale", accion="GrabarHastaEspacio")] + audio_completo("Cacho", r2, 6), "Grabación de 0 s.")
r = ruta()
dialogo("aud_err_noenc_1", R, "error", [
    U("Mandale un audio a Ramiro", dice=[no_encontre("Ramiro")], accion="Escuchar"),
    grabando("a Paola", "Paola")] + audio_completo("Paola", r, 12), "No encontrado 1 vez.")
dialogo("aud_err_noenc_2", R, "error", [
    U("quiero mandar un audio", dice=[QUIEN_AUDIO], accion="Escuchar"),
    U("a Ramiro", dice=[no_encontre("Ramiro")], accion="Escuchar"),
    U("a Pirulo", dice=["cancel*"], accion="Fin")], "2 intentos fallidos: cancela.", no_ejecuta=True)
r = ruta()
dialogo("aud_err_ambiguo", R, "error", [
    U("Mandale un audio a Juan", dice=[AMBIGUO], accion="Escuchar"),
    grabando("Juan Pérez", "Juan Pérez")] + audio_completo("Juan Pérez", r, 10))
r = ruta()
dialogo("aud_err_noentendi", R, "error", [
    grabando("Mandale un audio a Paola", "Paola"),
    GRAB(r, 12, dice=["audio para paola de 12 segundos"], accion="Escuchar"),
    U("cuánto dura", dice=[NO_ENTENDI], accion="Escuchar"),
    U("sí", ejecuta=ej_audio("Paola", r), dice=["listo audio enviado a paola"], accion="Fin")],
    "Confirmación no entendida en el audio: mismo texto que en el mensaje.")
r = ruta()
dialogo("aud_err_resultado", R, "error", [
    grabando("Mandale un audio a Jaim", "Jaim"),
    GRAB(r, 9, dice=["audio para jaim de 9 segundos"], accion="Escuchar"),
    U("sí", ejecuta=ej_audio("Jaim", r)),
    RES(False, "El archivo es muy grande", dice=["el archivo es muy grande"], accion="Fin")])

for i, (t0, n, seg, conf, nota) in enumerate([
    ("Grabale un audio a Paola.", "Paola", 12, "Sí.", "Mayúscula y punto."),
    ("Mandale un audio, a Pao.", "Paola", 7, "Okey.", "Coma rara y alias."),
    ("Mandá un audio a Jaim.", "Jaim", 5, "De una.", None),
    ("Eh, mandale un audio a Cacho.", "Cacho", 13, "Eh, sí.", "Muletillas."),
    ("Mandale un audio a portería", "Portería", 4, "Correcto.", None),
], 1):
    r = ruta()
    dialogo(f"aud_wh_{i:02d}", R, "whisper", [grabando(t0, n)] + audio_completo(n, r, seg, conf), nota)
r1, r2 = ruta(), ruta()
dialogo("aud_wh_vacia", R, "whisper", [
    grabando("Mandale un audio a Juaneli.", "Juaneli"),
    GRAB(r1, 0.8, dice=[VACIA], accion="Escuchar"),
    U("Sí.", accion="GrabarHastaEspacio")] + audio_completo("Juaneli", r2, 10, "Sí."),
    "Grabación de 0,8 s con 'Sí.' de Whisper.")

# =====================================================================
# NO ES RUTINA
# =====================================================================
NO = [
    ("Leeme el último mensaje de Juaneli.", "guion3: leer mensajes."),
    ("Leeme los mensajes nuevos de portería.", "guion5: leer mensajes."),
    ("Mostrame los últimos mensajes.", "Últimos mensajes."),
    ("Leeme el último audio del grupo de mantenimiento.", "guion4: reproducir audio."),
    ("Reproducí el último audio de Paola.", "Reproducir audio."),
    ("Qué audios tengo sin escuchar del grupo de faena?", "guion3: listar audios."),
    ("Pasame el último audio que me mandó Cacho.", "guion5. Frontera: tiene 'audio' y 'mandó' pero es pedir un audio."),
    ("Pasame el audio que le mandé al proveedor.", "guion4. Frontera: 'audio' + 'mandé'."),
    ("Buscá el mensaje donde Martín me pasó la dirección del taller mecánico.", "guion9: buscar."),
    ("Buscá el audio de Paola de ayer y reenviale a Juaneli.", "guion3: buscar y reenviar."),
    ("Reenviale al grupo Industrial Frigochaco la foto del camión.",
     "guion3. Frontera: 'reenviale' contiene 'enviale' pero es reenviar."),
    ("Reenviale a Paola la planilla de faena del lunes.", "guion4. Frontera: 'reenviale'."),
    ("Marcá como leídos los mensajes de portería.", "guion3: marcar leído."),
    ("Borrá el mensaje que le mandé a Jaim.", "guion3. Frontera: 'mensaje' + 'mandé a Jaim' pero es borrar."),
    ("Borrá el último audio que le mandé a portería.", "guion5. Frontera: borrar audio."),
    ("Silenciá el chat de Cacho hasta mañana.", "guion3: silenciar."),
    ("Fijate si Pao me mandó el remito de la factura mil quinientos dos.", "guion4. Frontera: 'mandó'."),
    ("Fijate qué me contestó Juaneli sobre el remito.", "guion5. Frontera: 'contestó' no es 'contestale'."),
    ("Recordame a las cuatro que tengo que llamar a Juaneli.",
     "guion3. Frontera: es un recordatorio para mí ('recordame', no 'recordale') aunque diga 'llamar a Juaneli'."),
    ("Recordame mañana a las siete menos cuarto que tengo que llamar al frigorífico.", "guion5. Frontera: recordatorio."),
    ("Gracias, eso es todo por hoy.", "guion5/guion9: despedida."),
    ("Ahora te dicto una nota para mí.", "guion9: nota personal."),
    ("Cortá la llamada.", "guion5. Frontera: cortar fuera de una llamada en curso no arranca ninguna rutina."),
    ("Leeme los mensajes que llegaron esta mañana.", "guion9: leer mensajes."),
]
for i, (t, nota) in enumerate(NO, 1):
    dialogo(f"no_{i:02d}", "no_es_rutina", "directa", [{"usuario": t, "devuelve_none": True}], nota, no_ejecuta=True)

doc = {
    "descripcion": "Variantes de las rutinas centrales (agente/voz/CONTRATO_RUTINAS.md). Las corre probar_rutinas.py. "
                   "Cada turno lleva lo esperado: dice_contiene (fragmentos normalizados; con * al final = prefijo de palabra: minúsculas, sin tildes ni "
                   "puntuación; los números se comparan en palabras), ejecuta (mensaje exacto salvo mayúscula inicial y "
                   "puntuación final; contacto = nombre o jid del contacto), accion (la última acción del turno; puede "
                   "ser una lista de alternativas) y devuelve_none (empezar() tiene que devolver None). Si el turno "
                   "termina en Ejecutar y el siguiente turno no es un RESULTADO, el probador manda RESULTADO ok=true "
                   "solo y junta lo que devuelve en el mismo turno. {tmp} en una ruta es una carpeta temporal donde el "
                   "probador crea el archivo de la grabación.",
    "contactos": CONTACTOS,
    "dialogos": D,
}
with open(SALIDA, "w", encoding="utf-8") as f:
    json.dump(doc, f, ensure_ascii=False, indent=1)
from collections import Counter
print(len(D), Counter((d["rutina"], d["tipo"]) for d in D))
ids = [d["id"] for d in D]
assert len(ids) == len(set(ids))
