"""Issue 199: formula renderer supports \\underbrace/\\overbrace + preflight.

The renderer (matplotlib mathtext) cannot draw extensible horizontal
braces, so the normalizer emulates them with \\underset/\\overset +
\\underline/\\overline — labels survive verbatim. The catalog preflight
uses the same capability the renderer uses (KaTeX gate + normalizer) and
the design-accept path renders the chosen equation to a temp SVG before
queueing, so unsupported constructs are named before Design starts.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import manim_fresh_design as F

EQ4 = (r'G(\pi) = \underbrace{D_{\text{KL}}\!\left[Q(o \mid \pi) \,\|\, P(o)\right]}'
       r'_{\text{Risk (Pragmatic Value)}} + '
       r'\underbrace{\mathbb{E}_{Q(s \mid \pi)}\!\left[H[P(o \mid s)]\right]}'
       r'_{\text{Ambiguity (Epistemic Value)}}')
EQ2 = (r'F[Q, o, \pi] = D_{\text{KL}}\!\left[Q(s \mid \pi) \,\|\, P(s \mid o, \pi)\right]'
       r' - \ln P(o \mid \pi) = '
       r'\underbrace{D_{\text{KL}}\!\left[Q(s \mid \pi) \,\|\, P(s \mid \pi)\right]}'
       r'_{\text{Complexity}} - '
       r'\underbrace{\mathbb{E}_{Q(s \mid \pi)}\!\left[\ln P(o \mid s, \pi)\right]}'
       r'_{\text{Accuracy}}')
OVER = r'\overbrace{a + b}^{\text{Sum}} = c'
BAD_BEGIN = r'A = \begin{foo} 1 & 2 \end{foo}'


class BraceTranslation(unittest.TestCase):
    def test_underbrace_translates_labels_verbatim(self):
        n = F._normalize_katex_to_mathtext(EQ4)
        self.assertNotIn('underbrace', n)
        self.assertEqual(n.count('underset'), 2)
        self.assertEqual(n.count('underline'), 2)
        self.assertIn('Risk (Pragmatic Value)', n)
        self.assertIn('Ambiguity (Epistemic Value)', n)

    def test_overbrace_translates(self):
        n = F._normalize_katex_to_mathtext(OVER)
        self.assertNotIn('overbrace', n)
        self.assertIn('overset', n)
        self.assertIn('overline', n)
        self.assertIn('Sum', n)

    def test_bare_underbrace_no_label(self):
        n = F._normalize_katex_to_mathtext(r'\underbrace{x + y} = z')
        self.assertNotIn('underbrace', n)
        self.assertIn('underline', n)
        self.assertNotIn('underset', n)

    def test_nested_braces_translate(self):
        n = F._normalize_katex_to_mathtext(
            r'\underbrace{a + \underbrace{b}_{inner}}_{outer}')
        self.assertNotIn('underbrace', n)
        self.assertIn('inner', n)
        self.assertIn('outer', n)

    def test_unbalanced_raises_clean(self):
        with self.assertRaises(RuntimeError) as cm:
            F._normalize_katex_to_mathtext(r'\underbrace{abc')
        self.assertIn('underbrace', str(cm.exception))

    def test_no_silent_label_deletion(self):
        # Every label in the source survives normalization.
        import re
        labels = re.findall(r'\}_\{\\text\{([^}]*)\}\}', EQ4)
        self.assertTrue(labels)
        n = F._normalize_katex_to_mathtext(EQ4)
        for lab in labels:
            self.assertIn(lab, n)


class BraceRowsRender(unittest.TestCase):
    def _render(self, tex, tag):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            rows = F.render_tex_rows_svg(tex, tmp, tag)
            self.assertTrue(rows)
            for rp in rows:
                self.assertTrue(os.path.exists(rp), rp)
                self.assertGreater(os.path.getsize(rp), 500, rp)
            return rows

    def test_eq4_renders_rows(self):
        rows = self._render(EQ4, 'v199eq4')
        self.assertEqual(len(rows), 3)

    def test_eq2_renders_rows(self):
        rows = self._render(EQ2, 'v199eq2')
        self.assertGreaterEqual(len(rows), 3)

    def test_overbrace_renders_row(self):
        rows = self._render(OVER, 'v199over')
        self.assertEqual(len(rows), 1)

    def test_split_top_level_with_delims(self):
        # Issue 199: \\right]/) no longer hides a top-level +.
        rows = F.split_tex_rows(
            r'G = \underbrace{\left[Q\right]}_{x} + \underbrace{B}_{y}')
        self.assertEqual(len(rows), 3)


class RenderabilityPreflight(unittest.TestCase):
    def test_eq4_renderable(self):
        ok, why = F.tex_renderability(EQ4)
        self.assertTrue(ok, why)

    def test_overbrace_renderable(self):
        ok, why = F.tex_renderability(OVER)
        self.assertTrue(ok, why)

    def test_unsupported_env_named(self):
        ok, why = F.tex_renderability(BAD_BEGIN)
        self.assertFalse(ok)
        self.assertIn('begin', why)

    def test_invalid_tex_not_renderable(self):
        ok, why = F.tex_renderability(r'\frac{')
        self.assertFalse(ok)

    def test_annotate_marks(self):
        cat = [{"section": "s", "text": "t",
                "norm": "G(pi) risk equation here",
                "tex": EQ4},
               {"section": "s", "text": "t",
                "norm": "bad env equation here",
                "tex": BAD_BEGIN},
               {"section": "s", "text": "t",
                "norm": "zzz no tex source entry here"}]
        F.annotate_catalog_renderability(cat, ep_num=None)
        self.assertTrue(cat[0]["renderable"])
        self.assertIsNone(cat[0]["unsupported"])
        self.assertFalse(cat[1]["renderable"])
        self.assertIn('begin', cat[1]["unsupported"])
        self.assertFalse(cat[2]["renderable"])

    def test_preflight_choice_seeded_cache(self):
        import json
        cache = os.path.join(os.path.dirname(F.__file__), "scratch",
                             "ep997_equations_v2.json")
        entries = [
            {"section": "s", "text": "good",
             "norm": "underbrace probe equation alpha",
             "tex": r'\underbrace{a + b}_{\text{Sum}} = c'},
            {"section": "s", "text": "bad",
             "norm": "broken env probe equation beta",
             "tex": BAD_BEGIN},
        ]
        with open(cache, "w", encoding="utf-8") as f:
            json.dump(entries, f)
        try:
            self.assertIsNone(F.preflight_formula_choice("997", 0))
            refusal = F.preflight_formula_choice("997", 1)
            self.assertIsNotNone(refusal)
            self.assertIn('begin', refusal)
            oob = F.preflight_formula_choice("997", 9)
            self.assertIn('out of range', oob)
        finally:
            os.unlink(cache)


if __name__ == "__main__":
    unittest.main()
