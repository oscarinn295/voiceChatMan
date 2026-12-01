"""
herramientas.py - la lista de herramientas que se le dan al LLM (formato tool calling de Ollama/OpenAI).

Es la MISMA lista que usa llm/pruebas/diagnostico_toolcalling.py (si se cambia acá, cambiarla allá,
o mejor: que el diagnóstico la pida a GET /herramientas).
"""


def herramienta(nombre, _desc, **params):
    props = {p: {"type": "string", "description": d} for p, d in params.items()}
    return {"type": "function", "function": {"name": nombre, "description": _desc,
            "parameters": {"type": "object", "properties": props, "required": list(params)[:1]}}}


C = "nombre del contacto o grupo"
HERRAMIENTAS = [
    herramienta("mandar_mensaje", "Manda un mensaje de texto a UN contacto o grupo (decile, escribile, avisale, recordale, mandale un mensaje)",
                contacto=C, mensaje="texto a mandar, con las palabras del usuario"),
    herramienta("mandar_audio", "Manda un mensaje de voz", contacto=C, mensaje="lo que tiene que decir el audio"),
    herramienta("responder", "Responde al último mensaje de un chat (respondele, contestale)", contacto=C,
                mensaje="texto de la respuesta"),
    herramienta("leer_mensajes", "Lee en voz alta los mensajes NUEVOS (sin leer)", contacto=C + " (vacío = todos los chats)",
                filtro="cuáles: nuevos, de esta mañana..."),
    herramienta("ultimos_mensajes", "Lee en voz alta los últimos mensajes de un chat (leídos o no)", contacto=C,
                cantidad="cuántos (por defecto 5)"),
    herramienta("listar_audios", "Dice en voz alta la lista de audios de un chat (de quién, cuándo, cuánto duran)",
                contacto=C, cantidad="cuántos (por defecto 10)"),
    herramienta("reproducir_audio", "Reproduce por los parlantes un audio de un chat", contacto=C,
                cual="cuál: el último, el anteúltimo, el número de la lista, el de ayer..."),
    herramienta("reenviar", "Reenvía un mensaje, audio, foto o archivo a alguien", contacto="a quién se reenvía",
                que="qué se reenvía"),
    herramienta("llamar", "Hace una llamada", contacto=C),
    herramienta("cortar_llamada", "Corta la llamada en curso"),
    herramienta("marcar_leido", "Marca como leídos los mensajes de un chat", contacto=C),
    herramienta("buscar_mensaje", "Busca un mensaje, audio o archivo", contacto="de quién (si se sabe)",
                descripcion="qué se busca"),
    herramienta("borrar_mensaje", "Borra un mensaje enviado", contacto="a quién se le mandó (si se sabe)",
                descripcion="cuál"),
    herramienta("terminar", "El usuario se despide o termina"),
]
NOMBRES = [h["function"]["name"] for h in HERRAMIENTAS]
# Por ahora SOLO acciones de WhatsApp: "silenciar" y "recordar" se sacaron a propósito (14 herramientas).
# Herramientas que mandan algo a otra persona: pasan por los límites anti-envío-masivo
ENVIOS = {"mandar_mensaje", "mandar_audio", "responder", "reenviar"}
