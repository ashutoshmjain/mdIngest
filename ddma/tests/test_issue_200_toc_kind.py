"""Unit tests for Issue 200 — Add TOC Manim Kind (contract as amended by
Issue 202: TOC titles come from Mosaic-OCR or explicit items only; the
transcript-fragment and Gemini fallbacks are retired — resolution with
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

    def test_no_items_no_ocr_raises_visibly(self):
        # Issue 202: a present-but-broken genai module must never silently
        # mint fragments — resolution with neither explicit items nor OCR
        # fails visibly.
        reports, parts = [], []
        with self.assertRaises(Exception) as ctx:
            F._resolve_toc_items(TR, "Clip T", None, object(),
                                 reports, parts)
        msg = str(ctx.exception)
        self.assertIn("Mosaic", msg)
        self.assertIn("type short outline titles", msg)

    def test_design_without_items_or_ocr_fails_visibly(self):
        with self.assertRaises(Exception) as ctx:
            F.design_clip_artifact(
                TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
                kind="toc", toc_items=None, toc_ocr=None)
        self.assertIn("type short outline titles", str(ctx.exception))

    def test_directive_toc_forces_kind(self):
        ocr = [{"title": "First Point", "at": 2.0},
               {"title": "Second Point", "at": 20.0},
               {"title": "Third Point", "at": 40.0}]
        art, _ = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="make this a toc", toc_ocr=ocr)
        d = art["design"]
        self.assertEqual(d["kind"], "toc")
        self.assertEqual(d["toc_items"],
                         ["First Point", "Second Point", "Third Point"])
        self.assertEqual(d["directive"], "make this a toc")
        self.assertIn("toc", d["directive_report"])
        self.assertEqual(d["toc_reveal_times"], [2.0, 20.0, 40.0])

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

    def test_footer_left_toc_right_credit(self):
        code = self._code()
        self.assertIn('"TOC"', code)
        self.assertIn("deepDive podcast", code)
        self.assertIn("Ep 249", code)

    def test_unnumbered_items_and_dimming(self):
        code = self._code(bright=1)
        # unnumbered always: no "1. " prefixes
        self.assertNotIn("1. one", code)
        self.assertIn("one", code)
        self.assertIn("two", code)
        # bright item white, dim items gray
        self.assertIn('"#FFFFFF"', code)
        self.assertIn('"#888888"', code)

    def test_cumulative_visibility(self):
        # first reveal stage shows only its item; future items absent
        code = self._code(bright=0)
        self.assertIn("one", code)
        self.assertNotIn("two", code)
        self.assertNotIn("three", code)
        self.assertIn("FadeIn", code)
        # hold stage shows all items, all bright
        hold = self._code(bright=-1)
        self.assertIn("one", hold)
        self.assertIn("two", hold)
        self.assertIn("three", hold)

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


class TestToc201ShortTitles(unittest.TestCase):
    def test_directive_word_cap(self):
        self.assertEqual(F._directive_word_cap("only 3 words max per line"), 3)
        self.assertEqual(F._directive_word_cap("use at most 3 words per item"), 3)
        self.assertEqual(F._directive_word_cap("make this an anchor"), 5)
        self.assertEqual(F._directive_word_cap(None), 5)

    def test_deterministic_short_no_raw_sentences(self):
        tr = ("The myth of the single prompt. Your single chat window is not "
             "giving the AI a will to live. Stateless inference freezes every "
             "session. Locked weights never change. There is no survival path.")
        items = F._deterministic_toc_items(tr, "Clip T")
        self.assertTrue(1 <= len(items) <= 6)
        for it in items:
            self.assertLessEqual(len(it.split()), 5)
        # long raw sentences must never survive verbatim as items
        self.assertNotIn(
            "Your single chat window is not giving the AI a will to live",
            items)

    def test_deterministic_honors_cap(self):
        tr = "Alpha beta gamma delta epsilon zeta eta. Second sentence here."
        items = F._deterministic_toc_items(tr, "T", max_words=3)
        for it in items:
            self.assertLessEqual(len(it.split()), 3)

    def test_deterministic_visible_fail(self):
        with self.assertRaises(Exception) as ctx:
            F._deterministic_toc_items("   ", "T")
        self.assertIn("type short outline titles", str(ctx.exception))

    def test_ocr_items_verbatim_despite_word_cap(self):
        # Issue 202: Mosaic segment titles are verbatim — a Directive word
        # cap never truncates what the Mosaic render actually shows.
        ocr = [{"title": "The Myth of the Single Prompt", "at": 0.0},
               {"title": "Stateless Inference Barrier", "at": 25.0}]
        art, _ = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            kind="toc", toc_items=None, toc_ocr=ocr,
            directive="only 3 words max per line")
        self.assertEqual(art["design"]["toc_items"],
                         ["The Myth of the Single Prompt",
                          "Stateless Inference Barrier"])

    def test_explicit_items_pass_through_uncapped(self):
        long_item = "this user written item is deliberately longer than five words"
        art, _ = _toc_art([long_item])
        self.assertIn(long_item, art["design"]["toc_items"])

    def test_gemini_prompt_and_truncation(self):
        seen = {}

        class _Resp:
            def __init__(self, text):
                self.text = text

        class _Model:
            def generate_content(self, prompt):
                seen["prompt"] = prompt
                return _Resp('["Alpha Beta Gamma Delta", "Short One"]')

        class _GenAI:
            def GenerativeModel(self, name):
                seen["model"] = name
                return _Model()

        items = F._gemini_toc_items("s one. s two.", "T", _GenAI(), max_words=3)
        self.assertEqual(items, ["Alpha Beta Gamma", "Short One"])
        self.assertIn("at most 3 words", seen.get("prompt", ""))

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
