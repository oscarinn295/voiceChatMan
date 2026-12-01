# Auditor de tool calling (y respaldo)

## Qué hace
- **POST /auditar**: el LLM local (gemma4:e4b) propone llamadas a herramientas a partir del dictado. Antes
  de ejecutar las que tienen efecto, la API le pregunta al auditor. El auditor usa Claude
  (`claude.exe -p`, con la suscripción Pro del usuario) y devuelve uno de estos veredictos:
  - `ok`: se ejecuta tal cual.
  - `corregir`: trae las llamadas corregidas.
  - `bloquear`: no se ejecuta nada. El motivo es la pregunta o la explicación para el usuario.
  - `no_entendido`: el dictado no tiene sentido (ruido de Whisper como "gracias por ver el video",
    "Subtítulos realizados por la comunidad de Amara.org", palabras sueltas o frases cortadas). Las
    llamadas vienen vacías y el asistente dice "No entendí, repetilo por favor". Un pedido corto pero
    claro ("llamá a Jaim", "cancelar") o con un error menor de transcripción NO cuenta como `no_entendido`.
  - `sin_auditar`: Claude no respondió.
- **POST /resolver**: es el tool calling de respaldo. Se usa cuando el LLM local no dio nada usable (no
  devolvió llamadas, devolvió JSON o herramientas inválidas, o se colgó). Claude elige directamente las
  herramientas y los argumentos, con las mismas reglas.
  - `resuelto_por_claude`: trae las llamadas. Si `llamadas = []`, el motivo es la pregunta para el
    usuario.
  - `no_entendido`: igual que en `/auditar`.
  - `sin_resolver`: Claude no respondió.
- **Reglas** (en `auditor.py`):
  - El contacto es el destinatario de la acción.
  - El mensaje es el texto literal del dictado sin la orden.
  - "Recordale a X" equivale a `mandar_mensaje`.
  - "Recordame" y "silenciar" no existen.
  - Los comandos dobles dan dos llamadas, en orden.
  - Si falta un dato, se bloquea.
  - Nunca hay envíos a varios destinatarios. Esto se controla además en código, en `_es_envio_masivo`.
- **Registro**: cada auditoría queda en la tabla `auditorias` de PostgreSQL (se crea sola). Si la base no
  está, va a `agente\logs\auditorias.jsonl`. **POST /confirmacion** `{id, confirmado}` marca si el
  usuario confirmó. `python revisar.py` muestra los casos `corregir`, `bloquear`, `resuelto_por_claude` y
  `no_entendido` y los exporta a `logs\auditorias_revisar.jsonl`.

## Correr
```
agente\venv\Scripts\python.exe agente\auditor\servicio.py      # 127.0.0.1:8100 (AUDITOR_PUERTO)
agente\venv\Scripts\python.exe agente\auditor\probar_auditor.py            # 13 casos de /auditar
agente\venv\Scripts\python.exe agente\auditor\probar_auditor.py --resolver # 5 casos de /resolver
agente\venv\Scripts\python.exe agente\auditor\probar_auditor.py --no-entendido --sin-prueba-inicial  # 6 casos
```
Variables:

| Variable | Por defecto |
|---|---|
| `AUDITOR_MODELO` | `sonnet` (`haiku` gasta menos cupo) |
| `AUDITOR_ESFUERZO` | `low` |
| `AUDITOR_TIMEOUT` | 25 s |
| `AUDITOR_CLAUDE` | `%USERPROFILE%\.local\bin\claude.exe` |
| `AUDITOR_PRUEBA_INICIAL` | `1` (con `0`, no gasta la llamada de arranque) |

Atiende **una llamada a Claude por vez**: si llegan dos juntas, la segunda espera.

## Seguridad: el claude del auditor no tiene ninguna herramienta
Opciones que usa:
- `--tools ""` y `--strict-mcp-config --mcp-config mcp_vacio.json`.
- `ENABLE_CLAUDEAI_MCP_SERVERS=false`, que deja afuera los conectores de Gmail, Drive y demás.
- `--safe-mode` y `--setting-sources ""`, que dejan afuera CLAUDE.md, skills, plugins, hooks y settings
  del usuario.
- `--disable-slash-commands`, `--no-session-persistence`, `--permission-prompts none`, `--max-turns 1`
  y `--system-prompt` propio.
- El directorio de trabajo es la carpeta vacía `celda\`.

Comprobado: el evento `init` de claude dice `tools=[]`, `mcp_servers=[]`, `skills=[]`. Cuando se le
pidió listar el escritorio, leer un archivo y buscar en Gmail, contestó que no tiene herramientas.

## Privacidad
El dictado transcripto y la propuesta del LLM local salen de la PC hacia Anthropic, por la cuenta del
usuario. En `/resolver` también salen los nombres de contactos que pase la API: como máximo 80, sin
números. **No se manda** el historial de chats, ni la libreta completa, ni los mensajes recibidos.

## Gasto del plan Pro
Cada auditoría o resolución es una llamada corta: unos 2.500 tokens de entrada y tarda de 3 a 4 s. Gasta
del cupo de 5 horas del plan, el mismo que usa Claude Code. El servicio gasta además 1 llamada al
arrancar (prueba inicial). Con haiku se gasta menos.

## Si no está disponible
`GET /estado` dice `listo` o `no disponible: motivo`. Los motivos pueden ser:
- sesión de Claude Code no iniciada;
- límite del plan alcanzado;
- sin internet;
- no se encuentra claude.exe.

En ese caso `/auditar` devuelve `sin_auditar` con la propuesta original y `/resolver` devuelve
`sin_resolver`. La API decide qué hacer. Lo recomendado: ejecutar solo si el usuario confirma de voz;
los envíos ya piden confirmación siempre. Un timeout de 25 s también da `sin_auditar` o `sin_resolver`.
Si vuelve a andar, el estado pasa solo a `listo`.
