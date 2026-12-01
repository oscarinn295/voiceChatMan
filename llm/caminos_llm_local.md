# LLM local con tool calling: caminos posibles

Fecha: 2026-11-30. Documento de planificación: no hay nada implementado ni descargado todavía.
**Decidido:** probar qwen2.5:3b, Qwen3.5 4B y Gemma 4 E4B (Nemotron descartado), en CPU y en la
GPU integrada, para ver si la Iris Xe mejora algo. El paso a paso para arrancar está en
[`plan_de_pruebas.md`](plan_de_pruebas.md). Nada se descarga ni se instala sin confirmación.

**Objetivo:** que un modelo de lenguaje corriendo en esta PC reciba el texto que transcribe Whisper
("Mandale un mensaje a Pao que diga que salgo en cinco minutos"), entienda la instrucción y ejecute
el script de Python que corresponde, con los datos correctos (contacto, mensaje, hora…).

**No es un asistente general:** es un entorno controlado, para un solo usuario, con un conjunto
cerrado de acciones (mandar mensaje, leer mensajes, llamar, recordar…) y de contactos conocidos.
Eso cambia todo: no hace falta un modelo grande ni "inteligente", hace falta uno **confiable**
dentro de un rango chico.

---

## 0. Principio central: primero Whisper, después el LLM, nunca a la vez

```
[ voz ] ──► Whisper transcribe (toda la CPU para Whisper)
                     │ texto listo
                     ▼
            Whisper queda cargado pero QUIETO (ocupa RAM, no usa CPU)
                     │
                     ▼
            LLM procesa el texto (toda la CPU para el LLM: 10-12 hilos)
                     │
                     ▼
            ejecutar el script / responder
```

- **Nunca transcribir y procesar con el LLM al mismo tiempo.** Cuando el LLM trabaja, Whisper ya
  terminó: el LLM puede usar todos los hilos (y la GPU integrada si conviene).
- **Los dos pueden quedar cargados en memoria** para no pagar el tiempo de carga en cada comando:
  Whisper (2 modelos del asistente: ~2.2 GB) + un LLM de 4B en Q4 (~3 GB) + Windows (~4-5 GB) entran
  en 16 GB con margen. Un modelo cargado y quieto no usa CPU.
- Si alguna vez la RAM aprieta: bajar el asistente a 1 modelo de Whisper (`CANTIDAD_MODELOS = 1`,
  libera ~1.1 GB) antes que descargar y recargar el LLM en cada comando.
- Las **pruebas** siguen la misma regla de siempre: una por vez, y nunca una prueba del LLM mientras
  corre una de transcripción.

---

## 1. Con qué contamos

| | |
|---|---|
| CPU | i7-1255U: 2 núcleos rápidos + 8 de eficiencia, ~15 W. Sin GPU NVIDIA |
| GPU integrada | Intel Iris Xe: no sirve para Whisper (CUDA), pero **sí puede servir para un LLM** vía OpenVINO o Vulkan (sección 3) |
| RAM | 16 GB. Whisper turbo usa ~1.1 GB por modelo (el asistente carga 2) |
| Ya instalado | **Ollama 0.40.18** (vino con el asistente anterior) con **qwen2.5:3b** descargado (1.8 GB, en `AppData\Local\AsistenteAnterior\ollama-modelos`) |
| Limitación clave | Whisper y el LLM compiten por la misma CPU. **Trabajan uno después del otro**, nunca a la vez (sección 0) |

⚠️ Ollama y ese modelo están en la lista para desinstalar junto con el asistente anterior (`mejoras.md`, punto 7).
Si elegimos Ollama como camino, **no desinstalarlo**: solo mover sus modelos fuera de la carpeta de
el asistente anterior y sacar la variable `OLLAMA_MODELS` que apunta ahí.

---

## 2. Qué tamaño de modelo entra (y a qué velocidad)

Los modelos se usan **cuantizados** (pesos en 4 bits, formato GGUF), igual que Whisper usa int8.
Valores aproximados para esta CPU: **hay que medirlos**, son estimaciones.

| Tamaño | RAM (Q4) | Velocidad estimada al escribir | Para qué alcanza |
|---|---|---|---|
| 0.5–1.5 B | 0.5–1.2 GB | rápida (20+ palabras/s) | Clasificar el comando en una lista fija. Flojo para extraer datos de frases largas |
| **3–4 B** | 2–3 GB | ~8–15 tokens/s | **El punto justo para esto:** entiende voseo, extrae contacto y mensaje, devuelve JSON |
| 7–8 B | 4.5–5.5 GB | ~3–6 tokens/s | Más robusto con frases raras, pero cada respuesta tarda varios segundos más |
| 14 B o más | 9 GB o más | ~1–2 tokens/s | No conviene: lento y compite por RAM con Whisper |

Cuánto escribe el modelo importa mucho: una respuesta del tipo
`{"accion": "mandar_mensaje", "contacto": "Pao", "mensaje": "salgo en cinco minutos"}` son ~25
tokens. A 10 tokens/s es ~2.5 s, más el tiempo de "leer" la instrucción (el prompt), que con un
prompt corto es ~1–2 s. **Objetivo razonable: 3–5 s por comando**, sumados a los ~11 s de Whisper.

Modelos candidatos (verificar la versión vigente al momento de elegir; todos tienen versiones
"instruct" y licencias que permiten uso local):
- **Qwen 2.5 (3B / 7B Instruct)** y sucesores: muy buenos en español y en tool calling. **Ya está el 3B.**
- **Llama 3.2 3B Instruct**: tool calling nativo, español correcto.
- **Phi (mini)** de Microsoft: muy bueno razonando para su tamaño, español algo más flojo.
- **Gemma (2B–4B)** de Google: buen español.

Recomendación: **arrancar con el qwen2.5:3b que ya está** y medir. Solo si falla en casos reales,
probar un 7B.

### 2.1 Modelos más nuevos para probar (búsqueda del 2026-11-30)
Lo que encontré en pruebas publicadas de tool calling con modelos locales (cada una con su propio
método: hay que medir con NUESTROS comandos antes de elegir):

| Modelo | Tamaño | Qué dicen las pruebas | Por qué probarlo |
|---|---|---|---|
| **Qwen3.5 4B** | ~3.4 GB | Primero en una prueba de marzo 2026 con 13 modelos locales: ~97.5% de aciertos en tool calling | El mejor candidato a priori; sucesor del qwen2.5:3b que ya tenemos |
| **Gemma 4 E4B** | **6.6 GB en Ollama** (verificado); ~3-4 GB como GGUF Q4 | Una prueba en CPU de mayo 2026 lo prefiere porque tiene tokens dedicados para herramientas | Buen español; alternativa directa a Qwen. Ojo: la versión de Ollama pesa casi el doble que Qwen3.5 4B |
| ~~Nemotron 3 Nano 4B~~ (NVIDIA) | ~3 GB | ~95% en la misma prueba de marzo | **Descartado por el usuario (2026-11-30).** No está en la librería de Ollama (solo como GGUF en Hugging Face) |
| Phi-4-mini | ~2.5 GB | Resultados malos, atribuidos a la plantilla de chat, no al modelo; en llama.cpp no hace tool calling de fábrica | Solo si los otros fallan |
| qwen2.5:3b | 1.8 GB | — | **Ya descargado**: sirve de línea base para comparar |
| 1-2B (Qwen 1.5B, Llama 3.2 1B…) | ~1 GB | Hay un estudio de 2026 sobre confiabilidad de tool calling en CPU para modelos de menos de 2B | Para ver si un modelo chico alcanza con la salida forzada a JSON (sección 4.2) |

Dato importante de esas pruebas: **el tamaño no garantiza el acierto en tool calling** (un 4B le
ganó a modelos más grandes), y muchos "fracasos" eran por la **plantilla de chat** del motor, no por
el modelo. Por eso conviene probar cada modelo en más de un motor.

---

## 3. Cómo correr el modelo (motores)

| Camino | Qué es | A favor | En contra |
|---|---|---|---|
| **A. Ollama** | Servicio local con API HTTP; maneja modelos con un comando | **Ya instalado y con modelo.** API simple, soporta *tools* y **salida forzada con JSON Schema** (`format`). Sencillo de mantener | Una capa más (un servicio corriendo). Menos control fino |
| **B. llama.cpp** (`llama-server`) | El motor que usa Ollama por dentro, en crudo | Máximo control: **gramáticas GBNF** (fuerza la salida carácter por carácter), soporte Vulkan para la Iris Xe | Hay que manejar archivos de modelo y parámetros a mano |
| **C. llama-cpp-python** | llama.cpp como librería de Python, dentro del mismo proceso | Todo en un solo programa con Whisper, sin servicio aparte | Compilar en Windows puede dar trabajo; mismo proceso = si se cuelga, se cae todo |
| **D. OpenVINO** (Intel) | Motor de Intel optimizado para sus CPU y GPU integradas | Puede usar la **Iris Xe** y liberar la CPU para Whisper | Hay que convertir el modelo; ecosistema más chico; tool calling más manual |
| E. LM Studio | Programa con interfaz gráfica + servidor local | Fácil para probar modelos | Pensado para escritorio, no para un servicio dedicado |
| F. transformers (PyTorch) | La librería estándar de modelos | La más flexible | **Lenta en CPU** y pesada. Descartada para esta PC |

**Recomendación: empezar con A (Ollama).** Ya está, y su salida forzada con JSON Schema resuelve el
problema principal (sección 4). Si después hace falta más control o más velocidad, B (llama.cpp) usa
los mismos archivos de modelo.

### 3.1 Qué dicen las pruebas publicadas sobre motores en laptops Intel (2026-11-30)
- **llama.cpp en CPU fue el más rápido** en una prueba de abril de 2026 en una laptop Intel:
  ~22 tokens/s contra ~10 de OpenVINO en CPU, con Qwen 2.5 1.5B. El autor concluye que en CPUs de
  laptops Intel, llama.cpp (y lo que se apoya en él, como LM Studio y Ollama) rinde mejor.
- **GPU integrada (Iris Xe)**: no encontré una medición confiable que compare Iris Xe contra CPU con
  el mismo modelo. Una fuente sin método dice ~6-10 tokens/s al generar con un 7B en Q4 vía Vulkan.
  Un estudio en celulares encontró que para modelos chicos (<1.5B) la CPU le gana a la GPU, y para
  más grandes gana la GPU. **Hay que medirlo acá.**
- **Backends de llama.cpp para Intel**: Vulkan (el más fácil en Windows), SYCL (bueno en Intel Arc,
  falta ver en Iris Xe) y OpenVINO. Vale la pena comparar Vulkan contra CPU.
- **OpenVINO**: su versión 2026 mejora sobre todo las Intel Core Ultra (NPU, Xe3); la Iris Xe de esta
  PC es una generación anterior. Igual puede rendir en la GPU integrada.

Como el LLM va a trabajar **cuando Whisper ya terminó** (sección 0), la GPU integrada ya no es
necesaria para "liberar la CPU": solo conviene si resulta **más rápida** que la CPU. Eso se mide.

### 3.1 bis ¿Se puede usar la GPU integrada (Iris Xe) de esta PC? — verificado
**Para el LLM, sí, en principio.** Lo que hay instalado:
- Driver Intel 32.0.101.7026 (agosto 2025), que incluye el controlador **Vulkan** de Intel (`igvk64.dll`).
- `vulkan-1.dll` y `OpenCL.dll` presentes en Windows.
- llama.cpp publica binarios para Windows con **Vulkan**, **SYCL** y **OpenVINO**; OpenVINO tiene
  su propio camino a la GPU integrada.

Lo que hay que saber antes de ilusionarse:
- **La Iris Xe no tiene memoria propia**: usa la RAM del sistema. Un modelo cargado en la GPU ocupa
  la misma RAM que en la CPU (no "libera" memoria).
- **Que funcione no significa que sea más rápida.** No hay mediciones confiables de Iris Xe contra
  CPU con el mismo modelo; hay que medirlo acá (matriz de abajo). Como el LLM trabaja cuando Whisper
  ya terminó, la GPU solo conviene si gana en velocidad.
- **Para Whisper, con faster-whisper, no**: CTranslate2 solo usa GPUs NVIDIA. (OpenVINO GenAI
  también trae Whisper y podría correrlo en la Iris Xe; queda como idea para más adelante, no está
  en este plan.)

### 3.2 Matriz de pruebas (decidida 2026-11-30): con y sin gráficos integrados
Modelos: **qwen2.5:3b** (línea base, ya bajado), **Qwen3.5 4B**, **Gemma 4 E4B**. Nemotron, descartado.
La pregunta central: **¿la Iris Xe mejora algo respecto de la CPU sola?** Por eso cada modelo se
prueba en los dos dispositivos con el mismo motor, así la única diferencia es CPU contra GPU.

| Motor | Sin gráficos (CPU) | Con gráficos (Iris Xe) |
|---|---|---|
| llama.cpp | binario `cpu-x64` | binario `vulkan-x64` (y, si Vulkan anda, comparar con `sycl-x64` y `openvino`) |
| OpenVINO GenAI | `device="CPU"` | `device="GPU"` |
| Ollama | CPU (como viene) | — (Ollama no usa GPUs Intel de fábrica; queda como referencia de "lo más fácil") |

Medir en cada celda: tiempo hasta el primer token, tokens/s al generar, acierto de comando
(sección 7), RAM usada, y temperatura/estabilidad en una corrida larga (una laptop puede bajar la
velocidad al calentarse). En CPU, con 10 y 12 hilos. El paso a paso está en `plan_de_pruebas.md`.

---

## 4. Cómo hacer que el LLM "llame" a los scripts (tool calling)

Hay cuatro formas, de más libre a más controlada. Para un entorno cerrado, **cuanto más controlada,
mejor**: un modelo chico se equivoca menos si no le dejamos elegir de más.

### 4.1 Tool calling nativo
Se le describen las herramientas (nombre, para qué sirve, parámetros) y el modelo decide cuál
llamar, con qué argumentos. Ollama y llama.cpp lo soportan (formato compatible con OpenAI).
- ✅ Es el estándar; el modelo puede encadenar varias acciones.
- ❌ Un modelo de 3B a veces inventa herramientas, se olvida de llamar o responde texto suelto.

### 4.2 Salida forzada con esquema (JSON Schema / gramática) ⭐ recomendada
En vez de dejarlo elegir libremente, **se le obliga** a responder un JSON con una forma fija. El
motor directamente no le permite escribir otra cosa:

```json
{
  "accion":   "mandar_mensaje | mandar_audio | leer_mensajes | llamar | recordar | silenciar | ...",
  "contacto": "Paola | Pao | Cacho | Jaim | Juaneli | portería | Industrial Frigochaco | ... | null",
  "mensaje":  "texto libre o null",
  "cuando":   "texto libre o null"
}
```
- `accion` y `contacto` son **listas cerradas** (enum): el modelo no puede inventar una acción ni un
  contacto que no existe. Si dijo "Pau", tiene que elegir entre los de la lista.
- ✅ Muy confiable aun con modelos chicos. Fácil de validar.
- ❌ Una acción por vez (se puede permitir una lista de acciones si hace falta).

Ollama: parámetro `format` con el JSON Schema. llama.cpp: `json_schema` o una gramática GBNF.

### 4.3 Clasificar + extraer (sin generación libre)
Dos pasos chicos: (1) elegir la acción entre N opciones; (2) extraer los datos. Puede hacerse con el
mismo LLM o incluso sin LLM para la parte 1 (comparando el texto con ejemplos, "embeddings").
- ✅ Muy rápido y predecible.
- ❌ Más piezas que mantener.

### 4.4 Reglas primero, LLM como respaldo (híbrido)
Las frases que siempre tienen la misma forma ("Llamá a X", "Leeme los mensajes de X") se resuelven
con reglas (regex), en milisegundos. Solo lo que no matchea va al LLM.
- ✅ Lo más rápido para los comandos frecuentes; el LLM queda para lo raro.
- ❌ Las reglas hay que mantenerlas (es lo mismo que pasó con `correcciones.json`).

**Recomendación:** **4.2** como base. Más adelante, si la latencia molesta, sumar **4.4** para los
3–4 comandos más comunes.

---

## 5. Arquitectura propuesta

```
voz ─► Whisper (transcribir1.py) ─► texto
                                     │
                                     ▼
                     LLM local (Ollama, qwen2.5:3b)
                     prompt corto + contactos + acciones
                     salida forzada a JSON (sección 4.2)
                                     │
                                     ▼
                     Validador  ── ¿acción en la lista? ¿contacto existe? ¿faltan datos?
                       │   │
                       │   └── falta algo / no entendió ─► pregunta por voz ("¿A quién?")
                       ▼
                     Despachador: acción -> función de Python (lista blanca)
                       │
                       ├── acciones que mandan algo ─► confirmación por voz antes de ejecutar
                       ▼
                     Script predeterminado (scripts/mandar_mensaje.py, etc.)
                       │
                       ▼
                     Resultado ─► respuesta por voz ("Listo, le mandé el mensaje a Pao")
```

Piezas:
- **`acciones.json`** (o un módulo de Python): la lista de acciones, sus parámetros y qué script
  corre cada una. De acá salen el JSON Schema para el LLM y la lista blanca del despachador.
  **Una sola fuente de verdad.**
- **Contactos**: los mismos de `hotwords.json` (ya los tenemos), con sus alias ("Pao" = "Paola").
- **El LLM nunca ejecuta nada**: solo devuelve el JSON. El que ejecuta es el despachador, y solo
  funciones registradas, con los argumentos validados.

---

## 6. Seguridad y control (entorno de un solo usuario, pero igual)

- **Lista blanca**: el despachador solo conoce las funciones registradas. Nunca `eval`, nunca
  ejecutar en la terminal un texto que generó el modelo.
- **Validar todo**: tipo y largo de cada argumento, contacto existente, horario válido.
- **Confirmar lo irreversible** (mandar, borrar, llamar): "¿Le mando a Pao 'salgo en cinco
  minutos'?" y se espera "sí". Leer o buscar no necesita confirmación.
- **Modo prueba (dry-run)**: ejecuta todo menos el último paso; sirve para medir sin mandar mensajes
  reales.
- **Registro**: cada comando con el texto transcripto, el JSON del LLM, lo que se ejecutó y el
  resultado. Es la base para medir y para corregir.
- **Tiempo límite** para cada script.

---

## 7. Cómo vamos a medirlo (igual que hicimos con Whisper)

En lugar del WER, el **acierto de comando**: por cada frase, ¿la acción, el contacto y el mensaje
salieron bien?

1. Armar un set de comandos de prueba con su JSON correcto. **Ya tenemos los guiones 3, 4 y 5**: cada
   línea es un comando; falta escribir el JSON esperado de cada una.
2. Pasarlos por el LLM **dos veces**: con el texto perfecto del guion (mide solo al LLM) y con el
   texto que transcribió Whisper (mide la cadena completa, con sus errores de transcripción).
3. Medir: % de acciones correctas, % de contactos correctos, % de mensajes correctos, y el tiempo.
4. Las mismas reglas que con Whisper: **una prueba por vez**, nada de ajustar mirando los mismos
   comandos que se usan para medir (guardar un set aparte para validar), y comparar contra un control.

Ventaja de medir así: muchos errores de Whisper que el WER cuenta ("Decirle" en vez de "Decile",
"reces" en vez de "reses") **no cambian el comando**. El acierto de comando mide lo que de verdad
le importa al asistente. Y un error como "Recordale" -> "Respondele" sí cambia la acción: el LLM,
con el contexto ("…el turno de la noche empieza a las veintidós"), podría resolverlo o no; eso se mide.

---

## 8. Plan de pasos propuesto

1. **Decidir qué hacer con Ollama** (ahora está atado a el asistente anterior): conservarlo y mover el modelo a una
   carpeta propia de linkgestion.
2. **Primera prueba mínima**: qwen2.5:3b + JSON Schema con 5 acciones y los contactos actuales, sobre
   las líneas de los guiones 3–5. Medir aciertos y tiempo. Sin ejecutar nada todavía (solo el JSON).
3. **Si el acierto es bueno**: armar `acciones.json`, el validador y el despachador en modo prueba.
4. **Si el acierto no alcanza**: probar un 7B (más lento) o el híbrido reglas + LLM.
5. **Conectar con `transcribir1.py`**: después de transcribir, el LLM; después, la confirmación por voz.
6. **Medir la latencia total** (voz -> acción). Si el LLM le quita mucha CPU a Whisper, probar
   OpenVINO en la Iris Xe.

## 8.1 Descargas a hacer (NO ejecutadas todavía) — verificadas el 2026-11-30
Pendientes para no frenar las pruebas de transcripción. Hacerlas cuando no haya pruebas corriendo,
en este orden (lo primero alcanza para empezar). **Todo lo de esta tabla se verificó contra los
registros oficiales** (registro de Ollama, API de Hugging Face, releases de GitHub, PyPI, winget):
existe con ese nombre exacto y el tamaño es el real.

| # | Qué | Cómo (nombre exacto) | Tamaño | Para qué |
|---|---|---|---|---|
| 0 | Decidir dónde guardar los modelos | Crear `linkgestion\llm\modelos` y apuntar `OLLAMA_MODELS` ahí (hoy apunta a la carpeta de el asistente anterior) | — | Que no se borren al desinstalar el asistente anterior |
| 1 | Mover el qwen2.5:3b que ya está | Copiar la carpeta `ollama-modelos` de el asistente anterior a la nueva | 1.9 GB (ya bajado) | Línea base sin descargar nada |
| 2 | Actualizar Ollama | `winget upgrade --id Ollama.Ollama -e` (instalada 0.40.18, disponible 0.40.19) | ~1 GB | Que soporte los modelos nuevos |
| 3 | **Qwen3.5 4B** | `ollama pull qwen3.5:4b` | 3.32 GB | Candidato principal |
| 4 | **Gemma 4 E4B** | `ollama pull gemma4:e4b` | **6.58 GB** | Segundo candidato (pesa el doble: probarlo después de Qwen) |
| ~~5~~ | ~~Nemotron 3 Nano 4B~~ | Descartado por el usuario | — | — |
| 5 bis | GGUF de los mismos modelos para llama.cpp | Ollama guarda GGUF; si no se pueden reusar, bajar `unsloth/Qwen3.5-4B-GGUF` (Q4_K_M) y `ggml-org/gemma-4-E4B-it-GGUF` (Q4) de Hugging Face | ~2.5-4 GB c/u | Que llama.cpp CPU y Vulkan prueben exactamente el mismo archivo |
| 6 | llama.cpp para CPU | Release `b12858` de github.com/ggml-org/llama.cpp: `llama-b12858-bin-win-cpu-x64.zip` | 24 MB | Comparar motor; usa los mismos GGUF |
| 7 | llama.cpp para la Iris Xe (Vulkan) | Mismo release: `llama-b12858-bin-win-vulkan-x64.zip` | 38 MB | Probar la GPU integrada |
| 8 | llama.cpp con OpenVINO y SYCL | Mismo release: `…-win-openvino-2026.4.1-x64.zip` (101 MB) y `…-win-sycl-x64.zip` (166 MB) | 101 + 166 MB | Otros caminos a la Iris Xe, para comparar con Vulkan |
| 9 | OpenVINO GenAI | venv aparte: `pip install openvino-genai` (versión 2026.4.1.0, tiene wheel para Python 3.13 en Windows) | ~1 GB | Motor de Intel, CPU y GPU integrada |
| 10 | Modelos ya convertidos para OpenVINO | `OpenVINO/Qwen3.5-4B-int4-ov` y `OpenVINO/gemma-4-E4B-it-int4-ov` (Hugging Face) | ~2.5-3.5 GB c/u | Para el punto 9, sin convertir nada |

Notas de la verificación:
- El "último release" oficial de llama.cpp (`v1.1.0`, 2026-11-26) **no trae binarios para Windows**;
  los binarios están en los releases numerados (`b12858` era el más nuevo al verificar). Usar el
  número más reciente que haya al momento de bajar.
- Nemotron quedó descartado (decisión del usuario, 2026-11-30).
- También existen, por si hacen falta comparaciones: `qwen3.5:2b` (2.68 GB), `qwen3:4b` (2.50 GB),
  `llama3.2:3b` (2.02 GB), `phi4-mini` (2.49 GB), `gemma4:e2b` (4.59 GB).

Total aprox. de lo principal (1 a 7 + 9 + un modelo OpenVINO): ~17 GB en disco (hay ~390 GB libres).
Ninguna descarga usa CPU de forma importante, pero sí ancho de banda: hacerlas cuando no haya otra
subida/bajada en curso.

Fuentes de la búsqueda (2026-11-30):
- [I Tested 13 Local LLMs on Tool Calling: March 2026](https://www.jdhodges.com/blog/local-llms-on-tool-calling-2026-pt1-local-lm/)
- [Local LLM Agent-Capability: Which Open Models Reliably Drive Tools (2026)](https://d-central.tech/local-llm-agent-capability/)
- [Docker: Which local model should I use for tool calling?](https://www.docker.com/blog/local-llm-tool-calling-a-practical-evaluation/)
- [CPU Reliability Benchmark for MCP-Style Tool Calling in Sub-2B Models (arXiv)](https://arxiv.org/pdf/2609.07370)
- [TinyLLM: Small Language Models for Agentic Tasks on Edge Devices (arXiv)](https://arxiv.org/pdf/2511.22138)
- [I tried running LLMs on Intel's NPU (DEV Community)](https://dev.to/mr1azl/i-tried-running-llms-on-intels-npu-heres-what-actually-happened-5h17)
- [Intel Releases OpenVINO 2026 (Phoronix)](https://phoronix.com/news/intel-openvino-2026.0-released)
- [OpenVINO Release Notes](https://docs.openvino.ai/releasenotes)
- [Local AI Performance on Integrated Graphics with Vulkan Offload](https://zenvanriel.com/ai-engineer-blog/local-ai-integrated-graphics-vulkan-offload/)
- [llama.cpp: Performance with Vulkan (discusión)](https://github.com/ggml-org/llama.cpp/discussions/10879)
- [llama.cpp: Performance on Intel GPU with SYCL (discusión)](https://github.com/ggml-org/llama.cpp/discussions/23313)
- [Performance on mobile devices: CPU vs GPU (arXiv)](https://arxiv.org/pdf/2505.06461v1)

## 9. Preguntas abiertas para decidir

- ¿Qué acciones concretas va a tener el asistente? (la lista cerrada de la sección 4.2).
- ¿Cómo se conecta con WhatsApp para ejecutar de verdad? (eso define qué hacen los scripts).
- ¿Qué acciones necesitan confirmación y cuáles no?
- ¿Se quiere que entienda varias acciones en una sola frase ("cortá la llamada y llamá a Jaim")?
  Los guiones ya tienen casos así.
- ¿Se conserva Ollama (y el modelo) cuando se desinstale el asistente anterior?
