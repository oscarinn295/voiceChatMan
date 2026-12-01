# Pendiente: prueba de acierto en tool calling (pedido del usuario, 2026-11-30)

"hacele más pruebas porque este tiene que laburar en el tool calling"

## Estado al cortar la sesión
- La corrida de velocidad `correr_velocidad.ps1 -Partes "2,3"` quedó en marcha (Ollama CPU → OpenVINO GenAI).
  Resultados en `llm\resultados\velocidad_log.txt`.
- Velocidad Ollama CPU (comando nuevo, prefijo en caché): qwen2.5:3b ~3 s; qwen3.5:4b ~12 s (NO reutiliza
  el prefijo); gemma4:e4b ~8 s. Faltaba gemma con 12 hilos y OpenVINO GenAI.

## Qué armar (`bench_toolcalling.py`)
1. Set de comandos sacado de guion3, guion4, guion5 y guion9 (solo guiones 3+), con la respuesta esperada a mano:
   acción, contacto, mensaje, cuando.
   Incluir:
   - comandos dobles ("Llamá a Cacho y después llamá a Paola", "Borrá… y silenciá…");
   - contactos que no están en la lista (Marcelo Gutiérrez, Tomás, Valeria);
   - dictado de notas;
   - "Gracias, eso es todo por hoy" (sin acción).
2. Dos modos por modelo:
   a. tool calling nativo (`/api/chat` con `tools`);
   b. JSON forzado con esquema (`format`).
3. Métricas:
   - acción correcta;
   - contacto correcto;
   - mensaje fiel (similitud con wer.py);
   - cuando correcto;
   - JSON válido;
   - tiempo por comando.
4. Ajuste y validación separados (como en Whisper): guion3, guion4 y guion5 para ajustar el prompt;
   guion9 solo para validar.
5. De a un modelo por vez, con el supervisor. Correr verificar_motores.py antes.
6. Decisión del usuario pendiente: lista cerrada definitiva de acciones (Fase 0.4/0.5).
