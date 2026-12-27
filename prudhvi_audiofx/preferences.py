from __future__ import annotations

import json
import logging
import os
import tempfile
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .models import AppTheme, AudioFocus, EngineMode, OmniFxState, ReverbMode, default_state

_LOGGER_CONFIGURED = False


def config_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".config"
    return base / "PrudhviAudioFx"


def settings_path() -> Path:
    return config_dir() / "settings.json"


def log_path() -> Path:
    return config_dir() / "app.log"


def setup_logging() -> logging.Logger:
    global _LOGGER_CONFIGURED
    logger = logging.getLogger("PrudhviAudioFx")
    if _LOGGER_CONFIGURED:
        return logger
    logger.setLevel(logging.INFO)
    try:
        d = config_dir()
        d.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            str(log_path()),
            maxBytes=512 * 1024,
            backupCount=1,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(threadName)s: %(message)s")
        )
        logger.addHandler(handler)
    except Exception:
        pass
    _LOGGER_CONFIGURED = True
    return logger


def _safe_enum(enum_cls, name, fallback):
    try:
        return enum_cls[str(name)]
    except Exception:
        return fallback


def _safe_bool(value, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off", ""):
            return False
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
            enabled=_safe_bool(raw.get("enabled"), True),
            selected_preset=str(raw.get("selected_preset", "Slowed + Reverb") or "Slowed + Reverb"),
            bass_db=raw.get("bass_db", 6.0),
            mid_db=raw.get("mid_db", 1.0),
            treble_db=raw.get("treble_db", -2.0),
            surround_3d=raw.get("surround_3d", 650),
            eight_d=_safe_bool(raw.get("eight_d"), False),
            eight_d_rate=raw.get("eight_d_rate", 0.25),
            loudness_boost_mb=raw.get("loudness_boost_mb", 200),
            reverb_mode=_safe_enum(ReverbMode, raw.get("reverb_mode"), ReverbMode.LARGE_HALL),
            reverb_amount=raw.get("reverb_amount", 0.72),
            playback_speed=raw.get("playback_speed", 0.84),
            master_volume=raw.get("master_volume", 0.92),
            theme=_safe_enum(AppTheme, raw.get("theme"), AppTheme.PURPLE),
            engine_mode=_safe_enum(EngineMode, raw.get("engine_mode"), EngineMode.PLAYER),
            loop_track=_safe_bool(raw.get("loop_track"), True),
            capture_device_name=str(raw.get("capture_device_name") or ""),
            output_device_name=str(raw.get("output_device_name") or ""),
            auto_route_all_apps=_safe_bool(raw.get("auto_route_all_apps"), True),
            focus_mode=_safe_enum(AudioFocus, raw.get("focus_mode"), AudioFocus.FULL),
            live_ai_enabled=_safe_bool(raw.get("live_ai_enabled"), True),
            close_to_tray=_safe_bool(raw.get("close_to_tray"), False),
            always_on_top=_safe_bool(raw.get("always_on_top"), False),
            window_width=raw.get("window_width", 1100),
            window_height=raw.get("window_height", 760),
            window_maximized=_safe_bool(raw.get("window_maximized"), False),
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
            "bass_db": round(safe.bass_db, 4),
            "mid_db": round(safe.mid_db, 4),
            "treble_db": round(safe.treble_db, 4),
            "surround_3d": safe.surround_3d,
            "eight_d": safe.eight_d,
            "eight_d_rate": round(safe.eight_d_rate, 4),
            "loudness_boost_mb": safe.loudness_boost_mb,
            "reverb_mode": safe.reverb_mode.name,
            "reverb_amount": round(safe.reverb_amount, 4),
            "playback_speed": round(safe.playback_speed, 4),
            "master_volume": round(safe.master_volume, 4),
            "theme": safe.theme.name,
            "engine_mode": safe.engine_mode.name,
            "loop_track": safe.loop_track,
            "capture_device_name": safe.capture_device_name,
            "output_device_name": safe.output_device_name,
            "auto_route_all_apps": safe.auto_route_all_apps,
            "focus_mode": safe.focus_mode.name,
            "live_ai_enabled": safe.live_ai_enabled,
            "close_to_tray": safe.close_to_tray,
            "always_on_top": safe.always_on_top,
            "window_width": safe.window_width,
            "window_height": safe.window_height,
            "window_maximized": safe.window_maximized,
        }
        data = json.dumps(payload, indent=2, allow_nan=False)
        fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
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
