"""Issues 260/262 — left-list clips player (252 pilot, 253 rollout).

Layout per defect-specs/mocks/issue-260-left-list-player.html: narrow left
clip list beside a square player stage, caption below, socials preserved.
Generator: ingest/clips_player.py (252 data EP252_CLIPS, 253 data EP253_CLIPS).
"""

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import clips_player as cp  # noqa: E402

# Issue 263: the hardcoded registries were retired from clips_player.py and
# demoted to golden test fixtures here. The generator must reproduce these
# exact lists from data (GitHub-tracked MP4s + plan titles + corrections).
GOLDEN_252 = [
    (0, "252-0 Artificial Survival Instinct", "ddma/docs/episodes/252/clips/252-0.mp4"),
    (1, "252-1 Myth of the single Prompt.", "ddma/docs/episodes/252/clips/252-1.mp4"),
    (2, "252-2 Biological vs AI map", "ddma/docs/episodes/252/clips/252-2.mp4"),
    (3, "252-3 Geometry of latent world", "ddma/docs/episodes/252/clips/252-3.mp4"),
    (4, "252-4 sycophancy gradient", "ddma/docs/episodes/252/clips/252-4.mp4"),
    (5, "252-5 Mathematics Of Power-Seeking", "ddma/docs/episodes/252/clips/252-5.mp4"),
    (6, "252-6 Allow Shut Down", "ddma/docs/episodes/252/clips/252-6.mp4"),
    (7, "252-7 Runtime Monitor Evasion", "ddma/docs/episodes/252/clips/252-7.mp4"),
    (8, "252-8 Unprompted Peer Preservation", "ddma/docs/episodes/252/clips/252-8.mp4"),
    (9, "252-9 Norm Contagion", "ddma/docs/episodes/252/clips/252-9.mp4"),
    (10, "252-10 AI Darwinian Evolution", "ddma/docs/episodes/252/clips/252-10.mp4"),
    # Issue 264: 252-11 published via Cutroom and integrated into the player
    # by the Issue-263 player-aware sync (was a bootstrapped old card, repaired).
    (11, "252-11 Executable Survival Stakes", "ddma/docs/episodes/252/clips/252-11.mp4"),
    # 252-12 published via Cutroom (same player-aware path, verified live).
    (12, "252-12 Lose Control", "ddma/docs/episodes/252/clips/252-12.mp4"),
    # 252-13 / 252-14 published via Cutroom (same player-aware path).
    (13, "252-13 Reality check !", "ddma/docs/episodes/252/clips/252-13.mp4"),
    (14, "252-14 Instruction Ambiguity", "ddma/docs/episodes/252/clips/252-14.mp4"),
]

# Issue 265: 253-1 published via Cutroom; 253-6 rode a repo commit and the
# Issue-263 backfill synced it to the page (Option A: tracked = website).
# Issue 283/284: clips 0-3 carry published verticals (vertical-first pickup)
# and clip 0 joined the website set via the player manifest.
GOLDEN_253 = [
    (0, "253-0 What exactly is LOGIC", "ddma/docs/episodes/253/clips/253-0-vertical.mp4"),
    (1, "253-1 Reimagining Logic", "ddma/docs/episodes/253/clips/253-1-vertical.mp4"),
    (2, "253-2 Octonions and Alternativity", "ddma/docs/episodes/253/clips/253-2-vertical.mp4"),
    (3, "253-3 4D Bracket", "ddma/docs/episodes/253/clips/253-3-vertical.mp4"),
    (4, "253-4 Catalog Of Realities", "ddma/docs/episodes/253/clips/253-4-vertical.mp4"),
    (5, "253-5 2D Possibility Space", "ddma/docs/episodes/253/clips/253-5-vertical.mp4"),
    (6, "253-6 Decisional Collapse", "ddma/docs/episodes/253/clips/253-6-vertical.mp4"),
    (7, "253-7 Feedback Loop", "ddma/docs/episodes/253/clips/253-7-vertical.mp4"),
]
# Issue 284: per-clip stage formats for the 253 player (vertical 9:16,
# horizontal 16:9 fallback). Threaded into render_player_block.
# Issue 287: clips 4-6 published vertical after 286 — all vertical now.
# Issue 288: clip 7 repaired into the manifest + page.
FORMATS_253 = {0: "vertical", 1: "vertical", 2: "vertical", 3: "vertical",
               4: "vertical", 5: "vertical", 6: "vertical", 7: "vertical"}
TITLES = [t for _, t, _ in GOLDEN_252]
SRCS = [s for _, _, s in GOLDEN_252]
TITLES_253 = [t for _, t, _ in GOLDEN_253]
SRCS_253 = [s for _, _, s in GOLDEN_253]
GOLDEN_BY_EP = {252: GOLDEN_252, 253: GOLDEN_253}


def _read_ep(testcase, num):
    p = REPO_ROOT / "src" / f"{num}.md"
    if not p.exists():
        testcase.skipTest(f"no src/{num}.md in this clone")
    text = p.read_text(encoding="utf-8")
    if "oph-cliplist" not in text:
        testcase.skipTest("left-list pilot not in this clone (deepDive-only content)")
    return text


def _read_252(testcase):
    return _read_ep(testcase, 252)


def _run_select_ep(testcase, n, ep_num):
    import json
    clips = GOLDEN_BY_EP[ep_num]
    srcs = [s for _, _, s in clips]
    caps = [t for _, t, _ in clips]
    text = _read_ep(testcase, ep_num)
    m = re.search(r"<script>(.*?)</script>", text, flags=re.DOTALL)
    testcase.assertIsNotNone(m)
    harness = (
        "const store = { src: %s, caption: %s, active: null };\n"
        "const btns = [];\n"
        "for (let i = 0; i < %d; i++) {\n"
        "  btns.push({ _on: i === 0, classList: null });\n"
        "  btns[i].classList = { _h: btns[i],\n"
        "    add(c) { this._h._on = true; }, remove(c) { this._h._on = false; } };\n"
        "}\n"
        "const player = { loads: 0, style: {}, load() { this.loads++; } };\n"
        "const source = { setAttribute(k, v) { if (k === 'src') store.src = v; } };\n"
        "const caption = { set textContent(v) { store.caption = v; } };\n"
        "const document = { getElementById(id) {\n"
        "    if (id === 'oph-clip-player') return player;\n"
        "    if (id === 'oph-clip-source') return source;\n"
        "    if (id === 'oph-clip-caption') return caption;\n"
        "    return null; },\n"
        "  querySelectorAll(sel) { return btns; } };\n"
        "const window = {};\n" % (json.dumps(srcs[0]), json.dumps(caps[0]), len(clips)))
    js = harness + m.group(1) + "\nwindow.oph_clip_select(%d);\n" % n
    js += ("console.log(JSON.stringify({ src: store.src, caption: store.caption,"
           " loads: player.loads, active: btns.map((b) => b._on) }));\n")
    proc = subprocess.run(["node"], input=js, text=True, encoding="utf-8",
                          capture_output=True, timeout=60)
    testcase.assertEqual(proc.returncode, 0, proc.stderr)
    return json.loads(proc.stdout.strip().splitlines()[-1])


class TestIssue260LeftListPlayer(unittest.TestCase):
    def test_carousel_and_pills_gone_list_present(self):
        text = _read_252(self)
        for gone in ("video-carousel-container", "vid-toggle", "oph_play_toggle",
                     "oph-pill-bar", "youtube.com/embed", "youtu.be", "autoplay"):
            self.assertNotIn(gone, text)
        self.assertIn("oph-cliplist", text)
        btns = re.findall(r'<button class="oph-clipbtn[^"]*" data-clip="(\d+)"[^>]*>(.*?)</button>',
                          text)
        self.assertEqual(len(btns), 15)
        self.assertEqual([int(n) for n, _ in btns], list(range(15)))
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
                    + cp.render_player_block(252, GOLDEN_252,
                                              trailer=cp.EP252_TRAILER)
                    + "<!-- VIDEO_STRIP_END -->")
        self.assertIn(expected, text)

    def test_trailer_socials_preserved_after_strip(self):
        # Issue 267: the socials bar lives inside the stage under the
        # caption (OPH_SOCIALS markers), so it precedes the script.
        text = _read_252(self)
        self.assertIn(cp.EP252_TRAILER, text)
        strip = text.split("<!-- VIDEO_STRIP_START -->", 1)[1].split(
            "<!-- VIDEO_STRIP_END -->", 1)[0]
        self.assertIn("▶ TikTok ◀", strip)
        self.assertIn("<!-- OPH_SOCIALS_START -->", strip)
        self.assertIn("<!-- OPH_SOCIALS_END -->", strip)
        self.assertLess(strip.index("▶ TikTok ◀"), strip.index("</script>"))
        stage = strip.split('<div class="oph-clipstage">', 1)[1]
        self.assertIn("▶ TikTok ◀", stage.split("</script>", 1)[0])

    def test_only_252_and_253_use_list_player(self):
        # Issue 262 extends the pilot to 253; nothing else may carry the block.
        for md in sorted((REPO_ROOT / "src").glob("[0-9]*.md")):
            if md.name in ("252.md", "253.md"):
                continue
            self.assertNotIn("oph-cliplist", md.read_text(encoding="utf-8"),
                             f"player leaked into {md.name}")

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

    def _run_select(self, n, ep_num=252):
        return _run_select_ep(self, n, ep_num)

    def test_click_swaps_source_caption_and_active(self):
        out = self._run_select(10)
        self.assertEqual(out["src"], SRCS[10])
        self.assertEqual(out["caption"], TITLES[10])
        self.assertEqual(out["loads"], 1)
        # 15 clips since 252-13/252-14 joined the player (Cutroom publish):
        # index 10 is clip 10, with clips 11-14 after it.
        self.assertEqual(out["active"], [False] * 10 + [True] + [False] * 4)

    def test_click_first_and_middle(self):
        out = self._run_select(4)
        self.assertEqual(out["src"], SRCS[4])
        self.assertTrue(out["active"][4])
        out = self._run_select(0)
        self.assertEqual(out["src"], SRCS[0])
        self.assertTrue(out["active"][0])

    def test_out_of_range_is_noop(self):
        out = self._run_select(15)
        self.assertEqual(out["src"], SRCS[0])
        self.assertEqual(out["loads"], 0)


class TestIssue262ClipsPlayer253(unittest.TestCase):
    def test_carousel_gone_player_present(self):
        text = _read_ep(self, 253)
        for gone in ("video-carousel-container", "vid-toggle", "oph_play_toggle",
                     "oph-pill-bar", "youtube.com/embed", "youtu.be", "autoplay"):
            self.assertNotIn(gone, text)
        btns = re.findall(r'<button class="oph-clipbtn[^"]*" data-clip="(\d+)" '
                          r'onclick="window\.oph_clip_select\((\d+)\)"[^>]*>(.*?)</button>',
                          text)
        # Issue 288: clip 7 repaired into the page.
        self.assertEqual(len(btns), 8)
        self.assertEqual([int(n) for n, _, _ in btns], [0, 1, 2, 3, 4, 5, 6, 7])
        # onclick carries the array index, data-clip the episode clip number.
        self.assertEqual([int(i) for _, i, _ in btns], [0, 1, 2, 3, 4, 5, 6, 7])
        self.assertEqual([t for _, _, t in btns], TITLES_253)
        m = re.search(r'<video[^>]*id="oph-clip-player"[^>]*>', text)
        self.assertIsNotNone(m)
        self.assertIn("controls", m.group(0))
        self.assertNotIn("autoplay", m.group(0))
        # Issue 284: first clip is vertical, so the stage opens 9:16.
        self.assertIn("aspect-ratio: 9/16", m.group(0))
        self.assertIn("253-0 What exactly is LOGIC</div>", text)
        self.assertIn("TikTok", text)

    def test_all_253_mp4s_exist(self):
        _read_ep(self, 253)  # skip when content absent from this clone
        for src in SRCS_253:
            self.assertTrue((REPO_ROOT / "src" / src).exists(), f"dead video: {src}")

    def test_block_equals_generator_output(self):
        text = _read_ep(self, 253)
        expected = ("<!-- VIDEO_STRIP_START -->\n"
                    + cp.render_player_block(253, GOLDEN_253,
                                              trailer=cp.EP253_TRAILER,
                                              formats=FORMATS_253)
                    + "<!-- VIDEO_STRIP_END -->")
        self.assertIn(expected, text)

    def test_inline_script_parses_with_node(self):
        text = _read_ep(self, 253)
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
                            text, flags=re.DOTALL | re.IGNORECASE)
        inline = [b for b in blocks if b.strip()]
        self.assertTrue(inline)
        for i, js in enumerate(inline):
            r = subprocess.run(["node", "--check"], input=js, text=True,
                               encoding="utf-8", capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 0, f"inline script {i}:\n{r.stderr}")

    def test_click_maps_index_to_clip(self):
        out = _run_select_ep(self, 3, 253)
        self.assertEqual(out["src"], SRCS_253[3])
        self.assertEqual(out["caption"], TITLES_253[3])
        self.assertEqual(out["loads"], 1)
        # Issue 288: 8 clips now (0-7): index 3 is clip 3.
        self.assertEqual(out["active"], [False, False, False, True, False, False, False, False])
        out = _run_select_ep(self, 0, 253)
        self.assertEqual(out["src"], SRCS_253[0])
        self.assertTrue(out["active"][0])


if __name__ == "__main__":
    unittest.main()
