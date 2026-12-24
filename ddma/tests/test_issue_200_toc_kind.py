"""Unit tests for Issue 200 — Add TOC Manim Kind (contract as amended by
Issue 204: TOC items come from the transcript keyword map or explicit
typed items only; the Mosaic-OCR path is removed and the transcript
sentence-fragment and Gemini fallbacks stay retired — resolution with
neither fails visibly).

Pins: TOC normalize (max 6, readable length/wrap); explicit items;
kind=toc forced design with progressive reveal stages and final hold;
directive precedence (toc forces kind); deterministic 740x740 renderer footer
(left TOC / right deepDive podcast); toc_title round-trip; overrides
same_slot; unknown-kind fallback preserves toc.
"""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import manim_fresh_design as F


CATALOG = [
    {"section": "4.",
     "text": "modular flow of the observer algebra",
     "norm": F.normalize_eq("modular flow of the observer algebra")},
    {"section": "4.",
     "text": "thermal time arrow and entropy growth",
     "norm": F.normalize_eq("thermal time arrow and entropy growth")},
]

TR = ("First hook sentence here. Second sentence follows it. Third ends it. "
      "Fourth carries on. Fifth concludes the clip.")


def _toc_art(items=None, **kw):
    args = dict(transcript=TR, title="Clip T", body_duration=60.0,
                catalog=CATALOG, genai_mod=None, clip_num=5,
                kind="toc", toc_items=items)
    args.update(kw)
    return F.design_clip_artifact(**args)


class TestTocNormalize(unittest.TestCase):
    def test_cap_six(self):
        items = ["item %d" % i for i in range(10)]
        self.assertEqual(len(F._normalize_toc_items(items)), 6)

    def test_strip_and_drop_empty(self):
        self.assertEqual(F._normalize_toc_items(["  a  ", "", "  ", "b"]),
                         ["a", "b"])

    def test_long_line_wraps_at_word_boundary(self):
        long_item = "word " * 60
        out = F._normalize_toc_items([long_item.strip()])
        self.assertEqual(len(out), 1)
        self.assertLessEqual(len(out[0]), 120)
        self.assertNotIn("  ", out[0])
        # no mid-word cut: every token is a full input word (allow the
        # trailing ellipsis marker the truncator appends)
        for tok in out[0].split(" "):
            self.assertEqual(tok.rstrip(chr(8230)), "word")


class TestTocDesign(unittest.TestCase):
    def test_kind_forced_toc(self):
        art, reports = _toc_art(["alpha", "beta"])
        d = art["design"]
        self.assertEqual(d["kind"], "toc")
        self.assertEqual(d["toc_items"], ["alpha", "beta"])
        self.assertTrue(any("kind-forced: toc" in r for r in reports))

    def test_no_items_no_words_raises_visibly(self):
        # Issue 204: resolution with neither explicit items nor
        # timestamped transcript words fails visibly (never fragments,
        # never Gemini, never OCR).
        reports, parts = [], []
        with self.assertRaises(Exception) as ctx:
            F._resolve_toc_items(TR, "Clip T", None, None, [],
                                 60.0, "", reports, parts)
        msg = str(ctx.exception)
        self.assertIn("TOC keyword map", msg)
        self.assertIn("type short outline titles", msg)

    def test_design_without_items_or_words_fails_visibly(self):
        with self.assertRaises(Exception) as ctx:
            F.design_clip_artifact(
                TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
                kind="toc", toc_items=None, timed_words=[])
        self.assertIn("type short outline titles", str(ctx.exception))

    def test_directive_toc_forces_kind(self):
        art, _ = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="make this a toc",
            toc_items=["First Point", "Second Point", "Third Point"])
        d = art["design"]
        self.assertEqual(d["kind"], "toc")
        self.assertEqual(d["toc_items"],
                         ["First Point", "Second Point", "Third Point"])
        self.assertEqual(d["directive"], "make this a toc")
        self.assertIn("toc", d["directive_report"])
        self.assertEqual(len(d["toc_reveal_times"]), 3)

    def test_stages_reveal_progressively_and_hold(self):
        art, _ = _toc_art(["one", "two", "three"])
        stages = art["stages"]
        toc_stages = [s for s in stages if s.get("kind") == "toc"]
        self.assertTrue(toc_stages)
        brights = [s["visual"].get("toc_bright") for s in toc_stages]
        visibles = [s["visual"].get("toc_visible") for s in toc_stages]
        # first reveal bright 0 shows 1 item, last stage holds all bright
        self.assertEqual(brights[0], 0)
        self.assertEqual(visibles[0], 1)
        self.assertEqual(brights[-1], -1)
        self.assertEqual(visibles[-1], 3)
        self.assertEqual(toc_stages[-1]["visual"]["items"],
                         ["one", "two", "three"])
        # bright index climbs across the reveal stages
        reveal = [b for b in brights[:-1]]
        self.assertEqual(reveal, sorted(reveal))

    def test_toc_title_defaults_to_clip_title(self):
        art, _ = _toc_art(["one", "two"])
        self.assertEqual(art["design"]["toc_title"], "Clip T")

    def test_toc_title_passthrough(self):
        art, _ = _toc_art(["one", "two"], toc_title="My Outline")
        d = art["design"]
        self.assertEqual(d["toc_title"], "My Outline")
        self.assertEqual(d["title"], "Clip T")


class TestTocRenderer(unittest.TestCase):
    def _code(self, bright=1, ep="249", title="My Outline"):
        stage = {"kind": "toc", "title": "Clip T",
                 "visual": {"type": "toc", "title": title,
                            "items": ["one", "two", "three"],
                            "toc_bright": bright,
                            "toc_visible": (bright + 1 if bright >= 0 else 3)},
                 "_render_ep": ep}
        return F.render_stage_manim_code(stage, "TocTestScene", 20.0)

    def test_code_parses(self):
        ast.parse(self._code())

    def test_no_footer_no_title_no_chrome(self):
        # Issue 277/278: no footer, no title, no promo text in the TOC pane.
        code = self._code()
        for banned in ('"TOC"', "deepDive podcast", "Ep 249", "_chrome_bottom",
                       "TOC footer", "SurroundingRectangle("):
            self.assertNotIn(banned, code)

    def test_unnumbered_items_and_wash_behind(self):
        code = self._code(bright=1)
        # unnumbered always: no "1. " prefixes
        self.assertNotIn("1. one", code)
        self.assertIn("one", code)
        self.assertIn("two", code)
        # Issue 278: all rows white; translucent wash BEHIND the active
        # row's text; wash height below the row step.
        self.assertIn("Rectangle(width=_toc_hw", code)
        self.assertIn(F.TOC_HIGHLIGHT_COLOR, code)
        self.assertIn("fill_opacity=%s" % F.TOC_HIGHLIGHT_OPACITY, code)
        self.assertLess(F.TOC_HIGHLIGHT_OPACITY, 1.0)
        self.assertLess(F.TOC_HIGHLIGHT_H, 0.80)
        self.assertNotIn('"#000000"', code)
        self.assertIn('"#888888"', code)
        self.assertIn('"#FFFFFF"', code)
        self.assertLess(code.index("self.add(_toc_hl)"),
                        code.index("FadeIn(VGroup("))

    def test_all_items_visible_every_stage(self):
        # Issue 277/278: ALL rows visible from the first frame of every
        # stage; the wash marks the active item.
        code = self._code(bright=0)
        self.assertIn("one", code)
        self.assertIn("two", code)
        self.assertIn("three", code)
        self.assertIn("Rectangle(width=_toc_hw", code)
        self.assertIn(".move_to(_toc_0.get_center())", code)
        # hold stage shows all items with no wash (bright=-1)
        hold = self._code(bright=-1)
        self.assertIn("one", hold)
        self.assertIn("two", hold)
        self.assertIn("three", hold)
        self.assertNotIn("_toc_hl", hold)
        self.assertNotIn("Rectangle(", hold)

    def test_no_heading_title(self):
        # Issue 277: the TOC pane draws rows only — the design title is not
        # rendered as a heading.
        code = self._code(title="My Outline")
        self.assertNotIn("My Outline", code)


class TestTocOverrides(unittest.TestCase):
    def _board(self, items, title="Clip T"):
        art, _ = _toc_art(items, toc_title=title)
        return {"design": art["design"], "stages": art["stages"],
                "total_duration": 60.0, "clip_title": "Clip T"}

    def test_same_slot_no_change(self):
        sb = self._board(["one", "two"])
        out, changed = F.apply_configurator_overrides_to_storyboard(
            sb, TR, "Clip T", 60.0, CATALOG, kind="toc",
            toc_items=["one", "two"], toc_title="Clip T")
        self.assertFalse(changed)

    def test_changed_items_redesign(self):
        sb = self._board(["one", "two"])
        out, changed = F.apply_configurator_overrides_to_storyboard(
            sb, TR, "Clip T", 60.0, CATALOG, kind="toc",
            toc_items=["one", "two", "three"], toc_title="Clip T")
        self.assertTrue(changed)
        self.assertEqual(out["design"]["toc_items"],
                         ["one", "two", "three"])

    def test_unknown_kind_fallback_preserves_toc(self):
        sb = self._board(["one", "two"])
        out, changed = F.apply_configurator_overrides_to_storyboard(
            sb, TR, "Clip T", 60.0, CATALOG, kind="banana")
        self.assertEqual(out["design"]["kind"], "toc")


class TestToc201ShortTitles(unittest.TestCase):
    def test_directive_word_cap(self):
        self.assertEqual(F._directive_word_cap("only 3 words max per line"), 3)
        self.assertEqual(F._directive_word_cap("use at most 3 words per item"), 3)
        self.assertEqual(F._directive_word_cap("make this an anchor"), 5)
        self.assertEqual(F._directive_word_cap(None), 5)

    def test_explicit_items_pass_through_uncapped(self):
        long_item = "this user written item is deliberately longer than five words"
        art, _ = _toc_art([long_item])
        self.assertIn(long_item, art["design"]["toc_items"])

    def test_engine_dispatch_recognizes_toc(self):
        import io as _io
        import os as _os
        here = _os.path.dirname(_os.path.abspath(__file__))
        src = _io.open(_os.path.join(here, "..", "manim_infographic_engine.py"),
                       encoding="utf-8").read()
        line = next(l for l in src.splitlines() if "FRESH_STAGE_KINDS" in l and "=" in l)
        self.assertIn('"toc"', line)


if __name__ == "__main__":
    unittest.main()
