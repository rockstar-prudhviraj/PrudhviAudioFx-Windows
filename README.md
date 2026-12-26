<p align="center">
  <img src="docs/banner.svg" alt="PrudhviAudioFx Windows Banner" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/latest">
    <img src="https://img.shields.io/badge/Release-v1.1%20Windows%20Final-7C3AED?style=for-the-badge" alt="Latest Release v1.1 Final" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20(64--bit)-0284C7?style=for-the-badge&logo=windows&logoColor=white" alt="Windows 10/11" />
  <img src="https://img.shields.io/badge/DSP-Native%20C%20(-O3%20-Werror)-059669?style=for-the-badge&logo=c&logoColor=white" alt="Native C DSP" />
  <img src="https://img.shields.io/badge/UI-PySide6%20Qt6%20Obsidian%20Studio-6366F1?style=for-the-badge&logo=qt&logoColor=white" alt="PySide6 Qt6" />
  <img src="https://img.shields.io/badge/Tests-18%2F18%20Passed-22C55E?style=for-the-badge" alt="18/18 Tests Passed" />
</p>

<p align="center">
  Desktop Windows companion to <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx"><strong>PrudhviAudioFx for Android</strong></a>.<br/>
  Features the exact <strong>14 Sound Modes</strong>, <strong>Obsidian Studio 4-Tab UI</strong>, a hardened <strong>Native C real-time DSP engine</strong>, a zero-echo <strong>Studio Player</strong> (MP3/WAV/FLAC/M4A/OGG), atomic <strong>Export WAV</strong>, and auto-reconnecting <strong>Windows WASAPI Loopback Capture</strong>.
</p>

<p align="center">
  <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx-Windows/releases/download/v1.1.0/PrudhviAudioFx-Windows-v1.1.exe"><strong>⬇ Download PrudhviAudioFx-Windows-v1.1.exe</strong></a>
  &nbsp;•&nbsp;
  <a href="#screenshots">Screenshots</a>
  &nbsp;•&nbsp;
  <a href="#sound-modes">14 Sound Modes</a>
  &nbsp;•&nbsp;
  <a href="#v11-stability--hardening">v1.1 Fixes</a>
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
      <th align="center">System &amp; Themes</th>
    </tr>
    <tr>
      <td align="center"><img src="docs/screenshots/03-spatial.png" alt="Spatial Tab" width="460" /></td>
      <td align="center"><img src="docs/screenshots/04-system.png" alt="System Tab" width="460" /></td>
    </tr>
  </table>
</p>

---

## v1.1 Stability & Hardening (Final Release)

Built for long-running unattended desktop use with comprehensive C, audio-thread, persistence, and UI hardening:

- **Native C DSP (`native/prudhvi_dsp.c`)**: IEEE-754 denormal flushing (prevents silent-tail CPU spikes), NaN-poison recovery in biquad/reverb/spectrum filters, stale-buffer clearing on bypass/pitch/reverb toggles, `INT_MAX/2` overflow guard, `floor()` fix in pitch interpolation, and strict `-O3 -Wall -Wextra -Werror` compilation (0 warnings).
- **Thread & PortAudio Safety**: Global `_PORTAUDIO_LOCK` serializes stream open/close/device queries; `RealTimeDsp` uses `threading.RLock` + closed-handle guards; eliminated `RLock`/join deadlocks during rapid Play/Capture switching; generation tokens + `try...finally` cleanup guarantee zero stuck threads or ghost states.
- **Audio Continuity & Recovery**: WASAPI loopback auto-reconnects on transient device glitches, resamples when input/output sample rates differ, supports mono output devices, fixes EOF replay from `0:00`, strengthens the feedback-loop guard, and fixes Qt6 `QAudioDecoder` multi-buffer drops.
- **Atomic Persistence & Single-Instance App**: `fsync` + atomic `os.replace` settings save with `allow_nan=False` and strict boolean parsing (`"false"` never coerces to `True`); `QLocalServer` single-instance guard forwards new launches/files to the running window; rotating crash/event log at `%APPDATA%\PrudhviAudioFx\app.log` (512 KB, 1 backup).
- **Lower Idle CPU/GPU & Better UX**: Animation timer pauses when minimized/hidden and only updates the active tab; export writes atomically with progress bar and double-click guard; long track filenames elide cleanly with full tooltips; inline warning/error notices; embedded Windows `VERSIONINFO` metadata (`1.1.0.0`).

---

## Features

- **Native C Real-Time DSP Engine (`prudhvi_dsp.dll`, `-O3 -Werror`)**
  - Zero external runtime dependencies (links only `KERNEL32` + Windows UCRT).
  - **3-Band Biquad EQ**: Low-Shelf Bass Boost (`160 Hz`), Peaking Mid (`1.1 kHz`), High-Shelf Treble (`5.2 kHz`) with Nyquist guards.
  - **Loudness Enhancer + Soft-Clipping Limiter**: Punchy volume boost without harsh digital clipping.
  - **4-Comb Damped Stereo Reverb**: Schroeder/Freeverb-inspired `Room`, `Hall`, `Cathedral`, and `Plate` spaces.
  - **Pitch & Speed Shifting**:
    - *Studio Player*: Genuine smooth tape-style resampling (`0.65x – 1.35x`) for artifact-free **Slowed + Reverb**, **Ultra Slowed**, and **Nightcore**.
    - *System Capture*: Real-time Hann-windowed dual-tap pitch shifter.
  - **3D Stereo Width & 8D Rotating Orbit**: Mid-side expansion and smooth 360° binaural auto-panning.
  - **Corruption-Proof Safety**: `NaN`/`Infinity` sanitization and recovery on every sample, denormal flushing, bounded parameters, and pure-NumPy fallback.
- **Built-in Studio Player (Zero Echo)**
  - Drag & drop or open **MP3, WAV, FLAC, M4A, AAC, OGG, WMA, OPUS** (decoded via Qt6 FFmpeg).
  - Built-in **♪ Demo** button (instant ambient chord preview to audition all 14 modes in one click!).
  - **Export WAV** atomically renders your loaded track with Slowed + Reverb, Nightcore, Bass Boost, or 8D Orbit straight to a 16-bit 48 kHz stereo `.wav` file with live progress.
- **Live Windows System Audio Capture (WASAPI Loopback)**
  - Captures system audio from **Spotify, YouTube, Chrome, VLC, Discord, and games** via `PyAudioWPatch`.
  - Select Loopback Input & Output devices with built-in **feedback-loop guard** and automatic reconnect.
  - *Tip for zero double-audio:* Route Windows/app output to a Virtual Audio Cable (like VB-Cable), pick its `[Loopback]` input in **System**, and set Output Device to your real headphones.
- **Obsidian Studio UI (4 Tabs)**
  - **Modes** — Glowing master power button, live animated 24-bar spectrum visualizer, metric pills, category chips, and 3-column preset cards.
  - **Mixer & Reverb** — Live Bezier frequency-response EQ curve, Bass / Mid / Treble / Loudness sliders, Reverb Room selector, and Speed/Pitch chips.
  - **Spatial 3D / 8D** — Live 3D/8D soundstage radar visualizer, Stereo Width & 8D Orbit speed controls.
  - **System & Themes** — WASAPI device routing (preserves unplugged saved devices), **5 live accent themes** (`Violet`, `Cyan`, `Emerald`, `Sunset`, `Titanium`), **Sleep Timer** (`Off`, `15m`, `30m`, `45m`, `60m`), system tray controls, and keyboard shortcuts (`Space` Play/Pause, `Ctrl+O` Open, `Ctrl+E` Bypass).
- **100% Offline & Zero Telemetry** — Settings persist atomically to `%APPDATA%\PrudhviAudioFx\settings.json`; rotating diagnostic log is saved locally at `%APPDATA%\PrudhviAudioFx\app.log`.

## Sound Modes

All 14 curated modes ported 1:1 from **PrudhviAudioFx for Android**:

| Category | Modes |
| --- | --- |
| **Vibes** | `Slowed + Reverb` (`0.84x`), `Ultra Slowed` (`0.74x`), `Nightcore` (`1.22x`), `Lo-Fi Chill` (`0.94x`), `Late Night` (`0.98x`) |
| **Spatial** | `Deep Reverb`, `8D Orbit`, `3D Theater` |
| **Genre** | `Bass Boost`, `Club Bass`, `Electronic`, `Acoustic` |
| **Essentials** | `Flat`, `Vocal Clear` |

## Verification

- **Native C DSP Compilation:** `gcc -O3 -shared -Wall -Wextra -Werror` — **0 warnings, 0 errors** (links only `KERNEL32` + Windows UCRT)
- **Unit & Concurrency Tests:** `python -m unittest discover -s tests -v` — **18 / 18 passed** (covers `NaN`/`Infinity` poisoning & recovery, denormal silence, bypass stale-tail clearing, concurrent `process`/`meters`/`reset`/`close`, `_safe_bool`, atomic JSON/WAV export, double-export guard, feedback-guard normalization, and sleep-timer cancellation)
- **Soak & Memory Test:** 5,000 mixed-preset/NaN/Inf/silence blocks in `1.47s` (`0.295 ms/block`); post-warmup 10,000-block Python delta **48 bytes** (no leak)
- **End-to-End Engine Check:** Verified WASAPI loopback/output enumeration (4 loopback / 4 output), Studio Demo playback, and atomic `Slowed + Reverb` WAV export (`14.29s` @ `48 kHz`, RMS `0.2771`)
- **Standalone Executable:** Built & smoke-tested `PrudhviAudioFx-Windows-v1.1.exe` with embedded `VERSIONINFO` (`1.1.0.0`) and single-instance forwarding.

## Building from Source

```powershell
# Prerequisites: Python 3.11+, gcc (MSYS2 UCRT64), PySide6, NumPy, Pillow, PyAudioWPatch, PyInstaller
pip install -r requirements.txt
.\build_windows.ps1
```

Outputs `dist\PrudhviAudioFx-Windows-v1.1.exe`.

---

<p align="center">
  Also check out <a href="https://github.com/rockstar-prudhviraj/PrudhviAudioFx">PrudhviAudioFx for Android</a> • Built by <a href="https://github.com/rockstar-prudhviraj">rockstar-prudhviraj</a>
</p>
