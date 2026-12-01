<#
  vigilante.ps1 - lo lanza agente.exe y corre mientras el agente esté abierto (pedido del usuario,
  2026-11-30: "el vigilante tiene que estar puesto siempre").
  Cada 3 s mira los logs del agente; si aparece un error, lo anota con su contexto en
  logs\errores.log (fecha, archivo y las últimas líneas). No toca nada más.
#>
param([string]$Logs = (Join-Path (Split-Path $PSScriptRoot -Parent) 'logs'))
$ErrorActionPreference = 'SilentlyContinue'
$salida = Join-Path $Logs 'errores.log'
$archivos = 'agente.log', 'asistente.log', 'api.log', 'api.err.log', 'navegador.log', 'navegador.err.log',
            'auditor.log', 'auditor.err.log', 'whatsapp.log', 'whatsapp.err.log'
$patron = 'Traceback|Exception|ERROR|Error:|error"|FALL|no pude|No pude|no responde|NO contesta|"ok": false|no arranc|crash|panic'
$ignorar = 'WebSocket|close to websocket|GET /salud|errores\.log'
$utf8 = New-Object System.Text.UTF8Encoding($false)

$vistos = @{}
foreach ($a in $archivos) { $f = Join-Path $Logs $a; $vistos[$a] = if (Test-Path $f) { @(Get-Content $f -Encoding UTF8).Count } else { 0 } }
[IO.File]::AppendAllText($salida, "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] vigilante arrancado`r`n", $utf8)

while ($true) {
    Start-Sleep 3
    foreach ($a in $archivos) {
        $f = Join-Path $Logs $a
        if (-not (Test-Path $f)) { continue }
        $l = @(Get-Content $f -Encoding UTF8)
        if ($l.Count -lt $vistos[$a]) { $vistos[$a] = 0 }        # el log se rotó al reiniciar
        if ($l.Count -le $vistos[$a]) { continue }
        $nuevas = $l[$vistos[$a]..($l.Count - 1)]
        $desde = $vistos[$a]; $vistos[$a] = $l.Count
        $malas = @($nuevas | Where-Object { $_ -match $patron -and $_ -notmatch $ignorar })
        if ($malas.Count) {
            $contexto = $l[[Math]::Max(0, $desde - 5)..($l.Count - 1)] | Select-Object -Last 20
            $texto = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] PROBLEMA en $($a):`r`n" +
                     (($contexto | ForEach-Object { "    $_" }) -join "`r`n") + "`r`n"
            [IO.File]::AppendAllText($salida, $texto, $utf8)
        }
    }
}
