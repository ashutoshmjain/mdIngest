"""Issue 195: longform excludes the trailing music sting.

Unit tests (no ffmpeg, no server, no Mosaic): detection math, filter/cmd
shape, fingerprint invalidation, chapter duration preference, patch-gate
math. Live rollout (re-merge, Assemble, master verify) is the manual
verify step, not this file.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import spec_h2_composite_assembler as a


def _clip(num=0, trailing=True, words_end=145.29, overlap=False,
          toggle=None, sting_len=5.5):
    segs = [
        {"type": "audio", "start": 0.0, "end": 13.87, "duration": 13.87,
         "text": "hello world"},
        {"type": "music", "start": None, "end": None, "duration": 5.5,
         "music_file": "music/Bluesy Vibes.mp3"},
        {"type": "audio", "start": 13.94, "end": 140.66, "duration": 126.72,
         "text": "middle speech"},
    ]
    if trailing:
        segs.append({"type": "music", "start": None, "end": None,
                     "duration": sting_len,
                     "music_file": "music/deepDive-conclusion.mp3"})
    words = [{"word": "in.", "start": 144.9, "end": words_end}]
    if overlap:
        words = [{"word": "in.", "start": 144.9, "end": words_end + 10.0}]
    clip = {"num": num, "segments": segs, "_caption_words": words}
    if toggle is not None:
        clip["strip_final_sting"] = toggle
    return clip


class StripToggle(unittest.TestCase):
    def test_default_on(self):
        self.assertTrue(a.clip_strip_toggle({}))
        self.assertTrue(a.clip_strip_toggle({"strip_final_sting": None}))
        self.assertTrue(a.clip_strip_toggle({"strip_final_sting": True}))

    def test_explicit_off(self):
        self.assertFalse(a.clip_strip_toggle({"strip_final_sting": False}))


class DetectTrailingSting(unittest.TestCase):
    def test_strip_exact_numbers(self):
        # clip 0 shape: run 151.0, sting 5.5, last speech 145.29.
        r = a.detect_trailing_sting_trim(_clip(), run_duration=151.0)
        self.assertEqual(r["status"], "strip")
        self.assertAlmostEqual(r["sting_start"], 145.5)
        self.assertAlmostEqual(r["longform_end"], 145.5)
        self.assertAlmostEqual(r["trim_seconds"], 5.5)

    def test_tight_cut_when_dead_air(self):
        # Sting starts well after speech: cut at last speech + tail.
        r = a.detect_trailing_sting_trim(
            _clip(words_end=100.0), run_duration=151.0)
        self.assertEqual(r["status"], "strip")
        self.assertAlmostEqual(r["longform_end"], 100.35)
        self.assertAlmostEqual(r["trim_seconds"], 151.0 - 100.35)

    def test_no_trailing_sting(self):
        r = a.detect_trailing_sting_trim(_clip(trailing=False),
                                        run_duration=140.0)
        self.assertEqual(r["status"], "no_trailing_sting")
        self.assertIsNone(r["longform_end"])

    def test_overlap_refuses(self):
        r = a.detect_trailing_sting_trim(_clip(overlap=True),
                                        run_duration=151.0)
        self.assertEqual(r["status"], "ambiguous_overlap")
        self.assertIsNone(r["longform_end"])

    def test_no_words_unproven(self):
        c = _clip()
        c["_caption_words"] = []
        r = a.detect_trailing_sting_trim(c, run_duration=151.0)
        self.assertEqual(r["status"], "unproven")

    def test_no_run_unproven(self):
        r = a.detect_trailing_sting_trim(_clip())
        self.assertEqual(r["status"], "unproven")

    def test_toggle_off(self):
        r = a.detect_trailing_sting_trim(_clip(toggle=False),
                                        run_duration=151.0)
        self.assertEqual(r["status"], "off")
        self.assertIsNone(r["longform_end"])


class SegmentFilterStrip(unittest.TestCase):
    def test_plain_path_unchanged(self):
        g = a.segment_filter(1, 14)
        self.assertNotIn("fade=t=out", g)
        self.assertNotIn("[aout]", g)
        self.assertIn("format=yuv420p[v]", g)

    def test_strip_adds_fades(self):
        g = a.segment_filter(1, 14, strip_end_s=145.5)
        self.assertIn("fade=t=out:st=145.000:d=0.500", g)
        self.assertIn("[2:a]afade=t=out:st=145.400:d=0.100[aout]", g)

    def test_degenerate_end_ignored(self):
        self.assertNotIn("fade=t=out",
                         a.segment_filter(1, 14, strip_end_s=0.2))


class BuildSegmentCmd(unittest.TestCase):
    def _inputs(self):
        return {"chrome": "c.png", "art": "a.mp4", "run": "r.mp4",
                "strip": "s.mp4"}

    def test_strip_cmd(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "seg.mp4")
            side = os.path.join(td, "vf_0.txt")
            cmd = a.build_segment_cmd("250", 0, self._inputs(), 145.5, out,
                                      filter_sidecar_path=side,
                                      total_clips=14, strip_end_s=145.5)
            self.assertIn("-t", cmd)
            self.assertEqual(cmd[cmd.index("-t") + 1], "145.5")
            mi = cmd.index("-map")
            self.assertIn("[aout]", cmd[mi:mi + 4])
            graph = open(side, encoding="utf-8").read()
            self.assertIn("fade=t=out", graph)
            self.assertIn("[aout]", graph)

    def test_plain_cmd_unchanged(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, "seg.mp4")
            side = os.path.join(td, "vf_0.txt")
            cmd = a.build_segment_cmd("250", 0, self._inputs(), 151.0, out,
                                      filter_sidecar_path=side,
                                      total_clips=14)
            self.assertEqual(cmd[cmd.index("-t") + 1], "151.0")
            mi = cmd.index("-map")
            self.assertIn("2:a?", cmd[mi:mi + 4])
            graph = open(side, encoding="utf-8").read()
            self.assertNotIn("fade=t=out", graph)


class FingerprintStrip(unittest.TestCase):
    def test_toggle_flips_fp(self):
        on = a._segment_inputs_fingerprint(
            "250", _clip(toggle=True), "/tmp", None, None, None)
        off = a._segment_inputs_fingerprint(
            "250", _clip(toggle=False), "/tmp", None, None, None)
        self.assertIn("strip", on)
        self.assertNotEqual(on["strip"], off["strip"])
        self.assertFalse(off["strip"]["on"])

    def test_strip_keys_present(self):
        fp = a._segment_inputs_fingerprint("250", _clip(), "/tmp", None,
                                           None, None)
        self.assertEqual(
            set(fp["strip"].keys()), {"on", "status", "end", "trim"})


class LongformDuration(unittest.TestCase):
    def test_prefers_segment(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            dd = os.path.join(td, "ddma")
            os.makedirs(os.path.join(dd, "clips"))
            seg = os.path.join(dd, "clips", "250-0-segment.mp4")
            open(seg, "wb").write(b"x" * 64)
            clip = {"num": 0, "segments": []}
            dur, src = a.clip_longform_duration_explained(
                clip, "250", dd, None, probe=lambda p: 145.5)
            self.assertEqual(src, "merged-segment")
            self.assertAlmostEqual(dur, 145.5)

    def test_falls_back_to_segments(self):
        clip = {"num": 0, "mosaic_run_id": "r",
                "segments": [{"type": "audio", "duration": 10.0,
                               "crossfade": 0.0}]}
        dur, src = a.clip_longform_duration_explained(
            clip, "250", "/nonexistent-ddma", None,
            probe=lambda p: None)
        self.assertEqual(src, "segments-fallback (no run file)")
        self.assertAlmostEqual(dur, 10.0)


class PatchGateMath(unittest.TestCase):
    def test_expected_delta(self):
        self.assertAlmostEqual(
            a.patch_expected_master_duration(1000.0, 151.0, 145.5), 994.5)

    def test_unchanged_is_identity(self):
        self.assertAlmostEqual(
            a.patch_expected_master_duration(1000.0, 151.0, 151.0), 1000.0)

    def test_unknown_returns_none(self):
        self.assertIsNone(a.patch_expected_master_duration(1000.0, None, 145.5))
        self.assertIsNone(a.patch_expected_master_duration(None, 151.0, 145.5))


if __name__ == "__main__":
    unittest.main()
