"""Issue 260 — Episode 252 clips pill player (pilot, 252 only)."""

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

TITLES = [
    "252-0 Artificial Survival Instinct (ASI)",
    "252-1 Myth of the single Prompt.",
    "252-2 Biological vs AI map",
    "252-3 Geometry of latent world",
    "252-4 sycophancy gradient",
    "252-5 Mathematics Of Power-Seeking",
    "252-6 Allow Shut Down",
    "252-7 Runtime Monitor Evasion",
    "252-8 Unprompted Peer Preservation",
    "252-9 Norm Contagion",
    "252-10 AI Darwinian Elolution",
]
SRCS = [f"ddma/docs/episodes/252/clips/252-{n}.mp4" for n in range(11)]

HARNESS_JS = """
const store = { src: "%SRC0%", caption: "%CAP0%", active: [true,false,false,false,false,false,false,false,false,false,false] };
const pills = [];
for (let i = 0; i < 11; i++) {
  pills.push({ _on: i === 0, classList: { add(c) { this._host._on = true; }, remove(c) { this._host._on = false; }, _host: null } });
  pills[i].classList._host = pills[i];
}
const player = { loadCalls: 0, load() { this.loadCalls++; } };
const source = { setAttribute(k, v) { if (k === "src") store.src = v; } };
const caption = { set textContent(v) { store.caption = v; } };
const document = {
  getElementById(id) {
    if (id === "oph-clip-player") return player;
    if (id === "oph-clip-source") return source;
    if (id === "oph-clip-caption") return caption;
    return null;
  },
  querySelectorAll(sel) { return pills; },
};
const window = {};
__SCRIPT__
window.oph_clip_select(%N%);
const out = {
  src: store.src, caption: store.caption, loads: player.loadCalls,
  active: pills.map((p) => p._on),
};
console.log(JSON.stringify(out));
"""


def _read_252(testcase):
    p = REPO_ROOT / "src" / "252.md"
    if not p.exists():
        testcase.skipTest("no src/252.md in this clone")
    text = p.read_text(encoding="utf-8")
    if "oph-pill-bar" not in text:
        testcase.skipTest("pill pilot not in this clone (deepDive-only content)")
    return text


class TestIssue260ClipsPillPlayer(unittest.TestCase):
    def test_carousel_gone_pills_present(self):
        text = _read_252(self)
        for gone in ("video-carousel-container", "vid-toggle", "oph_play_toggle",
                     "youtube.com/embed", "youtu.be", "autoplay"):
            self.assertNotIn(gone, text)
        pills = re.findall(r'<button class="oph-pill[^"]*" data-clip="(\d+)"[^>]*>(.*?)</button>',
                           text)
        self.assertEqual(len(pills), 11)
        self.assertEqual([int(n) for n, _ in pills], list(range(11)))
        self.assertEqual([t for _, t in pills], TITLES)

    def test_single_player_caption_and_data(self):
        text = _read_252(self)
        self.assertEqual(text.count('id="oph-clip-player"'), 1)
        m = re.search(r'<video[^>]*id="oph-clip-player"[^>]*>', text)
        self.assertIsNotNone(m)
        self.assertIn("controls", m.group(0))
        self.assertNotIn("autoplay", m.group(0))
        self.assertEqual(text.count('id="oph-clip-source"'), 1)
        self.assertEqual(text.count('id="oph-clip-caption"'), 1)
        for n, (src, cap) in enumerate(zip(SRCS, TITLES)):
            self.assertIn('{ src: "%s", cap: "%s" }' % (src, cap), text)
        for src in SRCS:
            self.assertTrue((REPO_ROOT / "src" / src).exists(), f"dead video: {src}")
        self.assertIn("oph-pill-active", text)
        self.assertIn("flex-wrap", text)

    def test_only_252_uses_pills(self):
        for md in sorted((REPO_ROOT / "src").glob("[0-9]*.md")):
            if md.name == "252.md":
                continue
            self.assertNotIn("oph-pill-bar", md.read_text(encoding="utf-8"),
                             f"pilot leaked into {md.name}")

    def test_inline_script_parses_with_node(self):
        import json
        text = _read_252(self)
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
                            text, flags=re.DOTALL | re.IGNORECASE)
        inline = [b for b in blocks if b.strip()]
        self.assertTrue(inline)
        for i, js in enumerate(inline):
            cp = subprocess.run(["node", "--check"], input=js, text=True,
                                encoding="utf-8", capture_output=True, timeout=60)
            self.assertEqual(cp.returncode, 0, f"inline script {i}:\n{cp.stderr}")

    def _run_select(self, n):
        import json
        text = _read_252(self)
        m = re.search(r"<script>(.*?)</script>", text, flags=re.DOTALL)
        self.assertIsNotNone(m)
        js = (HARNESS_JS.replace("__SCRIPT__", m.group(1))
                       .replace("%N%", str(n))
                       .replace("%SRC0%", SRCS[0])
                       .replace("%CAP0%", TITLES[0]))
        cp = subprocess.run(["node"], input=js, text=True, encoding="utf-8",
                            capture_output=True, timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return json.loads(cp.stdout.strip().splitlines()[-1])

    def test_click_swaps_source_caption_and_active(self):
        out = self._run_select(3)
        self.assertEqual(out["src"], SRCS[3])
        self.assertEqual(out["caption"], TITLES[3])
        self.assertEqual(out["loads"], 1)
        self.assertEqual(out["active"],
                         [False, False, False, True, False, False,
                          False, False, False, False, False])

    def test_click_last_and_first(self):
        out = self._run_select(10)
        self.assertEqual(out["src"], SRCS[10])
        self.assertTrue(out["active"][10])
        out = self._run_select(0)
        self.assertEqual(out["src"], SRCS[0])
        self.assertTrue(out["active"][0])

    def test_out_of_range_is_noop(self):
        out = self._run_select(11)
        self.assertEqual(out["src"], SRCS[0])
        self.assertEqual(out["loads"], 0)


if __name__ == "__main__":
    unittest.main()
