"""Issue 205 — acoustic word boundaries: resolver unit tests on synthetic audio."""
import math
import os
import struct
import sys
import tempfile
import unittest
import wave

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import acoustic_bounds as ab


def _write_wav(path, samples, rate=16000):
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack("<%dh" % len(samples),
                                   *[max(-32768, min(32767, int(s * 32767)))
                                     for s in samples]))


def _sine(t0, dur, freq=440.0, amp=0.5, rate=16000):
    return [amp * math.sin(2 * math.pi * freq * (t0 + i / rate))
            for i in range(int(dur * rate))]


def _noise_tail(dur, amp=0.15, rate=16000, decay=True):
    import random
    rnd = random.Random(42)
    out = []
    n = int(dur * rate)
    for i in range(n):
        a = amp * (1.0 - i / n) if decay else amp
        out.append(a * (rnd.random() * 2.0 - 1.0))
    return out


class TestZeroCrossSnap(unittest.TestCase):
    def test_snap_lands_on_sign_change(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "s.wav")
            # 1s of 440Hz starting at phase 0: zero crossings every ~1.136ms
            _write_wav(p, _sine(0.0, 1.0))
            snapped, moved = ab.snap_to_zero_crossing(p, 0.5, window=0.02)
            self.assertLessEqual(abs(snapped - 0.5), 0.02 + 1e-9)
            # decode is clamped to >= 0.01s; the snap point sits at the
            # window start + 0.02s (window was [t-0.05, t+0.07]).
            arr = ab._decode_mono_16k(p, snapped - 0.05, 0.12)
            at = int(round(0.05 * 16000))
            signs = [1 if v > 0 else (-1 if v < 0 else 0) for v in arr]
            window = signs[max(0, at - 3):at + 3]
            self.assertTrue(any(v == 0 for v in window)
                            or len(set(window)) > 1)

    def test_silence_returns_t_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "z.wav")
            _write_wav(p, [0.0] * 16000)
            snapped, moved = ab.snap_to_zero_crossing(p, 0.5, window=0.02)
            self.assertEqual(snapped, 0.5)
            self.assertFalse(moved)


class TestRenderEndResolver(unittest.TestCase):
    def _clip(self, tail_silence=1.5):
        # word burst 0.5-0.8, sibilant-ish tail to ~0.95, valley, next word at 1.5
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "w.wav")
            sig = ([0.0] * int(0.5 * 16000)
                   + _sine(0.5, 0.3)
                   + _noise_tail(0.15)
                   + [0.0] * int(tail_silence * 16000)
                   + _sine(0.5 + 0.3 + 0.15 + tail_silence, 0.3)
                   + [0.0] * int(0.5 * 16000))
            _write_wav(p, sig)
            yield p

    def test_extends_through_tail_to_valley(self):
        for p in self._clip():
            end, reports, warn = ab.resolve_segment_end_for_render(
                0.72, 2.6, p)
            # word ends 0.8, tail to ~0.95, valley after
            self.assertGreater(end, 0.90)
            self.assertLess(end, 1.3)
            self.assertLessEqual(end, 2.6 - 0.02)
            self.assertIsNone(warn)

    def test_mid_word_stored_end_recovers(self):
        for p in self._clip():
            words = [{"word": "test", "start": 0.5, "end": 0.8}]
            end, reports, warn = ab.resolve_segment_end_for_render(
                0.60, 2.6, p, words)
            self.assertGreater(end, 0.90)
            self.assertLess(end, 1.3)

    def test_no_valley_warns_and_caps(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "c.wav")
            _write_wav(p, _sine(0.0, 6.0, amp=0.4))  # continuous tone
            end, reports, warn = ab.resolve_segment_end_for_render(
                1.0, None, p)
            self.assertIsNotNone(warn)
            self.assertLessEqual(end, 1.0 + 2.0 + 0.001)

    def test_guard_never_crossed(self):
        for p in self._clip():
            end, reports, warn = ab.resolve_segment_end_for_render(
                0.72, 0.90, p)
            self.assertLessEqual(end, 0.90 - 0.02 + 1e-9)

    def test_resolved_bounds_maps_audio_only(self):
        for p in self._clip():
            segs = [{"type": "audio", "start": 0.5, "end": 0.72},
                    {"type": "music", "start": 0.0, "end": 0.0, "duration": 5.5},
                    {"type": "audio", "start": 1.5, "end": 1.8}]
            out, reports, warnings = ab.resolved_bounds_for_segments(segs, p)
            self.assertIn(0, out)
            self.assertIn(2, out)
            self.assertNotIn(1, out)
            self.assertLessEqual(out[0][1], 1.5 - 0.02 + 1e-9)


class TestMoveIntact(unittest.TestCase):
    def test_ddma_still_exposes_resolvers(self):
        import ddma as _d
        for name in ("resolve_acoustic_word_start",
                     "resolve_acoustic_word_end",
                     "resolve_segment_boundary"):
            self.assertTrue(hasattr(_d, name), name)


if __name__ == "__main__":
    unittest.main()
