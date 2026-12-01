# Mejoras: hecho y pendiente - transcripción con faster-whisper

> **Resumen general y prioridades: [`ANALISIS_TRANSCRIPCION.md`](ANALISIS_TRANSCRIPCION.md)**
> (2026-11-30). Batería lista para correr: `pruebas\correr_todo.ps1`.

## ▶▶ ESTADO ACTUAL (2026-11-30 11:15) — leer esto primero al retomar
**Batería de transcripción TERMINADA** (11:14). Resultado completo: `pruebas\ablacion2_resultados.txt`;
análisis en `ANALISIS_TRANSCRIPCION.md`, sección 8. El relevo programado ya se borró.
✅ **Aplicados (confirmados por el usuario):** (1) `CONTEXTO_VENTANAS = 0` en `transcribir1.py` (sin
contexto entre ventanas: mejora ajuste, validación y control); (2) se sacó `me_mando` de
`correcciones.json` (no hacía nada). Quedan `reenviale` y `leeme`.
Siguiente paso: pruebas de velocidad del LLM (`llm\plan_de_pruebas.md`).

### (Estado anterior, 10:35, como historia)
- **Batería de transcripción corriendo** (`pruebas\correr_todo.ps1` -> `pruebas\ablacion2.py`, un solo
  modelo). Arrancó 09:53. Iba por la config 8 de 13 de la parte 1; faltan partes 2 (correcciones),
  3 (confianza) y 4 (robustez a voces). Avance: `pruebas\correr_todo_log.txt`.
  Resultado final: `pruebas\ablacion2_resultados.txt`.
- **Relevo**: tarea programada "linkgestion - continuar bateria" (`pruebas\continuar_bateria.ps1`):
  si la batería se cortó (por ejemplo al cerrar la sesión), la retoma sola usando la caché
  (`pruebas\cache\`). Si terminó, no hace nada. Se puede borrar después:
  `Unregister-ScheduledTask -TaskName 'linkgestion - continuar bateria' -Confirm:$false`.
- **Supervisor** (`pruebas\supervisor.ps1`): avisa avances/cuelgues/loops; solo vive dentro de una
  sesión de Claude. Al retomar: relanzarlo en segundo plano si la batería sigue.
- **Resultados parciales (parte 1)**: base 10/14/8 (ajuste/valid-mic/control); sin estilo 28/17/7;
  estilo placebo 23/21/9; **sin contexto 9/11/7 (mejor en todo)**; sin hotwords 28/16/9; hotwords
  placebo 31/18/8; pelado 64/26/8. Conclusión parcial: estilo y hotwords mejoran la validación sin
  sesgo; sacar el contexto entre ventanas parece mejorar (decidir al final).
- **LLM**: descargas completas (`llm\plan_de_pruebas.md`); pruebas de velocidad pendientes
  (`llm\pruebas\bench_ollama.py`), después de la batería, nunca a la vez.
- Resumen general del proyecto: `ANALISIS_TRANSCRIPCION.md`.

## ▶ Para retomar (estado al cerrar, 2026-11-29 ~23:15)
No queda nada corriendo: se cerraron todos los procesos de prueba. **Regla: una prueba con modelos
por vez**, en este orden. Antes de lanzar una, fijarse que no haya otro `python.exe` corriendo.

**Decisión sobre modelos en memoria (2026-11-30):**
- **Pruebas** (`diagnostico.py`, `pruebas\*.py`): un solo modelo cargado y una sola prueba a la vez,
  para que las mediciones no se ensucien. `diagnostico.py` termina con turbo, lo libera y recién
  después carga large-v3.
- **El asistente** (`transcribir1.py` / `transcribir2.py`): 2 modelos a propósito. La PC es dedicada
  y tiene RAM de sobra; el segundo solo trabaja con la CPU libre (adelanta la última ventana) y ahorra
  ~1.1 s por comando (10.2 s contra 11.3 s). Se cambia con `CANTIDAD_MODELOS = 1`.
- No correr una prueba mientras el asistente está abierto: serían 3 modelos.

| # | Prueba | Estado |
|---|---|---|
| 1 | Comparar estilos en los guiones 3-8 | ✅ Hecho (2026-11-30): el estilo actual es el mejor (16 errores contra 31 sin estilo y 23 con uno nuevo) |
| 2 | Diagnóstico con espectrogramas de los guiones 3, 4, 5 y 8 | ✅ Hecho: carpetas `diag_*`. Los errores difíciles caen en audio saturado y no los arregla ningún modelo |
| 3 | Ablación (qué aporta y qué sesga cada cosa) | ✅ Hecho: ver "Ablación" más abajo |
| 4 | Grabar un guion nuevo con el micrófono más bajo | ✅ Hecho: guion 9 con `transcribir3.py`, WER 3.7%, sin saturación |
| 5 | Correr `ablacion2.py` completo (con el guion 9 incluido): con/sin contexto, cada categoría de hotwords, todas las combinaciones de correcciones | ⏳ Pendiente (~45 min, una prueba por vez) |

**Para grabar y probar (2026-11-30):**
- `grabar_y_analizar.py`: graba una toma y genera espectrograma (`.png`) + estadísticas
  (`_audio.txt`: volumen, saturación, ruido, señal/ruido, pausas, evaluación). Sin modelo: para
  probar el micrófono antes de grabar un guion.
- `transcribir3.py`: todo lo de `transcribir2.py` + `prueba_HH-MM-SS.txt` con WER, estadísticas
  del audio y **cada error cruzado con el audio** (saturación, corte de ventana, pausa antes,
  volumen, confianza del modelo y causa probable), espectrograma de la toma con los errores marcados
  y una imagen y un `.wav` por error. Probado con el guion 4 (micrófono simulado): WER 0.6%, el
  único error ("salgo" -> "salvo") sale como "error del modelo con audio limpio", confianza 0.96.

**Herramienta para cada guion nuevo: `pruebas\ablacion2.py`.** Se suma el guion a
`pruebas\set_pruebas.json` (grupo "microfono" o "control") y se corre:
- Parte 1, modelo: base contra sin estilo / estilo placebo / sin contexto / sin hotwords / hotwords
  placebo / pelado / cada categoría de hotwords sacada de a una.
- Parte 2, postprocesado: **todas las combinaciones de reglas** de `correcciones.json`, por grupo, y
  cada regla por separado con dónde arregla y dónde rompe. Marca las que no hacen nada o rompen.
- Guarda las transcripciones en `pruebas\cache\`: con un guion nuevo solo transcribe ese, y para
  probar reglas nuevas no usa el modelo. La primera corrida completa tarda ~40 min; `--rapido` solo la base.
- No arranca si hay otra prueba de Python corriendo.

Herramientas que conviene corregir: `diagnostico.py` ubica las palabras transcribiendo el archivo
entero de una, y en archivos largos eso genera loops y se come párrafos (guiones 4 y 5). Lo mismo
pasa con `procesamiento.py archivo.wav` y el modo "secuencial" de `transcribir_archivo.py`:
**pasarlos a ventanas**, como en vivo.

Resultados parciales del diagnóstico del guion 5 (se cortó en el error 3 de ~10):
- "Respondele" y "Recordale" -> "Respondrá": **los dos caen en audio saturado** (pico 1.00). El
  micrófono recortó justo ahí; puede ser la causa de que no distinga las palabras.
- Transcribiendo el archivo entero apareció "manda un mensaje al grupo" donde no se dijo nada: es
  casi la frase de `estilo.txt` ("Mandá un mensaje al grupo"). El estilo puede colarse como texto.

Para comparar una referencia corregida **no hace falta el modelo**: las transcripciones quedan
guardadas (`AAAA-MM-DD/HH-MM-SS.txt`, `guionN.transcripcion.txt`) y se comparan con
`pruebas\comparar_texto.py guionN.txt "texto"`.

Scripts de prueba en `pruebas\`: `validar_estilos.py`, `simular_vivo.py` (micrófono simulado a
velocidad real), `transcribir_guion.py`, `comparar_texto.py`.

**el asistente anterior desinstalado y borrado (2026-11-30, a pedido del usuario)**: desinstalador oficial +
`AppData\Local\el asistente anterior` (datos, perfil de WhatsApp, modelos, historial) + accesos directos e inicio
automático. El respaldo a la VPS no se completó (el usuario decidió que no importaba); el único
`.tar.gz` del 2026-11-29 quedó en la carpeta temporal de la sesión de Claude y se puede perder.
El qwen2.5:3b se había movido antes a `llm\modelos\ollama`. Ollama sigue instalado (lo usa el LLM).

Última actualización: 2026-11-29.

**Criterio:** hasta 30 s de procesamiento por ventana de audio (≤ 30 s) está bien. Lo que manda es
la **fidelidad**. Se descartan los trucos que ganan velocidad a costa de calidad (`chunk_length`
corto, `temperature=0`, modelos chicos).

**Decisiones tomadas:**
- **No** usar modelos fine-tuneados de Hugging Face por ahora. Nos quedamos con `large-v3-turbo` y
  mejoramos la precisión con `hotwords` / `initial_prompt` y audios propios con su texto correcto.
- **int8**, no float32: el tiempo de respuesta conseguido es el que queremos, y float32 sería 2-3
  veces más lento para una ganancia mínima o nula.
- **Sin librerías** para la conversión de números en el WER: diccionario propio en `wer.py`.

---

## ✅ Hecho (2026-11-29)

### PC y entorno
- [x] ffmpeg y winget instalados.
- [x] Python 3.13 instalado y venv rearmado (la 3.15 no tenía `onnxruntime`, que necesita el VAD).
      Venv viejo de 3.15 borrado.
- [x] Modo de energía "Mejor rendimiento" con `setup.ps1`. La tarea programada que lo repetía cada
      hora se creó y después se sacó a pedido.
- [x] Suspensión e hibernación desactivadas con la PC enchufada.

### Código
- [x] `grabacion.py`: misma lógica, comentada. `grabar2()` devuelve el array, avisa si se pierde audio
      y acepta el nombre del archivo por línea de comandos.
- [x] `procesamiento.py`:
  - 10 hilos.
  - Carga el modelo una sola vez y recién cuando hace falta (`obtener_modelo()`).
  - `cargar_wav()` convierte a 16 kHz cualquier frecuencia.
  - Acepta el archivo por línea de comandos.
  - Muestra el WER si hay `.txt`.
  - Apaga el aviso de symlinks.
- [x] `wer.py`: WER con normalización (minúsculas, sin puntuación ni tildes) y números a palabras con
      diccionario propio, hasta 999.999.999.
- [x] **Hotwords en `hotwords.json`** (contactos, grupos, lugares). `procesamiento.py` los junta, los
      pasa en cada transcripción, los relee cada vez y avisa si pasan los ~223 tokens. `bench.py`
      compara "base" contra "base + hotwords".
- [x] `bench.py`: benchmark de configuraciones de turbo, con tiempos, WER y límite de 30 s.
- [x] **`transcribir1.py`, el asistente:**
  - inicializa una vez: modelo, hotwords, ruido de fondo y voz pregrabada;
  - dice "¿En qué te puedo ayudar?";
  - con ESPACIO dice "te escucho" y graba; con ESC sale;
  - guarda `AAAA-MM-DD/HH-MM-SS.wav` y `.txt`.
- [x] **Transcribir mientras se graba:** `grabar4()` corta ventanas de ~25-30 s en una pausa. Un hilo
      las transcribe mientras se graba la siguiente, con las 2 anteriores como contexto. Con
      `prueba4` (39.5 s), el texto estuvo listo **11.3 s** después de callarse (todo junto: 23.2 s),
      con la misma calidad.
- [x] **Voz pregrabada:** las frases fijas se generan como `.wav` al inicializar y se reproducen con
      `winsound`.
- [x] **Silencio para cortar: de 5 s a 2 s**, con 5 s de margen para empezar a hablar.
- [x] `diferencias()` en `wer.py` ahora alinea con `difflib` y muestra cada cambio en su lugar.
- [x] `hotwords.json`: sumados "Juaneli" y la categoría `"comandos": ["mandale"]` (voseo).
- [x] Esquivado el problema de `av` 19: siempre se pasa un array, nunca una ruta ni `decode_audio()`.

### Benchmark (detalle en la sección 7 de `use-faster-whisper.md`)
- [x] Hilos: **10** es lo más rápido; con 12 no mejora.
- [x] Modelos: **turbo** es el más fiel. small 18.2% de WER, medium 6.1%, large-v3 más lento y le
      erró una palabra que turbo acertó.
- [x] Configuraciones de turbo con "Tres tristes tigres" (29.1 s): **WER 2.3%** (1 palabra de 43) en
      ~12 s. beam 5 y 10, `patience` y `best_of` dan el mismo texto: queda **beam 1**.
- [x] **Hotwords** con el `prueba3.wav` actual, comandos de voz (26.0 s): **WER 11.1% → 0%**. Los
      únicos errores eran nombres ("Paula", "Pau", "Frigo Chaco") y no tardó más (11.6 s).
- [x] `prueba4.wav` (39.5 s, comandos largos): **WER 3.0%**, 66 de 67 palabras bien.
- [x] `chunk_length` corto: **descartado**. Un comando de 2 s tarda ~11 s con 30, 20, 15 o 10.
      ~11 s es el piso por ventana.
- [x] Dos modelos en paralelo: no hacen falta para el asistente (uno ya va más rápido que la voz).
- [x] **VAD obligatorio:** sin VAD, turbo alucinó "1 1 1 1…" y tardó el doble.
- [x] Prioridad baja: tarda lo mismo que con prioridad normal.
- [x] Batched: no gana nada en CPU.

### Lecciones
- Un pedazo de ruido (como `prueba.wav`) arruina toda la ventana de 30 s: todos los modelos alucinan.
- 2 s de silencio antes de hablar arreglaron el error del principio.
- Cada ventana de 30 s cuesta ~11-12 s, dure el audio 6 s o 29 s.
- El micrófono satura en los picos (±1.0). Hasta ahora no afectó, pero conviene alejarse un poco.
- Los errores que quedan son de **nombres propios**, no de comandos: para eso están los hotwords.
- Los hotwords también cambian la puntuación y la cantidad de segmentos (con hotwords salió todo en 1).
- Grabar con un nombre que ya existe lo pisa: el `prueba3.wav` de "Tres tristes tigres" se perdió.
- **Escuchar la grabación antes de confiar en su `.txt`:** dos "errores del modelo" eran errores de la
  referencia escrita a mano.
- Whisper neutraliza el voseo ("mandale" → "mandarle"): se arregla con hotwords.

---

### Asistente de WhatsApp por voz: prueba con guiones
- [x] `transcribir2.py` (WER por grabación en `wer_HH-MM-SS.txt`), `guion.txt` y `guion2.txt`.
- [x] Silencio para cortar: se probó 2 s y cortaba en medio del dictado (las pausas entre comandos
      llegan a 1.9-2.0 s). **Vuelve a 5 s.** El adelanto pasa a 2 s.
- [x] Dos modelos + adelanto de la última ventana: 10.2 s de espera contra 11.3 s con uno (`prueba4`).
- [x] `.wav` escrito por ventanas (no se pierde lo grabado si algo falla) y tope de 1 hora.
- [x] `comparar_wer.py` sobre el guion 1: **voseo en hotwords empeora** (21.8%, loops);
      **`initial_prompt` de estilo mejora** (7.7% → 4.2%).
- ⚠️ **Los resultados del guion 1 pueden tener errores de lectura** (no se escuchó la grabación para
  confirmarlo). Sirven para comparar variantes entre sí, pero **no son la referencia del progreso**:
  esa es el guion 2, leído con cuidado.

## ⏳ Pendiente

### Set de referencia confiable (lo único que se usa para medir y para sacar reglas)
**Decisión (2026-11-29): solo los guiones 3 a 8.** Todo lo que salió del guion 2 para atrás (guiones
1 y 2, `prueba*.wav`) se descarta para ajustar: se sacaron de `correcciones.json` las reglas que
venían de ahí, y `estilo.txt` se vuelve a medir contra uno armado solo con errores de los guiones 3+.
El guion 2 queda en la tabla solo como dato.

| Guion | Grabación | Palabras | WER crudo (sin correcciones) | Notas |
|---|---|---|---|---|
| `guion2.txt` | `2026-11-29/19-53-06.wav` | 134 | 3.0% (4 errores) | — |
| `guion3.txt` | `2026-11-29/20-31-07.wav` | 140 | 1.4% (2 errores) | Grabada antes del arreglo del micrófono: "Leeme" se perdió al inicio. Referencia corregida: se dijo "que diga **que**" (×2) |
| `guion4.txt` | `2026-11-29/21-01-36.wav` | 160 | 0.6% (1 error) | En la grabación se dijo "doscientos" (el WER normaliza el género de las centenas) |
| `guion5.txt` | `2026-11-29/22-12-06.wav` | 423 | 2.1% (9 errores) | Referencia corregida: se dijo "que diga **que**" (×2) |
| `guion6.txt` | `guion6.wav` (YouTube `jbR9UMf31Yo`, 0:00-0:15) | 44 | 4.5% (2) | Otra voz, audio de video. Los 2 errores ("bueno" de otra persona, "bodas"/"boda") se dejan contar a propósito |
| `guion7.txt` | `guion7.wav` (YouTube `iL25XEsongo`, 0:00-0:25) | 49 | **0.0%** | Guion corregido por el usuario (tenía errores de transcripción manual) |
| `guion8.txt` | `guion8.wav` (YouTube `Qq5q3ZP6fLo`, 0:00-0:29) | 74 | 1.4% (1) | "vía pública" -> "**vida** pública" (error real). "ajá" es muletilla; "diciendo" sí se dice (guion corregido) |
| `guion9.txt` | `2026-11-30/07-44-54.wav` | 383 | 3.7% (14) | Contexto variado, nombres fuera de los hotwords. Micrófono en 75%, sin saturación. Referencia corregida: no se dijo "el grupo de" |

WER crudo = sin `correcciones.json`, con estilo y hotwords (variante D). Guiones 2-5 en vivo
simulado; 6 y 7 con `procesamiento.py`.

✅ Resuelto: el "que diga **que**" sí se dijo (guiones 3 y 5). Era la referencia la que estaba mal,
no Whisper. Se corrigió `guion3.txt` y se sacó la regla "que diga que -> que diga".

### Hecho hoy (tarde y noche)
- [x] `estilo.txt` (initial_prompt con una frase de ejemplo en voseo): guion 2 9.7% -> 3.7%.
      Ampliado con "Decile que sí. Recordale la reunión. Avisale al mecánico. Respondele que no."
- [x] `hotwords.json`: categoría `"rubro"` (medias reses, frigorífico, remito, desposte). Con el estilo
      ampliado, guiones 2-5: 24 -> 19 errores (2.8% -> 2.2%), sin empeorar ninguno.
- [x] **Voseo en hotwords descartado**: listas de verbos hacen que Whisper entre en loop (21.8%).
- [x] `correcciones.json` + `correcciones.py`: 6 reglas, todas de guiones confiables. Se aplican en
      `transcribir1.py`; `transcribir2.py` las apaga para medir el WER crudo.
- [x] Micrófono abierto antes de "te escucho" (`grabar4(antes=...)`): ya no se pierde la primera
      palabra ("Leeme" del guion 4 y 5 salieron bien).
- [x] Corte de ventana solo en pausas de 0.4 s o más: con un bloque suelto cortó entre "bajo" y
      "cero" y "cero" se perdió (guion 4: 3.1% -> 0.6%).
- [x] `wer.py`: centenas en masculino ("doscientas" = "doscientos"), muletillas ignoradas ("eh", "mmm").
- [x] yt-dlp instalado con winget, para bajar fragmentos de video de prueba (guiones 6 y 7).
- [x] `diagnostico.py`: por cada error, recorte `.wav`, imagen (volumen + espectrograma, sin
      librerías nuevas) y retranscripción con variantes (sin estilo, sin hotwords, large-v3).

### Micrófono y volumen (2026-11-30)
- `setup.ps1` pone el volumen de entrada en **80%** y corre solo cada vez que se inicia sesión
  (tarea programada "linkgestion - setup"; cada ejecución deja una línea en `setup_log.txt`).
- Historia: 98% saturaba (picos en 1.0 cada 1-2 s) y ahí fallaban "Recordale", "Respondele",
  "Escribile" en todos los modelos, incluso large-v3. Con 75% no saturó nunca (guion 9) y esos
  errores desaparecieron, pero la voz quedó baja (-28 dBFS, pico 0.43) y aparecieron errores de
  arranque débil ("Mandale" -> "andale"). 80% es el punto medio, con margen para voces más fuertes.
- No se puede garantizar el tono de voz de cada persona: por eso el micrófono queda con margen
  (la saturación no tiene arreglo después) y los errores menores se van a resolver en el LLM.

### Pruebas a futuro del audio (NO hacer sin confirmación)
- ~~Los 6 canales del micrófono~~ — **CANCELADA por el usuario (2026-11-30).** El micrófono es un arreglo ("Microphone Array, Intel Smart Sound
  Technology", 6 canales de entrada); hoy se graba 1, la mezcla que ya procesa Windows. Probar:
  grabar los 6 por separado (modo `--canales` en `grabar_y_analizar.py`, a hacer) para ver cuáles
  son micrófonos crudos, y comparar con las "mejoras de audio" de Windows activadas y desactivadas.
  Sospecha: la supresión de ruido de Intel puede comerse el arranque de palabras suaves
  ("**M**andale" -> "andale", después de una pausa).
- **Normalizar el volumen por software** antes de Whisper (subir la voz baja hasta un nivel
  objetivo, sin pasar de 0.95) y un umbral de silencio relativo a la voz, para que una voz muy baja
  no se confunda con silencio. Medible simulando voces bajas/fuertes con las grabaciones existentes.
- Descartado: grabar con 3 ganancias a la vez y promediar espectrogramas. Con un solo conversor
  las 3 serían la misma señal multiplicada (no suman información), el ruido no es el problema
  (señal/ruido 77 dB) y Whisper recibe audio, no espectrogramas.

### Guion 9 (2026-11-30): contexto variado para medir cómo generaliza
`guion9.txt`, 383 palabras: comandos + temas que nada tienen que ver con el estilo ni los hotwords
(nota, compras, mensaje familiar, fútbol, clima, turno médico), nombres fuera de los hotwords
(Marcelo Gutiérrez, Sofía Benítez, Tomás, Valeria, Martín), link/mail/PDF. Grabado con
`transcribir3.py` y el micrófono en 75%: **WER 3.7%** (14 errores), cero saturación. Ninguno de los
errores es de saturación; son palabras que suenan parecido (llego/llega, salgo/salvo,
lleve paraguas/llueve para aguas, pagué/para, hasta/esta), un nombre nuevo (Benítez), "yerba" ->
"hierba" y un arranque débil ("Mandale" -> "andale"). **No se ajustó nada mirando estos errores**,
para que el guion 9 siga sirviendo como medida honesta de generalización. Ya está en
`pruebas\set_pruebas.json`.

### Ablación (2026-11-30): qué aporta cada cosa y qué sesga
`pruebas\ablacion.py`, guiones 3-8, transcribiendo por ventanas como en vivo. Cada fila cambia UNA
cosa respecto de la base. "Control" = videos (6-8), para los que no se ajustó nada: si algo baja el
error en las grabaciones pero lo sube en el control, sesga. Resultados en `pruebas\ablacion_resultados.txt`.

| Configuración | Micrófono (723 pal.) | Control (167) | En palabras del prompt (158) | Resto (565) | Inventos |
|---|---|---|---|---|---|
| **base** (estilo + hotwords + contexto, sin correcciones) | **10 (1.4%)** | 3 | 6 | 4 | 0 |
| sin estilo | 28 | 3 | 18 | 9 | 1 |
| estilo PLACEBO (mismo largo, otro tema) | 23 | 5 | 16 | 6 | 1 |
| estilo nuevo (armado con guiones 3+) | 14 | 3 | 10 | 4 | 0 |
| sin hotwords | 28 | 5 | 20 | 4 | 4 |
| hotwords sin "rubro" | 14 | 5 | 9 | 5 | 0 |
| hotwords PLACEBO (nombres inventados) | 31 | 4 | 22 | 5 | 4 |
| sin contexto entre ventanas | 9 (1.2%) | 3 | 4 | 5 | 0 |
| modelo pelado (sin estilo ni hotwords) | 64 (8.9%) | 3 | 44 | 7 | 13 |
| base + correcciones | 8 (1.1%) | 3 | 4 | 4 | 0 |

Conclusiones:
- **Estilo + hotwords bajan el error de 64 a 10 sin cambiar nada en el control (3 = 3).** Mejoran
  sin sesgar, y sacan los inventos (13 -> 0).
- **El estilo ayuda por lo que dice**, no solo por existir: un prompt cualquiera (placebo) ayuda poco
  (28 -> 23); el real, mucho (28 -> 10). Y mejora también palabras que no están en el prompt
  (9 -> 4): no es solo "copiar".
- **Los hotwords tienen que ser los correctos**: nombres inventados dan 31, peor que no poner nada
  (28), y meten inventos. "Rubro" aporta 4 errores menos.
- **El contexto entre ventanas no aporta** (9 sin contexto contra 10 con): la diferencia es ruido.
  Sacarlo simplifica y evita que un error de una ventana se arrastre a la siguiente. A confirmar con
  la próxima grabación.
- **Correcciones**: 10 -> 8 (arreglan "reenviarle" ×2). Aportan poco pero no rompen nada.
- Control de solo 167 palabras: diferencias de 1-2 errores ahí son ruido. Para medir mejor el sesgo
  harían falta más fragmentos de video con su guion.

Errores que quedan con la base (no los arregla ningún modelo ni prompt; ver diagnóstico):
"Recordale" -> "Respondele", "Escribile" -> "escribir", "del" -> "de": los tres en audio saturado o
casi (pico 0.99-1.00). **El micrófono se bajó de 98% a 75%** (`setup.ps1`, corre al iniciar sesión):
falta grabar un guion nuevo para ver si desaparecen.

### Idea a futuro (NO hacer sin confirmación del usuario): Whisper con OpenVINO en la Iris Xe
faster-whisper solo usa GPUs NVIDIA, así que hoy la GPU integrada (Iris Xe) no hace nada al
transcribir. **OpenVINO GenAI** (motor de Intel, `pip install openvino-genai`, 2026.4.1, con wheel
para Python 3.13) trae su propio `WhisperPipeline` y puede correr Whisper en la CPU **o en la Iris Xe**.

Qué habría que probar, en un venv aparte para no tocar el actual:
- Whisper large-v3-turbo convertido a OpenVINO (INT8/INT4), en CPU y en GPU.
- Medir con los guiones 3+ (WER y tiempo por ventana) contra faster-whisper + CTranslate2 int8.
- Ver si soporta lo que hoy usamos: VAD, `initial_prompt` (estilo), hotwords, transcribir por ventanas.

Por qué podría valer la pena: si la Iris Xe transcribe parecido o más rápido, la CPU queda libre.
Por qué podría no valer: en CPUs Intel de laptop, llama.cpp/CTranslate2 suelen ganarle a OpenVINO en
CPU, y la Iris Xe es de una generación vieja. Hay que medirlo.

### 0. Bajar el WER lo más cerca posible de 0 (PRIORIDAD)
Errores que el usuario marcó como importantes (no son lo mismo y hay que distinguirlos):
- [ ] "salgo" -> "salvo" y "llego" -> "llevo"
- [ ] "el" <-> "al"
- [ ] "Recordale" -> "Respondele" (guion 5: "Recordale a Jaim que el turno de la noche empieza a
      las veintidós…", leído exacto). Hipótesis a comprobar: el estilo dice "Respondele" dos veces y
      "al grupo" una vez, y podría estar empujando esos errores.
- [ ] Postprocesado por contexto (más adelante, del lado del agente): corregir mensajes según el
      contexto. Se va a probar con otro fragmento de video.
- [ ] Grabar el guion 2 leyéndolo al 100% con `transcribir2.py`: es la línea base oficial.
- [ ] Pasar esa grabación por `comparar_wer.py --guion guion2.txt`: sin prompt, con prompt, y con
      prompt + correcciones. Confirmar que el prompt mejora también con frases que no "conoce".
- [ ] Si el prompt se confirma: sumarlo a `procesamiento.py` (archivo editable, como los hotwords).
- [ ] Capa de correcciones (`correcciones.json`) para errores fijos de voseo, solo al principio de
      cada comando: "Llamada X" → "Llamá a X", "Escribí a la" → "Escribile a",
      "Reenviarle" → "Reenviale", "Mandó un" → "Mandá un". Medir que no rompa nada.
- [ ] Si hace falta más datos: un guion 3 distinto, para validar sin "aprenderse" los guiones 1 y 2.

### 1. Verificación final
- [x] Prueba con comandos de voz (`prueba3.wav` actual): ~12 s, WER 0% con hotwords.
- [ ] Opcional: `python bench.py --audio prueba3.wav` para tener la tabla completa con hotwords.

### 2. Set de prueba con audios propios
Sin esto, una mejora chica no se distingue de la casualidad: con 43 palabras, cada palabra vale 2.3%.
- [ ] Script `grabar_set.py`: muestra una frase, la grabás con `grabar2()`, y guarda el audio y el texto
      esperado juntos:
      ```
      set_prueba/
        001.wav   001.txt
        002.wav   002.txt
      ```
- [ ] Grabar **20-30 frases reales**:
  - comandos ("mandar mensaje a…", "llamar a…", "agendar…")
  - nombres de contactos, sobre todo los raros
  - números, fechas y horas
  - frases cortas y largas, rápidas y lentas
  - alguna con ruido de fondo y alguna desde más lejos
- [ ] Revisar a mano que cada `.txt` tenga exactamente lo que se dijo.
- [ ] Script `evaluar.py`: transcribe todo `set_prueba/` con `procesamiento.py`, calcula el WER con
      `wer.py` (total y por frase) y muestra las peores frases con el texto esperado al lado.
- [ ] Correr la **línea base**: la configuración actual, sin `hotwords` ni `initial_prompt`.
- [ ] Si aparecen horas, decimales o años, sumar reglas a `wer.py`: "18:30", "3,5" y "2024" se pueden
      decir de varias formas.

### 3. `hotwords` e `initial_prompt`

**Qué hace cada uno** (verificado en el código de faster-whisper 1.2.1):

| | `hotwords` | `initial_prompt` |
|---|---|---|
| Dónde actúa | En **cada** ventana de 30 s | Solo en la **primera** ventana (en las siguientes, únicamente si `condition_on_previous_text=True`) |
| Para qué sirve | Palabras que tienen que salir bien: nombres, comandos, términos | Darle contexto y estilo: cómo se escribe, la puntuación |
| Límite | ~223 tokens (lo que sobra se corta) | ~223 tokens |
| Ojo | No tiene efecto si se usa `prefix` | Puede "contagiar" su estilo |

Ninguno de los dos es una garantía: inclinan al modelo hacia esas palabras, pero no lo obligan. Si se
exagera, el modelo puede **meter esas palabras donde no se dijeron**, sobre todo en silencios o ruido.

**Tareas:**
- [x] Lista de vocabulario en `hotwords.json` (contactos, grupos, lugares) y uso en `procesamiento.py`.
- [x] Medir cuánto tiempo agrega: nada (11.6 s contra 11.9 s).
- [ ] Completar `hotwords.json` con todos los contactos, grupos y lugares reales.
- [ ] Probar con `evaluar.py`, siempre contra el mismo set:
  1. base
  2. `hotwords` con contactos
  3. `hotwords` con contactos y comandos
  4. `initial_prompt` con una frase de ejemplo
  5. `hotwords` + `initial_prompt`
- [ ] **Revisar que no aparezcan nombres inventados**: grabar frases *sin* ningún nombre de la lista
      y frases con silencio o ruido, y confirmar que no salga "Paola" ni "Frigochaco" donde no se dijo.
- [ ] Ver si conviene sumar comandos a los hotwords o si con nombres alcanza (los comandos ya salen bien).
- [ ] Hotwords y segmentos: con hotwords salió todo en 1 solo segmento. Si se van a separar comandos,
      hacerlo por el texto (puntuación) y no por segmento, o revisar este comportamiento.
- [ ] Generar `hotwords.json` solo desde la agenda o los contactos.

### 4. Ajustes finos (con el set de prueba)
- [ ] **El "es" que faltaba en "Tres tristes tigres":** los segmentos cortaban justo ahí ("…de 9" | "3", en 10.1 s).
      Puede que el VAD lo recorte. Probar `vad_parameters={"speech_pad_ms": 400}` o más, y
      `min_silence_duration_ms`.
- [ ] Probar `condition_on_previous_text=False` en audios largos (más de 30 s), para evitar loops.
- [ ] Usar `avg_logprob` y `no_speech_prob` de cada segmento para detectar transcripciones dudosas
      (por ejemplo, pedir que se repita el comando).
- [ ] Opcional: con la RAM que sobra, tener large-v3 cargado además de turbo y usarlo solo en los
      segmentos donde turbo tenga poca confianza.

### 5. Asistente (`transcribir1.py`) y uso continuo
- [x] Proceso que queda corriendo con el modelo cargado (`transcribir1.py`).
- [ ] Probarlo con el micrófono de verdad: fijarse si aparece "se perdió un pedacito de audio"
      mientras transcribe una ventana.
- [ ] Medir un comando corto típico (3-5 s) de punta a punta con el micrófono. Estimado: ~15 s desde
      ESPACIO.
- [ ] Choque de nombres: el `.txt` de cada grabación se llama igual que el `.wav`, que es la
      convención de "referencia" de `procesamiento.py` y `bench.py`. Si alguna vez se quieren medir
      esas grabaciones, guardar la transcripción con otro nombre (por ejemplo `.transcripcion.txt`).
- [ ] `HF_HUB_OFFLINE=1` para que no intente conectarse al arrancar.

### 6. PC y sistema
- [ ] `setup.ps1` como tarea programada que corra el script entero, y sumarle más cosas.
- [ ] Sumar a `setup.ps1` `powercfg /powerthrottling disable` para el `python.exe` del venv (necesita
      administrador). Hoy no hace falta, pero protege si Windows cambia su comportamiento.
- [ ] Borrar del caché los modelos que no usamos: `small`, `medium`, `large-v3`, unos 5 GB en
      `C:\Users\cacho\.cache\huggingface\hub`. Antes, decidir si large-v3 se queda para la idea del
      punto 4.

### 7. el asistente anterior — ✅ desinstalado y borrado el 2026-11-30 (lo de abajo queda como historia)
      Quedaron 78 MB de 2982 MB, a ~110 KB/s. Subirlo en partes para poder retomar y verificar el
      hash. El `.tar.gz` está en la carpeta temporal de la sesión: si se pierde, se rearma.
- [ ] Recién con el respaldo verificado: desinstalar el asistente anterior y borrar `AppData\Local\el asistente anterior`.
      **Ollama NO se desinstala** (2026-11-30): lo usa el plan del LLM, con sus modelos en
      `llm\modelos\ollama` y `OLLAMA_MODELS` apuntando ahí. Revisar las otras variables `OLLAMA_*`
      que dejó el asistente anterior (NUM_PARALLEL, FLASH_ATTENTION, KV_CACHE_TYPE, MAX_LOADED_MODELS) antes de
      las pruebas: afectan cómo corre Ollama. Hoy sus procesos están detenidos, pero
      **vuelven a arrancar al iniciar sesión**.
