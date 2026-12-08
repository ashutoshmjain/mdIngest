"""Issue 196: node tests for the captions-dialog save guard.

Extracts the hermetic CAPTION_GUARD block from ddma/curator.html and runs
it in node (temp-file harness — the DOM-based harnesses fail on Windows
with WinError 206, so this stays dependency-free).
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


def _text(n, start=1.7, step=2.0, drop_last=False, drop_first_two=False,
          bad_line=False, end_cut=None):
    lines = []
    for i in range(n):
        if drop_first_two and i < 2:
            continue
        e = start + (i + 1) * step
        if end_cut is not None and i == n - 1:
            e = end_cut
        lines.append("0:00:%05.2f -> 0:00:%05.2f | chunk %d"
                     % (start + i * step, e, i))
    if bad_line:
        lines.insert(1, "this line has no pipe or times")
    return "\n".join(lines)


AUTH = {"count": 3, "lastEnd": 1.7 + 3 * 2.0, "clipEnd": 400.0}


class CaptionSaveGuard(unittest.TestCase):
    def test_full_view_ok(self):
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(_text(3)), json.dumps(AUTH)))
        self.assertTrue(out["ok"], out)

    def test_truncated_count_refused(self):
        # The Issue-196 shape: 1 line shown of 3 saved.
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(_text(1)), json.dumps(AUTH)))
        self.assertFalse(out["ok"])
        self.assertIn("1 of 3", out["reason"])

    def test_truncated_coverage_refused(self):
        # Same count, last line ends early (stale tail cut).
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(_text(3, end_cut=3.0)), json.dumps(AUTH)))
        self.assertFalse(out["ok"])
        self.assertIn("covers only", out["reason"])

    def test_bad_line_refused(self):
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, %s)));"
            % (json.dumps(_text(3, bad_line=True)), json.dumps(AUTH)))
        self.assertFalse(out["ok"])
        self.assertIn("not understood", out["reason"])

    def test_no_authority_refused(self):
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, null)));"
            % json.dumps(_text(3)))
        self.assertFalse(out["ok"])
        self.assertIn("Save disabled", out["reason"])

    def test_empty_clip_refused_without_preview(self):
        # Issue 198 supersedes the old round-trip: zero authority without a
        # generated preview refuses Save (never persist a stale/zero view).
        out = _node(
            'console.log(JSON.stringify(checkCaptionSaveGuard("", '
            '{"count": 0, "lastEnd": 0.0, "clipEnd": 150.0, '
            '"preview": false, "previewCount": 0})));')
        self.assertFalse(out["ok"], out)
        self.assertIn("no saved captions yet", out["reason"])

    def test_added_line_refused_without_preview(self):
        # Issue 198: additive edit on a 0-caption clip is refused unless a
        # preview backs it (preview mode tested in test_issue_198 file).
        out = _node(
            "console.log(JSON.stringify(checkCaptionSaveGuard(%s, "
            '{"count": 0, "lastEnd": 0.0, "clipEnd": 150.0, '
            '"preview": false, "previewCount": 0})));'
            % json.dumps(_text(1)))
        self.assertFalse(out["ok"], out)


if __name__ == "__main__":
    unittest.main()
