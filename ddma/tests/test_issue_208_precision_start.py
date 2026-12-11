"""Issue 208: Whisper precision alignment decides mux-video speech bounds.

Selected transcript words are authority: rendered speech must contain
exactly the selected words -- no prior/next words, no clipped selected
phonemes. The acoustic word-start/word-end resolvers are retired as
boundary authority on the render paths; mhWaveEdit-style zero-crossing
survives only as a gap-constrained polisher.

Layers tested here (no model needed except the marked integration test):
- normalize/selected-token convention (matches snap_quote_to_words);
- exact contiguous alignment with guards;
- DP fallback alignment + identity gate + visible failure modes;
- polisher never crosses a word and never leaves the inter-word gap;
- apply_precision_to_segments end-to-end on synthetic data (deltas,
  guard reporting, no-text fallback, ambiguous -> stored + loud warn);
- disk cache round-trip;
- integration: tiny-model fresh run on a real 10s 252 context slice
  aligns the selected span past its guard words (252-4 shape).
"""
import os
import unittest

DDMA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import whisper_precision as wp


def _w(word, start, end):
    return {"word": word, "start": float(start), "end": float(end)}


class Normalize(unittest.TestCase):
    def test_convention(self):
        self.assertEqual(wp.normalize_token("When"), "when")
        self.assertEqual(wp.normalize_token("feedback,"), "feedback")
        self.assertEqual(wp.normalize_token("user-retention"), "userretention")
        self.assertEqual(wp.selected_tokens("When  we train,"), ["when", "we", "train"])


class AlignExact(unittest.TestCase):
    FRESH = ([_w("It", 1.0, 1.2), _w("is.", 1.2, 1.5)]
             + [_w(w, 1.5 + 0.3 * i, 1.5 + 0.3 * (i + 1))
                for i, w in enumerate("When we train models".split())]
             + [_w("today", 3.0, 3.3)])

    def test_exact_span_and_guards(self):
        sel = wp.selected_tokens("When we train models")
        i, j, conf, how = wp.sequence_align(self.FRESH, sel)
        self.assertEqual((i, j), (2, 5))
        self.assertEqual(conf, 1.0)
        self.assertEqual(how, "exact")
        self.assertEqual(self.FRESH[i - 1]["word"], "is.")
        self.assertEqual(self.FRESH[j + 1]["word"], "today")

    def test_ambiguous_raises(self):
        fresh = self.FRESH + [_w(w, 5.0 + 0.3 * k, 5.0 + 0.3 * (k + 1))
                              for k, w in enumerate("When we train models".split())]
        with self.assertRaises(LookupError):
            wp.sequence_align(fresh, wp.selected_tokens("When we train models"))

    def test_missing_first_word_raises(self):
        with self.assertRaises(LookupError):
            wp.sequence_align(self.FRESH, wp.selected_tokens("After we train models"))

    def test_empty_selected_raises(self):
        with self.assertRaises(LookupError):
            wp.sequence_align(self.FRESH, [])

    def test_dp_fallback_tolerates_one_filler(self):
        fresh = ([_w("So", 0.0, 0.2)]
                 + [_w(w, 0.2 + 0.3 * i, 0.2 + 0.3 * (i + 1))
                    for i, w in enumerate("When we really train models".split())]
                 + [_w("now", 2.5, 2.8)])
        i, j, conf, how = wp.sequence_align(
            fresh, wp.selected_tokens("When we train models"))
        self.assertTrue(how.startswith("dp-"))
        self.assertGreaterEqual(conf, 0.85)
        self.assertEqual(fresh[i]["word"], "When")
        self.assertEqual(fresh[j]["word"], "models")

    def test_dp_identity_gate_fails_loudly(self):
        fresh = [_w(w, 0.3 * i, 0.3 * (i + 1))
                 for i, w in enumerate("Completely different words here".split())]
        with self.assertRaises(LookupError):
            wp.sequence_align(fresh, wp.selected_tokens("When we train models"))


class PolishInGap(unittest.TestCase):
    AUDIO = os.path.join(DDMA_DIR, "projects", "episode_252", "252.m4a")

    def test_never_crosses_words(self):
        # Gap 861.40..861.54 (fresh 252-4 "is."|"When" neighbourhood shape):
        # any cut must stay strictly inside.
        cut, moved, note = wp.polish_in_gap(self.AUDIO, 861.5, 861.40, 861.54)
        self.assertGreater(cut, 861.40)
        self.assertLess(cut, 861.54)

    def test_degenerate_gap_keeps_bound(self):
        cut, moved, note = wp.polish_in_gap(self.AUDIO, 5.0, 5.0, 5.0)
        self.assertEqual(cut, 5.0)
        self.assertFalse(moved)

    def test_missing_audio_keeps_bound(self):
        cut, moved, note = wp.polish_in_gap("/nonexistent/audio.m4a", 5.0, 4.9, 5.2)
        self.assertEqual(cut, 5.0)


class ApplySegments(unittest.TestCase):
    def _segs(self):
        return [
            {"type": "audio", "start": 10.0, "end": 20.0,
             "text": "When we train models"},
            {"type": "music", "duration": 5.5},
            {"type": "audio", "start": 21.0, "end": 30.0,
             "text": "unmatchable zebra zebra"},
            {"type": "audio", "start": 31.0, "end": 40.0},
        ]

    def test_exact_path_with_synthetic_fresh(self):
        calls = []

        def fake_bounds(audio, s, e, text, **kw):
            calls.append(text)
            if text != "When we train models":
                raise LookupError("no match for %r" % text)
            return {"stored_start": s, "stored_end": e,
                    "fresh_start": 10.2, "fresh_end": 19.8,
                    "guard_before": "is.", "guard_before_end": 10.1,
                    "guard_after": "today", "guard_after_start": 19.9,
                    "cut_start": 10.15, "cut_end": 19.85,
                    "delta_start": 0.2, "delta_end": -0.2,
                    "confidence": 1.0, "how": "exact",
                    "start_note": "", "end_note": "", "warnings": []}

        orig = wp.precision_bounds_for_segment
        wp.precision_bounds_for_segment = fake_bounds
        try:
            out, rep, warn = wp.apply_precision_to_segments(
                self._segs(), "audio.m4a", label="t")
        finally:
            wp.precision_bounds_for_segment = orig
        self.assertEqual(calls[0], "When we train models")
        self.assertEqual((out[0]["start"], out[0]["end"]), (10.15, 19.85))
        self.assertIn("delta +0.200/-0.200", rep[0])
        self.assertIn("guard<is.|today>", rep[0])
        # music untouched
        self.assertEqual(out[1]["type"], "music")
        # ambiguous audio segment keeps stored bounds with loud warning
        self.assertEqual((out[2]["start"], out[2]["end"]), (21.0, 30.0))
        self.assertTrue(any("ALIGNMENT FAILED" in w for w in warn))
        # textless audio segment keeps stored bounds with loud warning
        self.assertEqual((out[3]["start"], out[3]["end"]), (31.0, 40.0))
        self.assertTrue(any("no selected text" in w for w in warn))
        # input not mutated
        self.assertEqual(self._segs()[0]["start"], 10.0)

    def test_cache_round_trip(self):
        d = wp._cache_dir()
        key = "test-208-cache-probe"
        wp._disk_cache_put(key, {"a": 1})
        try:
            self.assertEqual(wp._disk_cache_get(key), {"a": 1})
        finally:
            try:
                os.remove(os.path.join(d, key + ".json"))
            except OSError:
                pass


class TinyIntegration(unittest.TestCase):
    """Fresh tiny-model run on a real 252 context slice (fast)."""

    CTX = ("C:/Users/ashut/AppData/LocalLow/muse-shell-sandbox-01a2603f"
           "-d465-7670-9b7e-3c59954a8304/ctx.wav")

    def test_252_4_shape_guard_then_selection(self):
        import shutil
        if not (os.path.exists(self.CTX) or shutil.which("ffmpeg")):
            self.skipTest("no slice/ffmpeg")
        if not os.path.exists(self.CTX):
            self.skipTest("slice not staged")
        fresh = wp.whisper_words(self.CTX, model_name="tiny")
        sel = wp.selected_tokens(
            "When we train models using live user feedback")
        i, j, conf, how = wp.sequence_align(fresh, sel)
        self.assertGreater(i, 0)  # guard words exist before the selection
        self.assertEqual(fresh[i]["word"].strip().lower(), "when")
        self.assertLess(fresh[i - 1]["end"], fresh[i]["start"] + 0.01)


if __name__ == "__main__":
    unittest.main()
