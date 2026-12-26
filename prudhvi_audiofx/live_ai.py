from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional, Tuple

import numpy as np

from .ai_separator import (
    CHUNK_SIZE,
    COMPENSATE,
    MODEL_SR,
    ORT_AVAILABLE,
    _get_session,
    _istft_chunk,
    _resample_stereo,
    _stft_chunk,
    ensure_model_downloaded,
    is_model_ready,
)
from .models import AudioFocus

LOGGER = logging.getLogger("PrudhviAudioFx")

# Fixed bounded capacity (~17.8s @ 44.1 kHz) prevents unbounded RAM growth over months of runtime.
_MAX_BUF_FRAMES = CHUNK_SIZE * 3
# Short raised-cosine seam crossfade at chunk boundaries removes clicks with minimal overlap overhead.
_SEAM_FADE = int(MODEL_SR * 0.024)       # 24 ms (1,058 samples)
_TRANSITION_FADE = int(MODEL_SR * 0.015) # 15 ms smooth STFT <-> AI switch
_SILENCE_RMS_THRESH = 1.0e-4


def _make_cosine_ramp(length: int) -> np.ndarray:
    t = np.linspace(0.0, np.pi, max(2, length), dtype=np.float32)
    return 0.5 * (1.0 - np.cos(t))


_SEAM_RAMP = _make_cosine_ramp(_SEAM_FADE)[:, None]


class _StereoRingBuffer:
    """Fixed-capacity float32 stereo ring buffer (O(1) memory, zero leaks)."""

    def __init__(self, capacity: int):
        self.capacity = int(capacity)
        self._buf = np.zeros((self.capacity, 2), dtype=np.float32)
        self._read = 0
        self._write = 0
        self._size = 0

    def __len__(self) -> int:
        return self._size

    def clear(self) -> None:
        self._read = 0
        self._write = 0
        self._size = 0

    def push(self, frames: np.ndarray) -> int:
        """Append (N, 2) float32; if full, drops oldest frames to bound latency & memory."""
        n = int(frames.shape[0])
        if n <= 0:
            return 0
        if n >= self.capacity:
            src = frames[-self.capacity :]
            self._buf[:] = src
            self._read = 0
            self._write = 0
            self._size = self.capacity
            return n - self.capacity

        dropped = 0
        free = self.capacity - self._size
        if n > free:
            dropped = n - free
            self._read = (self._read + dropped) % self.capacity
            self._size -= dropped

        first = min(n, self.capacity - self._write)
        self._buf[self._write : self._write + first] = frames[:first]
        rem = n - first
        if rem > 0:
            self._buf[:rem] = frames[first:]
        self._write = (self._write + n) % self.capacity
        self._size += n
        return dropped

    def pop(self, n: int) -> np.ndarray:
        """Remove and return exactly min(n, size) frames as contiguous (K, 2) float32."""
        k = min(int(n), self._size)
        if k <= 0:
            return np.zeros((0, 2), dtype=np.float32)
        out = np.empty((k, 2), dtype=np.float32)
        first = min(k, self.capacity - self._read)
        out[:first] = self._buf[self._read : self._read + first]
        rem = k - first
        if rem > 0:
            out[first:] = self._buf[:rem]
        self._read = (self._read + k) % self.capacity
        self._size -= k
        return out


class LiveAiSeparator:
    """Real-time streaming UVR-MDX-NET separator for live WASAPI audio from ALL Windows apps.

    - Bounded ring buffers (fixed RAM footprint for months of continuous operation).
    - Non-blocking push/pop from the audio capture thread.
    - Silence fast-path skips ONNX inference when audio is paused (zero heat/CPU).
    - Instant stem switching (Only Music / Only Instruments / Only Voice) at 0 ms overhead.
    - Automatic seamless fallback tag when buffering or if ONNX/model is unavailable.
    """

    def __init__(
        self,
        status_cb: Optional[Callable[[str, str], None]] = None,
        infer_fn: Optional[Callable[[np.ndarray], np.ndarray]] = None,
    ):
        self._status_cb = status_cb
        self._infer_fn = infer_fn  # Injectable for fast deterministic unit tests
        self._lock = threading.Lock()
        self._data_evt = threading.Event()
        self._stop_evt = threading.Event()
        self._active = False
        self._thread: Optional[threading.Thread] = None

        self._in_ring = _StereoRingBuffer(_MAX_BUF_FRAMES)
        self._inst_ring = _StereoRingBuffer(_MAX_BUF_FRAMES)
        self._voc_ring = _StereoRingBuffer(_MAX_BUF_FRAMES)

        self._prev_inst_tail: Optional[np.ndarray] = None
        self._prev_voc_tail: Optional[np.ndarray] = None
        self._was_using_ai = False
        self._last_mode: str = "idle"
        self._last_rtf: float = 0.0
        self._chunks_done: int = 0
        self._consec_errors: int = 0
        self._backoff_until: float = 0.0
        self._state_gen: int = 0

    @property
    def is_available(self) -> bool:
        return self._infer_fn is not None or ORT_AVAILABLE

    @property
    def model_cached(self) -> bool:
        return self._infer_fn is not None or is_model_ready()

    @property
    def status_tag(self) -> str:
        with self._lock:
            return self._last_mode

    @property
    def last_rtf(self) -> float:
        with self._lock:
            return self._last_rtf

    @property
    def chunks_processed(self) -> int:
        with self._lock:
            return self._chunks_done

    def _emit_status(self, tag: str, message: str) -> None:
        with self._lock:
            changed = tag != self._last_mode
            self._last_mode = tag
        if changed and self._status_cb is not None:
            try:
                self._status_cb(tag, message)
            except Exception:
                pass

    def start(self) -> None:
        if not self.is_available:
            self._emit_status("ai_unavailable", "ONNX Runtime unavailable — using live STFT")
            return
        with self._lock:
            self._active = True
            self._stop_evt.clear()
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._worker_loop, name="LiveAiWorker", daemon=True)
            self._thread.start()

    def reset(self, deactivate: bool = False) -> None:
        with self._lock:
            self._state_gen += 1
            self._in_ring.clear()
            self._inst_ring.clear()
            self._voc_ring.clear()
            self._prev_inst_tail = None
            self._prev_voc_tail = None
            self._was_using_ai = False
            if deactivate:
                self._active = False
        if deactivate:
            self._emit_status("idle", "")

    def shutdown(self) -> None:
        self._stop_evt.set()
        self._data_evt.set()
        with self._lock:
            self._active = False
            th = self._thread
            self._thread = None
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)
        with self._lock:
            self._in_ring.clear()
            self._inst_ring.clear()
            self._voc_ring.clear()
            self._prev_inst_tail = None
            self._prev_voc_tail = None
            self._last_mode = "idle"

    def process_block(
        self,
        stereo_block: np.ndarray,
        sample_rate: int,
        focus_mode: AudioFocus,
    ) -> Tuple[np.ndarray, bool, str]:
        """Non-blocking capture-thread entry point.

        Returns (audio_at_sample_rate, used_ai_stem, status_tag).
        When used_ai_stem is False, caller should apply live 2048-pt STFT fallback seamlessly.
        """
        if not self.is_available:
            self._emit_status("ai_unavailable", "Using live 2048-pt STFT")
            return stereo_block, False, "ai_unavailable"

        if time.monotonic() < self._backoff_until:
            self._emit_status("ai_fallback", "AI cooling down — live 2048-pt STFT active")
            return stereo_block, False, "ai_fallback"

        self.start()
        in_frames = int(stereo_block.shape[0])
        if in_frames <= 0:
            return stereo_block, False, self.status_tag

        # Convert block to 44.1 kHz for UVR-MDX-NET
        in_44k = _resample_stereo(stereo_block, sample_rate, MODEL_SR)
        need_44k = int(in_44k.shape[0])

        with self._lock:
            self._in_ring.push(in_44k)
            if len(self._in_ring) >= CHUNK_SIZE:
                self._data_evt.set()

            # Keep small 1-block safety cushion once running so pops don't starve between reads
            ready_len = len(self._inst_ring)
            min_start = max(need_44k, int(MODEL_SR * 0.25)) if not self._was_using_ai else need_44k
            if ready_len >= min_start and ready_len >= need_44k:
                inst_44k = self._inst_ring.pop(need_44k)
                voc_44k = self._voc_ring.pop(need_44k)
                entering_ai = not self._was_using_ai
                self._was_using_ai = True
            else:
                self._was_using_ai = False
                inst_44k = None
                voc_44k = None
                entering_ai = False

        if inst_44k is None or voc_44k is None:
            tag = "ai_downloading" if not self.model_cached else "ai_buffering"
            msg = (
                "Downloading AI model (66 MB, one-time)..."
                if tag == "ai_downloading"
                else "AI buffering live audio (~6s) — STFT active"
            )
            self._emit_status(tag, msg)
            return stereo_block, False, tag

        # Instant stem selection at 0 ms switch cost
        if focus_mode == AudioFocus.VOICE_ONLY:
            stem_44k = voc_44k
        elif focus_mode == AudioFocus.MUSIC_ONLY:
            mid = 0.5 * (inst_44k[:, 0] + inst_44k[:, 1])
            side = 0.5 * (inst_44k[:, 0] - inst_44k[:, 1]) * 1.18
            stem_44k = np.empty_like(inst_44k)
            stem_44k[:, 0] = mid + side
            stem_44k[:, 1] = mid - side
        else:
            stem_44k = inst_44k

        np.nan_to_num(stem_44k, copy=False, nan=0.0, posinf=0.995, neginf=-0.995)
        np.clip(stem_44k, -1.0, 1.0, out=stem_44k)

        out = _resample_stereo(stem_44k, MODEL_SR, sample_rate)
        if out.shape[0] != in_frames:
            if out.shape[0] > in_frames:
                out = out[:in_frames]
            else:
                out = np.pad(out, ((0, in_frames - out.shape[0]), (0, 0)), mode="constant")

        if entering_ai and in_frames >= 16:
            fade_n = min(in_frames, max(16, int(sample_rate * 0.015)))
            ramp = _make_cosine_ramp(fade_n)[:, None]
            out[:fade_n] = stereo_block[:fade_n] * (1.0 - ramp) + out[:fade_n] * ramp

        self._emit_status("ai_live", "AI Live active on all apps (UVR-MDX-NET)")
        return np.ascontiguousarray(out, dtype=np.float32), True, "ai_live"

    def _run_model(self, chunk_2xN: np.ndarray, sess, input_name: str) -> np.ndarray:
        if self._infer_fn is not None:
            return self._infer_fn(chunk_2xN)
        spec_in = _stft_chunk(chunk_2xN)
        spec_out = sess.run(None, {input_name: spec_in})[0]
        return _istft_chunk(spec_out) * COMPENSATE

    def _worker_loop(self) -> None:
        sess = None
        input_name = ""
        while not self._stop_evt.is_set():
            with self._lock:
                active = self._active
                has_chunk = len(self._in_ring) >= CHUNK_SIZE
                if active and has_chunk:
                    gen = self._state_gen
                    mix_chunk = self._in_ring.pop(CHUNK_SIZE)
                else:
                    gen = self._state_gen
                    mix_chunk = None

            if not active or mix_chunk is None:
                self._data_evt.wait(timeout=0.08)
                self._data_evt.clear()
                continue

            try:
                # Fast silence skip: zero CPU / heat / fan noise when apps are paused
                rms = float(np.sqrt(np.mean(mix_chunk * mix_chunk)))
                if not np.isfinite(rms) or rms < _SILENCE_RMS_THRESH:
                    zeros = np.zeros_like(mix_chunk)
                    with self._lock:
                        if gen == self._state_gen and self._active:
                            self._inst_ring.push(zeros)
                            self._voc_ring.push(zeros)
                            self._prev_inst_tail = None
                            self._prev_voc_tail = None
                            self._last_rtf = 0.0
                    continue

                if self._infer_fn is None and sess is None:
                    self._emit_status("ai_downloading" if not is_model_ready() else "ai_buffering", "Loading AI Stem Engine...")
                    mpath = ensure_model_downloaded(cancel_evt=self._stop_evt)
                    sess = _get_session(mpath)
                    input_name = sess.get_inputs()[0].name

                t0 = time.perf_counter()
                inst_2xN = self._run_model(mix_chunk.T, sess, input_name)
                elapsed = time.perf_counter() - t0

                inst_chunk = inst_2xN.T.astype(np.float32, copy=False)
                np.nan_to_num(inst_chunk, copy=False, nan=0.0, posinf=0.995, neginf=-0.995)
                np.clip(inst_chunk, -1.0, 1.0, out=inst_chunk)
                voc_chunk = np.clip(mix_chunk - inst_chunk, -1.0, 1.0).astype(np.float32, copy=False)

                # Smooth seam crossfade with previous chunk tail
                with self._lock:
                    if gen != self._state_gen or not self._active:
                        continue
                    if self._prev_inst_tail is not None and inst_chunk.shape[0] >= _SEAM_FADE:
                        inst_chunk[:_SEAM_FADE] = (
                            self._prev_inst_tail * (1.0 - _SEAM_RAMP) + inst_chunk[:_SEAM_FADE] * _SEAM_RAMP
                        )
                    if self._prev_voc_tail is not None and voc_chunk.shape[0] >= _SEAM_FADE:
                        voc_chunk[:_SEAM_FADE] = (
                            self._prev_voc_tail * (1.0 - _SEAM_RAMP) + voc_chunk[:_SEAM_FADE] * _SEAM_RAMP
                        )
                    self._prev_inst_tail = inst_chunk[-_SEAM_FADE:].copy()
                    self._prev_voc_tail = voc_chunk[-_SEAM_FADE:].copy()

                    self._inst_ring.push(inst_chunk)
                    self._voc_ring.push(voc_chunk)
                    self._last_rtf = elapsed / (CHUNK_SIZE / float(MODEL_SR))
                    self._chunks_done += 1
                    self._consec_errors = 0
            except Exception as exc:
                self._consec_errors += 1
                LOGGER.warning("Live AI worker error (#%d): %s", self._consec_errors, exc)
                if self._stop_evt.is_set():
                    return
                if self._consec_errors >= 3:
                    # Cool down safely for 15s while falling back to live 2048-pt STFT
                    self._backoff_until = time.monotonic() + 15.0
                    self._consec_errors = 0
                    self._emit_status("ai_fallback", f"AI paused temporarily ({exc}) — STFT active")
                    self._stop_evt.wait(1.0)
                else:
                    self._stop_evt.wait(0.25)
