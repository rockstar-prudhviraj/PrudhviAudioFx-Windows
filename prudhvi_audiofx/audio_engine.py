from __future__ import annotations

import math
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
from .models import EngineMode, OmniFxState, default_state

try:
    import pyaudiowpatch as pyaudio
    PYAUDIO_AVAILABLE = True
except Exception:
    pyaudio = None
    PYAUDIO_AVAILABLE = False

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


class AudioEngine(QObject):
    """Unified thread-safe Windows Audio Engine supporting:
    1) Built-in Studio Player (MP3/WAV/FLAC/M4A/OGG decoded via Qt6 FFmpeg -> zero-echo real-time DSP
       with genuine smooth tape-style Slowed + Reverb / Nightcore resampling).
    2) Live System Audio Capture (WASAPI Loopback via PyAudioWPatch -> real-time C DSP -> selected output).
    3) Offline WAV export of the currently loaded track with all active FX applied.
    4) Sleep Timer with live countdown.
    """

    status_changed = Signal(str, str)          # (message, level: 'info'|'live'|'warn'|'error')
    track_loaded = Signal(str, float)          # (filename, duration_sec)
    decode_progress = Signal(int)              # 0..100
    position_changed = Signal(float, float)    # (current_sec, total_sec)
    playing_changed = Signal(bool)
    capture_changed = Signal(bool)
    export_finished = Signal(bool, str)        # (success, path_or_error)
    sleep_remaining_changed = Signal(int)      # remaining seconds
    sleep_finished = Signal()
    devices_changed = Signal()

    def __init__(self, initial_state: Optional[OmniFxState] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._state_lock = threading.Lock()
        self._state: OmniFxState = (initial_state or default_state()).sanitized()

        self._dsp = RealTimeDsp(TARGET_SAMPLE_RATE)
        self._dsp_lock = threading.Lock()

        # Player state
        self._pcm_lock = threading.Lock()
        self._pcm: Optional[np.ndarray] = None  # shape (frames, 2), float32 C-contiguous
        self._pcm_sr: int = TARGET_SAMPLE_RATE
        self._track_name: str = ""
        self._track_path: str = ""
        self._play_pos: float = 0.0             # fractional frame index
        self._player_running: bool = False
        self._player_thread: Optional[threading.Thread] = None
        self._player_stop_evt = threading.Event()
        self._seek_request: Optional[float] = None

        # Decoder state (for MP3/M4A/FLAC/OGG via Qt6 FFmpeg)
        self._decoder: Optional[QAudioDecoder] = None
        self._decode_chunks: List[np.ndarray] = []
        self._decode_frames: int = 0
        self._decode_sr: int = TARGET_SAMPLE_RATE
        self._decode_path: str = ""

        # WASAPI loopback capture state
        self._capture_running: bool = False
        self._capture_thread: Optional[threading.Thread] = None
        self._capture_stop_evt = threading.Event()

        # Sleep timer state
        self._sleep_stop_evt = threading.Event()
        self._sleep_thread: Optional[threading.Thread] = None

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
    def has_track(self) -> bool:
        with self._pcm_lock:
            return self._pcm is not None and self._pcm.shape[0] > 0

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

    def update_state(self, new_state: OmniFxState) -> None:
        safe = new_state.sanitized()
        with self._state_lock:
            self._state = safe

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
        p = None
        try:
            p = pyaudio.PyAudio()
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            default_out_idx = int(wasapi.get("defaultOutputDevice", -1))
            default_out_name = ""
            if default_out_idx >= 0:
                try:
                    default_out_name = str(p.get_device_info_by_index(default_out_idx).get("name", ""))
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
                    is_def = bool(default_out_name and default_out_name in name)
                    loopbacks.append(AudioDeviceInfo(i, name, sr, ch, True, is_def))
                elif int(info.get("maxOutputChannels", 0)) >= 1:
                    ch = max(1, int(info.get("maxOutputChannels", 2)))
                    outputs.append(AudioDeviceInfo(i, name, sr, ch, False, i == default_out_idx))
        except Exception as exc:
            self.status_changed.emit(f"Device scan failed: {exc}", "warn")
        finally:
            if p is not None:
                try:
                    p.terminate()
                except Exception:
                    pass
        return loopbacks, outputs

    # ------------------------------------------------------------------
    # Track loading (fast WAV path + Qt6 FFmpeg QAudioDecoder for MP3/M4A/FLAC/OGG)
    # ------------------------------------------------------------------
    def load_file(self, file_path: str) -> None:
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
            arr = arr[: frames * channels].reshape(frames, channels)
            stereo = self._to_stereo(arr)
            if sr != TARGET_SAMPLE_RATE:
                stereo = self._resample_linear(stereo, sr, TARGET_SAMPLE_RATE)

            self._set_loaded_pcm(path, stereo, TARGET_SAMPLE_RATE)
            return True
        except Exception:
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
        if self._decoder is not None:
            try:
                self._decoder.stop()
                self._decoder.deleteLater()
            except Exception:
                pass
            self._decoder = None
        self._decode_chunks = []
        self._decode_frames = 0

    def _on_decoder_buffer_ready(self) -> None:
        dec = self._decoder
        if dec is None:
            return
        try:
            buf = dec.read()
            if not buf.isValid():
                return
            fmt = buf.format()
            ch = max(1, fmt.channelCount())
            sr = fmt.sampleRate() or TARGET_SAMPLE_RATE
            sf = fmt.sampleFormat()
            raw = bytes(buf.constData())
            if not raw:
                return

            if sf == QAudioFormat.SampleFormat.Float:
                arr = np.frombuffer(raw, dtype=np.float32)
            elif sf == QAudioFormat.SampleFormat.Int16:
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            elif sf == QAudioFormat.SampleFormat.Int32:
                arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
            elif sf == QAudioFormat.SampleFormat.UInt8:
                arr = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
            else:
                return

            frames = arr.size // ch
            if frames <= 0:
                return
            stereo = self._to_stereo(arr[: frames * ch].reshape(frames, ch))
            self._decode_sr = sr
            if self._decode_frames < MAX_PLAYER_FRAMES:
                keep = min(stereo.shape[0], MAX_PLAYER_FRAMES - self._decode_frames)
                self._decode_chunks.append(stereo[:keep].copy())
                self._decode_frames += keep

            dur = dec.duration()
            if dur > 0:
                pct = min(98, max(5, int((dec.position() / dur) * 100)))
                self.decode_progress.emit(pct)
        except Exception as exc:
            self.status_changed.emit(f"Decode warning: {exc}", "warn")

    def _on_decoder_finished(self) -> None:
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
        except Exception as exc:
            self.status_changed.emit(f"Audio load failed: {exc}", "error")
            self.decode_progress.emit(0)

    def _on_decoder_error(self, _err) -> None:
        dec = self._decoder
        msg = dec.errorString() if dec else "Unknown decoder error"
        self._cancel_decoder()
        self.decode_progress.emit(0)
        self.status_changed.emit(f"Cannot load file: {msg}", "error")

    def _set_loaded_pcm(self, path: Path, stereo: np.ndarray, sr: int) -> None:
        stereo = np.ascontiguousarray(np.nan_to_num(stereo, nan=0.0, posinf=0.0, neginf=0.0), dtype=np.float32)
        with self._pcm_lock:
            self._pcm = stereo
            self._pcm_sr = sr
            self._track_path = str(path)
            self._track_name = path.stem
            self._play_pos = 0.0
        dur = stereo.shape[0] / float(sr)
        self.decode_progress.emit(100)
        self.track_loaded.emit(path.name, dur)
        self.position_changed.emit(0.0, dur)
        self.status_changed.emit(f"Loaded {path.name} ({self._fmt_time(dur)})", "info")
        self.play()

    def load_demo_synth(self) -> None:
        """Generate a lush built-in ambient chord preview so users can audition modes immediately."""
        self.stop_player()
        sr = TARGET_SAMPLE_RATE
        dur = 12.0
        t = np.linspace(0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        chords = [
            (0.0, 3.0, [220.0, 261.63, 329.63, 392.0]),   # Am7
            (3.0, 6.0, [174.61, 220.0, 261.63, 329.63]),  # Fmaj7
            (6.0, 9.0, [196.0, 246.94, 293.66, 392.0]),   # G6
            (9.0, 12.0, [164.81, 196.0, 246.94, 329.63]), # Em7
        ]
        left = np.zeros_like(t)
        right = np.zeros_like(t)
        for start, end, freqs in chords:
            mask = (t >= start) & (t < end)
            lt = t[mask] - start
            seg_dur = end - start
            env = np.minimum(lt / 0.18, 1.0) * np.minimum((seg_dur - lt) / 0.45, 1.0)
            # Soft warm sub bass pulse
            sub_env = (0.65 + 0.35 * np.sin(2.0 * np.pi * 1.5 * lt)) * env
            sub = 0.22 * np.sin(2.0 * np.pi * (freqs[0] * 0.5) * lt) * sub_env
            pad_l = sub.copy()
            pad_r = sub.copy()
            for idx, f in enumerate(freqs):
                det = 1.0 + (idx - 1.5) * 0.0022
                sig_l = 0.11 * np.sin(2.0 * np.pi * f * det * lt)
                sig_r = 0.11 * np.sin(2.0 * np.pi * f / det * lt + 0.35)
                pad_l += sig_l * env
                pad_r += sig_r * env
            # Gentle melodic arpeggio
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
    # Studio Player controls (true smooth tape speed + real-time DSP)
    # ------------------------------------------------------------------
    def play(self) -> None:
        if not self.has_track:
            self.status_changed.emit("Open an audio file or try Studio Demo first", "warn")
            return
        if self._capture_running:
            self.stop_capture()
        if self._player_running:
            return
        self._player_stop_evt.clear()
        self._player_running = True
        self.playing_changed.emit(True)
        self._player_thread = threading.Thread(target=self._player_loop, daemon=True)
        self._player_thread.start()

    def pause(self) -> None:
        self._player_stop_evt.set()
        t = self._player_thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.0)
        self._player_thread = None
        if self._player_running:
            self._player_running = False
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
            dur = (self._pcm.shape[0] / float(self._pcm_sr)) if self._pcm is not None else 0.0
        self.position_changed.emit(0.0, dur)

    def seek_ratio(self, ratio: float) -> None:
        r = max(0.0, min(1.0, float(ratio)))
        with self._pcm_lock:
            if self._pcm is None:
                return
            target = r * max(0, self._pcm.shape[0] - 1)
            self._play_pos = target
            self._seek_request = target
            dur = self._pcm.shape[0] / float(self._pcm_sr)
        self.position_changed.emit(target / float(TARGET_SAMPLE_RATE), dur)

    def _find_output_index(self, p, preferred_name: str) -> Optional[int]:
        if not preferred_name:
            return None
        try:
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            for i in range(p.get_device_count()):
                info = p.get_device_info_by_index(i)
                if int(info.get("hostApi", -1)) != int(wasapi.get("index", -2)):
                    continue
                if int(info.get("maxOutputChannels", 0)) >= 2 and str(info.get("name", "")) == preferred_name:
                    return i
        except Exception:
            return None
        return None

    def _player_loop(self) -> None:
        p = None
        stream = None
        try:
            if not PYAUDIO_AVAILABLE:
                self.status_changed.emit("PyAudioWPatch is unavailable for audio output", "error")
                return

            p = pyaudio.PyAudio()
            state0 = self.get_state()
            out_idx = self._find_output_index(p, state0.output_device_name)
            if out_idx is None:
                try:
                    wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
                    out_idx = int(wasapi.get("defaultOutputDevice", -1))
                except Exception:
                    out_idx = None

            kwargs = dict(
                format=pyaudio.paFloat32,
                channels=2,
                rate=TARGET_SAMPLE_RATE,
                output=True,
                frames_per_buffer=BLOCK_FRAMES,
            )
            if out_idx is not None and out_idx >= 0:
                kwargs["output_device_index"] = out_idx
            stream = p.open(**kwargs)

            with self._dsp_lock:
                self._dsp.reset()

            last_pos_emit = 0.0
            self.status_changed.emit(f"Playing {self._track_name}", "live")

            while not self._player_stop_evt.is_set():
                state = self.get_state()
                with self._pcm_lock:
                    pcm = self._pcm
                    if pcm is None or pcm.shape[0] < 2:
                        break
                    total_frames = pcm.shape[0]
                    if self._seek_request is not None:
                        pos = self._seek_request
                        self._seek_request = None
                    else:
                        pos = self._play_pos

                    # Smooth authentic tape-style speed + pitch shift in Studio Player!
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

                # Tell native C DSP playback_speed=1.0 because tape resampling already shifted speed+pitch cleanly!
                dsp_state = replace(state, playback_speed=1.0)
                with self._dsp_lock:
                    self._dsp.process_in_place(block, dsp_state)
                    self._meter_snapshot = self._dsp.get_meters()

                stream.write(block.tobytes())

                now = time.monotonic()
                if now - last_pos_emit >= 0.12:
                    self.position_changed.emit(next_pos / float(TARGET_SAMPLE_RATE), total_frames / float(TARGET_SAMPLE_RATE))
                    last_pos_emit = now

                if end_reached:
                    break
        except Exception as exc:
            self.status_changed.emit(f"Playback stopped: {exc}", "error")
        finally:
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
            self._player_running = False
            self.playing_changed.emit(False)

    # ------------------------------------------------------------------
    # Live System Audio Capture (WASAPI Loopback -> real-time DSP -> Output)
    # ------------------------------------------------------------------
    def toggle_capture(self) -> None:
        if self._capture_running:
            self.stop_capture()
        else:
            self.start_capture()

    def start_capture(self) -> None:
        if not PYAUDIO_AVAILABLE:
            self.status_changed.emit("PyAudioWPatch is required for System Capture", "error")
            return
        if self._player_running:
            self.pause()
        if self._capture_running:
            return
        self._capture_stop_evt.clear()
        self._capture_running = True
        self.capture_changed.emit(True)
        self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._capture_thread.start()

    def stop_capture(self) -> None:
        self._capture_stop_evt.set()
        t = self._capture_thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        self._capture_thread = None
        if self._capture_running:
            self._capture_running = False
            self.capture_changed.emit(False)
            self.status_changed.emit("System Capture stopped", "info")

    def _capture_loop(self) -> None:
        p = None
        in_stream = None
        out_stream = None
        try:
            p = pyaudio.PyAudio()
            state0 = self.get_state()

            # Find selected loopback device (or default WASAPI loopback)
            lb_info = None
            wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
            if state0.capture_device_name:
                for i in range(p.get_device_count()):
                    info = p.get_device_info_by_index(i)
                    if info.get("isLoopbackDevice", False) and str(info.get("name", "")) == state0.capture_device_name:
                        lb_info = info
                        break
            if lb_info is None:
                lb_info = p.get_default_wasapi_loopback()

            # Find selected output device (or default WASAPI output)
            out_idx = self._find_output_index(p, state0.output_device_name)
            if out_idx is None:
                out_idx = int(wasapi.get("defaultOutputDevice", -1))
            out_info = p.get_device_info_by_index(out_idx)

            # Feedback loop guard: loopback of X routed back into X causes infinite howling echo!
            lb_name = str(lb_info.get("name", ""))
            out_name = str(out_info.get("name", ""))
            if out_name and out_name in lb_name:
                self.status_changed.emit(
                    "Feedback guard: select a different Output device (or use Studio Player for zero-echo).",
                    "warn",
                )
                return

            in_sr = int(lb_info.get("defaultSampleRate", TARGET_SAMPLE_RATE)) or TARGET_SAMPLE_RATE
            in_ch = max(1, min(2, int(lb_info.get("maxInputChannels", 2))))
            out_sr = in_sr

            # Create dedicated DSP context matching capture sample rate
            capture_dsp = RealTimeDsp(out_sr)
            try:
                in_stream = p.open(
                    format=pyaudio.paFloat32,
                    channels=in_ch,
                    rate=in_sr,
                    input=True,
                    input_device_index=int(lb_info["index"]),
                    frames_per_buffer=BLOCK_FRAMES,
                )
                out_stream = p.open(
                    format=pyaudio.paFloat32,
                    channels=2,
                    rate=out_sr,
                    output=True,
                    output_device_index=int(out_info["index"]),
                    frames_per_buffer=BLOCK_FRAMES,
                )
                self.status_changed.emit(f"Capturing {lb_name} → {out_name}", "live")

                while not self._capture_stop_evt.is_set():
                    raw = in_stream.read(BLOCK_FRAMES, exception_on_overflow=False)
                    arr = np.frombuffer(raw, dtype=np.float32)
                    frames = arr.size // in_ch
                    if frames <= 0:
                        time.sleep(0.005)
                        continue
                    stereo = self._to_stereo(arr[: frames * in_ch].reshape(frames, in_ch))
                    stereo = np.ascontiguousarray(stereo, dtype=np.float32)
                    capture_dsp.process_in_place(stereo, self.get_state())
                    self._meter_snapshot = capture_dsp.get_meters()
                    out_stream.write(stereo.tobytes())
            finally:
                capture_dsp.close()
        except Exception as exc:
            self.status_changed.emit(f"System Capture stopped: {exc}", "error")
        finally:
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
            self._capture_running = False
            self.capture_changed.emit(False)

    # ------------------------------------------------------------------
    # Offline WAV Export (save Slowed + Reverb / Nightcore / Bass Boost)
    # ------------------------------------------------------------------
    def export_processed_wav(self, out_path: str) -> None:
        with self._pcm_lock:
            pcm = self._pcm.copy() if self._pcm is not None else None
            sr = self._pcm_sr
        if pcm is None or pcm.shape[0] < 2:
            self.export_finished.emit(False, "Load an audio track before exporting.")
            return
        state = self.get_state()

        def _worker():
            dsp = RealTimeDsp(sr)
            try:
                speed = state.playback_speed if state.enabled else 1.0
                out_frames = int(pcm.shape[0] / max(0.5, speed))
                out_path_obj = Path(out_path)
                out_path_obj.parent.mkdir(parents=True, exist_ok=True)
                dsp_state = replace(state, playback_speed=1.0)
                with wave.open(str(out_path_obj), "wb") as wf:
                    wf.setnchannels(2)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    pos = 0.0
                    chunk = 2048
                    written = 0
                    while written < out_frames:
                        n = min(chunk, out_frames - written)
                        idx = pos + np.arange(n, dtype=np.float64) * speed
                        idx = np.clip(idx, 0, pcm.shape[0] - 1)
                        i0 = np.floor(idx).astype(np.int64)
                        i1 = np.minimum(i0 + 1, pcm.shape[0] - 1)
                        frac = (idx - i0).astype(np.float32)[:, None]
                        block = np.ascontiguousarray(pcm[i0] * (1.0 - frac) + pcm[i1] * frac, dtype=np.float32)
                        dsp.process_in_place(block, dsp_state)
                        pcm16 = np.clip(block * 32767.0, -32768, 32767).astype(np.int16)
                        wf.writeframes(pcm16.tobytes())
                        pos += n * speed
                        written += n
                self.export_finished.emit(True, str(out_path_obj))
            except Exception as exc:
                self.export_finished.emit(False, str(exc))
            finally:
                dsp.close()

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Sleep Timer
    # ------------------------------------------------------------------
    def start_sleep_timer(self, minutes: int) -> None:
        self._sleep_stop_evt.set()
        t = self._sleep_thread
        if t and t.is_alive():
            t.join(timeout=0.5)
        mins = max(0, min(1440, int(minutes)))
        if mins <= 0:
            self.sleep_remaining_changed.emit(0)
            return

        self._sleep_stop_evt.clear()
        total_sec = mins * 60
        self.sleep_remaining_changed.emit(total_sec)

        def _timer():
            rem = total_sec
            while rem > 0 and not self._sleep_stop_evt.is_set():
                if self._sleep_stop_evt.wait(1.0):
                    return
                rem -= 1
                self.sleep_remaining_changed.emit(rem)
            if not self._sleep_stop_evt.is_set():
                self.pause()
                self.stop_capture()
                self.sleep_finished.emit()

        self._sleep_thread = threading.Thread(target=_timer, daemon=True)
        self._sleep_thread.start()

    def shutdown(self) -> None:
        self._sleep_stop_evt.set()
        self._cancel_decoder()
        self.pause()
        self.stop_capture()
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
