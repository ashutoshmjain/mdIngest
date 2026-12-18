"""Issue 219 — Unit tests for Draft Transition Scalpel (6s windows, ready-only dialog, single status)."""

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import draft_waveform  # noqa: E402


class TestIssue219DraftTransitionScalpel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (REPO_ROOT / "ddma" / "curator.html").read_text(encoding="utf-8")
        cls.py_curator = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(encoding="utf-8")

    def test_curator_inline_scripts_parse_with_node(self):
        scripts = re.findall(r"<script\b[^>]*>([\s\S]*?)</script>", self.html, flags=re.IGNORECASE)
        inline = [s for s in scripts if s.strip()]
        self.assertGreater(len(inline), 0)
        for idx, code in enumerate(inline):
            # Issue 256 family: UTF-8 stdin (Windows cp1252 cannot encode ✓/→).
            cp = subprocess.run(["node", "--check"], input=code, text=True,
                                encoding="utf-8", capture_output=True)
            self.assertEqual(cp.returncode, 0, f"Inline script #{idx + 1} syntax error:\n{cp.stderr}")

    def test_transition_windows_are_exact_6s_flow_check_windows(self):
        out_segs = [
            {"seg_index": 0, "type": "audio", "label": "Audio 1", "start": 100.0, "end": 120.0, "duration": 20.0,
             "mux_start": 0.0, "mux_end": 20.0, "text": "One two three four five six seven eight nine ten",
             "selected_first": "one", "selected_last": "ten", "precision": None, "alignment_error": ""},
            {"seg_index": 1, "type": "music", "label": "Bluesy", "duration": 5.5, "mux_start": 20.0, "mux_end": 24.5},
            {"seg_index": 2, "type": "audio", "label": "Audio 2", "start": 150.0, "end": 180.0, "duration": 30.0,
             "mux_start": 24.5, "mux_end": 54.5, "text": "Alpha beta gamma delta epsilon",
             "selected_first": "alpha", "selected_last": "epsilon", "precision": None, "alignment_error": ""},
            {"seg_index": 3, "type": "music", "label": "Conclusions", "duration": 5.5, "mux_start": 54.5, "mux_end": 60.0},
        ]
        trs = draft_waveform.build_transition_windows("", out_segs, half_window_s=3.0, num_bins=100, intro_duration_s=2.0)
        labels = [t["label"] for t in trs]
        self.assertEqual(labels, [
            "Intro → Audio 1",
            "Audio 1 → Bluesy",
            "Bluesy → Audio 2",
            "Audio 2 → Conclusions",
        ])
        for t in trs:
            self.assertAlmostEqual(t["window_duration"], 6.0, places=2)
            self.assertAlmostEqual(t["win_end"] - t["win_start"], 6.0, places=2)
            self.assertGreaterEqual(t["anchor_s"], t["win_start"])
            self.assertLessEqual(t["anchor_s"], t["win_end"])

        lines = draft_waveform._build_compact_caption_lines(out_segs, intro_duration_s=2.0)
        self.assertGreaterEqual(len(lines), 3)
        for ln in lines:
            self.assertLessEqual(len(ln["text"].split()), 8)

    def test_single_status_pill_and_compact_caption_and_ready_only_open(self):
        self.assertIn('id="draftSingleStatusPill"', self.html)
        self.assertNotIn('id="draftStaleBadge"', self.html)
        self.assertNotIn('id="draftVideoCompilingOverlay"', self.html)
        self.assertIn('id="draftDurationStrip"', self.html)
        self.assertNotIn('id="draftLiveCaptionBox"', self.html)
        self.assertIn('async function _draftOpenReadyDialog(', self.html)
        self.assertIn('function _draftPollUntilReady(', self.html)

    def test_backend_draft_sig_cache_validity_present(self):
        self.assertIn('def _draft_sig_path(', self.py_curator)
        self.assertIn('def _write_draft_sig(', self.py_curator)
        self.assertIn('"cache_valid": True', self.py_curator)


if __name__ == "__main__":
    unittest.main()
