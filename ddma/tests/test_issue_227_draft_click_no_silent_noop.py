"""Tests for Issue 227: Draft click never silently no-ops; cache sig tracks precision CACHE_VERSION."""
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


class TestIssue227DraftClickNoSilentNoop(unittest.TestCase):
    def test_draft_and_precision_sigs_track_whisper_cache_version(self):
        driver = f"""
import sys, json
sys.path.insert(0, r'{DDMA_DIR}')
sys.path.insert(0, r'{SCRATCH_DIR}')
import whisper_precision as wp
import run_curator as R

clip = {{
    'num': 4,
    'title': 'Catalog Of Realities',
    'segments': [{{'type': 'audio', 'start': 810.0, 'end': 932.18, 'duration': 122.18}}],
    'excisions': [],
}}
s_v3 = R._draft_clip_sig(clip, 'Ep 253')
p_v3 = R._precision_input_sig(clip)
old_ver = wp.CACHE_VERSION
wp.CACHE_VERSION = 'v99-test-upgrade'
s_v99 = R._draft_clip_sig(clip, 'Ep 253')
p_v99 = R._precision_input_sig(clip)
wp.CACHE_VERSION = old_ver
print(json.dumps({{'s_v3': s_v3, 's_v99': s_v99, 'p_v3': p_v3, 'p_v99': p_v99}}))
"""
        p = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        res = json.loads([ln for ln in p.stdout.splitlines() if ln.strip()][-1])
        self.assertNotEqual(res["s_v3"], res["s_v99"], "Bumping whisper_precision.CACHE_VERSION must invalidate _draft_clip_sig")
        self.assertNotEqual(res["p_v3"], res["p_v99"], "Bumping whisper_precision.CACHE_VERSION must invalidate _precision_input_sig")

    def test_draft_waveform_endpoint_defaults_read_only_no_sync_whisper(self):
        rc_src = RUN_CURATOR.read_text(encoding="utf-8")
        idx = rc_src.find("elif parsed_url.path == '/draft-waveform':")
        self.assertNotEqual(idx, -1)
        block = rc_src[idx:idx + 500]
        self.assertIn("params.get('precision', ['false'])", block, "/draft-waveform must default to precision=false (read-only)")

    def test_curator_html_draft_open_has_feedback_timeout_and_valid_js(self):
        html = CURATOR_HTML.read_text(encoding="utf-8")
        self.assertIn("&precision=false", html, "_draftOpenReadyDialog must pass precision=false")
        self.assertIn("⏳ Opening...", html, "Opening Draft must show immediate button feedback")
        self.assertIn("⏳ Checking...", html, "First Draft click must show immediate button feedback")
        self.assertIn("new AbortController()", html, "_draftOpenReadyDialog must timeout rather than latching openingInFlight forever")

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
