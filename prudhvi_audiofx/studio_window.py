from __future__ import annotations

import os
import webbrowser
from dataclasses import replace
from pathlib import Path
from typing import Dict, List

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import APP_EDITION, APP_NAME, APP_VERSION
from .assets import load_qt_icon
from .audio_engine import PYAUDIO_AVAILABLE, AudioEngine
from .models import (
    OMNI_PRESETS,
    STATUS_ERROR,
    STATUS_LIVE,
    STATUS_WARN,
    STUDIO_BG,
    STUDIO_BG_DEEP,
    STUDIO_SURFACE,
    STUDIO_SURFACE_ELEVATED,
    STUDIO_TEXT_PRIMARY,
    STUDIO_TEXT_SECONDARY,
    AppTheme,
    AudioFocus,
    EngineMode,
    OmniFxState,
    OmniPreset,
    PresetCategory,
    ReverbMode,
)
from .preferences import load_state, save_state
from .widgets import (
    EqCurveWidget,
    GlowPowerButton,
    LabeledSlider,
    PresetCard,
    SpatialRadarWidget,
    SpectrumVisualizer,
    StudioCard,
    make_metric_pill,
)

AUDIO_EXTENSIONS = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma", ".opus")


class ObsidianRootWidget(QWidget):
    """Paints the signature obsidian background + subtle top accent glow."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._theme = AppTheme.PURPLE

    def set_theme(self, theme: AppTheme) -> None:
        self._theme = theme
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(STUDIO_BG))
        grad = QRadialGradient(self.width() * 0.22, -40, max(420, self.width() * 0.55))
        c = QColor(self._theme.primary)
        c.setAlpha(60)
        grad.setColorAt(0.0, c)
        c2 = QColor(self._theme.secondary)
        c2.setAlpha(24)
        grad.setColorAt(0.45, c2)
        grad.setColorAt(1.0, QColor(STUDIO_BG_DEEP))
        p.fillRect(self.rect(), grad)


class StudioWindow(QMainWindow):
    def __init__(self, initial_state: OmniFxState | None = None, headless_capture: bool = False):
        super().__init__()
        self._headless_capture = headless_capture
        self._state: OmniFxState = (initial_state or load_state()).sanitized()
        self._active_category: PresetCategory = PresetCategory.ALL
        self._sleep_minutes: int = 0
        self._status_msg: str = "Ready — open any audio file, try Studio Demo, or start System Capture."
        self._status_level: str = "info"
        self._pos_sec: float = 0.0
        self._dur_sec: float = 0.0
        self._seeking: bool = False
        self._shutting_down: bool = False
        self._force_quit: bool = False
        self._tray_hint_shown: bool = False
        self._full_track_name: str = ""
        self._saved_capture_name: str = self._state.capture_device_name
        self._saved_output_name: str = self._state.output_device_name

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION} — {APP_EDITION}")
        self.setWindowIcon(load_qt_icon())
        self.setMinimumSize(800, 560)
        self._apply_saved_window_geometry()
        if self._state.always_on_top:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setAcceptDrops(True)

        self.engine = AudioEngine(self._state, self)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(250)
        self._save_timer.timeout.connect(self._flush_save)

        self._preset_cards: Dict[str, PresetCard] = {}
        self._category_btns: Dict[PresetCategory, QPushButton] = {}
        self._tab_btns: List[QPushButton] = []
        self._reverb_btns: Dict[ReverbMode, QPushButton] = {}
        self._speed_btns: Dict[float, QPushButton] = {}
        self._focus_btns_modes: Dict[AudioFocus, QPushButton] = {}
        self._focus_btns_mixer: Dict[AudioFocus, QPushButton] = {}
        self._theme_btns: Dict[AppTheme, QPushButton] = {}
        self._sleep_btns: Dict[int, QPushButton] = {}

        self._build_ui()
        self._connect_signals()
        self._setup_shortcuts()
        self._setup_tray()
        self._refresh_devices()
        self._apply_all_ui(immediate_save=False)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(45)
        self._anim_timer.timeout.connect(self._on_anim_tick)
        self._anim_timer.start()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self._root = ObsidianRootWidget(self)
        self.setCentralWidget(self._root)
        main = QVBoxLayout(self._root)
        main.setContentsMargins(22, 16, 22, 14)
        main.setSpacing(12)

        main.addLayout(self._build_header())
        main.addWidget(self._build_tab_bar())

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_modes_tab())
        self._stack.addWidget(self._build_mixer_tab())
        self._stack.addWidget(self._build_spatial_tab())
        self._stack.addWidget(self._build_system_tab())
        main.addWidget(self._stack, 1)

        main.addWidget(self._build_transport_bar())

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)

        logo = QLabel()
        logo.setPixmap(load_qt_icon().pixmap(42, 42))
        logo.setFixedSize(42, 42)
        row.addWidget(logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        t_row = QHBoxLayout()
        t_row.setSpacing(8)
        title = QLabel(APP_NAME)
        title.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 20px; font-weight: 800; background: transparent;")
        t_row.addWidget(title)
        self._ver_badge = QLabel(f"v{APP_VERSION} WIN")
        self._ver_badge.setStyleSheet(
            f"color: #FFFFFF; background: rgba(124,58,237,0.45); border: 1px solid rgba(255,255,255,0.18); "
            f"border-radius: 6px; padding: 2px 7px; font-size: 9px; font-weight: 800;"
        )
        t_row.addWidget(self._ver_badge)
        t_row.addStretch()
        title_col.addLayout(t_row)

        self._subtitle = QLabel("Universal Studio Audio FX • Native C DSP • WASAPI Loopback")
        self._subtitle.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; background: transparent;")
        title_col.addWidget(self._subtitle)
        row.addLayout(title_col)

        row.addStretch()

        self._status_pill = QLabel("●  READY")
        self._status_pill.setStyleSheet(
            f"color: {STUDIO_TEXT_SECONDARY}; background: rgba(255,255,255,0.07); "
            f"border: 1px solid rgba(255,255,255,0.12); border-radius: 12px; padding: 6px 12px; font-size: 10px; font-weight: 700;"
        )
        row.addWidget(self._status_pill)

        self._capture_quick_btn = QPushButton("⚡ Live Capture")
        self._capture_quick_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._capture_quick_btn.clicked.connect(self.engine.toggle_capture)
        row.addWidget(self._capture_quick_btn)

        self._power_btn = GlowPowerButton()
        self._power_btn.toggled.connect(self._toggle_power)
        row.addWidget(self._power_btn)

        # Compact in-app window controls (native OS frame remains active for drag/snap/resize)
        win_ctrl = QHBoxLayout()
        win_ctrl.setSpacing(4)
        self._btn_win_min = QPushButton("—")
        self._btn_win_min.setFixedSize(28, 28)
        self._btn_win_min.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_win_min.setToolTip("Minimize window to taskbar")
        self._btn_win_min.clicked.connect(self.showMinimized)

        self._btn_win_max = QPushButton("□")
        self._btn_win_max.setFixedSize(28, 28)
        self._btn_win_max.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_win_max.setToolTip("Maximize / Restore window")
        self._btn_win_max.clicked.connect(self._toggle_maximize)

        self._btn_win_resize = QPushButton("⤢")
        self._btn_win_resize.setFixedSize(28, 28)
        self._btn_win_resize.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_win_resize.setToolTip("Resize presets, Always on Top & Tray options")
        self._btn_win_resize.clicked.connect(self._show_resize_menu)

        self._btn_win_close = QPushButton("✕")
        self._btn_win_close.setFixedSize(28, 28)
        self._btn_win_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_win_close.setToolTip("Close window (minimizes to tray if enabled in System tab)")
        self._btn_win_close.clicked.connect(self.close)

        for wb in (self._btn_win_min, self._btn_win_max, self._btn_win_resize, self._btn_win_close):
            win_ctrl.addWidget(wb)
        row.addLayout(win_ctrl)
        return row

    def _build_tab_bar(self) -> QFrame:
        bar = QFrame()
        bar.setStyleSheet(
            f"QFrame {{ background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.09); border-radius: 14px; }}"
        )
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(5, 5, 5, 5)
        lay.setSpacing(6)

        labels = [
            ("◈  Modes", 0),
            ("≋  Mixer & Reverb", 1),
            ("◎  Spatial 3D / 8D", 2),
            ("⚙  System & Themes", 3),
        ]
        for text, idx in labels:
            btn = QPushButton(text)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(34)
            btn.clicked.connect(lambda _checked=False, i=idx: self.select_tab(i))
            self._tab_btns.append(btn)
            lay.addWidget(btn, 1)
        return bar

    def _wrap_scroll(self, content: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        content.setStyleSheet("background: transparent;")
        area.setWidget(content)
        return area

    # ---- TAB 1: MODES ----
    def _build_modes_tab(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 4, 4, 8)
        lay.setSpacing(12)

        # Hero Card
        self._hero_card = StudioCard(radius=20)
        hl = QVBoxLayout(self._hero_card)
        hl.setContentsMargins(20, 16, 20, 16)
        hl.setSpacing(12)

        top = QHBoxLayout()
        left_info = QVBoxLayout()
        left_info.setSpacing(3)
        self._hero_eyebrow = QLabel("ACTIVE SOUND PROFILE")
        self._hero_eyebrow.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 10px; font-weight: 700; letter-spacing: 1px; border: none; background: transparent;")
        self._hero_name = QLabel(self._state.selected_preset)
        self._hero_name.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 24px; font-weight: 800; border: none; background: transparent;")
        self._hero_tagline = QLabel("0.84x • Cathedral wash")
        self._hero_tagline.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 12px; border: none; background: transparent;")
        left_info.addWidget(self._hero_eyebrow)
        left_info.addWidget(self._hero_name)
        left_info.addWidget(self._hero_tagline)
        top.addLayout(left_info, 1)

        pills = QHBoxLayout()
        pills.setSpacing(8)
        self._pill_bass = make_metric_pill("BASS", "+6 dB", self._state.theme)
        self._pill_reverb = make_metric_pill("REVERB", "72%", self._state.theme)
        self._pill_speed = make_metric_pill("SPEED", "0.84x", self._state.theme)
        self._pill_spatial = make_metric_pill("3D / 8D", "65%", self._state.theme)
        for pl in (self._pill_bass, self._pill_reverb, self._pill_speed, self._pill_spatial):
            pills.addWidget(pl)
        top.addLayout(pills)
        hl.addLayout(top)

        self._spectrum = SpectrumVisualizer()
        hl.addWidget(self._spectrum)
        lay.addWidget(self._hero_card)

        # Audio Focus Bar (Only Music / Only Instruments / Only Voice + AI Separate)
        focus_card = StudioCard(radius=16)
        fl_outer = QVBoxLayout(focus_card)
        fl_outer.setContentsMargins(16, 10, 16, 10)
        fl_outer.setSpacing(6)
        fl = QHBoxLayout()
        fl.setSpacing(8)
        ft_wrap = QVBoxLayout()
        ft_wrap.setSpacing(1)
        eyebrow_row = QHBoxLayout()
        eyebrow_row.setSpacing(6)
        ft_lbl = QLabel("AUDIO FOCUS")
        ft_lbl.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 10px; font-weight: 800; letter-spacing: 1px; border: none; background: transparent;")
        self._stem_badge = QLabel("● AI LIVE READY" if self._state.live_ai_enabled else "● STFT LIVE")
        self._stem_badge.setStyleSheet(f"color: {STATUS_LIVE if self._state.live_ai_enabled else STUDIO_TEXT_SECONDARY}; font-size: 9px; font-weight: 800; border: none; background: transparent;")
        eyebrow_row.addWidget(ft_lbl)
        eyebrow_row.addWidget(self._stem_badge)
        self._btn_live_ai = QPushButton("AI Live: ON" if self._state.live_ai_enabled else "AI Live: OFF")
        self._btn_live_ai.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_live_ai.setFixedHeight(22)
        self._btn_live_ai.setToolTip(
            "ON: Studio UVR-MDX-NET neural AI on ALL live apps (Spotify, YouTube, Chrome — 0.74s overlap, ~11s glitch-free buffer).\n"
            "OFF: Instant low-latency 2048-pt STFT (~45 ms delay — best for gaming, calls, and lip-synced video)."
        )
        self._btn_live_ai.clicked.connect(self._toggle_live_ai)
        eyebrow_row.addWidget(self._btn_live_ai)
        eyebrow_row.addStretch()
        self._focus_desc_lbl = QLabel(self._state.focus_mode.description)
        self._focus_desc_lbl.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 11px; font-weight: 600; border: none; background: transparent;")
        ft_wrap.addLayout(eyebrow_row)
        ft_wrap.addWidget(self._focus_desc_lbl)
        fl.addLayout(ft_wrap, 1)

        for fm in AudioFocus:
            fb = QPushButton(fm.label)
            fb.setCursor(Qt.CursorShape.PointingHandCursor)
            fb.setMinimumHeight(32)
            fb.setToolTip(fm.description)
            fb.clicked.connect(lambda _c=False, mode=fm: self._set_focus_mode(mode))
            self._focus_btns_modes[fm] = fb
            fl.addWidget(fb)

        self._btn_ai_separate = QPushButton("✨ AI Separate")
        self._btn_ai_separate.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ai_separate.setMinimumHeight(32)
        self._btn_ai_separate.setToolTip(
            "Run UVR-MDX-NET neural AI on the loaded song for true studio-grade vocal/instrument/music removal (cached locally)."
        )
        self._btn_ai_separate.clicked.connect(self._on_ai_separate_clicked)
        fl.addWidget(self._btn_ai_separate)
        fl_outer.addLayout(fl)

        self._stem_bar = QProgressBar()
        self._stem_bar.setRange(0, 100)
        self._stem_bar.setTextVisible(False)
        self._stem_bar.setFixedHeight(4)
        self._stem_bar.setVisible(False)
        fl_outer.addWidget(self._stem_bar)
        lay.addWidget(focus_card)

        # Category Filter Chips
        chips_row = QHBoxLayout()
        chips_row.setSpacing(8)
        for cat in PresetCategory:
            btn = QPushButton(cat.value)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(30)
            btn.clicked.connect(lambda _c=False, c=cat: self._select_category(c))
            self._category_btns[cat] = btn
            chips_row.addWidget(btn)
        chips_row.addStretch()

        hint = QLabel("Tip: Drag & drop MP3 / WAV / FLAC / M4A anywhere to play")
        hint.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; background: transparent;")
        chips_row.addWidget(hint)
        lay.addLayout(chips_row)

        # Preset Grid (3 columns)
        self._preset_grid_wrap = QWidget()
        self._preset_grid = QGridLayout(self._preset_grid_wrap)
        self._preset_grid.setContentsMargins(0, 0, 0, 0)
        self._preset_grid.setSpacing(10)
        for p in OMNI_PRESETS:
            badge = "8D" if p.eight_d else (f"{p.playback_speed:.2f}x" if abs(p.playback_speed - 1.0) >= 0.01 else p.category.value.upper())
            card = PresetCard(p.name, p.tagline, badge)
            card.clicked.connect(lambda preset=p: self._apply_preset(preset))
            self._preset_cards[p.name] = card
        self._relayout_presets()
        lay.addWidget(self._preset_grid_wrap)
        lay.addStretch()
        return self._wrap_scroll(content)

    # ---- TAB 2: MIXER & REVERB ----
    def _build_mixer_tab(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 4, 4, 8)
        lay.setSpacing(12)

        eq_card = StudioCard(radius=20)
        el = QVBoxLayout(eq_card)
        el.setContentsMargins(20, 16, 20, 16)
        el.setSpacing(12)

        hdr = QHBoxLayout()
        t = QLabel("Equalizer & Frequency Response")
        t.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 15px; font-weight: 800; border: none; background: transparent;")
        hdr.addWidget(t)
        hdr.addStretch()
        self._reset_eq_btn = QPushButton("Reset EQ")
        self._reset_eq_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_eq_btn.clicked.connect(self._reset_eq)
        hdr.addWidget(self._reset_eq_btn)
        el.addLayout(hdr)

        self._eq_curve = EqCurveWidget()
        el.addWidget(self._eq_curve)

        grid = QGridLayout()
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(10)
        self._sl_bass = LabeledSlider("Bass Boost (Low Shelf 160 Hz)", -12, 15, 0.5, self._state.bass_db, lambda v: f"{v:+.1f} dB")
        self._sl_mid = LabeledSlider("Mid Presence (Peak 1.1 kHz)", -12, 12, 0.5, self._state.mid_db, lambda v: f"{v:+.1f} dB")
        self._sl_treble = LabeledSlider("Treble Air (High Shelf 5.2 kHz)", -12, 12, 0.5, self._state.treble_db, lambda v: f"{v:+.1f} dB")
        self._sl_loud = LabeledSlider("Loudness Enhancer (Soft-Limited)", 0, 1500, 25, self._state.loudness_boost_mb, lambda v: f"+{v/100:.1f} dB")
        self._sl_bass.value_changed.connect(lambda v: self._update_custom(bass_db=v))
        self._sl_mid.value_changed.connect(lambda v: self._update_custom(mid_db=v))
        self._sl_treble.value_changed.connect(lambda v: self._update_custom(treble_db=v))
        self._sl_loud.value_changed.connect(lambda v: self._update_custom(loudness_boost_mb=int(round(v))))
        grid.addWidget(self._sl_bass, 0, 0)
        grid.addWidget(self._sl_mid, 0, 1)
        grid.addWidget(self._sl_treble, 1, 0)
        grid.addWidget(self._sl_loud, 1, 1)
        el.addLayout(grid)
        lay.addWidget(eq_card)

        bottom = QHBoxLayout()
        bottom.setSpacing(12)

        # Reverb card
        rev_card = StudioCard(radius=18)
        rl = QVBoxLayout(rev_card)
        rl.setContentsMargins(18, 15, 18, 15)
        rl.setSpacing(10)
        rt = QLabel("4-Comb Damped Stereo Reverb")
        rt.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        rl.addWidget(rt)

        rrow = QHBoxLayout()
        rrow.setSpacing(6)
        for rm in ReverbMode:
            b = QPushButton(rm.label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumHeight(30)
            b.clicked.connect(lambda _c=False, mode=rm: self._update_custom(reverb_mode=mode))
            self._reverb_btns[rm] = b
            rrow.addWidget(b)
        rl.addLayout(rrow)

        self._sl_reverb = LabeledSlider("Wet / Room Mix", 0, 1, 0.01, self._state.reverb_amount, lambda v: f"{int(round(v*100))}%")
        self._sl_reverb.value_changed.connect(lambda v: self._update_custom(reverb_amount=v))
        rl.addWidget(self._sl_reverb)
        bottom.addWidget(rev_card, 1)

        # Speed / Pitch card
        spd_card = StudioCard(radius=18)
        sl = QVBoxLayout(spd_card)
        sl.setContentsMargins(18, 15, 18, 15)
        sl.setSpacing(10)
        st = QLabel("Speed & Pitch (Slowed / Nightcore)")
        st.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        sl.addWidget(st)

        srow = QHBoxLayout()
        srow.setSpacing(6)
        for sv in (0.74, 0.84, 1.0, 1.15, 1.22):
            b = QPushButton(f"{sv:.2f}x" if sv != 1.0 else "1.0x")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumHeight(30)
            b.clicked.connect(lambda _c=False, val=sv: self._update_custom(playback_speed=val))
            self._speed_btns[sv] = b
            srow.addWidget(b)
        sl.addLayout(srow)

        self._sl_speed = LabeledSlider("Playback Speed / Pitch", 0.65, 1.35, 0.01, self._state.playback_speed, lambda v: f"{v:.2f}x")
        self._sl_speed.value_changed.connect(lambda v: self._update_custom(playback_speed=v))
        sl.addWidget(self._sl_speed)
        bottom.addWidget(spd_card, 1)

        lay.addLayout(bottom)

        # Audio Focus card in Mixer tab (mirrors Modes tab)
        mfocus_card = StudioCard(radius=18)
        mfl = QHBoxLayout(mfocus_card)
        mfl.setContentsMargins(18, 13, 18, 13)
        mfl.setSpacing(10)
        mft_wrap = QVBoxLayout()
        mft_wrap.setSpacing(2)
        mft_t = QLabel("Audio Focus (Stem Filter)")
        mft_t.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        self._focus_desc_mixer = QLabel(self._state.focus_mode.description)
        self._focus_desc_mixer.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        mft_wrap.addWidget(mft_t)
        mft_wrap.addWidget(self._focus_desc_mixer)
        mfl.addLayout(mft_wrap, 1)
        for fm in AudioFocus:
            fb = QPushButton(fm.label)
            fb.setCursor(Qt.CursorShape.PointingHandCursor)
            fb.setMinimumHeight(34)
            fb.setToolTip(fm.description)
            fb.clicked.connect(lambda _c=False, mode=fm: self._set_focus_mode(mode))
            self._focus_btns_mixer[fm] = fb
            mfl.addWidget(fb)
        self._btn_ai_separate_mixer = QPushButton("✨ AI Separate")
        self._btn_ai_separate_mixer.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ai_separate_mixer.setMinimumHeight(34)
        self._btn_ai_separate_mixer.setToolTip("Run UVR-MDX-NET neural AI for true vocal/instrument/music removal.")
        self._btn_ai_separate_mixer.clicked.connect(self._on_ai_separate_clicked)
        mfl.addWidget(self._btn_ai_separate_mixer)
        self._btn_live_ai_mixer = QPushButton("AI Live: ON" if self._state.live_ai_enabled else "AI Live: OFF")
        self._btn_live_ai_mixer.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_live_ai_mixer.setMinimumHeight(34)
        self._btn_live_ai_mixer.setToolTip("Toggle real neural AI on ALL live apps (Spotify, YouTube, Chrome, etc., ~6s buffer).")
        self._btn_live_ai_mixer.clicked.connect(self._toggle_live_ai)
        mfl.addWidget(self._btn_live_ai_mixer)
        lay.addWidget(mfocus_card)

        lay.addStretch()
        return self._wrap_scroll(content)

    # ---- TAB 3: SPATIAL ----
    def _build_spatial_tab(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 4, 4, 8)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(12)

        radar_card = StudioCard(radius=20)
        rl = QVBoxLayout(radar_card)
        rl.setContentsMargins(18, 16, 18, 16)
        rl.setSpacing(10)
        rt = QLabel("3D / 8D Soundstage Radar")
        rt.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 15px; font-weight: 800; border: none; background: transparent;")
        rl.addWidget(rt)
        self._radar = SpatialRadarWidget()
        rl.addWidget(self._radar)
        top.addWidget(radar_card, 3)

        ctrl_card = StudioCard(radius=20)
        cl = QVBoxLayout(ctrl_card)
        cl.setContentsMargins(20, 18, 20, 18)
        cl.setSpacing(14)

        ct = QLabel("Spatial Controls")
        ct.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 15px; font-weight: 800; border: none; background: transparent;")
        cl.addWidget(ct)

        self._sl_surround = LabeledSlider("3D Stereo Width", 0, 1000, 10, self._state.surround_3d, lambda v: f"{int(round(v/10))}%")
        self._sl_surround.value_changed.connect(lambda v: self._update_custom(surround_3d=int(round(v))))
        cl.addWidget(self._sl_surround)

        self._eight_d_btn = QPushButton("8D Rotating Orbit: OFF")
        self._eight_d_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._eight_d_btn.setMinimumHeight(40)
        self._eight_d_btn.clicked.connect(lambda: self._update_custom(eight_d=not self._state.eight_d))
        cl.addWidget(self._eight_d_btn)

        self._sl_eight_d_rate = LabeledSlider("8D Orbit Speed", 0.1, 1.5, 0.05, self._state.eight_d_rate, lambda v: f"{v:.2f} Hz")
        self._sl_eight_d_rate.value_changed.connect(lambda v: self._update_custom(eight_d_rate=v))
        cl.addWidget(self._sl_eight_d_rate)

        note = QLabel("Use headphones for full 360° binaural perception. Works seamlessly in both Studio Player and live System Capture.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        cl.addWidget(note)
        cl.addStretch()
        top.addWidget(ctrl_card, 2)
        lay.addLayout(top)

        # Live Capture card
        cap_card = StudioCard(radius=18)
        cap_l = QHBoxLayout(cap_card)
        cap_l.setContentsMargins(20, 14, 20, 14)
        cap_l.setSpacing(14)
        info_c = QVBoxLayout()
        ct1 = QLabel("Windows WASAPI Loopback Capture")
        ct1.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        ct2 = QLabel("Captures live system audio (Spotify, YouTube, Chrome, games) through the native C DSP engine. For zero echo, route Output to a different device than the Loopback Input (e.g. headphones vs virtual cable).")
        ct2.setWordWrap(True)
        ct2.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        info_c.addWidget(ct1)
        info_c.addWidget(ct2)
        cap_l.addLayout(info_c, 1)

        self._capture_spatial_btn = QPushButton("Start Capture")
        self._capture_spatial_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._capture_spatial_btn.setMinimumSize(148, 40)
        self._capture_spatial_btn.clicked.connect(self.engine.toggle_capture)
        cap_l.addWidget(self._capture_spatial_btn)
        lay.addWidget(cap_card)
        lay.addStretch()
        return self._wrap_scroll(content)

    # ---- TAB 4: SYSTEM & THEMES ----
    def _build_system_tab(self) -> QWidget:
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 4, 4, 8)
        lay.setSpacing(12)

        # Audio devices card (All-Apps System Audio Routing)
        dev_card = StudioCard(radius=18)
        dl = QVBoxLayout(dev_card)
        dl.setContentsMargins(20, 16, 20, 16)
        dl.setSpacing(10)

        dhdr = QHBoxLayout()
        dt = QLabel("All-Apps System Audio Routing (Windows WASAPI)")
        dt.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        dhdr.addWidget(dt)
        self._routing_badge = QLabel("● CHECKING")
        self._routing_badge.setStyleSheet(
            f"color: {STUDIO_TEXT_SECONDARY}; background: rgba(255,255,255,0.06); "
            f"border: 1px solid rgba(255,255,255,0.12); border-radius: 9px; padding: 3px 9px; font-size: 10px; font-weight: 800;"
        )
        dhdr.addWidget(self._routing_badge)
        dhdr.addStretch()
        auto_btn = QPushButton("Auto-Detect Best")
        auto_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        auto_btn.setToolTip("Automatically pick the best virtual audio cable + real headphones/speakers")
        auto_btn.clicked.connect(self._auto_select_devices)
        dhdr.addWidget(auto_btn)
        self._auto_btn = auto_btn
        ref_btn = QPushButton("↻ Refresh Devices")
        ref_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ref_btn.clicked.connect(self._refresh_devices)
        dhdr.addWidget(ref_btn)
        self._ref_btn = ref_btn
        dl.addLayout(dhdr)

        dev_grid = QGridLayout()
        dev_grid.setHorizontalSpacing(16)
        dev_grid.setVerticalSpacing(6)
        l_in = QLabel("Loopback Input (All-Apps Capture Source):")
        l_in.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        l_out = QLabel("Output Device (Real Speakers / Headphones):")
        l_out.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        self._cmb_capture = QComboBox()
        self._cmb_output = QComboBox()
        self._cmb_capture.currentIndexChanged.connect(self._on_device_changed)
        self._cmb_output.currentIndexChanged.connect(self._on_device_changed)
        dev_grid.addWidget(l_in, 0, 0)
        dev_grid.addWidget(l_out, 0, 1)
        dev_grid.addWidget(self._cmb_capture, 1, 0)
        dev_grid.addWidget(self._cmb_output, 1, 1)
        dl.addLayout(dev_grid)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self._auto_route_btn = QPushButton("Auto-Route All Apps: ON")
        self._auto_route_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._auto_route_btn.setToolTip(
            "When Live Capture starts on a virtual audio device, automatically switches Windows default playback "
            "to it so Spotify, Chrome, YouTube, Discord & Games all get FX with zero echo — and restores your real speakers on stop/exit."
        )
        self._auto_route_btn.clicked.connect(
            lambda: self._update_custom(auto_route_all_apps=not self._state.auto_route_all_apps, keep_preset=True)
        )
        act_row.addWidget(self._auto_route_btn)

        self._btn_win_sound = QPushButton("Windows Sound")
        self._btn_win_sound.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_win_sound.clicked.connect(lambda: self._open_system_uri("ms-settings:sound"))
        act_row.addWidget(self._btn_win_sound)

        self._btn_per_app = QPushButton("Per-App Routing")
        self._btn_per_app.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_per_app.clicked.connect(lambda: self._open_system_uri("ms-settings:apps-volume"))
        act_row.addWidget(self._btn_per_app)

        self._btn_vbcable = QPushButton("Get Free VB-Cable")
        self._btn_vbcable.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_vbcable.clicked.connect(lambda: webbrowser.open("https://vb-audio.com/Cable/"))
        act_row.addWidget(self._btn_vbcable)
        act_row.addStretch()
        dl.addLayout(act_row)

        self._routing_tip = QLabel(
            "Auto-route switches Windows playback to your virtual audio device while Live Capture is active "
            "and safely restores your real speakers/headphones when stopped or closed (even after a crash)."
        )
        self._routing_tip.setWordWrap(True)
        self._routing_tip.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        dl.addWidget(self._routing_tip)
        lay.addWidget(dev_card)

        # Themes card
        th_card = StudioCard(radius=18)
        tl = QVBoxLayout(th_card)
        tl.setContentsMargins(20, 16, 20, 16)
        tl.setSpacing(10)
        tt = QLabel("Studio Accent Theme")
        tt.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        tl.addWidget(tt)

        trow = QHBoxLayout()
        trow.setSpacing(10)
        for th in AppTheme:
            b = QPushButton(f"●  {th.label}")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumHeight(38)
            b.clicked.connect(lambda _c=False, theme=th: self._set_theme(theme))
            self._theme_btns[th] = b
            trow.addWidget(b, 1)
        tl.addLayout(trow)
        lay.addWidget(th_card)

        # Window & Tray Controls card
        win_card = StudioCard(radius=18)
        wl = QVBoxLayout(win_card)
        wl.setContentsMargins(20, 16, 20, 16)
        wl.setSpacing(10)
        whdr = QHBoxLayout()
        wt = QLabel("Window & Tray Controls")
        wt.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        whdr.addWidget(wt)
        whdr.addStretch()
        wsub = QLabel("Drag borders to freely resize • Size & state saved automatically")
        wsub.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        whdr.addWidget(wsub)
        wl.addLayout(whdr)

        wrow1 = QHBoxLayout()
        wrow1.setSpacing(8)
        self._btn_size_compact = QPushButton("Compact (840×580)")
        self._btn_size_compact.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_size_compact.clicked.connect(lambda: self._resize_preset(840, 580))
        self._btn_size_std = QPushButton("Standard (1100×760)")
        self._btn_size_std.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_size_std.clicked.connect(lambda: self._resize_preset(1100, 760))
        self._btn_size_wide = QPushButton("Wide (1360×840)")
        self._btn_size_wide.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_size_wide.clicked.connect(lambda: self._resize_preset(1360, 840))
        self._btn_win_max_tab = QPushButton("Maximize / Restore")
        self._btn_win_max_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_win_max_tab.clicked.connect(self._toggle_maximize)
        for b in (self._btn_size_compact, self._btn_size_std, self._btn_size_wide, self._btn_win_max_tab):
            b.setMinimumHeight(32)
            wrow1.addWidget(b, 1)
        wl.addLayout(wrow1)

        wrow2 = QHBoxLayout()
        wrow2.setSpacing(8)
        self._btn_tray_close_opt = QPushButton("Close to Tray: OFF")
        self._btn_tray_close_opt.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_tray_close_opt.clicked.connect(self._toggle_close_to_tray)
        self._btn_ontop_opt = QPushButton("Always on Top: OFF")
        self._btn_ontop_opt.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ontop_opt.clicked.connect(self._toggle_always_on_top)
        self._btn_min_tab = QPushButton("Minimize")
        self._btn_min_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_min_tab.clicked.connect(self.showMinimized)
        self._btn_hide_tray_tab = QPushButton("Hide to Tray")
        self._btn_hide_tray_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_hide_tray_tab.clicked.connect(self._hide_to_tray)
        self._btn_quit_tab = QPushButton("Close & Exit")
        self._btn_quit_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_quit_tab.clicked.connect(self._quit_app)
        for b in (
            self._btn_tray_close_opt,
            self._btn_ontop_opt,
            self._btn_min_tab,
            self._btn_hide_tray_tab,
            self._btn_quit_tab,
        ):
            b.setMinimumHeight(32)
            wrow2.addWidget(b, 1)
        wl.addLayout(wrow2)
        lay.addWidget(win_card)

        # Sleep timer + About row
        bot = QHBoxLayout()
        bot.setSpacing(12)

        slp_card = StudioCard(radius=18)
        spl = QVBoxLayout(slp_card)
        spl.setContentsMargins(20, 16, 20, 16)
        spl.setSpacing(10)
        shdr = QHBoxLayout()
        st = QLabel("Sleep Timer")
        st.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        self._sleep_lbl = QLabel("Off")
        self._sleep_lbl.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        shdr.addWidget(st)
        shdr.addStretch()
        shdr.addWidget(self._sleep_lbl)
        spl.addLayout(shdr)

        srow = QHBoxLayout()
        srow.setSpacing(6)
        for m in (0, 15, 30, 45, 60):
            b = QPushButton("Off" if m == 0 else f"{m}m")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumHeight(32)
            b.clicked.connect(lambda _c=False, mins=m: self._set_sleep(mins))
            self._sleep_btns[m] = b
            srow.addWidget(b, 1)
        spl.addLayout(srow)
        bot.addWidget(slp_card, 1)

        abt_card = StudioCard(radius=18)
        al = QVBoxLayout(abt_card)
        al.setContentsMargins(20, 16, 20, 16)
        al.setSpacing(4)
        at = QLabel(f"{APP_NAME} v{APP_VERSION} ({APP_EDITION})")
        at.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 14px; font-weight: 800; border: none; background: transparent;")
        dsp_txt = "Native C DLL (-O3, zero-overhead)" if self.engine.is_native_dsp else "NumPy Fallback"
        wa_txt = "Available (PyAudioWPatch)" if PYAUDIO_AVAILABLE else "Unavailable"
        ad = QLabel(
            f"DSP Engine: {dsp_txt}<br>"
            f"WASAPI Loopback: {wa_txt}<br>"
            f"Settings: %APPDATA%\\PrudhviAudioFx\\settings.json<br>"
            f"Log: %APPDATA%\\PrudhviAudioFx\\app.log<br>"
            f"100% offline • Zero telemetry • Open Source"
        )
        ad.setTextFormat(Qt.TextFormat.RichText)
        ad.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; border: none; background: transparent;")
        al.addWidget(at)
        al.addWidget(ad)
        bot.addWidget(abt_card, 1)

        lay.addLayout(bot)
        lay.addStretch()
        return self._wrap_scroll(content)

    # ---- BOTTOM TRANSPORT BAR ----
    def _build_transport_bar(self) -> StudioCard:
        bar = StudioCard(radius=16)
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(6)

        self._decode_bar = QProgressBar()
        self._decode_bar.setMaximumHeight(4)
        self._decode_bar.setTextVisible(False)
        self._decode_bar.setVisible(False)
        lay.addWidget(self._decode_bar)

        row = QHBoxLayout()
        row.setSpacing(10)

        self._btn_open = QPushButton("Open Audio")
        self._btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_open.clicked.connect(self._open_file_dialog)
        row.addWidget(self._btn_open)

        self._btn_demo = QPushButton("♪ Demo")
        self._btn_demo.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_demo.setToolTip("Load a lush built-in ambient chord loop to preview presets immediately")
        self._btn_demo.clicked.connect(self.engine.load_demo_synth)
        row.addWidget(self._btn_demo)

        self._btn_play = QPushButton("▶")
        self._btn_play.setFixedSize(40, 36)
        self._btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_play.clicked.connect(self.engine.toggle_play_pause)
        row.addWidget(self._btn_play)

        self._btn_stop = QPushButton("■")
        self._btn_stop.setFixedSize(34, 34)
        self._btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_stop.clicked.connect(self.engine.stop_player)
        row.addWidget(self._btn_stop)

        self._btn_loop = QPushButton("⟳")
        self._btn_loop.setFixedSize(34, 34)
        self._btn_loop.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_loop.setToolTip("Toggle Loop Playback")
        self._btn_loop.clicked.connect(lambda: self._update_custom(loop_track=not self._state.loop_track, keep_preset=True))
        row.addWidget(self._btn_loop)

        mid = QVBoxLayout()
        mid.setSpacing(2)
        self._track_lbl = QLabel("No track loaded — click Open Audio, ♪ Demo, or Live Capture")
        self._track_lbl.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 11px; font-weight: 600; border: none; background: transparent;")
        mid.addWidget(self._track_lbl)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)
        self._lbl_cur = QLabel("0:00")
        self._lbl_cur.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 10px; border: none; background: transparent;")
        self._seek_slider = QSlider(Qt.Orientation.Horizontal)
        self._seek_slider.setRange(0, 1000)
        self._seek_slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self._seek_slider.sliderReleased.connect(self._on_seek_released)
        self._lbl_dur = QLabel("0:00")
        self._lbl_dur.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 10px; border: none; background: transparent;")
        seek_row.addWidget(self._lbl_cur)
        seek_row.addWidget(self._seek_slider, 1)
        seek_row.addWidget(self._lbl_dur)
        mid.addLayout(seek_row)
        row.addLayout(mid, 1)

        self._btn_export = QPushButton("Export WAV")
        self._btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_export.clicked.connect(self._export_wav_dialog)
        row.addWidget(self._btn_export)

        vol_lbl = QLabel("VOL")
        vol_lbl.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 10px; font-weight: 700; border: none; background: transparent;")
        row.addWidget(vol_lbl)
        self._vol_slider = QSlider(Qt.Orientation.Horizontal)
        self._vol_slider.setRange(0, 150)
        self._vol_slider.setFixedWidth(92)
        self._vol_slider.setValue(int(round(self._state.master_volume * 100)))
        self._vol_slider.valueChanged.connect(lambda v: self._update_custom(master_volume=v / 100.0, keep_preset=True))
        row.addWidget(self._vol_slider)

        lay.addLayout(row)
        return bar

    # ------------------------------------------------------------------
    # Signals, Shortcuts & Tray
    # ------------------------------------------------------------------
    def _connect_signals(self) -> None:
        self.engine.status_changed.connect(self._on_status)
        self.engine.track_loaded.connect(self._on_track_loaded)
        self.engine.decode_progress.connect(self._on_decode_progress)
        self.engine.export_progress.connect(self._on_export_progress)
        self.engine.position_changed.connect(self._on_position_changed)
        self.engine.playing_changed.connect(self._on_playing_changed)
        self.engine.capture_changed.connect(self._on_capture_changed)
        self.engine.routing_changed.connect(self._on_routing_changed)
        self.engine.stems_progress.connect(self._on_stems_progress)
        self.engine.stems_ready.connect(self._on_stems_ready)
        self.engine.live_ai_status_changed.connect(self._on_live_ai_status)
        self.engine.export_finished.connect(self._on_export_finished)
        self.engine.sleep_remaining_changed.connect(self._on_sleep_remaining)
        self.engine.sleep_finished.connect(self._on_sleep_finished)

    def _setup_shortcuts(self) -> None:
        sc_space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        sc_space.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_space.activated.connect(self._on_space_shortcut)
        sc_open = QShortcut(QKeySequence("Ctrl+O"), self)
        sc_open.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_open.activated.connect(self._open_file_dialog)
        sc_fx = QShortcut(QKeySequence("Ctrl+E"), self)
        sc_fx.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_fx.activated.connect(self._toggle_power)

    def _on_space_shortcut(self) -> None:
        if QApplication.activePopupWidget() is None:
            self.engine.toggle_play_pause()

    def _setup_tray(self) -> None:
        self._tray = QSystemTrayIcon(load_qt_icon(), self)
        menu = QMenu()
        a_show = QAction("Open / Restore PrudhviAudioFx", self)
        a_show.triggered.connect(self._restore_window)
        a_min = QAction("Minimize to Taskbar", self)
        a_min.triggered.connect(self.showMinimized)
        a_max = QAction("Maximize / Restore", self)
        a_max.triggered.connect(self._toggle_maximize)
        a_fx = QAction("Toggle FX Bypass", self)
        a_fx.triggered.connect(self._toggle_power)
        a_quit = QAction("Quit (Stop Audio & Exit)", self)
        a_quit.triggered.connect(self._quit_app)
        menu.addAction(a_show)
        menu.addAction(a_min)
        menu.addAction(a_max)
        menu.addSeparator()
        menu.addAction(a_fx)
        menu.addSeparator()
        menu.addAction(a_quit)
        self._tray.setContextMenu(menu)
        self._tray.setToolTip(f"{APP_NAME} v{APP_VERSION}")
        self._tray.activated.connect(
            lambda reason: self._restore_window()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        if not self._headless_capture:
            self._tray.show()

    def _apply_saved_window_geometry(self) -> None:
        w = max(800, min(3840, int(self._state.window_width or 1100)))
        h = max(560, min(2160, int(self._state.window_height or 760)))
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = min(w, max(800, avail.width() - 24))
            h = min(h, max(560, avail.height() - 24))
            self.resize(w, h)
            x = avail.x() + max(0, (avail.width() - w) // 2)
            y = avail.y() + max(0, (avail.height() - h) // 2)
            self.move(x, y)
        else:
            self.resize(w, h)
        if self._state.window_maximized and not self._headless_capture:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _sync_window_geometry_to_state(self) -> None:
        is_max = bool(self.isMaximized())
        if is_max:
            self._state = replace(self._state, window_maximized=True).sanitized()
        elif not self.isMinimized() and self.isVisible():
            self._state = replace(
                self._state,
                window_width=max(800, self.width()),
                window_height=max(560, self.height()),
                window_maximized=False,
            ).sanitized()

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self._update_max_button_icon()

    def _update_max_button_icon(self) -> None:
        if hasattr(self, "_btn_win_max"):
            self._btn_win_max.setText("❐" if self.isMaximized() else "□")

    def _resize_preset(self, width: int, height: int) -> None:
        if self.isMaximized() or self.isMinimized():
            self.showNormal()
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            width = min(width, max(800, avail.width() - 24))
            height = min(height, max(560, avail.height() - 24))
        self.resize(width, height)
        if screen is not None:
            avail = screen.availableGeometry()
            self.move(
                avail.x() + max(0, (avail.width() - width) // 2),
                avail.y() + max(0, (avail.height() - height) // 2),
            )
        self._sync_window_geometry_to_state()
        self._save_timer.start()
        self._update_max_button_icon()

    def _toggle_close_to_tray(self) -> None:
        self._state = replace(self._state, close_to_tray=not self._state.close_to_tray).sanitized()
        self._apply_all_ui(immediate_save=True)
        mode = "ON (Close minimizes to tray)" if self._state.close_to_tray else "OFF (Close exits cleanly)"
        self._on_status(f"Close to Tray: {mode}", "info")

    def _toggle_always_on_top(self) -> None:
        new_val = not self._state.always_on_top
        self._state = replace(self._state, always_on_top=new_val).sanitized()
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, new_val)
        if was_visible:
            self.show()
        self._apply_all_ui(immediate_save=True)
        self._on_status(f"Always on Top: {'ON' if new_val else 'OFF'}", "info")

    def _hide_to_tray(self) -> None:
        self._sync_window_geometry_to_state()
        self._flush_save()
        if hasattr(self, "_anim_timer"):
            self._anim_timer.stop()
        self.hide()
        if not self._tray_hint_shown and self._tray.isVisible():
            self._tray_hint_shown = True
            self._tray.showMessage(
                APP_NAME,
                "Running in the system tray — double-click the tray icon to restore.",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )

    def _show_resize_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background: #14182B; color: {STUDIO_TEXT_PRIMARY}; border: 1px solid rgba(255,255,255,0.16); padding: 4px; }}"
            f"QMenu::item {{ padding: 6px 14px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background: {self._state.theme.primary}; color: #FFFFFF; }}"
        )
        menu.addAction("Compact  (840 × 580)", lambda: self._resize_preset(840, 580))
        menu.addAction("Standard (1100 × 760)", lambda: self._resize_preset(1100, 760))
        menu.addAction("Wide     (1360 × 840)", lambda: self._resize_preset(1360, 840))
        menu.addAction("Maximize / Restore", self._toggle_maximize)
        menu.addSeparator()
        a_top = QAction("Always on Top", menu)
        a_top.setCheckable(True)
        a_top.setChecked(self._state.always_on_top)
        a_top.triggered.connect(self._toggle_always_on_top)
        menu.addAction(a_top)
        a_tray = QAction("Close Minimizes to Tray", menu)
        a_tray.setCheckable(True)
        a_tray.setChecked(self._state.close_to_tray)
        a_tray.triggered.connect(self._toggle_close_to_tray)
        menu.addAction(a_tray)
        menu.addSeparator()
        menu.addAction("Hide to Tray", self._hide_to_tray)
        menu.addAction("Quit (Stop Audio & Exit)", self._quit_app)
        menu.exec(self._btn_win_resize.mapToGlobal(self._btn_win_resize.rect().bottomLeft()))

    def _restore_window(self) -> None:
        if self._state.window_maximized:
            self.showMaximized()
        else:
            self.showNormal()
        self.activateWindow()
        self.raise_()
        if hasattr(self, "_anim_timer") and not self._anim_timer.isActive():
            self._anim_timer.start()
        self._update_max_button_icon()

    def _perform_shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._sync_window_geometry_to_state()
        try:
            self._anim_timer.stop()
        except Exception:
            pass
        self._save_timer.stop()
        self._flush_save()
        self.engine.shutdown()
        try:
            self._tray.hide()
        except Exception:
            pass

    def _quit_app(self) -> None:
        self._force_quit = True
        self._perform_shutdown()
        QApplication.quit()

    def closeEvent(self, event):
        if (
            self._state.close_to_tray
            and not self._force_quit
            and not self._headless_capture
            and self._tray.isVisible()
        ):
            event.ignore()
            self._hide_to_tray()
            return
        self._perform_shutdown()
        super().closeEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_anim_timer"):
            if self.isMinimized():
                self._anim_timer.stop()
            elif self.isVisible() and not self._shutting_down and not self._anim_timer.isActive():
                self._anim_timer.start()
            self._update_max_button_icon()

    def hideEvent(self, event):
        if hasattr(self, "_anim_timer"):
            self._anim_timer.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, "_anim_timer") and not self._shutting_down and not self.isMinimized():
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        self._update_max_button_icon()

    # Drag & drop audio files
    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.isLocalFile():
                    local = u.toLocalFile()
                    if local and local.lower().endswith(AUDIO_EXTENSIONS) and Path(local).is_file():
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event: QDropEvent):
        if not event.mimeData().hasUrls():
            return
        for u in event.mimeData().urls():
            if u.isLocalFile():
                local = u.toLocalFile()
                if local and local.lower().endswith(AUDIO_EXTENSIONS) and Path(local).is_file():
                    self.engine.load_file(local)
                    return

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_track_lbl"):
            self._update_track_label()
        if hasattr(self, "_save_timer") and not self._shutting_down:
            self._sync_window_geometry_to_state()
            self._save_timer.start()

    # ------------------------------------------------------------------
    # State Actions
    # ------------------------------------------------------------------
    def select_tab(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        self._apply_button_styles()
        if hasattr(self, "_anim_timer"):
            self._on_anim_tick()

    def _toggle_power(self) -> None:
        self._state = replace(self._state, enabled=not self._state.enabled).sanitized()
        self._apply_all_ui(immediate_save=True)

    def _select_category(self, category: PresetCategory) -> None:
        self._active_category = category
        self._relayout_presets()
        self._apply_button_styles()

    def _relayout_presets(self) -> None:
        while self._preset_grid.count():
            item = self._preset_grid.takeAt(0)
            w = item.widget()
            if w:
                w.setVisible(False)

        filtered = [
            p for p in OMNI_PRESETS
            if self._active_category == PresetCategory.ALL or p.category == self._active_category
        ]
        cols = 3
        for idx, p in enumerate(filtered):
            card = self._preset_cards[p.name]
            card.setVisible(True)
            self._preset_grid.addWidget(card, idx // cols, idx % cols)

    def _apply_preset(self, preset: OmniPreset) -> None:
        self._state = self._state.apply_preset(preset)
        self._apply_all_ui(immediate_save=True)

    def _update_custom(self, keep_preset: bool = False, **kwargs) -> None:
        if not keep_preset:
            kwargs["selected_preset"] = "Custom"
        self._state = replace(self._state, **kwargs).sanitized()
        self._apply_all_ui(immediate_save=False)

    def _toggle_live_ai(self) -> None:
        new_val = not self._state.live_ai_enabled
        self._state = replace(self._state, live_ai_enabled=new_val).sanitized()
        self._apply_all_ui(immediate_save=True)
        if new_val:
            self._on_status("AI Live ON — UVR-MDX-NET active on ALL apps (~11s studio buffer, instant STFT during warmup)", "live")
            if self._state.focus_mode == AudioFocus.FULL:
                self._stem_badge.setText("● AI LIVE READY")
                self._stem_badge.setStyleSheet(f"color: {STATUS_LIVE}; font-size: 9px; font-weight: 800; border: none; background: transparent;")
        else:
            self._on_status("AI Live OFF — using instant low-latency 2048-pt STFT (~45ms)", "info")
            self._stem_badge.setText("● STFT LIVE")
            self._stem_badge.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 9px; font-weight: 800; border: none; background: transparent;")

    def _on_live_ai_status(self, tag: str, msg: str) -> None:
        if self.engine.has_ai_stems and not self.engine.is_capturing:
            return
        if tag == "ai_live":
            self._stem_badge.setText("● AI LIVE · ALL APPS")
            self._stem_badge.setStyleSheet(f"color: {STATUS_LIVE}; font-size: 9px; font-weight: 800; border: none; background: transparent;")
        elif tag == "ai_buffering":
            self._stem_badge.setText("● AI BUFFERING")
            self._stem_badge.setStyleSheet("color: #F59E0B; font-size: 9px; font-weight: 800; border: none; background: transparent;")
        elif tag == "ai_downloading":
            self._stem_badge.setText("● AI DOWNLOADING")
            self._stem_badge.setStyleSheet("color: #38BDF8; font-size: 9px; font-weight: 800; border: none; background: transparent;")
        elif tag in ("ai_fallback", "ai_unavailable"):
            self._stem_badge.setText("● STFT LIVE")
            self._stem_badge.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 9px; font-weight: 800; border: none; background: transparent;")
        else:
            txt = "● AI LIVE READY" if self._state.live_ai_enabled else "● STFT LIVE"
            col = STATUS_LIVE if self._state.live_ai_enabled else STUDIO_TEXT_SECONDARY
            self._stem_badge.setText(txt)
            self._stem_badge.setStyleSheet(f"color: {col}; font-size: 9px; font-weight: 800; border: none; background: transparent;")
        if msg and self.engine.is_capturing:
            self._focus_desc_lbl.setText(msg)
            self._focus_desc_mixer.setText(msg)

    def _set_focus_mode(self, mode: AudioFocus) -> None:
        self._state = replace(self._state, focus_mode=mode).sanitized()
        self._apply_all_ui(immediate_save=True)
        if self.engine.has_ai_stems:
            engine_lbl = "AI Stems"
        elif self.engine.is_capturing and self._state.live_ai_enabled and mode != AudioFocus.FULL:
            engine_lbl = "AI Live · ALL APPS (~11s studio buffer)"
        elif self.engine.is_capturing:
            engine_lbl = "Live 2048-pt STFT"
        else:
            engine_lbl = "AI Live ready for All Apps / ✨ AI Separate for local tracks"
        self._on_status(f"Audio Focus: {mode.label} ({engine_lbl})", "info")

    def _on_ai_separate_clicked(self) -> None:
        if not self.engine.has_track:
            QMessageBox.information(
                self,
                APP_NAME,
                "Open a song (MP3 / WAV / FLAC / M4A) for instant offline AI stems.\n\n"
                "For Spotify / YouTube / Chrome / ALL apps: just turn on System Capture with 'AI Live: ON' and pick Only Music / Only Instruments / Only Voice — true neural AI runs automatically!",
            )
            return
        if not self.engine.ai_separation_available:
            QMessageBox.warning(self, APP_NAME, "ONNX Runtime is unavailable in this build.")
            return
        if self.engine.has_ai_stems:
            self._on_status("AI Stems are already ready for this track! Switch Only Music / Instruments / Voice.", "live")
            return
        self._btn_ai_separate.setEnabled(False)
        self._btn_ai_separate_mixer.setEnabled(False)
        self._btn_ai_separate.setText("Separating...")
        self._btn_ai_separate_mixer.setText("Separating...")
        self._stem_bar.setVisible(True)
        self._stem_bar.setValue(2)
        self.engine.separate_current_track()

    def _on_stems_progress(self, pct: int, msg: str) -> None:
        self._stem_bar.setVisible(0 < pct < 100)
        self._stem_bar.setValue(max(0, min(100, pct)))
        if msg:
            self._focus_desc_lbl.setText(msg)
            self._focus_desc_mixer.setText(msg)

    def _on_stems_ready(self, ready: bool, msg: str) -> None:
        self._stem_bar.setVisible(False)
        self._btn_ai_separate.setEnabled(True)
        self._btn_ai_separate_mixer.setEnabled(True)
        if ready:
            self._btn_ai_separate.setText("✓ AI Ready")
            self._btn_ai_separate_mixer.setText("✓ AI Ready")
            self._stem_badge.setText("● AI STEMS READY")
            self._stem_badge.setStyleSheet(f"color: {STATUS_LIVE}; font-size: 9px; font-weight: 800; border: none; background: transparent;")
            self._focus_desc_lbl.setText(msg or self._state.focus_mode.description)
            self._focus_desc_mixer.setText(msg or self._state.focus_mode.description)
        else:
            self._btn_ai_separate.setText("✨ AI Separate")
            self._btn_ai_separate_mixer.setText("✨ AI Separate")
            txt = "● AI LIVE READY" if self._state.live_ai_enabled else "● STFT LIVE"
            col = STATUS_LIVE if self._state.live_ai_enabled else STUDIO_TEXT_SECONDARY
            self._stem_badge.setText(txt)
            self._stem_badge.setStyleSheet(f"color: {col}; font-size: 9px; font-weight: 800; border: none; background: transparent;")
            self._focus_desc_lbl.setText(self._state.focus_mode.description)
            self._focus_desc_mixer.setText(self._state.focus_mode.description)
        self._apply_button_styles()

    def _reset_eq(self) -> None:
        self._state = replace(
            self._state,
            selected_preset="Flat",
            bass_db=0.0,
            mid_db=0.0,
            treble_db=0.0,
            loudness_boost_mb=0,
        ).sanitized()
        self._apply_all_ui(immediate_save=True)

    def _set_theme(self, theme: AppTheme) -> None:
        self._state = replace(self._state, theme=theme).sanitized()
        self._apply_all_ui(immediate_save=True)

    def _set_sleep(self, minutes: int) -> None:
        self._sleep_minutes = minutes
        self.engine.start_sleep_timer(minutes)
        self._apply_button_styles()

    def _flush_save(self) -> None:
        save_state(self._state)

    def _open_system_uri(self, uri: str) -> None:
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
        except Exception as exc:
            self._on_status(f"Could not open {uri}: {exc}", "warn")

    def _auto_select_devices(self) -> None:
        self._saved_capture_name = ""
        self._saved_output_name = ""
        self._state = replace(
            self._state,
            capture_device_name="",
            output_device_name="",
            auto_route_all_apps=True,
        ).sanitized()
        self._refresh_devices()
        self.engine.update_state(self._state)
        self._save_timer.start()
        self._on_status("Auto-selected best all-apps audio devices", "info")

    def _on_routing_changed(self, active: bool, detail: str) -> None:
        if active:
            self._routing_badge.setText("●  ALL APPS LIVE")
            self._routing_badge.setStyleSheet(
                f"color: {STATUS_LIVE}; background: rgba(74,222,128,0.12); "
                f"border: 1px solid rgba(74,222,128,0.35); border-radius: 9px; padding: 3px 9px; font-size: 10px; font-weight: 800;"
            )
        else:
            self._update_routing_badge()

    def _update_routing_badge(self, has_virtual: bool | None = None, best_lb: str = "", best_out: str = "") -> None:
        if has_virtual is None:
            has_virtual, best_lb, best_out = self.engine.get_routing_summary()
        if self.engine.is_routed_all_apps():
            self._routing_badge.setText("●  ALL APPS LIVE")
            self._routing_badge.setStyleSheet(
                f"color: {STATUS_LIVE}; background: rgba(74,222,128,0.12); "
                f"border: 1px solid rgba(74,222,128,0.35); border-radius: 9px; padding: 3px 9px; font-size: 10px; font-weight: 800;"
            )
        elif has_virtual:
            self._routing_badge.setText("●  ALL APPS READY")
            self._routing_badge.setStyleSheet(
                f"color: {STATUS_LIVE}; background: rgba(74,222,128,0.10); "
                f"border: 1px solid rgba(74,222,128,0.28); border-radius: 9px; padding: 3px 9px; font-size: 10px; font-weight: 800;"
            )
            if best_lb and best_out:
                self._routing_tip.setText(
                    f"Ready for all apps: Auto-route will send Spotify, Chrome, YouTube, Discord & Games through "
                    f"\"{best_lb}\" → \"{best_out}\" while Live Capture is ON, and automatically restore your speakers when stopped."
                )
        else:
            self._routing_badge.setText("●  VIRTUAL CABLE NEEDED")
            self._routing_badge.setStyleSheet(
                f"color: {STATUS_WARN}; background: rgba(251,191,36,0.10); "
                f"border: 1px solid rgba(251,191,36,0.30); border-radius: 9px; padding: 3px 9px; font-size: 10px; font-weight: 800;"
            )
            self._routing_tip.setText(
                "No virtual audio device detected yet. Click \"Get Free VB-Cable\" (free 1-minute install), restart or click Refresh Devices, "
                "and PrudhviAudioFx will automatically apply FX to every Windows app with zero echo."
            )

    def _refresh_devices(self) -> None:
        loopbacks, outputs = self.engine.list_devices()
        has_virtual, best_lb, best_out = self.engine.get_routing_summary(loopbacks, outputs)

        self._cmb_capture.blockSignals(True)
        self._cmb_output.blockSignals(True)
        self._cmb_capture.clear()
        self._cmb_output.clear()

        auto_lb_lbl = f"Auto (Best Virtual — {best_lb})" if has_virtual and best_lb else "Auto (Default System Loopback)"
        self._cmb_capture.addItem(auto_lb_lbl, "")
        for d in loopbacks:
            tag = " [Virtual • All Apps]" if d.is_virtual else ""
            self._cmb_capture.addItem(f"{d.name}{tag} ({d.sample_rate // 1000} kHz, {d.channels}ch)", d.name)

        auto_out_lbl = f"Auto (Real Output — {best_out})" if best_out else "Auto (Default Windows Output)"
        self._cmb_output.addItem(auto_out_lbl, "")
        for d in outputs:
            tag = " [Virtual]" if d.is_virtual else ""
            self._cmb_output.addItem(f"{d.name}{tag} ({d.sample_rate // 1000} kHz, {d.channels}ch)", d.name)

        # Preserve saved device preferences even if temporarily unplugged
        if self._saved_capture_name and self._cmb_capture.findData(self._saved_capture_name) < 0:
            self._cmb_capture.addItem(f"{self._saved_capture_name} (disconnected)", self._saved_capture_name)
        if self._saved_output_name and self._cmb_output.findData(self._saved_output_name) < 0:
            self._cmb_output.addItem(f"{self._saved_output_name} (disconnected)", self._saved_output_name)

        cap_idx = self._cmb_capture.findData(self._saved_capture_name)
        out_idx = self._cmb_output.findData(self._saved_output_name)
        self._cmb_capture.setCurrentIndex(max(0, cap_idx))
        self._cmb_output.setCurrentIndex(max(0, out_idx))
        self._cmb_capture.blockSignals(False)
        self._cmb_output.blockSignals(False)
        self._update_routing_badge(has_virtual, best_lb, best_out)

    def _on_device_changed(self) -> None:
        cap = str(self._cmb_capture.currentData() or "")
        out = str(self._cmb_output.currentData() or "")
        self._saved_capture_name = cap
        self._saved_output_name = out
        self._state = replace(self._state, capture_device_name=cap, output_device_name=out).sanitized()
        self.engine.update_state(self._state)
        self._save_timer.start()

    def _open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Audio File",
            "",
            "Audio Files (*.mp3 *.wav *.flac *.m4a *.aac *.ogg *.wma *.opus);;All Files (*.*)",
        )
        if path:
            self.engine.load_file(path)

    def _export_wav_dialog(self) -> None:
        if not self.engine.has_track:
            QMessageBox.information(self, APP_NAME, "Open an audio file (or click ♪ Demo) first to export processed audio.")
            return
        safe_preset = "".join(c if c.isalnum() else "_" for c in self._state.selected_preset)
        default_name = f"{self.engine.track_name}_{safe_preset}.wav"
        path, _ = QFileDialog.getSaveFileName(self, "Export Processed WAV", default_name, "WAV Audio (*.wav)")
        if path:
            self._btn_export.setEnabled(False)
            self._btn_export.setText("Exporting...")
            self._decode_bar.setVisible(True)
            self._decode_bar.setValue(0)
            self._on_status(f"Exporting {Path(path).name}...", "info")
            self.engine.export_processed_wav(path)

    def _on_seek_released(self) -> None:
        self._seeking = False
        self.engine.seek_ratio(self._seek_slider.value() / 1000.0)

    # ------------------------------------------------------------------
    # Engine Callbacks
    # ------------------------------------------------------------------
    def _on_status(self, msg: str, level: str) -> None:
        self._status_msg = msg
        self._status_level = level
        self._status_pill.setToolTip(msg)
        self._update_status_pill()
        self._update_track_label()

    def _update_track_label(self) -> None:
        base = self._full_track_name or "No track loaded — click Open Audio, ♪ Demo, or Live Capture"
        if self._status_level in ("error", "warn") and self._status_msg:
            prefix = "⚠ " if self._status_level == "warn" else "✖ "
            text = f"{prefix}{self._status_msg}" if not self._full_track_name else f"{base}  •  {prefix}{self._status_msg}"
            tooltip = f"{base}\n{self._status_msg}"
            color = STATUS_ERROR if self._status_level == "error" else STATUS_WARN
        else:
            text = base
            tooltip = base
            color = STUDIO_TEXT_PRIMARY
        self._track_lbl.setToolTip(tooltip)
        self._track_lbl.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 600; border: none; background: transparent;")
        avail = max(140, self._track_lbl.width() - 4)
        elided = QFontMetrics(self._track_lbl.font()).elidedText(text, Qt.TextElideMode.ElideMiddle, avail)
        self._track_lbl.setText(elided)

    def _update_status_pill(self) -> None:
        if not self._state.enabled:
            color, txt = STUDIO_TEXT_SECONDARY, "●  BYPASSED"
        elif self.engine.is_capturing:
            color, txt = STATUS_LIVE, "●  LIVE CAPTURE"
        elif self.engine.is_playing:
            color, txt = STATUS_LIVE, "●  PLAYING"
        elif self._status_level == "error":
            color, txt = STATUS_ERROR, "●  ERROR"
        elif self._status_level == "warn":
            color, txt = STATUS_WARN, "●  NOTICE"
        else:
            color, txt = self._state.theme.on_dark_text, "●  READY"
        self._status_pill.setText(txt)
        self._status_pill.setStyleSheet(
            f"color: {color}; background: rgba(255,255,255,0.06); "
            f"border: 1px solid rgba(255,255,255,0.12); border-radius: 12px; padding: 6px 12px; font-size: 10px; font-weight: 800;"
        )

    def _on_track_loaded(self, name: str, dur: float) -> None:
        self._full_track_name = name
        self._dur_sec = dur
        self._lbl_dur.setText(self._fmt_time(dur))
        self._update_track_label()

    def _on_decode_progress(self, pct: int) -> None:
        self._decode_bar.setVisible(0 < pct < 100)
        self._decode_bar.setValue(pct)

    def _on_export_progress(self, pct: int) -> None:
        self._decode_bar.setVisible(0 <= pct < 100)
        self._decode_bar.setValue(max(0, min(100, pct)))

    def _on_position_changed(self, cur: float, dur: float) -> None:
        self._pos_sec = cur
        self._dur_sec = dur
        self._lbl_cur.setText(self._fmt_time(cur))
        self._lbl_dur.setText(self._fmt_time(dur))
        if not self._seeking and dur > 0:
            self._seek_slider.blockSignals(True)
            self._seek_slider.setValue(max(0, min(1000, int((cur / dur) * 1000))))
            self._seek_slider.blockSignals(False)

    def _on_playing_changed(self, playing: bool) -> None:
        self._btn_play.setText("❚❚" if playing else "▶")
        self._update_status_pill()

    def _on_capture_changed(self, active: bool) -> None:
        self._capture_quick_btn.setText("■ Stop Capture" if active else "⚡ Live Capture")
        self._capture_spatial_btn.setText("Stop Capture" if active else "Start Capture")
        self._apply_button_styles()
        self._update_status_pill()

    def _on_export_finished(self, ok: bool, detail: str) -> None:
        self._btn_export.setEnabled(True)
        self._btn_export.setText("Export WAV")
        self._decode_bar.setVisible(False)
        if ok:
            self._on_status(f"Exported: {Path(detail).name}", "info")
            if not self._headless_capture:
                QMessageBox.information(self, "Export Complete", f"Saved processed audio to:\n{detail}")
        else:
            self._on_status(f"Export failed: {detail}", "error")
            if not self._headless_capture:
                QMessageBox.warning(self, "Export Failed", detail)

    def _on_sleep_remaining(self, sec: int) -> None:
        if sec <= 0:
            self._sleep_lbl.setText("Off")
            self._sleep_minutes = 0
        else:
            self._sleep_lbl.setText(f"{sec // 60:02d}:{sec % 60:02d}")
        self._apply_button_styles()

    def _on_sleep_finished(self) -> None:
        self._on_status("Sleep timer finished — playback stopped.", "info")
        self._sleep_lbl.setText("Off")
        self._sleep_minutes = 0
        self._apply_button_styles()

    # ------------------------------------------------------------------
    # Rendering & Styling
    # ------------------------------------------------------------------
    def _on_anim_tick(self) -> None:
        if self._shutting_down or not self.isVisible() or self.isMinimized():
            return
        cur_tab = self._stack.currentIndex()
        if cur_tab not in (0, 2):
            return
        meters = self.engine.get_meters()
        active_audio = self.engine.is_playing or self.engine.is_capturing
        if cur_tab == 0:
            self._spectrum.update_data(meters.bands, self._state.theme, self._state.enabled, active_audio)
        elif cur_tab == 2:
            self._radar.update_state(
                self._state,
                orbit_phase=meters.orbit_phase if active_audio else None,
                step=True,
            )

    def _apply_all_ui(self, immediate_save: bool = False) -> None:
        self.engine.update_state(self._state)
        th = self._state.theme
        self._root.set_theme(th)
        self._power_btn.set_state(self._state.enabled, th)

        # Hero
        preset_obj = next((p for p in OMNI_PRESETS if p.name == self._state.selected_preset), None)
        self._hero_name.setText(self._state.selected_preset)
        base_tagline = (
            preset_obj.tagline if preset_obj else f"Custom curve • {self._state.reverb_mode.label} reverb • {self._state.playback_speed:.2f}x"
        )
        if self._state.focus_mode != AudioFocus.FULL:
            base_tagline = f"{base_tagline}  •  Focus: {self._state.focus_mode.label}"
        self._hero_tagline.setText(base_tagline)
        self._focus_desc_lbl.setText(self._state.focus_mode.description)
        self._focus_desc_mixer.setText(self._state.focus_mode.description)
        self._hero_card.setStyleSheet(
            f"#StudioCard {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {th.container}, stop:0.65 {STUDIO_SURFACE}, stop:1 #111321); "
            f"border: 1px solid rgba(255,255,255,0.12); border-radius: 20px; }}"
        )
        self._pill_bass._val_label.setText(f"{self._state.bass_db:+.0f} dB")  # type: ignore[attr-defined]
        self._pill_bass._val_label.setStyleSheet(f"color: {th.on_dark_text}; font-size: 12px; font-weight: 800; border: none; background: transparent;")  # type: ignore[attr-defined]
        rev_txt = "Off" if self._state.reverb_mode == ReverbMode.OFF else f"{int(round(self._state.reverb_amount * 100))}%"
        self._pill_reverb._val_label.setText(rev_txt)  # type: ignore[attr-defined]
        self._pill_reverb._val_label.setStyleSheet(f"color: {th.on_dark_text}; font-size: 12px; font-weight: 800; border: none; background: transparent;")  # type: ignore[attr-defined]
        self._pill_speed._val_label.setText(f"{self._state.playback_speed:.2f}x")  # type: ignore[attr-defined]
        self._pill_speed._val_label.setStyleSheet(f"color: {th.on_dark_text}; font-size: 12px; font-weight: 800; border: none; background: transparent;")  # type: ignore[attr-defined]
        sp_txt = "8D ON" if self._state.eight_d else f"{int(round(self._state.surround_3d / 10))}%"
        self._pill_spatial._val_label.setText(sp_txt)  # type: ignore[attr-defined]
        self._pill_spatial._val_label.setStyleSheet(f"color: {th.on_dark_text}; font-size: 12px; font-weight: 800; border: none; background: transparent;")  # type: ignore[attr-defined]

        # Preset cards
        for name, card in self._preset_cards.items():
            card.set_selected(name == self._state.selected_preset, th)

        # Sliders & curves
        self._eq_curve.set_state(self._state)
        for sl, val in (
            (self._sl_bass, self._state.bass_db),
            (self._sl_mid, self._state.mid_db),
            (self._sl_treble, self._state.treble_db),
            (self._sl_loud, float(self._state.loudness_boost_mb)),
            (self._sl_reverb, self._state.reverb_amount),
            (self._sl_speed, self._state.playback_speed),
            (self._sl_surround, float(self._state.surround_3d)),
            (self._sl_eight_d_rate, self._state.eight_d_rate),
        ):
            sl.set_value(val)
            sl.apply_theme(th)

        self._eight_d_btn.setText("8D Rotating Orbit: ON" if self._state.eight_d else "8D Rotating Orbit: OFF")
        self._vol_slider.blockSignals(True)
        self._vol_slider.setValue(int(round(self._state.master_volume * 100)))
        self._vol_slider.blockSignals(False)

        self._ver_badge.setStyleSheet(
            f"color: #FFFFFF; background: {th.primary}; border-radius: 6px; padding: 2px 7px; font-size: 9px; font-weight: 800;"
        )
        self._decode_bar.setStyleSheet(
            f"QProgressBar {{ background: rgba(255,255,255,0.08); border-radius: 2px; border: none; }}"
            f"QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {th.primary}, stop:1 {th.secondary}); border-radius: 2px; }}"
        )
        self._stem_bar.setStyleSheet(
            f"QProgressBar {{ background: rgba(255,255,255,0.08); border-radius: 2px; border: none; }}"
            f"QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {th.primary}, stop:1 {th.secondary}); border-radius: 2px; }}"
        )
        self._apply_button_styles()
        self._update_status_pill()

        slider_css = f"""
            QSlider::groove:horizontal {{ height: 5px; background: rgba(255,255,255,0.12); border-radius: 2px; }}
            QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {th.primary}, stop:1 {th.secondary}); border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: #FFFFFF; border: 2px solid {th.primary}; width: 12px; height: 12px; margin: -4px 0; border-radius: 7px; }}
        """
        self._seek_slider.setStyleSheet(slider_css)
        self._vol_slider.setStyleSheet(slider_css)

        if immediate_save:
            self._save_timer.stop()
            save_state(self._state)
        else:
            self._save_timer.start()

    def _apply_button_styles(self) -> None:
        th = self._state.theme

        def chip_style(active: bool, rad: int = 10) -> str:
            if active:
                return (
                    f"QPushButton {{ color: #FFFFFF; font-size: 11px; font-weight: 700; padding: 5px 12px; "
                    f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {th.primary}, stop:1 {th.secondary}); "
                    f"border: none; border-radius: {rad}px; }}"
                )
            return (
                f"QPushButton {{ color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; font-weight: 600; padding: 5px 12px; "
                f"background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10); border-radius: {rad}px; }}"
                f"QPushButton:hover {{ color: #FFFFFF; background: rgba(255,255,255,0.12); }}"
            )

        cur_tab = self._stack.currentIndex()
        for idx, b in enumerate(self._tab_btns):
            b.setStyleSheet(chip_style(idx == cur_tab, rad=10))

        for cat, b in self._category_btns.items():
            b.setStyleSheet(chip_style(cat == self._active_category, rad=12))

        for rm, b in self._reverb_btns.items():
            b.setStyleSheet(chip_style(rm == self._state.reverb_mode, rad=9))

        for sv, b in self._speed_btns.items():
            b.setStyleSheet(chip_style(abs(sv - self._state.playback_speed) < 0.015, rad=9))

        for fm, b in self._focus_btns_modes.items():
            b.setStyleSheet(chip_style(fm == self._state.focus_mode, rad=11))

        for fm, b in self._focus_btns_mixer.items():
            b.setStyleSheet(chip_style(fm == self._state.focus_mode, rad=10))

        ai_highlight = self.engine.has_ai_stems or (self.engine.has_track and self._state.focus_mode != AudioFocus.FULL)
        self._btn_ai_separate.setStyleSheet(chip_style(ai_highlight, rad=11))
        self._btn_ai_separate_mixer.setStyleSheet(chip_style(ai_highlight, rad=10))
        live_ai_on = self._state.live_ai_enabled
        self._btn_live_ai.setText("AI Live: ON" if live_ai_on else "AI Live: OFF")
        self._btn_live_ai_mixer.setText("AI Live: ON" if live_ai_on else "AI Live: OFF")
        self._btn_live_ai.setStyleSheet(
            f"QPushButton {{ color: {'#FFFFFF' if live_ai_on else STUDIO_TEXT_SECONDARY}; font-size: 9px; font-weight: 800; padding: 2px 8px; "
            f"background: {'rgba(16,185,129,0.28)' if live_ai_on else 'rgba(255,255,255,0.06)'}; "
            f"border: 1px solid {STATUS_LIVE if live_ai_on else 'rgba(255,255,255,0.12)'}; border-radius: 7px; }}"
        )
        self._btn_live_ai_mixer.setStyleSheet(chip_style(live_ai_on, rad=10))

        for theme, b in self._theme_btns.items():
            active = theme == self._state.theme
            b.setStyleSheet(
                f"QPushButton {{ color: {'#FFFFFF' if active else STUDIO_TEXT_SECONDARY}; font-size: 12px; font-weight: 700; "
                f"background: {theme.container if active else STUDIO_SURFACE_ELEVATED}; "
                f"border: {'2px solid ' + theme.primary if active else '1px solid rgba(255,255,255,0.10)'}; border-radius: 12px; }}"
            )

        for m, b in self._sleep_btns.items():
            b.setStyleSheet(chip_style(m == self._sleep_minutes, rad=9))

        self._eight_d_btn.setStyleSheet(chip_style(self._state.eight_d, rad=12))
        self._auto_route_btn.setText("Auto-Route All Apps: ON" if self._state.auto_route_all_apps else "Auto-Route All Apps: OFF")
        self._auto_route_btn.setStyleSheet(chip_style(self._state.auto_route_all_apps, rad=9))
        self._auto_btn.setStyleSheet(chip_style(False, rad=9))
        self._btn_win_sound.setStyleSheet(chip_style(False, rad=9))
        self._btn_per_app.setStyleSheet(chip_style(False, rad=9))
        self._btn_vbcable.setStyleSheet(chip_style(False, rad=9))
        self._capture_quick_btn.setStyleSheet(chip_style(self.engine.is_capturing, rad=12))
        self._capture_spatial_btn.setStyleSheet(chip_style(self.engine.is_capturing, rad=12))
        self._reset_eq_btn.setStyleSheet(chip_style(False, rad=9))
        self._ref_btn.setStyleSheet(chip_style(False, rad=9))
        self._btn_open.setStyleSheet(chip_style(True, rad=10))
        self._btn_demo.setStyleSheet(chip_style(False, rad=10))
        self._btn_export.setStyleSheet(chip_style(False, rad=10))
        self._btn_play.setStyleSheet(chip_style(self.engine.is_playing, rad=18))
        self._btn_stop.setStyleSheet(chip_style(False, rad=17))
        self._btn_loop.setStyleSheet(chip_style(self._state.loop_track, rad=17))

        win_btn_css = (
            f"QPushButton {{ color: {STUDIO_TEXT_SECONDARY}; font-size: 12px; font-weight: 700; "
            f"background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.11); border-radius: 8px; padding: 0px; }}"
            f"QPushButton:hover {{ color: #FFFFFF; background: rgba(255,255,255,0.16); }}"
        )
        win_close_css = (
            f"QPushButton {{ color: {STATUS_ERROR}; font-size: 11px; font-weight: 800; "
            f"background: rgba(248,113,113,0.10); border: 1px solid rgba(248,113,113,0.28); border-radius: 8px; padding: 0px; }}"
            f"QPushButton:hover {{ color: #FFFFFF; background: rgba(239,68,68,0.85); border-color: rgba(239,68,68,0.95); }}"
        )
        self._btn_win_min.setStyleSheet(win_btn_css)
        self._btn_win_max.setStyleSheet(win_btn_css)
        self._btn_win_resize.setStyleSheet(win_btn_css)
        self._btn_win_close.setStyleSheet(win_close_css)

        for b in (self._btn_size_compact, self._btn_size_std, self._btn_size_wide, self._btn_win_max_tab, self._btn_min_tab, self._btn_hide_tray_tab):
            b.setStyleSheet(chip_style(False, rad=9))
        self._btn_tray_close_opt.setText("Close to Tray: ON" if self._state.close_to_tray else "Close to Tray: OFF")
        self._btn_tray_close_opt.setStyleSheet(chip_style(self._state.close_to_tray, rad=9))
        self._btn_ontop_opt.setText("Always on Top: ON" if self._state.always_on_top else "Always on Top: OFF")
        self._btn_ontop_opt.setStyleSheet(chip_style(self._state.always_on_top, rad=9))
        self._btn_quit_tab.setStyleSheet(
            "QPushButton { color: #FFFFFF; font-size: 11px; font-weight: 700; padding: 5px 12px; "
            "background: rgba(239,68,68,0.75); border: 1px solid rgba(248,113,113,0.55); border-radius: 9px; }"
            "QPushButton:hover { background: rgba(239,68,68,0.95); }"
        )

        combo_css = f"""
            QComboBox {{ color: {STUDIO_TEXT_PRIMARY}; background: {STUDIO_SURFACE_ELEVATED};
                border: 1px solid rgba(255,255,255,0.14); border-radius: 10px; padding: 7px 12px; font-size: 12px; }}
            QComboBox::drop-down {{ border: none; width: 24px; }}
            QComboBox QAbstractItemView {{ background: #14182B; color: {STUDIO_TEXT_PRIMARY}; selection-background-color: {th.primary}; }}
        """
        self._cmb_capture.setStyleSheet(combo_css)
        self._cmb_output.setStyleSheet(combo_css)

    @staticmethod
    def _fmt_time(sec: float) -> str:
        s = max(0, int(sec))
        return f"{s // 60}:{s % 60:02d}"
