"""Tests for Issue 224: Draft single-click open, Whisper cache reuse, and -draft.mp4 waveform slot."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
SCRATCH_DIR = DDMA_DIR / "scratch"
CURATOR_HTML = DDMA_DIR / "curator.html"
RUN_CURATOR = SCRATCH_DIR / "run_curator.py"


class TestIssue224DraftSingleClickAndWaveform(unittest.TestCase):
    def test_draft_sig_ignores_generated_caption_chunks_and_tracks_inputs(self):
        driver = f"""
import sys, json
sys.path.insert(0, r'{SCRATCH_DIR}')
import run_curator as R

base_clip = {{
    'num': 4,
    'title': 'Catalog Of Realities',
    'segments': [{{'type': 'audio', 'start': 10.0, 'end': 30.0, 'duration': 20.0}}],
    'excisions': [],
    'caption_chunks': [],
}}
after_compile_clip = dict(base_clip)
after_compile_clip['caption_chunks'] = [{{'start': 1.7, 'end': 4.0, 'text': 'hello world'}}]

edited_seg_clip = dict(after_compile_clip)
edited_seg_clip['segments'] = [{{'type': 'audio', 'start': 10.0, 'end': 31.0, 'duration': 21.0}}]

edited_exc_clip = dict(after_compile_clip)
edited_exc_clip['excisions'] = [{{'seg_index': 0, 'start_s': 11.0, 'end_s': 11.5, 'duration_s': 0.5}}]

print(json.dumps({{
    'sig_before': R._draft_clip_sig(base_clip, 'Ep 253'),
    'sig_after': R._draft_clip_sig(after_compile_clip, 'Ep 253'),
    'sig_seg_edit': R._draft_clip_sig(edited_seg_clip, 'Ep 253'),
    'sig_exc_edit': R._draft_clip_sig(edited_exc_clip, 'Ep 253'),
    'prec_before': R._precision_input_sig(base_clip),
    'prec_after': R._precision_input_sig(after_compile_clip),
    'prec_seg_edit': R._precision_input_sig(edited_seg_clip),
    'prec_exc_edit': R._precision_input_sig(edited_exc_clip),
}}))
"""
        p = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        res = json.loads([ln for ln in p.stdout.splitlines() if ln.strip()][-1])
        self.assertEqual(
            res["sig_before"], res["sig_after"],
            "Generated caption_chunks must NOT invalidate _draft_clip_sig (root cause of 2-click Draft bug)",
        )
        self.assertNotEqual(res["sig_before"], res["sig_seg_edit"], "Segment edit must invalidate _draft_clip_sig")
        self.assertNotEqual(res["sig_before"], res["sig_exc_edit"], "Excision edit must invalidate _draft_clip_sig")
        self.assertEqual(res["prec_before"], res["prec_after"], "Precision sig must remain reusable across caption generation")
        self.assertNotEqual(res["prec_before"], res["prec_seg_edit"], "Segment edit must invalidate precision sig")
        self.assertNotEqual(res["prec_before"], res["prec_exc_edit"], "Excision edit must invalidate precision sig")

    def test_draft_transition_preview_resolves_draft_mp4_slot_first(self):
        rc_src = RUN_CURATOR.read_text(encoding="utf-8")
        idx = rc_src.find("elif parsed_url.path == '/draft-transition-preview':")
        self.assertNotEqual(idx, -1)
        block = rc_src[idx:idx + 1400]
        self.assertIn('f"{ep_num}-{clip_num}-draft.mp4"', block, "/draft-transition-preview must resolve -draft.mp4 first")
        self.assertIn("reused_precision", rc_src, "Draft compile must support reusing Audio Whisper precision sig")
        self.assertIn('stage_label="Whisper"', rc_src, "Draft progress must emit named stage labels")
        self.assertIn('stage_label="Mux+Cap"', rc_src)
        self.assertIn('stage_label="Waveform"', rc_src)

    def test_curator_html_waveform_error_replaces_ready_and_disables_actions(self):
        html = CURATOR_HTML.read_text(encoding="utf-8")
        self.assertIn("draftStudioState.waveformLoaded !== false && !draftStudioState.waveformError", html)
        self.assertIn("if (draftAcceptBtn) draftAcceptBtn.disabled = !wfOk;", html)
        self.assertIn("_draftSetStatusPill('error', 'Error');", html)
        self.assertIn("if (stJob.status === 'running')", html, "Clicking Draft during running job must reattach, not restart")
        self.assertIn("draftStudioState.openingInFlight", html, "Single-open guard must prevent duplicate dialogs")
        self.assertIn("job.stage_label", html, "Draft button must render stage label alongside %")

        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write("\n".join(scripts))
            tf_path = tf.name
        try:
            r = subprocess.run(["node", "--check", tf_path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"curator.html JS syntax error: {r.stderr}")
        finally:
            os.unlink(tf_path)


if __name__ == "__main__":
    unittest.main()
