# faster-whisper: cómo funciona y cómo lo usamos

Versiones instaladas en `venv\` (Python 3.13): **faster-whisper 1.2.1**, **ctranslate2 4.9.1**,
**onnxruntime 1.32.0**, **av 19**. Todo lo de este documento está chequeado contra esas versiones.

---

## 1. Qué es faster-whisper

**Whisper** es un modelo de OpenAI que pasa voz a texto. El original corre sobre PyTorch y es pesado.

**faster-whisper** es el mismo modelo (los mismos pesos, la misma calidad) pero corriendo sobre
**CTranslate2**, un motor en C++ hecho para correr modelos de este tipo lo más rápido posible.
En CPU es varias veces más rápido que el Whisper original y gasta bastante menos RAM, sobre todo con
cuantización `int8` (sección 3.2).

Las piezas que trae y para qué sirve cada una:

| Pieza | Qué hace | Librería |
|---|---|---|
| Lector de audio | Abre archivos (.wav, .mp3, etc.) y los pasa a 16 kHz mono | `av` (PyAV, FFmpeg embebido) |
| VAD | Detecta dónde hay voz y dónde silencio | Silero VAD sobre `onnxruntime` |
| Feature extractor | Convierte el audio en un espectrograma log-Mel (una "imagen" del sonido) | numpy |
| Modelo | Encoder + decoder de Whisper | `ctranslate2` |
| Tokenizer | Pasa los números que devuelve el modelo a texto | `tokenizers` |
| Descarga de modelos | Baja el modelo de Hugging Face la primera vez | `huggingface_hub` |

---

## 2. Qué pasa por dentro cuando transcribís

```
audio (array float32, 16 kHz, mono)
   │
   ├─ 1. VAD (si vad_filter=True): marca los tramos con voz, tira los silencios
   │
   ├─ 2. Corta en ventanas de 30 segundos (Whisper siempre "mira" de a 30 s)
   │
   ├─ 3. Cada ventana → espectrograma log-Mel (128 bandas en large-v3 / turbo, 80 en los otros)
   │
   ├─ 4. ENCODER: "escucha" la ventana entera de una y la resume en vectores
   │
   ├─ 5. DECODER: escribe el texto token por token (un token ≈ un pedazo de palabra),
   │      mirando lo que dijo el encoder y lo que ya escribió
   │      └─ beam search: evalúa varias continuaciones a la vez y se queda con la mejor
   │
   ├─ 6. Controles de calidad: si el resultado parece basura, reintenta con más "temperatura"
   │
   └─ 7. Devuelve segmentos: [inicio, fin, texto]
```

### 2.1 Encoder y decoder: por qué importa
- El **encoder** procesa 30 s de audio de una sola pasada. Su costo es casi fijo por ventana.
- El **decoder** trabaja de a un token por vez, así que su costo crece con la cantidad de texto.
- **large-v3-turbo** es large-v3 con el decoder recortado de 32 capas a **4**. Por eso escribe mucho más
  rápido y la calidad casi no cambia: lo que "entiende" el audio es el encoder, que quedó entero.

### 2.2 Los segmentos son un generador (importante)
```python
segments, info = model.transcribe(audio)   # esto vuelve casi al instante...
for s in segments:                         # ...el trabajo de verdad pasa ACÁ
    print(s.text)
```
`transcribe()` solo prepara todo (y corre el VAD y la detección de idioma). El modelo arranca recién
cuando recorrés `segments`. Si nunca lo recorrés, no transcribe nada. Si lo recorrés dos veces, la
segunda vez viene vacío: guardalo en una lista si lo necesitás de nuevo.

### 2.3 Qué trae cada segmento
| Campo | Qué es |
|---|---|
| `start`, `end` | Segundos de inicio y fin dentro del audio |
| `text` | El texto (suele venir con un espacio adelante: usar `.strip()`) |
| `avg_logprob` | Qué tan seguro estaba el modelo. Más cerca de 0 = más seguro. Debajo de -1 = dudoso |
| `no_speech_prob` | Probabilidad de que el tramo sea silencio o ruido y no voz |
| `compression_ratio` | Si es muy alto (> 2.4), el texto se repite en loop: típica alucinación |
| `temperature` | Con qué temperatura salió (0 = primer intento; más alto = tuvo que reintentar) |
| `words` | Lista de palabras con sus tiempos, solo si pediste `word_timestamps=True` |

Y `info` trae `language`, `language_probability`, `duration` (audio total) y
`duration_after_vad` (lo que quedó después de sacar los silencios).

---

## 3. `WhisperModel(...)`: cargar el modelo

```python
WhisperModel(model_size_or_path, device="auto", compute_type="default",
             cpu_threads=0, num_workers=1, download_root=None, local_files_only=False)
```

### 3.1 Qué modelo
Se puede poner el nombre corto (lo baja solo) o la ruta a una carpeta con un modelo ya convertido.

Los modelos se bajan en float16 y CTranslate2 los convierte a int8 al cargarlos, por eso en RAM
ocupan más o menos la mitad que en disco (valores aproximados):

| Nombre | Descarga | RAM en int8 | Comentario |
|---|---|---|---|
| `tiny`, `base` | 75-150 MB | <100 MB | Muy rápidos, flojos en español |
| `small` | ~0.5 GB | ~0.3 GB | Rápido, aceptable para frases cortas y claras |
| `medium` | ~1.5 GB | ~0.8 GB | Bueno, pero en CPU es lento: decoder de 24 capas |
| `large-v3` | ~3 GB | ~1.6 GB | La mejor calidad, el más lento |
| `large-v3-turbo` / `turbo` | ~1.6 GB | ~0.8 GB | Calidad muy cerca de large-v3, mucho más rápido. **El que usamos** |
| `distil-*` | — | — | Versiones "destiladas", entrenadas sobre todo para inglés: no sirven para nosotros |

Los terminados en `.en` son solo inglés. Para español, siempre los multilingües.

Se descargan a `C:\Users\cacho\.cache\huggingface\hub`. Con `download_root="carpeta"` se cambia el lugar.

### 3.2 `compute_type`: con qué precisión hace las cuentas
| Valor | Qué es | En esta PC |
|---|---|---|
| `float32` | Precisión completa | Lento, mucha RAM |
| `int16` | Enteros de 16 bits | Intermedio |
| `int8` | Pesos en enteros de 8 bits (cuantización) | **El más rápido; el que usamos** |
| `int8_float32` | Pesos en int8, algunas cuentas en float32 | En CPU es prácticamente lo mismo que `int8` |

La cuantización achica los pesos del modelo a 1 byte cada uno: ocupa ~4 veces menos y la CPU hace
más cuentas por ciclo. La pérdida de calidad en transcripción es mínima.
Para ver qué soporta la CPU: `ctranslate2.get_supported_compute_types("cpu")`.
En esta PC: `float32, int16, int8, int8_float32`.

### 3.3 `cpu_threads` y `num_workers`
- **`cpu_threads`**: cuántos hilos usa CTranslate2 para las cuentas. Con `0` usa el valor por defecto,
  que es **4**. En esta PC (12 hilos) es poco: hay que ponerlo a mano. El valor justo lo sacamos con
  `bench.py` (sección 7).
- **`num_workers`**: cuántas transcripciones pueden correr *al mismo tiempo* si llamás a `transcribe()`
  desde varios hilos de Python. Cada worker usa `cpu_threads` hilos. Para una sola transcripción a la
  vez, `1`.

### 3.4 Sin internet
Una vez descargado el modelo: `local_files_only=True` o la variable de entorno `HF_HUB_OFFLINE=1`.
Así el arranque no intenta conectarse.

---

## 4. `model.transcribe(...)`: los parámetros que importan

Valores por defecto de la versión 1.2.1:

### 4.1 Idioma y tarea
| Parámetro | Defecto | Para qué |
|---|---|---|
| `language` | `None` (detecta solo) | Ponerlo en `"es"` saltea la detección: más rápido y no se equivoca de idioma |
| `task` | `"transcribe"` | `"translate"` traduce al inglés en vez de transcribir |

### 4.2 Búsqueda (velocidad contra calidad)
| Parámetro | Defecto | Para qué |
|---|---|---|
| `beam_size` | `5` | Cuántas continuaciones evalúa en paralelo. `1` = greedy, la más rápida |
| `best_of` | `5` | Candidatos cuando reintenta con temperatura > 0 |
| `patience` | `1` | Cuánto sigue buscando el beam search antes de cortar |
| `length_penalty`, `repetition_penalty`, `no_repeat_ngram_size` | `1`, `1`, `0` | Castigar frases largas o repetidas. Casi nunca hace falta tocarlos |

### 4.3 Controles contra alucinaciones (el "plan B")
Whisper a veces inventa texto (en silencios, en ruido, o repitiendo una frase en loop). Para eso
evalúa cada ventana y, si el resultado no pasa los controles, la reintenta con más temperatura
(más "creatividad"):

| Parámetro | Defecto | Qué controla |
|---|---|---|
| `temperature` | `[0.0, 0.2, 0.4, 0.6, 0.8, 1.0]` | Temperaturas a probar en orden. Con `0.0` sola, nunca reintenta (más rápido, pero sin plan B) |
| `compression_ratio_threshold` | `2.4` | Si el texto comprime demasiado (está repetido), reintenta |
| `log_prob_threshold` | `-1.0` | Si el modelo está muy inseguro, reintenta |
| `no_speech_threshold` | `0.6` | Si cree que es silencio y además está inseguro, descarta el tramo |
| `hallucination_silence_threshold` | `None` | Con `word_timestamps=True`: saltea silencios largos donde suele inventar |

### 4.4 Contexto
| Parámetro | Defecto | Para qué |
|---|---|---|
| `condition_on_previous_text` | `True` | Le pasa a cada ventana el texto de la anterior. Ayuda a la coherencia, pero si se equivoca, el error se arrastra (loops). En audios largos conviene `False` |
| `initial_prompt` | `None` | Texto de "contexto" para la primera ventana. Sirve para enseñarle vocabulario: nombres, marcas, términos |
| `hotwords` | `None` | Palabras que querés que reconozca mejor. Se pasa en **cada** ventana de 30 s. **Lo usamos** (sección 6.2 bis): arregló todos los nombres propios |
| `prefix` | `None` | Fuerza cómo empieza el texto de la primera ventana |

### 4.5 VAD
| Parámetro | Defecto | Para qué |
|---|---|---|
| `vad_filter` | **`False`** en `WhisperModel.transcribe` | Activarlo saltea los silencios: menos audio = más rápido y menos alucinaciones |
| `vad_parameters` | `None` | Ajustes finos (abajo) |

`vad_parameters` acepta un dict con:
- `threshold` (0.5): qué tan seguro tiene que estar de que es voz.
- `min_silence_duration_ms`: cuánto silencio tiene que haber para cortar un tramo.
- `speech_pad_ms`: margen que agrega antes y después de cada tramo de voz para no comerse palabras.
- `min_speech_duration_ms`, `max_speech_duration_s`: tramos mínimos y máximos.

### 4.6 Tiempos por palabra
`word_timestamps=True` agrega `s.words` con el inicio y fin de cada palabra. Cuesta algo de tiempo
extra. Útil para subtítulos o para resaltar palabras; para un asistente de voz no hace falta.

---

## 5. `BatchedInferencePipeline`: varias ventanas a la vez

```python
from faster_whisper import BatchedInferencePipeline
batched = BatchedInferencePipeline(model=model)
segments, info = batched.transcribe(audio, language="es", batch_size=8)
```

En vez de procesar las ventanas de 30 s una por una, las corta con el VAD y procesa `batch_size`
juntas. Diferencias con el modo normal:
- `vad_filter` viene en `True` por defecto (lo necesita para cortar).
- No usa `condition_on_previous_text`: cada pedazo se transcribe sin contexto del anterior.
- En GPU es muchísimo más rápido. En CPU la ganancia depende: si la CPU ya está al 100% con un solo
  pedazo, procesar varios juntos no la hace ir más rápido. Lo medimos en `bench.py`.
- Para audios cortos (unos segundos, como un comando de voz) no tiene sentido: hay un solo pedazo.

---

## 6. Cómo lo usamos nosotros

### 6.1 El flujo
```
grabacion.py  grabar2()  ──►  array float32, mono, 16 kHz  ──►  procesamiento.py  transcribir()
                                     (sin pasar por archivo)
```
`grabar2()` ya graba exactamente en el formato que quiere Whisper, así que el array va directo al
modelo. Guardar el `.wav` es opcional (para escucharlo o para debug).

El modelo se carga con `obtener_modelo()` la primera vez que hace falta y después se reutiliza.
Importar `procesamiento.py` desde otro script (como hace `bench.py`) **no** carga el modelo.

### 6.1 bis El asistente: `transcribir1.py`
```
inicializar (una vez): modelo + hotwords + ruido de fondo + voz pregrabada
        │
        ▼
"¿En qué te puedo ayudar?"  ──►  ESPACIO  ──►  "te escucho"  ──►  grabar4()
                                                                      │
                     ┌────────────────────────────────────────────────┘
                     │  hilo principal: graba y corta ventanas de ~25-30 s (en una pausa)
                     │        │ cola
                     │        ▼
                     │  hilo transcriptor: transcribe cada ventana MIENTRAS se graba la siguiente,
                     │                     con el texto de las 2 anteriores como contexto
                     ▼
2 s de silencio ──► última ventana ──► juntar textos ──► 2026-11-29/HH-MM-SS.wav + .txt
```
- **Voz:** Windows SAPI (voz Sabina, es-MX) con un VBScript. Las frases fijas se pregraban a `.wav`
  al inicializar y después se reproducen con `winsound`, sin esperar a que arranque `cscript`.
- **Corte:** `grabar4()` mide el RMS de cada bloque de 64 ms. Termina con 2 s de silencio después de
  que empezaste a hablar, y te da 5 s de margen para arrancar.
- **Contexto:** se pasa como `initial_prompt`, recortado a 300 caracteres, porque el contexto, los
  hotwords y lo que escribe Whisper comparten un espacio de 448 tokens.
- **Un solo modelo:** transcribe una ventana en ~12 s y cada ventana son ~30 s de audio, así que nunca
  se atrasa. Dos modelos se repartirían los 10 hilos y la última ventana tardaría más.
- `latency="high"` en el micrófono: buffer más grande para no perder audio mientras la CPU transcribe.

### 6.2 La configuración y por qué
```python
psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)

modelo = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8", cpu_threads=10)

segments, info = modelo.transcribe(audio, language="es", beam_size=1, vad_filter=True,
                                   hotwords=cargar_hotwords())   # lee hotwords.json
```

| Decisión | Por qué |
|---|---|
| Prioridad `BELOW_NORMAL` | Usa toda la CPU libre, pero si otro programa la pide, Windows le da prioridad al otro. La PC no se cuelga |
| Modelo cargado **una sola vez**, al arrancar | Cargar tarda segundos y ocupa RAM. Nunca crear un `WhisperModel` por cada audio |
| `large-v3-turbo` | Mejor relación calidad/velocidad para español en CPU |
| `device="cpu"` | La GPU de esta PC es una Intel Iris Xe integrada: faster-whisper solo usa GPUs NVIDIA (CUDA) |
| `compute_type="int8"` | Lo más rápido en CPU, con pérdida de calidad mínima |
| `cpu_threads=10` | El defecto (4) desaprovecha la PC. Medido: 10 es lo más rápido, con 12 no mejora (sección 7) |
| `language="es"` | Saltea la detección de idioma |
| `beam_size=1` | Medido: beam 5 o 10 dan exactamente el mismo texto y tardan más (sección 7) |
| `vad_filter=True` | Imprescindible: sin VAD, turbo alucinó en el silencio y tardó el doble (sección 7) |
| `hotwords` desde `hotwords.json` | Arregló todos los nombres propios: WER 11.1% → 0%, sin tardar más (sección 7) |

### 6.2 bis `hotwords.json`
```json
{
  "_ayuda": "…",
  "contactos": ["Paola", "Pao", "Cacho", "Jaim", "Juaneli"],
  "grupos": ["Industrial Frigochaco"],
  "lugares": ["portería"],
  "comandos": ["mandale"]
}
```
`"comandos": ["mandale"]` está porque Whisper "corrige" el voseo rioplatense a la forma neutra
("mandarle"). Con la palabra en los hotwords sale bien. Si aparecen otras (`llamalo`, `fijate`,
`decile`…), se agregan acá.
- `cargar_hotwords()` (en `procesamiento.py`) junta todas las listas en un solo texto
  ("Paola, Pao, Cacho, …"). Las claves que empiezan con `_` se ignoran: sirven de comentario.
- Se lee en cada transcripción: editás el JSON y la próxima transcripción ya lo usa.
- Las categorías son solo para ordenar. Se pueden agregar las que quieras (`"comandos"`, `"productos"`…).
- Avisa si la lista pasa los ~223 tokens, que es lo máximo que usa faster-whisper (el resto se corta).
  Los tokens se cuentan con el mismo tokenizer del modelo.
- Si no existe el archivo o está vacío, transcribe sin hotwords.

### 6.3 Cómo leemos los .wav
`cargar_wav()` (en `procesamiento.py`) lee con `scipy.io.wavfile.read` y acomoda el audio:
estéreo → mono, `int16` → float32 entre -1 y 1, y cualquier frecuencia → 16 kHz con
`scipy.signal.resample_poly` (por ejemplo `prueba.wav`, que es una grabación vieja a 44.100 Hz).
`bench.py` usa la misma función importándola, así hay una sola versión.

### 6.4 Cómo medimos la fidelidad (`wer.py`)
- **WER** = palabras que hay que cambiar, agregar o borrar para llegar al texto correcto, dividido
  por la cantidad de palabras del texto correcto. 0% = perfecto.
- La referencia es un `.txt` con el mismo nombre que el audio (`prueba3.wav` → `prueba3.txt`).
- Antes de comparar normaliza: minúsculas, sin puntuación, sin tildes y con **los números pasados a
  palabras** con un diccionario propio, sin librerías ("3" = "tres", "beta2" = "beta dos",
  21000 = "veintiún mil", hasta 999.999.999).
- `diferencias()` muestra qué palabras faltan y cuáles sobran. Alinea las dos frases con `difflib`
  (viene con Python), así cada cambio aparece en su lugar aunque la palabra se repita en otro lado.
- Lo usan `procesamiento.py` (si hay `.txt`, muestra el WER al final) y `bench.py`.

### 6.5 Archivos del proyecto
| Archivo | Qué es |
|---|---|
| `grabacion.py` | Graba del micrófono. `grabar2()` graba hasta Ctrl+C y devuelve el array. `python grabacion.py nombre.wav` |
| `procesamiento.py` | Carga el modelo (una vez), lee .wav y hotwords, y transcribe. `python procesamiento.py prueba3.wav` |
| `hotwords.json` | Vocabulario que tiene que salir bien: contactos, grupos, lugares, comandos |
| `transcribir1.py` | **El asistente**: ESPACIO, hablás, transcribe mientras hablás y guarda audio y texto. 2 modelos, adelanto de la última ventana, corte a los 5 s de silencio |
| `transcribir2.py` | El mismo asistente para debugging: además guarda `wer_HH-MM-SS.txt` comparando contra `guion2.txt` |
| `transcribir_archivo.py` | Archivos largos ya grabados: modos secuencial, paralelo (2 modelos) y batched |
| `comparar_wer.py` | Transcribe una grabación con varias variantes (hotwords, prompt, beam) y compara el WER |
| `diagnostico.py` | Por cada error: recorte `.wav`, imagen (volumen + espectrograma) y retranscripción con variantes (turbo, sin estilo, large-v3; un modelo cargado por vez). Sale en `diag_<audio>/` |
| `analisis_audio.py` | Estadísticas del audio (volumen, saturación, ruido, pausas), espectrograma de toda la toma y cruce de cada error con el audio |
| `grabar_y_analizar.py` | Graba una toma y genera espectrograma + estadísticas, sin modelo: para probar el micrófono |
| `transcribir3.py` | `transcribir2.py` + `prueba_HH-MM-SS.txt` (WER, audio, causa probable de cada error) + imágenes y recortes por error |
| `pruebas\ablacion2.py` | Ablación del modelo y de TODAS las combinaciones de correcciones, con caché; usa `pruebas\set_pruebas.json` |
| `setup.ps1` | Modo "Mejor rendimiento" + micrófono al 80%; tarea programada al iniciar sesión |
| `llm\` | Planificación del LLM local (`caminos_llm_local.md`, `plan_de_pruebas.md`) |
| `estilo.txt` | Frase de ejemplo en voseo que va como `initial_prompt` (se lee en cada transcripción) |
| `correcciones.json` / `correcciones.py` | Postprocesado: reglas para errores fijos. Solo de guiones confiables |
| `guion3.txt` … `guion5.txt` | Guiones confiables (leídos al 100%) |
| `guion6.txt` / `guion7.txt` + `.wav` | Fragmentos de video de YouTube, otra voz |
| `guion.txt` | Guion 1: 28 comandos de WhatsApp. Resultados con reserva (posibles errores de lectura) |
| `guion2.txt` | Guion 2: 16 comandos con lo que falló en el 1. **Referencia oficial** |
| `AAAA-MM-DD/` | Carpetas que crea `transcribir1.py`: una por día, con `HH-MM-SS.wav` y `HH-MM-SS.txt` |
| `wer.py` | Normalización (números a palabras) y cálculo del WER |
| `bench.py` | Benchmark de configuraciones de turbo, con tiempos y WER |
| `prueba2.wav` / `.txt` | 17.4 s, "Voy a dar un mensaje que diga…" (la referencia puede tener un error al principio) |
| `prueba3.wav` / `.txt` | 26.0 s, comandos de voz con nombres ("Tengo mensajes nuevos? Entrar al chat con Paola…"). **Referencia principal**. Reemplazó al de "Tres tristes tigres" (29.1 s), que ya no existe |
| `prueba4.wav` / `.txt` | 39.5 s (2 ventanas), comandos largos con nombres, voseo y números |
| `bench_resultados*.txt` | Salidas de las corridas del benchmark |
| `setup.ps1` | Configuración de la PC (modo "Mejor rendimiento") |
| `MAQUINA_Y_WHISPER.md` | Specs de la PC y configuración del sistema |
| `mejoras.md` | Pendientes y hechos |

### 6.5 bis Idea a futuro: Whisper con OpenVINO (pendiente de confirmación)
faster-whisper (CTranslate2) solo aprovecha GPUs NVIDIA; la Iris Xe de esta PC queda sin usar.
OpenVINO GenAI tiene un `WhisperPipeline` que puede correr Whisper en la CPU o en la GPU integrada.
Queda anotado para probar más adelante, en un venv aparte y **solo con confirmación del usuario**.
Detalle de qué medir en `mejoras.md` ("Idea a futuro: Whisper con OpenVINO").

### 6.6 Problemas conocidos en esta instalación
- **No pasar rutas de archivo a `transcribe()` ni usar `decode_audio()`.** Con `av` 19, faster-whisper
  1.2.1 falla con `TypeError: open() got an unexpected keyword argument 'metadata_errors'`.
  Por eso siempre le pasamos un array ya cargado. Alternativa si algún día hace falta leer mp3:
  instalar una versión anterior de `av` (`pip install "av<15"`) o convertir antes con ffmpeg.
- **Aviso de symlinks de Hugging Face.** Windows sin modo desarrollador no permite symlinks, así que
  el caché de modelos usa copias. Funciona igual. `procesamiento.py` y `bench.py` ya lo apagan con
  `HF_HUB_DISABLE_SYMLINKS_WARNING=1`.
- **Aviso "unauthenticated requests to the HF Hub".** Solo afecta la velocidad de descarga. No hace
  falta token para bajar estos modelos.

---

## 7. Benchmark (`bench.py`)

Mide el **factor de tiempo real (RTF)**: lo que tarda dividido lo que dura el audio. RTF 0.5 = tarda
la mitad de lo que dura el audio. Menos es mejor.

También mide el **WER** (porcentaje de palabras erradas) si hay un `.txt` con el mismo nombre que
el audio (`prueba3.wav` → `prueba3.txt`). Antes de comparar normaliza: minúsculas, sin puntuación,
sin tildes y números pasados a palabras con un diccionario propio ("3" = "tres", "beta2" = "beta dos").

- `python bench.py --audio prueba3.wav`: turbo con distintas configuraciones, 10 hilos.
- `python bench.py --fase1`: además vuelve a medir la cantidad de hilos.

Cada medición: 1 corrida de calentamiento que no cuenta + la mejor de 2. Resultados en
`bench_resultados.txt`.

### Resultados (2026-11-29)

**Criterio:** hasta 30 s de procesamiento está bien; lo que manda es la fidelidad.

#### Hilos: large-v3-turbo, beam 1 (audio de 11.6 s)
| Hilos | 4 | 6 | 8 | **10** | 12 |
|---|---|---|---|---|---|
| Tiempo | 18.4 s | 15.8 s | 12.8 s | **11.0 s** | 11.1 s |

10 hilos es el punto justo: 12 no mejora, y así quedan 2 libres para el resto de la PC.

#### Modelos: `prueba2.wav` (17.4 s), 10 hilos
WER calculado contra el texto de turbo. Ojo: el usuario dijo que turbo le erró "un poco al principio",
así que la referencia no es 100% exacta en las primeras palabras.

| Modelo | beam 1 | beam 5 | WER | Error típico |
|---|---|---|---|---|
| small | 3.5 s | 4.1 s | 18.2% | "y le aceptar", "timurato", "noñó" |
| medium | 8.8 s | 10.7 s | 6.1% | "para dar" / "quiero dar" al principio |
| **large-v3-turbo** | **11.5 s** | **12.0 s** | referencia | — |
| large-v3 | 15.4 s | — | 3.0% | "voy a dejar" en vez de "voy a dar" |

Turbo es el mejor: más fiel que los chicos y más rápido y liviano que large-v3 (1.1 GB contra
1.8 GB de RAM).

#### Configuraciones de turbo: "Tres tristes tigres…" (29.1 s, con 2 s de silencio al inicio), 10 hilos
Referencia exacta, 43 palabras: *"Tres tristes tigres tragaban trigo en un trigal, la raíz cuadrada de
nueve es tres, mandar un mensaje a Cacho que diga que el modelo de lenguaje está funcionando
perfecto, mandar un mensaje a Jaim que diga tengo listo el prototipo beta dos"*. Era el
`prueba3.wav` original; después se grabó encima otro audio con el mismo nombre.

| Configuración | Tiempo | RTF | WER |
|---|---|---|---|
| **base: beam 1** | **11.7 s** | **0.40** | **2.3%** |
| prioridad normal | 11.5 s | 0.39 | 2.3% |
| beam 5 | 12.4 s | 0.43 | 2.3% |
| beam 10 | 13.6 s | 0.47 | 2.3% |
| beam 5 + patience 2 | 12.4 s | 0.43 | 2.3% |
| beam 5 + best_of 10 | 12.7 s | 0.44 | 2.3% |
| beam 5 + tiempos por palabra | 12.9 s | 0.44 | 2.3% |
| beam 5 **sin VAD** | 25.3 s | 0.87 | **34.9%** ❌ |

- Todas las configuraciones con VAD dieron **el mismo texto**: 1 sola palabra errada de 43 (faltó el
  "es" de "nueve es tres"). "Cacho", "Jaim" y el principio salieron perfectos.
- Buscar más (beam 5/10, `patience`, `best_of`) **no mejora nada**: beam 1 ya llega al techo.
- **Sin VAD alucina**: inventó "1 1 1 1…" catorce veces en el silencio del final y tardó el doble.
- Prioridad baja contra normal: mismo tiempo, así que Windows no frena la transcripción.

#### Hotwords: `prueba3.wav` actual, comandos de voz (26.0 s), 10 hilos, beam 1
Referencia: *"¿Tengo mensajes nuevos? Entrar al chat con Paola, reproducir el último audio, mandar un
mensaje gracias, mandar un sticker gracias Pao, escribir a portería, buen día, reporte diario, mandar
mensaje de agradecimiento al grupo Industrial Frigochaco"*.

| Configuración | Tiempo | WER | Errores |
|---|---|---|---|
| sin hotwords | 11.9 s | 11.1% | "Paula", "Pau", "Frigo Chaco" |
| `hotwords="Paola, Pao, Frigochaco"` | 11.6 s | **0%** | ninguno (pero salió sin puntuación) |
| `hotwords="Paola, Pao, Industrial Frigochaco, portería"` | 11.6 s | **0%** | ninguno, con comas como el original |
| `hotwords.json` completo (+ Cacho, Jaim) desde `procesamiento.py` | 11.6 s | **0%** | ninguno |

- Todos los comandos salieron bien desde el principio. Lo único que fallaba eran **nombres propios**,
  y `hotwords` los arregló todos sin costo de tiempo.
- Los hotwords cambian también **la puntuación** (con la primera lista salió sin comas ni puntos).
- Con hotwords el resultado vino en **un solo segmento** (1.7 → 23.0 s) en vez de 10. Importa si más
  adelante queremos separar los comandos por segmento.
- Falta comprobar con más audios que no meta esos nombres donde no se dijeron.

#### `chunk_length`: ventanas más cortas para comandos cortos
Pedazos de 2-3 s de `prueba3.wav`, con hotwords:

| Pedazo | cl=30 | cl=20 | cl=15 | cl=10 |
|---|---|---|---|---|
| "Tengo mensajes nuevos" (2.4 s) | 11.3 s | 10.9 s | 11.0 s | 11.6 s |
| "Escribir a portería" (2.1 s) | 10.9 s | 10.9 s | 11.1 s | 10.9 s |

**No cambia nada:** faster-whisper rellena cada ventana hasta 30 s antes del encoder, que es lo que
más tarda. Descartado. Conclusión: **~11 s es el piso por ventana** con turbo en esta PC.

#### Transcribir mientras se graba: `prueba4.wav` (39.5 s, 2 ventanas)
Probado con `transcribir1.py` y un micrófono simulado que entrega el audio a velocidad real.

| Forma | Espera después de callarte | WER |
|---|---|---|
| Todo junto al final (`procesamiento.py`) | 23.2 s | 7.5% |
| **Por ventanas en paralelo (`transcribir1.py`)** | **11.3 s** | 7.5% |
| Todo junto + "mandale" en hotwords | 23.0 s | 4.5% |
| Con la referencia corregida (dijo "mensaje", no "audio") | — | **3.0%** |

- Ventana 1: cortada en una pausa a los 25.2 s, transcripta en 11.8 s mientras seguía la grabación.
- Ventana 2: 13.9 s de audio, transcripta en 11.3 s.
- **Mismo texto** por ventanas que todo junto: el corte y el contexto no empeoran la calidad.
- Único error final: "retirarlo tuyo" por "retirar lo tuyo". Suenan igual: no hay forma acústica de
  distinguirlos.

#### Guion 1 (`guion.txt`, 28 comandos de WhatsApp, 261 palabras) — ⚠️ resultados con reserva
**Puede haber errores de lectura:** al leer el guion es posible que se hayan dicho algunas frases
distinto a como están escritas (por ejemplo "mañana **paso a las nueve**" en vez de "mañana **a las
nueve paso**"). No se escuchó la grabación para confirmarlo. Por eso estos WER son una cota alta,
no el valor real, y **no se usan como referencia** del progreso: esa pasa a ser el guion 2, leído
con cuidado. Sí valen para comparar variantes entre sí, porque todas usan la misma grabación y los
mismos posibles errores.

| Grabación | Condición | WER |
|---|---|---|
| `19-32-34` | Se cortó al comando 21 (el silencio para cortar estaba en 2 s; se volvió a 5 s) | 4.0% sobre lo leído |
| `19-37-30` | Completa, 111.5 s, 5 ventanas, en vivo con `transcribir2.py` | 5.4% |

Variantes sobre `19-37-30` con `comparar_wer.py` (archivo entero, no por ventanas):

| Variante | WER |
|---|---|
| hotwords actuales | 7.7% |
| + voseo en hotwords ("Respondele, Escribile, Llamá a, Mandá…") | 21.8% ❌ alucina en loop |
| **+ `initial_prompt` de estilo** (frase de ejemplo con voseo) | **4.2%** ✅ |
| + voseo + prompt | 12.3% ❌ repitió "escribile a Cacho" 8 veces |
| + voseo + prompt + beam 5 | 12.3% ❌ |

- **Listas largas de verbos en `hotwords` provocan loops:** el modelo repite esas palabras sin
  parar. Los hotwords quedan solo para nombres, grupos y lugares (más "mandale", que no causó problemas).
- **El `initial_prompt` con un ejemplo de estilo funciona:** muestra cómo se escribe el voseo sin
  forzar palabras sueltas.
- Errores que quedan con el prompt (voseo neutralizado): "Escribí a la" (Escribile a),
  "Reenviarle" (Reenviale), "Mandó" (Mandá), "revisa el" (revise al), "al grupo" (del grupo).
- El "paso" que falta en todas las variantes es muy probablemente un error de lectura.
- El 7.7% del archivo entero contra el 5.4% en vivo: en vivo transcribe por ventanas con contexto.

#### Guiones 2 a 5 — set de referencia confiable (leídos al 100%)
| Guion | Qué prueba | Palabras |
|---|---|---|
| `guion2.txt` | Lo que falló en el guion 1 (Llamá a, Escribile, Respondele, Reenviale, Mandá…) | 134 |
| `guion3.txt` | Validación con frases nuevas; "Leeme" al inicio; llego/salgo | 140 |
| `guion4.txt` | Palabras difíciles: voseo nuevo (Decile, Avisale, Fijate…), números, vocabulario del frigorífico | 160 |
| `guion5.txt` | Guion largo (~3 min) con todo lo difícil repetido varias veces | 423 |

**Cómo fue mejorando** (WER crudo del modelo, sin `correcciones.json`):

| Cambio | Efecto medido |
|---|---|
| `initial_prompt` de estilo (`estilo.txt`) | guion 2: 9.7% -> 3.7% (archivo entero) |
| Voseo en hotwords | ❌ 21.8%, loops. Descartado |
| hotwords "llego, salgo" / beam 5 | ❌ guion 2: 2.2% -> 3.0%. Descartado |
| Micrófono abierto antes de "te escucho" | La primera palabra ya no se pierde |
| Cortar ventanas solo en pausas de 0.4 s | guion 4: 3.1% -> 0.6% (se recuperó "cero") |
| Vocabulario del rubro en hotwords + estilo ampliado (variante D) | guiones 2-5: 24 -> 19 errores (2.8% -> 2.2%) |

**Errores que quedan** (guiones 2-5 con D, 19 en ~855 palabras): "salvo"/"llevo" por
"salgo"/"llego" (×3), "el"/"al" cruzados (×2), "Recordale" -> "Respondele", "Decile a" -> "Deci la",
"depósito" -> "reposito", "leídos" -> "leído", "revisen" -> "revisa", "paga" -> "pagada",
"Pao" -> "Paola", "reenviarle" (lo arregla la corrección 1).

`correcciones.json` (postprocesado) suma poco una vez que el estilo funciona, y una regla mal
pensada empeora ("que diga que", que se sacó). Se mide aparte del WER crudo.

#### Guiones 6 y 7 — audio de videos (otra voz, otra calidad)
Fragmentos bajados con yt-dlp y pasados a 16 kHz mono. Sin ningún ajuste para esas voces:
- `guion6.wav` (0:00-0:15): 2 diferencias en 44 palabras, ninguna cambia el sentido ("bueno" lo
  dice otra persona; "bodas"/"boda"). Se dejan contar a propósito.
- `guion7.wav` (0:00-0:25): 4 diferencias en 47 palabras, todas typos o dudas del guion
  ("bajata", "aver", "¿no?"). El modelo transcribió bien.

#### Ablación y saturación (2026-11-30)
- **Ablación** (detalle en `mejoras.md`): estilo + hotwords bajan el error de las grabaciones de
  64 a 10 (8.9% -> 1.4%) **sin cambiar el grupo de control** (videos: 3 = 3), y sacan los inventos
  (13 -> 0). Placebos: un estilo de otro tema casi no ayuda y hotwords inventados empeoran. El
  contexto entre ventanas no aportó (9 contra 10 errores).
- **Saturación**: los errores que no arreglaba ningún modelo ("Recordale" -> "Respondele",
  "Escribile" -> "escribir") caían en audio saturado. Con el micrófono más bajo (guion 9) no
  aparecieron. Hoy el micrófono queda en 80%.
- **Guion 9**, contexto variado y nombres nuevos: WER 3.7%. Es la medida más honesta de cómo
  generaliza, porque no se ajustó nada mirándolo.

#### Muletillas
`wer.py` ignora "eh", "ehh", "em", "mmm", "ah" en los dos textos: Whisper las saca a propósito
y al asistente no le aportan nada.

#### Lecciones del camino
- **Escuchar la grabación antes de confiar en su `.txt`.** Dos veces el "error del modelo" era un
  error de la referencia escrita a mano ("está" que faltaba, "audio" en vez de "mensaje").
- **Whisper neutraliza el voseo** ("mandale" → "mandarle"). Se arregla con hotwords.
- **Un pedazo de ruido arruina toda la ventana de 30 s.** Al pegar `prueba.wav` (ruido sin voz)
  con `prueba2.wav`, todos los modelos alucinaron ("¡Suscríbete al canal!", "Gracias por ver el
  vídeo"), incluso la parte que sola salía perfecta.
- **Un silencio corto antes de hablar ayuda:** con `prueba2.wav` turbo le erró al principio; con
  `prueba3.wav` (2 s de silencio) el principio salió perfecto.
- **El costo es por ventana de 30 s:** un audio de 6 s tarda casi lo mismo que uno de 29 s (~11-12 s).
- **Batched no gana nada en CPU** con audios cortos (11.1 s contra 11.0 s).
- Los audios grabados llegan a ±1.0: el micrófono satura en los picos. No afectó el resultado,
  pero conviene hablar un poco más lejos o bajar la ganancia.

#### Configuración elegida
```python
WhisperModel("large-v3-turbo", device="cpu", compute_type="int8", cpu_threads=10)
modelo.transcribe(audio, language="es", beam_size=1, vad_filter=True,
                  hotwords=cargar_hotwords())   # con prioridad BELOW_NORMAL
```
~12 s por ventana de hasta 30 s de audio. WER 2.3% en "Tres tristes tigres", **0% en comandos con
nombres** (`prueba3`) y **3.0% en comandos largos** (`prueba4`) gracias a los hotwords. Con
`transcribir1.py`, el texto está listo ~11 s después de que te callás, dure lo que dure el audio.
Lo que queda: confirmarlo con un set de 20-30 audios propios (ver `mejoras.md`).

Pista sobre el "es" que faltaba en "Tres tristes tigres": en la salida de `procesamiento.py` los segmentos cortaban justo ahí
("…de 9" termina en 10.1 s y "3" empieza en 10.1 s). Puede que el VAD lo haya recortado: probar
`vad_parameters` con más `speech_pad_ms`.

#### ¿Por qué no un modelo más grande o float32 si sobra RAM?
- La RAM no es el límite, la CPU sí: un modelo más grande hace más cuentas por ventana y tarda más.
- large-v3 es el Whisper más grande que existe, y en nuestras pruebas fue más lento y menos fiel
  que turbo.
- `float32` en vez de `int8`: estimado 2-3 veces más lento (podría pasar los 30 s), y en Whisper la
  diferencia de WER suele ser de menos de medio punto. **Decisión: quedarse en int8.**
