<#
  decir.ps1 - la voz de Windows (System.Speech), preferentemente "Microsoft Sabina Desktop" (es-MX).

  Modo servidor (lo usa comun\voz.py): queda abierto y por cada línea que le llega por la entrada
  estándar, con el formato  <archivo de texto UTF-8>|<wav de salida o vacío>, dice ese texto (o lo
  graba al .wav) y contesta "LISTO". El texto va en un archivo UTF-8 para que las tildes y la ñ
  lleguen bien (la consola de PowerShell 5.1 no es UTF-8).

  Uso suelto:  powershell -File decir.ps1 -Texto "Hola Cacho"
#>
param([switch]$Servidor, [string]$Texto, [string]$Archivo, [string]$Salida)

Add-Type -AssemblyName System.Speech
$voz = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voces = @($voz.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo })
$elegida = $voces | Where-Object { $_.Name -like '*Sabina*' } | Select-Object -First 1
if (-not $elegida) { $elegida = $voces | Where-Object { $_.Culture.Name -like 'es-*' } | Select-Object -First 1 }
if ($elegida) { $voz.SelectVoice($elegida.Name) }
if ($env:VOZ_VELOCIDAD) { $voz.Rate = [int]$env:VOZ_VELOCIDAD }

function Hablar([string]$t, [string]$wav) {
    if ($wav) { $voz.SetOutputToWaveFile($wav) } else { $voz.SetOutputToDefaultAudioDevice() }
    try { $voz.Speak($t) } finally { $voz.SetOutputToDefaultAudioDevice() }   # suelta el .wav
}

if ($Servidor) {
    [Console]::Out.WriteLine("VOZ " + $(if ($elegida) { $elegida.Name } else { '(predeterminada)' }))
    [Console]::Out.Flush()
    while ($true) {
        $linea = [Console]::In.ReadLine()
        if ($null -eq $linea -or $linea -eq 'SALIR') { break }
        $partes = $linea.Split('|')
        try {
            $t = [IO.File]::ReadAllText($partes[0], [Text.Encoding]::UTF8)
            $wav = if ($partes.Count -gt 1) { $partes[1] } else { '' }
            Hablar $t $wav
            [Console]::Out.WriteLine('LISTO')
        } catch {
            [Console]::Out.WriteLine('ERROR ' + $_.Exception.Message)
        }
        [Console]::Out.Flush()
    }
    return
}

if ($Archivo) { $Texto = [IO.File]::ReadAllText($Archivo, [Text.Encoding]::UTF8) }
if ($Texto) { Hablar $Texto $Salida }
