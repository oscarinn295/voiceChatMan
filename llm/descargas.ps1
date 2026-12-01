<#
descargas.ps1 - deja todo listo para las pruebas del LLM local (Fase 0 y 1 de plan_de_pruebas.md)

Qué hace, en orden (si algo ya está hecho, lo saltea):
  1. Crea llm\modelos\ y copia ahí el qwen2.5:3b que vino con el asistente anterior. (El 2026-11-30 se verificó
     la copia con SHA-256 y se borró el original de el asistente anterior, a pedido del usuario: es un movimiento.)
  2. Apunta OLLAMA_MODELS (variable de usuario) a llm\modelos\ollama.
  3. Actualiza Ollama con winget.
  4. Baja con Ollama: qwen3.5:4b y gemma4:e4b. Nemotron quedó descartado.
  5. Baja llama.cpp para Windows: CPU, Vulkan, SYCL y OpenVINO (el último release numerado que
     tenga binarios de Windows) y los descomprime en llm\llama.cpp\<variante>\.
  6. Crea llm\venv-openvino (Python 3.13) con openvino-genai y huggingface_hub.
  7. Baja los modelos ya convertidos a OpenVINO: Qwen3.5-4B y gemma-4-E4B en INT4.

No carga ningún modelo ni corre pruebas: solo descarga e instala.
Todo queda registrado en llm\descargas_log.txt.

Uso:  powershell -NoProfile -ExecutionPolicy Bypass -File llm\descargas.ps1
#>
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$LLM      = $PSScriptRoot
$MODELOS  = Join-Path $LLM 'modelos'
$OLLAMA_M = Join-Path $MODELOS 'ollama'
$LLAMACPP = Join-Path $LLM 'llama.cpp'
$VENV_OV  = Join-Path $LLM 'venv-openvino'
$OV_M     = Join-Path $MODELOS 'openvino'
$LOG      = Join-Path $LLM 'descargas_log.txt'
$OLLAMA   = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
$ANTERIOR_OLLAMA = Join-Path $env:LOCALAPPDATA 'AsistenteAnterior\ollama-modelos'
$PY313    = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'

# Corre un programa externo (ollama, pip, python) y devuelve su código de salida.
# Por qué: esos programas escriben el progreso por la salida de errores, y PowerShell 5.1 con
# $ErrorActionPreference = 'Stop' lo toma como un error y corta todo el script (pasó con
# "ollama pull"). Acá se ignora esa salida y se juzga solo por el código de salida.
function Correr($exe, [string[]]$argumentos) {
    $antes = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $exe @argumentos *> $null; return $LASTEXITCODE }
    finally { $ErrorActionPreference = $antes }
}

# Reintenta una descarga hasta 3 veces si falla (corte de red, servidor caído). No arranca de cero:
# Ollama y Hugging Face guardan los pedazos ya bajados (archivos "-partial" / ".incomplete") y
# retoman desde ahí. Espera 30 s, 60 s entre intentos.
function ConReintentos([string]$nombre, [scriptblock]$accion) {
    for ($intento = 1; $intento -le 3; $intento++) {
        $codigo = & $accion
        if ($codigo -eq 0) { return 0 }
        if ($intento -lt 3) {
            Anotar "   $nombre falló (código $codigo), reintento $($intento + 1)/3 en $($intento * 30) s (retoma lo ya bajado)..."
            Start-Sleep ($intento * 30)
        }
    }
    return $codigo
}

function Anotar($m) {
    $linea = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m"
    Write-Output $linea
    $linea | Out-File -FilePath $LOG -Append -Encoding utf8
}

Anotar "===== inicio de descargas ====="
New-Item -ItemType Directory -Force $MODELOS, $OLLAMA_M, $LLAMACPP, $OV_M | Out-Null

# --- 1. Copiar el qwen2.5:3b de el asistente anterior ---
if (-not (Test-Path (Join-Path $OLLAMA_M 'manifests\registry.ollama.ai\library\qwen2.5\3b')) -and (Test-Path $ANTERIOR_OLLAMA)) {
    Anotar "1. copiando qwen2.5:3b desde la carpeta de el asistente anterior..."
    robocopy $ANTERIOR_OLLAMA $OLLAMA_M /E /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy falló ($LASTEXITCODE)" }
    Anotar "1. ok"
} else { Anotar "1. qwen2.5:3b ya está en llm\modelos\ollama (o no hay carpeta de el asistente anterior: se baja en el paso 4)" }

# --- 2. OLLAMA_MODELS ---
[Environment]::SetEnvironmentVariable('OLLAMA_MODELS', $OLLAMA_M, 'User')
$env:OLLAMA_MODELS = $OLLAMA_M
Anotar "2. OLLAMA_MODELS = $OLLAMA_M"

# --- 3. Actualizar Ollama ---
Anotar "3. actualizando Ollama con winget (si ya está al día, no hace nada)..."
Get-Process 'ollama', 'ollama app' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
$null = Correr "$env:LOCALAPPDATA\Microsoft\WindowsApps\winget.exe" @('upgrade', '--id', 'Ollama.Ollama', '-e', '--silent', '--accept-package-agreements', '--accept-source-agreements', '--disable-interactivity')
Start-Sleep 3
Get-Process 'ollama', 'ollama app' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue   # el instalador puede abrirlo solo
$version = (Get-Item $OLLAMA).VersionInfo.ProductVersion
Anotar "3. Ollama: $version"

# --- 4. Modelos de Ollama ---
Anotar "4. arrancando Ollama solo para descargar..."
$servidor = Start-Process -FilePath $OLLAMA -ArgumentList 'serve' -WindowStyle Hidden -PassThru
Start-Sleep 5
try {
    foreach ($m in 'qwen2.5:3b', 'qwen3.5:4b', 'gemma4:e4b') {
        Anotar "4. ollama pull $m ..."
        $codigo = ConReintentos "ollama pull $m" { Correr $OLLAMA @('pull', $m) }
        if ($codigo -ne 0) { Anotar "4. ERROR bajando $m (código $codigo)" } else { Anotar "4. ok $m" }
    }
    Anotar "4. modelos en Ollama:"
    $antes = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    (& $OLLAMA list 2>$null) | ForEach-Object { Anotar "     $_" }
    $ErrorActionPreference = $antes
} finally {
    Stop-Process -Id $servidor.Id -Force -ErrorAction SilentlyContinue   # que no quede ocupando RAM
    Get-Process 'ollama' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# --- 5. llama.cpp para Windows ---
$rels = Invoke-RestMethod -UseBasicParsing 'https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10' -Headers @{ 'User-Agent' = 'linkgestion-descargas' }
$rel = $rels | Where-Object { @($_.assets | Where-Object name -match 'win-cpu-x64\.zip$').Count -gt 0 } | Select-Object -First 1
Anotar "5. llama.cpp release $($rel.tag_name)"
foreach ($variante in 'cpu', 'vulkan', 'sycl', 'openvino') {
    $destino = Join-Path $LLAMACPP $variante
    if (Test-Path (Join-Path $destino 'llama-cli.exe')) { Anotar "5. $variante ya estaba"; continue }
    $asset = $rel.assets | Where-Object { $_.name -match "win-$variante.*-x64\.zip$" } | Select-Object -First 1
    if (-not $asset) { Anotar "5. no hay binario $variante en $($rel.tag_name)"; continue }
    $zip = Join-Path $LLAMACPP $asset.name
    Anotar "5. bajando $($asset.name) ($([math]::Round($asset.size/1MB)) MB)..."
    $null = ConReintentos $asset.name {
        try { Invoke-WebRequest -UseBasicParsing $asset.browser_download_url -OutFile $zip; 0 } catch { 1 }
    }
    if ((Get-Item $zip -ErrorAction SilentlyContinue).Length -ne $asset.size) { Anotar "5. ERROR: $($asset.name) incompleto"; continue }
    Expand-Archive $zip -DestinationPath $destino -Force
    Remove-Item $zip
    Anotar "5. ok $variante -> $destino"
}
$rel.tag_name | Out-File (Join-Path $LLAMACPP 'version.txt') -Encoding utf8

# --- 6. venv de OpenVINO ---
if (-not (Test-Path (Join-Path $VENV_OV 'Scripts\python.exe'))) {
    Anotar "6. creando venv-openvino (Python 3.13)..."
    $null = Correr $PY313 @('-m', 'venv', $VENV_OV)
}
$pyov = Join-Path $VENV_OV 'Scripts\python.exe'
Anotar "6. instalando openvino-genai y huggingface_hub..."
$null = Correr $pyov @('-m', 'pip', 'install', '--upgrade', 'pip', '--disable-pip-version-check', '-q')
$codigo = Correr $pyov @('-m', 'pip', 'install', 'openvino-genai', 'huggingface_hub', '--disable-pip-version-check', '-q')
if ($codigo -ne 0) { Anotar "6. ERROR instalando openvino-genai (código $codigo)" }
$antes = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
$versiones = & $pyov -c "import openvino, openvino_genai; print('openvino', openvino.__version__, '| genai', openvino_genai.__version__)" 2>$null
$ErrorActionPreference = $antes
Anotar "6. $versiones"

# --- 7. Modelos OpenVINO (INT4, ya convertidos) ---
foreach ($repo in 'OpenVINO/Qwen3.5-4B-int4-ov', 'OpenVINO/gemma-4-E4B-it-int4-ov') {
    $destino = Join-Path $OV_M ($repo.Split('/')[1])
    Anotar "7. bajando $repo ..."
    $codigo = ConReintentos "descarga $repo" { Correr $pyov @('-c', "from huggingface_hub import snapshot_download; snapshot_download('$repo', local_dir=r'$destino')") }
    if ($codigo -ne 0) { Anotar "7. ERROR bajando $repo (código $codigo)" } else { Anotar "7. ok $repo -> $destino" }
}

# --- Resumen ---
Anotar "===== resumen ====="
foreach ($d in $OLLAMA_M, $LLAMACPP, $VENV_OV, $OV_M) {
    $gb = [math]::Round((Get-ChildItem $d -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1GB, 2)
    Anotar "  $d : $gb GB"
}
Anotar "===== fin ====="
