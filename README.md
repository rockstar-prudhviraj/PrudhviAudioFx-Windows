<p align="center">
  <img src="docs/banner.svg" alt="PrudhviAudioFx Windows Banner" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/latest">
    <img src="https://img.shields.io/badge/Release-v1.2%20Windows%20Final-7C3AED?style=for-the-badge" alt="Latest Release v1.2 Final" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20(64--bit)-0284C7?style=for-the-badge&logo=windows&logoColor=white" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/DSP-Native%20C%20(-O3%20-Werror)-059669?style=for-the-badge&logo=c&logoColor=white" alt="Native C DSP" />
  <img src="https://img.shields.io/badge/All%20Apps-Auto--Route%20WASAPI-16A34A?style=for-the-badge" alt="All Apps Auto-Route" />
  <img src="https://img.shields.io/badge/Tests-21%2F21%20Passed-22C55E?style=for-the-badge" alt="21/21 Tests Passed" />
</p>

<p align="center">
  Desktop Windows companion to <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx"><strong>PrudhviAudioFx for Android</strong></a>.<br/>
  Works across <strong>all Windows apps</strong> (Spotify, Chrome, YouTube, Discord, VLC, games) via automatic zero-echo WASAPI virtual routing, plus a built-in <strong>Studio Player</strong>, atomic <strong>Export WAV</strong>, <strong>14 Sound Modes</strong>, and a hardened <strong>Native C real-time DSP engine</strong>.
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/download/v1.2.0/PrudhviAudioFx-Windows-v1.2.exe"><strong>⬇ Download PrudhviAudioFx-Windows-v1.2.exe</strong></a>
  &nbsp;•&nbsp;
  <a href="#screenshots">Screenshots</a>
  &nbsp;•&nbsp;
  <a href="#how-all-apps-audio-fx-works">All-Apps Setup</a>
  &nbsp;•&nbsp;
  <a href="#v12-all-apps-routing--hardening">What's New</a>
  &nbsp;•&nbsp;
  <a href="#sound-modes">14 Modes</a>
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

## How All-Apps Audio FX Works

1. Click **`⚡ Live Capture`** (or open **System** to inspect detected devices).
2. **If a virtual audio device is installed** (such as **VB-Cable**, **VoiceMeeter**, **Steam Streaming Speakers**, etc.):
   - PrudhviAudioFx automatically selects the best `(virtual loopback → your real headphones/speakers)` pair.
   - With **Auto-Route All Apps: ON**, it switches Windows default playback to the virtual device using native Windows Core Audio (`IPolicyConfig`) so **Spotify, Chrome, YouTube, Discord, VLC, and games** all get real-time FX with **zero double-audio / echo**.
   - When you click **Stop Capture**, close the app, or even after an unexpected crash/power cut, a triple-safety restore journal (`%APPDATA%\PrudhviAudioFx\restore_audio.json`) **automatically restores your real speakers/headphones**.
3. **If no virtual audio device is installed yet:**
   - The **System** tab clearly shows **`● VIRTUAL CABLE NEEDED`** with a 1-click **Get Free VB-Cable** button (`https://vb-audio.com/Cable/`). Install once, click **↻ Refresh Devices**, and click **`⚡ Live Capture`**.
   - *(Tip: older apps that keep an existing audio stream open may need a quick pause/resume or restart after switching devices.)*

---

## v1.2 All-Apps Routing & Hardening

- **Automatic All-Apps System Audio Routing (`native/prudhvi_route.c` + `windows_routing.py`)**:
  - Smartly detects and ranks installed virtual audio devices (`VB-Cable` > `VoiceMeeter` > `Steam Streaming Speakers` > `Voice Changer Virtual Audio Device`), while skipping virtual microphones.
  - Resolves your real physical output **before** switching Windows default playback (zero feedback loop).
  - Triple-safety restore via `stop_capture()`, `shutdown()`, `atexit`, unhandled exception hook, and startup orphan recovery (`restore_audio.json`).
- **Fixed WASAPI Loopback Engine Bugs (`audio_engine.py`)**:
  - **Eliminated 2-second silent stop hang:** Replaced blocking `in_stream.read()` with non-blocking `get_read_available()` polling + backlog trimming (stops in ~`77 ms` during silence, smooth reverb tail decay).
  - **Full multichannel support (1 / 2 / 3 / 4 / 5 / 5.1 / 7.1):** Opens streams at each device's native channel count with proper ITU downmix/upmix instead of clamping to stereo.
  - **Format fallback:** Automatically falls back from `float32` to `int16` for finicky Bluetooth / virtual / USB audio drivers.
  - **Live device hot-reload:** Changing devices or toggling Auto-Route while capturing restarts smoothly on the new selection.
- **Guided System Tab UI (`studio_window.py`)**:
  - Added live **`ALL APPS READY` / `ALL APPS LIVE` / `VIRTUAL CABLE NEEDED`** badge, **Auto-Detect Best**, **Auto-Route All Apps** toggle, **Windows Sound**, **Per-App Routing**, and **Get Free VB-Cable** buttons.
- **Retained All v1.1 Stability Hardening**:
  - Native C DSP (`-O3 -Wall -Wextra -Werror`) with denormal flushing, `NaN`-poison recovery, stale-buffer clearing, and strict clamping.
  - Global `_PORTAUDIO_LOCK`, `RLock` DSP safety, single-instance `QLocalServer` IPC, atomic `fsync` settings, rotating `%APPDATA%\PrudhviAudioFx\app.log`, idle animation throttling, and embedded `VERSIONINFO` (`1.2.0.0`).

---

## Features

- **Native C Real-Time DSP Engine (`prudhvi_dsp.dll`, `-O3 -Werror`)** — 3-band Biquad EQ, Loudness Enhancer + soft limiter, 4-comb damped stereo Reverb (`Room`, `Hall`, `Cathedral`, `Plate`), Pitch/Speed (`0.65x – 1.35x`), 3D Width & 8D Orbit, zero MSYS2 DLL dependencies (links only `KERNEL32`, Windows UCRT, `ole32`).
- **Built-in Studio Player (Zero Echo)** — Drag & drop **MP3, WAV, FLAC, M4A, AAC, OGG, WMA, OPUS**, instant **♪ Demo** chord loop, and atomic **Export WAV** with progress bar.
- **Obsidian Studio UI (4 Tabs)** — **Modes**, **Mixer & Reverb**, **Spatial 3D / 8D**, **System & Themes** (5 accent themes, Sleep Timer, system tray, `Space` / `Ctrl+O` / `Ctrl+E` shortcuts).
- **100% Offline & Zero Telemetry** — Local config and logs only in `%APPDATA%\PrudhviAudioFx\`.

## Sound Modes

All 14 curated modes ported 1:1 from **PrudhviAudioFx for Android**:

| Category | Modes |
| --- | --- |
| **Vibes** | `Slowed + Reverb` (`0.84x`), `Ultra Slowed` (`0.74x`), `Nightcore` (`1.22x`), `Lo-Fi Chill` (`0.94x`), `Late Night` (`0.98x`) |
| **Spatial** | `Deep Reverb`, `8D Orbit`, `3D Theater` |
| **Genre** | `Bass Boost`, `Club Bass`, `Electronic`, `Acoustic` |
| **Essentials** | `Flat`, `Vocal Clear` |

## Verification

- **Native C Compilation (`prudhvi_dsp.c` + `prudhvi_route.c`):** `gcc -O3 -shared -Wall -Wextra -Werror` — **0 warnings, 0 errors** (links only `KERNEL32`, Windows UCRT, `ole32`).
- **Unit, DSP & Routing Suite:** `python -m unittest discover -s tests -v` — **21 / 21 passed** (covers virtual device ranking, all-apps pairing, 1–8ch downmix/upmix, `auto_route_all_apps` persistence, `NaN`-poison recovery, denormals, concurrency, atomic WAV export).
- **Live External-App E2E Test (Windows 11):** Verified auto-route switching to `Speakers (Steam Streaming Speakers)`, separate-process app audio captured & processed through C DSP (`peak = 0.4463`), instant silent stop (`76.7 ms`), and automatic restore back to `Speakers (Realtek(R) Audio)` with journal cleanup.
- **Standalone Executable:** Built & smoke-tested `PrudhviAudioFx-Windows-v1.2.exe` with `VERSIONINFO 1.2.0.0`, single-instance forwarding, and clean `app.log`.

## Building from Source

```powershell
# Prerequisites: Python 3.11+, gcc (MSYS2 UCRT64), PySide6, NumPy, Pillow, PyAudioWPatch, PyInstaller
pip install -r requirements.txt
.\build_windows.ps1
```

Outputs `dist\PrudhviAudioFx-Windows-v1.2.exe`.

---

<p align="center">
  Also check out <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx">PrudhviAudioFx for Android</a> • Built by <a href="https://github.com/rockstar-prudhviraj">rockstar-prudhviraj</a>
</p>
