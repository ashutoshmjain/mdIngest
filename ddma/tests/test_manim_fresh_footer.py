"""Unit tests for Issue 277 (TOC highlighter + remove footers).

Pins: NO footer anywhere in the fresh Manim templates (no title bar,
no divider, no archetype label, no ``deepDive podcast`` credit) for
every kind; the TOC pane is rows-only with ALL items visible from the
first frame and a yellow highlighter (SurroundingRectangle) on the
active item; the longform filter graph carries no drawtext; every
stage still shows its content as before (sentences stay absent per
Issue 163 except the diagram artifact text per Issue 266).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import manim_fresh_design as F


def stage(kind, text="Some sentence here.", visual=None, **hints):
    s = {"kind": kind, "title": "Clip T", "text": text,
         "labels": ["CLIP T"], "visual": visual or {},
         "_render_ep": "249"}
    s.update(hints)
    return s


def toc_stage(items, bright):
    return {"kind": "toc", "title": "Clip T", "text": "t",
            "visual": {"type": "toc", "title": "Outline",
                       "items": list(items), "toc_bright": bright},
            "_render_ep": "249"}


class TestNoManimFooter(unittest.TestCase):
    def test_no_chrome_bottom_function(self):
        self.assertFalse(hasattr(F, "_chrome_bottom"))

    def test_no_footer_text_any_kind(self):
        cases = [
            ("anchor", {"type": "anchor", "label": "L", "hook": "h"}),
            ("formula", {"type": "formula", "full": "a b",
                         "section": "S"}),
            ("title", {"type": "title"}),
            ("diagram", {"type": "diagram", "diagram": "groundzero"}),
            ("links", {"type": "links", "link_platform": "spotify",
                       "link_label": "Spotify",
                       "link_url": "https://open.spotify.com/show/x"}),
            ("toc", {"type": "toc", "title": "Outline",
                     "items": ["one", "two"], "toc_bright": 0}),
        ]
        for kind, vis in cases:
            s = stage(kind, visual=vis, _render_archetype=kind.upper()
                      if kind != "title" else "ANCHOR")
            code = F.render_stage_manim_code(s, "ProbeN", 10.0)
            compile(code, "probe", "exec")
            for banned in ("deepDive podcast", "_chrome_bottom", "_arch_l",
                           "_arch_r", "_btm", "TOC footer", "LINKS |",
                           "SurroundingRectangle(_bt"):
                self.assertNotIn(banned, code, kind)

    def test_toc_rows_all_visible_with_highlighter(self):
        code = F.render_stage_manim_code(
            toc_stage(["one", "two", "three"], 1), "ProbeT", 10.0)
        compile(code, "probe", "exec")
        for row in ("one", "two", "three"):
            self.assertIn(row, code)
        self.assertIn("SurroundingRectangle(_toc_1", code)
        self.assertIn(F.TOC_HIGHLIGHT_COLOR, code)
        self.assertIn('"#000000"', code)  # active row: black on yellow
        self.assertIn('"#888888"', code)  # past row: dimmed
        self.assertIn('"#FFFFFF"', code)  # future row: normal

    def test_toc_hold_stage_no_highlighter(self):
        code = F.render_stage_manim_code(
            toc_stage(["one", "two"], -1), "ProbeH", 10.0)
        compile(code, "probe", "exec")
        self.assertIn("one", code)
        self.assertIn("two", code)
        self.assertNotIn("SurroundingRectangle", code)

    def test_toc_template_version_bumped(self):
        self.assertEqual(F.TOC_TEMPLATE_VERSION, 2)

    def test_sentence_on_pane_all_kinds(self):
        # Spec H2 XXIX (Issue 163): No spoken stage sentences (_sent) are
        # rendered inside the 740x740 Manim infographic pane.
        cases = [
            ("anchor", {"type": "anchor", "label": "L", "hook": "h"}),
            ("formula", {"type": "formula", "full": "a b",
                         "section": "S"}),
            ("title", {"type": "title"}),
        ]
        for kind, vis in cases:
            s = stage(kind, text="A visible sentence for %s." % kind,
                      visual=vis, _render_archetype=kind)
            code = F.render_stage_manim_code(s, "ProbeS", 10.0)
            compile(code, "probe", "exec")
            self.assertNotIn("_sent", code)
            self.assertNotIn("A visible sentence for", code)
            self.assertNotIn("FadeIn(_sent)", code)

    def test_sentence_on_pane_diagram_draws_text(self):
        # Issue 266 supersedes 163 for diagrams: the clip's diagram text
        # (custom override, else the stage's transcript text) IS drawn as
        # artifact content (_dtxt) — the generic _sent caption overlay
        # stays absent.
        s = stage("diagram", text="A visible sentence for diagram.",
                  visual={"type": "diagram", "diagram": "groundzero"},
                  _render_archetype="diagram")
        code = F.render_stage_manim_code(s, "ProbeS", 10.0)
        compile(code, "probe", "exec")
        self.assertNotIn("_sent", code)
        self.assertNotIn("FadeIn(_sent)", code)
        self.assertIn("_dtxt", code)
        self.assertIn("A visible sentence for diagram.", code)

    def test_sentence_fit_bounded(self):
        s = stage("title", text="Clip T " * 60)
        code = F.render_stage_manim_code(s, "ProbeL", 10.0)
        compile(code, "probe", "exec")
        self.assertNotIn("_sent", code)

    def test_font_sizes_unchanged(self):
        s = stage("anchor", visual={"type": "anchor", "label": "L",
                                    "hook": "h"},
                  _render_archetype="anchor")
        code = F.render_stage_manim_code(s, "ProbeF", 10.0)
        for new in ("font_size=34", "font_size=14"):
            self.assertIn(new, code)
        title_code = F.render_stage_manim_code(
            stage("title", _render_archetype="anchor"), "ProbeT", 10.0)
        self.assertIn("font_size=42", title_code)
        for old in ("font_size=52", "font_size=44", "font_size=30",
                    "font_size=24"):
            self.assertNotIn(old, code)
            self.assertNotIn(old, title_code)
        feq = F.render_stage_manim_code(
            stage("formula",
                  visual={"type": "formula", "full": "a b",
                          "section": "S"},
                  _render_archetype="formula"), "ProbeQ", 10.0)
        self.assertIn("font_size=20", feq)
        self.assertNotIn("font_size=30", feq)


if __name__ == "__main__":
    unittest.main()
