# Contrato de las rutinas centrales (lo comparten rutinas.py, sus pruebas y agente.exe)

Las 3 rutinas centrales NO dependen del LLM: son diálogos fijos (máquina de estados), deterministas.
Si el texto transcripto encaja en una rutina, se resuelve acá. Si no encaja, pasa al LLM local
(/pedido); si el LLM falla, al respaldo de Claude (auditor).

## Orden en agente.exe para cada pedido
1. `rutinas.Conversacion.empezar(texto)`. Si devuelve `None`, no es una rutina central: va a /pedido.
2. Si devuelve acciones, el agente las ejecuta en orden y le pasa cada respuesta del usuario (o cada
   evento) a `conv.paso(entrada)`, hasta recibir `Fin`.

## API del módulo `agente/voz/rutinas.py` (Python puro, sin E/S: todo se prueba sin micrófono)
```python
conv = Conversacion(resolver)          # resolver(nombre) -> Contacto | Ambiguo([...]) | NoEncontrado(nombre)
acciones = conv.empezar(texto)         # None si no es rutina central; si no, list[Accion]
acciones = conv.paso(entrada)          # entrada: str (lo que dijo el usuario, ya transcripto)
                                       #          o un evento: Evento("ESPACIO") | Evento("GRABACION_LISTA", ruta=..., segundos=...)
```
Contacto: `Contacto(nombre, jid, es_grupo)`.

Acciones (dataclasses):
- `Decir(texto)`: decirlo en voz.
- `Escuchar()`: esperar ESPACIO, decir "te escucho", grabar y transcribir; después llamar a `paso(texto)`.
- `Ejecutar(herramienta, argumentos)`: POST /ejecutar con `confirmado=true` (la rutina ya confirmó por voz).
  El agente devuelve el resultado con `paso(Evento("RESULTADO", ok=..., error=...))`. Si falla, la rutina dice el error.
- `GrabarHastaEspacio(destino)`: graba el micrófono hasta que se presione ESPACIO; después
  `paso(Evento("GRABACION_LISTA", ruta, segundos))`.
- `EsperarEspacioDuranteLlamada()`: durante la llamada, ESPACIO = cortar; el agente llama a `paso(Evento("ESPACIO"))`.
- `Fin()`: termina la rutina; se vuelve a esperar ESPACIO.

## Rutina 1: mandar mensaje
| Usuario | Agente |
|---|---|
| "quiero mandar un mensaje" / "mandar un mensaje" / "mandale un mensaje" | "¿A quién le querés mandar el mensaje?" |
| "a Juaneli" | "Decime qué mensaje le querés mandar a Juaneli, o decí cancelar." |
| "decile que llego tarde" | "El mensaje para Juaneli dice: llego tarde. ¿Confirmar envío?" |
| "sí" / "confirmar" / "dale" / "mandalo" | Ejecutar mandar_mensaje(contacto=Juaneli, mensaje="Llego tarde") → "Listo, mensaje enviado a Juaneli." |
| "cancelar" / "no" | "Envío cancelado." |

- Al dictar el mensaje se sacan del PRINCIPIO las palabras de orden y su "que", sin tocar el resto:
  deci, decí, decile, decíle, decirle, mandale, mandá, mandále, mandar, enviale, enviá, envíale, respondele,
  contestale, recordale, avisale, escribile, ponele, poné, más "que", "que diga", "que diga que",
  "diciendo", "diciendo que" y "a <contacto>" si se repite. Ejemplo: "Decile a Juaneli que diga que
  llego tarde" → "llego tarde".
- SIEMPRE se lee el mensaje final en voz alta y se pide "¿Confirmar envío?" antes de mandar.
- Instrucción directa con todo junto ("Decile a Juaneli que llego tarde", "Mandale un mensaje a Juaneli
  que diga que llego tarde", "Recordale a Pao que el turno empieza a las diez"): saltea las preguntas
  que ya están respondidas y va directo a la lectura y la confirmación.
- Con contacto y sin mensaje ("Mandale un mensaje a Juaneli"): pregunta solo el mensaje.
- "cancelar" en CUALQUIER paso cancela todo.
- Contacto no encontrado: "No encontré a X en tus contactos. ¿A quién le querés mandar el mensaje?"
  (después de 2 intentos fallidos, cancela). Ambiguo: "¿A cuál? Juan Pérez o Juan Gómez." y espera la
  respuesta.
- Respuesta de confirmación que no se entiende: "No te entendí. ¿Confirmar envío? Decí sí o cancelar."
  (2 veces; a la tercera, cancela).

## Rutina 2: llamada
| Usuario | Agente |
|---|---|
| "quiero hacer una llamada" / "hacer una llamada" | "¿A quién querés llamar?" |
| "a Jaim" | "Llamando a Jaim." → Ejecutar llamar(contacto=Jaim) → EsperarEspacioDuranteLlamada |
| (ESPACIO durante la llamada) | Ejecutar cortar_llamada() → "Llamada terminada." → Fin |
- Directa: "Llamá a Jaim" / "Llamalo a Jaim" / "Quiero llamar a Jaim" → "Llamando a Jaim." de entrada.
- La llamada NO pide confirmación (se puede cortar con ESPACIO). No se puede llamar a un grupo:
  "No se puede llamar a un grupo."

## Rutina 3: mandar un audio
| Usuario | Agente |
|---|---|
| "quiero mandar un audio" / "mandar un audio" | "¿A quién le querés mandar el audio?" |
| "a Paola" | "Iniciando grabación de audio para Paola. Apretá espacio para terminar." → GrabarHastaEspacio |
| (ESPACIO) | "Audio para Paola de 12 segundos. ¿Confirmar envío?" |
| "sí" | Ejecutar mandar_audio(contacto=Paola, archivo=ruta) → "Listo, audio enviado a Paola." |
| "cancelar" | "Envío cancelado." (se borra la grabación) |
- Directa: "Mandale un audio a Paola" → arranca la grabación de entrada.
- Una grabación de menos de 1 segundo: "La grabación quedó vacía. ¿La repetimos?" (sí: graba de nuevo;
  no: cancela).

## Palabras
- Sí: sí, si, dale, confirmo, confirmar, confirmá, mandalo, mandálo, envialo, enviar, ok, okey, de una, correcto.
- Cancelar: cancelar, cancelá, cancela, no, nada, dejá, deja, olvidate, para, pará.
- Hay que normalizar: minúsculas, sin tildes ni puntuación, y sin muletillas (eh, em, este) como hace
  wer.py, porque Whisper devuelve "Sí." o "Eh, a Juaneli.".
