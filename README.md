# voiceChatMan

Asistente de voz para manejar WhatsApp desde una PC con Windows, en español rioplatense. Corre local.

```
ESPACIO → micrófono → Whisper (transcripción local) → rutinas fijas (mensaje, llamada, audio)
                                                  └→ si no es una rutina: tool calling con Claude Code
        → API del agente → lee con whatsmeow (solo lectura) / escribe por WhatsApp Web con pyautogui
        → responde con la voz de Windows
```

## Carpetas
- **Raíz**: transcripción con faster-whisper (`transcribir1.py` asistente, `procesamiento.py`,
  `grabacion.py`, `wer.py`, guiones de prueba y pruebas de WER).
- **`agente/`**: el agente: API FastAPI, servicio whatsmeow (Go), navegador (Playwright + pyautogui),
  rutinas de voz, auditor de tool calling con Claude Code, base PostgreSQL y ejecutables
  (`instalar`, `calibrar`, `agente`, `desinstalar`, `borrar_datos`). Ver `agente/README.md` y
  `agente/ESTADO.md`.
- **`llm/`**: pruebas de LLM locales (velocidad CPU vs GPU integrada, diagnóstico de tool calling).

## Lo que NO está en el repo (a propósito)
Sesiones de WhatsApp, base de datos, contactos, hotwords, grabaciones y audios, logs, `.env`,
entornos virtuales, motores portables, modelos y binarios compilados. Se generan con `agente/instalar.ps1`.

## Reglas del agente
- Envío masivo imposible por diseño: un destinatario por acción, solo chats con conversación previa,
  límites por minuto, hora y día, y siempre con confirmación de voz.
- whatsmeow es solo lectura; todo lo que escribe sale por la pantalla (pyautogui primero).
