"""Issue 266: diagram revamp — 7 shapes, diagram text actually drawn.

Pins: DIAGRAM_KINDS has exactly the 7 selectable shapes; generated Manim
code contains the diagram text for every shape (custom override AND
transcript default); the Beats select options match the renderer dispatch;
a typed diagram_text dropped by a non-diagram kind surfaces a persistent
warning naming the dropped text; unknown shapes fall back reported.
"""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import manim_fresh_design as F


CATALOG = [
    {"section": "S1", "text": "x = y + 1 where y is late",
     "norm": F.normalize_eq("x = y + 1 where y is late")},
    {"section": "S2", "text": "A implies B always",
     "norm": F.normalize_eq("A implies B always")},
]

TR = ("Sacred four builds reality. The engine narrows possibility to act. "
      "What passes the gate shapes the world.")

EXPECTED_SHAPES = ("tunnel", "numberline", "groundzero",
                    "funnel", "loop", "layers", "gate")

CUSTOM_TEXT = "Sacred four --> Reality Engine"

SHAPE_MARKERS = {
    "tunnel": "tunnel = VGroup(*sqs)",
    "numberline": "ticks = VGroup(",
    "groundzero": "gz = VGroup(*rings)",
    "funnel": "funnel = Polygon(",
    "loop": "loop = Circle(",
    "layers": "lay2 = Rectangle(",
    "gate": "post_l = Line(",
}


def _render_diagram_stages(self, art):
    codes = []
    for idx, st in enumerate(art["stages"], start=1):
        if st["kind"] != "diagram":
            continue
        st_copy = dict(st)
        st_copy["_render_archetype"] = "DIAGRAM"
        st_copy["_render_title"] = "Diagram Clip"
        st_copy["_render_ep"] = "252"
        codes.append(F.render_stage_manim_code(st_copy, "Probe%d" % idx, 10.0))
    return codes


class TestIssue266DiagramRevamp(unittest.TestCase):
    def test_diagram_kinds_exactly_seven(self):
        self.assertEqual(tuple(F.DIAGRAM_KINDS), EXPECTED_SHAPES)

    def test_custom_text_drawn_all_shapes(self):
        for shape in EXPECTED_SHAPES:
            art, _ = F.design_clip_artifact(
                TR, "Diagram Clip", 90.0, CATALOG,
                genai_mod=None, clip_num=14, kind="diagram",
                diagram=shape, diagram_text=CUSTOM_TEXT)
            d = art["design"]
            self.assertEqual(d["kind"], "diagram", shape)
            self.assertEqual(d["diagram"], shape, shape)
            self.assertEqual(d.get("diagram_text"), CUSTOM_TEXT, shape)
            self.assertIsNone(d.get("diagram_text_warning"), shape)
            codes = _render_diagram_stages(self, art)
            self.assertTrue(codes, shape)
            for code in codes:
                compile(code, "<probe-%s>" % shape, "exec")
                self.assertIn(CUSTOM_TEXT, code, shape)
                self.assertIn(SHAPE_MARKERS[shape], code, shape)
                self.assertIn("_dtxt", code, shape)
                self.assertNotIn("_sent", code, shape)

    def test_transcript_default_text_drawn(self):
        art, _ = F.design_clip_artifact(
            TR, "Diagram Clip", 90.0, CATALOG,
            genai_mod=None, clip_num=14, kind="diagram",
            diagram="groundzero")
        d = art["design"]
        self.assertEqual(d["kind"], "diagram")
        self.assertIsNone(d.get("diagram_text"))
        self.assertIn("diagram-text: transcript", d.get("directive_report", ""))
        codes = _render_diagram_stages(self, art)
        self.assertTrue(codes)
        for code in codes:
            compile(code, "<probe-default>", "exec")
            self.assertIn("_dtxt", code)
            self.assertNotIn("_sent", code)
        joined = "\n".join(codes)
        self.assertIn("narrows possibility", joined)

    def test_long_text_wraps_and_fits(self):
        long_txt = ("Sacred four builds reality and the engine narrows "
                    "possibility to act through every gate always ")[:220]
        art, _ = F.design_clip_artifact(
            TR, "Diagram Clip", 90.0, CATALOG,
            genai_mod=None, clip_num=14, kind="diagram",
            diagram="layers", diagram_text=long_txt)
        codes = _render_diagram_stages(self, art)
        self.assertTrue(codes)
        for code in codes:
            compile(code, "<probe-long>", "exec")
            self.assertIn("scale_to_fit_width(6.6)", code)
            self.assertIn("1.2 / _dtxt.height", code)
        self.assertIn(long_txt.split()[0], codes[0])

    def test_select_options_match_dispatch(self):
        html_path = os.path.join(
            os.path.dirname(F.__file__), "beats.html")
        with open(html_path, encoding="utf-8") as fh:
            html = fh.read()
        # The diagram <select> options are built at runtime from the
        # `opts` array just above the DIAGRAM slot markup.
        m = re.search(r"const opts = \[(.*?)\];", html, re.DOTALL)
        self.assertIsNotNone(m, "diagram opts array missing from beats.html")
        self.assertLess(m.start(), html.index("DIAGRAM slot"))
        opts = re.findall(r"\{ v: '([a-z]+)', l:", m.group(1))
        self.assertEqual(tuple(opts), EXPECTED_SHAPES)
        self.assertEqual(tuple(opts), tuple(F.DIAGRAM_KINDS))

    def test_silent_drop_warning_payload(self):
        art, _ = F.design_clip_artifact(
            TR, "Diagram Clip", 90.0, CATALOG,
            genai_mod=None, clip_num=14, kind="anchor",
            anchor_label="ULTIMATE ANCHOR", diagram_text=CUSTOM_TEXT)
        d = art["design"]
        self.assertEqual(d["kind"], "anchor")
        warn = d.get("diagram_text_warning")
        self.assertIsNotNone(warn)
        self.assertIn(CUSTOM_TEXT, warn)
        self.assertIn("anchor", warn)
        self.assertIn("diagram-text-dropped", warn)
        self.assertIn(warn, d.get("directive_report", ""))
        self.assertTrue(any("diagram-text-dropped" in r
                            for r in d.get("reports", [])))

    def test_directive_forced_drop_warns(self):
        art, _ = F.design_clip_artifact(
            TR, "Diagram Clip", 90.0, CATALOG,
            genai_mod=None, clip_num=14, directive="make this an anchor",
            diagram="funnel", diagram_text=CUSTOM_TEXT)
        d = art["design"]
        self.assertEqual(d["kind"], "anchor")
        warn = d.get("diagram_text_warning")
        self.assertIsNotNone(warn)
        self.assertIn(CUSTOM_TEXT, warn)

    def test_diagram_kept_no_warning(self):
        art, _ = F.design_clip_artifact(
            TR, "Diagram Clip", 90.0, CATALOG,
            genai_mod=None, clip_num=14, directive="slow ambient motion",
            kind="diagram", diagram="loop", diagram_text=CUSTOM_TEXT)
        d = art["design"]
        self.assertEqual(d["kind"], "diagram")
        self.assertEqual(d["diagram"], "loop")
        self.assertIsNone(d.get("diagram_text_warning"))

    def test_unknown_shape_falls_back_reported(self):
        art, _ = F.design_clip_artifact(
            TR, "Diagram Clip", 90.0, CATALOG,
            genai_mod=None, clip_num=14, kind="diagram",
            diagram="pentagon")
        d = art["design"]
        self.assertEqual(d["diagram"], "groundzero")
        self.assertTrue(any("diagram-unknown" in r
                            for r in d.get("reports", [])))


if __name__ == "__main__":
    unittest.main()
