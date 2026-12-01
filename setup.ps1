<#
Configuración de la PC de transcripción (linkgestion).

Hace:
  - Pone el modo de energía de Windows en "Mejor rendimiento".
  - Baja el volumen de entrada del micrófono (por defecto a 80%).
    Por qué: las grabaciones saturaban (la señal llegaba a ±1.0 cada 1-2 segundos) y justo ahí
    Whisper confundía palabras: "Recordale" salía "Respondele" en todos los modelos, incluso
    large-v3. Los videos de prueba, que no saturan, casi no tienen errores.

Uso:
  .\setup.ps1                        -> aplica todo ahora
  .\setup.ps1 -VolumenMicrofono 70   -> otro volumen de entrada (0-100)
  .\setup.ps1 -Instalar              -> además crea la tarea programada "linkgestion - setup", que
                                        corre este script cada vez que se prende la compu (al
                                        iniciar sesión), y lo corre ya mismo
  .\setup.ps1 -Desinstalar           -> borra la tarea y vuelve al modo "Equilibrado"

Cada vez que corre deja una línea en setup_log.txt (al lado de este script), para poder ver que
la tarea se ejecutó.

No necesita administrador.
#>
# 80%: con 98% saturaba (picos en 1.0 cada 1-2 s); con 75% no saturó nunca pero la voz quedó en
# -28 dBFS con picos de 0.43. 80% deja margen para voces más fuertes sin quedar tan bajo.
param([switch]$Instalar, [switch]$Desinstalar, [ValidateRange(0, 100)][int]$VolumenMicrofono = 80)

$MEJOR_RENDIMIENTO = 'ded574b5-45a0-4f42-8737-46345c09c238'
$EQUILIBRADO       = '00000000-0000-0000-0000-000000000000'
$TAREA             = 'linkgestion - setup'
$TAREA_VIEJA       = 'linkgestion - Modo mejor rendimiento'
$LOG               = Join-Path $PSScriptRoot 'setup_log.txt'
$resumen           = @()

if ($Desinstalar) {
    foreach ($t in $TAREA, $TAREA_VIEJA) { Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue }
    powercfg /overlaysetactive $EQUILIBRADO
    Write-Output "Tarea borrada y modo vuelto a Equilibrado."
    return
}

if ($Instalar) {
    # La tarea corre ESTE script (sin -Instalar) cada vez que se inicia sesión en Windows.
    # "Al iniciar sesión" y no "al encender": el volumen del micrófono es de la sesión del usuario,
    # y una tarea "al encender" corre como SYSTEM, antes de que haya sesión. Sin contraseña o con
    # inicio de sesión automático, en la práctica es lo mismo: se prende la compu y corre.
    # -WindowStyle Hidden: no muestra la ventana (puede verse un parpadeo de un instante).
    $argumentos = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -VolumenMicrofono $VolumenMicrofono"
    $accion    = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $argumentos
    $alIniciar = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $config    = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    Unregister-ScheduledTask -TaskName $TAREA_VIEJA -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskName $TAREA -Action $accion -Trigger $alIniciar -Settings $config -Force | Out-Null
    Write-Output "Tarea '$TAREA' instalada: corre setup.ps1 cada vez que se inicia sesión."
}

# --- Modo de energía: Mejor rendimiento ---
powercfg /overlaysetactive $MEJOR_RENDIMIENTO
if ($LASTEXITCODE -ne 0) { Write-Error "powercfg falló ($LASTEXITCODE)"; exit 1 }

$v = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes').ActiveOverlayAcPowerScheme
$modo = if ($v -eq $MEJOR_RENDIMIENTO) { "Mejor rendimiento" } else { $v }
Write-Output "Modo activo (enchufado): $modo"
$resumen += "energía: $modo"

# --- Volumen de entrada del micrófono ---
# Es el mismo control que Configuración > Sistema > Sonido > (micrófono) > Volumen de entrada.
# Se usa la API de audio de Windows (Core Audio) directamente, sin instalar nada: un poco de C#
# que PowerShell compila al vuelo con Add-Type.
if (-not ('LinkgestionAudio.Microfono' -as [type])) {
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace LinkgestionAudio {
    [Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioEndpointVolume {
        int RegisterControlChangeNotify(IntPtr p);
        int UnregisterControlChangeNotify(IntPtr p);
        int GetChannelCount(out uint n);
        int SetMasterVolumeLevel(float db, ref Guid ctx);
        int SetMasterVolumeLevelScalar(float nivel, ref Guid ctx);
        int GetMasterVolumeLevel(out float db);
        int GetMasterVolumeLevelScalar(out float nivel);
    }
    [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice {
        int Activate(ref Guid iid, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o);
    }
    [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator {
        int EnumAudioEndpoints(int flujo, int estado, out IntPtr lista);
        int GetDefaultAudioEndpoint(int flujo, int rol, out IMMDevice dispositivo);
    }
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }

    public static class Microfono {
        static IAudioEndpointVolume Volumen() {
            var enumerador = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
            IMMDevice mic;
            Marshal.ThrowExceptionForHR(enumerador.GetDefaultAudioEndpoint(1, 0, out mic)); // 1 = captura (micrófono)
            var iid = typeof(IAudioEndpointVolume).GUID;
            object o;
            Marshal.ThrowExceptionForHR(mic.Activate(ref iid, 23, IntPtr.Zero, out o));     // 23 = CLSCTX_ALL
            return (IAudioEndpointVolume)o;
        }
        public static float Obtener() { float n; Marshal.ThrowExceptionForHR(Volumen().GetMasterVolumeLevelScalar(out n)); return n; }
        public static void Poner(float nivel) { var g = Guid.Empty; Marshal.ThrowExceptionForHR(Volumen().SetMasterVolumeLevelScalar(nivel, ref g)); }
    }
}
'@
}
try {
    $antes = [math]::Round([LinkgestionAudio.Microfono]::Obtener() * 100)
    [LinkgestionAudio.Microfono]::Poner($VolumenMicrofono / 100)
    $despues = [math]::Round([LinkgestionAudio.Microfono]::Obtener() * 100)
    Write-Output "Volumen de entrada del micrófono: $antes% -> $despues%"
    $resumen += "micrófono: $antes% -> $despues%"
} catch {
    Write-Warning "No se pudo ajustar el micrófono (¿no hay micrófono conectado?): $($_.Exception.Message)"
    $resumen += "micrófono: ERROR $($_.Exception.Message)"
}

# --- Registro: una línea por ejecución ---
"$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $($resumen -join ' | ')" | Out-File -FilePath $LOG -Append -Encoding utf8
