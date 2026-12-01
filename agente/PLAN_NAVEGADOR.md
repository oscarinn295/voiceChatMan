# Plan: interacción con WhatsApp Web priorizando pyautogui (2026-11-30)

> Solo plan: todavía no se cambió ningún script.

## Principio
**Playwright = los ojos, pyautogui = las manos.**
- Playwright **solo lee**: dónde está cada botón (coordenadas), qué chat está abierto, si algo
  cambió y las capturas.
- pyautogui **hace**: mueve el mouse, hace clics y escribe.
- Playwright **actúa** solo como reserva de emergencia, y cada vez que lo hace queda registrado.

## Cómo está hoy (piloto)
| Paso | Hoy lo hace | Problema |
|---|---|---|
| Abrir el chat | Playwright navega a `send?phone=` | Recarga la página: 5–10 s y nada "humano". |
| Escribir el texto | El teclado de Playwright | No es pyautogui. |
| Enter / Enviar | El teclado de Playwright | Ídem. |
| Clic en botones (micrófono, pausa, cancelar) | pyautogui, con reserva de Playwright | Anda desde que la ventana se pone al frente. |
| Llamar / cortar | Clic de Playwright | No es pyautogui. |
| Foco | Se devuelve a la consola después de cada acción | Si falla, el ESPACIO le llega a WhatsApp Web. |

## Fase 1: confiabilidad (lo primero, para el piloto)
1. **ESPACIO global mientras el agente espera.** Leerlo con un hook de teclado de Windows
   (`RegisterHotKey`, o la librería `keyboard`) en vez de `msvcrt`. Así funciona aunque el foco
   esté en el navegador, y solo se escucha mientras el agente espera (no molesta a otras ventanas).
   Elimina de raíz el problema del "Cancelar" con foco.
2. **Capa de ventana única** (`ventana.py`):
   - poner al frente y maximizar WhatsApp Web (pygetwindow);
   - leer la escala de DPI de Windows (`GetDpiForWindow`) para convertir coordenadas;
   - devolver el foco a la consola.
3. **Verificar después de cada acción con Playwright (solo lectura):**
   - después del clic en el micrófono → aparece "Pausar grabación";
   - después de escribir → el texto está en la caja.
   - Si no se cumple: **reintentar con pyautogui** recalculando las coordenadas (hasta 2 veces).
     Recién ahí, clic de Playwright.
4. **Registro de método por paso:** en `logs\navegador_metodos.jsonl`, el paso, el método
   (`pyautogui` / `reintento` / `playwright`) y los milisegundos. La meta es que **más del 95 % sea
   pyautogui**.
5. **Volver siempre a un estado conocido** ante cualquier error: Escape, cerrar el buscador y los
   menús, borrar el texto a medio escribir y sacar una captura. Nunca dejar un mensaje escrito sin
   mandar.

## Fase 2: todo con pyautogui
6. **Abrir el chat sin recargar:**
   1. Clic con pyautogui en el buscador.
   2. Pegar el número de la persona, o el nombre exacto del grupo (portapapeles + `Ctrl+V`).
   3. Clic con pyautogui en el resultado; Playwright da sus coordenadas.
   4. Playwright verifica el encabezado.

   La URL `send?phone=` queda solo como reserva.
7. **Escribir el mensaje con pyautogui:**
   - `pyautogui.write` con intervalos al azar para letras sin tilde;
   - para tildes, ñ, ¿ y emojis, portapapeles + `Ctrl+V`, por palabra (pyautogui no puede tipear
     esos caracteres);
   - salto de línea: `Shift+Enter`.
8. **Enviar:** `pyautogui.press("enter")`, después de que Playwright confirme que el foco está en la
   caja del chat correcto.
9. **Llamar y cortar:** clic con pyautogui en el ícono del teléfono del encabezado y en "Finalizar".

## Fase 3: que sobreviva a los cambios de WhatsApp Web
10. **Selectores con varios candidatos:** aria-label en español y en inglés, data-icon y título,
    todos en un solo lugar (`SELECTORES`).
11. **Reserva visual 100 % pyautogui:** imágenes de los íconos (micrófono, enviar, cancelar,
    pausar) y `pyautogui.locateOnScreen(confidence=0.8)` (requiere opencv). Si WhatsApp cambia el
    HTML pero no el dibujo, sigue andando.
12. **Movimiento más humano:** curvas suaves (Bézier) con velocidad variable, un pequeño "pasarse
    y volver" de vez en cuando, y pausas cortas antes del clic.

## Pruebas, sin molestar a nadie
- **El chat con uno mismo** ("Mensaje para mí", el propio número) sirve como **campo de pruebas
  real**: textos, audios y reenvíos de verdad, sin mandarle nada a otra persona.
- **Modo ensayo** (`ENSAYO=1`): hace todo menos el último Enter o clic en Enviar, y después cancela.
- Una batería de unas 20 acciones (abrir por número, abrir grupo, texto con tildes y emojis, texto
  de varias líneas, audio enviado y cancelado):
  - el resultado es el % de pyautogui contra Playwright, los tiempos y los errores;
  - se corre a 100 % y a 125 % de escala de Windows.

## Orden sugerido
1. Fase 1.1 (ESPACIO global) y 1.3 (verificar y reintentar): son los que evitan fallas en el piloto.
2. Fase 1.4 (registro), para medir.
3. Fase 2 (abrir el chat y escribir con pyautogui) más las pruebas en el chat propio.
4. Fase 3, cuando lo anterior esté estable.
