from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
import urllib.request
from pathlib import Path
from typing import Callable, Optional, Tuple

import numpy as np

from .preferences import config_dir

LOGGER = logging.getLogger("PrudhviAudioFx")

MODEL_FILENAME = "UVR-MDX-NET-Inst_HQ_3.onnx"
MODEL_SHA256 = "317554B07FE1EA5279A77F2B1520A41EA4B93432560C4FFD08792C30FDDF9ADC"
MODEL_URL = "https://huggingface.co/Blane187/all_public_uvr_models/resolve/main/UVR-MDX-NET-Inst_HQ_3.onnx"
MODEL_URLS = (
    MODEL_URL,
    "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Inst_HQ_3.onnx",
)

# Exact UVR-MDX-NET-Inst_HQ_3 parameters
MODEL_SR = 44100
N_FFT = 6144
HOP_LENGTH = 1024
DIM_F = 3072
DIM_T = 256
CHUNK_SIZE = HOP_LENGTH * (DIM_T - 1)  # 261,120 samples (~5.92s at 44.1 kHz)
PAD = N_FFT // 2                       # 3,072 samples
COMPENSATE = 1.022

_ORT_SESSION_LOCK = threading.Lock()
_CACHED_SESSION = None
_CACHED_MODEL_PATH: Optional[str] = None

try:
    import onnxruntime as ort  # type: ignore
    ORT_AVAILABLE = True
except Exception:
    ort = None
    ORT_AVAILABLE = False


def models_dir() -> Path:
    return config_dir() / "models"


def model_path() -> Path:
    return models_dir() / MODEL_FILENAME


def is_model_ready() -> bool:
    p = model_path()
    return p.is_file() and p.stat().st_size > 40 * 1024 * 1024


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            blk = fh.read(1024 * 1024)
            if not blk:
                break
            h.update(blk)
    return h.hexdigest().upper()


def ensure_model_downloaded(
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_evt: Optional[threading.Event] = None,
) -> Path:
    target = model_path()
    if is_model_ready():
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        free_bytes = shutil.disk_usage(str(target.parent)).free
        min_bytes = 120 * 1024 * 1024
        if free_bytes < min_bytes:
            free_mb = free_bytes / (1024 * 1024)
            raise RuntimeError(f"Need at least 120 MB free disk space to download the AI model ({free_mb:.0f} MB available).")
    except OSError:
        pass
    tmp = target.with_suffix(".onnx.tmp")
    last_err: Optional[Exception] = None

    for url in MODEL_URLS:
        try:
            if progress_cb:
                progress_cb(2, "Downloading AI Stem Model (66 MB, one-time)...")
            req = urllib.request.Request(url, headers={"User-Agent": "PrudhviAudioFx/1.3.1"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                total = int(resp.headers.get("Content-Length", "0") or 0)
                done = 0
                h = hashlib.sha256()
                with tmp.open("wb") as out:
                    while True:
                        if cancel_evt and cancel_evt.is_set():
                            raise RuntimeError("Cancelled")
                        buf = resp.read(256 * 1024)
                        if not buf:
                            break
                        out.write(buf)
                        h.update(buf)
                        done += len(buf)
                        if progress_cb and total > 0:
                            pct = min(98, int((done / total) * 95))
                            mb = done / (1024 * 1024)
                            tot_mb = total / (1024 * 1024)
                            progress_cb(pct, f"Downloading AI Model: {mb:.1f} / {tot_mb:.1f} MB")
                actual = h.hexdigest().upper()
                if actual != MODEL_SHA256:
                    raise RuntimeError(f"Model checksum mismatch: {actual}")
            os.replace(tmp, target)
            if progress_cb:
                progress_cb(100, "AI Stem Model ready")
            return target
        except Exception as exc:
            last_err = exc
            LOGGER.warning("AI model download attempt failed (%s): %s", url, exc)
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            if cancel_evt and cancel_evt.is_set():
                raise
    raise RuntimeError(f"Could not download AI stem model: {last_err}")


def _get_session(mpath: Path):
    global _CACHED_SESSION, _CACHED_MODEL_PATH
    if not ORT_AVAILABLE or ort is None:
        raise RuntimeError("ONNX Runtime is not installed in this build.")
    with _ORT_SESSION_LOCK:
        key = str(mpath)
        if _CACHED_SESSION is not None and _CACHED_MODEL_PATH == key:
            return _CACHED_SESSION
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        cpu_n = os.cpu_count() or 4
        opts.intra_op_num_threads = max(1, min(8, cpu_n))
        opts.inter_op_num_threads = 1
        sess = ort.InferenceSession(key, sess_options=opts, providers=["CPUExecutionProvider"])
        _CACHED_SESSION = sess
        _CACHED_MODEL_PATH = key
        return sess


def _resample_stereo(pcm: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or pcm.shape[0] < 2:
        return np.ascontiguousarray(pcm, dtype=np.float32)
    out_len = max(2, int(round(pcm.shape[0] * (float(dst_sr) / float(src_sr)))))
    idx = np.linspace(0.0, float(pcm.shape[0] - 1), out_len, dtype=np.float64)
    i0 = np.floor(idx).astype(np.int64)
    i1 = np.minimum(i0 + 1, pcm.shape[0] - 1)
    frac = (idx - i0).astype(np.float32)[:, None]
    return np.ascontiguousarray(pcm[i0] * (1.0 - frac) + pcm[i1] * frac, dtype=np.float32)


_HANN_WIN = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
_HANN_WIN_SQ = (_HANN_WIN * _HANN_WIN).astype(np.float32)
_FRAME_OFFSETS = np.arange(DIM_T, dtype=np.int64)[:, None] * HOP_LENGTH + np.arange(N_FFT, dtype=np.int64)[None, :]


def _stft_chunk(chunk_2xN: np.ndarray) -> np.ndarray:
    """Compute centered STFT -> [1, 4, DIM_F, DIM_T] float32 ([ReL, ImL, ReR, ImR])."""
    padded = np.pad(chunk_2xN, ((0, 0), (PAD, PAD)), mode="reflect")
    spec = np.empty((1, 4, DIM_F, DIM_T), dtype=np.float32)
    for ch in range(2):
        frames = padded[ch][_FRAME_OFFSETS] * _HANN_WIN[None, :]  # (DIM_T, N_FFT)
        fft_res = np.fft.rfft(frames, axis=1)[:, :DIM_F].T        # (DIM_F, DIM_T)
        spec[0, ch * 2, :, :] = fft_res.real
        spec[0, ch * 2 + 1, :, :] = fft_res.imag
    return spec


_ISTFT_OUT_LEN = CHUNK_SIZE + 2 * PAD
_ISTFT_NORM_FULL = np.zeros(_ISTFT_OUT_LEN, dtype=np.float32)
for _t_idx in range(DIM_T):
    _s_idx = _t_idx * HOP_LENGTH
    _ISTFT_NORM_FULL[_s_idx : _s_idx + N_FFT] += _HANN_WIN_SQ
_ISTFT_NORM_SLICE = np.maximum(_ISTFT_NORM_FULL[PAD : PAD + CHUNK_SIZE], 1.0e-8)


def _istft_chunk(spec_1x4xFxT: np.ndarray) -> np.ndarray:
    """Invert [1, 4, DIM_F, DIM_T] float32 -> (2, CHUNK_SIZE) float32."""
    out = np.zeros((2, CHUNK_SIZE), dtype=np.float32)
    full_bins = N_FFT // 2 + 1
    for ch in range(2):
        re = spec_1x4xFxT[0, ch * 2, :, :]
        im = spec_1x4xFxT[0, ch * 2 + 1, :, :]
        c_full = np.zeros((DIM_T, full_bins), dtype=np.complex64)
        c_full[:, :DIM_F] = (re + 1j * im).T
        frames = np.fft.irfft(c_full, n=N_FFT, axis=1).astype(np.float32) * _HANN_WIN[None, :]
        y = np.zeros(_ISTFT_OUT_LEN, dtype=np.float32)
        for t in range(DIM_T):
            s = t * HOP_LENGTH
            y[s : s + N_FFT] += frames[t]
        out[ch] = y[PAD : PAD + CHUNK_SIZE] / _ISTFT_NORM_SLICE
    return out


def separate_stems(
    pcm_stereo: np.ndarray,
    sample_rate: int,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    cancel_evt: Optional[threading.Event] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Separate stereo float32 PCM (frames, 2) into (instrumental, vocals) via UVR-MDX-NET ONNX."""
    if not ORT_AVAILABLE:
        raise RuntimeError("ONNX Runtime is unavailable — cannot run AI stem separation.")
    if pcm_stereo is None or pcm_stereo.ndim != 2 or pcm_stereo.shape[0] < 2:
        raise RuntimeError("No audio loaded to separate.")

    mpath = ensure_model_downloaded(progress_cb=progress_cb, cancel_evt=cancel_evt)
    if cancel_evt and cancel_evt.is_set():
        raise RuntimeError("Cancelled")

    if progress_cb:
        progress_cb(10, "Loading AI Stem Engine (UVR-MDX-NET)...")
    sess = _get_session(mpath)
    input_name = sess.get_inputs()[0].name

    orig_frames = pcm_stereo.shape[0]
    work = _resample_stereo(pcm_stereo, sample_rate, MODEL_SR)
    work_frames = work.shape[0]
    mix_2xN = work.T.astype(np.float32, copy=False)  # (2, work_frames)

    # Overlap-add chunks with smooth crossfade so joins are completely seamless
    step = int(CHUNK_SIZE * 0.75) if work_frames > CHUNK_SIZE else CHUNK_SIZE
    fade = CHUNK_SIZE - step
    starts = list(range(0, max(1, work_frames - 1), step))
    if starts[-1] + CHUNK_SIZE < work_frames:
        starts.append(work_frames - CHUNK_SIZE)
    elif len(starts) > 1 and starts[-1] >= work_frames - fade:
        starts = starts[:-1]

    inst_acc = np.zeros((2, work_frames), dtype=np.float32)
    weight_acc = np.zeros(work_frames, dtype=np.float32)
    chunk_win = np.ones(CHUNK_SIZE, dtype=np.float32)
    if len(starts) > 1 and fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        chunk_win[:fade] = ramp
        chunk_win[-fade:] = ramp[::-1]

    n_chunks = len(starts)
    for idx, st in enumerate(starts):
        if cancel_evt and cancel_evt.is_set():
            raise RuntimeError("Cancelled")
        end = min(work_frames, st + CHUNK_SIZE)
        seg = mix_2xN[:, st:end]
        valid = seg.shape[1]
        if valid < CHUNK_SIZE:
            seg = np.pad(seg, ((0, 0), (0, CHUNK_SIZE - valid)), mode="constant")

        spec_in = _stft_chunk(seg)
        spec_out = sess.run(None, {input_name: spec_in})[0]
        inst_chunk = _istft_chunk(spec_out) * COMPENSATE

        w = chunk_win[:valid].copy()
        if idx == 0:
            w[: min(fade, valid)] = 1.0
        if idx == n_chunks - 1:
            w[max(0, valid - fade) :] = 1.0

        inst_acc[:, st:end] += inst_chunk[:, :valid] * w[None, :]
        weight_acc[st:end] += w

        if progress_cb:
            pct = 12 + int(((idx + 1) / n_chunks) * 84)
            progress_cb(min(96, pct), f"AI Separating vocals & instruments... ({idx + 1}/{n_chunks})")

    weight_acc = np.maximum(weight_acc, 1.0e-8)
    inst_44k = (inst_acc / weight_acc[None, :]).T  # (work_frames, 2)
    np.nan_to_num(inst_44k, copy=False, nan=0.0, posinf=0.995, neginf=-0.995)
    np.clip(inst_44k, -1.0, 1.0, out=inst_44k)

    # Resample back to original track sample rate if needed
    inst_out = _resample_stereo(inst_44k, MODEL_SR, sample_rate)
    if inst_out.shape[0] != orig_frames:
        if inst_out.shape[0] > orig_frames:
            inst_out = inst_out[:orig_frames]
        else:
            inst_out = np.pad(inst_out, ((0, orig_frames - inst_out.shape[0]), (0, 0)), mode="constant")

    vocals_out = np.clip(pcm_stereo - inst_out, -1.0, 1.0)
    inst_out = np.ascontiguousarray(inst_out, dtype=np.float32)
    vocals_out = np.ascontiguousarray(vocals_out, dtype=np.float32)

    if progress_cb:
        progress_cb(100, "AI Stems Ready — switch Only Music / Only Instruments / Only Voice instantly!")
    return inst_out, vocals_out
