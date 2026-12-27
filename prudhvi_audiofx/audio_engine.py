from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, replace
from pathlib import Path
from typing import List, Optional

import numpy as np
from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat

from .dsp_bridge import MeterSnapshot, RealTimeDsp
from .ai_separator import ORT_AVAILABLE, is_model_ready as ai_model_ready, separate_stems
from .live_ai import LiveAiSeparator
from .models import AudioFocus, OmniFxState, default_state
from .windows_routing import (
    activate_all_apps_routing,
    is_virtual_audio_device,
    normalize_device_name,
    pick_best_all_apps_pair,
    restore_default_output,
)

try:
    import pyaudiowpatch as pyaudio
    PYAUDIO_AVAILABLE = True
except Exception:
    pyaudio = None
    PYAUDIO_AVAILABLE = False

LOGGER = logging.getLogger("PrudhviAudioFx")

# Global PortAudio init/open/close/terminate lock prevents native crashes on Windows WASAPI
_PORTAUDIO_LOCK = threading.Lock()

TARGET_SAMPLE_RATE = 48000
BLOCK_FRAMES = 1024
MAX_PLAYER_FRAMES = TARGET_SAMPLE_RATE * 60 * 25  # ~25 min stereo float32 cap (~288 MB max)


@dataclass
class AudioDeviceInfo:
    index: int
    name: str
    sample_rate: int
    channels: int
    is_loopback: bool
    is_default: bool = False
    is_virtual: bool = False


def _normalize_device_name(name: str) -> str:
    return normalize_device_name(name)


class AudioEngine(QObject):
    """Production-hardened thread-safe Windows Audio Engine supporting:
    1) Built-in Studio Player (MP3/WAV/FLAC/M4A/OGG/OPUS via Qt6 FFmpeg -> zero-echo real-time C DSP
       with smooth tape-style Slowed + Reverb / Nightcore resampling and Bluetooth/unplug recovery).
    2) Live System Audio Capture (WASAPI Loopback via PyAudioWPatch -> real-time C DSP -> selected output
       with feedback guard, mismatched sample-rate resampling, and reconnect retries).
    3) Atomic offline WAV export (zero-copy PCM reference, progress reporting, single active job guard).
    4) Generation-safe Sleep Timer with live countdown.
    """

    status_changed = Signal(str, str)          # (message, level: 'info'|'live'|'warn'|'error')
    track_loaded = Signal(str, float)          # (filename, duration_sec)
    decode_progress = Signal(int)              # 0..100
    export_progress = Signal(int)              # 0..100
    position_changed = Signal(float, float)    # (current_sec, total_sec)
    playing_changed = Signal(bool)
    capture_changed = Signal(bool)
    export_finished = Signal(bool, str)        # (success, path_or_error)
    sleep_remaining_changed = Signal(int)      # remaining seconds
    sleep_finished = Signal()
    devices_changed = Signal()
    routing_changed = Signal(bool, str)        # (auto_routed_active, detail)
    stems_progress = Signal(int, str)          # (percent, message)
    stems_ready = Signal(bool, str)            # (ready, message)
    live_ai_status_changed = Signal(str, str)  # (tag, message)

    def __init__(self, initial_state: Optional[OmniFxState] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._state_lock = threading.Lock()
        self._state: OmniFxState = (initial_state or default_state()).sanitized()

        self._lifecycle_lock = threading.RLock()
        self._dsp = RealTimeDsp(TARGET_SAMPLE_RATE)
        self._dsp_lock = threading.Lock()
        self._live_ai = LiveAiSeparator(
            status_cb=lambda tag, msg: self.live_ai_status_changed.emit(tag, msg)
        )

        # Player state (PCM array is treated as immutable once assigned)
        self._pcm_lock = threading.Lock()
        self._pcm: Optional[np.ndarray] = None  # shape (frames, 2), float32 C-contiguous
        self._pcm_sr: int = TARGET_SAMPLE_RATE
        self._stem_inst: Optional[np.ndarray] = None
        self._stem_vocal: Optional[np.ndarray] = None
        self._stem_music: Optional[np.ndarray] = None
        self._stem_gen: int = 0
        self._stem_running: bool = False
        self._stem_cancel_evt: Optional[threading.Event] = None
        self._track_name: str = ""
        self._track_path: str = ""
        self._play_pos: float = 0.0
        self._seek_request: Optional[float] = None

        self._player_running: bool = False
        self._player_gen: int = 0
        self._player_thread: Optional[threading.Thread] = None
        self._player_stop_evt: Optional[threading.Event] = None

        # Decoder state (for MP3/M4A/FLAC/OGG via Qt6 FFmpeg)
        self._decoder: Optional[QAudioDecoder] = None
        self._decode_chunks: List[np.ndarray] = []
        self._decode_frames: int = 0
        self._decode_sr: int = TARGET_SAMPLE_RATE
        self._decode_path: str = ""

        # WASAPI loopback capture state
        self._capture_running: bool = False
        self._capture_gen: int = 0
        self._capture_thread: Optional[threading.Thread] = None
        self._capture_stop_evt: Optional[threading.Event] = None
        self._capture_routed: bool = False
        self._active_capture_cfg: tuple[str, str, bool] = ("", "", True)

        # Export guard
        self._export_lock = threading.Lock()
        self._export_running: bool = False

        # Sleep timer state (per-timer Event prevents stale timer firing)
        self._sleep_lock = threading.Lock()
        self._sleep_gen: int = 0
        self._sleep_stop_evt: Optional[threading.Event] = None

        # Shutdown guard
        self._shutting_down: bool = False

        # Cached latest meters
        self._meter_snapshot = MeterSnapshot(
            bands=[0.0] * 24, rms_left=0.0, rms_right=0.0, peak=0.0, orbit_phase=0.0
        )

    @property
    def is_native_dsp(self) -> bool:
        return self._dsp.is_native

    @property
    def is_playing(self) -> bool:
        return self._player_running

    @property
    def is_capturing(self) -> bool:
        return self._capture_running

    @property
    def is_exporting(self) -> bool:
        with self._export_lock:
            return self._export_running

    @property
    def has_track(self) -> bool:
        with self._pcm_lock:
            return self._pcm is not None and self._pcm.shape[0] > 0

    @property
    def has_ai_stems(self) -> bool:
        with self._pcm_lock:
            return self._stem_inst is not None and self._stem_vocal is not None

    @property
    def ai_separation_available(self) -> bool:
        return ORT_AVAILABLE

    @property
    def ai_model_cached(self) -> bool:
        return ai_model_ready()

    @property
    def is_separating_stems(self) -> bool:
        with self._pcm_lock:
            return self._stem_running

    @property
    def track_name(self) -> str:
        return self._track_name

    @property
    def duration_sec(self) -> float:
        with self._pcm_lock:
            if self._pcm is None or self._pcm_sr <= 0:
                return 0.0
            return self._pcm.shape[0] / float(self._pcm_sr)

    def get_state(self) -> OmniFxState:
        with self._state_lock:
            return self._state

    def is_routed_all_apps(self) -> bool:
        return self._capture_routed

    def update_state(self, new_state: OmniFxState) -> None:
        safe = new_state.sanitized()
        with self._state_lock:
            old = self._state
            self._state = safe
        # Hot-restart live capture when routing/device settings change mid-session
        routing_changed = (
            old.capture_device_name != safe.capture_device_name
            or old.output_device_name != safe.output_device_name
            or old.auto_route_all_apps != safe.auto_route_all_apps
        )
        if routing_changed and self._capture_running and not self._shutting_down:
            if threading.current_thread() is not self._capture_thread:
                self.restart_capture()

    def get_routing_summary(self, loopbacks: Optional[List[AudioDeviceInfo]] = None, outputs: Optional[List[AudioDeviceInfo]] = None) -> tuple[bool, str, str]:
        """Return (has_virtual_sink, best_loopback_name, best_output_name)."""
        if loopbacks is None or outputs is None:
            loopbacks, outputs = self.list_devices()
        best_lb, best_out = pick_best_all_apps_pair(loopbacks, outputs)
        if best_lb is not None and best_out is not None:
            return True, best_lb.name, best_out.name
        return False, "", (best_out.name if best_out is not None else "")

    def get_meters(self) -> MeterSnapshot:
        if not self._player_running and not self._capture_running:
            return MeterSnapshot(
                bands=[0.0] * 24, rms_left=0.0, rms_right=0.0, peak=0.0, orbit_phase=0.0
            )
        return self._meter_snapshot

    # ------------------------------------------------------------------
    # Device discovery (WASAPI Loopback inputs + Outputs)
    # ------------------------------------------------------------------
    def list_devices(self) -> tuple[List[AudioDeviceInfo], List[AudioDeviceInfo]]:
        loopbacks: List[AudioDeviceInfo] = []
        outputs: List[AudioDeviceInfo] = []
        if not PYAUDIO_AVAILABLE:
            return loopbacks, outputs
        with _PORTAUDIO_LOCK:
            p = None
            try:
                p = pyaudio.PyAudio()
                wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
                default_out_idx = int(wasapi.get("defaultOutputDevice", -1))
                default_out_name = ""
                if default_out_idx >= 0:
                    try:
                        default_out_name = _normalize_device_name(
                            str(p.get_device_info_by_index(default_out_idx).get("name", ""))
                        )
                    except Exception:
                        pass

                for i in range(p.get_device_count()):
                    try:
                        info = p.get_device_info_by_index(i)
                    except Exception:
                        continue
                    if int(info.get("hostApi", -1)) != int(wasapi.get("index", -2)):
                        continue
                    name = str(info.get("name", f"Device {i}"))
                    sr = int(info.get("defaultSampleRate", TARGET_SAMPLE_RATE)) or TARGET_SAMPLE_RATE
                    if info.get("isLoopbackDevice", False):
                        ch = max(1, int(info.get("maxInputChannels", 2)))
                        is_def = bool(default_out_name and default_out_name == _normalize_device_name(name))
                        loopbacks.append(AudioDeviceInfo(i, name, sr, ch, True, is_def, is_virtual_audio_device(name)))
                    elif int(info.get("maxOutputChannels", 0)) >= 1:
                        ch = max(1, int(info.get("maxOutputChannels", 2)))
                        outputs.append(AudioDeviceInfo(i, name, sr, ch, False, i == default_out_idx, is_virtual_audio_device(name)))
            except Exception as exc:
                LOGGER.warning("Device scan failed: %s", exc)
                self.status_changed.emit(f"Device scan failed: {exc}", "warn")
            finally:
                if p is not None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
        return loopbacks, outputs

    # ------------------------------------------------------------------
    # Track loading (fast WAV path + Qt6 FFmpeg QAudioDecoder)
    # ------------------------------------------------------------------
    def load_file(self, file_path: str) -> None:
        if self._shutting_down:
            return
        path = Path(file_path)
        if not path.is_file():
            self.status_changed.emit(f"File not found: {path.name}", "error")
            return

        self.stop_player()
        self._cancel_decoder()
        self.status_changed.emit(f"Loading {path.name}...", "info")
        self.decode_progress.emit(5)

        if path.suffix.lower() == ".wav":
            if self._load_wav_fast(path):
                return

        self._start_qt_decoder(path)

    def _load_wav_fast(self, path: Path) -> bool:
        try:
            with wave.open(str(path), "rb") as wf:
                channels = wf.getnchannels()
                sw = wf.getsampwidth()
                sr = wf.getframerate()
                n_frames = wf.getnframes()
                if channels <= 0 or sr <= 0 or n_frames <= 0:
                    return False
                if sw not in (1, 2, 4):
                    return False
                raw = wf.readframes(min(n_frames, MAX_PLAYER_FRAMES))

            if sw == 1:
                arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
            elif sw == 2:
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            else:
                arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0

            frames = arr.size // channels
            if frames < 2:
                return False
            arr = arr[: frames * channels].reshape(frames, channels)
            stereo = self._to_stereo(arr)
            if sr != TARGET_SAMPLE_RATE:
                stereo = self._resample_linear(stereo, sr, TARGET_SAMPLE_RATE)

            self._set_loaded_pcm(path, stereo, TARGET_SAMPLE_RATE)
            return True
        except Exception as exc:
            LOGGER.info("WAV fast-load fallback for %s: %s", path.name, exc)
            return False

    def _start_qt_decoder(self, path: Path) -> None:
        self._decode_chunks = []
        self._decode_frames = 0
        self._decode_sr = TARGET_SAMPLE_RATE
        self._decode_path = str(path)

        decoder = QAudioDecoder(self)
        fmt = QAudioFormat()
        fmt.setSampleRate(TARGET_SAMPLE_RATE)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        decoder.setAudioFormat(fmt)
        decoder.setSource(QUrl.fromLocalFile(str(path)))

        decoder.bufferReady.connect(self._on_decoder_buffer_ready)
        decoder.finished.connect(self._on_decoder_finished)
        decoder.error.connect(self._on_decoder_error)

        self._decoder = decoder
        decoder.start()

    def _cancel_decoder(self) -> None:
        dec = self._decoder
        self._decoder = None
        if dec is not None:
            for sig, slot in (
                (dec.bufferReady, self._on_decoder_buffer_ready),
                (dec.finished, self._on_decoder_finished),
                (dec.error, self._on_decoder_error),
            ):
                try:
                    sig.disconnect(slot)
                except Exception:
                    pass
            try:
                dec.stop()
            except Exception:
                pass
            try:
                dec.deleteLater()
            except Exception:
                pass
        self._decode_chunks = []
        self._decode_frames = 0

    def _on_decoder_buffer_ready(self) -> None:
        dec = self._decoder
        if dec is None:
            return
        try:
            # Drain all queued buffers so Qt6 FFmpeg never drops frames
            while dec.bufferAvailable():
                buf = dec.read()
                if not buf.isValid():
                    break
                fmt = buf.format()
                ch = max(1, fmt.channelCount())
                sr = fmt.sampleRate() or TARGET_SAMPLE_RATE
                sf = fmt.sampleFormat()
                byte_count = int(buf.byteCount())
                if byte_count <= 0:
                    continue
                raw = buf.constData()
                if raw is None:
                    continue
                mv = memoryview(raw)[:byte_count]

                if sf == QAudioFormat.SampleFormat.Float:
                    arr = np.frombuffer(mv, dtype=np.float32)
                elif sf == QAudioFormat.SampleFormat.Int16:
                    arr = np.frombuffer(mv, dtype=np.int16).astype(np.float32) / 32768.0
                elif sf == QAudioFormat.SampleFormat.Int32:
                    arr = np.frombuffer(mv, dtype=np.int32).astype(np.float32) / 2147483648.0
                elif sf == QAudioFormat.SampleFormat.UInt8:
                    arr = (np.frombuffer(mv, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
                else:
                    continue

                frames = arr.size // ch
                if frames <= 0:
                    continue
                stereo = self._to_stereo(arr[: frames * ch].reshape(frames, ch))
                self._decode_sr = sr
                if self._decode_frames < MAX_PLAYER_FRAMES:
                    keep = min(stereo.shape[0], MAX_PLAYER_FRAMES - self._decode_frames)
                    self._decode_chunks.append(stereo[:keep].copy())
                    self._decode_frames += keep
                else:
                    # Reached safety cap; finish gracefully instead of allocating unbounded RAM
                    break

            dur = dec.duration()
            if dur > 0:
                pct = min(98, max(5, int((dec.position() / dur) * 100)))
                self.decode_progress.emit(pct)
        except Exception as exc:
            LOGGER.warning("Decode warning: %s", exc)
            self.status_changed.emit(f"Decode warning: {exc}", "warn")

    def _on_decoder_finished(self) -> None:
        # Grab any last buffer before tearing down
        if self._decoder is not None:
            self._on_decoder_buffer_ready()
        chunks = self._decode_chunks
        sr = self._decode_sr
        path = Path(self._decode_path)
        self._cancel_decoder()
        if not chunks:
            self.status_changed.emit(f"Could not decode audio from {path.name}", "error")
            self.decode_progress.emit(0)
            return
        try:
            stereo = np.vstack(chunks).astype(np.float32, copy=False)
            if sr != TARGET_SAMPLE_RATE:
                stereo = self._resample_linear(stereo, sr, TARGET_SAMPLE_RATE)
            self._set_loaded_pcm(path, stereo, TARGET_SAMPLE_RATE)
        except MemoryError:
            LOGGER.warning("Out of memory loading %s", path.name)
            self.status_changed.emit(f"Low memory loading {path.name} — close other apps and retry", "error")
            self.decode_progress.emit(0)
        except Exception as exc:
            LOGGER.warning("Audio load failed: %s", exc)
            self.status_changed.emit(f"Audio load failed: {exc}", "error")
            self.decode_progress.emit(0)

    def _on_decoder_error(self, _err) -> None:
        dec = self._decoder
        msg = dec.errorString() if dec else "Unknown decoder error"
        self._cancel_decoder()
        self.decode_progress.emit(0)
        self.status_changed.emit(f"Cannot load file: {msg}", "error")

    def _set_loaded_pcm(self, path: Path, stereo: np.ndarray, sr: int) -> None:
        stereo = np.ascontiguousarray(
            np.nan_to_num(stereo, nan=0.0, posinf=0.0, neginf=0.0), dtype=np.float32
        )
        with self._pcm_lock:
            self._stem_gen += 1
            if self._stem_cancel_evt is not None:
                self._stem_cancel_evt.set()
                self._stem_cancel_evt = None
            self._stem_running = False
            self._stem_inst = None
            self._stem_vocal = None
            self._stem_music = None
            self._pcm = stereo
            self._pcm_sr = sr
            self._track_path = str(path)
            self._track_name = path.stem
            self._play_pos = 0.0
            self._seek_request = None
        self.stems_ready.emit(False, "")
        dur = stereo.shape[0] / float(sr)
        self.decode_progress.emit(100)
        self.track_loaded.emit(path.name, dur)
        self.position_changed.emit(0.0, dur)
        self.status_changed.emit(f"Loaded {path.name} ({self._fmt_time(dur)})", "info")
        self.play()

    def _select_active_pcm_locked(self, state: OmniFxState) -> tuple[Optional[np.ndarray], AudioFocus]:
        """Must be called with self._pcm_lock held. Returns (pcm, dsp_focus_mode)."""
        if self._pcm is None:
            return None, state.focus_mode
        if state.enabled and self._stem_inst is not None and self._stem_vocal is not None:
            if state.focus_mode == AudioFocus.VOICE_ONLY:
                return self._stem_vocal, AudioFocus.FULL
            if state.focus_mode == AudioFocus.INSTRUMENTS_ONLY:
                return self._stem_inst, AudioFocus.FULL
            if state.focus_mode == AudioFocus.MUSIC_ONLY:
                return (self._stem_music if self._stem_music is not None else self._stem_inst), AudioFocus.FULL
        return self._pcm, state.focus_mode

    def separate_current_track(self) -> None:
        """Run UVR-MDX-NET AI stem separation in background for true vocal/instrument/music removal."""
        if self._shutting_down:
            return
        with self._pcm_lock:
            if self._stem_running:
                self.status_changed.emit("AI stem separation is already running...", "info")
                return
            if self._pcm is None or self._pcm.shape[0] < 2:
                self.status_changed.emit("Load a song first to run AI stem separation.", "warn")
                return
            pcm_ref = self._pcm
            sr = self._pcm_sr or TARGET_SAMPLE_RATE
            self._stem_gen += 1
            gen = self._stem_gen
            cancel_evt = threading.Event()
            self._stem_cancel_evt = cancel_evt
            self._stem_running = True

        self.stems_progress.emit(1, "Preparing AI Stem Engine...")
        self.status_changed.emit("Running AI stem separation (UVR-MDX-NET)...", "info")

        def _worker():
            try:
                inst, vocal = separate_stems(
                    pcm_ref,
                    sr,
                    progress_cb=lambda pct, msg: (
                        self.stems_progress.emit(pct, msg) if not cancel_evt.is_set() else None
                    ),
                    cancel_evt=cancel_evt,
                )
                # Warm music bed: pure AI instrumental + gentle stereo width (zero lead vocal bleed)
                mid = 0.5 * (inst[:, 0] + inst[:, 1])
                side = 0.5 * (inst[:, 0] - inst[:, 1]) * 1.18
                music = np.ascontiguousarray(
                    np.clip(np.stack([mid + side, mid - side], axis=1), -1.0, 1.0),
                    dtype=np.float32,
                )
                with self._pcm_lock:
                    if gen != self._stem_gen or self._shutting_down or cancel_evt.is_set():
                        return
                    self._stem_inst = inst
                    self._stem_vocal = vocal
                    self._stem_music = music
                    self._stem_running = False
                    self._stem_cancel_evt = None
                self.stems_ready.emit(True, "AI Stems Ready — switch Only Music / Only Instruments / Only Voice instantly!")
                self.status_changed.emit("AI Stems Ready — true vocal & instrument removal active!", "live")
            except MemoryError:
                LOGGER.warning("Out of memory during AI stem separation")
                with self._pcm_lock:
                    if gen == self._stem_gen:
                        self._stem_running = False
                        self._stem_cancel_evt = None
                if not cancel_evt.is_set() and not self._shutting_down:
                    self.stems_progress.emit(0, "")
                    self.stems_ready.emit(False, "Low memory for AI separation")
                    self.status_changed.emit("Low memory — close other apps before AI separation", "error")
            except Exception as exc:
                LOGGER.warning("AI stem separation failed: %s", exc)
                with self._pcm_lock:
                    if gen == self._stem_gen:
                        self._stem_running = False
                        self._stem_cancel_evt = None
                if not cancel_evt.is_set() and not self._shutting_down:
                    self.stems_progress.emit(0, "")
                    self.stems_ready.emit(False, str(exc))
                    self.status_changed.emit(f"AI separation failed: {exc}", "error")

        threading.Thread(target=_worker, name=f"AiStems-{gen}", daemon=True).start()

    def load_demo_synth(self) -> None:
        """Generate a lush built-in ambient chord preview so users can audition modes immediately."""
        if self._shutting_down:
            return
        self.stop_player()
        self._cancel_decoder()
        sr = TARGET_SAMPLE_RATE
        dur = 12.0
        t = np.linspace(0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        chords = [
            (0.0, 3.0, [220.0, 261.63, 329.63, 392.0]),
            (3.0, 6.0, [174.61, 220.0, 261.63, 329.63]),
            (6.0, 9.0, [196.0, 246.94, 293.66, 392.0]),
            (9.0, 12.0, [164.81, 196.0, 246.94, 329.63]),
        ]
        left = np.zeros_like(t)
        right = np.zeros_like(t)
        for start, end, freqs in chords:
            mask = (t >= start) & (t < end)
            lt = t[mask] - start
            seg_dur = end - start
            env = np.minimum(lt / 0.18, 1.0) * np.minimum((seg_dur - lt) / 0.45, 1.0)
            sub_env = (0.65 + 0.35 * np.sin(2.0 * np.pi * 1.5 * lt)) * env
            sub = 0.22 * np.sin(2.0 * np.pi * (freqs[0] * 0.5) * lt) * sub_env
            pad_l = sub.copy()
            pad_r = sub.copy()
            for idx, f in enumerate(freqs):
                det = 1.0 + (idx - 1.5) * 0.0022
                pad_l += 0.11 * np.sin(2.0 * np.pi * f * det * lt) * env
                pad_r += 0.11 * np.sin(2.0 * np.pi * f / det * lt + 0.35) * env
            arp_idx = np.floor(lt * 4.0).astype(np.int32) % len(freqs)
            arp_lt = (lt * 4.0) % 1.0
            arp_env = np.exp(-arp_lt * 6.0) * env
            arp_f = np.array([freqs[i] * 2.0 for i in arp_idx], dtype=np.float32)
            arp = 0.10 * np.sin(2.0 * np.pi * arp_f * arp_lt) * arp_env
            left[mask] += pad_l + arp * 0.85
            right[mask] += pad_r + arp * 1.15

        stereo = np.stack([left, right], axis=1).astype(np.float32)
        np.clip(stereo, -0.95, 0.95, out=stereo)
        self._set_loaded_pcm(Path("Studio Ambient Demo.wav"), stereo, sr)

    # ------------------------------------------------------------------
    # Studio Player controls (lifecycle-locked, generation-safe, EOF replay)
    # ------------------------------------------------------------------
    def play(self) -> None:
        if self._shutting_down:
            return
        if not self.has_track:
            self.status_changed.emit("Open an audio file or try Studio Demo first", "warn")
            return
        # Stop capture OUTSIDE lifecycle_lock so its finally block can finalize without stalling
        if self._capture_running:
            self.stop_capture()

        with self._lifecycle_lock:
            if self._shutting_down or self._player_running:
                return

            # Classic media-player fix: if stopped at EOF, replay cleanly from 0:00
            with self._pcm_lock:
                if self._pcm is not None and self._play_pos >= max(0, self._pcm.shape[0] - 2):
                    self._play_pos = 0.0
                    self._seek_request = 0.0

            self._player_gen += 1
            gen = self._player_gen
            stop_evt = threading.Event()
            self._player_stop_evt = stop_evt
            self._player_running = True
            t = threading.Thread(
                target=self._player_loop,
                args=(gen, stop_evt),
                name=f"Player-{gen}",
                daemon=True,
            )
            self._player_thread = t
            t.start()
        self.playing_changed.emit(True)

    def pause(self) -> None:
        with self._lifecycle_lock:
            stop_evt = self._player_stop_evt
            t = self._player_thread
            self._player_stop_evt = None
            self._player_thread = None
            was_running = self._player_running
            self._player_running = False
            self._player_gen += 1

        if stop_evt is not None:
            stop_evt.set()
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        if was_running:
            self.playing_changed.emit(False)

    def toggle_play_pause(self) -> None:
        if self._player_running:
            self.pause()
        else:
            self.play()

    def stop_player(self) -> None:
        self.pause()
        with self._pcm_lock:
            self._play_pos = 0.0
            self._seek_request = 0.0
            dur = (self._pcm.shape[0] / float(self._pcm_sr)) if (self._pcm is not None and self._pcm_sr > 0) else 0.0
        self.position_changed.emit(0.0, dur)

    def seek_ratio(self, ratio: float) -> None:
        try:
            r = float(ratio)
        except (TypeError, ValueError):
            return
        if not np.isfinite(r):
            return
        r = max(0.0, min(1.0, r))
        with self._pcm_lock:
            if self._pcm is None or self._pcm_sr <= 0:
                return
            target = r * max(0, self._pcm.shape[0] - 1)
            self._play_pos = target
            self._seek_request = target
            sr = self._pcm_sr
            dur = self._pcm.shape[0] / float(sr)
        self.position_changed.emit(target / float(sr), dur)

    def _find_output_index(self, p, preferred_name: str) -> Optional[int]:
        if not preferred_name:
            return None
        target = preferred_name.strip().lower()
        try:
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            wasapi_idx = int(wasapi.get("index", -2))
            for i in range(p.get_device_count()):
                info = p.get_device_info_by_index(i)
                if int(info.get("hostApi", -1)) != wasapi_idx:
                    continue
                if int(info.get("maxOutputChannels", 0)) >= 1 and str(info.get("name", "")).strip().lower() == target:
                    return i
        except Exception:
            return None
        return None

    def _open_output_stream(self, p, preferred_name: str, sample_rate: int):
        out_idx = self._find_output_index(p, preferred_name)
        candidates: List[Optional[int]] = []
        if out_idx is not None:
            candidates.append(out_idx)
        try:
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            def_idx = int(wasapi.get("defaultOutputDevice", -1))
            if def_idx >= 0 and def_idx not in candidates:
                candidates.append(def_idx)
        except Exception:
            pass
        if not candidates:
            candidates.append(None)

        last_err = None
        for idx in candidates:
            dev_ch = 2
            if idx is not None:
                try:
                    info = p.get_device_info_by_index(idx)
                    dev_ch = max(1, int(info.get("maxOutputChannels", 2)))
                    sr_native = int(info.get("defaultSampleRate", sample_rate)) or sample_rate
                except Exception:
                    sr_native = sample_rate
            else:
                sr_native = sample_rate

            # Try preferred rate first, then device native rate
            sr_candidates = [sample_rate] if sr_native == sample_rate else [sample_rate, sr_native]
            for sr_try in sr_candidates:
                if idx is not None:
                    try:
                        stream, out_ch, _dtype, is_int16 = self._open_wasapi_stream_with_fallback(
                            p, idx, False, sr_try, dev_ch
                        )
                        return stream, idx, sr_try, out_ch, is_int16
                    except Exception as exc:
                        last_err = exc
                else:
                    for ch_try in (2, 1):
                        for pa_fmt, is_int16 in ((pyaudio.paFloat32, False), (pyaudio.paInt16, True)):
                            try:
                                stream = p.open(
                                    format=pa_fmt,
                                    channels=ch_try,
                                    rate=sr_try,
                                    output=True,
                                    frames_per_buffer=BLOCK_FRAMES,
                                )
                                return stream, None, sr_try, ch_try, is_int16
                            except Exception as exc:
                                last_err = exc
        raise RuntimeError(f"Unable to open audio output: {last_err}")

    def _player_loop(self, gen: int, stop_evt: threading.Event) -> None:
        p = None
        stream = None
        try:
            if not PYAUDIO_AVAILABLE:
                self.status_changed.emit("PyAudioWPatch is unavailable for audio output", "error")
                return

            with _PORTAUDIO_LOCK:
                p = pyaudio.PyAudio()
                state0 = self.get_state()
                stream, _idx, out_sr, out_ch, out_is_int16 = self._open_output_stream(
                    p, state0.output_device_name, TARGET_SAMPLE_RATE
                )

            with self._dsp_lock:
                self._dsp.reset()

            last_pos_emit = 0.0
            reopened_once = False
            self.status_changed.emit(f"Playing {self._track_name}", "live")

            def _encode_out(
                stereo_blk: np.ndarray, src_sr: int, cur_out_sr: int, cur_out_ch: int, cur_is_i16: bool
            ) -> bytes:
                data = self._resample_linear(stereo_blk, src_sr, cur_out_sr) if cur_out_sr != src_sr else stereo_blk
                shaped = self._upmix_from_stereo(data, cur_out_ch)
                if cur_is_i16:
                    return np.clip(shaped * 32767.0, -32768.0, 32767.0).astype(np.int16).tobytes()
                return shaped.tobytes()

            while not stop_evt.is_set():
                state = self.get_state()
                with self._pcm_lock:
                    pcm, dsp_focus = self._select_active_pcm_locked(state)
                    sr = self._pcm_sr or TARGET_SAMPLE_RATE
                    if pcm is None or pcm.shape[0] < 2:
                        break
                    total_frames = pcm.shape[0]
                    if self._seek_request is not None:
                        pos = self._seek_request
                        self._seek_request = None
                    else:
                        pos = self._play_pos

                    speed = state.playback_speed if state.enabled else 1.0
                    indices = pos + np.arange(BLOCK_FRAMES, dtype=np.float64) * speed
                    end_reached = False
                    if indices[-1] >= total_frames - 1:
                        if state.loop_track:
                            indices = np.mod(indices, total_frames - 1)
                            next_pos = float((pos + BLOCK_FRAMES * speed) % (total_frames - 1))
                        else:
                            valid = indices < (total_frames - 1)
                            indices = np.where(valid, indices, total_frames - 1)
                            next_pos = float(total_frames - 1)
                            end_reached = True
                    else:
                        next_pos = float(pos + BLOCK_FRAMES * speed)

                    i0 = np.floor(indices).astype(np.int64)
                    i1 = np.minimum(i0 + 1, total_frames - 1)
                    frac = (indices - i0).astype(np.float32)[:, None]
                    block = pcm[i0] * (1.0 - frac) + pcm[i1] * frac
                    if end_reached:
                        valid_mask = (pos + np.arange(BLOCK_FRAMES, dtype=np.float64) * speed) < (total_frames - 1)
                        block[~valid_mask] = 0.0
                    block = np.ascontiguousarray(block, dtype=np.float32)
                    self._play_pos = next_pos

                dsp_state = replace(state, playback_speed=1.0, focus_mode=dsp_focus)
                with self._dsp_lock:
                    self._dsp.process_in_place(block, dsp_state)
                    self._meter_snapshot = self._dsp.get_meters()

                try:
                    stream.write(_encode_out(block, sr, out_sr, out_ch, out_is_int16))
                    reopened_once = False
                except Exception as write_exc:
                    if stop_evt.is_set() or reopened_once:
                        raise
                    reopened_once = True
                    LOGGER.warning("Audio output interrupted; refreshing PortAudio and reopening default output: %s", write_exc)
                    self.status_changed.emit("Audio output changed — reconnecting...", "warn")
                    with _PORTAUDIO_LOCK:
                        try:
                            stream.stop_stream()
                            stream.close()
                        except Exception:
                            pass
                        stream = None
                        try:
                            if p is not None:
                                p.terminate()
                        except Exception:
                            pass
                        p = pyaudio.PyAudio()
                        stream, _idx, out_sr, out_ch, out_is_int16 = self._open_output_stream(
                            p, "", TARGET_SAMPLE_RATE
                        )
                    stream.write(_encode_out(block, sr, out_sr, out_ch, out_is_int16))

                now = time.monotonic()
                if now - last_pos_emit >= 0.12:
                    self.position_changed.emit(next_pos / float(sr), total_frames / float(sr))
                    last_pos_emit = now

                if end_reached:
                    self.position_changed.emit(total_frames / float(sr), total_frames / float(sr))
                    break
        except Exception as exc:
            LOGGER.warning("Playback stopped: %s", exc)
            self.status_changed.emit(f"Playback stopped: {exc}", "error")
        finally:
            with _PORTAUDIO_LOCK:
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass
                if p is not None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
            should_emit = False
            with self._lifecycle_lock:
                if self._player_gen == gen:
                    self._player_running = False
                    self._player_thread = None
                    self._player_stop_evt = None
                    should_emit = True
            if should_emit:
                self.playing_changed.emit(False)

    # ------------------------------------------------------------------
    # Live System Audio Capture (WASAPI Loopback -> real-time DSP -> Output)
    # ------------------------------------------------------------------
    def toggle_capture(self) -> None:
        if self._capture_running:
            self.stop_capture()
        else:
            self.start_capture()

    def restart_capture(self) -> None:
        if not self._capture_running or self._shutting_down:
            return
        self.stop_capture()
        self.start_capture()

    def start_capture(self) -> None:
        if self._shutting_down:
            return
        if not PYAUDIO_AVAILABLE:
            self.status_changed.emit("PyAudioWPatch is required for System Capture", "error")
            return
        # Pause player OUTSIDE lifecycle_lock so its finally block can finalize without stalling
        if self._player_running:
            self.pause()

        with self._lifecycle_lock:
            if self._shutting_down or self._capture_running:
                return

            self._capture_gen += 1
            gen = self._capture_gen
            stop_evt = threading.Event()
            self._capture_stop_evt = stop_evt
            self._capture_running = True
            t = threading.Thread(
                target=self._capture_loop,
                args=(gen, stop_evt),
                name=f"Capture-{gen}",
                daemon=True,
            )
            self._capture_thread = t
            t.start()
        self.capture_changed.emit(True)

    def stop_capture(self) -> None:
        with self._lifecycle_lock:
            stop_evt = self._capture_stop_evt
            t = self._capture_thread
            self._capture_stop_evt = None
            self._capture_thread = None
            was_running = self._capture_running
            self._capture_running = False
            self._capture_gen += 1

        if stop_evt is not None:
            stop_evt.set()
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)

        restored = restore_default_output()
        if self._capture_routed or restored:
            self._capture_routed = False
            self.routing_changed.emit(False, restored or "")

        if was_running:
            self.capture_changed.emit(False)
            if restored:
                self.status_changed.emit(f"Capture stopped — restored Windows output to {restored}", "info")
            else:
                self.status_changed.emit("System Capture stopped", "info")

    def _open_wasapi_stream_with_fallback(self, p, dev_idx: int, is_input: bool, sample_rate: int, native_ch: int):
        """Open a WASAPI stream trying native channel count -> stereo -> mono and float32 -> int16."""
        ch_candidates = []
        for ch in (native_ch, 2, 1):
            ch_i = max(1, int(ch))
            if ch_i <= max(1, int(native_ch)) and ch_i not in ch_candidates:
                ch_candidates.append(ch_i)

        fmt_candidates = [
            (pyaudio.paFloat32, np.float32, False),
            (pyaudio.paInt16, np.int16, True),
        ]
        last_err: Optional[Exception] = None
        for ch in ch_candidates:
            for pa_fmt, np_dtype, is_int16 in fmt_candidates:
                try:
                    kwargs = dict(
                        format=pa_fmt,
                        channels=ch,
                        rate=sample_rate,
                        frames_per_buffer=BLOCK_FRAMES,
                    )
                    if is_input:
                        kwargs["input"] = True
                        kwargs["input_device_index"] = dev_idx
                    else:
                        kwargs["output"] = True
                        kwargs["output_device_index"] = dev_idx
                    stream = p.open(**kwargs)
                    return stream, ch, np_dtype, is_int16
                except Exception as exc:
                    last_err = exc
        raise RuntimeError(f"Could not open WASAPI device #{dev_idx} ({sample_rate} Hz, {native_ch}ch): {last_err}")

    def _resolve_capture_pair(self, p, state0: OmniFxState):
        """Resolve (lb_info, out_info) with smart virtual-device pairing BEFORE switching Windows default."""
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        wasapi_idx = int(wasapi.get("index", -2))
        default_out_idx = int(wasapi.get("defaultOutputDevice", -1))

        loopbacks_raw = []
        outputs_raw = []
        loopback_infos = []
        output_infos = []
        for i in range(p.get_device_count()):
            try:
                info = p.get_device_info_by_index(i)
            except Exception:
                continue
            if int(info.get("hostApi", -1)) != wasapi_idx:
                continue
            name = str(info.get("name", f"Device {i}"))
            sr = int(info.get("defaultSampleRate", TARGET_SAMPLE_RATE)) or TARGET_SAMPLE_RATE
            if info.get("isLoopbackDevice", False):
                ch = max(1, int(info.get("maxInputChannels", 2)))
                loopbacks_raw.append(info)
                loopback_infos.append(AudioDeviceInfo(i, name, sr, ch, True, False, is_virtual_audio_device(name)))
            elif int(info.get("maxOutputChannels", 0)) >= 1:
                ch = max(1, int(info.get("maxOutputChannels", 2)))
                outputs_raw.append(info)
                output_infos.append(AudioDeviceInfo(i, name, sr, ch, False, i == default_out_idx, is_virtual_audio_device(name)))

        if not loopbacks_raw or not outputs_raw:
            raise RuntimeError("No WASAPI loopback or output audio devices found.")

        # 1) Pick Output device (prefer user's explicit choice, else real default output)
        out_info = None
        if state0.output_device_name:
            target_out = _normalize_device_name(state0.output_device_name)
            for info in outputs_raw:
                if _normalize_device_name(str(info.get("name", ""))) == target_out:
                    out_info = info
                    break
        if out_info is None:
            # Prefer physical (non-virtual) default output so we never accidentally output back to a virtual sink
            best_lb, best_out = pick_best_all_apps_pair(loopback_infos, output_infos)
            if best_out is not None:
                out_info = next((o for o in outputs_raw if int(o.get("index", -1)) == best_out.index), None)
        if out_info is None:
            out_info = p.get_device_info_by_index(default_out_idx)

        out_norm = _normalize_device_name(str(out_info.get("name", "")))

        # 2) Pick Loopback input device (prefer user's choice, else best virtual cable for ALL apps)
        lb_info = None
        if state0.capture_device_name:
            target_lb = _normalize_device_name(state0.capture_device_name)
            for info in loopbacks_raw:
                if _normalize_device_name(str(info.get("name", ""))) == target_lb:
                    lb_info = info
                    break
        if lb_info is None:
            best_lb, _ = pick_best_all_apps_pair(
                loopback_infos,
                [o for o in output_infos if _normalize_device_name(o.name) == out_norm] or output_infos,
            )
            if best_lb is not None:
                lb_info = next((l for l in loopbacks_raw if int(l.get("index", -1)) == best_lb.index), None)
        if lb_info is None:
            lb_info = p.get_default_wasapi_loopback()

        return lb_info, out_info

    def _capture_loop(self, gen: int, stop_evt: threading.Event) -> None:
        retries_left = 4
        retry_delays = (0.8, 1.5, 2.5, 3.5)
        routed_by_us = False
        try:
            while not stop_evt.is_set():
                p = None
                in_stream = None
                out_stream = None
                capture_dsp = None
                try:
                    with _PORTAUDIO_LOCK:
                        p = pyaudio.PyAudio()
                        state0 = self.get_state()
                        lb_info, out_info = self._resolve_capture_pair(p, state0)

                        lb_name = str(lb_info.get("name", ""))
                        out_name = str(out_info.get("name", ""))
                        lb_idx = int(lb_info.get("index", -1))
                        out_dev_idx = int(out_info.get("index", -2))

                        # Strict feedback-loop guard BEFORE touching Windows default playback
                        if lb_idx == out_dev_idx or (
                            _normalize_device_name(lb_name)
                            and _normalize_device_name(lb_name) == _normalize_device_name(out_name)
                        ):
                            self.status_changed.emit(
                                "All-apps FX needs a Virtual Audio Cable (e.g. free VB-Cable). Open System tab to set up.",
                                "warn",
                            )
                            return

                        # If capturing a virtual audio device with auto-routing enabled, switch Windows
                        # default playback to it so EVERY app (Spotify, Chrome, YouTube, Games, Discord)
                        # flows through PrudhviAudioFx with zero double-audio.
                        if state0.auto_route_all_apps and is_virtual_audio_device(lb_name) and not is_virtual_audio_device(out_name):
                            ok_route, route_msg = activate_all_apps_routing(lb_name, out_name)
                            if ok_route:
                                routed_by_us = True
                                self._capture_routed = True
                                self.routing_changed.emit(True, f"{lb_name} → {out_name}")
                            else:
                                LOGGER.warning("Auto-routing skipped: %s", route_msg)
                                self.status_changed.emit(
                                    f"Capture active (manual Windows routing needed: {route_msg})",
                                    "warn",
                                )

                        in_sr = int(lb_info.get("defaultSampleRate", TARGET_SAMPLE_RATE)) or TARGET_SAMPLE_RATE
                        native_in_ch = max(1, int(lb_info.get("maxInputChannels", 2)))
                        out_sr = int(out_info.get("defaultSampleRate", in_sr)) or in_sr
                        native_out_ch = max(1, int(out_info.get("maxOutputChannels", 2)))

                        in_stream, in_ch, in_dtype, in_is_int16 = self._open_wasapi_stream_with_fallback(
                            p, lb_idx, True, in_sr, native_in_ch
                        )
                        out_stream, out_ch, _out_dtype, out_is_int16 = self._open_wasapi_stream_with_fallback(
                            p, out_dev_idx, False, out_sr, native_out_ch
                        )
                        capture_dsp = RealTimeDsp(out_sr)

                    mode_prefix = "All Apps Live" if routed_by_us else "Capturing"
                    self.status_changed.emit(f"{mode_prefix}: {lb_name} → {out_name}", "live")
                    retries_left = 2

                    last_audio_ts = time.monotonic()
                    silent_block = np.zeros((BLOCK_FRAMES, 2), dtype=np.float32)
                    consecutive_avail_errors = 0

                    while not stop_evt.is_set():
                        try:
                            avail = in_stream.get_read_available()
                        except Exception as avail_exc:
                            consecutive_avail_errors += 1
                            if consecutive_avail_errors >= 12:
                                raise RuntimeError(f"Capture device unavailable: {avail_exc}")
                            stop_evt.wait(0.02)
                            continue

                        if avail < 0:
                            consecutive_avail_errors += 1
                            if consecutive_avail_errors >= 12:
                                raise RuntimeError(f"Capture stream error code: {avail}")
                            stop_evt.wait(0.02)
                            continue
                        consecutive_avail_errors = 0

                        if avail == 0:
                            # Notify Live AI of sustained silence so paused tracks auto-flush instead of ghost-playing
                            if time.monotonic() - last_audio_ts > 0.06:
                                cur_sil_state = self.get_state()
                                if cur_sil_state.enabled and cur_sil_state.live_ai_enabled and cur_sil_state.focus_mode != AudioFocus.FULL:
                                    self._live_ai.on_input_silence(0.015)
                                work = silent_block.copy()
                                capture_dsp.process_in_place(work, cur_sil_state)
                                meters = capture_dsp.get_meters()
                                self._meter_snapshot = meters
                                if meters.peak > 1e-4:
                                    out_arr = self._upmix_from_stereo(work, out_ch)
                                    if out_is_int16:
                                        out_bytes = np.clip(out_arr * 32767.0, -32768.0, 32767.0).astype(np.int16).tobytes()
                                    else:
                                        out_bytes = out_arr.tobytes()
                                    out_stream.write(out_bytes)
                                else:
                                    stop_evt.wait(0.015)
                                    continue
                            stop_evt.wait(0.005)
                            continue

                        # Trim excessive latency backlog (>6 blocks) so audio stays synced with video/games
                        if avail > BLOCK_FRAMES * 6:
                            drop_frames = avail - BLOCK_FRAMES * 2
                            try:
                                in_stream.read(drop_frames, exception_on_overflow=False)
                            except Exception:
                                pass
                            avail = BLOCK_FRAMES

                        read_frames = min(avail, BLOCK_FRAMES)
                        raw = in_stream.read(read_frames, exception_on_overflow=False)
                        item_size = np.dtype(in_dtype).itemsize
                        aligned_len = (len(raw) // item_size) * item_size
                        if aligned_len <= 0:
                            stop_evt.wait(0.004)
                            continue
                        arr = np.frombuffer(raw[:aligned_len], dtype=in_dtype)
                        frames = arr.size // in_ch
                        if frames <= 0:
                            stop_evt.wait(0.004)
                            continue

                        if in_is_int16:
                            arr_f = arr[: frames * in_ch].astype(np.float32) / 32768.0
                        else:
                            arr_f = arr[: frames * in_ch].astype(np.float32, copy=False)

                        stereo = self._downmix_to_stereo(arr_f.reshape(frames, in_ch), in_ch)
                        if in_sr != out_sr:
                            stereo = self._resample_linear(stereo, in_sr, out_sr)
                        stereo = np.ascontiguousarray(stereo, dtype=np.float32)

                        cur_state = self.get_state()
                        if cur_state.enabled and cur_state.live_ai_enabled and cur_state.focus_mode != AudioFocus.FULL:
                            stereo, used_ai, _ai_tag = self._live_ai.process_block(stereo, out_sr, cur_state.focus_mode)
                            dsp_state = replace(cur_state, focus_mode=AudioFocus.FULL) if used_ai else cur_state
                        else:
                            if self._live_ai.status_tag != "idle":
                                self._live_ai.reset(deactivate=True)
                            dsp_state = cur_state

                        capture_dsp.process_in_place(stereo, dsp_state)
                        self._meter_snapshot = capture_dsp.get_meters()
                        last_audio_ts = time.monotonic()

                        out_arr = self._upmix_from_stereo(stereo, out_ch)
                        if out_is_int16:
                            out_bytes = np.clip(out_arr * 32767.0, -32768.0, 32767.0).astype(np.int16).tobytes()
                        else:
                            out_bytes = out_arr.tobytes()
                        out_stream.write(out_bytes)
                    return
                except Exception as exc:
                    LOGGER.warning("System Capture error (retries_left=%d): %s", retries_left, exc)
                    if stop_evt.is_set() or retries_left <= 0:
                        self.status_changed.emit(f"System Capture stopped: {exc}", "error")
                        return
                    retries_left -= 1
                    delay_sec = retry_delays[min(len(retry_delays) - 1, max(0, (len(retry_delays) - 1) - retries_left))]
                    self.status_changed.emit("Audio device interrupted — reconnecting capture...", "warn")
                    stop_evt.wait(delay_sec)
                finally:
                    if capture_dsp is not None:
                        capture_dsp.close()
                    with _PORTAUDIO_LOCK:
                        for s in (in_stream, out_stream):
                            if s is not None:
                                try:
                                    s.stop_stream()
                                    s.close()
                                except Exception:
                                    pass
                        if p is not None:
                            try:
                                p.terminate()
                            except Exception:
                                pass
        finally:
            self._live_ai.reset(deactivate=True)
            if routed_by_us:
                restored = restore_default_output()
                self._capture_routed = False
                self.routing_changed.emit(False, restored or "")
            self._finalize_capture_flag(gen)

    def _finalize_capture_flag(self, gen: int) -> None:
        should_emit = False
        with self._lifecycle_lock:
            if self._capture_gen == gen:
                self._capture_running = False
                self._capture_thread = None
                self._capture_stop_evt = None
                should_emit = True
        if should_emit:
            self.capture_changed.emit(False)

    # ------------------------------------------------------------------
    # Atomic Offline WAV Export (zero-copy PCM reference + progress + guard)
    # ------------------------------------------------------------------
    def export_processed_wav(self, out_path: str) -> None:
        state = self.get_state()
        with self._export_lock:
            if self._export_running:
                self.export_finished.emit(False, "An export is already in progress.")
                return
            with self._pcm_lock:
                pcm, dsp_focus = self._select_active_pcm_locked(state)
                sr = self._pcm_sr or TARGET_SAMPLE_RATE
            if pcm is None or pcm.shape[0] < 2:
                self.export_finished.emit(False, "Load an audio track before exporting.")
                return
            self._export_running = True

        self.export_progress.emit(1)

        def _worker():
            dsp = RealTimeDsp(sr)
            tmp_path: Optional[Path] = None
            try:
                speed = state.playback_speed if state.enabled else 1.0
                out_frames = max(2, int(pcm.shape[0] / max(0.5, speed)))
                out_path_obj = Path(out_path)
                out_path_obj.parent.mkdir(parents=True, exist_ok=True)
                needed_bytes = out_frames * 4 + 4 * 1024 * 1024
                try:
                    free_bytes = shutil.disk_usage(str(out_path_obj.parent)).free
                    if free_bytes < needed_bytes:
                        raise RuntimeError(
                            f"Insufficient disk space for WAV export (need {needed_bytes / (1024 * 1024):.1f} MB, "
                            f"{free_bytes / (1024 * 1024):.1f} MB available)."
                        )
                except OSError:
                    pass
                fd, tmp_name = tempfile.mkstemp(dir=str(out_path_obj.parent), suffix=".tmp.wav")
                os.close(fd)
                tmp_path = Path(tmp_name)

                dsp_state = replace(state, playback_speed=1.0, focus_mode=dsp_focus)
                with wave.open(str(tmp_path), "wb") as wf:
                    wf.setnchannels(2)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    pos = 0.0
                    chunk = 2048
                    written = 0
                    last_pct = 1
                    while written < out_frames:
                        n = min(chunk, out_frames - written)
                        idx = pos + np.arange(n, dtype=np.float64) * speed
                        idx = np.clip(idx, 0, pcm.shape[0] - 1)
                        i0 = np.floor(idx).astype(np.int64)
                        i1 = np.minimum(i0 + 1, pcm.shape[0] - 1)
                        frac = (idx - i0).astype(np.float32)[:, None]
                        block = np.ascontiguousarray(pcm[i0] * (1.0 - frac) + pcm[i1] * frac, dtype=np.float32)
                        dsp.process_in_place(block, dsp_state)
                        np.nan_to_num(block, copy=False, nan=0.0, posinf=0.995, neginf=-0.995)
                        pcm16 = np.clip(block * 32767.0, -32768, 32767).astype(np.int16)
                        wf.writeframes(pcm16.tobytes())
                        pos += n * speed
                        written += n
                        pct = min(99, int((written / out_frames) * 100))
                        if pct >= last_pct + 4:
                            last_pct = pct
                            self.export_progress.emit(pct)

                os.replace(tmp_path, out_path_obj)
                tmp_path = None
                self.export_progress.emit(100)
                self.export_finished.emit(True, str(out_path_obj))
            except Exception as exc:
                LOGGER.warning("Export failed: %s", exc)
                self.export_progress.emit(0)
                self.export_finished.emit(False, str(exc))
            finally:
                dsp.close()
                if tmp_path is not None and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                with self._export_lock:
                    self._export_running = False

        threading.Thread(target=_worker, name="WavExport", daemon=True).start()

    # ------------------------------------------------------------------
    # Generation-safe Sleep Timer
    # ------------------------------------------------------------------
    def start_sleep_timer(self, minutes: int) -> None:
        with self._sleep_lock:
            self._sleep_gen += 1
            gen = self._sleep_gen
            prev_evt = self._sleep_stop_evt
            self._sleep_stop_evt = None
            if prev_evt is not None:
                prev_evt.set()

            mins = max(0, min(1440, int(minutes)))
            if mins <= 0:
                self.sleep_remaining_changed.emit(0)
                return

            stop_evt = threading.Event()
            self._sleep_stop_evt = stop_evt
            total_sec = mins * 60
            self.sleep_remaining_changed.emit(total_sec)

        def _timer():
            rem = total_sec
            while rem > 0 and not stop_evt.is_set():
                if stop_evt.wait(1.0):
                    return
                with self._sleep_lock:
                    if self._sleep_gen != gen:
                        return
                rem -= 1
                self.sleep_remaining_changed.emit(rem)
            if not stop_evt.is_set():
                with self._sleep_lock:
                    if self._sleep_gen != gen:
                        return
                self.pause()
                self.stop_capture()
                self.sleep_finished.emit()

        threading.Thread(target=_timer, name=f"Sleep-{gen}", daemon=True).start()

    def shutdown(self) -> None:
        with self._lifecycle_lock:
            if self._shutting_down:
                return
            self._shutting_down = True
        with self._sleep_lock:
            self._sleep_gen += 1
            if self._sleep_stop_evt is not None:
                self._sleep_stop_evt.set()
                self._sleep_stop_evt = None
        with self._pcm_lock:
            self._stem_gen += 1
            if self._stem_cancel_evt is not None:
                self._stem_cancel_evt.set()
                self._stem_cancel_evt = None
        self._cancel_decoder()
        self.pause()
        self.stop_capture()
        self._live_ai.shutdown()
        restore_default_output()
        with self._dsp_lock:
            self._dsp.close()

    @staticmethod
    def _to_stereo(arr: np.ndarray) -> np.ndarray:
        if arr.ndim == 1:
            return np.stack([arr, arr], axis=1)
        if arr.shape[1] == 1:
            return np.repeat(arr, 2, axis=1)
        return arr[:, :2]

    @staticmethod
    def _downmix_to_stereo(arr: np.ndarray, ch: int) -> np.ndarray:
        """Downmix 1/2/3/4/5/6(5.1)/8(7.1) channel WASAPI frames cleanly into stereo."""
        if ch <= 1:
            mono = arr[:, 0] if arr.ndim == 2 else arr
            return np.stack([mono, mono], axis=1)
        if ch == 2:
            return arr[:, :2]
        # Standard Windows WAVE_FORMAT_EXTENSIBLE order:
        # 3ch: FL, FR, FC
        # 4ch (quad): FL, FR, BL, BR
        # 5ch: FL, FR, FC, BL, BR
        # 6ch (5.1): FL, FR, FC, LFE, BL/SL, BR/SR
        # 8ch (7.1): FL, FR, FC, LFE, BL, BR, SL, SR
        left = arr[:, 0].copy()
        right = arr[:, 1].copy()
        if ch == 3:
            c = arr[:, 2] * 0.7071
            left += c
            right += c
        elif ch == 4:
            left += arr[:, 2] * 0.5
            right += arr[:, 3] * 0.5
        elif ch == 5:
            c = arr[:, 2] * 0.7071
            left += c + arr[:, 3] * 0.5
            right += c + arr[:, 4] * 0.5
        elif ch >= 6:
            c = arr[:, 2] * 0.7071
            left += c + arr[:, 4] * 0.5
            right += c + arr[:, 5] * 0.5
            if ch >= 8:
                left += arr[:, 6] * 0.5
                right += arr[:, 7] * 0.5
        # Headroom scale prevents clipping when summing surround channels
        scale = 0.65 if ch >= 6 else 0.78
        return np.stack([left * scale, right * scale], axis=1)

    @staticmethod
    def _upmix_from_stereo(stereo: np.ndarray, out_ch: int) -> np.ndarray:
        """Map stereo processed audio cleanly to 1/2/4/6/8-channel output streams."""
        if out_ch == 1:
            return np.ascontiguousarray(np.mean(stereo, axis=1), dtype=np.float32)
        if out_ch == 2:
            return np.ascontiguousarray(stereo[:, :2], dtype=np.float32)
        out = np.zeros((stereo.shape[0], out_ch), dtype=np.float32)
        out[:, 0] = stereo[:, 0]
        out[:, 1] = stereo[:, 1]
        return np.ascontiguousarray(out, dtype=np.float32)

    @staticmethod
    def _resample_linear(stereo: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
        if src_sr == dst_sr or stereo.shape[0] < 2:
            return stereo
        ratio = float(dst_sr) / float(src_sr)
        out_len = max(2, int(round(stereo.shape[0] * ratio)))
        idx = np.linspace(0, stereo.shape[0] - 1, out_len, dtype=np.float64)
        i0 = np.floor(idx).astype(np.int64)
        i1 = np.minimum(i0 + 1, stereo.shape[0] - 1)
        frac = (idx - i0).astype(np.float32)[:, None]
        return np.ascontiguousarray(stereo[i0] * (1.0 - frac) + stereo[i1] * frac, dtype=np.float32)

    @staticmethod
    def _fmt_time(sec: float) -> str:
        s = max(0, int(sec))
        return f"{s // 60}:{s % 60:02d}"
