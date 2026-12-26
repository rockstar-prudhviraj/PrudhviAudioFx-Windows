<p align="center">
  <img src="docs/banner.svg" alt="PrudhviAudioFx Windows Banner" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/latest">
    <img src="https://img.shields.io/badge/Release-v1.3%20Signed%20Final-7C3AED?style=for-the-badge" alt="Latest Release v1.3 Signed Final" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20(64--bit)-0284C7?style=for-the-badge&logo=windows&logoColor=white" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/Signed-Authenticode%20SHA--256%20%2B%20RFC3161-2563EB?style=for-the-badge" alt="Authenticode Signed" />
  <img src="https://img.shields.io/badge/DSP-Native%20C%20(-O3%20-Werror)-059669?style=for-the-badge&logo=c&logoColor=white" alt="Native C DSP" />
  <img src="https://img.shields.io/badge/Tests-23%2F23%20Passed-22C55E?style=for-the-badge" alt="23/23 Tests Passed" />
</p>

<p align="center">
  Desktop Windows companion to <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx"><strong>PrudhviAudioFx for Android</strong></a>.<br/>
  Works across <strong>all Windows apps</strong> (Spotify, Chrome, YouTube, Discord, VLC, games) via automatic zero-echo WASAPI virtual routing, plus a built-in <strong>Studio Player</strong>, atomic <strong>Export WAV</strong>, <strong>14 Sound Modes</strong>, and a hardened <strong>Native C real-time DSP engine</strong>.
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/download/v1.3.0/PrudhviAudioFx-Windows-v1.3.exe"><strong>⬇ Download PrudhviAudioFx-Windows-v1.3.exe (Signed)</strong></a>
  &nbsp;•&nbsp;
  <a href="#code-signing--verification">Verify Signature</a>
  &nbsp;•&nbsp;
  <a href="#screenshots">Screenshots</a>
  &nbsp;•&nbsp;
  <a href="#how-all-apps-audio-fx-works">All-Apps Setup</a>
  &nbsp;•&nbsp;
  <a href="#whats-new-in-v13">What's New</a>
  &nbsp;•&nbsp;
  <a href="#building-from-source">Build</a>
</p>

---

## Screenshots

<p align="center">
  <table>
    <tr>
      <th align="center">Modes</th>
      <th align="center">Mixer &amp; Reverb</th>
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

Both `PrudhviAudioFx-Windows-v1.3.exe` and the bundled `native/prudhvi_dsp.dll` are **Authenticode-signed** using a 3072-bit RSA **SHA-256** code-signing certificate with a live **DigiCert RFC 3161 timestamp**.

| Field | Value |
| --- | --- |
| **EXE SHA-256** | `1E5376864E2A2F74996F67AC1BBA7F57677D8B11D98701B38F594370F36E50BB` |
| **Signer Subject** | `CN=Prudhviraj (PrudhviAudioFx Self-Signed), O=Prudhviraj, C=IN` |
| **Cert Thumbprint** | `7B7C9D92BF0B527CADCED367E9DC9B202E364E0F` |
| **Timestamper** | `DigiCert SHA256 RSA4096 Timestamp Responder 2026 1` |
| **Public Certificate** | [`docs/PrudhviAudioFx-CodeSigning.cer`](docs/PrudhviAudioFx-CodeSigning.cer) *(public key only — private key never committed)* |

> **Honest note on Windows SmartScreen:** This release is signed with a **self-signed** Authenticode certificate, which guarantees cryptographic publisher identity and tamper detection (any modified byte triggers `HashMismatch`). It does **not** automatically bypass Windows SmartScreen on brand-new PCs — global SmartScreen trust requires a paid OV/EV Certificate Authority cert or **Azure Trusted Signing** with identity verification. See [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md) for verification steps, optional local trust import, and plugging in a paid CA `.pfx` with zero code changes.

---

## What's New in v1.3

- **Authenticode-Signed DLL & EXE (`sign_windows.ps1` + `build_windows.ps1`)**:
  - Signs both `native/prudhvi_dsp.dll` and `dist/PrudhviAudioFx-Windows-v1.3.exe` with SHA-256 and DigiCert/Sectigo RFC 3161 timestamps.
  - Supports `-PfxPath`, `-Thumbprint`, or automatic local self-signed `CodeSigningCert` creation; exports only the public `.cer`.
  - Added `.gitignore` protections for `*.pfx`, `*.p12`, `*.key`, `*.pem`, `restore_audio.json`, and `signing/`.
- **Output Device & Format Resilience (`audio_engine.py`)**:
  - `_open_output_stream()` now tries `48000 Hz` then the device's native sample rate (e.g. `44100 Hz`), with automatic `float32 → int16` and `native → 2ch → 1ch` fallback (fixes mono Bluetooth HFP, `int16`-only, and multichannel-only DACs).
  - `_player_loop()` resamples, upmixes/downmixes, and encodes outside the inner allocation path, and **recreates `pyaudio.PyAudio()`** on write-error reconnect so newly plugged default headphones/speakers are immediately detected.
- **Capture Error Recovery & Thread Safety (`audio_engine.py`)**:
  - `_capture_loop()` now tracks consecutive negative `get_read_available()` error codes / exceptions and triggers automatic reconnect instead of spinning silently forever.
  - Guarded `restart_capture()` in `update_state()` against re-entrancy when called from `_capture_thread`.
- **Retained All v1.2 & v1.1 Features**:
  - Automatic all-apps Core Audio routing (`native/prudhvi_route.c` + `windows_routing.py`) with smart virtual device ranking and triple-safety restore journal (`restore_audio.json`).
  - Non-blocking WASAPI loopback polling (~`80 ms` silent stop), 1–8ch ITU downmix/upmix, native C DSP (`-O3 -Wall -Wextra -Werror`) with denormal flushing & `NaN`-poison recovery, `QLocalServer` single-instance IPC, atomic `fsync` settings, rotating `%APPDATA%\PrudhviAudioFx\app.log`, and embedded `VERSIONINFO` (`1.3.0.0`).

---

## How All-Apps Audio FX Works

1. Click **`⚡ Live Capture`** (or open **System** to inspect detected devices).
2. **If a virtual audio device is installed** (such as **VB-Cable**, **VoiceMeeter**, **Steam Streaming Speakers**, etc.):
   - PrudhviAudioFx automatically selects the best `(virtual loopback → your real headphones/speakers)` pair.
   - With **Auto-Route All Apps: ON**, it switches Windows default playback to the virtual device using native Windows Core Audio (`IPolicyConfig`) so **Spotify, Chrome, YouTube, Discord, VLC, and games** all get real-time FX with **zero double-audio / echo**.
   - When you click **Stop Capture**, close the app, or even after an unexpected crash/power cut, a triple-safety restore journal (`%APPDATA%\PrudhviAudioFx\restore_audio.json`) **automatically restores your real speakers/headphones**.
3. **If no virtual audio device is installed yet:**
   - The **System** tab shows **`● VIRTUAL CABLE NEEDED`** with a 1-click **Get Free VB-Cable** button (`https://vb-audio.com/Cable/`). Install once, click **↻ Refresh Devices**, and click **`⚡ Live Capture`**.
   - *(Tip: apps that keep an existing audio stream open may need a quick pause/resume or restart after switching devices.)*

---

## Features & 14 Sound Modes

- **Native C Real-Time DSP Engine (`prudhvi_dsp.dll`, `-O3 -Werror`)** — 3-band Biquad EQ, Loudness Enhancer + soft limiter, 4-comb damped stereo Reverb (`Room`, `Hall`, `Cathedral`, `Plate`), Pitch/Speed (`0.65x – 1.35x`), 3D Width & 8D Orbit, zero MSYS2 DLL dependencies (links only `KERNEL32`, Windows UCRT, `ole32`).
- **Built-in Studio Player (Zero Echo)** — Drag & drop **MP3, WAV, FLAC, M4A, AAC, OGG, WMA, OPUS**, instant **♪ Demo** chord loop, and atomic **Export WAV** with progress bar.
- **Obsidian Studio UI (4 Tabs)** — **Modes**, **Mixer & Reverb**, **Spatial 3D / 8D**, **System & Themes** (5 accent themes, Sleep Timer, system tray, `Space` / `Ctrl+O` / `Ctrl+E` shortcuts).
- **100% Offline & Zero Telemetry** — Local config and logs only in `%APPDATA%\PrudhviAudioFx\`.

| Category | Modes |
| --- | --- |
| **Vibes** | `Slowed + Reverb` (`0.84x`), `Ultra Slowed` (`0.74x`), `Nightcore` (`1.22x`), `Lo-Fi Chill` (`0.94x`), `Late Night` (`0.98x`) |
| **Spatial** | `Deep Reverb`, `8D Orbit`, `3D Theater` |
| **Genre** | `Bass Boost`, `Club Bass`, `Electronic`, `Acoustic` |
| **Essentials** | `Flat`, `Vocal Clear` |

## Verification

- **Native C Compilation (`prudhvi_dsp.c` + `prudhvi_route.c`):** `gcc -O3 -shared -Wall -Wextra -Werror` — **0 warnings, 0 errors**.
- **Authenticode Signatures:** Both `native/prudhvi_dsp.dll` and `PrudhviAudioFx-Windows-v1.3.exe` signed with SHA-256 + DigiCert RFC 3161 timestamp (`Thumbprint 7B7C9D92BF0B527CADCED367E9DC9B202E364E0F`).
- **Unit, DSP & Routing Suite:** `python -m unittest discover -s tests -v` — **23 / 23 passed** (includes `44.1 kHz / 1ch / int16` output fallback and capture-thread restart guard).
- **Live External-App E2E Test (Windows 11 + Bluetooth):** Switched default from `Headphones (Future 50)` → `Speakers (Steam Streaming Speakers)`, captured separate-process app audio (`peak = 0.4278`), stopped cleanly during silence (`80.4 ms`), auto-restored `Headphones (Future 50)` with zero orphaned journal.
- **Standalone EXE Smoke Test:** Verified `VERSIONINFO 1.3.0.0`, GUI window title `PrudhviAudioFx v1.3 - Windows Edition - Final`, single-instance forwarding (exit `0`), graceful close, and clean `app.log`.

## Building & Signing from Source

```powershell
# Prerequisites: Python 3.11+, gcc (MSYS2 UCRT64), PySide6, NumPy, Pillow, PyAudioWPatch, PyInstaller
pip install -r requirements.txt

# Build + self-sign (exports public .cer only)
.\build_windows.ps1

# Or build + sign with a paid CA PFX certificate
.\build_windows.ps1 -PfxPath C:\path\to\codesign.pfx
```

Outputs signed `dist\PrudhviAudioFx-Windows-v1.3.exe`.

---

<p align="center">
  Also check out <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx">PrudhviAudioFx for Android</a> • Built by <a href="https://github.com/rockstar-prudhviraj">rockstar-prudhviraj</a>
</p>
