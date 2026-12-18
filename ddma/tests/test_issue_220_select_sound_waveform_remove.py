"""Issue 220 — Unit tests for Select-a-Sound waveform removal, Fast vs Whisper Audio, and hub excisions."""

import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import draft_waveform  # noqa: E402


class TestIssue220SelectSoundWaveformRemove(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (REPO_ROOT / "ddma" / "curator.html").read_text(encoding="utf-8")
        cls.py_curator = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(encoding="utf-8")
        cls.py_ddma = (REPO_ROOT / "ddma" / "ddma.py").read_text(encoding="utf-8")

    def test_curator_inline_scripts_parse_with_node(self):
        scripts = re.findall(r"<script\b[^>]*>([\s\S]*?)</script>", self.html, flags=re.IGNORECASE)
        inline = [s for s in scripts if s.strip()]
        self.assertGreater(len(inline), 0)
        for idx, code in enumerate(inline):
            # Issue 256 family: UTF-8 stdin (Windows cp1252 cannot encode ✓/→).
            cp = subprocess.run(["node", "--check"], input=code, text=True,
                                encoding="utf-8", capture_output=True)
            self.assertEqual(cp.returncode, 0, f"Inline script #{idx + 1} syntax error:\n{cp.stderr}")

    def test_subtract_excisions_start_interior_end_and_multiple(self):
        # Start excision (sigh before speech)
        p_start = draft_waveform.subtract_excisions_from_interval(10.0, 20.0, [{"start_s": 10.0, "end_s": 10.35}])
        self.assertEqual(p_start, [(10.35, 20.0)])

        # Interior excision (cough in middle)
        p_mid = draft_waveform.subtract_excisions_from_interval(10.0, 20.0, [{"start_s": 14.0, "end_s": 14.5}])
        self.assertEqual(p_mid, [(10.0, 14.0), (14.5, 20.0)])

        # End excision (tail breath)
        p_end = draft_waveform.subtract_excisions_from_interval(10.0, 20.0, [{"start_s": 19.6, "end_s": 20.0}])
        self.assertEqual(p_end, [(10.0, 19.6)])

        # Multiple composed excisions
        p_multi = draft_waveform.subtract_excisions_from_interval(
            10.0, 20.0,
            [{"start_s": 10.0, "end_s": 10.3}, {"start_s": 14.0, "end_s": 14.4}, {"start_s": 14.3, "end_s": 14.6}],
        )
        self.assertEqual(p_multi, [(10.3, 14.0), (14.6, 20.0)])

    def test_splice_pcm_excisions_closes_gap_without_click(self):
        sr = 16000
        t = np.arange(sr * 2, dtype=np.float32) / float(sr)  # 2.0s
        samples = np.sin(2.0 * math.pi * 440.0 * t).astype(np.float32) * 0.5
        repaired, removed_s = draft_waveform.splice_pcm_excisions(
            samples, sr, 0.0, [{"start_s": 0.5, "end_s": 0.9}], anti_click_ms=5.0
        )
        self.assertAlmostEqual(removed_s, 0.4, delta=0.03)
        self.assertAlmostEqual(len(repaired) / float(sr), 1.6, delta=0.03)

    def test_map_clip_excision_to_segments_handles_cross_boundary(self):
        out_segs = [
            {"seg_index": 0, "type": "audio", "start": 100.0, "end": 110.0, "mux_start": 0.0, "mux_end": 10.0},
            {"seg_index": 1, "type": "music", "duration": 5.5, "mux_start": 10.0, "mux_end": 14.5},
            {"seg_index": 2, "type": "audio", "start": 200.0, "end": 220.0, "mux_start": 14.5, "mux_end": 34.5},
        ]
        # Selection spans music tail (16.0..16.5) into Audio 2 onset (16.5..17.0) where intro=2.0 -> Audio 2 starts at 16.5
        mapped = draft_waveform.map_clip_excision_to_segments(16.0, 17.0, out_segs, intro_duration_s=2.0)
        self.assertEqual(len(mapped), 1)
        self.assertEqual(mapped[0]["seg_index"], 2)
        self.assertAlmostEqual(mapped[0]["start_s"], 200.0, places=2)
        self.assertAlmostEqual(mapped[0]["end_s"], 200.5, places=2)

    def test_ui_removes_guard_override_jargon_and_has_select_remove_controls(self):
        self.assertNotIn('id="draftOverrideGuardChk"', self.html)
        self.assertNotIn('Override guard', self.html)
        for token in (
            'id="draftPlayBtn"',
            'id="draftPlaySelBtn"',
            'id="draftRemoveSelBtn"',
            'id="draftUndoBtn"',
            'id="draftRedoBtn"',
            'id="clipAudioWhisperBtn"',
            '/draft-transition-preview',
        ):
            self.assertIn(token, self.html)

    def test_backend_fast_audio_default_and_hub_excisions_and_no_whisper_on_accept(self):
        self.assertIn("elif parsed_url.path == '/draft-transition-preview':", self.py_curator)
        self.assertIn("skip_whisper=True", self.py_curator)
        self.assertIn('compile_mode', self.py_curator)
        self.assertIn('target_clip["excisions"] = persisted_exc', self.py_curator)
        self.assertIn('--skip-precision', self.py_ddma)
        self.assertIn('clip_excisions = c.get("excisions") or []', self.py_ddma)


if __name__ == "__main__":
    unittest.main()
