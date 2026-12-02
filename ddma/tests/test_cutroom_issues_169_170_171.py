"""Tests for Issues 169 + 170 + 171 (Cutroom System Notice trap, Dock Bottom
removal, Manim-available black hole).

- Python grep tests pin the removals and the new wiring in
  ddma/curator.html and ddma/scratch/run_curator.py. The Issue-169 grep
  (unguarded importMusicBtn.addEventListener) fails on the old code.
- Node-harness tests extract setupSettingsModal / setupCustomAlertModal /
  safeSetup from curator.html and run them against stub DOM: the old
  setupSettingsModal throws a TypeError on the removed music DOM, the fixed
  one does not, and safeSetup keeps later setups running after a thrower.
- A subprocess fixture test pins _clip_has_beats_manim provenance
  (storyboard + render = available; either alone = not; corrupt = not).
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
CURATOR_HTML = DDMA_DIR / "curator.html"
RUN_CURATOR = DDMA_DIR / "scratch" / "run_curator.py"
SCRATCH_DIR = DDMA_DIR / "scratch"


def _extract_js(src, marker):
    """Template/comment-aware balanced-brace extraction.

    marker is the start of a `function name(` declaration or a
    `const name = ... =>` binding. Returns the full source text.
    """
    i = src.find(marker)
    if i < 0:
        raise AssertionError("marker not found: %r" % marker)
    j = src.find("{", i)
    if j < 0:
        raise AssertionError("no body for: %r" % marker)
    depth = 0
    k = j
    quote = None
    line_comment = False
    block_comment = False
    while k < len(src):
        ch = src[k]
        nxt = src[k + 1] if k + 1 < len(src) else ""
        if line_comment:
            if ch == "\n":
                line_comment = False
        elif block_comment:
            if ch == "*" and nxt == "/":
                block_comment = False
                k += 1
        elif quote:
            if ch == "\\":
                k += 1
            elif ch == quote:
                quote = None
        else:
            if ch == "/" and nxt == "/":
                line_comment = True
                k += 1
            elif ch == "/" and nxt == "*":
                block_comment = True
                k += 1
            elif ch in ("'", '"', "`"):
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return src[i:k + 1]
        k += 1
    raise AssertionError("unbalanced body for: %r" % marker)


def _node_run(js):
    node = shutil.which("node")
    if not node:
        return None
    p = subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=30)
    return p


class TestIssue169DeadDomGone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = CURATOR_HTML.read_text(encoding="utf-8")

    def test_music_upload_wiring_removed(self):
        # The old local-settings music DOM is gone; any unguarded listener on
        # the removed elements threw at startup and trapped the alert modal.
        self.assertNotIn("importMusicBtn.addEventListener", self.html)
        self.assertNotIn("musicUploadInput.addEventListener", self.html)
        self.assertNotIn("renderSettingsMusicList", self.html)

    def test_alert_setup_runs_first_and_isolated(self):
        self.assertIn("setupCustomAlertModal", self.html)
        first = self.html.find("safeSetup('setupCustomAlertModal', setupCustomAlertModal)")
        self.assertGreaterEqual(first, 0)
        for other in ("setupResizer", "setupSidebarCollapse",
                      "setupTranscriptCollapse", "setupSettingsModal"):
            self.assertGreater(self.html.find("safeSetup('%s'" % other), first,
                               msg="%s must run after the alert setup" % other)

    def test_stale_dock_key_cleared(self):
        self.assertIn("removeItem('ddma_transcript_dock_mode')", self.html)


class TestIssue170DockGone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = CURATOR_HTML.read_text(encoding="utf-8")

    def test_no_dock_toggle(self):
        self.assertNotIn('id="transcriptDockToggleBtn"', self.html)
        self.assertNotIn("setupTranscriptDockMode", self.html)

    def test_no_dock_css_or_state(self):
        self.assertNotIn(".main-container.dock-bottom", self.html)
        self.assertNotIn("add('dock-bottom'", self.html)
        self.assertNotIn("getItem('ddma_transcript_dock_mode'", self.html)
        self.assertNotIn("setItem('ddma_transcript_dock_mode'", self.html)


class TestIssue171BlackHoleClosed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = CURATOR_HTML.read_text(encoding="utf-8")
        cls.server = RUN_CURATOR.read_text(encoding="utf-8")

    def test_no_library_render_invocation(self):
        self.assertNotIn("runLocalInfographic", self.html)
        self.assertNotIn("/render-local-infographic", self.html)

    def test_endpoint_refuses(self):
        self.assertIn("Gone: Cutroom library Manim render removed", self.server)
        self.assertNotIn("stitch_precompiled_archetypes_for_clip", self.server)

    def test_beats_provenance_wired(self):
        for token in ("has_beats_manim", "beats_manim_file"):
            self.assertIn(token, self.html, msg=token)
            self.assertIn(token, self.server, msg=token)
        self.assertIn("previewBeatsManim", self.html)
        self.assertIn("Manim is created in Beats Studio", self.html)


class TestInitFaultIsolationNode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = CURATOR_HTML.read_text(encoding="utf-8")

    def _preamble(self):
        return (
            "const __calls = [];\n"
            "const console = { error: (...a) => __calls.push('error:' + a.join(' ')), log: () => {} };\n"
            "const localStorage = { _s: {}, getItem(k){return (k in this._s)?this._s[k]:null;},\n"
            "  setItem(k,v){this._s[k]=String(v);}, removeItem(k){delete this._s[k];} };\n"
            "const window = {};\n"
            "function __el(){ return { handlers: {}, cls: {},\n"
            "  addEventListener(t,f){ (this.handlers[t]=this.handlers[t]||[]).push(f); },\n"
            "  classList: { _s: {}, add(c){this._s[c]=1;}, remove(c){delete this._s[c];},\n"
            "    contains(c){ return !!this._s[c]; } } }; }\n"
            "const __els = {};\n"
            "const document = { getElementById: (id) => (__els[id] || null),\n"
            "  addEventListener: (t,f) => __calls.push('doc:' + t),\n"
            "  querySelector: () => null, body: { style: {} } };\n"
        )

    def test_safe_setup_isolates_thrower(self):
        fn = _extract_js(self.html, "const safeSetup = ")
        js = (self._preamble() + fn + "\n"
              "const order = [];\n"
              "safeSetup('boom', () => { throw new Error('x'); });\n"
              "safeSetup('ok', () => { order.push(1); });\n"
              "if (order.length !== 1) throw new Error('later setup did not run');\n"
              "if (!__calls.some((c) => c.indexOf('boom') >= 0)) throw new Error('failure not logged');\n"
              "console.log = (...a) => {};\n")
        p = _node_run(js + "process.stdout.write('NODE-OK');")
        if p is None:
            self.skipTest("node not available")
        self.assertEqual(p.returncode, 0, msg=p.stderr[-2000:])
        self.assertIn("NODE-OK", p.stdout)

    def test_settings_setup_survives_missing_music_dom(self):
        # Old code threw TypeError on importMusicBtn.addEventListener (the
        # removed-DOM startup blocker); fixed code never touches that DOM.
        fn = _extract_js(self.html, "function setupSettingsModal")
        js = (self._preamble()
              + "const settingsBtn = null;\n"
              + "const importMusicBtn = null;\n"
              + "const musicUploadInput = null;\n"
              + "const settingsMusicList = null;\n"
              + "function openSettingsModal(){}\n"
              + fn + "\nsetupSettingsModal();\n"
              + "process.stdout.write('NODE-OK');")
        p = _node_run(js)
        if p is None:
            self.skipTest("node not available")
        self.assertEqual(p.returncode, 0, msg=p.stderr[-2000:])
        self.assertIn("NODE-OK", p.stdout)

    def test_alert_modal_wiring(self):
        fn = _extract_js(self.html, "function setupCustomAlertModal")
        js = (self._preamble()
              + "globalThis.__closed = 0;\n"
              + "function closeCustomAlert(){ globalThis.__closed++; }\n"
              + "function copyAlertMessageToClipboard(){}\n"
              + "const overlay = __el(); overlay.classList.add('active');\n"
              + "__els['customAlertModalOverlay'] = overlay;\n"
              + "__els['closeCustomAlertBtn'] = __el();\n"
              + "__els['okCustomAlertBtn'] = __el();\n"
              + "__els['copyCustomAlertBtn'] = __el();\n"
              + fn + "\nsetupCustomAlertModal();\n"
              + "if (__els['closeCustomAlertBtn'].handlers.click.length < 1) throw new Error('X not wired');\n"
              + "if (__els['okCustomAlertBtn'].handlers.click.length < 1) throw new Error('OK not wired');\n"
              + "if (__els['copyCustomAlertBtn'].handlers.click.length < 1) throw new Error('copy not wired');\n"
              + "overlay.handlers.click[0]({ target: overlay });\n"
              + "if (!__calls.some((c) => c === 'doc:keydown')) throw new Error('Escape/Enter not wired');\n"
              + "if (globalThis.__closed < 1) throw new Error('backdrop click did not close');\n"
              + "process.stdout.write('NODE-OK');")
        p = _node_run(js)
        if p is None:
            self.skipTest("node not available")
        self.assertEqual(p.returncode, 0, msg=p.stderr[-2000:])
        self.assertIn("NODE-OK", p.stdout)


DRIVER_171 = """
import sys, os, json
sys.path.insert(0, r'@SCRATCH@')
import run_curator as R
from pathlib import Path
R.DDMA_DIR = Path(r'@DDMA@')
os.chdir(r'@CWD@')
Path('projects/episode_250/storyboards').mkdir(parents=True, exist_ok=True)
Path('clips').mkdir(parents=True, exist_ok=True)
sb_ok = {'clip_num': 5, 'clip_title': 'c5', 'scenes': [{'kind': 'anchor'}], 'stages': []}
Path('projects/episode_250/storyboards/clip_5_storyboard.json').write_text(json.dumps(sb_ok), encoding='utf-8')
Path('clips/250-5-manim.mp4').write_bytes(b'\\x00' * 64)
sb_empty = {'clip_num': 8, 'clip_title': 'c8', 'scenes': [], 'stages': []}
Path('projects/episode_250/storyboards/clip_8_storyboard.json').write_text(json.dumps(sb_empty), encoding='utf-8')
Path('clips/250-6-infographic.mp4').write_bytes(b'\\x00' * 64)
Path('projects/episode_250/storyboards/clip_9_storyboard.json').write_text('{corrupt', encoding='utf-8')
Path('clips/250-9-manim.mp4').write_bytes(b'\\x00' * 64)
out = {
  'c5': R._clip_has_beats_manim('episode_250', '250', 5),
  'c6': R._clip_has_beats_manim('episode_250', '250', 6),
  'c7': R._clip_has_beats_manim('episode_250', '250', 7),
  'c8': R._clip_has_beats_manim('episode_250', '250', 8),
  'c9': R._clip_has_beats_manim('episode_250', '250', 9),
}
print(json.dumps(out))
"""


class TestBeatsManimProvenance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name) / "ddma"
        root.mkdir(parents=True, exist_ok=True)
        code = (DRIVER_171.replace("@SCRATCH@", str(SCRATCH_DIR))
                .replace("@DDMA@", str(root))
                .replace("@CWD@", str(root)))
        env = dict(os.environ)
        env.pop("_DD_HUB_STALE_WARNED_FOR", None)
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, cwd=str(root), env=env, timeout=180)
        if p.returncode != 0:
            raise AssertionError("driver failed: " + p.stderr[-3000:])
        lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
        if not lines:
            raise AssertionError("driver printed nothing: " + p.stderr[-3000:])
        cls.out = json.loads(lines[-1])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_storyboard_plus_render_is_available(self):
        self.assertEqual(self.out["c5"], "250-5-manim.mp4")

    def test_render_without_storyboard_is_not(self):
        self.assertEqual(self.out["c6"], "")

    def test_storyboard_without_render_is_not(self):
        self.assertEqual(self.out["c7"], "")

    def test_empty_and_corrupt_storyboards_are_not(self):
        self.assertEqual(self.out["c8"], "")
        self.assertEqual(self.out["c9"], "")


if __name__ == "__main__":
    unittest.main()
