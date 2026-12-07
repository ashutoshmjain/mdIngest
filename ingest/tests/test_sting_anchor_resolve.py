"""Issue 192: sting text-anchor resolution (pure-function node tests).

Extracts the STING_ANCHOR_PURE block from ingest/cockpit.html and runs it
in node. Also guards the structural contract: no browser prompt() in the
sting-add path, popover ids present, no auto-transcribe call added.
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INGEST_DIR = Path(__file__).resolve().parent.parent
HTML = INGEST_DIR / "cockpit.html"


def _pure_block():
    text = HTML.read_text(encoding="utf-8")
    m = re.search(r"/\* STING_ANCHOR_PURE:BEGIN \*/(.*?)/\* STING_ANCHOR_PURE:END \*/",
                  text, re.S)
    assert m, "pure anchor block missing from cockpit.html"
    return m.group(1)


def _node(script):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                     encoding="utf-8") as f:
        f.write(_pure_block() + "\n" + script)
        name = f.name
    r = subprocess.run(["node", name], capture_output=True, text=True)
    import os
    os.unlink(name)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


class StingAnchorPure(unittest.TestCase):
    def test_snaps_to_preceding_pause(self):
        out = _node("""
const words = [{word:'a',start:10.0,end:11.0},{word:'Clip',start:12.5,end:13.0}];
console.log(JSON.stringify(stingAnchorFromWord(words, 1)));""")
        self.assertEqual(out["word"], "Clip")
        self.assertTrue(out["snapped_to_pause"])
        self.assertAlmostEqual(out["resolved_seconds"], 11.0)
        self.assertAlmostEqual(out["offset"], -1.5)

    def test_no_snap_on_tight_gap(self):
        out = _node("""
const words = [{word:'a',start:10.0,end:11.0},{word:'b',start:11.1,end:11.6}];
console.log(JSON.stringify(stingAnchorFromWord(words, 1)));""")
        self.assertFalse(out["snapped_to_pause"])
        self.assertAlmostEqual(out["resolved_seconds"], 11.1)

    def test_first_word_never_snaps(self):
        out = _node("""
const words = [{word:'Hey',start:5.0,end:5.4}];
console.log(JSON.stringify(stingAnchorFromWord(words, 0)));""")
        self.assertFalse(out["snapped_to_pause"])
        self.assertAlmostEqual(out["resolved_seconds"], 5.0)

    def test_estimate_by_proportion(self):
        out = _node(
            "console.log(JSON.stringify(stingAnchorEstimate(0.25, 200.0)));")
        self.assertTrue(out["estimated"])
        self.assertAlmostEqual(out["resolved_seconds"], 50.0)
        out = _node("console.log(JSON.stringify(stingAnchorEstimate(0.5, 0)));")
        self.assertIsNone(out)

    def test_reresolve_tracks_edited_transcript(self):
        out = _node("""
const anchor = {word:'Clip', word_index:4, word_start:100.0,
  resolved_seconds:100.0, offset:0, estimated:false};
const words = [{word:'x',start:0,end:1},{word:'y',start:1,end:2},
  {word:'z',start:2,end:3},{word:'w',start:3,end:4},
  {word:'Clip',start:102.0,end:102.6},{word:'q',start:103,end:104}];
console.log(JSON.stringify(reresolveStingAnchor(anchor, words)));""")
        self.assertTrue(out["found"])
        self.assertAlmostEqual(out["resolved_seconds"], 102.0)

    def test_reresolve_keeps_nudge_offset(self):
        out = _node("""
const anchor = {word:'Clip', word_index:1, word_start:10.0,
  resolved_seconds:9.5, offset:-0.5, estimated:false};
const words = [{word:'a',start:20.0,end:21.0},{word:'Clip',start:22.0,end:22.6}];
console.log(JSON.stringify(reresolveStingAnchor(anchor, words)));""")
        self.assertTrue(out["found"])
        self.assertAlmostEqual(out["resolved_seconds"], 21.5)

    def test_reresolve_missing_word_keeps_time(self):
        out = _node("""
const anchor = {word:'Gone', word_index:1, word_start:10.0,
  resolved_seconds:10.0, offset:0, estimated:false};
const words = [{word:'a',start:10.0,end:11.0}];
console.log(JSON.stringify(reresolveStingAnchor(anchor, words)));""")
        self.assertFalse(out["found"])
        self.assertAlmostEqual(out["resolved_seconds"], 10.0)


class StingPopoverStructure(unittest.TestCase):
    def test_no_browser_prompt_in_sting_path(self):
        text = HTML.read_text(encoding="utf-8")
        i = text.find("function openStingPopover()")
        self.assertGreaterEqual(i, 0)
        # The sting flow (popover open through add) must not call prompt().
        j = text.find("function maybeReresolveStings()")
        block = text[i:j]
        self.assertNotIn("prompt(", block)
        # The old prompt-based adder is gone entirely.
        self.assertNotIn("function promptAddCustomSting()", text)

    def test_popover_controls_present(self):
        text = HTML.read_text(encoding="utf-8")
        for token in ("id=\"btn-add-sting\"", "sting-popover",
                      "sting-pop-strip", "sting-pop-marker",
                      "sting-pop-play", "sting-pop-add", "sting-pop-cancel",
                      "data-nudge", "preview_flow",
                      "&pre=3.5&post=8", "maybeReresolveStings()"):
            self.assertIn(token, text, token)

    def test_no_auto_transcribe_added(self):
        text = HTML.read_text(encoding="utf-8")
        i = text.find("function openStingPopover()")
        j = text.find("function maybeReresolveStings()")
        block = text[i:j]
        # Functional transcription triggers only (the deliberate Whisper
        # button lives far outside the sting flow).
        for token in ("triggerWhisperTranscribe", "/api/audio/transcribe"):
            self.assertNotIn(token, block, token)


if __name__ == "__main__":
    unittest.main()
