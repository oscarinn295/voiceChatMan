# Transcription machine: specs and faster-whisper setup

Last updated: 2026-11-29. This PC is dedicated to transcribing audio with faster-whisper on CPU only.

Main entry point: `python transcribir1.py` (press SPACE, talk, it transcribes; see section 4).

Related docs in this folder:
- `use-faster-whisper.md`: how the library works, how we use it, and the full **benchmark results**.
- `mejoras.md`: pending tasks and what's already done.

## 1. Hardware and OS

| Item | Value |
|---|---|
| Model | Lenovo 21CES2F300 (laptop) |
| CPU | Intel Core i7-1255U (12th gen, Alder Lake U, ~15 W class) |
| Cores / threads | 10 cores = **2 P-cores (with Hyper-Threading) + 8 E-cores**, 12 logical threads |
| Base clock (reported) | 1.7 GHz (turbo much higher, limited by power/thermals) |
| Cache | L2 6.5 MB, L3 12 MB |
| Instruction sets relevant to CTranslate2 | AVX2 / FMA / AVX-VNNI (no AVX-512 on this chip) |
| RAM | 16 GB LPDDR5 (8 x 2 GB Samsung, rated 6400, running at 5200 MT/s) |
| GPU | Intel Iris Xe (integrated) - **not usable** by faster-whisper (CUDA/NVIDIA only) |
| Disk | Samsung NVMe SSD 512 GB |
| OS | Windows 11 Pro 10.0.26200 |

### What this means for performance
- It is a **low-power laptop CPU**. Sustained speed depends mostly on power and cooling.
- **RAM is not the bottleneck, the CPU is.** large-v3-turbo in int8 uses ~1.1 GB. A bigger model
  would not be "more powerful" here, just slower: in our tests large-v3 was slower *and* less
  accurate than turbo.
- More threads help up to 10 (measured, see section 4).

## 2. Software installed on this machine

| What | Version / location | How |
|---|---|---|
| ffmpeg | `C:\Users\cacho\AppData\Local\Programs\ffmpeg\bin` (user PATH) | Static BtbN build, manual install |
| winget | 1.29.380 | App Installer from `microsoft/winget-cli` GitHub releases, per user |
| Python | 3.13.17 | `winget install Python.Python.3.13` (user scope) |
| yt-dlp | 2026.11.23 | `winget install yt-dlp.yt-dlp` (user scope); used to download test clips from YouTube |
| Project venv | `linkgestion\venv\` (Python 3.13) | see below |

Packages in the venv: faster-whisper 1.2.1, ctranslate2 4.9.1, onnxruntime 1.32.0, av 19,
numpy, scipy, sounddevice, psutil. CTranslate2 CPU compute types: float32, int16, int8, int8_float32.

### Why Python 3.13 and not 3.15
The original venv used Python 3.15. `onnxruntime` (needed by the VAD, `vad_filter=True`) has no
package for 3.15, so pip failed with `ResolutionImpossible`. We installed 3.13, rebuilt the venv and
deleted the old one. To rebuild it again:

```powershell
cd C:\Users\cacho\Desktop\linkgestion
Remove-Item -Recurse -Force venv
py -3.13 -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install faster-whisper sounddevice numpy scipy psutil
```

### Known issue: av 19
With av 19, faster-whisper's `decode_audio()` and `transcribe("path")` fail with
`TypeError: open() got an unexpected keyword argument 'metadata_errors'`.
We always load the .wav ourselves (`cargar_wav()` in `procesamiento.py`) and pass the array.

## 3. System setup

| Setting | Status | How |
|---|---|---|
| Power mode "Best performance" (on AC) | **Done** | `setup.ps1` (`powercfg /overlaysetactive ded574b5-...`) |
| Sleep / hibernate while plugged in | **Disabled** | `powercfg /change standby-timeout-ac 0` and `hibernate-timeout-ac 0` |
| Re-apply power mode + mic volume automatically | **Done** | Scheduled task "linkgestion - setup" runs `setup.ps1` at every logon; each run appends a line to `setup_log.txt` |
| Microphone input volume | **80%** | Set by `setup.ps1` (Core Audio API, no extra software). 98% saturated; 75% never saturated but voice was low. The mic is a 6-channel "Intel Smart Sound" array (only the Windows mix is used today) |
| Stop Windows from throttling the low-priority process (EcoQoS) | Pending, needs admin | `powercfg /powerthrottling disable /path "<venv>\Scripts\python.exe"`. Measured: normal vs low priority take the same time today, so it's not urgent |
| Always run on AC power | Recommended | On battery the CPU is capped hard |

`setup.ps1` usage (no admin needed):
```powershell
.\setup.ps1              # applies "Best performance" now
.\setup.ps1 -Instalar    # also creates the scheduled task
.\setup.ps1 -Desinstalar # removes the task and goes back to "Balanced"
```

### Previous assistant / Ollama on this PC (paused)
The previous voice assistant (v2.0.3) and Ollama were installed here and started with Windows.
Their processes were **stopped** on 2026-11-29, but they are **still installed** and will start again
at the next login (Startup shortcut). Backup to the VPS and uninstall are pending (see `mejoras.md`).

## 4. Chosen faster-whisper configuration

Measured with `bench.py` (full tables in section 7 of `use-faster-whisper.md`).
Criterion: up to 30 s of processing is fine; **fidelity comes first**.

```python
WhisperModel("large-v3-turbo", device="cpu", compute_type="int8", cpu_threads=10)
model.transcribe(audio, language="es", beam_size=1, vad_filter=True,
                 hotwords=...,        # from hotwords.json: names, groups, places, trade words (never verbs)
                 initial_prompt=...)  # estilo.txt (voseo example) + text of the previous 2 windows
# then correcciones.json is applied to the text (transcribir1.py; transcribir2.py turns it off)
# process at BELOW_NORMAL priority
```

| Decision | Measured result |
|---|---|
| `large-v3-turbo` | Most accurate of small / medium / turbo / large-v3, and faster than large-v3 |
| `int8` | Fast enough and accurate; user decided to keep it (float32 would be ~2-3x slower for little or no gain) |
| `cpu_threads=10` | 4 → 18.4 s, 8 → 12.8 s, **10 → 11.0 s**, 12 → 11.1 s |
| `beam_size=1` | beam 5 / 10 / patience / best_of gave the exact same text, only slower |
| `vad_filter=True` | Without VAD, turbo hallucinated "1 1 1 1..." in the trailing silence and took twice as long |
| Low priority | Same time as normal priority, and the PC stays responsive |
| `hotwords` from `hotwords.json` | Fixed every proper name: WER 11.1% → **0%**, no extra time. Adding "mandale" fixed Rioplatense voseo ("mandarle" → "mandale") |
| `chunk_length` shorter than 30 | **Discarded**: no effect. A 2 s command takes ~11 s with 30, 20, 15 or 10 (faster-whisper pads every window to 30 s) |
| Two models in parallel | **Not needed**: one model transcribes faster than you speak (~12 s per 30 s window), and two would split the CPU threads |

**Results:**
- "Tres tristes tigres…" (29.1 s, no hotwords): ~12 s of processing, WER 2.3% (1 wrong word out of 43).
- Current `prueba3.wav`, voice commands with names (26.0 s): ~12 s, WER 11.1% without hotwords
  ("Paula", "Pau", "Frigo Chaco") → **0% with hotwords**.
- `prueba4.wav`, long voice commands (39.5 s, 2 windows): WER **3.0%** (66 of 67 words right; the
  only error is "retirarlo tuyo" vs "retirar lo tuyo", which sound identical).

### Response time with `transcribir1.py` (the interactive assistant)
`transcribir1.py` records in ~30 s windows and transcribes each finished window **while you keep
talking** (second thread, same model), passing the text of the previous 2 windows as context.

| Step | Before | Now |
|---|---|---|
| "te escucho" voice | ~2.5 s (cscript live) | pre-recorded .wav, played instantly |
| Silence needed to stop | 5 s | 5 s (2 s was tried and cut people off mid-dictation; the last window starts transcribing early at 2 s of silence instead) |
| First word lost | sometimes | fixed: the mic is opened before "te escucho" plays |
| Waiting after you stop, 39.5 s audio | ~23 s (both windows) | **11.3 s** (only the last window) |
| Short command, from SPACE to text | ~19.5 s | ~15 s |

Floor: the last window always takes ~11 s, whatever its length, because the encoder processes a full
30 s window. Without a smaller model (ruled out), that doesn't go lower.

The vocabulary lives in `hotwords.json` (contacts, groups, places). It is re-read on every
transcription, so it can be edited without restarting anything.

Cost is per 30 s window: a 6 s clip takes almost the same as a 29 s one (~11-12 s).

## 5. Tips for recording test audio
- Leave **~2 s of silence** before speaking: with it, the beginning came out perfect.
- Don't mix in recordings that are just noise: a noisy stretch ruins the whole 30 s window.
- Our recordings peak at ±1.0 (the mic saturates). Speak a bit further away or lower the gain.
- Recording with an existing name overwrites it: the original "Tres tristes tigres" `prueba3.wav`
  was replaced by the voice-commands one. Use a new name for each test.
- **Listen to the recording before trusting its `.txt`.** Twice the "model error" was actually a
  mistake in the hand-written reference ("está" missing in one, "audio" instead of "mensaje" in another).
- The laptop mic measures ~0 background noise (it seems to apply noise suppression), so the
  silence threshold stays at its minimum (0.015). Speech is around 0.1.
