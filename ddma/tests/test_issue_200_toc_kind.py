"""Unit tests for Issue 200 — Add TOC Manim Kind.

Pins: TOC normalize (max 6, readable length/wrap); transcript-only fallback
items; kind=toc forced design with progressive reveal stages and final hold;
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

    def test_genai_failure_falls_back_deterministic(self):
        # A present-but-broken genai module must never raise (NameError
        # regression: the resolver referenced a missing usability helper).
        reports, parts = [], []
        items = F._resolve_toc_items(TR, "Clip T", None, object(),
                                     reports, parts)
        self.assertTrue(1 <= len(items) <= 6)
        self.assertTrue(any("deterministic fallback" in r for r in reports))

    def test_items_from_transcript_only(self):
        art, _ = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            kind="toc", toc_items=None)
        d = art["design"]
        self.assertEqual(d["kind"], "toc")
        self.assertTrue(1 <= len(d["toc_items"]) <= 6)
        for it in d["toc_items"]:
            self.assertTrue(it)

    def test_directive_toc_forces_kind(self):
        art, _ = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="make this a toc")
        d = art["design"]
        self.assertEqual(d["kind"], "toc")
        self.assertEqual(d["directive"], "make this a toc")
        self.assertIn("toc", d["directive_report"])

    def test_stages_reveal_progressively_and_hold(self):
        art, _ = _toc_art(["one", "two", "three"])
        stages = art["stages"]
        toc_stages = [s for s in stages if s.get("kind") == "toc"]
        self.assertTrue(toc_stages)
        brights = [s["visual"].get("toc_bright") for s in toc_stages]
        # first reveal bright 0, last stage is the hold (all bright, -1)
        self.assertEqual(brights[0], 0)
        self.assertEqual(brights[-1], -1)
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
                            "toc_bright": bright},
                 "_render_ep": ep}
        return F.render_stage_manim_code(stage, "TocTestScene", 20.0)

    def test_code_parses(self):
        ast.parse(self._code())

    def test_footer_left_toc_right_credit(self):
        code = self._code()
        self.assertIn('"TOC"', code)
        self.assertIn("deepDive podcast", code)
        self.assertIn("Ep 249", code)

    def test_numbered_items_and_dimming(self):
        code = self._code(bright=1)
        self.assertIn("1. one", code)
        self.assertIn("2. two", code)
        self.assertIn("3. three", code)
        # bright item white, dim items gray
        self.assertIn('"#FFFFFF"', code)
        self.assertIn('"#888888"', code)

    def test_heading_uses_toc_title(self):
        code = self._code(title="My Outline")
        self.assertIn("My Outline", code)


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


if __name__ == "__main__":
    unittest.main()
