<#
correr_velocidad.ps1 - Fase 3 de plan_de_pruebas.md: velocidad de los LLM, de a una prueba

Orden (nunca dos a la vez):
  1. llama.cpp: CPU (10 y 12 hilos), GPU vía Vulkan, SYCL y OpenVINO. Mismos GGUF que Ollama.
  2. Ollama en CPU (10 y 12 hilos): qwen2.5:3b, qwen3.5:4b, gemma4:e4b.
  3. OpenVINO GenAI: qwen3.5 y gemma4 INT4, en CPU y en GPU.
No arranca si hay otra prueba, el asistente u Ollama corriendo. Avisa si la PC está a batería.
Registro: llm\resultados\velocidad_log.txt. Datos: llm\resultados\velocidad.jsonl.
Uso:  ...correr_velocidad.ps1              -> las 3 partes
      ...correr_velocidad.ps1 -Partes 2,3  -> solo Ollama y OpenVINO GenAI
#>
# Como texto ("2,3") y no como lista de números: con powershell -File, "2,3" llegaba como el número 23
# y no corría ninguna parte (pasó el 2026-11-30).
# Va a otra variable ($lista): si se reasigna a $Partes, que es [string], PowerShell la vuelve texto.
param([string]$Partes = '1,2,3')
$lista = @($Partes -split '[,; ]+' | Where-Object { $_ } | ForEach-Object { [int]$_ })
$LLM = Split-Path $PSScriptRoot -Parent
$RES = Join-Path $LLM 'resultados'
New-Item -ItemType Directory -Force $RES | Out-Null
$LOG = Join-Path $RES 'velocidad_log.txt'
function Anotar($m) { $l = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m"; Write-Output $l; [System.IO.File]::AppendAllText($LOG, "$l`r`n", (New-Object System.Text.UTF8Encoding($false))) }

$ocupados = @(Get-Process python, ollama, 'ollama app', llama-server, llama-cli, llama-bench -ErrorAction SilentlyContinue)
if ($ocupados.Count -gt 0) { Anotar "NO ARRANCO: hay procesos usando la CPU: $(($ocupados | ForEach-Object Name | Sort-Object -Unique) -join ', ')"; exit 1 }
$enchufado = (Get-CimInstance -ClassName BatteryStatus -Namespace root\wmi -ErrorAction SilentlyContinue | Select-Object -First 1).PowerOnline
if ($enchufado -eq $false) { Anotar "AVISO: la PC está a batería; las velocidades van a salir peores." }

$env:PYTHONIOENCODING = 'utf-8'
# La ruta de los modelos de Ollama se lee de la variable de USUARIO: una ventana abierta antes de
# cambiarla puede tener la ruta vieja (pasó el 2026-11-30: Ollama devolvía 404 buscando en el asistente anterior).
$env:OLLAMA_MODELS = [Environment]::GetEnvironmentVariable('OLLAMA_MODELS', 'User')
$PY  = Join-Path (Split-Path $LLM -Parent) 'venv\Scripts\python.exe'
$PYO = Join-Path $LLM 'venv-openvino\Scripts\python.exe'
$OLLAMA = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'

Anotar "===== velocidad LLM: inicio (partes: $($lista -join ', ')) ====="
if ($lista -contains 1) {
    Anotar "--- 1/3 llama.cpp (CPU, Vulkan, SYCL, OpenVINO) ---"
    & $PY (Join-Path $PSScriptRoot 'bench_llamacpp.py') cpu vulkan sycl openvino 2>&1 | Where-Object { $_ -notmatch '^\s*$' } | ForEach-Object { Anotar "$_" }
}

if ($lista -contains 2) {
    Anotar "--- 2/3 Ollama (CPU) ---"
    $servidor = Start-Process -FilePath $OLLAMA -ArgumentList 'serve' -WindowStyle Hidden -PassThru
    Start-Sleep 6
    try {
        & $PY (Join-Path $PSScriptRoot 'bench_ollama.py') qwen2.5:3b qwen3.5:4b gemma4:e4b --hilos 10 12 2>&1 | Where-Object { $_ -notmatch '^\s*$' } | ForEach-Object { Anotar "$_" }
    } finally {
        Stop-Process -Id $servidor.Id -Force -ErrorAction SilentlyContinue
        Get-Process ollama -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    }
}

if ($lista -contains 3) {
    Anotar "--- 3/3 OpenVINO GenAI (CPU y GPU) ---"
    & $PYO (Join-Path $PSScriptRoot 'bench_openvino.py') CPU GPU 2>&1 | Where-Object { $_ -notmatch '^\s*$' } | ForEach-Object { Anotar "$_" }
}

Anotar "===== velocidad LLM: fin ====="
