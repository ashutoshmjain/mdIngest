"""Unit tests for Issue 283 (vertical-first web pickup, episode 253 onward).

Fixture: a fake repo root with ddma/projects/episode_998/plan.json,
src/998.md (left-list player), and src/ddma/docs/episodes/998/clips/
mp4s. Covers: vertical>horizontal>absent priority, clip 0 inclusion,
<253 floor (verticals ignored), last-published-only (file without flag
never picks up), page rebuild carries vertical srcs, manifest
idempotency. Disk fallback (TEMP dirs are not git repos) exercises the
same code path the real repo uses after git (presence rule identical).
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
_TEST_REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if os.path.join(_TEST_REPO, 'ingest') not in sys.path:
    sys.path.insert(0, os.path.join(_TEST_REPO, 'ingest'))

import carousel_sync as C
import clips_player as _cp


def make_repo(ep="998", clips=(), verticals=(), page_clips=(1, 2)):
    """clips: {num: {title, vpub}} plan entries. verticals/horizontals are
    implied: every plan clip gets a horizontal mp4; verticals get the
    -vertical mp4 too (only where listed)."""
    root = tempfile.mkdtemp(prefix='vpickup_')
    os.makedirs(os.path.join(root, 'ddma', 'projects', 'episode_%s' % ep))
    os.makedirs(os.path.join(root, 'src', 'ddma', 'docs', 'episodes',
                             ep, 'clips'))
    plan = [{'num': n,
             'title': 'Clip %d' % n,
             'vertical_published': bool(info.get('vpub'))}
            for n, info in sorted(clips.items())]
    with io.open(os.path.join(root, 'ddma', 'projects', 'episode_%s' % ep,
                              'plan.json'),
                 'w', encoding='utf-8', newline='') as fh:
        json.dump(plan, fh)
    for n in clips:
        with io.open(os.path.join(root, 'src', 'ddma', 'docs', 'episodes',
                                  ep, 'clips', '%s-%d.mp4' % (ep, n)),
                     'wb') as fh:
            fh.write(b'\x00' * 16)
    for n in verticals:
        with io.open(os.path.join(root, 'src', 'ddma', 'docs', 'episodes',
                                  ep, 'clips',
                                  '%s-%d-vertical.mp4' % (ep, n)),
                     'wb') as fh:
            fh.write(b'\x00' * 16)
    derived = _cp.build_derived_clips(ep, list(page_clips),
                                      {n: 'Clip %d' % n for n in page_clips})
    block = _cp.render_player_block(int(ep), derived,
                                    trailer=_cp.EP_SOCIALS_TRAILER)
    page = ('# %s : Fixture\r\n\r\n<!-- VIDEO_STRIP_START -->\r\n' % ep
            + block.replace('\n', '\r\n')
            + '\r\n<!-- VIDEO_STRIP_END -->\r\n')
    with io.open(os.path.join(root, 'src', '%s.md' % ep),
                 'w', encoding='utf-8', newline='') as fh:
        fh.write(page)
    return root


class VerticalPickupTests(unittest.TestCase):
    def setUp(self):
        self.roots = []

    def tearDown(self):
        for r in self.roots:
            shutil.rmtree(r, ignore_errors=True)

    def repo(self, **kw):
        r = make_repo(**kw)
        self.roots.append(r)
        return r

    def test_vertical_beats_horizontal(self):
        r = self.repo(ep='999', clips={1: {'vpub': True}, 2: {}},
                      verticals=(1,))
        m = C.player_manifest(r, '999')
        by_num = {c['num']: c for c in m['clips']}
        self.assertEqual(by_num[1]['format'], 'vertical')
        self.assertTrue(by_num[1]['src'].endswith('999-1-vertical.mp4'))
        self.assertEqual(by_num[2]['format'], 'horizontal')
        self.assertTrue(by_num[2]['src'].endswith('999-2.mp4'))

    def test_clip_zero_included_when_vertical(self):
        r = self.repo(ep='999', clips={0: {'vpub': True}}, verticals=(0,))
        m = C.player_manifest(r, '999')
        self.assertEqual([c['num'] for c in m['clips']], [0])
        self.assertEqual(m['clips'][0]['format'], 'vertical')

    def test_absent_when_nothing_published(self):
        r = self.repo(ep='999', clips={5: {}}, verticals=())
        # Remove the horizontal too: no files at all.
        os.remove(os.path.join(r, 'src', 'ddma', 'docs', 'episodes',
                               '999', 'clips', '999-5.mp4'))
        m = C.player_manifest(r, '999')
        self.assertEqual(m['clips'], [])

    def test_below_floor_ignores_verticals(self):
        r = self.repo(ep='252', clips={1: {'vpub': True}}, verticals=(1,))
        vnums, _src = C.website_vertical_nums(r, '252')
        self.assertEqual(vnums, [])
        m = C.player_manifest(r, '252')
        self.assertEqual(len(m['clips']), 1)
        self.assertEqual(m['clips'][0]['format'], 'horizontal')

    def test_file_without_flag_never_picks_up(self):
        # Re-render alone (file present, no Publish flag) stays absent.
        r = self.repo(ep='999', clips={1: {'vpub': False}}, verticals=(1,))
        vnums, _src = C.website_vertical_nums(r, '999')
        self.assertEqual(vnums, [])
        m = C.player_manifest(r, '999')
        by_num = {c['num']: c for c in m['clips']}
        self.assertEqual(by_num[1]['format'], 'horizontal')

    def test_flag_without_file_never_picks_up(self):
        # Publish flag but the website file missing: no dead vertical.
        r = self.repo(ep='999', clips={1: {'vpub': True}}, verticals=())
        vnums, _src = C.website_vertical_nums(r, '999')
        self.assertEqual(vnums, [])

    def test_page_rebuild_carries_vertical_srcs(self):
        r = self.repo(ep='999', clips={0: {'vpub': True}, 1: {'vpub': True},
                                       2: {}},
                      verticals=(0, 1), page_clips=(1, 2))
        text = io.open(os.path.join(r, 'src', '999.md'),
                       encoding='utf-8', newline='').read()
        new_text, changed, meta = C._sync_player_page(text, r, '999')
        self.assertTrue(meta.get('ok'), meta)
        self.assertTrue(changed)
        self.assertIn('999-0-vertical.mp4', new_text)
        self.assertIn('999-1-vertical.mp4', new_text)
        self.assertIn('999-2.mp4', new_text)
        self.assertIn('data-clip="0"', new_text)

    def test_manifest_write_idempotent(self):
        r = self.repo(ep='999', clips={1: {'vpub': True}}, verticals=(1,))
        changed1, path, _m1 = C.write_player_manifest(r, '999')
        self.assertTrue(changed1)
        self.assertTrue(os.path.isfile(path))
        changed2, _p2, _m2 = C.write_player_manifest(r, '999')
        self.assertFalse(changed2)
        with io.open(path, encoding='utf-8') as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk['clips'][0]['src'],
                         'ddma/docs/episodes/999/clips/999-1-vertical.mp4')

    def test_manifest_titles_verbatim(self):
        r = self.repo(ep='999', clips={3: {'vpub': True}}, verticals=(3,))
        m = C.player_manifest(r, '999')
        self.assertEqual(m['clips'][0]['title'], 'Clip 3')
        self.assertEqual(m['episode'], '999')


if __name__ == '__main__':
    unittest.main()
