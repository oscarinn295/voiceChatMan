# Plan de pruebas del LLM local: paso a paso

**Estado (2026-11-30 09:45):** ✅ **descargas completas** (`llm\descargas_log.txt`): Ollama
0.40.19 con qwen2.5:3b, qwen3.5:4b y gemma4:e4b (11 GB); llama.cpp b12859 CPU/Vulkan/SYCL/OpenVINO;
OpenVINO GenAI 2026.5 en `llm\venv-openvino`; Qwen3.5-4B y gemma-4-E4B INT4 para OpenVINO (9.4 GB).
Las fases 0.4 y 0.5 (set de comandos y lista de acciones) y de la 2 en adelante todavía no se
empezaron. Medidor de velocidad para Ollama listo: `llm\pruebas\bench_ollama.py`. El análisis de por qué cada cosa está en
[`caminos_llm_local.md`](caminos_llm_local.md).

Dónde queda cada cosa:
| Qué | Dónde |
|---|---|
| Modelos de Ollama (qwen2.5:3b, qwen3.5:4b, gemma4:e4b) | `llm\modelos\ollama\` (`OLLAMA_MODELS` apunta ahí) |
| llama.cpp CPU / Vulkan / SYCL / OpenVINO | `llm\llama.cpp\cpu\`, `\vulkan\`, `\sycl\`, `\openvino\` |
| OpenVINO GenAI | `llm\venv-openvino\` (Python 3.13, aparte del venv de Whisper) |
| Modelos OpenVINO INT4 | `llm\modelos\openvino\Qwen3.5-4B-int4-ov\`, `\gemma-4-E4B-it-int4-ov\` |

GGUF para llama.cpp: se reusan los archivos que bajó Ollama (cada modelo de Ollama es un GGUF en
`llm\modelos\ollama\blobs\`), así CPU y Vulkan prueban **el mismo archivo**. Si llama.cpp no puede
leer alguno (por ejemplo Gemma 4 con su parte de visión), bajar el GGUF de Hugging Face:
`unsloth/Qwen3.5-4B-GGUF` (Q4_K_M) o `ggml-org/gemma-4-E4B-it-GGUF`.

el asistente anterior: el qwen2.5:3b se **movió** de `AppData\Local\AsistenteAnterior\ollama-modelos` a
`llm\modelos\ollama` (copia verificada archivo por archivo con SHA-256 y después se borró el
original, a pedido del usuario). Si se reinstala el asistente anterior, su Ollama usa la carpeta nueva
(`OLLAMA_MODELS`). **Ollama ya no se desinstala con el asistente anterior**: lo usa el proyecto.

## Reglas (las mismas que con Whisper)
1. **Una prueba por vez.** Nunca una prueba del LLM mientras corre una de transcripción, ni el
   asistente (`transcribir1.py`) abierto. Antes de arrancar: que no haya `python.exe`,
   `llama-server.exe` ni `ollama.exe` corriendo de otra prueba.
2. **Todos los recursos para el LLM** durante su prueba: 10 y 12 hilos en CPU.
3. **PC enchufada**, en "Mejor rendimiento" (`setup.ps1`), con la tapa abierta y ventilada: una
   laptop baja la velocidad al calentarse, y eso ensucia la comparación CPU/GPU.
4. **Mismo archivo de modelo** en CPU y en GPU, así la única diferencia es el dispositivo.
5. **Guardar cada respuesta del LLM**: si después se corrige el JSON esperado, se recompara sin volver
   a correr el modelo.

---

## Fase 0: preparar (sin modelos corriendo)
| Paso | Qué | Necesita confirmación |
|---|---|---|
| 0.1 | Elegir carpeta para los modelos: `C:\Users\cacho\Desktop\linkgestion\llm\modelos` | — |
| 0.2 | Mover `qwen2.5:3b` desde `AppData\Local\AsistenteAnterior\ollama-modelos` y cambiar `OLLAMA_MODELS` | ✅ (toca el asistente anterior) |
| 0.3 | Sacar Ollama de la lista de cosas a desinstalar con el asistente anterior (`mejoras.md`, punto 7) | ✅ |
| 0.4 | Armar el **set de comandos de prueba**: las líneas de `guion3.txt`, `guion4.txt` y `guion5.txt`, cada una con su JSON esperado (`llm/set_comandos.jsonl`) | — (lo escribe Claude, lo revisa el usuario) |
| 0.5 | Definir la **lista cerrada de acciones** y el JSON Schema (sección 4.2 de caminos) | Decisión del usuario |

Ejemplo de una línea de `set_comandos.jsonl`:
```json
{"texto": "Mandale un mensaje a Pao que diga que salgo en cinco minutos.",
 "esperado": {"accion": "mandar_mensaje", "contacto": "Pao", "mensaje": "salgo en cinco minutos", "cuando": null}}
```
Cada comando se prueba **dos veces**: con el texto del guion (mide solo al LLM) y con lo que
transcribió Whisper en las grabaciones guardadas (mide la cadena completa).

## Fase 1: descargas (todas con confirmación; nombres verificados el 2026-11-30)
| # | Qué | Comando / archivo | Tamaño |
|---|---|---|---|
| 1 | Actualizar Ollama | `winget upgrade --id Ollama.Ollama -e` | ~1 GB |
| 2 | Qwen3.5 4B | `ollama pull qwen3.5:4b` | 3.32 GB |
| 3 | Gemma 4 E4B | `ollama pull gemma4:e4b` | 6.58 GB |
| 4 | llama.cpp CPU | `llama-<último bNNNNN>-bin-win-cpu-x64.zip` (GitHub ggml-org/llama.cpp) | 24 MB |
| 5 | llama.cpp Vulkan (Iris Xe) | `llama-<bNNNNN>-bin-win-vulkan-x64.zip` | 38 MB |
| 6 | llama.cpp SYCL y OpenVINO (Iris Xe) | `…-win-sycl-x64.zip`, `…-win-openvino-2026.4.1-x64.zip` | 166 + 101 MB |
| 7 | GGUF para llama.cpp (si no se reusan los de Ollama) | `unsloth/Qwen3.5-4B-GGUF` (Q4_K_M), `ggml-org/gemma-4-E4B-it-GGUF` | ~2.5-4 GB c/u |
| 8 | OpenVINO GenAI (venv aparte: `llm\venv-openvino`) | `pip install openvino-genai` (2026.4.1.0) | ~1 GB |
| 9 | Modelos OpenVINO | `OpenVINO/Qwen3.5-4B-int4-ov`, `OpenVINO/gemma-4-E4B-it-int4-ov` | ~2.5-3.5 GB c/u |

Antes de bajar: volver a verificar que el número de release de llama.cpp sea el más nuevo (cambia
todos los días) y que los nombres de Ollama sigan iguales.

## Fase 2: ¿anda la Iris Xe? (prueba rápida, sin medir todavía)
- `llama-cli --list-devices` (binario Vulkan): tiene que aparecer "Intel(R) Iris(R) Xe Graphics".
- OpenVINO: `openvino.Core().available_devices` tiene que incluir `GPU`.
- Si alguno no la ve: actualizar el driver de Intel (con confirmación) y reintentar. Si igual no
  anda, esa columna queda vacía y se anota.

## Fase 3: velocidad (una celda por vez)
Para cada modelo, con el mismo prompt de ~300 tokens (el que va a usar el asistente: acciones +
contactos + el comando) y pidiendo ~40 tokens de respuesta:

| Modelo | Motor | Dispositivo | 1er token (s) | tokens/s | RAM (GB) | Notas |
|---|---|---|---|---|---|---|
| qwen2.5:3b | Ollama | CPU | | | | línea base |
| qwen2.5:3b | llama.cpp | CPU 10 hilos | | | | |
| qwen2.5:3b | llama.cpp | CPU 12 hilos | | | | |
| qwen2.5:3b | llama.cpp | Vulkan (Iris Xe) | | | | |
| Qwen3.5 4B | (mismas filas) | | | | | |
| Gemma 4 E4B | (mismas filas) | | | | | |
| Qwen3.5 4B | OpenVINO | CPU | | | | |
| Qwen3.5 4B | OpenVINO | GPU (Iris Xe) | | | | |
| Gemma 4 E4B | OpenVINO | CPU / GPU | | | | |

`llama-bench` (viene con llama.cpp) mide los dos primeros números solo. Correr cada celda 3 veces y
quedarse con la del medio; anotar si la última corrida fue más lenta (calor).

## Fase 4: acierto de comando
Con las combinaciones que pasen la fase 3 (más rápidas que ~5 s por comando):
- Salida forzada a JSON (JSON Schema en Ollama/llama.cpp; en OpenVINO, gramática o validación).
- Pasar todo `set_comandos.jsonl` con el texto del guion y con el texto de Whisper.
- Medir: % acción correcta, % contacto correcto, % mensaje correcto, % JSON inválido, tiempo medio.
- Prestar atención a los casos que ya sabemos difíciles: "Recordale" que Whisper escribió
  "Respondele", y los comandos dobles ("Cortá la llamada y llamá a Jaim").

## Fase 5: decidir
Elegir **modelo + motor + dispositivo** por: acierto de comando primero, tiempo después. Si la Iris Xe
no mejora el tiempo de forma clara, quedarse en CPU (es más simple). Anotar todo en
`caminos_llm_local.md` como se hizo con Whisper en `use-faster-whisper.md`.

## Preguntas que hay que contestar antes de la fase 4
- ¿Cuál es la lista cerrada de acciones?
- ¿Qué acciones piden confirmación por voz?
- ¿Se aceptan varias acciones en una sola frase?
