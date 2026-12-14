"""Tests for Issue 234 — Draft single playback clock, exact Space pause/resume, and CBR preview audio."""
import inspect
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, 'ddma'))

import draft_waveform as DW


class Issue234DraftPlaybackClockTests(unittest.TestCase):
    def test_encode_pcm_to_mp3_bytes_uses_cbr_not_vbr(self):
        """Piped MP3 preview must use CBR (-b:a) so browser seeking never drifts on headerless VBR."""
        src = inspect.getsource(DW.encode_pcm_to_mp3_bytes)
        self.assertIn('"-b:a"', src)
        self.assertNotIn('"-q:a"', src)

    def test_curator_html_single_mux_clock_raf_and_cache_and_valid_js(self):
        """curator.html uses draftMuxVideo as single clock when excisions==0, caches CBR preview, and parses cleanly."""
        html_path = os.path.join(REPO_ROOT, 'ddma', 'curator.html')
        with io.open(html_path, encoding='utf-8') as fh:
            html = fh.read()

        self.assertIn("playingClock: null", html)
        self.assertIn("function _draftStartPlaybackRaf()", html)
        self.assertIn("draftStudioState.playingClock = 'mux'", html)
        self.assertIn("draftStudioState.previewCacheKey !== cacheKey", html)
        self.assertIn("draftSegPreviewAudio.addEventListener('loadedmetadata'", html)

        scripts = re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.DOTALL)
        node = shutil.which('node')
        if node:
            for idx, sc in enumerate(scripts):
                if not sc.strip():
                    continue
                with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False, encoding='utf-8') as tf:
                    tf.write(sc)
                    tmp_js = tf.name
                try:
                    p = subprocess.run([node, '--check', tmp_js], capture_output=True, text=True)
                    self.assertEqual(p.returncode, 0, f'curator.html script #{idx} syntax error: {p.stderr}')
                finally:
                    os.unlink(tmp_js)


if __name__ == '__main__':
    unittest.main()
