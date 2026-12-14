"""Tests for Issues 232-233 — Draft fixed-viewport selection, I/O keys, Round-2 excision mapping, and reopened state."""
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


class Issues232And233Tests(unittest.TestCase):
    def test_round2_excision_mapping_steps_over_persisted_excisions(self):
        """Issue 233: After Round-1 Accept persists a 10.288s excision, Round-2 mapping stays exact."""
        clip = {
            'num': 7,
            'title': 'Runtime Monitor Evasion',
            'segments': [
                {'type': 'audio', 'start': 1304.48, 'end': 1390.30, 'duration': 85.82, 'text': 'hello world'},
                {'type': 'music', 'duration': 5.5},
                {'type': 'audio', 'start': 1406.58, 'end': 1453.08, 'duration': 46.50, 'text': 'second part'},
            ],
            'excisions': [
                {'seg_index': 0, 'start_s': 1312.242, 'end_s': 1322.53, 'duration_s': 10.288},
            ],
        }
        wf = DW.build_mux_timeline_and_waveforms(
            audio_path='',
            clip=clip,
            pad_s=0.5,
            num_bins=16,
            run_precision=False,
            intro_duration_s=1.7,
        )
        segs = wf['segments']
        self.assertEqual(len(segs), 3)
        # Seg 0 effective duration must be 85.82 - 10.288 = 75.532s
        self.assertAlmostEqual(segs[0]['duration'], 75.532, places=2)
        self.assertEqual(segs[0]['persisted_excisions'], [[1312.242, 1322.53]])

        # Round-2 excision BEFORE the persisted cut: clip [3.7, 5.7] -> seg0 offset [2.0, 4.0] -> src [1306.48, 1308.48]
        m_before = DW.map_clip_excision_to_segments(3.7, 5.7, segs, intro_duration_s=1.7)
        self.assertEqual(len(m_before), 1)
        self.assertAlmostEqual(m_before[0]['start_s'], 1306.48, places=2)
        self.assertAlmostEqual(m_before[0]['end_s'], 1308.48, places=2)

        # Round-2 excision AFTER the persisted cut:
        # In the compiled Draft mp4, offset 10.0s into seg0 is AFTER the cut (which starts at 1312.242 - 1304.48 = 7.762s).
        # So offset 10.0s must step over the 10.288s cut -> 1304.48 + 10.0 + 10.288 = 1324.768s!
        m_after = DW.map_clip_excision_to_segments(1.7 + 10.0, 1.7 + 12.0, segs, intro_duration_s=1.7)
        self.assertEqual(len(m_after), 1)
        self.assertEqual(m_after[0]['seg_index'], 0)
        self.assertAlmostEqual(m_after[0]['start_s'], 1324.768, places=2)
        self.assertAlmostEqual(m_after[0]['end_s'], 1326.768, places=2)

    def test_curator_html_fixed_viewport_io_keys_video_sync_and_persisted_state(self):
        """Issues 232 & 233: Fixed viewport, frozen drag coords, I/O keys, mux sync, persisted state, valid JS."""
        html_path = os.path.join(REPO_ROOT, 'ddma', 'curator.html')
        with io.open(html_path, encoding='utf-8') as fh:
            html = fh.read()

        # Issue 232: Fixed viewport & frozen drag window
        self.assertIn('viewStart: 0', html)
        self.assertIn('dragVStart', html)
        self.assertIn('dragVEnd', html)
        self.assertIn('function _draftZoomAround(', html)
        # Issue 232: I/O keyboard shortcuts + legend
        self.assertIn("e.code === 'KeyI'", html)
        self.assertIn("e.code === 'KeyO'", html)
        self.assertIn('I/O mark in/out', html)
        # Issue 233: Two-way Mux Video <-> Waveform sync + persisted excision state on reopen
        self.assertIn('function _draftSyncVideoToCursor(', html)
        self.assertIn('payload.persisted_excisions', html)
        self.assertIn('draftStudioState.persistedRemovedS', html)
        self.assertIn('refreshClipDurationPill(clipIdx)', html)

        # Valid JS syntax check via node --check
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

    def test_run_curator_draft_waveform_exposes_persisted_excisions(self):
        """Issue 233: /draft-waveform returns persisted_excisions and persisted_removed_s."""
        rc_path = os.path.join(REPO_ROOT, 'ddma', 'scratch', 'run_curator.py')
        with io.open(rc_path, encoding='utf-8') as fh:
            src = fh.read()
        self.assertIn('payload["persisted_excisions"] = _persisted_exc', src)
        self.assertIn('payload["persisted_removed_s"] =', src)


if __name__ == '__main__':
    unittest.main()
