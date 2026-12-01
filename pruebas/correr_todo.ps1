<#
correr_todo.ps1 - corre la batería completa de pruebas de transcripción, de a una y en orden

Antes de arrancar verifica que la PC esté tranquila: sin otra prueba de Python, sin el asistente
abierto y sin Ollama/llama.cpp corriendo (todos usan la misma CPU y ensucian las mediciones).

  1. pruebas\ablacion2.py completo (modelo, correcciones, confianza, robustez a distintas voces)
     sobre todos los guiones de pruebas\set_pruebas.json (3 a 10).

Resultado: pruebas\ablacion2_resultados.txt. Registro de la corrida: pruebas\correr_todo_log.txt.
Tarda ~2 h la primera vez (después usa la caché y solo transcribe lo nuevo).

Uso:  powershell -NoProfile -ExecutionPolicy Bypass -File pruebas\correr_todo.ps1
#>
$RAIZ = Split-Path $PSScriptRoot -Parent
$LOG  = Join-Path $PSScriptRoot 'correr_todo_log.txt'
function Anotar($m) { $l = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $m"; Write-Output $l; $l | Out-File $LOG -Append -Encoding utf8 }

$ocupados = @(Get-Process python, ollama, 'ollama app', llama-server, llama-cli -ErrorAction SilentlyContinue)
if ($ocupados.Count -gt 0) {
    Anotar "NO ARRANCO: hay procesos usando la CPU: $(($ocupados | ForEach-Object { $_.Name } | Sort-Object -Unique) -join ', ')"
    Anotar "Cerralos (o esperá que terminen) y volvé a correr este script."
    exit 1
}
$enchufado = (Get-CimInstance -ClassName BatteryStatus -Namespace root\wmi -ErrorAction SilentlyContinue | Select-Object -First 1).PowerOnline
if ($enchufado -eq $false) { Anotar "AVISO: la PC está a batería; las mediciones de tiempo van a salir peores." }

Set-Location $RAIZ
$env:PYTHONIOENCODING = 'utf-8'
Anotar "===== batería de transcripción: inicio ====="
& "$RAIZ\venv\Scripts\python.exe" "$RAIZ\pruebas\ablacion2.py" 2>&1 | Where-Object { $_ -notmatch 'Cargando|Modelo listo' } | ForEach-Object { Anotar $_ }
Anotar "===== fin: ver pruebas\ablacion2_resultados.txt ====="
