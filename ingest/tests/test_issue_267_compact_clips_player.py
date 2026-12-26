"""Issue 267 — compact clips player: equal-height panes desktop, player-first mobile.

Pins: the generator emits the compact layout (list scrolls internally at
the stage height, socials inside the stage, mobile column-reverse with a
capped picker); the committed 252/253 pages equal the generator output
byte-for-byte (clip set/titles/socials unchanged); regeneration is
idempotent.
"""
import re
import shutil
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import clips_player as cp  # noqa: E402
import carousel_sync as cs  # noqa: E402
from test_issue_260_clips_pill_player import (  # noqa: E402
    GOLDEN_252, GOLDEN_253, FORMATS_253,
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
        formats = None if ep == 252 else FORMATS_253
        return cp.render_player_block(ep, golden,
                                      trailer=cp.EP_SOCIALS_TRAILER,
                                      formats=formats)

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
        for ep in (252, 253):
            text = _read_ep(self, ep)
            expected = ("<!-- VIDEO_STRIP_START -->\n"
                        + self._block(ep)
                        + "<!-- VIDEO_STRIP_END -->")
            self.assertIn(expected, text)

    def _fixture_repo_299(self):
        """Tmp repo root with a vertical-mixed episode (no real-tree writes).

        Issue 285: the old test ran derive+migrate against REPO_ROOT and
        reverted src/253.md to horizontal on every ingest-suite run. All
        regeneration checks now run on this fixture.
        """
        import json
        import tempfile
        root = Path(tempfile.mkdtemp(prefix="i267_"))
        self.addCleanup(shutil.rmtree, str(root), True)
        plan = {"parts": [
            {"num": 0, "title": "Zero Part", "vertical_published": True},
            {"num": 1, "title": "One Part", "vertical_published": True},
            {"num": 2, "title": "Two Part"},
        ]}
        pdir = root / "ddma" / "projects" / "episode_299"
        pdir.mkdir(parents=True)
        (pdir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        cdir = (root / "src" / "ddma" / "docs" / "episodes" / "299" / "clips")
        cdir.mkdir(parents=True)
        for name in ("299-0-vertical.mp4", "299-1-vertical.mp4", "299-2.mp4"):
            with open(cdir / name, "wb") as fh:
                fh.write(b"\x00" * 16)
        # Seed with the pre-285 legacy block (horizontal-only, no formats):
        # the sync must upgrade it to verticals on the first run.
        legacy = cp.build_derived_clips("299", [0, 1, 2],
                                        {0: "Zero Part", 1: "One Part",
                                         2: "Two Part"})
        block = cp.render_player_block(299, legacy,
                                       trailer=cp.EP_SOCIALS_TRAILER)
        page = root / "src" / "299.md"
        page.write_text("# Ep 299\n\n<!-- VIDEO_STRIP_START -->\n"
                        + block + "<!-- VIDEO_STRIP_END -->\n",
                        encoding="utf-8")
        return root

    def test_regeneration_idempotent(self):
        # Fixture-rooted (Issue 285): never touches REPO_ROOT/src.
        root = self._fixture_repo_299()
        first = cs.sync_episode_carousel(str(root), "299")
        self.assertTrue(first.get("success"), first)
        self.assertTrue(first.get("changed"), first)
        text = (root / "src" / "299.md").read_text(encoding="utf-8")
        self.assertIn("299-0-vertical.mp4", text)
        self.assertIn("aspect-ratio: 9/16", text)
        second = cs.sync_episode_carousel(str(root), "299")
        self.assertTrue(second.get("success"), second)
        self.assertFalse(second.get("changed"), second)

    def test_regeneration_never_writes_real_tree(self):
        # Tripwire (Issue 285): the real src/ tree must be byte-identical
        # before and after a full derive+migrate cycle over the fixture.
        import hashlib
        before = {}
        for name in ("252.md", "253.md"):
            p = REPO_ROOT / "src" / name
            if p.exists():
                before[name] = hashlib.sha256(p.read_bytes()).hexdigest()
        root = self._fixture_repo_299()
        cs.sync_episode_carousel(str(root), "299")
        for name, digest in before.items():
            p = REPO_ROOT / "src" / name
            self.assertTrue(p.exists(), name)
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),
                             digest, name)


if __name__ == "__main__":
    unittest.main()
