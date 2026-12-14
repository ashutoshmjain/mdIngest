"""Tests for Issue 235 — Canonical hub lock state (/clip-lock), plan_rev refresh after Draft compile, and honest UI."""
import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Issue235MosaicLockSyncTests(unittest.TestCase):
    def test_run_curator_has_clip_lock_and_refreshes_plan_rev_after_draft_compile(self):
        rc_path = os.path.join(REPO_ROOT, 'ddma', 'scratch', 'run_curator.py')
        with io.open(rc_path, encoding='utf-8') as fh:
            src = fh.read()

        # Dedicated canonical hub-first lock endpoint
        self.assertIn("elif parsed_url.path == '/clip-lock':", src)
        self.assertIn('target_clip["locked"] = desired_locked', src)
        self.assertIn('new_rev = save_plan(project_id, plan_data, writer="curator")', src)

        # Draft compile worker refreshes _plan_rev_cache via load_plan after ddma.py child process
        self.assertIn('_pdata_post = load_plan(project_id, writer="curator")', src)

        # Mosaic export dry_run returns canonical locked state without paid call
        self.assertIn('"locked": is_locked,', src)
        self.assertIn('if not is_locked and not dry_run:', src)

    def test_curator_html_toggle_clip_lock_uses_clip_lock_and_reverts_on_failure(self):
        html_path = os.path.join(REPO_ROOT, 'ddma', 'curator.html')
        with io.open(html_path, encoding='utf-8') as fh:
            html = fh.read()

        self.assertIn('async function toggleClipLock(clipIdx, event)', html)
        self.assertIn('/clip-lock?id=', html)
        self.assertIn('clip.locked = prevLocked;', html)
        self.assertIn('updateStateBar(`Save failed: ${msg}`);', html)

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
