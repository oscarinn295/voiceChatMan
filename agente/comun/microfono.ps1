<#
  microfono.ps1 - lee o cambia el volumen de entrada del micrófono predeterminado (0-100).
  Es el mismo control que Configuración > Sistema > Sonido > (micrófono) > Volumen de entrada, y el
  mismo método que ..\..\setup.ps1 (Core Audio, sin instalar nada y sin administrador).
  Este script NO toca el modo de energía ni la tarea "linkgestion - setup".

  Uso:  microfono.ps1              -> escribe "VOLUMEN <actual>"
        microfono.ps1 -Volumen 80  -> escribe "VOLUMEN <antes> <después>"
#>
param([ValidateRange(-1, 100)][int]$Volumen = -1)

if (-not ('LinkgestionAgente.Microfono' -as [type])) {
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace LinkgestionAgente {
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
    $antes = [math]::Round([LinkgestionAgente.Microfono]::Obtener() * 100)
    if ($Volumen -ge 0) {
        [LinkgestionAgente.Microfono]::Poner($Volumen / 100)
        $despues = [math]::Round([LinkgestionAgente.Microfono]::Obtener() * 100)
        Write-Output "VOLUMEN $antes $despues"
    } else {
        Write-Output "VOLUMEN $antes"
    }
} catch {
    Write-Output "ERROR $($_.Exception.Message)"
    exit 1
}
