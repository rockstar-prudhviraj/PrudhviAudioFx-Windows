from __future__ import annotations

import atexit
import ctypes
import json
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Iterable, Optional, Tuple

from .preferences import config_dir

LOGGER = logging.getLogger("PrudhviAudioFx")

# Virtual cable / sink detection keywords ranked best -> fallback
_VIRTUAL_PRIORITY: Tuple[Tuple[str, int], ...] = (
    ("cable input", 100),
    ("vb-audio", 98),
    ("vb-cable", 98),
    ("virtual audio cable", 96),
    ("voicemeeter", 92),
    ("hi-fi cable", 90),
    ("virtual cable", 88),
    ("blackhole", 86),
    ("wave link", 82),
    ("sonar", 80),
    ("steam streaming speakers", 72),
    ("voice changer virtual audio device", 70),
    ("virtual audio", 65),
    ("voicemod", 60),
    ("virtual", 50),
)

# Keywords that indicate a virtual endpoint we should avoid picking as the default all-apps sink
_VIRTUAL_AVOID = ("microphone", "mic ", "aux ", "line in")

_ROUTE_LOCK = threading.Lock()
_LIB = None
_LIB_TRIED = False
_ATEXIT_REGISTERED = False


def restore_journal_path() -> Path:
    return config_dir() / "restore_audio.json"


def normalize_device_name(name: str) -> str:
    clean = (name or "").strip().lower()
    if clean.endswith("[loopback]"):
        clean = clean[: -len("[loopback]")].strip()
    return clean


def virtual_device_score(name: str) -> int:
    """Return >0 if name looks like a virtual audio playback device (higher = cleaner sink)."""
    norm = normalize_device_name(name)
    if not norm:
        return 0
    best = 0
    for kw, score in _VIRTUAL_PRIORITY:
        if kw in norm:
            best = max(best, score)
    if best == 0:
        return 0
    for avoid in _VIRTUAL_AVOID:
        if avoid in norm:
            best = max(5, best - 55)
    return best


def is_virtual_audio_device(name: str) -> bool:
    return virtual_device_score(name) > 0


def pick_best_all_apps_pair(loopbacks: Iterable, outputs: Iterable) -> Tuple[Optional[object], Optional[object]]:
    """Select the cleanest (virtual_loopback, real_output) pair for zero-echo all-apps FX.

    Returns (loopback_info, output_info); either element can be None if unavailable.
    """
    lb_list = list(loopbacks)
    out_list = list(outputs)
    if not lb_list or not out_list:
        return None, None

    # Prefer a physical (non-virtual) default output, else highest-priority physical output
    real_outs = [o for o in out_list if not is_virtual_audio_device(o.name)]
    chosen_out = None
    if real_outs:
        chosen_out = next((o for o in real_outs if getattr(o, "is_default", False)), real_outs[0])
    else:
        chosen_out = next((o for o in out_list if getattr(o, "is_default", False)), out_list[0])

    out_norm = normalize_device_name(chosen_out.name)
    candidates = [
        lb for lb in lb_list
        if normalize_device_name(lb.name) != out_norm
    ]
    if not candidates:
        return None, chosen_out

    virtual_lbs = sorted(
        (lb for lb in candidates if is_virtual_audio_device(lb.name)),
        key=lambda d: virtual_device_score(d.name),
        reverse=True,
    )
    if virtual_lbs:
        return virtual_lbs[0], chosen_out

    return None, chosen_out


def _find_route_dll() -> Optional[Path]:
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


def _get_lib():
    global _LIB, _LIB_TRIED
    if _LIB_TRIED:
        return _LIB
    _LIB_TRIED = True
    if sys.platform != "win32":
        return None
    dll_path = _find_route_dll()
    if dll_path is None:
        return None
    try:
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(dll_path.parent))
            except OSError:
                pass
        lib = ctypes.CDLL(str(dll_path))
        lib.paf_get_default_render_id.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
        lib.paf_get_default_render_id.restype = ctypes.c_int

        lib.paf_get_render_name_by_id.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        lib.paf_get_render_name_by_id.restype = ctypes.c_int

        lib.paf_find_render_id_by_name.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        lib.paf_find_render_id_by_name.restype = ctypes.c_int

        lib.paf_set_default_render_id.argtypes = [ctypes.c_wchar_p]
        lib.paf_set_default_render_id.restype = ctypes.c_int
        _LIB = lib
    except Exception as exc:
        LOGGER.warning("Windows routing helpers unavailable: %s", exc)
        _LIB = None
    return _LIB


def routing_available() -> bool:
    return _get_lib() is not None


def get_default_render_id() -> Optional[str]:
    lib = _get_lib()
    if lib is None:
        return None
    buf = ctypes.create_unicode_buffer(512)
    rc = lib.paf_get_default_render_id(buf, len(buf))
    return buf.value if rc == 0 and buf.value else None


def get_render_name_by_id(device_id: str) -> Optional[str]:
    lib = _get_lib()
    if lib is None or not device_id:
        return None
    buf = ctypes.create_unicode_buffer(512)
    rc = lib.paf_get_render_name_by_id(device_id, buf, len(buf))
    return buf.value if rc == 0 and buf.value else None


def find_render_id_by_name(device_name: str) -> Optional[str]:
    lib = _get_lib()
    if lib is None or not device_name:
        return None
    buf = ctypes.create_unicode_buffer(512)
    rc = lib.paf_find_render_id_by_name(device_name, buf, len(buf))
    return buf.value if rc == 0 and buf.value else None


def set_default_render_id(device_id: str) -> bool:
    lib = _get_lib()
    if lib is None or not device_id:
        return False
    return lib.paf_set_default_render_id(device_id) == 0


def _write_journal(data: dict) -> None:
    target = restore_journal_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, indent=2)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _clear_journal() -> None:
    try:
        p = restore_journal_path()
        if p.exists():
            p.unlink()
    except OSError:
        pass


def _ensure_atexit() -> None:
    global _ATEXIT_REGISTERED
    if not _ATEXIT_REGISTERED:
        _ATEXIT_REGISTERED = True
        atexit.register(restore_default_output)


def activate_all_apps_routing(virtual_loopback_name: str, real_output_name: str) -> Tuple[bool, str]:
    """Safely switch Windows default playback device to virtual_loopback_name so all apps flow through it.

    Saves the previous default device ID to disk BEFORE switching so it is always restored on stop,
    app close, crash, or next startup.
    """
    with _ROUTE_LOCK:
        if not routing_available():
            return False, "Windows Core Audio router unavailable"

        virt_norm = normalize_device_name(virtual_loopback_name)
        real_norm = normalize_device_name(real_output_name)
        if not virt_norm or virt_norm == real_norm:
            return False, "Virtual input and output device must be different"

        virt_id = find_render_id_by_name(virtual_loopback_name)
        if not virt_id:
            return False, f"Could not find Windows playback endpoint for {virtual_loopback_name}"

        cur_id = get_default_render_id()
        if not cur_id:
            return False, "Could not query current Windows default playback device"

        if cur_id.lower() == virt_id.lower():
            # Already routed to the virtual sink (check if a journal already holds the real device)
            if not restore_journal_path().exists():
                real_id = find_render_id_by_name(real_output_name)
                if real_id and real_id.lower() != virt_id.lower():
                    _write_journal({
                        "original_id": real_id,
                        "original_name": real_output_name,
                        "virtual_id": virt_id,
                        "virtual_name": virtual_loopback_name,
                    })
                    _ensure_atexit()
            return True, f"All apps routed to {normalize_device_name(virtual_loopback_name)}"

        cur_name = get_render_name_by_id(cur_id) or real_output_name
        # Prefer restoring the real output device if current default somehow points to a virtual sink
        orig_id = cur_id
        orig_name = cur_name
        if is_virtual_audio_device(cur_name) and not is_virtual_audio_device(real_output_name):
            real_id = find_render_id_by_name(real_output_name)
            if real_id:
                orig_id = real_id
                orig_name = real_output_name

        _write_journal({
            "original_id": orig_id,
            "original_name": orig_name,
            "virtual_id": virt_id,
            "virtual_name": virtual_loopback_name,
        })
        _ensure_atexit()

        if not set_default_render_id(virt_id):
            _clear_journal()
            return False, "Windows rejected default playback device switch"

        LOGGER.info("Auto-routed Windows default output: '%s' -> '%s'", orig_name, virtual_loopback_name)
        return True, f"All apps routed to {virtual_loopback_name}"


def restore_default_output() -> Optional[str]:
    """Restore Windows default playback device from restore_audio.json if active.

    Returns the restored device name, or None if nothing needed restoring.
    """
    with _ROUTE_LOCK:
        target = restore_journal_path()
        if not target.exists():
            return None
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            _clear_journal()
            return None

        orig_id = str(data.get("original_id") or "")
        orig_name = str(data.get("original_name") or "previous speakers")
        if orig_id and routing_available():
            if set_default_render_id(orig_id):
                LOGGER.info("Restored Windows default output to '%s'", orig_name)
                _clear_journal()
                return orig_name
            # Fallback lookup by friendly name if device GUID changed across driver update
            fallback_id = find_render_id_by_name(orig_name)
            if fallback_id and set_default_render_id(fallback_id):
                LOGGER.info("Restored Windows default output by name to '%s'", orig_name)
                _clear_journal()
                return orig_name
            LOGGER.warning("Could not restore Windows default output '%s' (%s)", orig_name, orig_id)
            virtual_id = str(data.get("virtual_id") or "")
            cur_id = get_default_render_id() or ""
            # Only keep journal if Windows is still stuck pointing at the virtual sink (so next startup retries).
            if virtual_id and cur_id.lower() == virtual_id.lower():
                return None
            _clear_journal()
            return None
        _clear_journal()
        return None
