"""Issue 267 — compact clips player: equal-height panes desktop, player-first mobile.

Pins: the generator emits the compact layout (list scrolls internally at
the stage height, socials inside the stage, mobile column-reverse with a
capped picker); the committed 252/253 pages equal the generator output
byte-for-byte (clip set/titles/socials unchanged); regeneration is
idempotent.
"""
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import clips_player as cp  # noqa: E402
from test_issue_260_clips_pill_player import (  # noqa: E402
    GOLDEN_252, GOLDEN_253,
)


def _read_ep(testcase, num):
    p = REPO_ROOT / "src" / ("%d.md" % num)
    if not p.exists():
        testcase.skipTest("no src/%d.md in this clone" % num)
    text = p.read_text(encoding="utf-8")
    if "oph-cliplist" not in text:
        testcase.skipTest("player not in this clone (deepDive-only)")
    return text


class TestIssue267CompactClipsPlayer(unittest.TestCase):
    def _block(self, ep):
        golden = GOLDEN_252 if ep == 252 else GOLDEN_253
        return cp.render_player_block(ep, golden,
                                      trailer=cp.EP_SOCIALS_TRAILER)

    def test_desktop_equal_height_scroll_css(self):
        css = self._block(252)
        self.assertIn(".oph-cliplist-wrap { display: flex; gap: 16px; "
                      "align-items: stretch;", css)
        self.assertIn(".oph-cliplist { width: 260px; flex: 0 0 auto; "
                      "min-height: 0; overflow-y: auto; }", css)

    def test_mobile_player_first_picker_capped(self):
        css = self._block(252)
        self.assertIn("@media (max-width: 640px) {", css)
        mobile = css.split("@media (max-width: 640px) {", 1)[1]
        self.assertIn(".oph-cliplist-wrap { flex-direction: column-reverse; }",
                      mobile)
        self.assertIn(".oph-cliplist { width: 100%; max-height: 220px; }",
                      mobile)
        self.assertIn(".oph-clipstage { width: 100%; }", mobile)

    def test_socials_inside_stage(self):
        block = self._block(252)
        self.assertIn("<!-- OPH_SOCIALS_START -->", block)
        self.assertIn("<!-- OPH_SOCIALS_END -->", block)
        stage = block.split('<div class="oph-clipstage">', 1)[1]
        stage_html = stage.split("</script>", 1)[0]
        self.assertIn("OPH_SOCIALS_START", stage_html)
        self.assertIn("TikTok", stage_html)

    def test_fit_and_autoscroll_js(self):
        block = self._block(252)
        self.assertIn("window.oph_clip_fit", block)
        self.assertIn("stage.offsetHeight", block)
        self.assertIn("scrollIntoView({ block: 'nearest' })", block)

    def test_clip_set_unchanged_both_episodes(self):
        for ep, golden in ((252, GOLDEN_252), (253, GOLDEN_253)):
            text = _read_ep(self, ep)
            btns = re.findall(r'<button class="oph-clipbtn[^"]*" data-clip="(\d+)"',
                              text)
            self.assertEqual([int(n) for n in btns],
                             [n for n, _, _ in golden])
            titles = re.findall(r'<button class="oph-clipbtn[^"]*" data-clip="\d+"[^>]*>(.*?)</button>',
                                text)
            self.assertEqual(titles, [t for _, t, _ in golden])

    def test_pages_equal_generator_output(self):
        for ep, golden in ((252, GOLDEN_252), (253, GOLDEN_253)):
            text = _read_ep(self, ep)
            expected = ("<!-- VIDEO_STRIP_START -->\n"
                        + cp.render_player_block(ep, golden,
                                                 trailer=cp.EP_SOCIALS_TRAILER)
                        + "<!-- VIDEO_STRIP_END -->")
            self.assertIn(expected, text)

    def test_regeneration_idempotent(self):
        for ep in (252, 253):
            if not (REPO_ROOT / "src" / ("%d.md" % ep)).exists():
                self.skipTest("no src/%d.md in this clone" % ep)
            clips, _ = cp.derive_episode_clips(REPO_ROOT, ep)
            res = cp.migrate_episode_page(
                REPO_ROOT / "src" / ("%d.md" % ep), ep, clips,
                trailer=cp.EPISODE_TRAILERS[ep])
            self.assertTrue(res.get("ok"), res)
            self.assertFalse(res.get("changed"), res)


if __name__ == "__main__":
    unittest.main()
