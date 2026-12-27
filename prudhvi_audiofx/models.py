from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import Enum
from typing import List


def finite_or_default(value: float, fallback: float = 0.0) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return fallback
    return f if math.isfinite(f) else fallback


def clamp(value: float, lo: float, hi: float, fallback: float | None = None) -> float:
    fb = lo if fallback is None else fallback
    v = finite_or_default(value, fb)
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


class AppTheme(Enum):
    PURPLE = ("Violet", "#7C3AED", "#DB2777", "#C4B5FD", "#24153D")
    BLUE = ("Cyan", "#0284C7", "#4F46E5", "#7DD3FC", "#10243C")
    GREEN = ("Emerald", "#059669", "#0891B2", "#6EE7B7", "#0D2B27")
    SUNSET = ("Sunset", "#EA580C", "#DC2626", "#FDBA74", "#321712")
    SLATE = ("Titanium", "#475569", "#334155", "#E2E8F0", "#1E2433")

    def __init__(self, label: str, primary: str, secondary: str, on_dark_text: str, container: str):
        self.label = label
        self.primary = primary
        self.secondary = secondary
        self.on_dark_text = on_dark_text
        self.container = container


class EngineMode(Enum):
    PLAYER = ("Studio Player", "Zero-echo playback for MP3, WAV, FLAC, M4A & OGG with real-time DSP")
    SYSTEM_CAPTURE = ("System Capture", "Live Windows WASAPI loopback capture from Spotify, YouTube & games")

    def __init__(self, label: str, description: str):
        self.label = label
        self.description = description


class ReverbMode(Enum):
    OFF = (0, "Off", 0.0, 0.50, 0.50)
    SMALL_ROOM = (1, "Room", 0.52, 0.45, 0.65)
    MEDIUM_HALL = (2, "Hall", 0.72, 0.38, 0.90)
    LARGE_HALL = (3, "Cathedral", 0.84, 0.48, 1.15)
    PLATE = (4, "Plate", 0.68, 0.25, 0.78)

    def __init__(self, id_val: int, label: str, feedback: float, damping: float, room_scale: float):
        self.id_val = id_val
        self.label = label
        self.feedback = feedback
        self.damping = damping
        self.room_scale = room_scale


class AudioFocus(Enum):
    FULL = (0, "Full Mix", "Original balanced audio")
    MUSIC_ONLY = (3, "Only Music", "Warm music bed, softens lead vocals")
    INSTRUMENTS_ONLY = (2, "Only Instruments", "Removes center vocals (karaoke)")
    VOICE_ONLY = (1, "Only Voice", "Isolates center vocals & speech")

    def __init__(self, id_val: int, label: str, description: str):
        self.id_val = id_val
        self.label = label
        self.description = description


class PresetCategory(Enum):
    ALL = "All"
    VIBES = "Vibes"
    SPATIAL = "Spatial"
    GENRE = "Genre"
    ESSENTIALS = "Essentials"


@dataclass(frozen=True)
class OmniPreset:
    name: str
    tagline: str
    category: PresetCategory
    bass_db: float
    mid_db: float
    treble_db: float
    surround_3d: int
    eight_d: bool = False
    eight_d_rate: float = 0.25
    loudness_boost_mb: int = 0
    reverb_mode: ReverbMode = ReverbMode.OFF
    reverb_amount: float = 0.0
    playback_speed: float = 1.0


@dataclass(frozen=True)
class OmniFxState:
    enabled: bool = True
    selected_preset: str = "Slowed + Reverb"
    bass_db: float = 6.0
    mid_db: float = 1.0
    treble_db: float = -2.0
    surround_3d: int = 650
    eight_d: bool = False
    eight_d_rate: float = 0.25
    loudness_boost_mb: int = 200
    reverb_mode: ReverbMode = ReverbMode.LARGE_HALL
    reverb_amount: float = 0.72
    playback_speed: float = 0.84
    master_volume: float = 0.92
    theme: AppTheme = AppTheme.PURPLE
    engine_mode: EngineMode = EngineMode.PLAYER
    loop_track: bool = True
    capture_device_name: str = ""
    output_device_name: str = ""
    auto_route_all_apps: bool = True
    focus_mode: AudioFocus = AudioFocus.FULL
    live_ai_enabled: bool = True
    close_to_tray: bool = False
    always_on_top: bool = False
    window_width: int = 1100
    window_height: int = 760
    window_maximized: bool = False

    def apply_preset(self, preset: OmniPreset) -> OmniFxState:
        return replace(
            self,
            selected_preset=preset.name,
            bass_db=preset.bass_db,
            mid_db=preset.mid_db,
            treble_db=preset.treble_db,
            surround_3d=preset.surround_3d,
            eight_d=preset.eight_d,
            eight_d_rate=preset.eight_d_rate,
            loudness_boost_mb=preset.loudness_boost_mb,
            reverb_mode=preset.reverb_mode,
            reverb_amount=preset.reverb_amount,
            playback_speed=preset.playback_speed,
        ).sanitized()

    def sanitized(self) -> OmniFxState:
        preset_name = (self.selected_preset or "").strip() or "Custom"
        theme = self.theme if isinstance(self.theme, AppTheme) else AppTheme.PURPLE
        reverb_mode = self.reverb_mode if isinstance(self.reverb_mode, ReverbMode) else ReverbMode.OFF
        engine_mode = self.engine_mode if isinstance(self.engine_mode, EngineMode) else EngineMode.PLAYER
        focus_mode = self.focus_mode if isinstance(self.focus_mode, AudioFocus) else AudioFocus.FULL
        return OmniFxState(
            enabled=bool(self.enabled),
            selected_preset=preset_name,
            bass_db=clamp(self.bass_db, -12.0, 15.0, 0.0),
            mid_db=clamp(self.mid_db, -12.0, 12.0, 0.0),
            treble_db=clamp(self.treble_db, -12.0, 12.0, 0.0),
            surround_3d=int(clamp(self.surround_3d, 0, 1000, 0)),
            eight_d=bool(self.eight_d),
            eight_d_rate=clamp(self.eight_d_rate, 0.1, 1.5, 0.25),
            loudness_boost_mb=int(clamp(self.loudness_boost_mb, 0, 1500, 0)),
            reverb_mode=reverb_mode,
            reverb_amount=clamp(self.reverb_amount, 0.0, 1.0, 0.0),
            playback_speed=clamp(self.playback_speed, 0.65, 1.35, 1.0),
            master_volume=clamp(self.master_volume, 0.0, 1.5, 0.92),
            theme=theme,
            engine_mode=engine_mode,
            loop_track=bool(self.loop_track),
            capture_device_name=str(self.capture_device_name or ""),
            output_device_name=str(self.output_device_name or ""),
            auto_route_all_apps=bool(self.auto_route_all_apps),
            focus_mode=focus_mode,
            live_ai_enabled=bool(self.live_ai_enabled),
            close_to_tray=bool(self.close_to_tray),
            always_on_top=bool(self.always_on_top),
            window_width=int(clamp(self.window_width, 800, 3840, 1100)),
            window_height=int(clamp(self.window_height, 560, 2160, 760)),
            window_maximized=bool(self.window_maximized),
        )


OMNI_PRESETS: List[OmniPreset] = [
    OmniPreset("Flat", "Pure studio reference", PresetCategory.ESSENTIALS, 0, 0, 0, 0),
    OmniPreset(
        "Slowed + Reverb", "0.84x • Cathedral wash", PresetCategory.VIBES,
        6, 1, -2, 650, loudness_boost_mb=200,
        reverb_mode=ReverbMode.LARGE_HALL, reverb_amount=0.72, playback_speed=0.84,
    ),
    OmniPreset(
        "Ultra Slowed", "0.74x • Deep midnight drift", PresetCategory.VIBES,
        9, 0, -4, 800, loudness_boost_mb=250,
        reverb_mode=ReverbMode.LARGE_HALL, reverb_amount=0.85, playback_speed=0.74,
    ),
    OmniPreset(
        "Nightcore", "1.22x • Bright sped-up pop", PresetCategory.VIBES,
        3, 2, 6, 350, loudness_boost_mb=300,
        reverb_mode=ReverbMode.SMALL_ROOM, reverb_amount=0.15, playback_speed=1.22,
    ),
    OmniPreset(
        "Lo-Fi Chill", "0.94x • Warm mellow room", PresetCategory.VIBES,
        5, 1, -6, 400, loudness_boost_mb=100,
        reverb_mode=ReverbMode.SMALL_ROOM, reverb_amount=0.40, playback_speed=0.94,
    ),
    OmniPreset(
        "Late Night", "0.98x • Soft warm comfort", PresetCategory.VIBES,
        4, 2, -3, 300, loudness_boost_mb=150,
        reverb_mode=ReverbMode.SMALL_ROOM, reverb_amount=0.25, playback_speed=0.98,
    ),
    OmniPreset(
        "Deep Reverb", "Wide echoing cathedral", PresetCategory.SPATIAL,
        3, 1, 2, 850, loudness_boost_mb=200,
        reverb_mode=ReverbMode.LARGE_HALL, reverb_amount=0.78, playback_speed=1.0,
    ),
    OmniPreset(
        "8D Orbit", "Rotating 360° soundfield", PresetCategory.SPATIAL,
        4, 1, 3, 750, eight_d=True, eight_d_rate=0.35, loudness_boost_mb=250,
        reverb_mode=ReverbMode.MEDIUM_HALL, reverb_amount=0.35,
    ),
    OmniPreset(
        "3D Theater", "Cinematic wide stage", PresetCategory.SPATIAL,
        6, 2, 4, 950, loudness_boost_mb=350,
        reverb_mode=ReverbMode.MEDIUM_HALL, reverb_amount=0.45,
    ),
    OmniPreset(
        "Bass Boost", "Deep punchy sub-lows", PresetCategory.GENRE,
        11, -1, 2, 250, loudness_boost_mb=450,
    ),
    OmniPreset(
        "Club Bass", "Heavy EDM party energy", PresetCategory.GENRE,
        13, 1, 6, 550, loudness_boost_mb=950,
        reverb_mode=ReverbMode.PLATE, reverb_amount=0.30,
    ),
    OmniPreset(
        "Electronic", "Tight synth V-curve", PresetCategory.GENRE,
        9, -2, 7, 600, loudness_boost_mb=500,
        reverb_mode=ReverbMode.PLATE, reverb_amount=0.25,
    ),
    OmniPreset(
        "Acoustic", "Natural strings & warmth", PresetCategory.GENRE,
        3, 3, 5, 300, loudness_boost_mb=100,
        reverb_mode=ReverbMode.SMALL_ROOM, reverb_amount=0.22,
    ),
    OmniPreset(
        "Vocal Clear", "Crisp voice & podcasts", PresetCategory.ESSENTIALS,
        -3, 7, 4, 150, loudness_boost_mb=250,
    ),
]


def default_state() -> OmniFxState:
    return OmniFxState().sanitized()


# Obsidian Studio Palette (exact match to Android Color.kt)
STUDIO_BG = "#06070D"
STUDIO_BG_DEEP = "#0B0D18"
STUDIO_SURFACE = "#111424"
STUDIO_SURFACE_ELEVATED = "#191D33"
STUDIO_BORDER = "rgba(255, 255, 255, 0.10)"
STUDIO_BORDER_STRONG = "rgba(255, 255, 255, 0.18)"
STUDIO_TEXT_PRIMARY = "#F5F7FF"
STUDIO_TEXT_SECONDARY = "#B0B8D4"
STATUS_LIVE = "#4ADE80"
STATUS_WARN = "#FBBF24"
STATUS_ERROR = "#F87171"
