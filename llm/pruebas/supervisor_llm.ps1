<#
supervisor_llm.ps1 - vigila correr_velocidad.ps1 sin tocarla. Termina (devolviendo un aviso) cuando:
  AVANCE   hay líneas nuevas en llm\resultados\velocidad_log.txt
  FIN      apareció "velocidad LLM: fin"
  CAIDA    la fila ya no corre y no llegó al final
  TRABADO  ningún proceso de la prueba usó CPU en 5 minutos
  SIGUE    12 minutos sin novedades (pero sigue trabajando)
#>
$LOG = Join-Path (Split-Path $PSScriptRoot -Parent) 'resultados\velocidad_log.txt'
$ESTADO = Join-Path $PSScriptRoot 'supervisor_llm_estado.txt'
$visto = if (Test-Path $ESTADO) { [int](Get-Content $ESTADO) } else { 0 }
function Lineas { @(Get-Content $LOG -Encoding UTF8 -ErrorAction SilentlyContinue) }
function Avisar($tipo, $det) { Write-Output "SUPERVISOR: $tipo"; $det | ForEach-Object { Write-Output "  $_" }; exit 0 }
function CpuPrueba { (Get-Process python, llama-bench, ollama -ErrorAction SilentlyContinue | Measure-Object CPU -Sum).Sum }

$inicio = Get-Date; $cpuPrev = CpuPrueba; $cpuQuieta = Get-Date
while ($true) {
    Start-Sleep 20
    $l = Lineas
    if ($l.Count -gt $visto) {
        $nuevas = $l[$visto..($l.Count - 1)]; $l.Count | Out-File $ESTADO
        if ($nuevas -match 'velocidad LLM: fin') { Avisar 'FIN' $nuevas }
        Avisar 'AVANCE' $nuevas
    }
    $fila = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'correr_velocidad\.ps1' -and $_.ProcessId -ne $PID }
    if (-not $fila) { Start-Sleep 5; if (-not ((Lineas) -match 'velocidad LLM: fin')) { Avisar 'CAIDA' (Get-Content $LOG -Encoding UTF8 -Tail 5) } }
    $cpu = CpuPrueba
    if ($cpu -gt $cpuPrev + 1) { $cpuQuieta = Get-Date }
    $cpuPrev = $cpu
    if (((Get-Date) - $cpuQuieta).TotalMinutes -ge 5) { Avisar 'TRABADO' @("ningún proceso de la prueba usó CPU en 5 min") }
    if (((Get-Date) - $inicio).TotalMinutes -ge 12) { Avisar 'SIGUE' @("12 min sin líneas nuevas, pero sigue trabajando (CPU: $([math]::Round($cpu)) s)") }
}
