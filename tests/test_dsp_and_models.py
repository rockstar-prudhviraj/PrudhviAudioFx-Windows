from __future__ import annotations

import math
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from prudhvi_audiofx.dsp_bridge import RealTimeDsp
from prudhvi_audiofx.models import (
    OMNI_PRESETS,
    AppTheme,
    OmniFxState,
    ReverbMode,
    default_state,
)
from prudhvi_audiofx.preferences import load_state, save_state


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

            # Corrupt JSON should gracefully fall back to defaults
            p.write_text("{corrupt json!!!", encoding="utf-8")
            recovered = load_state(p)
            self.assertEqual(recovered.selected_preset, default_state().selected_preset)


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
            # Empty & single sample must be safe no-ops
            dsp.process_in_place(np.array([], dtype=np.float32), default_state())
            dsp.process_in_place(np.array([0.5], dtype=np.float32), default_state())
            # Full-scale square wave with max boosts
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


if __name__ == "__main__":
    unittest.main()
