# instalar.ps1 - Deja listo el "agente" en esta PC, sin permisos de administrador y sin Docker.
#
# Qué hace (y se puede correr las veces que quieras: lo que ya está hecho, lo saltea):
#   1. Baja Go portable y PostgreSQL portable a la carpeta motores\
#   2. Crea el archivo .env con una contraseña al azar para la base (si no existe)
#   3. Crea la base de datos en datos\postgres, la llena con db\init.sql y la deja apagada
#   4. Arma el entorno de Python (venv) con todo lo de requirements.txt y el Chromium de Playwright
#   5. Compila el servicio de WhatsApp (whatsapp\whatsapp.exe)
# (instalar.exe corre este script y después registra la tarea "linkgestion - agente")
# Todo lo que pasa queda anotado en logs\instalar_log.txt
#
# Uso:  powershell -ExecutionPolicy Bypass -File .\instalar.ps1

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # sin esto, Invoke-WebRequest baja lentísimo en PowerShell 5.1
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$AQUI     = Split-Path -Parent $MyInvocation.MyCommand.Path
$MOTORES  = Join-Path $AQUI 'motores'
$GO_DIR   = Join-Path $MOTORES 'go'
$PG_DIR   = Join-Path $MOTORES 'pgsql'
$DATOS_PG = Join-Path $AQUI 'datos\postgres'
$LOGS     = Join-Path $AQUI 'logs'
$LOG      = Join-Path $LOGS 'instalar_log.txt'
$VENV     = Join-Path $AQUI 'venv'
$ENV_FILE = Join-Path $AQUI '.env'

$GO_URL = 'https://go.dev/dl/go1.27.4.windows-amd64.zip'
$PG_URL = 'https://get.enterprisedb.com/postgresql/postgresql-17.7-1-windows-x64-binaries.zip'

New-Item -ItemType Directory -Force $MOTORES, $LOGS, (Join-Path $AQUI 'datos'), (Join-Path $AQUI 'media') | Out-Null

# ---------- ayudantes ----------

function Escribir-Log([string]$texto) {
    $linea = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $texto
    Write-Host $linea
    Add-Content -Path $LOG -Value $linea -Encoding UTF8
}

# Ejecutar-Nativo: corre un programa (go, pip, psql...) y anota todo lo que dice.
# Muchos programas escriben avisos por stderr aunque anden bien; con ErrorActionPreference=Stop
# PowerShell 5.1 los tomaría como error y cortaría todo. Por eso acá adentro se usa 'Continue'
# y lo que decide si falló es el código de salida ($LASTEXITCODE).
function Ejecutar-Nativo {
    param([string]$Programa, [string[]]$Argumentos, [switch]$PermitirFalla)
    Escribir-Log ("> {0} {1}" -f $Programa, ($Argumentos -join ' '))
    $anterior = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Programa @Argumentos 2>&1 | ForEach-Object {
            $l = "$_"
            Write-Host "    $l"
            Add-Content -Path $LOG -Value "    $l" -Encoding UTF8
        }
        $codigo = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $anterior
    }
    if ($codigo -ne 0 -and -not $PermitirFalla) {
        throw "Falló '$Programa' (código de salida $codigo). Mirá el detalle en $LOG"
    }
    return $codigo
}

# Bajar: descarga con reintentos (primero curl.exe, que viene con Windows 11; si no, Invoke-WebRequest)
function Bajar([string]$url, [string]$destino) {
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    for ($intento = 1; $intento -le 4; $intento++) {
        try {
            Escribir-Log "Bajando $url (intento $intento)..."
            if (Test-Path $destino) { Remove-Item $destino -Force }
            if ($curl) {
                & $curl.Source -L --fail --silent --show-error --retry 3 -o $destino $url
                if ($LASTEXITCODE -ne 0) { throw "curl devolvió $LASTEXITCODE" }
            } else {
                Invoke-WebRequest -Uri $url -OutFile $destino -UseBasicParsing
            }
            $mb = [math]::Round((Get-Item $destino).Length / 1MB, 1)
            Escribir-Log "Listo: $mb MB"
            return
        } catch {
            Escribir-Log "No se pudo bajar: $($_.Exception.Message)"
            if ($intento -eq 4) { throw "No pude bajar $url después de 4 intentos" }
            Start-Sleep -Seconds (5 * $intento)
        }
    }
}

# Extraer-Zip: extrae del zip solo lo que está debajo de $prefijo (por ej. 'pgsql/'), salteando
# las carpetas de $excluir (por ej. pgAdmin, que no hace falta y pesa mucho).
function Extraer-Zip([string]$zip, [string]$prefijo, [string]$destino, [string[]]$excluir = @()) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archivo = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        foreach ($e in $archivo.Entries) {
            $nombre = $e.FullName -replace '\\', '/'
            if (-not $nombre.StartsWith($prefijo)) { continue }
            $resto = $nombre.Substring($prefijo.Length)
            if ($resto -eq '') { continue }
            $saltear = $false
            foreach ($x in $excluir) { if ($resto.StartsWith($x)) { $saltear = $true; break } }
            if ($saltear) { continue }
            $ruta = Join-Path $destino ($resto -replace '/', '\')
            if ($nombre.EndsWith('/')) { New-Item -ItemType Directory -Force $ruta | Out-Null; continue }
            New-Item -ItemType Directory -Force (Split-Path -Parent $ruta) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $ruta, $true)
        }
    } finally {
        $archivo.Dispose()
    }
}

# Leer-Env: lee el .env (formato CLAVE=VALOR, una por línea) a un diccionario
function Leer-Env([string]$ruta) {
    $d = @{}
    foreach ($l in Get-Content $ruta -Encoding UTF8) {
        if ($l -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') { $d[$Matches[1]] = $Matches[2].Trim() }
    }
    return $d
}

function Clave-Al-Azar([int]$largo = 24) {
    $letras = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    $rng = New-Object System.Security.Cryptography.RNGCryptoServiceProvider
    $bytes = New-Object byte[] 1
    $sb = New-Object System.Text.StringBuilder
    while ($sb.Length -lt $largo) {
        $rng.GetBytes($bytes)
        if ($bytes[0] -lt 248) { [void]$sb.Append($letras[$bytes[0] % 62]) }   # 248 = 62*4: sin sesgo
    }
    return $sb.ToString()
}

# Correr-Oculto: arranca un programa sin ventana y sin heredarle la consola (pg_ctl deja vivo
# a postgres y, si compartiera la salida con esta consola, el script se quedaría colgado esperando).
function Correr-Oculto([string]$programa, [string[]]$argumentos) {
    $linea = ($argumentos | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    Escribir-Log "> $programa $linea"
    $p = Start-Process -FilePath $programa -ArgumentList $linea -WindowStyle Hidden -PassThru
    $null = $p.Handle   # para que después se pueda leer el código de salida
    $p.WaitForExit()
    return $p.ExitCode
}

Escribir-Log '================ Empieza la instalación ================'
Escribir-Log "Carpeta: $AQUI"

try {

# ---------- 1. Go y PostgreSQL portables ----------

if (Test-Path (Join-Path $GO_DIR 'bin\go.exe')) {
    Escribir-Log 'Go ya está en motores\go: lo salteo.'
} else {
    $zip = Join-Path $MOTORES 'go.zip'
    Bajar $GO_URL $zip
    Escribir-Log 'Descomprimiendo Go...'
    Extraer-Zip $zip 'go/' $GO_DIR
    Remove-Item $zip -Force
    if (-not (Test-Path (Join-Path $GO_DIR 'bin\go.exe'))) { throw 'Go no quedó bien descomprimido' }
}

if (Test-Path (Join-Path $PG_DIR 'bin\pg_ctl.exe')) {
    Escribir-Log 'PostgreSQL ya está en motores\pgsql: lo salteo.'
} else {
    $zip = Join-Path $MOTORES 'pgsql.zip'
    Bajar $PG_URL $zip
    Escribir-Log 'Descomprimiendo PostgreSQL (sin pgAdmin, StackBuilder ni símbolos de depuración)...'
    Extraer-Zip $zip 'pgsql/' $PG_DIR @('pgAdmin 4/', 'StackBuilder/', 'symbols/', 'doc/')
    Remove-Item $zip -Force
    if (-not (Test-Path (Join-Path $PG_DIR 'bin\pg_ctl.exe'))) { throw 'PostgreSQL no quedó bien descomprimido' }
}

# ---------- 2. Archivo .env ----------

if (Test-Path $ENV_FILE) {
    Escribir-Log '.env ya existe: no lo toco.'
} else {
    $clave = Clave-Al-Azar 24
    $contenido = @(
        "POSTGRES_PASSWORD=$clave",
        'PG_PUERTO=5433',
        'API_TOKEN=',
        'CONFIRMAR=mandar_mensaje,mandar_audio,responder,reenviar,borrar_mensaje',
        '# 0 = el auditor no gasta la llamada de prueba al arrancar (ahorra cupo del plan Pro)',
        'AUDITOR_PRUEBA_INICIAL=1'
    )
    # UTF-8 sin BOM, así lo lee cualquiera (Python, Go, PowerShell)
    [IO.File]::WriteAllLines($ENV_FILE, $contenido, (New-Object Text.UTF8Encoding $false))
    Escribir-Log '.env creado con una contraseña al azar para la base.'
}
$ejemplo = @(
    'POSTGRES_PASSWORD=cambiame123',
    'PG_PUERTO=5433',
    'API_TOKEN=',
    'CONFIRMAR=mandar_mensaje,mandar_audio,responder,reenviar,borrar_mensaje',
    'AUDITOR_PRUEBA_INICIAL=1'
)
[IO.File]::WriteAllLines((Join-Path $AQUI '.env.example'), $ejemplo, (New-Object Text.UTF8Encoding $false))

$cfg = Leer-Env $ENV_FILE
$CLAVE  = $cfg['POSTGRES_PASSWORD']
$PUERTO = if ($cfg['PG_PUERTO']) { $cfg['PG_PUERTO'] } else { '5433' }
if (-not $CLAVE) { throw "El .env no tiene POSTGRES_PASSWORD" }

# ---------- 3. Base de datos ----------

$PGBIN = Join-Path $PG_DIR 'bin'
$env:PATH = "$PGBIN;$env:PATH"
$env:PGPASSWORD = $CLAVE
$env:PGCLIENTENCODING = 'UTF8'   # init.sql tiene tildes: que psql lo lea como UTF-8

if (Test-Path (Join-Path $DATOS_PG 'PG_VERSION')) {
    Escribir-Log 'La base ya estaba creada en datos\postgres: no corro initdb.'
} else {
    New-Item -ItemType Directory -Force $DATOS_PG | Out-Null
    $pwfile = Join-Path $env:TEMP ("linkgestion-pw-{0}.txt" -f [guid]::NewGuid())
    [IO.File]::WriteAllText($pwfile, $CLAVE, (New-Object Text.UTF8Encoding $false))
    try {
        $cod = Ejecutar-Nativo (Join-Path $PGBIN 'initdb.exe') @('-D', $DATOS_PG, '-U', 'linkgestion',
            '--auth=scram-sha-256', "--pwfile=$pwfile", '-E', 'UTF8', '--locale=es-AR', '--lc-messages=C') -PermitirFalla
        if ($cod -ne 0) {
            Escribir-Log 'initdb con locale es-AR no anduvo; pruebo con locale C.'
            Remove-Item $DATOS_PG -Recurse -Force
            New-Item -ItemType Directory -Force $DATOS_PG | Out-Null
            Ejecutar-Nativo (Join-Path $PGBIN 'initdb.exe') @('-D', $DATOS_PG, '-U', 'linkgestion',
                '--auth=scram-sha-256', "--pwfile=$pwfile", '-E', 'UTF8', '--locale=C') | Out-Null
        }
    } finally {
        Remove-Item $pwfile -Force -ErrorAction SilentlyContinue   # la contraseña no queda tirada
    }
}

# Que escuche solo en esta PC y en el puerto del .env (se agrega al final de postgresql.conf, una vez)
$conf = Join-Path $DATOS_PG 'postgresql.conf'
$marca = '# --- linkgestion ---'
$textoConf = [IO.File]::ReadAllText($conf)
if ($textoConf -notmatch [regex]::Escape($marca)) {
    $extra = "`r`n$marca`r`nlisten_addresses = '127.0.0.1'`r`nport = $PUERTO`r`n"
    [IO.File]::AppendAllText($conf, $extra, (New-Object Text.UTF8Encoding $false))
    Escribir-Log "postgresql.conf: listen_addresses=127.0.0.1, port=$PUERTO"
}

$pgctl = Join-Path $PGBIN 'pg_ctl.exe'
$psql  = Join-Path $PGBIN 'psql.exe'
$pgLog = Join-Path $LOGS 'postgres_log.txt'
$yaAndaba = (Correr-Oculto $pgctl @('status', '-D', $DATOS_PG)) -eq 0
if ($yaAndaba) {
    Escribir-Log 'PostgreSQL ya estaba prendido: lo uso y lo dejo como estaba.'
} else {
    $cod = Correr-Oculto $pgctl @('start', '-D', $DATOS_PG, '-l', $pgLog, '-w', '-t', '60')
    if ($cod -ne 0) { throw "No arrancó PostgreSQL (código $cod). Mirá $pgLog" }
    Escribir-Log "PostgreSQL arrancado en 127.0.0.1:$PUERTO"
}

try {
    $conexion = @('-h', '127.0.0.1', '-p', $PUERTO, '-U', 'linkgestion', '-v', 'ON_ERROR_STOP=1', '-X', '-q')
    $existe = (& $psql @conexion -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = 'linkgestion'")
    if ($LASTEXITCODE -ne 0) { throw 'psql no pudo conectarse a PostgreSQL' }
    if ("$existe".Trim() -eq '1') {
        Escribir-Log 'La base linkgestion ya existe.'
    } else {
        Ejecutar-Nativo $psql ($conexion + @('-d', 'postgres', '-c', "CREATE DATABASE linkgestion ENCODING 'UTF8' TEMPLATE template0")) | Out-Null
        Escribir-Log 'Base linkgestion creada.'
    }
    # init.sql se puede correr muchas veces (IF NOT EXISTS / ON CONFLICT DO NOTHING)
    Ejecutar-Nativo $psql ($conexion + @('-d', 'linkgestion', '-f', (Join-Path $AQUI 'db\init.sql'))) | Out-Null
    # migraciones.sql también se puede repetir (la API y whatsapp.exe la aplican igual al arrancar)
    Ejecutar-Nativo $psql ($conexion + @('-d', 'linkgestion', '-f', (Join-Path $AQUI 'db\migraciones.sql'))) | Out-Null
    $n = (& $psql @conexion -d linkgestion -tAc 'SELECT count(*) FROM contactos')
    Escribir-Log "Tablas listas. Contactos cargados: $("$n".Trim())"
} finally {
    if (-not $yaAndaba) {
        $cod = Correr-Oculto $pgctl @('stop', '-D', $DATOS_PG, '-m', 'fast', '-w')
        Escribir-Log "PostgreSQL detenido (código $cod)."
    }
}

# ---------- 4. Python (venv) ----------

$py = Join-Path $VENV 'Scripts\python.exe'
if (Test-Path $py) {
    Escribir-Log 'El venv ya existe: lo reuso.'
} else {
    Ejecutar-Nativo 'py' @('-3.13', '-m', 'venv', $VENV) | Out-Null
    Escribir-Log 'venv creado con Python 3.13.'
}
Ejecutar-Nativo $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '--upgrade', 'pip') -PermitirFalla | Out-Null
Ejecutar-Nativo $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', (Join-Path $AQUI 'requirements.txt')) | Out-Null
# El Chromium de Playwright queda en la carpeta estándar del usuario (%LOCALAPPDATA%\ms-playwright)
Ejecutar-Nativo $py @('-m', 'playwright', 'install', 'chromium') | Out-Null

# ---------- 5. Servicio de WhatsApp (Go) ----------

# Todo lo de Go queda adentro de motores\ (no ensucia el perfil del usuario)
$env:GOROOT     = $GO_DIR
$env:GOPATH     = Join-Path $MOTORES 'gopath'
$env:GOMODCACHE = Join-Path $MOTORES 'gopath\pkg\mod'
$env:GOCACHE    = Join-Path $MOTORES 'gocache'
$env:GOENV      = Join-Path $MOTORES 'go.env'
$env:GOTOOLCHAIN = 'local'      # usar este Go, no bajar otro
$env:GOTELEMETRY = 'off'
$env:GOFLAGS    = '-modcacherw' # para poder borrar motores\ sin pelear con permisos
$env:CGO_ENABLED = '0'
$env:PATH = "$(Join-Path $GO_DIR 'bin');$env:PATH"
$go = Join-Path $GO_DIR 'bin\go.exe'

Push-Location (Join-Path $AQUI 'whatsapp')
try {
    Ejecutar-Nativo $go @('mod', 'tidy') | Out-Null
    Ejecutar-Nativo $go @('build', '-o', 'whatsapp.exe', '.') | Out-Null
} finally {
    Pop-Location
}
Escribir-Log 'whatsapp\whatsapp.exe compilado.'

Escribir-Log '================ Instalación terminada ================'
Escribir-Log 'Siguientes pasos: calibrar.exe (una vez) y agente.exe; después vincular WhatsApp (ver README.md).'

} catch {
    Escribir-Log "ERROR: $($_.Exception.Message)"
    Escribir-Log 'La instalación quedó a medias. Arreglá lo de arriba y volvé a correr instalar.ps1 (lo hecho no se repite).'
    exit 1
}
