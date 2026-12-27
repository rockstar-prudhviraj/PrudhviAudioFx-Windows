from __future__ import annotations

import json
import math
import tempfile
import threading
import time
import unittest
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QCoreApplication

from prudhvi_audiofx.audio_engine import AudioDeviceInfo, AudioEngine, _normalize_device_name
from prudhvi_audiofx.dsp_bridge import RealTimeDsp
from prudhvi_audiofx.models import (
    OMNI_PRESETS,
    AppTheme,
    AudioFocus,
    OmniFxState,
    ReverbMode,
    default_state,
)
from prudhvi_audiofx.preferences import _safe_bool, load_state, save_state
from prudhvi_audiofx.windows_routing import (
    is_virtual_audio_device,
    pick_best_all_apps_pair,
    virtual_device_score,
)


class TestModelsAndPreferences(unittest.TestCase):
    def test_fourteen_presets_defined(self):
        names = {p.name for p in OMNI_PRESETS}
        self.assertEqual(len(OMNI_PRESETS), 14)
        for required in ("Slowed + Reverb", "Ultra Slowed", "Nightcore", "Lo-Fi Chill", "8D Orbit", "Bass Boost", "Flat"):
            self.assertIn(required, names)

    def test_state_sanitizes_nan_infinity_and_bounds(self):
        bad = OmniFxState(
            selected_preset="   ",
            bass_db=float("nan"),
            mid_db=float("inf"),
            treble_db=float("-inf"),
            surround_3d=99999,
            eight_d_rate=float("nan"),
            loudness_boost_mb=-500,
            reverb_amount=5.0,
            playback_speed=float("nan"),
            master_volume=9.0,
        ).sanitized()
        self.assertEqual(bad.selected_preset, "Custom")
        self.assertTrue(math.isfinite(bad.bass_db))
        self.assertTrue(math.isfinite(bad.mid_db))
        self.assertTrue(math.isfinite(bad.treble_db))
        self.assertEqual(bad.surround_3d, 1000)
        self.assertEqual(bad.loudness_boost_mb, 0)
        self.assertEqual(bad.reverb_amount, 1.0)
        self.assertEqual(bad.playback_speed, 1.0)
        self.assertEqual(bad.master_volume, 1.5)

    def test_safe_bool_string_parsing(self):
        self.assertFalse(_safe_bool("false", True))
        self.assertFalse(_safe_bool("0", True))
        self.assertFalse(_safe_bool("off", True))
        self.assertFalse(_safe_bool("no", True))
        self.assertTrue(_safe_bool("true", False))
        self.assertTrue(_safe_bool("1", False))
        self.assertTrue(_safe_bool("yes", False))
        self.assertTrue(_safe_bool("on", False))
        self.assertTrue(_safe_bool(True, False))
        self.assertFalse(_safe_bool(False, True))
        self.assertTrue(_safe_bool("garbage", True))
        self.assertFalse(_safe_bool("garbage", False))

    def test_preferences_roundtrip_and_corruption_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            original = replace(
                default_state(),
                selected_preset="Nightcore",
                theme=AppTheme.BLUE,
                playback_speed=1.22,
                eight_d=True,
                bass_db=9.5,
            )
            self.assertTrue(save_state(original, p))
            loaded = load_state(p)
            self.assertEqual(loaded.selected_preset, "Nightcore")
            self.assertEqual(loaded.theme, AppTheme.BLUE)
            self.assertAlmostEqual(loaded.playback_speed, 1.22, places=3)
            self.assertTrue(loaded.eight_d)

            # String booleans must not silently coerce "false" -> True
            raw = json.loads(p.read_text(encoding="utf-8"))
            raw["enabled"] = "false"
            raw["eight_d"] = "false"
            raw["loop_track"] = "true"
            p.write_text(json.dumps(raw), encoding="utf-8")
            parsed = load_state(p)
            self.assertFalse(parsed.enabled)
            self.assertFalse(parsed.eight_d)
            self.assertTrue(parsed.loop_track)

            # Corrupt JSON should gracefully fall back to defaults
            p.write_text("{corrupt json!!!", encoding="utf-8")
            recovered = load_state(p)
            self.assertEqual(recovered.selected_preset, default_state().selected_preset)

            # NaN injected into save_state is sanitized before write (allow_nan=False)
            nan_state = replace(default_state(), bass_db=float("nan"), master_volume=float("inf"))
            self.assertTrue(save_state(nan_state, p))
            saved_text = p.read_text(encoding="utf-8")
            self.assertNotIn("NaN", saved_text)
            self.assertNotIn("Infinity", saved_text)


class TestNativeDsp(unittest.TestCase):
    def test_native_dll_loaded(self):
        dsp = RealTimeDsp(48000)
        try:
            self.assertTrue(dsp.is_native, "Expected native prudhvi_dsp.dll to be loaded")
        finally:
            dsp.close()

    def test_handles_nan_inf_and_extreme_sample_rates(self):
        for sr in (8000, 44100, 48000, 96000, 192000):
            dsp = RealTimeDsp(sr)
            try:
                buf = np.array(
                    [float("nan"), float("inf"), float("-inf"), 50.0, -50.0, 0.5, -0.5, 0.0],
                    dtype=np.float32,
                )
                state = OmniFxState(
                    bass_db=15.0,
                    mid_db=-12.0,
                    treble_db=12.0,
                    surround_3d=1000,
                    eight_d=True,
                    eight_d_rate=1.5,
                    loudness_boost_mb=1500,
                    reverb_mode=ReverbMode.LARGE_HALL,
                    reverb_amount=1.0,
                    playback_speed=0.74,
                )
                dsp.process_in_place(buf, state)
                self.assertTrue(np.all(np.isfinite(buf)), f"Non-finite output at sr={sr}")
                self.assertTrue(np.all(np.abs(buf) <= 1.01), f"Unbounded peak at sr={sr}")
            finally:
                dsp.close()

    def test_nan_poison_recovery_in_biquad_reverb_and_meters(self):
        dsp = RealTimeDsp(48000)
        try:
            state = OmniFxState(
                bass_db=9.0,
                mid_db=4.0,
                treble_db=6.0,
                surround_3d=600,
                eight_d=True,
                loudness_boost_mb=600,
                reverb_mode=ReverbMode.LARGE_HALL,
                reverb_amount=0.8,
                playback_speed=0.84,
            )
            poison = np.full(1024, float("nan"), dtype=np.float32)
            dsp.process_in_place(poison, state)
            self.assertTrue(np.all(np.isfinite(poison)))

            t = np.arange(4096, dtype=np.float32) / 48000.0
            s = 0.35 * np.sin(2.0 * np.pi * 220.0 * t)
            clean = np.ascontiguousarray(np.stack([s, s], axis=1).reshape(-1), dtype=np.float32)
            dsp.process_in_place(clean, state)
            self.assertTrue(np.all(np.isfinite(clean)))
            self.assertGreater(float(np.sqrt(np.mean(clean[1024:] ** 2))), 0.05)

            meters = dsp.get_meters()
            self.assertTrue(math.isfinite(meters.rms_left))
            self.assertTrue(math.isfinite(meters.rms_right))
            self.assertTrue(math.isfinite(meters.peak))
            self.assertTrue(all(math.isfinite(b) for b in meters.bands))
        finally:
            dsp.close()

    def test_denormal_silence_stays_clean_and_fast(self):
        dsp = RealTimeDsp(48000)
        try:
            state = OmniFxState(
                bass_db=10.0,
                mid_db=2.0,
                treble_db=4.0,
                reverb_mode=ReverbMode.LARGE_HALL,
                reverb_amount=0.9,
                playback_speed=1.0,
            )
            impulse = np.zeros(512, dtype=np.float32)
            impulse[0] = 0.8
            impulse[1] = 0.8
            dsp.process_in_place(impulse, state)

            silent = np.zeros(1024, dtype=np.float32)
            t0 = time.perf_counter()
            for _ in range(500):
                silent.fill(0.0)
                dsp.process_in_place(silent, state)
            elapsed = time.perf_counter() - t0
            self.assertTrue(np.all(np.isfinite(silent)))
            self.assertLess(elapsed, 3.0, f"Denormal slowdown suspected: {elapsed:.2f}s")
        finally:
            dsp.close()

    def test_bypass_toggle_clears_stale_reverb_tail(self):
        dsp = RealTimeDsp(48000)
        try:
            active_state = OmniFxState(
                reverb_mode=ReverbMode.LARGE_HALL,
                reverb_amount=1.0,
                playback_speed=1.0,
                enabled=True,
                master_volume=1.0,
            )
            bypass_state = replace(active_state, enabled=False)
            imp = np.zeros(2048, dtype=np.float32)
            imp[0] = 0.9
            imp[1] = 0.9
            dsp.process_in_place(imp, active_state)

            # Toggle bypass off, then back on with silence -> stale tail must be cleared
            sil = np.zeros(1024, dtype=np.float32)
            dsp.process_in_place(sil, bypass_state)
            sil.fill(0.0)
            dsp.process_in_place(sil, active_state)
            self.assertLess(float(np.max(np.abs(sil))), 1e-4, "Stale reverb tail leaked after bypass toggle")
        finally:
            dsp.close()

    def test_slowed_reverb_creates_tail_after_impulse(self):
        dsp = RealTimeDsp(48000)
        try:
            buf = np.zeros(4800 * 2, dtype=np.float32)
            buf[0] = 0.9
            buf[1] = 0.9
            preset = next(p for p in OMNI_PRESETS if p.name == "Slowed + Reverb")
            state = default_state().apply_preset(preset)
            dsp.process_in_place(buf, state)
            tail_energy = float(np.sum(np.abs(buf[4000:])))
            self.assertGreater(tail_energy, 0.5, "Expected reverb tail energy after impulse")
            self.assertTrue(np.all(np.isfinite(buf)))
        finally:
            dsp.close()

    def test_eight_d_orbit_modulates_stereo_balance(self):
        dsp = RealTimeDsp(48000)
        try:
            t = np.arange(24000, dtype=np.float32) / 48000.0
            mono = 0.4 * np.sin(2.0 * np.pi * 440.0 * t)
            buf = np.ascontiguousarray(np.stack([mono, mono], axis=1).reshape(-1), dtype=np.float32)
            state = OmniFxState(
                bass_db=0.0, mid_db=0.0, treble_db=0.0,
                surround_3d=0, eight_d=True, eight_d_rate=1.0,
                reverb_mode=ReverbMode.OFF, playback_speed=1.0,
            )
            dsp.process_in_place(buf, state)
            left = buf[0::2]
            right = buf[1::2]
            diff = float(np.max(np.abs(left - right)))
            self.assertGreater(diff, 0.1, "Expected 8D orbit to pan between left and right")
        finally:
            dsp.close()

    def test_bass_boost_increases_low_freq_energy(self):
        t = np.arange(4096, dtype=np.float32) / 48000.0
        sub = 0.25 * np.sin(2.0 * np.pi * 80.0 * t)
        flat_buf = np.ascontiguousarray(np.stack([sub, sub], axis=1).reshape(-1), dtype=np.float32)
        boost_buf = flat_buf.copy()

        d1 = RealTimeDsp(48000)
        d2 = RealTimeDsp(48000)
        try:
            flat_state = OmniFxState(bass_db=0.0, mid_db=0.0, treble_db=0.0, reverb_mode=ReverbMode.OFF, playback_speed=1.0, surround_3d=0, loudness_boost_mb=0)
            boost_state = replace(flat_state, bass_db=12.0)
            d1.process_in_place(flat_buf, flat_state)
            d2.process_in_place(boost_buf, boost_state)
            e_flat = float(np.sqrt(np.mean(flat_buf[2000:] ** 2)))
            e_boost = float(np.sqrt(np.mean(boost_buf[2000:] ** 2)))
            self.assertGreater(e_boost, e_flat * 1.8)
        finally:
            d1.close()
            d2.close()

    def test_full_scale_square_wave_and_edge_lengths(self):
        dsp = RealTimeDsp(48000)
        try:
            dsp.process_in_place(np.array([], dtype=np.float32), default_state())
            dsp.process_in_place(np.array([0.5], dtype=np.float32), default_state())
            sq = np.ascontiguousarray(np.tile([1.0, -1.0], 2049).astype(np.float32))
            state = OmniFxState(
                bass_db=15.0, mid_db=12.0, treble_db=12.0,
                loudness_boost_mb=1500, surround_3d=1000, eight_d=True,
                reverb_mode=ReverbMode.LARGE_HALL, reverb_amount=1.0, playback_speed=0.74,
            )
            dsp.process_in_place(sq, state)
            self.assertTrue(np.all(np.isfinite(sq)))
            self.assertTrue(np.all(np.abs(sq) <= 1.0))
            meters = dsp.get_meters()
            self.assertEqual(len(meters.bands), 24)
            self.assertGreater(meters.peak, 0.1)
        finally:
            dsp.close()

    def test_bypass_leaves_signal_clean(self):
        dsp = RealTimeDsp(48000)
        try:
            buf = np.array([0.2, -0.2, 0.4, -0.4, 0.1, -0.1] * 32, dtype=np.float32)
            orig = buf.copy()
            state = replace(default_state(), enabled=False, master_volume=1.0)
            dsp.process_in_place(buf, state)
            np.testing.assert_allclose(buf, orig, atol=1e-4)
        finally:
            dsp.close()

    def test_concurrent_process_meters_reset_and_close(self):
        dsp = RealTimeDsp(48000)
        errors: list[Exception] = []
        stop = threading.Event()
        state = OmniFxState(
            bass_db=8.0, reverb_mode=ReverbMode.LARGE_HALL, reverb_amount=0.7,
            eight_d=True, playback_speed=0.84,
        )

        def worker_process():
            try:
                buf = np.random.default_rng(42).uniform(-0.5, 0.5, 1024).astype(np.float32)
                while not stop.is_set():
                    dsp.process_in_place(buf, state)
                    if not np.all(np.isfinite(buf)):
                        raise AssertionError("Non-finite audio in concurrent worker")
            except Exception as exc:
                errors.append(exc)

        def worker_meters():
            try:
                while not stop.is_set():
                    m = dsp.get_meters()
                    if not (math.isfinite(m.rms_left) and math.isfinite(m.rms_right) and math.isfinite(m.peak)):
                        raise AssertionError("Non-finite meter in concurrent worker")
            except Exception as exc:
                errors.append(exc)

        def worker_reset():
            try:
                while not stop.is_set():
                    dsp.reset()
                    time.sleep(0.005)
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=worker_process),
            threading.Thread(target=worker_meters),
            threading.Thread(target=worker_reset),
        ]
        for t in threads:
            t.start()
        time.sleep(0.25)
        dsp.close()
        dsp.close()  # idempotent double close
        stop.set()
        for t in threads:
            t.join(timeout=2.0)

        self.assertEqual(errors, [], f"Concurrent DSP errors: {errors}")


class TestEngineHardening(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_normalize_device_name_feedback_guard(self):
        lb = "Speakers (Realtek(R) Audio) [Loopback]"
        out = "Speakers (Realtek(R) Audio)"
        self.assertEqual(_normalize_device_name(lb), _normalize_device_name(out))
        self.assertNotEqual(_normalize_device_name("CABLE Input [Loopback]"), _normalize_device_name(out))

    def test_atomic_wav_export_and_double_export_guard(self):
        engine = AudioEngine(default_state())
        done_results: list[tuple[bool, str]] = []
        progress_vals: list[int] = []
        engine.export_finished.connect(lambda ok, detail: done_results.append((ok, detail)))
        engine.export_progress.connect(lambda pct: progress_vals.append(pct))
        try:
            engine.load_demo_synth()
            self.assertTrue(engine.has_track)
            with tempfile.TemporaryDirectory() as td:
                out_file = Path(td) / "demo_slowed.wav"
                engine.export_processed_wav(str(out_file))
                # Immediate second call while running must be rejected safely
                engine.export_processed_wav(str(Path(td) / "second.wav"))

                deadline = time.time() + 10.0
                while engine.is_exporting and time.time() < deadline:
                    self._app.processEvents()
                    time.sleep(0.02)
                for _ in range(10):
                    self._app.processEvents()
                    time.sleep(0.01)

                self.assertTrue(out_file.is_file(), "Expected exported WAV file to exist")
                self.assertGreater(out_file.stat().st_size, 10000)
                with wave.open(str(out_file), "rb") as wf:
                    self.assertEqual(wf.getnchannels(), 2)
                    self.assertEqual(wf.getframerate(), 48000)
                    self.assertGreater(wf.getnframes(), 48000 * 5)
                # No leftover temporary files
                leftovers = list(Path(td).glob("*.tmp"))
                self.assertEqual(leftovers, [])
                self.assertTrue(any(ok for ok, _ in done_results))
        finally:
            engine.shutdown()
            engine.shutdown()  # idempotent double shutdown

    def test_sleep_timer_cancel_and_rapid_lifecycle(self):
        engine = AudioEngine(default_state())
        try:
            engine.load_demo_synth()
            engine.start_sleep_timer(15)
            engine.start_sleep_timer(0)
            engine.stop_player()
            engine.pause()
            engine.stop_capture()
            engine.shutdown()
        finally:
            engine.shutdown()

    def test_virtual_device_ranking_and_best_pair(self):
        self.assertFalse(is_virtual_audio_device("Speakers (Realtek(R) Audio)"))
        self.assertFalse(is_virtual_audio_device("Headphones (Sony WH-1000XM5)"))
        self.assertTrue(is_virtual_audio_device("CABLE Input (VB-Audio Virtual Cable) [Loopback]"))
        self.assertTrue(is_virtual_audio_device("Speakers (Steam Streaming Speakers) [Loopback]"))
        self.assertTrue(is_virtual_audio_device("Speakers (Voice Changer Virtual Audio Device (WDM)) [Loopback]"))
        self.assertGreater(
            virtual_device_score("CABLE Input (VB-Audio Virtual Cable)"),
            virtual_device_score("Speakers (Steam Streaming Speakers)"),
        )
        # Microphone virtual endpoints must not beat dedicated speaker virtual sinks
        self.assertGreater(
            virtual_device_score("Speakers (Steam Streaming Speakers)"),
            virtual_device_score("Speakers (Steam Streaming Microphone)"),
        )

        lbs = [
            AudioDeviceInfo(0, "Speakers (Realtek(R) Audio) [Loopback]", 48000, 2, True, True, False),
            AudioDeviceInfo(1, "Speakers (Steam Streaming Speakers) [Loopback]", 48000, 2, True, False, True),
            AudioDeviceInfo(2, "CABLE Input (VB-Audio Virtual Cable) [Loopback]", 48000, 2, True, False, True),
        ]
        outs = [
            AudioDeviceInfo(10, "Speakers (Realtek(R) Audio)", 48000, 2, False, True, False),
            AudioDeviceInfo(11, "CABLE Input (VB-Audio Virtual Cable)", 48000, 2, False, False, True),
        ]
        best_lb, best_out = pick_best_all_apps_pair(lbs, outs)
        self.assertIsNotNone(best_lb)
        self.assertIsNotNone(best_out)
        self.assertIn("VB-Audio", best_lb.name)
        self.assertIn("Realtek", best_out.name)

        # Without any virtual device, best_lb should be None (triggers VB-Cable guidance)
        no_virt_lb, real_out = pick_best_all_apps_pair(lbs[:1], outs[:1])
        self.assertIsNone(no_virt_lb)
        self.assertIn("Realtek", real_out.name)

    def test_multichannel_downmix_and_upmix_all_layouts(self):
        for ch in (1, 2, 3, 4, 5, 6, 8):
            frames = 128
            src = np.linspace(-0.4, 0.4, frames * ch, dtype=np.float32).reshape(frames, ch)
            stereo = AudioEngine._downmix_to_stereo(src, ch)
            self.assertEqual(stereo.shape, (frames, 2), f"downmix shape mismatch for {ch}ch")
            self.assertTrue(np.all(np.isfinite(stereo)))
            self.assertLessEqual(float(np.max(np.abs(stereo))), 1.0)
            up = AudioEngine._upmix_from_stereo(stereo, ch)
            expected_shape = (frames,) if ch == 1 else (frames, ch)
            self.assertEqual(up.shape, expected_shape, f"upmix shape mismatch for {ch}ch")
            self.assertTrue(np.all(np.isfinite(up)))

    def test_auto_route_all_apps_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            self.assertTrue(save_state(replace(default_state(), auto_route_all_apps=False), p))
            loaded = load_state(p)
            self.assertFalse(loaded.auto_route_all_apps)
            raw = json.loads(p.read_text(encoding="utf-8"))
            raw["auto_route_all_apps"] = "true"
            p.write_text(json.dumps(raw), encoding="utf-8")
            self.assertTrue(load_state(p).auto_route_all_apps)

    def test_open_output_stream_falls_back_rate_channels_and_int16(self):
        import prudhvi_audiofx.audio_engine as ae_mod

        class FakeStream:
            pass

        class FakePyAudio:
            def __init__(self):
                self.attempts = []

            def get_host_api_info_by_type(self, _api):
                return {"defaultOutputDevice": 7}

            def get_device_info_by_index(self, idx):
                return {"index": idx, "maxOutputChannels": 1, "defaultSampleRate": 44100.0, "name": "Mono BT"}

            def get_default_output_device_info(self):
                return {"index": 7, "maxOutputChannels": 1, "defaultSampleRate": 44100.0, "name": "Mono BT"}

            def open(self, **kwargs):
                self.attempts.append((kwargs.get("rate"), kwargs.get("channels"), kwargs.get("format")))
                if (
                    kwargs.get("rate") == 44100
                    and kwargs.get("channels") == 1
                    and kwargs.get("format") == ae_mod.pyaudio.paInt16
                ):
                    return FakeStream()
                raise OSError("Unsupported format")

        engine = AudioEngine(default_state())
        try:
            fake = FakePyAudio()
            stream, idx, out_sr, out_ch, is_i16 = engine._open_output_stream(fake, "", 48000)
            self.assertIsInstance(stream, FakeStream)
            self.assertEqual((idx, out_sr, out_ch, is_i16), (7, 44100, 1, True))
        finally:
            engine.shutdown()

    def test_update_state_guards_self_capture_thread_restart(self):
        import threading

        engine = AudioEngine(default_state())
        calls = []
        engine.restart_capture = lambda: calls.append("restarted")
        try:
            engine._capture_running = True
            engine._shutting_down = False
            engine._capture_thread = threading.current_thread()
            engine.update_state(replace(default_state(), auto_route_all_apps=False))
            self.assertEqual(calls, [])

            engine._capture_thread = threading.Thread(target=lambda: None)
            engine.update_state(replace(default_state(), auto_route_all_apps=True))
            self.assertEqual(calls, ["restarted"])
        finally:
            engine._capture_running = False
            engine.shutdown()

    def _run_focus_rms(self, freq_hz: float, side_only: bool, focus: AudioFocus) -> float:
        sr = 48000
        n = int(sr * 0.4)
        t = np.arange(n, dtype=np.float32) / sr
        sig = (0.3 * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)
        st = np.stack([sig, -sig if side_only else sig], axis=1).copy()
        dsp = RealTimeDsp(sr)
        try:
            state = OmniFxState(
                enabled=True,
                bass_db=0.0,
                mid_db=0.0,
                treble_db=0.0,
                surround_3d=0,
                eight_d=False,
                loudness_boost_mb=0,
                reverb_mode=ReverbMode.OFF,
                reverb_amount=0.0,
                playback_speed=1.0,
                master_volume=1.0,
                focus_mode=focus,
            )
            dsp.process_in_place(st, state)
            self.assertTrue(np.all(np.isfinite(st)))
            tail = st[n // 2 :]
            return float(np.sqrt(np.mean(tail * tail)))
        finally:
            dsp.close()

    def test_focus_modes_separation_and_balance(self):
        # Reference FULL levels
        ref_vocal = self._run_focus_rms(1000.0, False, AudioFocus.FULL)
        ref_side = self._run_focus_rms(1000.0, True, AudioFocus.FULL)
        ref_bass = self._run_focus_rms(60.0, False, AudioFocus.FULL)

        # Only Voice: keep center 1 kHz vocal strong, suppress wide stereo & sub-bass strongly
        v_vocal = self._run_focus_rms(1000.0, False, AudioFocus.VOICE_ONLY)
        v_side = self._run_focus_rms(1000.0, True, AudioFocus.VOICE_ONLY)
        v_bass = self._run_focus_rms(60.0, False, AudioFocus.VOICE_ONLY)
        self.assertGreater(v_vocal, ref_vocal * 1.1)
        self.assertLess(v_side, ref_side * 0.2)   # > 14 dB cut
        self.assertLess(v_bass, ref_bass * 0.2)   # > 14 dB cut

        # Only Instruments: cut center 1 kHz vocal (>16 dB), keep 60 Hz bass punchy, boost stereo instruments
        i_vocal = self._run_focus_rms(1000.0, False, AudioFocus.INSTRUMENTS_ONLY)
        i_side = self._run_focus_rms(1000.0, True, AudioFocus.INSTRUMENTS_ONLY)
        i_bass = self._run_focus_rms(60.0, False, AudioFocus.INSTRUMENTS_ONLY)
        self.assertLess(i_vocal, ref_vocal * 0.15)  # > 16.5 dB vocal removal
        self.assertGreater(i_bass, ref_bass * 0.8)  # full kick & bass kept
        self.assertGreater(i_side, ref_side * 1.15) # stereo instruments boosted

        # Only Music: soften center vocals (still audible), boost bass & wide stereo music bed
        m_vocal = self._run_focus_rms(1000.0, False, AudioFocus.MUSIC_ONLY)
        m_side = self._run_focus_rms(1000.0, True, AudioFocus.MUSIC_ONLY)
        m_bass = self._run_focus_rms(60.0, False, AudioFocus.MUSIC_ONLY)
        self.assertLess(m_vocal, ref_vocal * 0.6)
        self.assertGreater(m_vocal, i_vocal * 2.0)
        self.assertGreater(m_side, ref_side * 1.2)
        self.assertGreater(m_bass, ref_bass * 0.9)

    def test_focus_mode_persistence_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            for fm in AudioFocus:
                self.assertTrue(save_state(replace(default_state(), focus_mode=fm), p))
                self.assertEqual(load_state(p).focus_mode, fm)
            raw = json.loads(p.read_text(encoding="utf-8"))
            raw["focus_mode"] = "INVALID_VALUE"
            p.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(load_state(p).focus_mode, AudioFocus.FULL)

    def test_select_active_pcm_locked_ai_stem_routing(self):
        engine = AudioEngine(default_state())
        try:
            mix = np.full((64, 2), 0.25, dtype=np.float32)
            inst = np.full((64, 2), 0.10, dtype=np.float32)
            vocal = np.full((64, 2), 0.40, dtype=np.float32)
            music = np.full((64, 2), 0.60, dtype=np.float32)
            with engine._pcm_lock:
                engine._pcm = mix
                # Without AI stems, fall back to mix + live STFT focus mode
                pcm, fm = engine._select_active_pcm_locked(replace(default_state(), focus_mode=AudioFocus.VOICE_ONLY))
                self.assertIs(pcm, mix)
                self.assertEqual(fm, AudioFocus.VOICE_ONLY)

                # With AI stems loaded, swap directly and return FULL so C DSP doesn't double-filter
                engine._stem_inst = inst
                engine._stem_vocal = vocal
                engine._stem_music = music

                pcm, fm = engine._select_active_pcm_locked(replace(default_state(), focus_mode=AudioFocus.FULL))
                self.assertIs(pcm, mix)
                self.assertEqual(fm, AudioFocus.FULL)

                pcm, fm = engine._select_active_pcm_locked(replace(default_state(), focus_mode=AudioFocus.VOICE_ONLY))
                self.assertIs(pcm, vocal)
                self.assertEqual(fm, AudioFocus.FULL)

                pcm, fm = engine._select_active_pcm_locked(replace(default_state(), focus_mode=AudioFocus.INSTRUMENTS_ONLY))
                self.assertIs(pcm, inst)
                self.assertEqual(fm, AudioFocus.FULL)

                pcm, fm = engine._select_active_pcm_locked(replace(default_state(), focus_mode=AudioFocus.MUSIC_ONLY))
                self.assertIs(pcm, music)
                self.assertEqual(fm, AudioFocus.FULL)

                # Bypassed engine always returns original mix
                pcm, fm = engine._select_active_pcm_locked(replace(default_state(), enabled=False, focus_mode=AudioFocus.VOICE_ONLY))
                self.assertIs(pcm, mix)
                self.assertEqual(fm, AudioFocus.VOICE_ONLY)
        finally:
            engine.shutdown()


class TestLiveAiStreaming(unittest.TestCase):
    def test_ring_buffer_bounded_wraparound_and_clear(self):
        from prudhvi_audiofx.live_ai import _StereoRingBuffer

        rb = _StereoRingBuffer(10)
        a = np.arange(1, 7, dtype=np.float32)[:, None].repeat(2, axis=1)
        b = np.arange(7, 15, dtype=np.float32)[:, None].repeat(2, axis=1)
        self.assertEqual(rb.push(a), 0)
        self.assertEqual(len(rb), 6)
        # Overflow drops oldest 4 frames (1..4), keeping 5..14
        self.assertEqual(rb.push(b), 4)
        self.assertEqual(len(rb), 10)
        out = rb.pop(10)
        np.testing.assert_array_equal(out[:, 0], np.arange(5, 15, dtype=np.float32))
        self.assertEqual(len(rb), 0)
        rb.push(a)
        rb.clear()
        self.assertEqual(len(rb), 0)

    def test_streaming_resampler_zero_drift(self):
        from prudhvi_audiofx.live_ai import _StreamingResampler

        sr_in, sr_out = 48000, 44100
        n = sr_in * 5  # 5 seconds @ 48 kHz
        t = np.arange(n, dtype=np.float32) / sr_in
        sig = np.sin(2.0 * math.pi * 440.0 * t).astype(np.float32)
        stereo = np.stack([sig, sig], axis=1)

        rs = _StreamingResampler(sr_in, sr_out)
        chunks = [rs.process(stereo[i : i + 1024]) for i in range(0, n, 1024)]
        out = np.concatenate(chunks, axis=0)
        expected_len = int(round(n * sr_out / sr_in))
        self.assertLessEqual(abs(out.shape[0] - expected_len), 2)
        # Ensure zero block-boundary phase jumps/clicks
        max_jump = float(np.max(np.abs(np.diff(out[:, 0]))))
        expected_jump = 2.0 * math.pi * 440.0 / sr_out
        self.assertLess(max_jump, expected_jump * 1.15)

    def test_live_ai_buffering_separation_silence_skip_flush_and_stem_switch(self):
        from prudhvi_audiofx.ai_separator import CHUNK_SIZE
        from prudhvi_audiofx.live_ai import HOP_FRAMES, LiveAiSeparator

        calls = {"n": 0}

        def fake_infer(chunk_2xN: np.ndarray) -> np.ndarray:
            calls["n"] += 1
            return (chunk_2xN * 0.25).astype(np.float32)

        tags: list[str] = []
        live = LiveAiSeparator(
            status_cb=lambda tag, _msg: tags.append(tag),
            infer_fn=fake_infer,
            prebuffer_inflight_sec=0.0,
        )
        try:
            # Feed silence first -> silence fast-path skips infer_fn completely
            sil_block = np.zeros((4096, 2), dtype=np.float32)
            pushed = 0
            while pushed < CHUNK_SIZE + 16384:
                out, used, tag = live.process_block(sil_block, 44100, AudioFocus.INSTRUMENTS_ONLY)
                self.assertEqual(out.shape, sil_block.shape)
                pushed += sil_block.shape[0]
            deadline = time.time() + 2.0
            while live.chunks_processed < 1 and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(calls["n"], 0, "Silence fast-path should skip inference")

            # Reset and feed 48 kHz tone: chunk #1 + chunk #2 fill overlap-add cushion
            live.reset()
            blk = np.full((8192, 2), 0.4, dtype=np.float32)
            out0, used0, tag0 = live.process_block(blk, 48000, AudioFocus.INSTRUMENTS_ONLY)
            self.assertFalse(used0)
            self.assertEqual(tag0, "ai_buffering")
            np.testing.assert_allclose(out0, blk)

            need_48k = int((CHUNK_SIZE + HOP_FRAMES) * 48000 / 44100) + 16384
            sent = blk.shape[0]
            while sent < need_48k:
                live.process_block(blk, 48000, AudioFocus.INSTRUMENTS_ONLY)
                sent += blk.shape[0]

            deadline = time.time() + 3.0
            while live.chunks_processed < 2 and time.time() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(live.chunks_processed, 2)

            # Pull INSTRUMENTS_ONLY (~0.25 * 0.4 = 0.10)
            inst_out, used_i, tag_i = live.process_block(blk, 48000, AudioFocus.INSTRUMENTS_ONLY)
            self.assertTrue(used_i)
            self.assertEqual(tag_i, "ai_live")
            self.assertEqual(inst_out.shape, blk.shape)
            self.assertAlmostEqual(float(np.mean(inst_out[2000:])), 0.10, delta=0.02)

            # Switch instantly to VOICE_ONLY (~0.75 * 0.4 = 0.30)
            voc_out, used_v, tag_v = live.process_block(blk, 48000, AudioFocus.VOICE_ONLY)
            self.assertTrue(used_v)
            self.assertEqual(tag_v, "ai_live")
            self.assertAlmostEqual(float(np.mean(voc_out[2000:])), 0.30, delta=0.02)

            # Switch instantly to MUSIC_ONLY (~0.10 for centered tone)
            mus_out, used_m, _ = live.process_block(blk, 48000, AudioFocus.MUSIC_ONLY)
            self.assertTrue(used_m)
            self.assertAlmostEqual(float(np.mean(mus_out[2000:])), 0.10, delta=0.02)
            self.assertEqual(live.underrun_count, 0)

            # Sustained silence (>2.0s) auto-flushes stale buffers (prevents ghost playback after Pause)
            live.on_input_silence(2.5)
            self.assertEqual(live.chunks_processed, 0)
            _, used_after, tag_after = live.process_block(blk, 48000, AudioFocus.INSTRUMENTS_ONLY)
            self.assertFalse(used_after)
            self.assertEqual(tag_after, "ai_buffering")
        finally:
            live.shutdown()
            live.shutdown()  # idempotent double shutdown

    def test_live_ai_error_backoff_falls_back_gracefully(self):
        from prudhvi_audiofx.ai_separator import CHUNK_SIZE
        from prudhvi_audiofx.live_ai import LiveAiSeparator

        def boom(_chunk: np.ndarray) -> np.ndarray:
            raise RuntimeError("simulated ONNX failure")

        live = LiveAiSeparator(infer_fn=boom)
        try:
            blk = np.full((CHUNK_SIZE, 2), 0.3, dtype=np.float32)
            for _ in range(4):
                live.process_block(blk, 44100, AudioFocus.VOICE_ONLY)
                time.sleep(0.35)
            out, used, tag = live.process_block(np.full((512, 2), 0.3, dtype=np.float32), 44100, AudioFocus.VOICE_ONLY)
            self.assertFalse(used)
            self.assertEqual(tag, "ai_fallback")
            self.assertTrue(np.all(np.isfinite(out)))
        finally:
            live.shutdown()

    def test_live_ai_enabled_persistence_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            self.assertTrue(default_state().live_ai_enabled)
            self.assertTrue(save_state(replace(default_state(), live_ai_enabled=False), p))
            self.assertFalse(load_state(p).live_ai_enabled)
            raw = json.loads(p.read_text(encoding="utf-8"))
            raw["live_ai_enabled"] = "true"
            p.write_text(json.dumps(raw), encoding="utf-8")
            self.assertTrue(load_state(p).live_ai_enabled)


class TestAntiCrashWatchdog(unittest.TestCase):
    def test_session_marker_clean_unclean_and_crash_loop_safe_mode(self):
        from prudhvi_audiofx.app_entry import check_and_mark_session, clear_session_marker

        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "crash_state.json"

            # Fresh launch -> not unclean, not safe mode
            unclean, safe = check_and_mark_session(marker)
            self.assertFalse(unclean)
            self.assertFalse(safe)
            self.assertTrue(marker.is_file())

            # Clean close removes marker
            clear_session_marker(marker)
            self.assertFalse(marker.exists())

            # Normal crash after running >15s -> unclean=True, safe_mode=False (preserves prefs)
            marker.write_text(
                json.dumps({"active": True, "started_at": time.time() - 120.0, "crash_streak": 0}),
                encoding="utf-8",
            )
            unclean, safe = check_and_mark_session(marker)
            self.assertTrue(unclean)
            self.assertFalse(safe)

            # Rapid crash <15s after launch -> triggers safe_mode=True to break crash loops
            marker.write_text(
                json.dumps({"active": True, "started_at": time.time() - 2.0, "crash_streak": 1}),
                encoding="utf-8",
            )
            unclean, safe = check_and_mark_session(marker)
            self.assertTrue(unclean)
            self.assertTrue(safe)
            data = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual(data["crash_streak"], 2)

    def test_window_controls_persistence_and_bounds(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            s = replace(
                default_state(),
                close_to_tray=True,
                always_on_top=True,
                window_width=1360,
                window_height=840,
                window_maximized=True,
            )
            self.assertTrue(save_state(s, p))
            loaded = load_state(p)
            self.assertTrue(loaded.close_to_tray)
            self.assertTrue(loaded.always_on_top)
            self.assertEqual((loaded.window_width, loaded.window_height), (1360, 840))
            self.assertTrue(loaded.window_maximized)

            # Out-of-bounds dimensions clamp cleanly to safe minimum/maximum
            clamped = replace(default_state(), window_width=100, window_height=99999).sanitized()
            self.assertEqual(clamped.window_width, 800)
            self.assertEqual(clamped.window_height, 2160)

    def test_live_ai_concurrent_reset_and_bad_shape_safety(self):
        import threading
        from prudhvi_audiofx.live_ai import LiveAiSeparator

        # 1) Bad shape from AI must trigger clean fallback cooldown without crashing
        bad = LiveAiSeparator(infer_fn=lambda _c: np.zeros((2, 16), dtype=np.float32))
        try:
            blk = np.full((16384, 2), 0.35, dtype=np.float32)
            for _ in range(18):
                out, _used, _tag = bad.process_block(blk, 48000, AudioFocus.VOICE_ONLY)
                self.assertTrue(np.all(np.isfinite(out)))
                time.sleep(0.02)
        finally:
            bad.shutdown()

        # 2) Concurrent process_block + reset/on_input_silence must never race on resampler state
        good = LiveAiSeparator(infer_fn=lambda c: c * 0.5)
        errors = []
        stop = threading.Event()

        def producer():
            blk = np.full((1024, 2), 0.25, dtype=np.float32)
            try:
                while not stop.is_set():
                    out, _, _ = good.process_block(blk, 48000, AudioFocus.INSTRUMENTS_ONLY)
                    if not np.all(np.isfinite(out)):
                        errors.append("non-finite output")
            except Exception as exc:
                errors.append(repr(exc))

        def resetter():
            try:
                for _ in range(60):
                    good.reset(deactivate=False)
                    good.on_input_silence(2.5)
                    time.sleep(0.005)
            except Exception as exc:
                errors.append(repr(exc))

        try:
            t1 = threading.Thread(target=producer)
            t2 = threading.Thread(target=resetter)
            t1.start()
            t2.start()
            t2.join(timeout=5.0)
            stop.set()
            t1.join(timeout=5.0)
            self.assertEqual(errors, [])
        finally:
            good.shutdown()

    def test_windows_routing_retains_journal_when_stuck_on_virtual_sink(self):
        from unittest.mock import patch
        import prudhvi_audiofx.windows_routing as wr

        with tempfile.TemporaryDirectory() as td:
            jpath = Path(td) / "restore_audio.json"
            jpath.write_text(
                json.dumps({
                    "original_id": "{orig-headset}",
                    "original_name": "Headphones",
                    "virtual_id": "{virt-cable}",
                    "virtual_name": "CABLE Input",
                }),
                encoding="utf-8",
            )
            with (
                patch.object(wr, "restore_journal_path", return_value=jpath),
                patch.object(wr, "routing_available", return_value=True),
                patch.object(wr, "set_default_render_id", return_value=False),
                patch.object(wr, "find_render_id_by_name", return_value=None),
                patch.object(wr, "get_default_render_id", return_value="{virt-cable}"),
            ):
                self.assertIsNone(wr.restore_default_output())
                self.assertTrue(jpath.exists(), "Journal must remain while Windows is still stuck on virtual sink")

            with (
                patch.object(wr, "restore_journal_path", return_value=jpath),
                patch.object(wr, "routing_available", return_value=True),
                patch.object(wr, "set_default_render_id", return_value=False),
                patch.object(wr, "find_render_id_by_name", return_value=None),
                patch.object(wr, "get_default_render_id", return_value="{other-speakers}"),
            ):
                self.assertIsNone(wr.restore_default_output())
                self.assertFalse(jpath.exists(), "Journal should clear once Windows is no longer on virtual sink")

    def test_crash_log_rotation_preserves_bounded_tail(self):
        import prudhvi_audiofx.app_entry as ae
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as td:
            logp = Path(td) / "crash.log"
            logp.write_text("A" * (ae._CRASH_LOG_MAX_BYTES + 4096), encoding="utf-8")
            with patch.object(ae, "crash_log_path", return_value=logp):
                ae._write_crash_log("Test Header", "NEW_TAIL_MARKER")
            self.assertLessEqual(logp.stat().st_size, ae._CRASH_LOG_MAX_BYTES)
            text = logp.read_text(encoding="utf-8")
            self.assertIn("NEW_TAIL_MARKER", text)
            self.assertIn("truncated older entries", text)


if __name__ == "__main__":
    unittest.main()
