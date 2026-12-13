"""Tests for Issue 223: Clip duration pill live derivation, invalidation, and 3:00 warning."""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
CURATOR_HTML = DDMA_DIR / "curator.html"
RUN_CURATOR = DDMA_DIR / "scratch" / "run_curator.py"


def _extract_duration_js_block() -> str:
    html = CURATOR_HTML.read_text(encoding="utf-8")
    m_fmt = re.search(r"(function formatTime\(secs\)\s*\{.*?\n\s*\})", html, flags=re.S)
    assert m_fmt, "formatTime not found in curator.html"
    m_calc = re.search(
        r"(function calculateClipAudioDuration\(clip\).*?)\n\s*// Elements",
        html,
        flags=re.S,
    )
    assert m_calc, "calculateClipAudioDuration..refreshClipDurationPill block not found in curator.html"
    return "let clips = [];\nlet clipListContainer = null;\n" + m_fmt.group(1) + "\n" + m_calc.group(1) + "\n"


def _run_node(js_body: str) -> dict:
    src = _extract_duration_js_block() + "\n" + js_body
    p = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=15)
    if p.returncode != 0:
        raise AssertionError(f"node failed: {p.stderr}\n{p.stdout}")
    return json.loads(p.stdout.strip())


class TestIssue223ClipDurationPill(unittest.TestCase):
    def test_stale_rendered_duration_9s_never_overrides_158s_body(self):
        res = _run_node("""
clips = [
  {
    num: 6,
    title: "Allow Shut Down",
    rendered_duration: 9,
    _compiled_sig: "stale_sig",
    segments: [
      { type: "audio", start: 1154.16, end: 1170.84, duration: 16.68 },
      { type: "music", duration: 5.5, silence_before: 0.2, crossfade: 1.0 },
      { type: "audio", start: 1171.16, end: 1302.86, duration: 131.70 },
      { type: "music", duration: 5.5, silence_before: 0.2, crossfade: 0.0 }
    ]
  },
  { num: 7, title: "Next Clip", segments: [] }
];
const meta = getClipDurationMeta(clips[0]);
console.log(JSON.stringify(meta));
""")
        self.assertAlmostEqual(res["audioBody"], 158.78, delta=0.05)
        self.assertAlmostEqual(res["predicted"], 164.48, delta=0.05)
        self.assertAlmostEqual(res["display"], 164.48, delta=0.05)
        self.assertFalse(res["isActual"], "Stale rendered_duration=9 must NOT be treated as valid actual")
        self.assertIn("Ignored stale rendered_duration=9.0s", res["tooltip"])
        self.assertNotIn("00:09", res["pillHtml"])

    def test_valid_compiled_actual_reconciles_and_labels_both(self):
        res = _run_node("""
clips = [
  {
    num: 6,
    title: "Allow Shut Down",
    rendered_duration: 164.77,
    _compiled_sig: "valid_sig",
    published: true,
    segments: [
      { type: "audio", start: 1154.16, end: 1170.84, duration: 16.68 },
      { type: "music", duration: 5.5, silence_before: 0.2, crossfade: 1.0 },
      { type: "audio", start: 1171.16, end: 1302.86, duration: 131.70 },
      { type: "music", duration: 5.5, silence_before: 0.2, crossfade: 0.0 }
    ]
  },
  { num: 7, title: "Next Clip", segments: [] }
];
const meta = getClipDurationMeta(clips[0]);
console.log(JSON.stringify(meta));
""")
        self.assertTrue(res["isActual"])
        self.assertAlmostEqual(res["display"], 164.77, delta=0.01)
        self.assertIn("Actual rendered", res["tooltip"])
        self.assertIn("Predicted:", res["tooltip"])

    def test_excisions_and_last_clip_outro_reflected_live(self):
        res = _run_node("""
clips = [
  {
    num: 1,
    segments: [{ type: "audio", start: 100.0, end: 160.0, duration: 60.0 }],
    excisions: [{ seg_index: 0, start_s: 110.0, end_s: 112.5, duration_s: 2.5 }]
  }
];
const metaLast = getClipDurationMeta(clips[0]);
const metaNotLast = getClipDurationMeta(clips[0], false);
console.log(JSON.stringify({ metaLast, metaNotLast }));
""")
        # 60.0 - 2.5 - 0.005 (interior join) = 57.495
        self.assertAlmostEqual(res["metaLast"]["audioBody"], 57.495, delta=0.01)
        # Last clip has intro 1.7s + 0s outro = 59.195s
        self.assertAlmostEqual(res["metaLast"]["predicted"], 59.195, delta=0.01)
        # Non-last clip has intro 1.7s + 4.0s outro = 63.195s
        self.assertAlmostEqual(res["metaNotLast"]["predicted"], 63.195, delta=0.01)

    def test_three_minute_threshold_boundaries_179_9_180_0_180_1(self):
        res = _run_node("""
clips = [
  { num: 1, segments: [{ type: "audio", start: 0, end: 174.2, duration: 174.2 }] },
  { num: 2, segments: [{ type: "audio", start: 0, end: 174.3, duration: 174.3 }] },
  { num: 3, segments: [{ type: "audio", start: 0, end: 174.4, duration: 174.4 }] },
  { num: 4, segments: [] }
];
// Non-last clips add 1.7 + 4.0 = 5.7s -> 179.9, 180.0, 180.1
console.log(JSON.stringify({
  m1799: getClipDurationMeta(clips[0]),
  m1800: getClipDurationMeta(clips[1]),
  m1801: getClipDurationMeta(clips[2]),
}));
""")
        self.assertAlmostEqual(res["m1799"]["display"], 179.9, delta=0.01)
        self.assertFalse(res["m1799"]["overLimit"])
        self.assertTrue(res["m1799"]["nearLimit"])
        self.assertIn("02:59.9", res["m1799"]["pillHtml"])

        self.assertAlmostEqual(res["m1800"]["display"], 180.0, delta=0.01)
        self.assertTrue(res["m1800"]["overLimit"])
        self.assertIn("03:00.0", res["m1800"]["pillHtml"])
        self.assertIn("⚠️", res["m1800"]["pillHtml"])

        self.assertAlmostEqual(res["m1801"]["display"], 180.1, delta=0.01)
        self.assertTrue(res["m1801"]["overLimit"])
        self.assertIn("03:00.1", res["m1801"]["pillHtml"])

    def test_curator_html_syntax_and_invalidation_wiring(self):
        html = CURATOR_HTML.read_text(encoding="utf-8")
        self.assertIn("delete c.rendered_duration;", html)
        self.assertIn("delete c.audio_duration;", html)
        self.assertIn("refreshClipDurationPill(clipIdx);", html)
        self.assertIn(".clip-duration-pill.over-limit", html)

        rc_src = RUN_CURATOR.read_text(encoding="utf-8")
        self.assertIn('target_clip.pop("rendered_duration", None)', rc_src)
        self.assertIn('target_clip.pop("audio_duration", None)', rc_src)

        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write("\n".join(scripts))
            tf_path = tf.name
        try:
            r = subprocess.run(["node", "--check", tf_path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"curator.html JS syntax error: {r.stderr}")
        finally:
            os.unlink(tf_path)


if __name__ == "__main__":
    unittest.main()
