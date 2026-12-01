# Agente de linkgestion: asistente de voz de WhatsApp

Apretás **ESPACIO**, decís lo que querés ("leeme los últimos mensajes de Pao", "decile a Jaim que
llego tarde") y el agente lo hace y te contesta en voz. Todo corre en esta PC y escucha solo en
127.0.0.1. Lo único que sale es lo que el auditor le pasa a Claude (el dictado y la propuesta; ver
`auditor\README.md`).

```
 ESPACIO -> micrófono -> Whisper (transcribir1.py) -> correcciones
                                  |
          +-----------------------+------------------------+
          v                                                v
  voz\rutinas.py: mandar mensaje,            API :8000  POST /pedido
  llamada, mandar audio (diálogos              1. Claude decide: auditor :8100 POST /resolver
  fijos) -> POST /ejecutar                        (sin Claude: "No puedo procesar ese pedido ahora")
          |                                    2. ejecutar, con TODOS los controles
          |                                    sombra: gemma4:e4b propone, se guarda, NO se ejecuta
          v                                                |
  +------ API: contactos, límites anti-masivo, confirmación, voz ------+
  v                      v                        v                    v
 PostgreSQL :5433   whatsapp.exe :8080       navegador :8090       voz de Windows (Sabina)
 mensajes, libreta, (whatsmeow: lee mensajes, (Chromium con         y ffplay (audios)
 envíos, acciones    historial, contactos,    WhatsApp Web: MANDA
                     audios, borrar)          los textos, llama)
```

## Los 4 ejecutables
| | Qué hace |
|---|---|
| `instalar.exe` | Instala todo (Go y PostgreSQL portables, base, venv, Chromium, whatsapp.exe) y registra la tarea **"linkgestion - agente"** al iniciar sesión (tu usuario, nivel limitado, sin administrador). `--sin-tarea` para no registrarla. |
| `calibrar.exe` | Calibración a mano: volumen del micrófono (80% recomendado), ruido de fondo y umbral, prueba de voz (avisa si satura) y de parlantes. Guarda `datos\calibracion.json`. |
| `agente.exe` | Levanta todo y corre el asistente. Al cerrar la ventana detiene **solo lo que levantó** (por PID propio; un "job" de Windows se lleva también a Chromium). |
| `desinstalar.exe` | Detiene todo, borra las tareas "linkgestion - agente" y "linkgestion - setup" y **pregunta** antes de borrar datos (base, sesión, perfil del navegador) y lo instalado. Nunca borra guiones, grabaciones ni nada fuera de `agente\`. `--simular` muestra lo que haría. |

Se recompilan con `compilar.ps1` (Go portable de `motores\go`, sin internet).

## Qué hace agente.exe al iniciar
1. Dice "Hola Cacho, en breve voy a estar disponible".
2. Levanta en paralelo PostgreSQL (si ya estaba corriendo, lo usa y no lo detiene), whatsapp.exe, el
   navegador (ventana visible de Chromium), la API, el auditor y `ollama serve` (antes cierra la app de
   la bandeja de Ollama, que usa otra carpeta de modelos; usa `OLLAMA_MODELS` de tu usuario). Logs en `logs\`.
3. Si WhatsApp no está vinculado, lo dice y abre **http://127.0.0.1:8000/vincular** con los dos QR; espera.
   Si el auditor no responde, lo dice una vez y sigue igual.
4. Calibración rápida (con `calibracion.json` de base), libreta de contactos y hotwords, mensajes sin leer.
5. Dice "¿En qué te puedo ayudar?". **ESPACIO** = te escucho. Es lo único que hace ESPACIO (adentro de
   una rutina, además, termina una grabación de audio o corta una llamada). Para cerrar: cerrar la ventana.
6. En segundo plano, despacio a propósito (un chat por vez, pausas de 30 a 120 s), guarda la última
   semana de los chats (solo texto y datos; los audios se bajan cuando los pedís).

Prueba sin micrófono: `agente.exe --texto "leeme los últimos mensajes de Pao" [--confirmar si] [--respuestas "a Juaneli|sí"]`.

## Primer uso: vincular (una sola vez)
En el teléfono: WhatsApp > Configuración > Dispositivos vinculados > Vincular un dispositivo. Hay que
escanear **dos** códigos (los dos están en http://127.0.0.1:8000/vincular):
1. el del servicio del agente (whatsmeow: lee mensajes, contactos e historial);
2. el de WhatsApp Web, en la ventana de Chromium (es el que manda los mensajes y hace las llamadas).

## Qué se le puede pedir (14 herramientas)
Mandar mensaje, mandar audio, responder, leer mensajes nuevos, últimos mensajes, lista de audios,
reproducir audio, reenviar, llamar, cortar la llamada, marcar como leído, buscar, borrar un mensaje
enviado, terminar ("chau", "gracias, eso es todo"). "Recordale a X que..." = mandarle un mensaje a X.
Recordatorios y silenciar: no existen, a propósito. "Cancelar" suelto: "No hay nada para cancelar".

## Envío masivo: imposible por diseño
Controlado dos veces, en la API y en el navegador. Los topes están en el código: la configuración solo
puede hacerlos **más** estrictos.
- **Un destinatario por acción.** Ninguna herramienta acepta listas; "a Pao y a Jaim" da error.
- **Solo chats con conversación previa** (que ya te hayan escrito).
- **Mínimo 20 s entre envíos, máximo 10 por hora y 40 por día.**
- **El mismo texto a más de 2 chats en 24 h: bloqueado.**
- **Siempre se confirma** ("¿Confirmás?" en voz, o la confirmación de la rutina). Si el auditor no pudo
  revisar, hasta las llamadas piden confirmación.
- El navegador **verifica que el chat abierto sea el pedido** antes de escribir; si no coincide, no manda.
- Se vuelve a controlar todo justo antes de mandar. Lo que corrige el auditor o resuelve el respaldo
  pasa por los mismos controles.

## Libreta y hotwords
Cada inicio arma la libreta con todos los contactos (nombre agendado, nombre propio, empresa) y grupos:
tabla `contactos`, `datos\libreta_contactos.md` y `.json`. Los más usados pasan a `..\hotwords.json`
en `contactos_whatsapp` y `grupos_whatsapp` (las claves manuales no se tocan), sin pasar ~550
caracteres en total (~223 tokens de Whisper).

## Pruebas
`venv\Scripts\python.exe pruebas\probar_api.py`: la API con whatsapp, navegador, Ollama y auditor
**falsos** (no manda nada, no carga modelos, usa una copia de hotwords.json).

## Pendientes (honestos)
- **No se probó con WhatsApp real** (no hay sesión vinculada): el envío por WhatsApp Web, sus
  selectores, el QR de WhatsApp Web, el historial on-demand y la descarga de audios están escritos pero
  sin probar de verdad.
- whatsmeow no es oficial: ningún método garantiza que WhatsApp no bloquee la cuenta.
- Los selectores de WhatsApp Web cambian sin aviso (ver `SELECTORES` en `navegador\servidor.py`).
- ESPACIO se lee de la ventana del agente: tiene que tener el foco (como en transcribir1.py).
- Cambiar las hotwords cambia el WER de Whisper: falta volver a medir con los guiones 3+.
