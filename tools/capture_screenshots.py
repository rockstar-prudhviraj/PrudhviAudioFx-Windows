from __future__ import annotations

import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from prudhvi_audiofx.assets import ensure_icon_files
from prudhvi_audiofx.models import OMNI_PRESETS, default_state
from prudhvi_audiofx.studio_window import StudioWindow


def pump(ms: int = 180) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def main() -> int:
    ensure_icon_files(ROOT / "assets")
    out_dir = ROOT / "docs" / "screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))

    slowed = next(p for p in OMNI_PRESETS if p.name == "Slowed + Reverb")
    state = default_state().apply_preset(slowed)
    win = StudioWindow(initial_state=state, headless_capture=True)
    win.resize(1100, 760)
    win.show()
    pump(280)

    # Seed realistic live-looking spectrum bars for polished preview shots
    fake_bands = [
        0.35 + 0.55 * abs(math.sin(i * 0.37 + 0.8)) * math.sin((i / 23.0) * math.pi * 0.88 + 0.15)
        for i in range(24)
    ]

    shots = [
        (0, "01-modes.png"),
        (1, "02-mixer.png"),
        (2, "03-spatial.png"),
        (3, "04-system.png"),
    ]
    for tab_idx, filename in shots:
        win.select_tab(tab_idx)
        for _ in range(8):
            win._spectrum.update_data(fake_bands, win._state.theme, True, True)
            win._radar.update_state(win._state, orbit_phase=1.05, step=False)
        if tab_idx == 2:
            # Show 8D radar orbit node nicely in Spatial tab shot
            eight_d_preset = next(p for p in OMNI_PRESETS if p.name == "8D Orbit")
            win._radar.update_state(win._state.apply_preset(eight_d_preset), orbit_phase=1.05, step=False)
        pump(160)
        pixmap = win.grab()
        pixmap.save(str(out_dir / filename), "PNG")
        print(f"Saved {out_dir / filename} ({pixmap.width()}x{pixmap.height()})")

    win.engine.shutdown()
    win.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
