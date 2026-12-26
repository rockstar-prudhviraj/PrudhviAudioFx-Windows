from __future__ import annotations

import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from . import APP_NAME
from .assets import load_qt_icon
from .studio_window import StudioWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    app.setWindowIcon(load_qt_icon())

    win = StudioWindow()
    win.show()
    # If launched with an audio file argument (e.g. "Open with PrudhviAudioFx"), load it immediately
    if len(sys.argv) > 1:
        win.engine.load_file(sys.argv[1])
    return app.exec()
