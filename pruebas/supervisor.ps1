<#
supervisor.ps1 - vigila la batería de pruebas (correr_todo.ps1 / ablacion2.py) sin tocarla

Mira cada 20 s y TERMINA (devolviendo un aviso) apenas pasa algo para informar:
  AVANCE     terminó una configuración o una parte (hay líneas nuevas de resultado en el log)
  FIN        la batería terminó
  CAIDA      el proceso de la batería ya no existe y no llegó al final
  TRABADO    el proceso no usó CPU en 3 minutos (posible cuelgue)
  LENTO      más de 15 minutos sin ninguna línea nueva de resultado (sigue trabajando)
  LOOP       una transcripción nueva de la caché tiene frases repetidas en cadena (alucinación)
  SIGUE      pasaron 12 minutos sin novedades: aviso de que sigue todo bien
Uso:  powershell -NoProfile -ExecutionPolicy Bypass -File pruebas\supervisor.ps1
#>
$RAIZ  = Split-Path $PSScriptRoot -Parent
$LOG   = Join-Path $PSScriptRoot 'correr_todo_log.txt'
$CACHE = Join-Path $PSScriptRoot 'cache'
$ESTADO = Join-Path $PSScriptRoot 'supervisor_estado.json'
$PY    = Join-Path $RAIZ 'venv\Scripts\python.exe'

function LineasResultado {
    # Líneas del log que traen un resultado (errores/palabras) o encabezados de parte / fin
    @(Get-Content $LOG -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_ -match '\d+/\d+\s+\d+\.\d%|=== PARTE|===== fin|Transcripciones nuevas' })
}
function Avisar($tipo, $detalle) { Write-Output "SUPERVISOR: $tipo"; if ($detalle) { $detalle | ForEach-Object { Write-Output "  $_" } }; exit 0 }

# Estado de la vuelta anterior (cuántas líneas de resultado ya se informaron, qué cachés ya se revisaron)
$prev = if (Test-Path $ESTADO) { Get-Content $ESTADO -Raw | ConvertFrom-Json } else { $null }
$informadas = if ($prev) { [int]$prev.informadas } else { 0 }
$revisadas = @{}; if ($prev -and $prev.revisadas) { $prev.revisadas | ForEach-Object { $revisadas[$_] = $true } }
function Guardar($n) { @{ informadas = $n; revisadas = @($revisadas.Keys) } | ConvertTo-Json | Out-File $ESTADO -Encoding utf8 }

$inicio = Get-Date
$ultimaNovedad = Get-Date
$cpuAnterior = $null; $cpuQuieta = Get-Date

while ($true) {
    Start-Sleep 20
    $lineas = LineasResultado
    $proc = Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'ablacion2\.py' } |
            Sort-Object WorkingSetSize -Descending | Select-Object -First 1

    # FIN / AVANCE
    if ($lineas -match '===== fin') { Guardar $lineas.Count; Avisar 'FIN' $lineas[$informadas..($lineas.Count - 1)] }
    if ($lineas.Count -gt $informadas) {
        $nuevas = $lineas[$informadas..($lineas.Count - 1)]
        Guardar $lineas.Count
        Avisar 'AVANCE' $nuevas
    }

    # CAIDA
    if (-not $proc) {
        Start-Sleep 5
        if (-not (LineasResultado -match '===== fin')) { Avisar 'CAIDA' (Get-Content $LOG -Encoding UTF8 -Tail 8) }
    }

    # TRABADO: el proceso no suma CPU en 3 minutos
    $cpu = (Get-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue).CPU
    if ($cpuAnterior -ne $null -and $cpu -gt $cpuAnterior + 1) { $cpuQuieta = Get-Date }
    $cpuAnterior = $cpu
    if (((Get-Date) - $cpuQuieta).TotalMinutes -ge 3) {
        Avisar 'TRABADO' @("el proceso $($proc.ProcessId) no usó CPU en 3 minutos", "CPU acumulada: $([math]::Round($cpu)) s") + (Get-Content $LOG -Encoding UTF8 -Tail 4)
    }

    # LOOP: revisar transcripciones nuevas de la caché
    Get-ChildItem $CACHE -Recurse -Filter *.json -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'config.json' -and -not $revisadas.ContainsKey($_.FullName) } | ForEach-Object {
        $revisadas[$_.FullName] = $true
        $r = & $PY -c "import json,sys,collections; t=json.load(open(sys.argv[1],encoding='utf-8'))['texto'].lower().split(); c=collections.Counter(tuple(t[i:i+4]) for i in range(len(t)-3)); g,n=(c.most_common(1) or [((),0)])[0]; print(n, ' '.join(g))" $_.FullName 2>$null
        $n = [int]("$r".Split(' ')[0])
        if ($n -ge 4) { Guardar $informadas; Avisar 'LOOP' @("$($_.Directory.Name)\$($_.Name): la frase '$("$r".Substring("$r".IndexOf(' ') + 1))' se repite $n veces") }
        $ultimaNovedad = Get-Date
    }
    Guardar $informadas

    # LENTO / SIGUE
    if (((Get-Date) - $ultimaNovedad).TotalMinutes -ge 15) { Avisar 'LENTO' @("15 min sin transcripciones nuevas ni resultados") + (Get-Content $LOG -Encoding UTF8 -Tail 3) }
    if (((Get-Date) - $inicio).TotalMinutes -ge 12) {
        $hechas = @($revisadas.Keys).Count
        Avisar 'SIGUE' @("sin resultados nuevos en 12 min, pero sigue trabajando", "transcripciones en caché: $hechas", "CPU del proceso: $([math]::Round($cpu)) s")
    }
}
