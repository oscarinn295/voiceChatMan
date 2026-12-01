<#
  borrar_datos.ps1 - lo corre borrar_datos.exe. Deja el agente "de fábrica" (para otra cuenta de
  WhatsApp u otra persona) SIN desinstalarlo.

  1. Pregunta: hay que escribir SI.
  2. Detiene agente.exe y sus servicios (por los PID de logs\pids.json, verificando que sean nuestros).
  3. Borra la sesión de whatsmeow (vacía las tablas whatsmeow_*: el próximo inicio pide QR) y el
     perfil de WhatsApp Web (datos\perfil-navegador).
  4. Vacía contactos (también los manuales: no se vuelven a sembrar), mensajes, chats, envíos,
     acciones, auditorías y recordatorios; borra media\, la libreta, la calibración, usuario.json,
     las grabaciones de pedidos (datos\grabaciones), los logs con datos del usuario y
     logs\auditorias*.jsonl.
  5. Restaura ..\hotwords.json y ..\estilo.txt desde defecto\ (con -Respaldo, antes guarda una copia
     de los actuales y de lo borrable en datos\respaldo_usuario_<fecha>\; por defecto NO, por privacidad).
  6. Deja datos\primer_inicio.flag: el próximo agente.exe hace el circuito de primera vez.

  NO toca: motores, venv, modelos, guiones, grabaciones ni pruebas fuera de agente\.
  -Simular: solo muestra lo que haría.
#>
param([switch]$Simular, [switch]$Respaldo)

$AQUI    = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$PROY    = Split-Path -Parent $AQUI
$LOGS    = Join-Path $AQUI 'logs'
$DATOS   = Join-Path $AQUI 'datos'
$PIDS    = Join-Path $LOGS 'pids.json'
$PGBIN   = Join-Path $AQUI 'motores\pgsql\bin'
$PGD     = Join-Path $DATOS 'postgres'

function Hacer([string]$que, [scriptblock]$accion) {
    if ($Simular) { Write-Host "  (simulado) $que"; return }
    Write-Host "  $que"
    try { & $accion } catch { Write-Host "    no se pudo: $($_.Exception.Message)" -ForegroundColor Yellow }
}

Write-Host '=== Borrar los datos del usuario (el agente queda instalado) ===' -ForegroundColor Cyan
Write-Host 'Se borran las sesiones de WhatsApp (whatsmeow y WhatsApp Web), los contactos, los mensajes,'
Write-Host 'los audios, la calibración y todo lo que el agente guardó de esta persona.'
if ($Simular) {
    Write-Host '(modo simulado: no se borra nada)' -ForegroundColor Yellow
} else {
    $r = Read-Host '¿Seguro? Se borran las sesiones de WhatsApp y todos los datos del usuario. Escribí SI para seguir'
    if ($r.Trim().ToUpper() -notin @('SI', 'SÍ')) { Write-Host 'Cancelado: no se borró nada.'; exit 1 }
}

# ---------- 2. detener ----------
Write-Host "`n1) Detengo lo que esté corriendo"
if (Test-Path $PIDS) {
    $p = Get-Content $PIDS -Raw -Encoding UTF8 | ConvertFrom-Json
    $a = Get-Process -Id ([int]$p.agente.pid) -ErrorAction SilentlyContinue
    if ($a -and $a.Path -eq $p.agente.exe) {
        Hacer "agente.exe (PID $($a.Id)) y lo que lanzó" { Stop-Process -Id $a.Id -Force; Start-Sleep -Seconds 2 }
    }
    foreach ($s in $p.servicios.PSObject.Properties) {
        $q = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$s.Value)" -ErrorAction SilentlyContinue
        if ($q -and ($q.CommandLine -like "*$AQUI*" -or ($s.Name -eq 'ollama' -and $q.CommandLine -like '*serve*'))) {
            Hacer "$($s.Name) (PID $($q.ProcessId))" { Stop-Process -Id $q.ProcessId -Force }
        }
    }
} else {
    Write-Host '  agente.exe no está corriendo.'
}

# ---------- respaldo (opcional) ----------
$fecha = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss'
$resp  = Join-Path $DATOS "respaldo_usuario_$fecha"
$borrables = @('media', 'datos\grabaciones', 'datos\libreta_contactos.md', 'datos\libreta_contactos.json',
               'datos\calibracion.json', 'datos\calibracion_ultima.json', 'datos\usuario.json',
               'datos\envios_navegador.json',
               # sumados en el piloto (2026-11-30): la cuenta vinculada y las capturas (muestran chats)
               'datos\cuenta.json', 'datos\capturas')
if ($Respaldo) {
    Write-Host "`n(--respaldo) Copio lo actual a $resp"
    Hacer 'copia de hotwords.json, estilo.txt y los datos que se van a borrar' {
        New-Item -ItemType Directory -Force $resp | Out-Null
        foreach ($f in @((Join-Path $PROY 'hotwords.json'), (Join-Path $PROY 'estilo.txt'))) {
            if (Test-Path $f) { Copy-Item $f $resp }
        }
        foreach ($b in $borrables) {
            $o = Join-Path $AQUI $b
            if (Test-Path $o) { Copy-Item $o (Join-Path $resp (Split-Path -Leaf $o)) -Recurse }
        }
    }
}

# ---------- 3 y 4. la base ----------
Write-Host "`n2) La base de datos"
$env_ = @{}
foreach ($l in Get-Content (Join-Path $AQUI '.env') -Encoding UTF8) { if ($l -match '^\s*([A-Za-z_]\w*)\s*=(.*)$') { $env_[$Matches[1]] = $Matches[2].Trim() } }
$puerto = if ($env_['PG_PUERTO']) { $env_['PG_PUERTO'] } else { '5433' }
$env:PGPASSWORD = $env_['POSTGRES_PASSWORD']
$env:PGCLIENTENCODING = 'UTF8'
$psql = Join-Path $PGBIN 'psql.exe'
$con  = @('-h', '127.0.0.1', '-p', $puerto, '-U', 'linkgestion', '-d', 'linkgestion', '-X', '-q', '-v', 'ON_ERROR_STOP=1')

# PostgreSQL: si ya corre, se usa y NO se detiene; si no, se arranca un rato y se detiene al final.
$ErrorActionPreference = 'Continue'
$null = & (Join-Path $PGBIN 'pg_ctl.exe') status -D $PGD 2>$null
$yaCorria = ($LASTEXITCODE -eq 0)
$arranque = $false
if (-not $yaCorria) {
    if ($Simular) {
        Write-Host '  (simulado) arrancaría PostgreSQL un momento para vaciar las tablas'
    } else {
        $pg = Start-Process -FilePath (Join-Path $PGBIN 'pg_ctl.exe') -ArgumentList "start -w -t 60 -D `"$PGD`" -l `"$(Join-Path $LOGS 'postgres.log')`"" -WindowStyle Hidden -PassThru
        $null = $pg.Handle; $pg.WaitForExit()
        $arranque = ($pg.ExitCode -eq 0)
    }
}
$sql = @"
DO `$`$ DECLARE t text; BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'whatsmeow%' LOOP
    EXECUTE format('TRUNCATE TABLE %I CASCADE', t);
  END LOOP;
  FOR t IN SELECT unnest(ARRAY['recordatorios','acciones','envios','chats','mensajes','contactos','auditorias','sombra_llm']) LOOP
    IF to_regclass('public.' || t) IS NOT NULL THEN EXECUTE format('TRUNCATE TABLE %I RESTART IDENTITY CASCADE', t); END IF;
  END LOOP;
END `$`$;
"@
if ($Simular -and -not $yaCorria) {
    Write-Host '  (simulado) vaciaría las tablas whatsmeow_* (sesión) y contactos, mensajes, chats, envios, acciones, auditorias, recordatorios'
} else {
    $tablas = (& $psql @con -tAc "SELECT string_agg(tablename, ', ' ORDER BY tablename) FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'whatsmeow%' OR tablename IN ('recordatorios','acciones','envios','chats','mensajes','contactos','auditorias'))") 2>$null
    $cuentas = (& $psql @con -tAc "SELECT 'contactos ' || (SELECT count(*) FROM contactos) || ', mensajes ' || (SELECT count(*) FROM mensajes)") 2>$null
    Hacer "vacío: $("$tablas".Trim())  (hoy: $("$cuentas".Trim()))" {
        & $psql @con -c $sql 2>&1 | ForEach-Object { Write-Host "    $_" }
        if ($LASTEXITCODE -ne 0) { throw "psql devolvió $LASTEXITCODE" }
    }
}
if ($arranque) { & (Join-Path $PGBIN 'pg_ctl.exe') stop -D $PGD -m fast -w 2>$null | Out-Null }
$ErrorActionPreference = 'Stop'

# ---------- 3 y 4. archivos ----------
Write-Host "`n3) Archivos del usuario"
Hacer 'perfil de WhatsApp Web (datos\perfil-navegador)' {
    if (Test-Path (Join-Path $DATOS 'perfil-navegador')) { Remove-Item -Recurse -Force (Join-Path $DATOS 'perfil-navegador') }
}
foreach ($b in $borrables) {
    $o = Join-Path $AQUI $b
    if (Test-Path $o) {
        if ($b -eq 'media') { Hacer 'media\* (audios bajados y grabados)' { Get-ChildItem $o -Force | Remove-Item -Recurse -Force } }
        else { Hacer "$b" { Remove-Item -Recurse -Force $o } }
    }
}
$logsUsuario = @(Get-ChildItem $LOGS -File -ErrorAction SilentlyContinue | Where-Object {
    $_.Name -like 'auditorias*.jsonl' -or ($_.Extension -eq '.log' -and $_.Name -notlike 'postgres*') -or $_.Name -eq 'pids.json' })
foreach ($l in $logsUsuario) { Hacer "logs\$($l.Name)" { Remove-Item -Force $l.FullName } }

# ---------- 5. hotwords y estilo de fábrica ----------
Write-Host "`n4) Hotwords y estilo de fábrica (desde agente\defecto)"
foreach ($n in 'hotwords.json', 'estilo.txt') {
    $src = Join-Path $AQUI "defecto\$n"
    if (Test-Path $src) { Hacer "..\$n <- defecto\$n" { Copy-Item -Force $src (Join-Path $PROY $n) } }
    else { Write-Host "  falta defecto\$($n): no lo restauro" -ForegroundColor Yellow }
}

# ---------- 6. primer inicio ----------
Write-Host "`n5) Primer inicio"
Hacer 'datos\primer_inicio.flag (vincular los 2 QR, calibración completa, libreta y hotwords nuevas)' {
    New-Item -ItemType Directory -Force $DATOS | Out-Null
    Set-Content -Path (Join-Path $DATOS 'primer_inicio.flag') -Value (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') -Encoding UTF8
}

Write-Host "`nListo. No toqué motores, venv, modelos, guiones ni nada fuera de agente\ (salvo hotwords.json y estilo.txt)."
if ($Respaldo -and -not $Simular) { Write-Host "Copia de lo anterior en: $resp" }
