"""Tests for Issue 225: Selection words panel, Full Clip tab, Esc-never-closes, confined playback, audio parity."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
CURATOR_HTML = DDMA_DIR / "curator.html"
DDMA_PY = DDMA_DIR / "ddma.py"
RUN_CURATOR = DDMA_DIR / "scratch" / "run_curator.py"
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))

import draft_waveform as dw  # noqa: E402


class TestIssue225DraftUISelectionFullClipParity(unittest.TestCase):
    def test_selection_words_full_partial_and_sound_only(self):
        html = CURATOR_HTML.read_text(encoding="utf-8")
        m = re.search(r"(function _draftComputeSelectionWords\(.*?)\n\s*function _draftUpdateSelectionAndDurationPanels", html, flags=re.S)
        self.assertIsNotNone(m, "_draftComputeSelectionWords not found in curator.html")
        js = m.group(1) + """
const words = [
  { word: "The", start: 10.0, end: 10.4 },
  { word: "Palisades", start: 10.4, end: 11.2 },
  { word: "shut", start: 11.2, end: 11.6 },
  { word: "down", start: 11.6, end: 12.1 }
];
console.log(JSON.stringify({
  full_and_partial: _draftComputeSelectionWords(10.30, 11.30, words),
  sound_only: _draftComputeSelectionWords(5.0, 5.8, words),
}));
"""
        p = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)
        res = json.loads(p.stdout.strip())
        hits = res["full_and_partial"]
        # "The" [10.0..10.4] overlaps [10.30..11.30] by 0.10/0.40 = 25% -> partial=True
        # "Palisades" [10.4..11.2] -> 100% -> partial=False
        # "shut" [11.2..11.6] overlaps by 0.10/0.40 = 25% -> partial=True
        by_w = {h["word"]: h["partial"] for h in hits}
        self.assertEqual(by_w, {"The": True, "Palisades": False, "shut": True})
        self.assertEqual(res["sound_only"], [])

    def test_full_clip_waveform_overview_and_excision_splice(self):
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "253-4-draft.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=320x320:r=25:d=12.0",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12.0",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k",
                    str(mp4),
                ],
                check=True, capture_output=True,
            )
            full_wf = dw.build_assembled_transition_preview(
                str(mp4), clip_t=0.0, full_clip=True, num_bins=600, excisions_clip=[]
            )
            self.assertAlmostEqual(full_wf["duration"], 12.0, delta=0.15)
            self.assertEqual(full_wf["win_start_clip"], 0.0)
            self.assertGreater(len(full_wf["peaks"]), 100)

            exc_wf = dw.build_assembled_transition_preview(
                str(mp4), clip_t=0.0, full_clip=True, num_bins=600,
                excisions_clip=[{"start_s": 3.0, "end_s": 5.0}],
            )
            self.assertAlmostEqual(exc_wf["duration"], 10.0, delta=0.15)
            self.assertAlmostEqual(exc_wf["total_removed_s"], 2.0, delta=0.05)

    def test_curator_html_issue_225_ui_invariants_and_syntax(self):
        html = CURATOR_HTML.read_text(encoding="utf-8")
        # 1. Selection panel present, duplicate caption box removed
        self.assertIn('id="draftSelectionPanel"', html)
        self.assertIn('id="draftDurationStrip"', html)
        self.assertNotIn('id="draftLiveCaptionBox"', html)
        self.assertIn("no words — sound only", html)
        # 2. Full Clip is first ribbon tab
        self.assertIn("{ id: 'full_clip', label: 'Full Clip', full_clip: true", html)
        # 3. Esc never closes/cancels Draft
        idx_kd = html.find("function handleDraftStudioKeydown(e)")
        self.assertNotEqual(idx_kd, -1)
        m_esc = re.search(r"if \(e\.code === 'Escape'\)\s*\{.*?\n\s*return true;\s*\n\s*\}", html[idx_kd:idx_kd + 1000], flags=re.S)
        self.assertIsNotNone(m_esc)
        self.assertNotIn("closeDraftStudioModal", m_esc.group(0), "Esc must NEVER close Draft modal")
        # 4. Confined selection playback
        self.assertIn("selection_once", html)
        self.assertIn("confinedSelStart", html)
        # 5. JS syntax valid
        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write("\n".join(scripts))
            tf_path = tf.name
        try:
            r = subprocess.run(["node", "--check", tf_path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"curator.html JS syntax error: {r.stderr}")
        finally:
            os.unlink(tf_path)

    def test_audio_parity_filtergraph_between_ddma_cut_and_audio_dialog(self):
        ddma_src = DDMA_PY.read_text(encoding="utf-8")
        rc_src = RUN_CURATOR.read_text(encoding="utf-8")
        for src_name, src in (("ddma.py", ddma_src), ("run_curator.py", rc_src)):
            self.assertIn("amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11[out]", src, src_name)
            self.assertIn('vol_m = float(seg.get("volume", 1.0))', src, src_name)
            self.assertIn('fade_out = float(seg.get("fade_out", 2.0))', src, src_name)
            self.assertIn('silence_front = float(seg.get("silence_before", seg.get("gap", 0.2)))', src, src_name)


if __name__ == "__main__":
    unittest.main()
