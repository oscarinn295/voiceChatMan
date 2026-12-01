<#
continuar_bateria.ps1 - relevo de la batería, independiente de la sesión de Claude

Lo corre la tarea programada "linkgestion - continuar bateria". Hace:
  1. Espera mientras la batería (ablacion2.py) esté corriendo.
  2. Cuando no hay batería corriendo: si ya terminó (ablacion2_resultados.txt se escribió después de
     que arrancó este relevo), no hace nada. Si no terminó (por ejemplo porque se cerró la sesión y
     se cortó), vuelve a correr correr_todo.ps1: usa la caché y sigue donde quedó.
Todo queda anotado en correr_todo_log.txt.
#>
$LOG = Join-Path $PSScriptRoot 'correr_todo_log.txt'
$RES = Join-Path $PSScriptRoot 'ablacion2_resultados.txt'
function Anotar($m) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  [relevo] $m" | Out-File $LOG -Append -Encoding utf8 }
function BateriaCorriendo { [bool](Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'ablacion2\.py' }) }

$inicio = Get-Date
Anotar "relevo activo: espero a que la batería actual termine o se corte"
while (BateriaCorriendo) { Start-Sleep 30 }
Start-Sleep 10
if ((Test-Path $RES) -and (Get-Item $RES).LastWriteTime -gt $inicio) {
    Anotar "la batería terminó bien sola; no hace falta retomar"
    exit 0
}
Anotar "la batería se cortó antes de terminar: la retomo (usa la caché)"
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'correr_todo.ps1')
Anotar "relevo terminado"
