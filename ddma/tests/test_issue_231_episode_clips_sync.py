"""Tests for Issue 231 — Episode page missing published clips."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, 'ddma'))

import carousel_sync as C


class Issue231EpisodeClipsSyncTests(unittest.TestCase):
    def setUp(self):
        self.dirs = []

    def tearDown(self):
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def _make_env(self, ep='252', nl='\n', has_carousel=False, mp4s=(0, 1, 2), published=(0, 1, 2), hub_only=True):
        root = tempfile.mkdtemp(prefix='issue231_repo_')
        hub = tempfile.mkdtemp(prefix='issue231_hub_')
        self.dirs.extend([root, hub])

        clips_dir = os.path.join(root, 'src', 'ddma', 'docs', 'episodes', ep, 'clips')
        os.makedirs(clips_dir, exist_ok=True)
        for n in mp4s:
            with io.open(os.path.join(clips_dir, f'{ep}-{n}.mp4'), 'wb') as fh:
                fh.write(b'\x00' * 32)

        plan = [
            {
                'num': n,
                'title': f'Clip Title {n}',
                'published': (n in published),
                'published_url': f'https://github.com/ashutoshmjain/deepDive/blob/master/src/ddma/docs/episodes/{ep}/clips/{ep}-{n}.mp4' if n in published else None,
            }
            for n in sorted(set(mp4s) | set(published))
        ]
        if hub_only:
            hub_ep = os.path.join(hub, 'episodes', ep)
            os.makedirs(hub_ep, exist_ok=True)
            with io.open(os.path.join(hub_ep, 'plan.json'), 'w', encoding='utf-8') as fh:
                json.dump(plan, fh)
        else:
            proj_ep = os.path.join(root, 'ddma', 'projects', f'episode_{ep}')
            os.makedirs(proj_ep, exist_ok=True)
            with io.open(os.path.join(proj_ep, 'plan.json'), 'w', encoding='utf-8') as fh:
                json.dump(plan, fh)

        if has_carousel:
            first_card = C.render_card(ep, mp4s[0], f'Clip Title {mp4s[0]}', nl=nl)
            strip = C.render_video_strip(first_card, nl=nl)
            page = nl.join([
                f'# {ep} : Test Episode',
                '',
                f'<!-- SIDEBAR_TITLE: Test Episode -->',
                '',
                strip,
                '',
                'Body text here.',
                '',
            ])
        else:
            page = nl.join([
                f'# {ep} : Test Episode',
                '',
                f'<!-- SIDEBAR_TITLE: Test Episode -->',
                '',
                'Body text here.',
                '',
                '<!-- LISTEN_BUTTONS_START -->',
                '<center>listen</center>',
                '<!-- LISTEN_BUTTONS_END -->',
                '',
            ])
        with io.open(os.path.join(root, 'src', f'{ep}.md'), 'w', encoding='utf-8', newline='') as fh:
            fh.write(page)
        return root, hub

    def test_bootstrap_carousel_on_lf_hub_only_episode(self):
        """sync_carousel_card bootstraps VIDEO_STRIP on an LF page with hub-only plan."""
        root, hub = self._make_env(ep='252', nl='\n', has_carousel=False, mp4s=(0, 1, 2), published=(0, 1, 2), hub_only=True)
        status, detail = C.sync_carousel_card(root, '252', 0, hub_root=hub)
        self.assertEqual(status, 'card added', detail)
        self.assertIn('bootstrapped', detail)

        status2, detail2 = C.sync_carousel_card(root, '252', 2, hub_root=hub)
        self.assertEqual(status2, 'card added', detail2)

        status3, detail3 = C.sync_carousel_card(root, '252', 1, hub_root=hub)
        self.assertEqual(status3, 'card added', detail3)

        raw = io.open(os.path.join(root, 'src', '252.md'), 'rb').read()
        self.assertEqual(raw.count(b'\r\n'), 0, 'LF-only file must stay LF-only')
        text = raw.decode('utf-8')
        nums = [int(n) for n in re.findall(r'252-(\d+)\.mp4', text)]
        self.assertEqual(nums, [0, 1, 2])
        self.assertIn('<!-- VIDEO_STRIP_START -->', text)
        self.assertIn('<!-- VIDEO_STRIP_END -->', text)
        self.assertIn('https://www.tiktok.com/@shutoshabot', text)
        self.assertIn('https://www.instagram.com/shutoshabot/', text)
        self.assertIn('https://www.youtube.com/playlist?list=PLIX4sFsmu37q8rU8HKTLhdLPZQadcvx-K', text)

    def test_check_status_is_readonly_and_sync_episode_carousel_is_idempotent(self):
        """check_carousel_sync_status never mutates disk; sync_episode_carousel backfills all missing clips."""
        root, hub = self._make_env(ep='250', nl='\n', has_carousel=True, mp4s=(0, 1, 2, 3), published=(0, 1, 2, 3), hub_only=True)
        page_path = os.path.join(root, 'src', '250.md')
        before_bytes = io.open(page_path, 'rb').read()

        st = C.check_carousel_sync_status(root, '250', hub_root=hub)
        self.assertTrue(st['needs_sync'])
        self.assertFalse(st['in_sync'])
        self.assertEqual(st['missing_in_page'], [1, 2, 3])
        self.assertEqual(io.open(page_path, 'rb').read(), before_bytes, 'Read-only status check must not write disk')

        res = C.sync_episode_carousel(root, '250', hub_root=hub)
        self.assertTrue(res['success'])
        self.assertTrue(res['changed'])
        self.assertEqual(res['added'], [1, 2, 3])
        self.assertEqual(res['after'], [0, 1, 2, 3])

        res2 = C.sync_episode_carousel(root, '250', hub_root=hub)
        self.assertTrue(res2['success'])
        self.assertFalse(res2['changed'])
        self.assertEqual(res2['added'], [])

        st2 = C.check_carousel_sync_status(root, '250', hub_root=hub)
        self.assertFalse(st2['needs_sync'])
        self.assertTrue(st2['in_sync'])
        self.assertEqual(st2['published_count'], 4)
        self.assertEqual(st2['page_count'], 4)

    def test_cockpit_has_clips_sync_badge_and_valid_js(self):
        """Cockpit exposes #clips-sync-badge, #btn-sync-episode-clips, and passes node --check."""
        cockpit_path = os.path.join(REPO_ROOT, 'ingest', 'cockpit.html')
        html = io.open(cockpit_path, encoding='utf-8').read()
        self.assertIn('id="clips-sync-badge"', html)
        self.assertIn('id="btn-sync-episode-clips"', html)
        self.assertIn('function triggerSyncEpisodeClips()', html)
        self.assertIn('/api/episode/sync_clips', html)

        scripts = re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.DOTALL)
        self.assertTrue(scripts)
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
                    self.assertEqual(p.returncode, 0, f'cockpit.html script #{idx} syntax error: {p.stderr}')
                finally:
                    os.unlink(tmp_js)


if __name__ == '__main__':
    unittest.main()
