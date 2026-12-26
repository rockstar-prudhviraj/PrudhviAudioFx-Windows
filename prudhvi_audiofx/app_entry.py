from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from . import APP_EDITION, APP_NAME, APP_VERSION
from .assets import load_qt_icon
from .preferences import setup_logging
from .studio_window import StudioWindow
from .windows_routing import restore_default_output

_IPC_NAME = "PrudhviAudioFx-SingleInstance"
_logger = logging.getLogger("PrudhviAudioFx")


def _install_exception_hooks() -> None:
    prev_excepthook = sys.excepthook

    def _handle_sys_exception(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            prev_excepthook(exc_type, exc_value, exc_tb)
            return
        try:
            restore_default_output()
        except Exception:
            pass
        _logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
        prev_excepthook(exc_type, exc_value, exc_tb)

    sys.excepthook = _handle_sys_exception

    def _handle_thread_exception(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not None and issubclass(args.exc_type, SystemExit):
            return
        thread_name = args.thread.name if args.thread is not None else "unknown"
        _logger.critical(
            "Unhandled exception in thread '%s'",
            thread_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    threading.excepthook = _handle_thread_exception


def _extract_audio_arg(argv: list[str]) -> str | None:
    for arg in argv[1:]:
        if not arg or arg.startswith("-"):
            continue
        p = Path(arg)
        if p.is_file():
            return str(p.resolve())
    return None


def _notify_existing_instance(audio_path: str | None) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(_IPC_NAME)
    if not sock.waitForConnected(250):
        return False
    payload = f"OPEN:{audio_path}" if audio_path else "SHOW"
    sock.write(payload.encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(300)
    sock.disconnectFromServer()
    return True


def _start_single_instance_server(win: StudioWindow) -> QLocalServer:
    # Remove any stale socket left behind by an OS power cut or forced termination.
    QLocalServer.removeServer(_IPC_NAME)
    server = QLocalServer(win)
    if not server.listen(_IPC_NAME):
        _logger.warning("Single-instance server could not listen: %s", server.errorString())
        return server

    def _on_new_connection() -> None:
        while server.hasPendingConnections():
            client = server.nextPendingConnection()
            if client is None:
                continue

            def _read_and_handle(c: QLocalSocket = client) -> None:
                try:
                    raw = bytes(c.readAll()).decode("utf-8", errors="ignore").strip()
                    if raw.startswith("OPEN:"):
                        candidate = raw[5:].strip()
                        if candidate and Path(candidate).is_file():
                            win.engine.load_file(candidate)
                    win._restore_window()
                    win.raise_()
                except Exception:
                    _logger.exception("Failed handling single-instance IPC message")
                finally:
                    c.disconnectFromServer()
                    c.deleteLater()

            if client.bytesAvailable() > 0:
                _read_and_handle()
            else:
                client.readyRead.connect(_read_and_handle)
                client.disconnected.connect(client.deleteLater)

    server.newConnection.connect(_on_new_connection)
    return server


def main() -> int:
    setup_logging()
    _install_exception_hooks()
    _logger.info("Starting %s v%s (%s)", APP_NAME, APP_VERSION, APP_EDITION)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    app.setWindowIcon(load_qt_icon())

    audio_arg = _extract_audio_arg(sys.argv)
    if _notify_existing_instance(audio_arg):
        _logger.info("Forwarded launch request to existing instance and exited.")
        return 0

    # If a previous run terminated unexpectedly (e.g. power cut) while auto-routing all apps,
    # restore the user's real speakers/headphones immediately.
    restored = restore_default_output()
    if restored:
        _logger.info("Recovered orphaned Windows default output back to '%s'", restored)

    win = StudioWindow()
    server = _start_single_instance_server(win)
    app.aboutToQuit.connect(server.close)
    win.show()

    # If launched with a valid audio file argument ("Open with PrudhviAudioFx"), load it immediately.
    if audio_arg:
        win.engine.load_file(audio_arg)

    code = app.exec()
    _logger.info("Exited cleanly with code %d", code)
    return code
