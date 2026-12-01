<#
  desinstalar.ps1 - lo corre desinstalar.exe.

  1. Detiene todo lo que levantó agente.exe (por los PID de logs\pids.json, verificando que sean
     los nuestros) y la base de datos del agente (datos\postgres).
  2. Borra las tareas programadas "linkgestion - agente" y "linkgestion - setup".
  3. PREGUNTA antes de borrar los datos (base, sesión de WhatsApp, sesión de WhatsApp Web, libreta,
     calibración, audios bajados) y antes de borrar lo instalado (motores y venv).

  Nunca borra: guiones, grabaciones (datos\grabaciones), el código, ni nada fuera de agente\
  (salvo las dos tareas programadas). El Chromium de Playwright (%LOCALAPPDATA%\ms-playwright)
  tampoco: se avisa cómo sacarlo a mano.

  -Simular: solo muestra lo que haría.
#>
param([switch]$Simular)

$AQUI = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$LOGS = Join-Path $AQUI 'logs'
$PIDS = Join-Path $LOGS 'pids.json'
$PG   = Join-Path $AQUI 'motores\pgsql\bin\pg_ctl.exe'
$PGD  = Join-Path $AQUI 'datos\postgres'

function Hacer([string]$que, [scriptblock]$accion) {
    if ($Simular) { Write-Host "  (simulado) $que"; return }
    Write-Host "  $que"
    try { & $accion } catch { Write-Host "    no se pudo: $($_.Exception.Message)" -ForegroundColor Yellow }
}

function Preguntar([string]$texto) {
    if ($Simular) { Write-Host "$texto (s/N): (simulado: no)"; return $false }
    $r = Read-Host "$texto (s/N)"
    return ($r -match '^(s|si|sí)$')
}

Write-Host '=== Desinstalar el agente de linkgestion ===' -ForegroundColor Cyan

# ---------- 1. detener ----------
Write-Host "`n1) Detengo lo que esté corriendo"
if (Test-Path $PIDS) {
    $p = Get-Content $PIDS -Raw -Encoding UTF8 | ConvertFrom-Json
    $a = Get-Process -Id ([int]$p.agente.pid) -ErrorAction SilentlyContinue
    if ($a -and $a.Path -eq $p.agente.exe) {
        Hacer "agente.exe (PID $($a.Id)): al cerrarlo, Windows cierra todo lo que lanzó" { Stop-Process -Id $a.Id -Force }
        if (-not $Simular) { Start-Sleep -Seconds 2 }
    }
    foreach ($s in $p.servicios.PSObject.Properties) {
        $q = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$s.Value)" -ErrorAction SilentlyContinue
        # solo si sigue vivo Y su línea de comando apunta a esta carpeta (o es nuestro ollama serve)
        if ($q -and ($q.CommandLine -like "*$AQUI*" -or ($s.Name -eq 'ollama' -and $q.CommandLine -like '*serve*'))) {
            Hacer "$($s.Name) (PID $($q.ProcessId))" { Stop-Process -Id $q.ProcessId -Force }
        }
    }
} else {
    Write-Host '  agente.exe no está corriendo (no hay logs\pids.json).'
}
if (Test-Path $PG) {
    $null = & $PG status -D $PGD 2>$null
    if ($LASTEXITCODE -eq 0) { Hacer 'la base de datos del agente (pg_ctl stop)' { & $PG stop -D $PGD -m fast -w 2>$null | Out-Null } }
}

# ---------- 2. tareas programadas ----------
Write-Host "`n2) Tareas programadas"
foreach ($t in 'linkgestion - agente', 'linkgestion - setup', 'linkgestion - Modo mejor rendimiento') {
    if (Get-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue) {
        Hacer "borro '$t'" { Unregister-ScheduledTask -TaskName $t -Confirm:$false }
    } else {
        Write-Host "  '$t': no estaba."
    }
}

# ---------- 3. datos (preguntando) ----------
Write-Host "`n3) Datos"
$datos = @('datos\postgres', 'datos\perfil-navegador', 'datos\libreta_contactos.md', 'datos\libreta_contactos.json',
           'datos\calibracion.json', 'datos\calibracion_ultima.json', 'datos\envios_navegador.json', 'media')
$hay = @($datos | Where-Object { Test-Path (Join-Path $AQUI $_) })
if ($hay.Count -eq 0) {
    Write-Host '  No hay datos para borrar.'
} elseif (Preguntar "  ¿Borro los datos (mensajes guardados, sesión de WhatsApp y de WhatsApp Web, libreta, calibración, audios bajados)? Las grabaciones quedan") {
    foreach ($d in $hay) { Hacer "borro $d" { Remove-Item -Recurse -Force (Join-Path $AQUI $d) } }
} else {
    Write-Host '  Los datos quedan.'
}

Write-Host "`n4) Lo instalado"
$inst = @(@('motores', 'venv') | Where-Object { Test-Path (Join-Path $AQUI $_) })
if ($inst.Count -gt 0 -and (Preguntar "  ¿Borro lo instalado ($($inst -join ', '))? Se puede volver a instalar con instalar.exe")) {
    foreach ($d in $inst) { Hacer "borro $d" { Remove-Item -Recurse -Force (Join-Path $AQUI $d) } }
} else {
    Write-Host '  Lo instalado queda.'
}

Write-Host "`nListo. No toqué guiones, grabaciones ni nada fuera de agente\ (salvo las tareas)."
Write-Host "El Chromium de Playwright queda en $env:LOCALAPPDATA\ms-playwright (se puede borrar a mano)."
