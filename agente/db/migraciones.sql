-- Cambios de la base posteriores a init.sql. Los aplican solos la API y el servicio whatsapp al
-- arrancar (se pueden repetir sin problema; los dos toman el mismo candado para no pisarse).

-- Libreta de contactos completa desde WhatsApp: puede haber dos "Juan" (el nombre ya no es único;
-- la API pregunta cuál). Se identifica por jid.
ALTER TABLE contactos DROP CONSTRAINT IF EXISTS contactos_nombre_key;
ALTER TABLE contactos ADD COLUMN IF NOT EXISTS nombre_agendado text;   -- como está guardado en el teléfono
ALTER TABLE contactos ADD COLUMN IF NOT EXISTS nombre_propio text;     -- el que se puso la persona en WhatsApp
ALTER TABLE contactos ADD COLUMN IF NOT EXISTS origen text NOT NULL DEFAULT 'manual';   -- manual o whatsapp
ALTER TABLE contactos ADD COLUMN IF NOT EXISTS actualizado timestamptz;
ALTER TABLE contactos ADD COLUMN IF NOT EXISTS nombre_pila text;       -- solo el nombre de pila agendado
ALTER TABLE contactos ADD COLUMN IF NOT EXISTS empresa text;           -- nombre de la cuenta de empresa

-- Audios: duración, y el mensaje original de WhatsApp (para poder descargar el audio después,
-- por ejemplo los del historial que llega al vincular).
ALTER TABLE mensajes ADD COLUMN IF NOT EXISTS segundos integer;
ALTER TABLE mensajes ADD COLUMN IF NOT EXISTS crudo bytea;
-- escuchado: ya se leyó en voz alta (no es lo mismo que "leído" en WhatsApp, que avisa al otro)
ALTER TABLE mensajes ADD COLUMN IF NOT EXISTS escuchado boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS mensajes_audios ON mensajes (chat_jid, fecha DESC) WHERE tipo = 'audio';

-- Chats que aparecen en el historial de WhatsApp (con el nombre que trae el historial).
CREATE TABLE IF NOT EXISTS chats (
    jid          text PRIMARY KEY,
    nombre       text,
    sin_leer     integer NOT NULL DEFAULT 0,
    actualizado  timestamptz NOT NULL DEFAULT now(),
    historial_pedido timestamptz           -- última vez que se pidió más historial (sincronización lenta)
);

-- Envíos hechos (para los límites anti-envío-masivo: 20 s, 10 por hora, 40 por día, mismo texto).
CREATE TABLE IF NOT EXISTS envios (
    id           bigserial PRIMARY KEY,
    fecha        timestamptz NOT NULL DEFAULT now(),
    herramienta  text NOT NULL,
    chat_jid     text NOT NULL,
    texto_norm   text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS envios_fecha ON envios (fecha DESC);

-- Modo sombra: lo que habría hecho el LLM local (gemma4:e4b) frente a lo que decidió Claude.
-- La propuesta local NUNCA se ejecuta; sirve para medir si algún día puede volver a ser el principal.
CREATE TABLE IF NOT EXISTS sombra_llm (
    id               bigserial PRIMARY KEY,
    fecha            timestamptz NOT NULL DEFAULT now(),
    dictado          text NOT NULL,
    propuesta_local  jsonb,
    llamadas_claude  jsonb,
    veredicto_claude text,
    coincide         boolean,          -- misma herramienta + mismo contacto + mismo mensaje normalizado
    ms_local         integer
);
