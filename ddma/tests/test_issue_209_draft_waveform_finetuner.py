"""Issue 209 — Unit tests for hub-first Draft compile + Waveform Fine-Tuner."""

import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import draft_waveform  # noqa: E402


def _make_test_wav(path: str, sr: int = 16000, dur_s: float = 2.0):
    """Create a synthetic WAV with loud tone [0.0..0.4], quiet silence [0.4..0.7], loud tone [0.7..2.0]."""
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = np.sin(2.0 * math.pi * 440.0 * t) * 0.6
    # Quiet gap [0.45..0.65] with gentle 40Hz wave (zero crossings)
    gap_mask = (t >= 0.45) & (t <= 0.65)
    sig[gap_mask] = np.sin(2.0 * math.pi * 40.0 * t[gap_mask]) * 0.005
    pcm = (np.clip(sig, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestIssue209DraftWaveformAndHubCompile(unittest.TestCase):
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

    def test_waveform_peaks_and_gap_constrained_zero_and_silence_snap(self):
        with tempfile.TemporaryDirectory() as td:
            wav_p = os.path.join(td, "sample.wav")
            _make_test_wav(wav_p)

            wf = draft_waveform.extract_waveform_peaks(wav_p, 0.0, 2.0, num_bins=100)
            self.assertEqual(wf["bins"], 100)
            self.assertEqual(len(wf["peaks"]), 100)

            # Zero-crossing snap strictly inside [0.46, 0.64]
            z = draft_waveform.snap_zero_crossing_in_gap(wav_p, 0.55, 0.46, 0.64)
            self.assertGreaterEqual(z["snapped_s"], 0.46)
            self.assertLessEqual(z["snapped_s"], 0.64)

            # Silence snap strictly inside [0.30, 0.80] should land inside quiet gap [0.45, 0.65]
            s = draft_waveform.snap_silence_in_gap(wav_p, 0.55, 0.30, 0.80)
            self.assertGreaterEqual(s["snapped_s"], 0.44)
            self.assertLessEqual(s["snapped_s"], 0.66)
            self.assertLess(s["rms_db"], -35.0)

    def test_guard_validation_blocks_crossing_unless_explicit_override(self):
        prec = {
            "guard_before": "It is.",
            "guard_before_end": 10.0,
            "fresh_start": 10.2,
            "fresh_end": 15.0,
            "guard_after": "Next",
            "guard_after_start": 15.3,
        }
        # Valid inside inter-word gap
        ok = draft_waveform.validate_bound_against_guards("start", 10.1, prec, override=False)
        self.assertTrue(ok["ok"])
        self.assertFalse(ok["blocked"])

        # Crossing into guard word -> blocked unless override=True
        bad_guard = draft_waveform.validate_bound_against_guards("start", 9.8, prec, override=False)
        self.assertTrue(bad_guard["blocked"])
        self.assertTrue(any("guard" in w.lower() for w in bad_guard["warnings"]))

        forced = draft_waveform.validate_bound_against_guards("start", 9.8, prec, override=True)
        self.assertTrue(forced["ok"])
        self.assertFalse(forced["blocked"])

        # Crossing into selected last word -> blocked
        bad_sel = draft_waveform.validate_bound_against_guards("end", 14.5, prec, override=False)
        self.assertTrue(bad_sel["blocked"])

    def test_part_a_hub_first_draft_compile_and_ep_prefix(self):
        self.assertIn("_resolve_canonical_plan_and_audio", self.py_curator)
        self.assertIn("ep_prefix = _episode_from_plan_path(plan_file)", self.py_ddma)
        self.assertNotIn('if "episode_" in plan_file:', self.py_ddma)
        for route in ("'/draft-start'", "'/draft-status'", "'/draft-waveform'", "'/draft-snap'", "'/draft-accept'", "'/draft-segment-audio'"):
            self.assertIn(route, self.py_curator)

    def test_part_b_draft_studio_modal_and_keyboard_shortcuts_present(self):
        for token in (
            'id="draftStudioModalOverlay"',
            'id="draftMuxVideo"',
            'id="draftWaveformCanvas"',
            'id="draftSegBar"',
            'id="draftAcceptBtn"',
            'id="draftCancelBtn"',
            'id="draftPlayBtn"',
            'id="draftRemoveSelBtn"',
            'id="draftUndoBtn"',
            'function openDraftStudioModal(',
            'function handleDraftStudioKeydown(',
        ):
            self.assertIn(token, self.html)


if __name__ == "__main__":
    unittest.main()
