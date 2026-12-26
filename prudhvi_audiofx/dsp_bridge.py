from __future__ import annotations

import ctypes
import math
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import List

import numpy as np

from .models import AudioFocus, OmniFxState, ReverbMode, finite_or_default

NUM_SPECTRUM_BANDS = 24


class _CDspParams(ctypes.Structure):
    _fields_ = [
        ("enabled", ctypes.c_int),
        ("bass_db", ctypes.c_float),
        ("mid_db", ctypes.c_float),
        ("treble_db", ctypes.c_float),
        ("surround_3d", ctypes.c_int),
        ("eight_d", ctypes.c_int),
        ("eight_d_rate", ctypes.c_float),
        ("loudness_mb", ctypes.c_int),
        ("reverb_mode", ctypes.c_int),
        ("reverb_amount", ctypes.c_float),
        ("reverb_feedback", ctypes.c_float),
        ("reverb_damping", ctypes.c_float),
        ("reverb_scale", ctypes.c_float),
        ("playback_speed", ctypes.c_float),
        ("master_volume", ctypes.c_float),
        ("focus_mode", ctypes.c_int),
    ]


@dataclass
class MeterSnapshot:
    bands: List[float]
    rms_left: float
    rms_right: float
    peak: float
    orbit_phase: float


def _find_dll() -> Path | None:
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        candidates.append(meipass / "native" / "prudhvi_dsp.dll")
        candidates.append(meipass / "prudhvi_dsp.dll")
        candidates.append(Path(sys.executable).parent / "native" / "prudhvi_dsp.dll")
    here = Path(__file__).resolve().parent.parent
    candidates.append(here / "native" / "prudhvi_dsp.dll")
    candidates.append(here / "prudhvi_dsp.dll")
    for p in candidates:
        if p.is_file():
            return p
    return None


class RealTimeDsp:
    """Thread-safe wrapper around the compiled native C DSP engine (prudhvi_dsp.dll)."""

    def __init__(self, sample_rate: int = 48000):
        self.sample_rate = max(8000, min(192000, int(sample_rate)))
        self._lock = threading.RLock()
        self._lib = None
        self._ctx = None
        self._using_native = False
        self._closed = False
        self._fallback_phase = 0.0
        self._fallback_bands = [0.0] * NUM_SPECTRUM_BANDS
        self._fallback_rms_l = 0.0
        self._fallback_rms_r = 0.0
        self._fallback_peak = 0.0

        dll_path = _find_dll()
        if dll_path is not None:
            try:
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(str(dll_path.parent))
                    except OSError:
                        pass
                lib = ctypes.CDLL(str(dll_path))
                lib.dsp_create.argtypes = [ctypes.c_int]
                lib.dsp_create.restype = ctypes.c_void_p
                lib.dsp_reset.argtypes = [ctypes.c_void_p]
                lib.dsp_reset.restype = None
                lib.dsp_destroy.argtypes = [ctypes.c_void_p]
                lib.dsp_destroy.restype = None
                lib.dsp_process_stereo_f32.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.c_int,
                    ctypes.POINTER(_CDspParams),
                ]
                lib.dsp_process_stereo_f32.restype = None
                lib.dsp_get_meters.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.c_int,
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.POINTER(ctypes.c_float),
                    ctypes.POINTER(ctypes.c_double),
                ]
                lib.dsp_get_meters.restype = None

                ctx = lib.dsp_create(self.sample_rate)
                if ctx:
                    self._lib = lib
                    self._ctx = ctx
                    self._using_native = True
            except Exception:
                self._lib = None
                self._ctx = None
                self._using_native = False

        self._bands_buf = (ctypes.c_float * NUM_SPECTRUM_BANDS)()
        self._rms_l_buf = ctypes.c_float(0.0)
        self._rms_r_buf = ctypes.c_float(0.0)
        self._peak_buf = ctypes.c_float(0.0)
        self._phase_buf = ctypes.c_double(0.0)

    @property
    def is_native(self) -> bool:
        with self._lock:
            return self._using_native

    def reset(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._using_native and self._lib and self._ctx:
                self._lib.dsp_reset(self._ctx)
            else:
                self._fallback_phase = 0.0
                self._fallback_bands = [0.0] * NUM_SPECTRUM_BANDS
                self._fallback_rms_l = 0.0
                self._fallback_rms_r = 0.0
                self._fallback_peak = 0.0

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._using_native and self._lib and self._ctx:
                try:
                    self._lib.dsp_destroy(self._ctx)
                finally:
                    self._ctx = None
                    self._using_native = False

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def process_in_place(self, stereo_f32: np.ndarray, state: OmniFxState) -> None:
        """Process contiguous interleaved stereo float32 array in-place (shape: (N,) or (frames, 2))."""
        if stereo_f32 is None or stereo_f32.size < 2:
            return
        if not stereo_f32.flags["C_CONTIGUOUS"] or stereo_f32.dtype != np.float32:
            return
        frames = stereo_f32.size // 2
        if frames <= 0:
            return
        safe = state.sanitized()

        with self._lock:
            if self._closed:
                return
            if self._using_native and self._lib and self._ctx:
                reverb = safe.reverb_mode if isinstance(safe.reverb_mode, ReverbMode) else ReverbMode.OFF
                focus = safe.focus_mode if isinstance(safe.focus_mode, AudioFocus) else AudioFocus.FULL
                params = _CDspParams(
                    enabled=1 if safe.enabled else 0,
                    bass_db=safe.bass_db,
                    mid_db=safe.mid_db,
                    treble_db=safe.treble_db,
                    surround_3d=safe.surround_3d,
                    eight_d=1 if safe.eight_d else 0,
                    eight_d_rate=safe.eight_d_rate,
                    loudness_mb=safe.loudness_boost_mb,
                    reverb_mode=reverb.id_val,
                    reverb_amount=safe.reverb_amount,
                    reverb_feedback=reverb.feedback,
                    reverb_damping=reverb.damping,
                    reverb_scale=reverb.room_scale,
                    playback_speed=safe.playback_speed,
                    master_volume=safe.master_volume,
                    focus_mode=focus.id_val,
                )
                ptr = stereo_f32.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
                self._lib.dsp_process_stereo_f32(self._ctx, ptr, frames, ctypes.byref(params))
                return

            # Pure-NumPy safety fallback (gain + spatial + soft clip + NaN sanitization)
            flat = stereo_f32.reshape(-1)
            np.nan_to_num(flat, copy=False, nan=0.0, posinf=0.0, neginf=0.0)
            if safe.enabled:
                gain = 10.0 ** (safe.loudness_boost_mb / 2000.0)
                left = flat[0 : frames * 2 : 2] * gain
                right = flat[1 : frames * 2 : 2] * gain
                focus = safe.focus_mode if isinstance(safe.focus_mode, AudioFocus) else AudioFocus.FULL
                if focus != AudioFocus.FULL:
                    mid = 0.5 * (left + right)
                    side = 0.5 * (left - right)
                    if focus == AudioFocus.VOICE_ONLY:
                        side = side * 0.12
                        mid = mid * 1.15
                    elif focus == AudioFocus.INSTRUMENTS_ONLY:
                        mid = mid * 0.18
                        side = side * 1.28
                    elif focus == AudioFocus.MUSIC_ONLY:
                        mid = mid * 0.55
                        side = side * 1.32
                    left = mid + side
                    right = mid - side
                if safe.surround_3d > 0:
                    width = 1.0 + (safe.surround_3d / 1000.0) * 1.2
                    mid = 0.5 * (left + right)
                    side = 0.5 * (left - right) * width
                    left = mid + side
                    right = mid - side
                if safe.eight_d:
                    step = (2.0 * math.pi * safe.eight_d_rate) / max(1, self.sample_rate)
                    phases = self._fallback_phase + np.arange(frames) * step
                    angles = (np.sin(phases) + 1.0) * (math.pi / 4.0)
                    left = left * np.cos(angles)
                    right = right * np.sin(angles)
                    self._fallback_phase = float((self._fallback_phase + frames * step) % (2.0 * math.pi))
                flat[0 : frames * 2 : 2] = left
                flat[1 : frames * 2 : 2] = right
            flat *= safe.master_volume
            np.nan_to_num(flat, copy=False, nan=0.0, posinf=0.995, neginf=-0.995)
            np.clip(flat, -0.995, 0.995, out=flat)
            l_ch = flat[0 : frames * 2 : 2]
            r_ch = flat[1 : frames * 2 : 2]
            self._fallback_rms_l = float(np.sqrt(np.mean(l_ch * l_ch)))
            self._fallback_rms_r = float(np.sqrt(np.mean(r_ch * r_ch)))
            self._fallback_peak = float(np.max(np.abs(flat)))
            mono = 0.5 * (l_ch + r_ch)
            fft_len = min(512, mono.size)
            if fft_len >= 32:
                spec = np.abs(np.fft.rfft(mono[:fft_len] * np.hanning(fft_len)))
                bins = np.array_split(spec[1:], NUM_SPECTRUM_BANDS)
                self._fallback_bands = [
                    float(min(1.0, max(0.0, finite_or_default(np.mean(b) if b.size else 0.0, 0.0) * 0.08)))
                    for b in bins
                ]

    def get_meters(self) -> MeterSnapshot:
        with self._lock:
            if self._closed:
                return MeterSnapshot([0.0] * NUM_SPECTRUM_BANDS, 0.0, 0.0, 0.0, 0.0)
            if self._using_native and self._lib and self._ctx:
                self._lib.dsp_get_meters(
                    self._ctx,
                    self._bands_buf,
                    NUM_SPECTRUM_BANDS,
                    ctypes.byref(self._rms_l_buf),
                    ctypes.byref(self._rms_r_buf),
                    ctypes.byref(self._peak_buf),
                    ctypes.byref(self._phase_buf),
                )
                return MeterSnapshot(
                    bands=[max(0.0, min(1.0, finite_or_default(self._bands_buf[i], 0.0))) for i in range(NUM_SPECTRUM_BANDS)],
                    rms_left=max(0.0, min(1.0, finite_or_default(self._rms_l_buf.value, 0.0))),
                    rms_right=max(0.0, min(1.0, finite_or_default(self._rms_r_buf.value, 0.0))),
                    peak=max(0.0, min(1.0, finite_or_default(self._peak_buf.value, 0.0))),
                    orbit_phase=finite_or_default(self._phase_buf.value, 0.0),
                )
            return MeterSnapshot(
                bands=list(self._fallback_bands),
                rms_left=max(0.0, min(1.0, finite_or_default(self._fallback_rms_l, 0.0))),
                rms_right=max(0.0, min(1.0, finite_or_default(self._fallback_rms_r, 0.0))),
                peak=max(0.0, min(1.0, finite_or_default(self._fallback_peak, 0.0))),
                orbit_phase=finite_or_default(self._fallback_phase, 0.0),
            )
