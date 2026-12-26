from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .models import AppTheme, EngineMode, OmniFxState, ReverbMode, default_state


def _config_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / "PrudhviAudioFx"


def settings_path() -> Path:
    return _config_dir() / "settings.json"


def _safe_enum(enum_cls, name, fallback):
    try:
        return enum_cls[str(name)]
    except Exception:
        return fallback


def load_state(path: Path | None = None) -> OmniFxState:
    target = path or settings_path()
    try:
        if not target.exists():
            return default_state()
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default_state()
        return OmniFxState(
            enabled=raw.get("enabled", True),
            selected_preset=raw.get("selected_preset", "Slowed + Reverb"),
            bass_db=raw.get("bass_db", 6.0),
            mid_db=raw.get("mid_db", 1.0),
            treble_db=raw.get("treble_db", -2.0),
            surround_3d=raw.get("surround_3d", 650),
            eight_d=raw.get("eight_d", False),
            eight_d_rate=raw.get("eight_d_rate", 0.25),
            loudness_boost_mb=raw.get("loudness_boost_mb", 200),
            reverb_mode=_safe_enum(ReverbMode, raw.get("reverb_mode"), ReverbMode.LARGE_HALL),
            reverb_amount=raw.get("reverb_amount", 0.72),
            playback_speed=raw.get("playback_speed", 0.84),
            master_volume=raw.get("master_volume", 0.92),
            theme=_safe_enum(AppTheme, raw.get("theme"), AppTheme.PURPLE),
            engine_mode=_safe_enum(EngineMode, raw.get("engine_mode"), EngineMode.PLAYER),
            loop_track=raw.get("loop_track", True),
            capture_device_name=raw.get("capture_device_name", ""),
            output_device_name=raw.get("output_device_name", ""),
        ).sanitized()
    except Exception:
        return default_state()


def save_state(state: OmniFxState, path: Path | None = None) -> bool:
    safe = state.sanitized()
    target = path or settings_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "enabled": safe.enabled,
            "selected_preset": safe.selected_preset,
            "bass_db": safe.bass_db,
            "mid_db": safe.mid_db,
            "treble_db": safe.treble_db,
            "surround_3d": safe.surround_3d,
            "eight_d": safe.eight_d,
            "eight_d_rate": safe.eight_d_rate,
            "loudness_boost_mb": safe.loudness_boost_mb,
            "reverb_mode": safe.reverb_mode.name,
            "reverb_amount": safe.reverb_amount,
            "playback_speed": safe.playback_speed,
            "master_volume": safe.master_volume,
            "theme": safe.theme.name,
            "engine_mode": safe.engine_mode.name,
            "loop_track": safe.loop_track,
            "capture_device_name": safe.capture_device_name,
            "output_device_name": safe.output_device_name,
        }
        data = json.dumps(payload, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return True
    except Exception:
        return False
