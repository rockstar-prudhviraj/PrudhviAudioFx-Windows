from __future__ import annotations

import math
from typing import List

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .models import (
    STUDIO_SURFACE,
    STUDIO_SURFACE_ELEVATED,
    STUDIO_TEXT_PRIMARY,
    STUDIO_TEXT_SECONDARY,
    AppTheme,
    OmniFxState,
)


def _qcol(hex_str: str, alpha: int = 255) -> QColor:
    c = QColor(hex_str)
    c.setAlpha(alpha)
    return c


class GlowPowerButton(QWidget):
    toggled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._active = True
        self._theme = AppTheme.PURPLE
        self._hovered = False
        self.setFixedSize(56, 56)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Toggle Audio FX Master Power (Ctrl+E)")

    def set_state(self, active: bool, theme: AppTheme) -> None:
        if self._active != active or self._theme != theme:
            self._active = active
            self._theme = theme
            self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggled.emit()
        super().mousePressEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        r = 21.0

        if self._active:
            glow = QRadialGradient(cx, cy, 28.0)
            glow.setColorAt(0.0, _qcol(self._theme.primary, 130 if self._hovered else 95))
            glow.setColorAt(0.65, _qcol(self._theme.secondary, 45))
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(QPointF(cx, cy), 28.0, 28.0)

            grad = QLinearGradient(cx - r, cy - r, cx + r, cy + r)
            grad.setColorAt(0.0, _qcol(self._theme.primary))
            grad.setColorAt(1.0, _qcol(self._theme.secondary))
            p.setBrush(grad)
            p.setPen(QPen(QColor(255, 255, 255, 80 if self._hovered else 45), 1.4))
            p.drawEllipse(QPointF(cx, cy), r, r)
            icon_color = QColor("#FFFFFF")
        else:
            p.setBrush(_qcol(STUDIO_SURFACE_ELEVATED))
            p.setPen(QPen(QColor(255, 255, 255, 65 if self._hovered else 35), 1.4))
            p.drawEllipse(QPointF(cx, cy), r, r)
            icon_color = _qcol(STUDIO_TEXT_SECONDARY)

        pen = QPen(icon_color, 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        arc_rect = QRectF(cx - 8.0, cy - 7.5, 16.0, 16.0)
        p.drawArc(arc_rect, 128 * 16, 284 * 16)
        p.drawLine(QPointF(cx, cy - 10.0), QPointF(cx, cy - 1.5))


class SpectrumVisualizer(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._display: List[float] = [0.08] * 24
        self._theme = AppTheme.PURPLE
        self._active = True
        self._playing = False
        self._tick = 0.0
        self.setMinimumHeight(88)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def update_data(self, bands: List[float], theme: AppTheme, active: bool, playing: bool) -> None:
        self._theme = theme
        self._active = active
        self._playing = playing
        self._tick += 0.09
        n = len(self._display)
        for i in range(n):
            if active and playing and i < len(bands):
                target = max(0.06, min(1.0, float(bands[i])))
            elif active:
                # Subtle organic studio idle wave
                w1 = math.sin(self._tick * 1.4 + i * 0.42) * 0.5 + 0.5
                w2 = math.sin(self._tick * 0.9 - i * 0.28) * 0.5 + 0.5
                arch = math.sin((i / max(1, n - 1)) * math.pi)
                target = 0.10 + (w1 * 0.16 + w2 * 0.12) * (0.35 + arch * 0.65)
            else:
                target = 0.05
            self._display[i] = self._display[i] * 0.58 + target * 0.42
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        n = len(self._display)
        gap = 5.0
        bar_w = max(3.0, (w - gap * (n - 1)) / n)
        max_h = h - 8.0

        for i, val in enumerate(self._display):
            bh = max(4.0, val * max_h)
            x = i * (bar_w + gap)
            y = h - bh - 4.0

            if self._active:
                t = i / max(1, n - 1)
                c1 = _qcol(self._theme.primary)
                c2 = _qcol(self._theme.secondary)
                top = QColor(
                    int(c1.red() * (1 - t) + c2.red() * t),
                    int(c1.green() * (1 - t) + c2.green() * t),
                    int(c1.blue() * (1 - t) + c2.blue() * t),
                    245 if self._playing else 180,
                )
                bot = QColor(top.red(), top.green(), top.blue(), 65)
                grad = QLinearGradient(x, y, x, y + bh)
                grad.setColorAt(0.0, top.lighter(120))
                grad.setColorAt(1.0, bot)
                p.setBrush(grad)
            else:
                p.setBrush(QColor(255, 255, 255, 32))

            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(x, y, bar_w, bh), bar_w / 2.2, bar_w / 2.2)


class EqCurveWidget(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._bass = 0.0
        self._mid = 0.0
        self._treble = 0.0
        self._theme = AppTheme.PURPLE
        self._enabled = True
        self.setMinimumHeight(148)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_state(self, state: OmniFxState) -> None:
        self._bass = state.bass_db
        self._mid = state.mid_db
        self._treble = state.treble_db
        self._theme = state.theme
        self._enabled = state.enabled
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        pad_x, pad_top, pad_bot = 26.0, 18.0, 26.0
        plot_w = max(10.0, w - pad_x * 2)
        plot_h = max(10.0, h - pad_top - pad_bot)

        # Subtle background card
        p.setBrush(_qcol("#0B0E1A"))
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 16, 16)

        # Horizontal dB grid lines
        grid_pen = QPen(QColor(255, 255, 255, 18), 1.0, Qt.PenStyle.DashLine)
        p.setPen(grid_pen)
        for frac in (0.12, 0.52, 0.90):
            yy = pad_top + plot_h * frac
            p.drawLine(QPointF(pad_x, yy), QPointF(w - pad_x, yy))

        def db_to_y(db: float) -> float:
            norm = (db + 12.0) / 27.0  # -12..+15 dB
            norm = max(0.0, min(1.0, norm))
            return pad_top + plot_h * (1.0 - norm)

        b = self._bass if self._enabled else 0.0
        m = self._mid if self._enabled else 0.0
        t = self._treble if self._enabled else 0.0

        pts = [
            QPointF(pad_x, db_to_y(b * 0.95)),
            QPointF(pad_x + plot_w * 0.18, db_to_y(b)),
            QPointF(pad_x + plot_w * 0.50, db_to_y(m)),
            QPointF(pad_x + plot_w * 0.82, db_to_y(t)),
            QPointF(w - pad_x, db_to_y(t * 0.92)),
        ]

        curve = QPainterPath(pts[0])
        for i in range(len(pts) - 1):
            p0, p1 = pts[i], pts[i + 1]
            cx = (p0.x() + p1.x()) / 2.0
            curve.cubicTo(QPointF(cx, p0.y()), QPointF(cx, p1.y()), p1)

        fill_path = QPainterPath(curve)
        fill_path.lineTo(QPointF(w - pad_x, h - pad_bot))
        fill_path.lineTo(QPointF(pad_x, h - pad_bot))
        fill_path.closeSubpath()

        fill_grad = QLinearGradient(pad_x, pad_top, w - pad_x, h - pad_bot)
        fill_grad.setColorAt(0.0, _qcol(self._theme.primary, 95 if self._enabled else 25))
        fill_grad.setColorAt(0.55, _qcol(self._theme.secondary, 60 if self._enabled else 18))
        fill_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill_grad)
        p.drawPath(fill_path)

        line_grad = QLinearGradient(pad_x, 0, w - pad_x, 0)
        line_grad.setColorAt(0.0, _qcol(self._theme.primary if self._enabled else STUDIO_TEXT_SECONDARY))
        line_grad.setColorAt(1.0, _qcol(self._theme.secondary if self._enabled else STUDIO_TEXT_SECONDARY))
        p.setPen(QPen(QBrush(line_grad), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(curve)

        # Control dots
        for pt in (pts[1], pts[2], pts[3]):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qcol(self._theme.on_dark_text, 70 if self._enabled else 30))
            p.drawEllipse(pt, 9.0, 9.0)
            p.setBrush(QColor("#FFFFFF") if self._enabled else _qcol(STUDIO_TEXT_SECONDARY))
            p.drawEllipse(pt, 4.2, 4.2)

        # Labels
        font = QFont("Segoe UI", 8)
        p.setFont(font)
        p.setPen(_qcol(STUDIO_TEXT_SECONDARY, 190))
        p.drawText(QRectF(pad_x, h - 22, 80, 18), Qt.AlignmentFlag.AlignLeft, "60 Hz • BASS")
        p.drawText(QRectF(w / 2 - 45, h - 22, 90, 18), Qt.AlignmentFlag.AlignCenter, "1 kHz • MID")
        p.drawText(QRectF(w - pad_x - 90, h - 22, 90, 18), Qt.AlignmentFlag.AlignRight, "8 kHz • TREBLE")


class SpatialRadarWidget(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._surround = 0
        self._eight_d = False
        self._eight_d_rate = 0.25
        self._enabled = True
        self._theme = AppTheme.PURPLE
        self._phase = 0.0
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def update_state(self, state: OmniFxState, orbit_phase: float | None = None, step: bool = True) -> None:
        self._surround = state.surround_3d
        self._eight_d = state.eight_d
        self._eight_d_rate = state.eight_d_rate
        self._enabled = state.enabled
        self._theme = state.theme
        if orbit_phase is not None and state.eight_d:
            self._phase = orbit_phase
        elif step and state.enabled and state.eight_d:
            self._phase = (self._phase + 0.06 * (state.eight_d_rate / 0.25)) % (2.0 * math.pi)
        elif step:
            self._phase = (self._phase + 0.025) % (2.0 * math.pi)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        if w < 10.0 or h < 10.0:
            return
        cx, cy = w / 2.0, h / 2.0
        max_r = max(10.0, min(w, h) * 0.41)

        # Ambient background
        bg = QRadialGradient(cx, cy, max_r * 1.25)
        bg.setColorAt(0.0, _qcol(self._theme.primary, 55 if self._enabled else 16))
        bg.setColorAt(0.7, _qcol("#0B0E1A", 240))
        bg.setColorAt(1.0, _qcol("#0B0E1A", 255))
        p.setBrush(bg)
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 18, 18)

        # Concentric rings
        for mult in (0.35, 0.68, 1.0):
            rr = max_r * mult
            p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rr, rr)

        # Crosshairs
        p.setPen(QPen(QColor(255, 255, 255, 18), 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx - max_r, cy), QPointF(cx + max_r, cy))
        p.drawLine(QPointF(cx, cy - max_r), QPointF(cx, cy + max_r))

        # Active stereo spread ellipse
        spread = (self._surround / 1000.0) if self._enabled else 0.0
        if spread > 0.02:
            rx = max_r * (0.28 + spread * 0.68)
            ry = max_r * (0.22 + spread * 0.42)
            p.setPen(QPen(_qcol(self._theme.on_dark_text, 140), 2.0))
            p.setBrush(_qcol(self._theme.primary, 32))
            p.drawEllipse(QPointF(cx, cy), rx, ry)

        # Center listener dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_qcol(STUDIO_TEXT_PRIMARY, 225))
        p.drawEllipse(QPointF(cx, cy), 6.0, 6.0)
        p.setBrush(_qcol(self._theme.primary, 160))
        p.drawEllipse(QPointF(cx, cy), 3.0, 3.0)

        # Orbiting 8D sound node
        if self._enabled and self._eight_d:
            or_r = max_r * 0.85
            nx = cx + math.sin(self._phase) * or_r
            ny = cy - math.cos(self._phase) * or_r * 0.72
            halo = QRadialGradient(nx, ny, 22.0)
            halo.setColorAt(0.0, _qcol(self._theme.secondary, 220))
            halo.setColorAt(0.5, _qcol(self._theme.primary, 95))
            halo.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setBrush(halo)
            p.drawEllipse(QPointF(nx, ny), 22.0, 22.0)
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(nx, ny), 5.5, 5.5)

        # Directional labels
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        p.setPen(_qcol(STUDIO_TEXT_SECONDARY, 180))
        p.drawText(QRectF(cx - 24, cy - max_r - 18, 48, 16), Qt.AlignmentFlag.AlignCenter, "FRONT")
        p.drawText(QRectF(cx - 24, cy + max_r + 3, 48, 16), Qt.AlignmentFlag.AlignCenter, "REAR")
        p.drawText(QRectF(cx - max_r - 22, cy - 8, 20, 16), Qt.AlignmentFlag.AlignCenter, "L")
        p.drawText(QRectF(cx + max_r + 3, cy - 8, 20, 16), Qt.AlignmentFlag.AlignCenter, "R")


class StudioCard(QFrame):
    def __init__(self, parent: QWidget | None = None, radius: int = 18):
        super().__init__(parent)
        self.setObjectName("StudioCard")
        self.setStyleSheet(
            f"#StudioCard {{ background-color: {STUDIO_SURFACE}; "
            f"border: 1px solid rgba(255,255,255,0.09); border-radius: {radius}px; }}"
        )


class PresetCard(QFrame):
    clicked = Signal()

    def __init__(self, name: str, tagline: str, badge_text: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.preset_name = name
        self._selected = False
        self._theme = AppTheme.PURPLE
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(86)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(5)

        top = QHBoxLayout()
        self._title = QLabel(name)
        self._title.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 13px; font-weight: 700; background: transparent; border: none;")
        top.addWidget(self._title)
        top.addStretch()
        self._badge = QLabel(badge_text)
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self._badge)
        layout.addLayout(top)

        self._sub = QLabel(tagline)
        self._sub.setWordWrap(True)
        self._sub.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 11px; background: transparent; border: none;")
        layout.addWidget(self._sub)
        self._apply_style()

    def set_selected(self, selected: bool, theme: AppTheme) -> None:
        self._selected = selected
        self._theme = theme
        self._apply_style()

    def _apply_style(self) -> None:
        if self._selected:
            self.setStyleSheet(
                f"PresetCard {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1, "
                f"stop:0 {self._theme.container}, stop:1 #16182C); "
                f"border: 1.5px solid {self._theme.primary}; border-radius: 15px; }}"
            )
            self._badge.setStyleSheet(
                f"color: #FFFFFF; background-color: {self._theme.primary}; "
                f"border-radius: 7px; padding: 2px 7px; font-size: 9px; font-weight: 700; border: none;"
            )
        else:
            self.setStyleSheet(
                f"PresetCard {{ background-color: {STUDIO_SURFACE}; "
                f"border: 1px solid rgba(255,255,255,0.08); border-radius: 15px; }}"
                f"PresetCard:hover {{ background-color: {STUDIO_SURFACE_ELEVATED}; "
                f"border: 1px solid rgba(255,255,255,0.20); }}"
            )
            self._badge.setStyleSheet(
                f"color: {STUDIO_TEXT_SECONDARY}; background-color: rgba(255,255,255,0.07); "
                f"border-radius: 7px; padding: 2px 7px; font-size: 9px; font-weight: 600; border: none;"
            )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class LabeledSlider(QWidget):
    value_changed = Signal(float)

    def __init__(
        self,
        title: str,
        min_val: float,
        max_val: float,
        step: float,
        initial: float,
        formatter,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._min = min_val
        self._step = step
        self._fmt = formatter

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)

        row = QHBoxLayout()
        self._label = QLabel(title)
        self._label.setStyleSheet(f"color: {STUDIO_TEXT_PRIMARY}; font-size: 12px; font-weight: 600; background: transparent; border: none;")
        self._value = QLabel(self._fmt(initial))
        self._value.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 12px; font-weight: 700; background: transparent; border: none;")
        row.addWidget(self._label)
        row.addStretch()
        row.addWidget(self._value)
        layout.addLayout(row)

        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setMinimum(0)
        self._slider.setMaximum(max(1, int(round((max_val - min_val) / step))))
        self._slider.setValue(int(round((initial - min_val) / step)))
        self._slider.valueChanged.connect(self._on_raw)
        layout.addWidget(self._slider)
        self.apply_theme(AppTheme.PURPLE)

    def _on_raw(self, raw: int) -> None:
        val = self._min + raw * self._step
        if abs(val) < 1e-6:
            val = 0.0
        self._value.setText(self._fmt(val))
        self.value_changed.emit(val)

    def set_value(self, val: float) -> None:
        if abs(val) < 1e-6:
            val = 0.0
        self._slider.blockSignals(True)
        raw = int(round((val - self._min) / self._step))
        self._slider.setValue(max(self._slider.minimum(), min(self._slider.maximum(), raw)))
        self._value.setText(self._fmt(val))
        self._slider.blockSignals(False)

    def apply_theme(self, theme: AppTheme) -> None:
        self._value.setStyleSheet(
            f"color: {theme.on_dark_text}; font-size: 12px; font-weight: 700; background: transparent; border: none;"
        )
        self._slider.setStyleSheet(
            f"""
            QSlider::groove:horizontal {{
                height: 6px;
                background: rgba(255,255,255,0.10);
                border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {theme.primary}, stop:1 {theme.secondary});
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: #FFFFFF;
                border: 2px solid {theme.primary};
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 8px;
            }}
            QSlider::handle:horizontal:hover {{
                background: {theme.on_dark_text};
            }}
            """
        )


def make_metric_pill(label: str, value: str, theme: AppTheme) -> QFrame:
    frame = QFrame()
    frame.setStyleSheet(
        f"QFrame {{ background-color: rgba(255,255,255,0.06); "
        f"border: 1px solid rgba(255,255,255,0.10); border-radius: 10px; }}"
    )
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(10, 5, 10, 5)
    lay.setSpacing(1)
    l1 = QLabel(label)
    l1.setStyleSheet(f"color: {STUDIO_TEXT_SECONDARY}; font-size: 9px; font-weight: 700; border: none; background: transparent;")
    l2 = QLabel(value)
    l2.setStyleSheet(f"color: {theme.on_dark_text}; font-size: 12px; font-weight: 800; border: none; background: transparent;")
    lay.addWidget(l1)
    lay.addWidget(l2)
    frame._val_label = l2  # type: ignore[attr-defined]
    return frame
