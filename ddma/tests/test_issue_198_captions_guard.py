"""Issue 198: node tests for zero-authority guard + preview save mapping.

Zero saved captions no longer round-trips (Issue 196 allowed it): without a
generated preview, Save is refused. With a preview, timestamps and line
count stay locked to the preview; only text is editable.
"""
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

CURATOR = Path(__file__).resolve().parent.parent / "curator.html"


def guard_src():
    text = CURATOR.read_text(encoding="utf-8")
    m = re.search(r"/\* CAPTION_GUARD:BEGIN \*/(.*?)/\* CAPTION_GUARD:END \*/",
                  text, re.S)
    assert m, "guard block missing from curator.html"
    return m.group(1)


def _node(script):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                     encoding="utf-8") as f:
        f.write(guard_src() + "\n" + script)
        name = f.name
    r = subprocess.run(["node", name], capture_output=True, text=True)
    import os
    os.unlink(name)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _text(n, start=1.7, step=2.0):
    return "\n".join(
        "0:00:%05.2f -> 0:00:%05.2f | chunk %d" % (start + i * step,
                                                   start + (i + 1) * step, i)
        for i in range(n))


PREVIEW_AUTH = {"count": 0, "lastEnd": 9.5, "clipEnd": 0.0,
                "preview": True, "previewCount": 4}
NO_PREVIEW_AUTH = {"count": 0, "lastEnd": 0.0, "clipEnd": 0.0,
                   "preview": False, "previewCount": 0}


class ZeroAuthorityGuard(unittest.TestCase):
    def test_zero_without_preview_refused(self):
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(_text(1)), json.dumps(NO_PREVIEW_AUTH)))
        self.assertFalse(out["ok"], out)
        self.assertIn("no saved captions yet", out["reason"])

    def test_zero_blank_refused(self):
        out = _node(
            'console.log(JSON.stringify(checkCaptionSaveGuard("", %s)));'
            % json.dumps(NO_PREVIEW_AUTH))
        self.assertFalse(out["ok"], out)

    def test_preview_full_view_ok(self):
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(_text(4)), json.dumps(PREVIEW_AUTH)))
        self.assertTrue(out["ok"], out)

    def test_preview_empty_refused(self):
        out = _node(
            'console.log(JSON.stringify(checkCaptionSaveGuard("", %s)));'
            % json.dumps(PREVIEW_AUTH))
        self.assertFalse(out["ok"], out)
        self.assertIn("nothing to save", out["reason"])

    def test_preview_extra_line_refused(self):
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(_text(5)), json.dumps(PREVIEW_AUTH)))
        self.assertFalse(out["ok"], out)
        self.assertIn("text edits only", out["reason"])

    def test_preview_bad_line_refused(self):
        bad = _text(2) + "\nthis line has no pipe or times"
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(bad), json.dumps(PREVIEW_AUTH)))
        self.assertFalse(out["ok"], out)
        self.assertIn("not understood", out["reason"])


class MapPreviewSave(unittest.TestCase):
    PRE = [{"start": 1.5, "end": 3.5, "text": "old a"},
           {"start": 3.5, "end": 5.5, "text": "old b"}]

    def test_times_locked_text_kept(self):
        raw = ("0:00:01.50 -> 0:00:03.50 | new words here\n"
               "0:00:03.50 -> 0:00:05.50 | second line")
        out = _node(
            "console.log(JSON.stringify(mapPreviewSave(%s, %s)));"
            % (json.dumps(self.PRE), json.dumps(raw)))
        self.assertTrue(out["ok"], out)
        self.assertEqual(
            [(c["start"], c["end"]) for c in out["chunks"]],
            [(1.5, 3.5), (3.5, 5.5)])
        self.assertEqual(out["chunks"][0]["text"], "new words here")
        self.assertEqual(out["chunks"][1]["text"], "second line")

    def test_fewer_lines_ok(self):
        raw = "0:00:01.50 -> 0:00:03.50 | only line"
        out = _node(
            "console.log(JSON.stringify(mapPreviewSave(%s, %s)));"
            % (json.dumps(self.PRE), json.dumps(raw)))
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["chunks"]), 1)

    def test_extra_lines_refused(self):
        raw = _text(3)
        out = _node(
            "console.log(JSON.stringify(mapPreviewSave(%s, %s)));"
            % (json.dumps(self.PRE), json.dumps(raw)))
        self.assertFalse(out["ok"], out)

    def test_empty_refused(self):
        out = _node(
            'console.log(JSON.stringify(mapPreviewSave(%s, "")));'
            % json.dumps(self.PRE))
        self.assertFalse(out["ok"], out)

    def test_no_preview_refused(self):
        out = _node(
            'console.log(JSON.stringify(mapPreviewSave([], %s)));'
            % json.dumps(_text(1)))
        self.assertFalse(out["ok"], out)


if __name__ == "__main__":
    unittest.main()
