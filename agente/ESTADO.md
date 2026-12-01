> **PENDIENTE PRINCIPAL DE TIEMPOS (piloto 2026-11-30):** Whisper tarda ~11 s fijos por respuesta en la CPU, aunque sea una palabra (rellena a 30 s). Probar Whisper en la Iris Xe (OpenVINO o whisper.cpp + Vulkan) midiendo el WER con los guiones 3+, de a una prueba.

# Estado del agente (2026-11-30, cierre para el piloto)

WhatsApp ya está vinculado (cuenta de prueba): whatsapp.exe (8080) y el navegador con WhatsApp Web
(8090) corren; PostgreSQL en 5433.

## Flujo de cada pedido (agente.exe)
1. ESPACIO -> "te escucho" -> Whisper (transcribir1.py) -> correcciones.
2. **Rutinas fijas** (`voz\rutinas.py`): mandar mensaje, llamada, mandar audio (diálogos con confirmación
   de voz). Ambiguos: lee todas las opciones y deja elegir por nombre o "el primero / segundo / último".
3. Si no es rutina: **Claude decide** (`POST auditor:8100/resolver`). resuelto_por_claude -> se ejecuta
   con TODOS los controles; no_entendido -> "No entendí, repetilo por favor" y vuelve a escuchar;
   sin llamadas + motivo -> dice el motivo; sin_resolver/caído/sin cupo -> "No puedo procesar ese
   pedido ahora, probá de nuevo en un rato" (las rutinas siguen andando).
4. **Modo sombra**: gemma4:e4b propone en paralelo, se guarda en `sombra_llm` y NUNCA se ejecuta.
   `api\revisar_sombra.py` muestra el % de coincidencia y los casos distintos.

## Hecho y probado
| Qué | Prueba | Resultado |
|---|---|---|
| API (14 herramientas, libreta + hotwords, anti-masivo en API y navegador, /pedido con Claude, sombra, /vincular, rutinas por jid) | `pruebas\probar_api.py` (servicios falsos) | **44/44** |
| Rutinas | `pruebas\rutinas\probar_rutinas.py` | **174/174** |
| Circuito del asistente (`voz\asistente.py --texto`, el mismo código de agente.exe) contra API :18000 con WhatsApp/navegador falsos | `pruebas\probar_punta_a_punta.py` | ver reporte |
| agente.exe de punta a punta (antes de vincular): levanta todo, avisa vinculación, LLM, cierra todo por PID/job sin huérfanos | corrida real 2026-11-30 | OK |
| 5 ejecutables (`compilar.ps1`, manifiesto asInvoker: sin pedido de administrador) | desinstalar/borrar_datos `--simular` | OK (nada borrado) |

## Decidido no hacer por ahora
- Herramientas "recordar" y "silenciar" (solo acciones de WhatsApp). "Recordale a X" = mandar mensaje.
- El LLM local como principal (queda en sombra).

## Pendiente
- **Nada se probó todavía mandando de verdad**: envío humano por WhatsApp Web (selectores), llamadas,
  QR de WhatsApp Web, historial on-demand y descarga de audios: escritos, sin prueba real.
- Resolver de contactos de la API: busca por palabra completa ("Mari" encuentra "Tito Mari", "Grupo de
  Mari", "Pedro (mari)" pero no "Marina" ni "Mariii"). Falta sumar coincidencia por prefijo.
- Cambiar las hotwords cambia el WER: repetir la validación de Whisper (guiones 3+, de a una prueba).
- ESPACIO se lee de la ventana del agente (tiene que tener el foco).
- whatsmeow no es oficial: lo que más protege es el poco volumen y solo chats conocidos.
