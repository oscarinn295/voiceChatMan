<#
  compilar.ps1 - compila con el Go portable (motores\go) los 4 ejecutables del agente desde
  lanzador\ y el servicio whatsapp\whatsapp.exe. Sin internet (usa lo que ya bajó instalar.ps1).

  Uso:  powershell -ExecutionPolicy Bypass -File .\compilar.ps1
#>
$ErrorActionPreference = 'Stop'
$AQUI = $PSScriptRoot
$M = Join-Path $AQUI 'motores'
$env:GOROOT = Join-Path $M 'go'; $env:GOPATH = Join-Path $M 'gopath'; $env:GOMODCACHE = Join-Path $M 'gopath\pkg\mod'
$env:GOCACHE = Join-Path $M 'gocache'; $env:GOENV = Join-Path $M 'go.env'; $env:GOTOOLCHAIN = 'local'
$env:GOTELEMETRY = 'off'; $env:GOFLAGS = '-modcacherw'; $env:CGO_ENABLED = '0'; $env:GOPROXY = 'off'
$go = Join-Path $M 'go\bin\go.exe'

function Compilar([string]$carpeta, [string]$salida, [string]$ldflags) {
    Push-Location (Join-Path $AQUI $carpeta)
    try {
        $ErrorActionPreference = 'Continue'     # go escribe avisos por stderr: decide el código de salida
        & $go build -trimpath -ldflags $ldflags -o $salida . 2>&1 | ForEach-Object { Write-Host "  $_" }
        if ($LASTEXITCODE -ne 0) { throw "falló la compilación de $salida" }
        Write-Host "OK  $salida"
    } finally { Pop-Location; $ErrorActionPreference = 'Stop' }
}

# Manifiesto "asInvoker" (sin esto, Windows pide administrador para instalar.exe y desinstalar.exe)
Push-Location (Join-Path $AQUI 'lanzador')
try {
    $ErrorActionPreference = 'Continue'
    & $go run .\manifiesto 2>&1 | ForEach-Object { Write-Host "  $_" }
    if ($LASTEXITCODE -ne 0) { throw 'no pude generar el manifiesto' }
} finally { Pop-Location; $ErrorActionPreference = 'Stop' }

foreach ($modo in 'instalar', 'calibrar', 'agente', 'desinstalar', 'borrar_datos') {
    Compilar 'lanzador' (Join-Path $AQUI "$modo.exe") "-s -w -X main.modo=$modo"
}
# whatsapp.exe: si está corriendo no se puede pisar; queda como whatsapp.nuevo.exe y agente.exe lo
# cambia por el viejo la próxima vez que arranque (con whatsapp.exe detenido).
$wa = Join-Path $AQUI 'whatsapp\whatsapp.exe'
$nuevo = Join-Path $AQUI 'whatsapp\whatsapp.nuevo.exe'
Compilar 'whatsapp' $nuevo '-s -w'
try { Move-Item -Force $nuevo $wa; Write-Host "OK  $wa" }
catch { Write-Host "whatsapp.exe está corriendo: quedó whatsapp.nuevo.exe (agente.exe lo instala al arrancar)" -ForegroundColor Yellow }
