<p align="center">
  <img src="docs/banner.svg" alt="PrudhviAudioFx Windows Banner" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/latest">
    <img src="https://img.shields.io/badge/Release-v1.3.1%20Signed%20Final-7C3AED?style=for-the-badge" alt="Latest Release v1.3.1 Signed Final" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20(64--bit)-0284C7?style=for-the-badge&logo=windows&logoColor=white" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/AI%20Live-UVR--MDX--NET%20All%20Apps-DB2777?style=for-the-badge" alt="AI Live UVR-MDX-NET" />
  <img src="https://img.shields.io/badge/Signed-Authenticode%20SHA--256%20%2B%20RFC3161-2563EB?style=for-the-badge" alt="Authenticode Signed" />
  <img src="https://img.shields.io/badge/Tests-36%2F36%20Passed-22C55E?style=for-the-badge" alt="36/36 Tests Passed" />
</p>

<p align="center">
  Desktop Windows companion to <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx"><strong>PrudhviAudioFx for Android</strong></a>.<br/>
  Works across <strong>all Windows apps</strong> (Spotify, Chrome, YouTube, Discord, VLC, games) via automatic zero-echo WASAPI virtual routing, real-time <strong>UVR-MDX-NET Live AI stem separation</strong> (Only Music / Only Instruments / Only Voice), a <strong>2048-pt Hann STFT</strong> native C fallback, full <strong>Minimize / Maximize / Resize / Tray / Close</strong> window controls, built-in <strong>Anti-Crash Watchdog</strong>, <strong>Studio Player</strong>, atomic <strong>Export WAV</strong>, and <strong>14 Sound Modes</strong>.
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/download/v1.3.1/PrudhviAudioFx-Windows-v1.3.1.exe"><strong>⬇ Download PrudhviAudioFx-Windows-v1.3.1.exe (Signed, 92.44 MB)</strong></a>
  &nbsp;•&nbsp;
  <a href="#code-signing--verification">Verify Signature</a>
  &nbsp;•&nbsp;
  <a href="#window--tray-controls">Window Controls</a>
  &nbsp;•&nbsp;
  <a href="#live-ai-stem-separation-all-apps">Live AI Stems</a>
  &nbsp;•&nbsp;
  <a href="#anti-crash--long-term-reliability">Anti-Crash</a>
  &nbsp;•&nbsp;
  <a href="#building--signing-from-source">Build</a>
</p>

---

## Screenshots

<p align="center">
  <table>
    <tr>
      <th align="center">Modes &amp; Audio Focus</th>
      <th align="center">Mixer, Reverb &amp; AI Stems</th>
    </tr>
    <tr>
      <td align="center"><img src="docs/screenshots/01-modes.png" alt="Modes Tab" width="460" /></td>
      <td align="center"><img src="docs/screenshots/02-mixer.png" alt="Mixer Tab" width="460" /></td>
    </tr>
    <tr>
      <th align="center">Spatial 3D / 8D</th>
      <th align="center">System &amp; All-Apps Routing</th>
    </tr>
    <tr>
      <td align="center"><img src="docs/screenshots/03-spatial.png" alt="Spatial Tab" width="460" /></td>
      <td align="center"><img src="docs/screenshots/04-system.png" alt="System Tab" width="460" /></td>
    </tr>
  </table>
</p>

---

## Code Signing & Verification

Both `PrudhviAudioFx-Windows-v1.3.1.exe` and the bundled `native/prudhvi_dsp.dll` are **Authenticode-signed** using a 3072-bit RSA **SHA-256** code-signing certificate with a live **DigiCert RFC 3161 timestamp**.

| Field | Value |
| --- | --- |
| **EXE Size** | `96,931,472 bytes` (`92.44 MB`) |
| **EXE SHA-256** | `7B38A78AEAED90D5E2F90A35276D70B8D61E9B3532FECFA18AAAB8EE89F4E4AB` |
| **Signer Subject** | `CN=Prudhviraj (PrudhviAudioFx Self-Signed), O=Prudhviraj, C=IN` |
| **Cert Thumbprint** | `7B7C9D92BF0B527CADCED367E9DC9B202E364E0F` |
| **Valid Until** | `2029-12-26` |
| **Timestamper** | `DigiCert SHA256 RSA4096 Timestamp Responder 2026 1` |
| **Public Certificate** | [`docs/PrudhviAudioFx-CodeSigning.cer`](docs/PrudhviAudioFx-CodeSigning.cer) *(public key only — private key never committed)* |

> **Honest note on Windows SmartScreen:** This release is signed with a **self-signed** Authenticode certificate, which guarantees cryptographic publisher identity and tamper detection (any modified byte triggers `HashMismatch`). It does **not** automatically bypass Windows SmartScreen on brand-new PCs — global SmartScreen trust requires a paid OV/EV Certificate Authority cert or **Azure Trusted Signing**. See [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md) for verification steps and optional local trust import.

---

## Window & Tray Controls

Full window lifecycle controls designed for multi-month daily desktop use:

- **In-App Header Controls:** Quick **`—` Minimize**, **`□ / ❐` Maximize / Restore**, **`⤢` Resize & Options menu**, and **`✕` Close** buttons right inside the app header, alongside the native Windows title bar for rock-solid border dragging, Aero Snap, and `Alt+Tab`.
- **Resizable Down to `800×560`:** Fits cleanly on half-screen Windows Snap layouts and `1280×720` laptops without clipping controls.
- **Persistent Size & State:** Saves and restores your chosen width, height, and maximized state safely clamped to the active monitor's `availableGeometry()`.
- **System & Themes → Window & Tray Controls Card:** One-click **Compact (`840×580`)**, **Standard (`1100×760`)**, **Wide (`1360×840`)**, **Maximize / Restore**, **Always on Top**, **Close Minimizes to Tray**, **Minimize**, **Hide to Tray**, and **Close & Exit**.
- **Enhanced System Tray Menu:** **Open / Restore**, **Minimize to Taskbar**, **Maximize / Restore**, **Toggle FX Bypass**, and **Quit (Stop Audio & Exit)**.
- **Zero-Idle Visualizer:** Automatically pauses the 45 ms animation timer while minimized or hidden to tray and resumes cleanly when restored.

---

## Live AI Stem Separation (All Apps)

PrudhviAudioFx v1.3.1 combines **two engines** so **Only Music / Only Instruments / Only Voice** works cleanly everywhere:

1. **`LiveAiSeparator` (Real Neural AI on ALL Live Apps)** — `prudhvi_audiofx/live_ai.py`
   - Runs **`UVR-MDX-NET-Inst_HQ_3.onnx`** via bundled `onnxruntime` CPU directly on live WASAPI loopback audio from **Spotify, YouTube, Chrome, VLC, Discord, games, and every other Windows app**.
   - **0.74s (12.5%) sliding overlap-add crossfade** removes MDX chunk-edge artifacts and vocal bleed across chunk boundaries (`seam jump 0.0085`).
   - **Zero-drift streaming resampler** (4-channel locked `[inst, voc]` queue) guarantees **0-sample drift** across hours of continuous 48 ↔ 44.1 kHz playback.
   - **Pre-buffered cushion (~11s studio buffer, +2.5s steady-state margin)** prevents underruns/time-jumps, and **2.0s silence auto-flush** clears stale buffers when you pause or switch tracks.
   - Enabled by default (`AI Live: ON`). Caches both `instrumental` and `vocal` stems so switching between **Only Music / Only Instruments / Only Voice** takes **0 ms** with zero clicks.
   - Full FX chain (EQ, Bass Boost, 3D Surround, 8D Orbit, Reverb, Loudness, Master Volume) runs cleanly *after* AI separation with zero double-filtering.
   - **Auto-downloaded on first run** (`63.67 MiB` / `66.8 MB`, SHA-256 verified) to `%APPDATA%\PrudhviAudioFx\models\UVR-MDX-NET-Inst_HQ_3.onnx` (not bloated into the EXE or git repo).
2. **Instant Low-Latency 2048-pt Hann STFT Fallback** — `native/prudhvi_dsp.c`
   - 75%-overlap spectral panning mask in pure C (`-36.5 dB` to `-41.9 dB` dry separation).
   - Runs automatically during the ~11s initial AI studio buffer warmup, when `AI Live: OFF` is toggled for low-latency gaming/movies (~45 ms), or as a seamless fallback if ONNX ever encounters an error.
3. **Studio Player Offline AI (`✨ AI Separate`)** — `prudhvi_audiofx/ai_separator.py`
   - One-click neural separation on any loaded MP3 / WAV / FLAC / M4A / OGG track with live progress bar, instant stem switching, and AI-stem **Export WAV**.

---

## Anti-Crash & Long-Term Reliability

Built specifically to run cleanly for **months** without leaks, crashes, or stuck Windows audio:

### What Was Fixed in v1.3.1 (Long-Term Stability Audit)

- **Thread-Safe Crash Log Tail Rotation (`app_entry.py`):** Added `_crash_log_lock` and bounded tail rotation (keeps the last `128 KB` instead of wiping the file) so multi-month logs remain bounded and race-free.
- **Persistent Audio-Restore Journal (`windows_routing.py`):** `restore_default_output()` retains `restore_audio.json` if restoration fails and the default endpoint is still stuck on the virtual cable, so the next launch automatically retries restoring real speakers/headphones.
- **Live AI Resampler Locking & Shape Guards (`live_ai.py`):** Moved resampler `configure()`/`process()` calls inside `self._lock` to eliminate concurrent races with `reset()`/`on_input_silence()`/`shutdown()`, validated `inst_2xN.shape` before indexing, and flushed stale buffers on 3-strike worker cooldown.
- **Deadlock-Free Signal Emission, Buffer Alignment & Backoff (`audio_engine.py`):** Aligned captured byte counts to `itemsize` before `np.frombuffer`, added `MemoryError` guards in decode/stem paths, moved Qt `playing_changed` / `capture_changed` emissions outside `self._lifecycle_lock` to prevent `DirectConnection` deadlocks, and upgraded capture reconnects to 4 progressive backoff retries (`0.8s, 1.5s, 2.5s, 3.5s`).
- **Native C Audit Clean (`native/prudhvi_dsp.c` & `native/prudhvi_route.c`):** Line-by-line review confirmed zero C memory leaks, proper `calloc` rollback, balanced COM `Release()` / `CoTaskMemFree` / `PropVariantClear` / `CoUninitialize`, and full NaN/denormal flushing.

### Built-In Anti-Crash Protections

- **Native Crash Capture (`faulthandler`):** Writes native C / DLL / ONNX / WASAPI fault tracebacks to bounded `%APPDATA%\PrudhviAudioFx\crash.log` (`256 KB` cap), even in PyInstaller `console=False` mode.
- **Exception, Thread & Qt Guards:** Captures unhandled Python main/thread exceptions (`sys.excepthook`, `threading.excepthook`) and Qt messages (`qInstallMessageHandler`), displays a safe recovery dialog, and logs cleanly.
- **Crash-Loop Safe Mode (`crash_state.json`):** Detects rapid crashes within `15s` of launch and automatically resets startup to safe defaults (**Studio Player / Full Mix / AI Live OFF**) so the app never gets stuck in a crash loop.
- **Triple-Safety Audio Restore:** `atexit` hook + exception hooks + startup recovery journal (`restore_audio.json`) guarantee your real headphones/speakers are automatically restored even after a crash or power cut.
- **Fixed Bounded Memory & Silence Skip:** Fixed-capacity NumPy ring buffers (`~21s` cap) prevent RAM growth; silent/paused audio automatically skips ONNX inference and auto-flushes stale audio after `2.0s`.
- **3-Strike AI Cooldown:** If ONNX hits 3 consecutive errors, it cools down safely for `15s` and falls back seamlessly to live 2048-pt STFT.
- **Hardware & Format Resilience:** Output stream auto-fallback (`48000 Hz` → native rate, `float32 → int16`, `native → 2ch → 1ch`), hot-plug `PyAudio()` refresh, negative `get_read_available()` error counting, and re-entrant `restart_capture()` guard.
- **Disk-Space Pre-Checks:** Verifies available disk space (`120 MB` before optional AI model download; estimated WAV size + `4 MB` before export) so low-disk systems fail gracefully instead of writing truncated files.

---

## How All-Apps Audio FX Works

1. Click **`⚡ Live Capture`** (or open **System** to inspect detected devices).
2. **If a virtual audio device is installed** (e.g., **VB-Cable**, **VoiceMeeter**, **Steam Streaming Speakers**):
   - Auto-selects the best `(virtual loopback → real headphones/speakers)` pair and routes Windows default playback cleanly with zero echo.
   - Leave **`AI Live: ON`** and select **Only Music**, **Only Instruments**, or **Only Voice** for real neural AI across every app!
3. **If no virtual audio device is installed yet:**
   - The **System** tab shows **`● VIRTUAL CABLE NEEDED`** with a 1-click **Get Free VB-Cable** button (`https://vb-audio.com/Cable/`).

---

## Features & 14 Sound Modes

- **Native C Real-Time DSP (`prudhvi_dsp.dll`, `-O3 -Wall -Wextra -Werror`)** — 3-band Biquad EQ, Loudness Enhancer + soft limiter, 4-comb damped stereo Reverb (`Room`, `Hall`, `Cathedral`, `Plate`), Pitch/Speed (`0.65x – 1.35x`), 3D Width, 8D Orbit, and 2048-pt STFT spectral Audio Focus.
- **Built-in Studio Player (Zero Echo)** — Drag & drop **MP3, WAV, FLAC, M4A, AAC, OGG, WMA, OPUS**, instant **♪ Demo** chord loop, **`✨ AI Separate`**, and atomic **Export WAV**.
- **Obsidian Studio UI (4 Tabs)** — **Modes**, **Mixer & Reverb**, **Spatial 3D / 8D**, **System & Themes** (5 accent themes, Sleep Timer, system tray, `Space` / `Ctrl+O` / `Ctrl+E` shortcuts).
- **100% Local & Zero Telemetry** — Settings, logs, and cached AI model stay in `%APPDATA%\PrudhviAudioFx\`.

## Verification

- **Native C Compilation (`prudhvi_dsp.c` + `prudhvi_route.c`):** `gcc -O3 -shared -Wall -Wextra -Werror` — **0 warnings, 0 errors**.
- **Unit, DSP, Live AI, Window Controls & Anti-Crash Suite:** `python -m unittest discover -s tests -v` — **`36 / 36` passed** (incl. concurrent Live AI reset/shape safety, stuck-virtual-sink journal retention, and crash log tail rotation).
- **Real 48 kHz Multi-Chunk Live AI Streaming (`UVR-MDX-NET-Inst_HQ_3.onnx`):** `0` underruns, **`0`-sample drift**, `inst_corr = 0.9998`, `voc_bleed = 0.0005` (`-65.8 dB`), overlap `seam jump = 0.0085` (smoother than input `0.0093`), `RTF = 0.681`.
- **Frozen-EXE `--self-test-ai` (real bundled `onnxruntime`):** `ok: true`, `infer_sec = 3.772s` (`RTF = 0.637`), `inst_corr = 0.99992`, `voc_corr = 0.99973`, `cross_bleed = 0.00167`.
- **2048-pt STFT Live Fallback:** `Only Voice` (`side -36.5 dB`, `sub -38.3 dB`), `Only Instruments` (`center -41.9 dB`), `Only Music` (`center -26.9 dB`).
- **Signed Standalone EXE Smoke Test (v1.3.1):** Verified `VERSIONINFO 1.3.1.0`, Authenticode SHA-256 + DigiCert RFC 3161 timestamp, live launch (`RESPONDING=True`, `MARKER_ACTIVE=True`), graceful `CloseMainWindow()`, `REMAINING_PROCS=0`, `MARKER_AFTER=False`, `JOURNAL_AFTER=False`, and `0` bytes written to `crash.log`.

## Building & Signing from Source

```powershell
# Prerequisites: Python 3.11+, gcc (MSYS2 UCRT64), PySide6, NumPy, Pillow, PyAudioWPatch, onnxruntime, PyInstaller
pip install -r requirements.txt

# Build + self-sign (exports public .cer only)
.\build_windows.ps1

# Or build + sign with a paid CA PFX certificate
.\build_windows.ps1 -PfxPath C:\path\to\codesign.pfx
```

Outputs signed `dist\PrudhviAudioFx-Windows-v1.3.1.exe`.

---

<p align="center">
  Also check out <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx">PrudhviAudioFx for Android</a> • Built by <a href="https://github.com/rockstar-prudhviraj">rockstar-prudhviraj</a>
</p>
