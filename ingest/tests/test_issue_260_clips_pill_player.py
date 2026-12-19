"""Issue 260 — Episode 252 left-list clips player (pilot, 252 only).

Layout per defect-specs/mocks/issue-260-left-list-player.html: narrow left
clip list beside a square player stage, caption below, socials preserved.
"""

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import clips_player as cp  # noqa: E402

TITLES = [t for _, t, _ in cp.EP252_CLIPS]
SRCS = [s for _, _, s in cp.EP252_CLIPS]


def _read_252(testcase):
    p = REPO_ROOT / "src" / "252.md"
    if not p.exists():
        testcase.skipTest("no src/252.md in this clone")
    text = p.read_text(encoding="utf-8")
    if "oph-cliplist" not in text:
        testcase.skipTest("left-list pilot not in this clone (deepDive-only content)")
    return text


class TestIssue260LeftListPlayer(unittest.TestCase):
    def test_carousel_and_pills_gone_list_present(self):
        text = _read_252(self)
        for gone in ("video-carousel-container", "vid-toggle", "oph_play_toggle",
                     "oph-pill-bar", "youtube.com/embed", "youtu.be", "autoplay"):
            self.assertNotIn(gone, text)
        self.assertIn("oph-cliplist", text)
        btns = re.findall(r'<button class="oph-clipbtn[^"]*" data-clip="(\d+)"[^>]*>(.*?)</button>',
                          text)
        self.assertEqual(len(btns), 11)
        self.assertEqual([int(n) for n, _ in btns], list(range(11)))
        self.assertEqual([t for _, t in btns], TITLES)

    def test_layout_matches_mock(self):
        text = _read_252(self)
        self.assertIn("oph-cliplist-wrap", text)
        self.assertIn("width: 260px", text)
        self.assertIn("width: 520px", text)
        self.assertIn("background: #222", text)
        self.assertIn("@media", text)
        self.assertIn("flex-direction: column", text)

    def test_single_square_player_caption_socials(self):
        text = _read_252(self)
        self.assertEqual(text.count('id="oph-clip-player"'), 1)
        m = re.search(r'<video[^>]*id="oph-clip-player"[^>]*>', text)
        self.assertIsNotNone(m)
        self.assertIn("controls", m.group(0))
        self.assertNotIn("autoplay", m.group(0))
        self.assertIn("aspect-ratio: 1/1", m.group(0))
        self.assertIn("252-0 Artificial Survival Instinct</div>", text)
        for src in SRCS:
            self.assertTrue((REPO_ROOT / "src" / src).exists(), f"dead video: {src}")
        self.assertIn("TikTok", text)
        self.assertIn("Instagram", text)

    def test_block_equals_generator_output(self):
        text = _read_252(self)
        expected = ("<!-- VIDEO_STRIP_START -->\n"
                    + cp.render_player_block(252, cp.EP252_CLIPS,
                                              trailer=cp.EP252_TRAILER)
                    + "<!-- VIDEO_STRIP_END -->")
        self.assertIn(expected, text)

    def test_trailer_socials_preserved_after_strip(self):
        text = _read_252(self)
        self.assertIn(cp.EP252_TRAILER, text)
        strip = text.split("<!-- VIDEO_STRIP_START -->", 1)[1].split(
            "<!-- VIDEO_STRIP_END -->", 1)[0]
        self.assertIn("▶ TikTok ◀", strip)
        self.assertLess(strip.index("</script>"), strip.index("▶ TikTok ◀"))

    def test_only_252_uses_list_player(self):
        for md in sorted((REPO_ROOT / "src").glob("[0-9]*.md")):
            if md.name == "252.md":
                continue
            self.assertNotIn("oph-cliplist", md.read_text(encoding="utf-8"),
                             f"pilot leaked into {md.name}")

    def test_inline_script_parses_with_node(self):
        text = _read_252(self)
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
                            text, flags=re.DOTALL | re.IGNORECASE)
        inline = [b for b in blocks if b.strip()]
        self.assertTrue(inline)
        for i, js in enumerate(inline):
            r = subprocess.run(["node", "--check"], input=js, text=True,
                               encoding="utf-8", capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 0, f"inline script {i}:\n{r.stderr}")

    def _run_select(self, n):
        import json
        text = _read_252(self)
        m = re.search(r"<script>(.*?)</script>", text, flags=re.DOTALL)
        self.assertIsNotNone(m)
        harness = (
            "const store = { src: %s, caption: %s, active: null };\n"
            "const btns = [];\n"
            "for (let i = 0; i < 11; i++) {\n"
            "  btns.push({ _on: i === 0, classList: null });\n"
            "  btns[i].classList = { _h: btns[i],\n"
            "    add(c) { this._h._on = true; }, remove(c) { this._h._on = false; } };\n"
            "}\n"
            "const player = { loads: 0, load() { this.loads++; } };\n"
            "const source = { setAttribute(k, v) { if (k === 'src') store.src = v; } };\n"
            "const caption = { set textContent(v) { store.caption = v; } };\n"
            "const document = { getElementById(id) {\n"
            "    if (id === 'oph-clip-player') return player;\n"
            "    if (id === 'oph-clip-source') return source;\n"
            "    if (id === 'oph-clip-caption') return caption;\n"
            "    return null; },\n"
            "  querySelectorAll(sel) { return btns; } };\n"
            "const window = {};\n" % (json.dumps(SRCS[0]), json.dumps(TITLES[0])))
        js = harness + m.group(1) + "\nwindow.oph_clip_select(%d);\n" % n
        js += ("console.log(JSON.stringify({ src: store.src, caption: store.caption,"
               " loads: player.loads, active: btns.map((b) => b._on) }));\n")
        cp_ = subprocess.run(["node"], input=js, text=True, encoding="utf-8",
                             capture_output=True, timeout=60)
        self.assertEqual(cp_.returncode, 0, cp_.stderr)
        return json.loads(cp_.stdout.strip().splitlines()[-1])

    def test_click_swaps_source_caption_and_active(self):
        out = self._run_select(10)
        self.assertEqual(out["src"], SRCS[10])
        self.assertEqual(out["caption"], TITLES[10])
        self.assertEqual(out["loads"], 1)
        self.assertEqual(out["active"], [False] * 10 + [True])

    def test_click_first_and_middle(self):
        out = self._run_select(4)
        self.assertEqual(out["src"], SRCS[4])
        self.assertTrue(out["active"][4])
        out = self._run_select(0)
        self.assertEqual(out["src"], SRCS[0])
        self.assertTrue(out["active"][0])

    def test_out_of_range_is_noop(self):
        out = self._run_select(11)
        self.assertEqual(out["src"], SRCS[0])
        self.assertEqual(out["loads"], 0)


if __name__ == "__main__":
    unittest.main()
