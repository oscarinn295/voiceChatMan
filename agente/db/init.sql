-- Base de las herramientas del asistente. La crea instalar.ps1 (una sola vez).
-- whatsmeow crea además sus propias tablas (whatsmeow_*) con la sesión de WhatsApp.

-- A quién le habla el asistente. "nombre" es como lo dice el usuario; "alias", otras formas (Pao).
-- jid: 5493624000000@s.whatsapp.net (persona) o 120363000000000000@g.us (grupo).
-- Se completa con POST /contactos o POST /contactos/sincronizar.
CREATE TABLE IF NOT EXISTS contactos (
    id        serial PRIMARY KEY,
    nombre    text NOT NULL UNIQUE,
    alias     text[] NOT NULL DEFAULT '{}',
    jid       text UNIQUE,
    es_grupo  boolean NOT NULL DEFAULT false
);

-- Mensajes que llegan (y los que manda el asistente). Lo llena el servicio whatsapp.
CREATE TABLE IF NOT EXISTS mensajes (
    id             text PRIMARY KEY,          -- id de WhatsApp
    chat_jid       text NOT NULL,
    remitente_jid  text NOT NULL,
    de_mi          boolean NOT NULL,
    tipo           text NOT NULL,             -- texto, audio, imagen, video, documento, borrado, otro
    texto          text,
    archivo        text,                      -- ruta del archivo descargado (carpeta media)
    fecha          timestamptz NOT NULL,
    leido          boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS mensajes_chat_fecha ON mensajes (chat_jid, fecha DESC);
CREATE INDEX IF NOT EXISTS mensajes_no_leidos ON mensajes (fecha DESC) WHERE NOT leido;

-- Registro de todo lo que el asistente intentó ejecutar (para auditar y para medir aciertos).
CREATE TABLE IF NOT EXISTS acciones (
    id           bigserial PRIMARY KEY,
    fecha        timestamptz NOT NULL DEFAULT now(),
    herramienta  text NOT NULL,
    argumentos   jsonb NOT NULL,
    confirmado   boolean NOT NULL,
    ok           boolean NOT NULL,
    salida       jsonb,
    duracion_ms  integer
);

-- Recordatorios (falta el programador que los dispare a la hora: ver README).
CREATE TABLE IF NOT EXISTS recordatorios (
    id            serial PRIMARY KEY,
    contacto_id   integer REFERENCES contactos(id),   -- NULL = para el propio usuario
    mensaje       text NOT NULL,
    cuando_texto  text,
    cuando        timestamptz,
    creado        timestamptz NOT NULL DEFAULT now(),
    hecho         boolean NOT NULL DEFAULT false
);

-- Ya NO se siembran contactos personales: la libreta sale de WhatsApp (POST /contactos/sincronizar).
-- (Esto era lo que se sembraba en la instalación original; NO descomentar en una PC nueva.)
-- INSERT INTO contactos (nombre, alias, es_grupo) VALUES
--     ('Paola', '{Pao}', false),
--     ('Cacho', '{}', false),
--     ('Jaim', '{}', false),
--     ('Juaneli', '{}', false),
--     ('portería', '{porteria}', false),
--     ('proveedor', '{}', false),
--     ('mecánico', '{mecanico}', false),
--     ('Industrial Frigochaco', '{Frigochaco}', true),
--     ('grupo de mantenimiento', '{mantenimiento}', true),
--     ('grupo de faena', '{faena}', true)
-- ON CONFLICT (nombre) DO NOTHING;
