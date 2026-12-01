<#
  tarea.ps1 - la tarea programada "linkgestion - agente" (corre agente.exe al iniciar sesión).
  Con tu usuario, nivel Limited (sin administrador).

  Uso:  tarea.ps1 -Registrar -Exe C:\...\agente\agente.exe
        tarea.ps1 -Borrar
#>
param([switch]$Registrar, [switch]$Borrar, [string]$Exe)

$TAREA = 'linkgestion - agente'

if ($Borrar) {
    if (Get-ScheduledTask -TaskName $TAREA -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TAREA -Confirm:$false
        Write-Output "Tarea '$TAREA' borrada."
    } else {
        Write-Output "No había tarea '$TAREA'."
    }
    return
}

if ($Registrar) {
    if (-not (Test-Path $Exe)) { Write-Output "No encuentro $Exe"; exit 1 }
    $usuario    = "$env:USERDOMAIN\$env:USERNAME"
    $accion     = New-ScheduledTaskAction -Execute $Exe -WorkingDirectory (Split-Path -Parent $Exe)
    $disparador = New-ScheduledTaskTrigger -AtLogOn -User $usuario
    $principal  = New-ScheduledTaskPrincipal -UserId $usuario -LogonType Interactive -RunLevel Limited
    $ajustes    = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask -TaskName $TAREA -Action $accion -Trigger $disparador -Principal $principal `
        -Settings $ajustes -Description 'Asistente de voz de WhatsApp de linkgestion (agente.exe) al iniciar sesión.' `
        -Force | Out-Null
    Write-Output "Tarea '$TAREA' registrada: agente.exe arranca solo cada vez que iniciás sesión."
}
