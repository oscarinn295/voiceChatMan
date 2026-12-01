# Transcripción: análisis, recapitulación y posibles mejoras

Fecha: 2026-11-30. Proyecto: la "oreja" de un asistente de WhatsApp por voz (Whisper local en CPU).
Este documento junta todo lo aprendido. El detalle de cada prueba está en `mejoras.md` y
`use-faster-whisper.md`; la configuración de la PC en `MAQUINA_Y_WHISPER.md`.

**Solo cuentan los guiones 3 en adelante** (leídos al 100% o transcriptos a mano y corregidos).
Todo lo anterior (guiones 1-2, `prueba*.wav`) tenía errores de referencia y se descartó.

---

## 1. Cómo funciona hoy

```
ESPACIO -> "te escucho" (con el micrófono ya abierto) -> graba
   -> corta ventanas de ~25-30 s en pausas de 0.4 s o más
   -> cada ventana se transcribe MIENTRAS se sigue hablando (2 modelos; el 2do adelanta la última)
   -> Whisper large-v3-turbo, int8, 10 hilos, beam 1, VAD
        + hotwords (hotwords.json: contactos, grupos, lugares, comandos, rubro)
        + initial_prompt = estilo.txt (ejemplo de voseo) + texto de las 2 ventanas anteriores
   -> correcciones.json (3 reglas fijas de voseo)
   -> 5 s de silencio cortan la grabación -> texto ~6-13 s después de callarse
```
Micrófono al 80% (`setup.ps1`, corre al iniciar sesión).

## 2. Resultados actuales (WER crudo, sin correcciones)

| Guion | Uso | Qué es | Palabras | Errores | WER |
|---|---|---|---|---|---|
| 3 | ajuste | comandos, micrófono al 98% | 140 | 3 | 2.1% |
| 4 | ajuste | palabras difíciles, micrófono al 98% | 160 | 1 | 0.6% |
| 5 | ajuste | guion largo, micrófono al 98% | 423 | 6 | 1.4% |
| **9** | **validación** | contexto variado, nombres nuevos, micrófono al 75% | 383 | 14 | **3.7%** |
| 6 | control | video, otra voz | 44 | 2 | 4.5% |
| 7 | control | video, otra voz | 49 | 0 | 0.0% |
| 8 | control | video, otra voz | 74 | 1 | 1.4% |
| 10 | control | video, audio de banda angosta | 69 | 2 | 2.9% |
| | | **Ajuste (3-5)** | 723 | 10 | **1.4%** |
| | | **Validación micrófono (9)** | 383 | 14 | **3.7%** |
| | | **Control videos (6-8, 10)** | 236 | 5 | **2.1%** |
| | | **Total** | 1342 | 29 | **2.2%** |

(Guiones 3-8: base de la ablación del 2026-11-30. Guiones 9 y 10: sus transcripciones guardadas.)

**Lectura honesta:** en lo que se usó para ajustar, 1.4%. En lo que nunca se miró al ajustar, entre
2.1% y 3.7%. Esa diferencia es el "sesgo" esperable: el número para extrapolar es el de validación.

## 3. Qué tipo de errores quedan (29 en total)

| Tipo | Ejemplos | Cuántos aprox. | ¿Cambia el comando? |
|---|---|---|---|
| Palabras que suenan casi igual | salgo->salvo, llego->llega, sección->sesión, vía->vida, hasta->esta, pagué->para, lleve paraguas->llueve para aguas | ~10 | A veces (salvo/salgo no; llueve/lleve sí cambia el mensaje) |
| Voseo neutralizado | Decile->Decirle, Reenviale->Reenviarle, Leeme->Leenme | ~4 | No |
| Nombres fuera de los hotwords | Benítez->"de Línguez" | 1 | **Sí** (contacto) |
| Ortografía regional | yerba->hierba | 1 | No |
| Arranque débil después de una pausa | Mandale->andale | 1 | No (se entiende) |
| Muletilla convertida en palabra | uuh->un (confianza 0.03) | 1 | No |
| Palabras chicas | el/al/del, son->o | ~4 | Rara vez |
| Otra persona de fondo / habla superpuesta | "bueno", "bodas"->"boda" | ~3 | No |

**La mayoría no cambia el comando.** Los que sí (un nombre nuevo, "llueve" en vez de "lleve") los
puede resolver la capa del LLM con contexto (lista de contactos, sentido de la frase).

## 4. Qué funcionó, qué no, y cuánto (ablación)

| Pieza | Efecto medido | ¿Sesga? | Estado |
|---|---|---|---|
| **Bajar el micrófono** (98% -> 75-80%) | Desaparecieron los errores que ningún modelo arreglaba (Recordale->Respondele, Escribile->escribir): caían en audio saturado | No | ✅ |
| **Estilo** (initial_prompt con ejemplo de voseo) | 28 -> 10 errores; un placebo del mismo largo solo baja a 23 | No (control igual) | ✅ |
| **Hotwords correctos** | 28 -> 10; hotwords inventados EMPEORAN (31) | No | ✅ |
| Hotwords con listas de verbos | 21.8%, el modelo entra en loop | — | ❌ descartado |
| Contexto entre ventanas | 10 con, 9 sin: no aporta | — | ⏳ a confirmar |
| Correcciones (postprocesado) | 10 -> 8 | A medir en validación | ⏳ |
| Transcribir por ventanas (en vivo) vs. archivo entero | Por ventanas es mejor y no alucina; el archivo entero metió loops y se comió párrafos | — | ✅ |
| Cortar ventanas solo en pausas de 0.4 s | Recuperó palabras cortadas en el borde ("cero") | — | ✅ |
| Micrófono abierto antes de "te escucho" | La primera palabra ya no se pierde | — | ✅ |
| beam 5/10, large-v3, chunk_length corto, float32 | Mismo texto o peor, más lento | — | ❌ descartados |

## 5. Cómo evitamos sesgarnos (y qué falta)

Ya hecho:
- Solo guiones confiables (3+), referencia corregida a mano cuando se leyó distinto.
- **Separación ajuste / validación** en `pruebas\set_pruebas.json`: estilo, hotwords y correcciones
  salieron SOLO de los guiones 3-5. El 9 y los videos nunca se usaron para ajustar.
- **Grupo de control** con otras voces y otra calidad de audio (videos 6, 7, 8, 10).
- **Placebos** (estilo y hotwords sin relación) para separar "tener un prompt" de "lo que dice".
- Medición aparte de errores en palabras del prompt contra el resto (no es "copiar").
- No se tocó nada mirando los errores del guion 9 (sigue siendo validación).

Riesgos que quedan:
- **Una sola persona** grabó con el micrófono. Los videos ayudan, pero son otra situación.
- **Validación chica:** 383 palabras de micrófono + 236 de videos. Diferencias de 1-3 errores son ruido.
- **Los guiones son leídos**, no habla espontánea: en uso real va a haber más dudas y cortes.
- Los guiones 3-5 se grabaron con el micrófono al 98% (saturado); el 9, al 75%; hoy está en 80%.

## 6. Posibles mejoras, por prioridad

| # | Mejora | Qué resolvería | Costo | Cómo medirla |
|---|---|---|---|---|
| 1 | **Capa del LLM** con contactos y lista de acciones | Nombres nuevos, palabras parecidas por contexto, voseo: todo lo que no cambia el comando | Alto (plan en `llm\`) | Acierto de comando, no WER |
| 2 | **Más validación**: otras voces con el micrófono de la PC (2-3 personas), habla espontánea | Saber si el 3.7% se sostiene | Bajo (grabar) | `transcribir3.py` + sumar a `set_pruebas.json` como validación |
| 3 | Normalizar el volumen por software antes de Whisper | Voces bajas o lejanas ("andale") sin depender del micrófono | Bajo | **Parte 4 de la batería** |
| 4 | Descartar/marcar palabras de confianza muy baja | Muletillas convertidas en palabras ("un" con 0.03) | Bajo | **Parte 3 de la batería** |
| 5 | Sacar el contexto entre ventanas | Simplifica; evita arrastrar errores | Nulo | **Parte 1 de la batería** |
| 6 | Hotwords dinámicos desde la agenda real | "Benítez" y cualquier contacto nuevo | Medio | Guion con nombres de la agenda |
| 7 | Umbral de silencio relativo a la voz | Que una voz muy baja no se tome como silencio | Bajo | Grabación con voz baja |
| ~~8~~ | ~~Los 6 canales del micrófono~~ | — | — | **Cancelada por el usuario (2026-11-30)** |
| 9 | Whisper con OpenVINO en la Iris Xe | Velocidad | Medio | Tiempo por ventana + WER |
| 10 | Pasar `diagnostico.py`, `procesamiento.py archivo.wav` y `transcribir_archivo.py` (secuencial) a ventanas | Que las herramientas no alucinen con archivos largos | Bajo | Comparar con en vivo |

Lo que **no** conviene: más reglas en `correcciones.json` mirando errores puntuales (es donde más
fácil se sesga), listas de verbos en hotwords (loops), modelos más grandes o float32 (más lento,
sin mejora medida).

## 8. Resultados de la batería (2026-11-30, 09:53-11:14)

Columnas: AJUSTE (guiones 3-5, 723 palabras) | VALID-MIC (guion 9, 383) | CONTROL (videos 6, 7, 8,
10, 236). Errores, sin correcciones salvo en la parte 2.

**Parte 1, modelo (una cosa por vez):**
| Configuración | AJUSTE | VALID-MIC | CONTROL | Conclusión |
|---|---|---|---|---|
| **base** | 10 | 14 | 8 | |
| sin estilo | 28 | 17 | 7 | el estilo ayuda también en validación |
| estilo PLACEBO | 23 | 21 | 9 | un prompt de otro tema es PEOR que nada |
| **sin contexto entre ventanas** | **9** | **11** | **7** | **mejor en las tres columnas: sacarlo** |
| sin hotwords | 28 | 16 | 9 | ayudan, sobre todo con nombres conocidos |
| hotwords PLACEBO | 31 | 18 | 8 | hotwords equivocados son peor que ninguno |
| modelo pelado | 64 | 26 | 8 | estilo + hotwords: validación 26 -> 14 sin tocar el control |
| normalización de volumen | 13 | 15 | 7 | no aporta con voces normales |
| hotwords sin "contactos" | 22 | 16 | 8 | la categoría que más aporta |
| hotwords sin "grupos" | 19 | 16 | 9 | aporta |
| hotwords sin "lugares" | 12 | 14 | 9 | casi nada |
| hotwords sin "comandos" ("mandale") | 11 | 16 | 10 | aporta también en validación y control |
| hotwords sin "rubro" | 14 | 14 | 9 | solo en ajuste (el guion 9 no tiene palabras del rubro): sin validar |

**Parte 2, correcciones:** `leeme` ✓ ayuda en validación (14 -> 13); `reenviale` solo en ajuste
(10 -> 8, sin confirmar); `me_mando` no hace nada. Ninguna rompe. Mejor: `reenviale + leeme`.

**Parte 3, descartar palabras de confianza baja:** ❌ no sirve. Hasta 0.1 no descarta nada; con 0.2
descarta 4 palabras buenas (validación 14 -> 18).

**Parte 4, distintas voces (guion 9 simulado):**
| Condición | Sin normalizar | Con normalización |
|---|---|---|
| original | 14 | 15 |
| muy baja (-12 dB) | 13 | 14 |
| baja (-6 dB) | 12 | 12 |
| fuerte (+6 dB) | 14 | 14 |
Whisper aguanta bien voces 2-4 veces más bajas; la normalización no aporta. **Limitación:** el
guion 9 tiene pico 0.43, así que +6 dB lo lleva a 0.87 **sin saturar**: esta prueba NO midió
saturación (la que sí sabemos que daña, por los guiones grabados al 98%). Y una voz real muy baja
podría ser tomada por silencio por el corte del asistente: eso no se prueba acá.

**Cambios que salen de la batería:**
1. ✅ **Sacar el contexto entre ventanas** (`CONTEXTO_VENTANAS = 0` en `transcribir1.py`). Aplicado.
2. ✅ **Sacar `me_mando`** de `correcciones.json` (no hacía nada). Aplicado.
3. Dejar `reenviale` y `leeme`, estilo y todos los hotwords. Descartar normalización de volumen y
   filtro por confianza.
4. Pendiente de medir: saturación real y voz real muy baja (umbral de silencio).

## 7. La batería de pruebas (lista para correr cuando se decida)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File pruebas\correr_todo.ps1
```
- No arranca si hay otra prueba, el asistente, Ollama o llama.cpp corriendo.
- Corre `pruebas\ablacion2.py` sobre los guiones 3-10, con columnas AJUSTE / VALID-MIC / CONTROL:
  1. **Modelo**: base contra sin estilo, estilo placebo, sin contexto, sin hotwords, hotwords
     placebo, modelo pelado, normalización de volumen, y cada categoría de hotwords sacada de a una.
  2. **Correcciones**: todas las combinaciones de reglas; cada regla con dónde arregla y dónde rompe,
     separando ajuste de validación ("solo ayuda en AJUSTE" = posible sesgo).
  3. **Confianza**: descartar palabras con confianza menor a 0.02 / 0.05 / 0.1 / 0.2.
  4. **Robustez a distintas voces**: el guion 9 simulado a -12, -6 y +6 dB (saturando), con y sin
     normalización de volumen.
- Tarda ~2 h la primera vez (13 configuraciones x 8 audios + 8 condiciones de voz); después usa la
  caché y solo transcribe lo nuevo.
- Resultado: `pruebas\ablacion2_resultados.txt`. **Criterio: se adopta un cambio solo si mejora
  (o no empeora) VALID-MIC y CONTROL.**
