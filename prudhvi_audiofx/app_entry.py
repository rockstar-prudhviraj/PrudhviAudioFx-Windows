from __future__ import annotations

import atexit
import faulthandler
import json
import logging
import sys
import threading
import time
import traceback
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_EDITION, APP_NAME, APP_VERSION
from .assets import load_qt_icon
from .models import AudioFocus, EngineMode
from .preferences import config_dir, load_state, log_path, save_state, setup_logging
from .studio_window import StudioWindow
from .windows_routing import restore_default_output

_IPC_NAME = "PrudhviAudioFx-SingleInstance"
_CRASH_LOG_MAX_BYTES = 256 * 1024
_CRASH_LOOP_WINDOW_SEC = 15.0
_logger = logging.getLogger("PrudhviAudioFx")
_crash_log_fh: TextIO | None = None
_crash_log_lock = threading.Lock()
_atexit_registered = False


def crash_log_path() -> Path:
    return config_dir() / "crash.log"


def crash_state_path() -> Path:
    return config_dir() / "crash_state.json"


def _emergency_restore_audio() -> None:
    try:
        restore_default_output()
    except Exception:
        pass


def _write_crash_log(header: str, detail: str) -> None:
    try:
        with _crash_log_lock:
            p = crash_log_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            entry = f"\n=== [{ts}] {APP_NAME} v{APP_VERSION} | {header} ===\n{detail}\n"
            if p.exists() and (p.stat().st_size + len(entry)) > _CRASH_LOG_MAX_BYTES:
                keep = _CRASH_LOG_MAX_BYTES // 2
                with p.open("rb") as rf:
                    size = rf.seek(0, 2)
                    rf.seek(max(0, size - keep))
                    tail = rf.read().decode("utf-8", errors="ignore")
                p.write_text("[...truncated older entries...]\n" + tail + entry, encoding="utf-8")
            else:
                with p.open("a", encoding="utf-8") as fh:
                    fh.write(entry)
    except Exception:
        pass


def _enable_faulthandler() -> None:
    """Capture native C / DLL / ONNX / WASAPI segfaults cleanly even under PyInstaller console=False."""
    global _crash_log_fh
    try:
        p = crash_log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > _CRASH_LOG_MAX_BYTES:
            p.write_text("", encoding="utf-8")
        _crash_log_fh = p.open("a", encoding="utf-8")
        faulthandler.enable(file=_crash_log_fh, all_threads=True)
    except Exception:
        _crash_log_fh = None


def _close_faulthandler() -> None:
    global _crash_log_fh
    try:
        if faulthandler.is_enabled():
            faulthandler.disable()
    except Exception:
        pass
    if _crash_log_fh is not None:
        try:
            _crash_log_fh.flush()
            _crash_log_fh.close()
        except Exception:
            pass
        _crash_log_fh = None


def _install_qt_message_handler() -> None:
    def _qt_handler(msg_type: QtMsgType, _context, message: str) -> None:
        if msg_type == QtMsgType.QtDebugMsg:
            return
        if msg_type == QtMsgType.QtInfoMsg:
            _logger.info("Qt: %s", message)
        elif msg_type == QtMsgType.QtWarningMsg:
            _logger.warning("Qt: %s", message)
        elif msg_type == QtMsgType.QtCriticalMsg:
            _logger.error("Qt Critical: %s", message)
            _write_crash_log("Qt Critical", message)
        elif msg_type == QtMsgType.QtFatalMsg:
            _emergency_restore_audio()
            _logger.critical("Qt Fatal: %s", message)
            _write_crash_log("Qt Fatal", message)

    qInstallMessageHandler(_qt_handler)


def _install_exception_hooks() -> None:
    global _atexit_registered
    prev_excepthook = sys.excepthook

    def _handle_sys_exception(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            prev_excepthook(exc_type, exc_value, exc_tb)
            return
        _emergency_restore_audio()
        tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
        _write_crash_log("Unhandled Main Exception", tb_text)
        prev_excepthook(exc_type, exc_value, exc_tb)

    sys.excepthook = _handle_sys_exception

    def _handle_thread_exception(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not None and issubclass(args.exc_type, SystemExit):
            return
        thread_name = args.thread.name if args.thread is not None else "unknown"
        tb_text = "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        )
        _logger.critical(
            "Unhandled exception in thread '%s'",
            thread_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        _write_crash_log(f"Unhandled Thread Exception ({thread_name})", tb_text)

    threading.excepthook = _handle_thread_exception

    if not _atexit_registered:
        atexit.register(_emergency_restore_audio)
        atexit.register(_close_faulthandler)
        _atexit_registered = True


def check_and_mark_session(state_file: Path | None = None) -> tuple[bool, bool]:
    """Detect prior unclean exit and rapid crash loop.

    Returns (recovered_from_unclean_exit, enter_safe_mode).
    """
    target = state_file or crash_state_path()
    now = time.time()
    unclean = False
    safe_mode = False
    streak = 0
    try:
        if target.exists():
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("active"):
                unclean = True
                prev_ts = float(raw.get("started_at", 0.0) or 0.0)
                prev_streak = int(raw.get("crash_streak", 0) or 0)
                if 0.0 < (now - prev_ts) <= _CRASH_LOOP_WINDOW_SEC:
                    streak = prev_streak + 1
                    safe_mode = True
                else:
                    streak = 1
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "active": True,
                    "version": APP_VERSION,
                    "started_at": now,
                    "crash_streak": streak,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        tmp.replace(target)
    except Exception:
        pass
    return unclean, safe_mode


def clear_session_marker(state_file: Path | None = None) -> None:
    target = state_file or crash_state_path()
    try:
        if target.exists():
            target.unlink()
    except OSError:
        pass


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


def _show_fatal_dialog(exc: Exception) -> None:
    try:
        QMessageBox.critical(
            None,
            f"{APP_NAME} — Unexpected Error",
            f"Something unexpected happened and {APP_NAME} closed safely to protect your Windows audio.\n\n"
            f"Your default speakers/headphones were restored automatically.\n\n"
            f"Error: {exc}\n"
            f"Logs: {log_path()}",
        )
    except Exception:
        pass


def _run_ai_self_test() -> int:
    """Hidden CLI diagnostic (--self-test-ai): proves ONNX + UVR-MDX-NET run inside the frozen EXE."""
    import math
    import numpy as np

    from .ai_separator import CHUNK_SIZE, MODEL_SR, ORT_AVAILABLE, is_model_ready, model_path, separate_stems
    from .live_ai import LiveAiSeparator

    report: dict[str, object] = {
        "version": APP_VERSION,
        "ort_available": ORT_AVAILABLE,
        "model_ready": is_model_ready(),
        "model_path": str(model_path()),
        "ok": False,
    }
    try:
        sr = MODEL_SR
        n = CHUNK_SIZE
        t = np.arange(n, dtype=np.float32) / sr
        f0 = 280.0 + 18.0 * np.sin(2.0 * math.pi * 5.5 * t)
        ph = np.cumsum(2.0 * math.pi * f0 / sr).astype(np.float32)
        voc_m = (0.5 + 0.5 * np.sin(2.0 * math.pi * 1.2 * t)).astype(np.float32) * (
            0.18 * np.sin(ph) + 0.12 * np.sin(2.0 * ph) + 0.08 * np.sin(3.0 * ph)
        )
        vocal = np.stack([voc_m, voc_m], axis=1).astype(np.float32)
        bass = 0.20 * np.sin(2.0 * math.pi * 80.0 * t)
        inst_ref = np.stack(
            [
                bass + 0.14 * np.sin(2.0 * math.pi * 220.0 * t) + 0.10 * np.sin(2.0 * math.pi * 329.63 * t),
                bass + 0.14 * np.sin(2.0 * math.pi * 221.5 * t) + 0.10 * np.sin(2.0 * math.pi * 440.0 * t),
            ],
            axis=1,
        ).astype(np.float32)
        mix = (vocal + inst_ref).astype(np.float32)

        t0 = time.perf_counter()
        inst_hat, voc_hat = separate_stems(mix, sr)
        dt = time.perf_counter() - t0

        def _corr(a: np.ndarray, b: np.ndarray) -> float:
            af, bf = a.ravel(), b.ravel()
            return float(np.dot(af, bf) / (np.linalg.norm(af) * np.linalg.norm(bf) + 1.0e-12))

        ic = _corr(inst_hat, inst_ref)
        vc = _corr(voc_hat, vocal)
        bleed = _corr(voc_hat, inst_ref)

        # Also prove LiveAiSeparator instantiates & imports cleanly
        live = LiveAiSeparator()
        live_avail = live.is_available
        live.shutdown()

        report.update(
            {
                "infer_sec": round(dt, 3),
                "rtf": round(dt / (n / float(sr)), 3),
                "inst_corr": round(ic, 5),
                "voc_corr": round(vc, 5),
                "cross_bleed_corr": round(bleed, 5),
                "live_ai_available": live_avail,
                "ok": bool(live_avail and ic > 0.99 and vc > 0.99 and abs(bleed) < 0.05),
            }
        )
    except Exception as exc:
        report["error"] = str(exc)

    out_file = config_dir() / "self_test_ai.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report.get("ok") else 1


def main() -> int:
    setup_logging()
    if "--self-test-ai" in sys.argv:
        return _run_ai_self_test()
    _enable_faulthandler()
    _install_exception_hooks()
    _install_qt_message_handler()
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
        _close_faulthandler()
        return 0

    # Recover orphaned Windows default output immediately if a prior run died unexpectedly.
    restored = restore_default_output()
    if restored:
        _logger.info("Recovered orphaned Windows default output back to '%s'", restored)

    unclean, safe_mode = check_and_mark_session()
    if unclean:
        _logger.warning("Previous session did not exit cleanly (safe_mode=%s)", safe_mode)
    if safe_mode:
        # Break rapid crash loops automatically by resetting risky startup modes to safe defaults.
        recovered = replace(
            load_state(),
            engine_mode=EngineMode.PLAYER,
            focus_mode=AudioFocus.FULL,
            live_ai_enabled=False,
        )
        save_state(recovered)
        _logger.warning("Anti-Crash Safe Mode activated: reset to Studio Player / Full Mix / AI Live OFF.")

    win = None
    try:
        win = StudioWindow()
        server = _start_single_instance_server(win)
        app.aboutToQuit.connect(server.close)
        win.show()

        if safe_mode:
            win._on_status("Safe Mode recovered from rapid crash — Live AI temporarily paused", "warn")

        # If launched with a valid audio file argument ("Open with PrudhviAudioFx"), load it immediately.
        if audio_arg:
            win.engine.load_file(audio_arg)

        code = app.exec()
        clear_session_marker()
        _logger.info("Exited cleanly with code %d", code)
        return code
    except Exception as exc:
        _emergency_restore_audio()
        tb_text = traceback.format_exc()
        _logger.critical("Fatal error during run: %s", exc, exc_info=True)
        _write_crash_log("Fatal Runtime Error", tb_text)
        if win is not None:
            try:
                win.engine.shutdown()
            except Exception:
                pass
        _show_fatal_dialog(exc)
        return 1
    finally:
        _close_faulthandler()
