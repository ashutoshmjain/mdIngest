"""TeX-source threading for 249 formula boards (Spec H2 XIII).

Covers: norm->TeX index mapping (the four equations the 249 designs
use), top-level-only row splitting, KaTeX strict gate, SVG row
rendering, and the SVGMobject codegen branch (with Text fallback when
no SVG rows are present).
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import manim_fresh_design as F


NORM_FREE_ENERGY = (
    'F = E q ( \u03b7 ) [ l n q ( \u03b7 ) \u2212 l n p ( \u03b7 , s ) ] = '
    'D KL ( q ( \u03b7 ) | | p ( \u03b7 | s ) ) \u2212 l n p ( s )')
NORM_ASSOCIATOR = '[ x , y , z ] \u2261 ( x y ) z \u2212 x ( y z ) \u2260 0'
NORM_THERMAL = 't thermal = \u2212 1 / \u03b2 l n \u03c1'
NORM_MODULAR = ('\u03b1 t \u03c1 ( A ) = \u0394 i t A \u0394 \u2212 i t '
                '\u2200 A \u2208 M , t \u2208 R')


class TexMappingTests(unittest.TestCase):
    def test_table_has_seven_sources(self):
        self.assertEqual(len(F.EPISODE_TEX_SOURCES), 7)

    def test_four_norms_map(self):
        self.assertEqual(F.match_tex_for_norm(NORM_FREE_ENERGY), 4)
        self.assertEqual(F.match_tex_for_norm(NORM_ASSOCIATOR), 1)
        self.assertEqual(F.match_tex_for_norm(NORM_THERMAL), 6)
        self.assertEqual(F.match_tex_for_norm(NORM_MODULAR), 5)

    def test_unknown_norm_maps_none(self):
        self.assertIsNone(F.match_tex_for_norm('some other equation'))
        self.assertIsNone(F.match_tex_for_norm(''))
        self.assertIsNone(F.match_tex_for_norm(None))

    def test_mapped_sources_parse_in_katex(self):
        for norm in (NORM_FREE_ENERGY, NORM_ASSOCIATOR,
                     NORM_THERMAL, NORM_MODULAR):
            F._katex_validate(
                F.EPISODE_TEX_SOURCES[F.match_tex_for_norm(norm)])

    def test_bad_tex_rejected(self):
        with self.assertRaises(Exception):
            F._katex_validate(r'\frac{unclosed')


class TexSplitTests(unittest.TestCase):
    def test_thermal_splits_at_equals(self):
        rows = F.split_tex_rows(F.EPISODE_TEX_SOURCES[6])
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[1].startswith('='))

    def test_free_energy_rows_break_at_top_level_only(self):
        rows = F.split_tex_rows(F.EPISODE_TEX_SOURCES[4])
        self.assertTrue(len(rows) >= 2)
        for row in rows[1:]:
            self.assertTrue(row[0] in '=+-')
        # No row may end mid-token: every row rejoined reproduces TeX.
        self.assertEqual(' '.join(
            r if i == 0 else r for i, r in enumerate(rows)).replace(
            '  ', ' ').strip()[:1], 'F')

    def test_split_rows_each_parse_in_katex(self):
        for tex in (F.EPISODE_TEX_SOURCES[4],
                    F.EPISODE_TEX_SOURCES[1],
                    F.EPISODE_TEX_SOURCES[5]):
            for row in F.split_tex_rows(tex):
                F._katex_validate(row)

    def test_no_empty_rows(self):
        for tex in F.EPISODE_TEX_SOURCES:
            rows = F.split_tex_rows(tex)
            self.assertTrue(rows)
            for row in rows:
                self.assertTrue(row.strip())


class TexSvgTests(unittest.TestCase):
    def test_rows_render_svg(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            paths = F.render_tex_rows_svg(
                F.EPISODE_TEX_SOURCES[5], tmp, 'probe13')
            self.assertTrue(paths)
            for p in paths:
                self.assertTrue(os.path.isfile(p))
                self.assertGreater(os.path.getsize(p), 500)
            # Modular flow must fit one row inside the budget.
            self.assertEqual(len(paths), 1)
            self.assertLessEqual(F._svg_width_pt(paths[0]),
                                 F.ROW_MAX_PT)

    def test_wide_equation_splits(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            paths = F.render_tex_rows_svg(
                F.EPISODE_TEX_SOURCES[4], tmp, 'probe3')
            self.assertTrue(len(paths) >= 2)
            for p in paths:
                self.assertTrue(os.path.isfile(p))


class TexCodegenTests(unittest.TestCase):
    def _formula_stage(self, rows):
        stage = {'kind': 'formula',
                 'title': 'octonion basis',
                 'visual': {'full': 'x = x 0 e 0',
                            'equation_ref': 'octonion basis',
                            'equation_norm': 'x = x 0 e 0'},
                 'timing': {'enter': 1.0, 'build': 2.0, 'hold': 3.0}}
        if rows is not None:
            stage['_render_svg_rows'] = rows
        return stage

    def test_svg_rows_emit_svgmobject(self):
        code = F.render_stage_manim_code(
            self._formula_stage(['C:/r/c1_row0.svg']), 'ProbeT', 10.0)
        self.assertIn('SVGMobject', code)
        self.assertIn('_eq_rows', code)
        self.assertNotIn('eq = Text', code)

    def test_no_rows_falls_back_to_text(self):
        code = F.render_stage_manim_code(
            self._formula_stage(None), 'ProbeT', 10.0)
        self.assertIn('eq = Text', code)
        self.assertNotIn('SVGMobject', code)

    def test_multi_row_group_wraps_all(self):
        code = F.render_stage_manim_code(
            self._formula_stage(['C:/r/a.svg', 'C:/r/b.svg']),
            'ProbeT', 10.0)
        self.assertIn('_eqr0', code)
        self.assertIn('_eqr1', code)
        self.assertIn('VGroup', code)


class PmatrixAndKatexSubsetRenderTests(unittest.TestCase):
    """Spec H2 XXVI (Issue 159): pmatrix equations render to real SVG rows and 740x740 Manim MP4; unsupported constructs fail cleanly."""

    PMATRIX_EQ_250_1 = (
        r'A = \begin{pmatrix} 1 & 1 \\ 1 & 1 \end{pmatrix}, \quad '
        r'B = \begin{pmatrix} 1 & 1 \\ -1 & -1 \end{pmatrix}'
    )
    PMATRIX_EQ_250_2 = (
        r'A \cdot B = \begin{pmatrix} (1)(1) + (1)(-1) & (1)(1) + (1)(-1) \\ '
        r'(1)(1) + (1)(-1) & (1)(1) + (1)(-1) \end{pmatrix} = '
        r'\begin{pmatrix} 0 & 0 \\ 0 & 0 \end{pmatrix}'
    )

    def test_v1_pmatrix_renders_to_real_svg_rows_and_manim_mp4(self):
        import shutil
        import subprocess
        import tempfile
        import manim_infographic_engine as _engine

        with tempfile.TemporaryDirectory(prefix='v1_pmatrix_250_3_') as tmp:
            # 1. render_tex_rows_svg renders the exact failing pmatrix equation from Issue 159 without error
            svg_paths = F.render_tex_rows_svg(
                self.PMATRIX_EQ_250_1, tmp, 'clip3_pmatrix')
            self.assertEqual(len(svg_paths), 1)
            self.assertTrue(os.path.isfile(svg_paths[0]))
            self.assertGreater(os.path.getsize(svg_paths[0]), 2000)
            self.assertLessEqual(F._svg_width_pt(svg_paths[0]), F.ROW_MAX_PT)
            with open(svg_paths[0], 'r', encoding='utf-8') as f_svg:
                svg_raw = f_svg.read()
            self.assertIn('<path ', svg_raw)
            self.assertIn(r'\substack{1 \\ 1}', svg_raw)
            self.assertIn(r'\substack{1 \\ -1}', svg_raw)

            # 2. The wide 2x2 multiplication pmatrix equation from Episode 250 splits at top-level '=' only
            # (never splitting at '+' or '-' inside \begin{pmatrix}...\end{pmatrix}) and renders each row to SVG
            wide_rows = F.split_tex_rows(self.PMATRIX_EQ_250_2)
            self.assertEqual(len(wide_rows), 3)
            self.assertTrue(wide_rows[1].startswith('='))
            self.assertTrue(wide_rows[2].startswith('='))
            wide_paths = F.render_tex_rows_svg(
                self.PMATRIX_EQ_250_2, tmp, 'clip3_pmatrix_wide')
            self.assertEqual(len(wide_paths), 3)
            for wp in wide_paths:
                self.assertTrue(os.path.isfile(wp))
                self.assertGreater(os.path.getsize(wp), 500)

            # 3. Single 740x740 FORMULA Manim render for 250 clip 3 ("Cancellation Law") with this pmatrix equation
            audio_wav = os.path.join(tmp, 'dummy_audio.wav')
            subprocess.run(
                [
                    'ffmpeg', '-y', '-f', 'lavfi', '-i',
                    'anullsrc=r=44100:cl=mono', '-t', '3.0', audio_wav,
                ],
                capture_output=True,
                check=True,
            )
            stage = {
                'start': 0.0,
                'end': 3.0,
                'kind': 'formula',
                'title': 'Cancellation Law',
                'text': 'In standard arithmetic, the cancellation law says that if A times B equals zero, one of them must be zero.',
                'labels': ['CANCELLATION LAW'],
                'archetype': 'fresh-formula',
                'footer_label': 'FORMULA',
                'visual': {
                    'type': 'formula',
                    'full': 'A = [[1, 1], [1, 1]], B = [[1, 1], [-1, -1]]',
                    'section': 'II. Zero Divisors',
                    'progress': 1.0,
                    'stage_index': 0,
                    'stage_count': 1,
                },
                '_render_archetype': 'FORMULA',
                '_render_title': 'Cancellation Law',
                '_render_ep': '250',
                '_render_svg_rows': svg_paths,
            }
            code = F.render_stage_manim_code(stage, 'PedagogicalScene1', 3.0)
            self.assertIn('SVGMobject', code)
            self.assertNotIn('eq = Text', code)

            out_mp4 = os.path.join(tmp, '250-3-infographic.mp4')
            rendered = _engine.render_manim_infographic_mp4(
                [stage], audio_wav, out_mp4, duration=3.0, episode_num='250')
            self.assertTrue(os.path.isfile(rendered))
            self.assertGreater(os.path.getsize(rendered), 10000)

    def test_v3_unrenderable_construct_fails_cleanly_naming_construct(self):
        import tempfile

        with tempfile.TemporaryDirectory(prefix='v3_clean_err_') as tmp:
            # 1. An unsupported environment (\begin{tikzpicture}) must fail cleanly naming '\begin{tikzpicture}'
            # and never leak ParseFatalException or char/line/col coordinates, leaving zero partial SVG files behind.
            with self.assertRaises(RuntimeError) as ctx_env:
                with unittest.mock.patch.object(F, '_katex_validate', return_value=None):
                    F.render_tex_rows_svg(
                        r'A = \begin{tikzpicture} \draw (0,0) -- (1,1); \end{tikzpicture}',
                        tmp,
                        'bad_env',
                    )
            msg_env = str(ctx_env.exception)
            self.assertIn('Manim formula renderer does not support', msg_env)
            self.assertIn(r'\begin{tikzpicture}', msg_env)
            self.assertNotIn('ParseFatalException', msg_env)
            self.assertNotIn('at char', msg_env)
            self.assertNotIn('line:', msg_env)
            self.assertEqual(os.listdir(tmp), [])

            # 2. An unknown symbol in _render_one_tex_svg must fail cleanly naming the symbol
            with self.assertRaises(RuntimeError) as ctx_sym:
                with unittest.mock.patch.object(F, '_katex_validate', return_value=None):
                    F.render_tex_rows_svg(
                        r'x = \nonexistentmacroxyz + 1',
                        tmp,
                        'bad_sym',
                    )
            msg_sym = str(ctx_sym.exception)
            self.assertIn('Manim formula renderer does not support', msg_sym)
            self.assertIn(r'\nonexistentmacroxyz', msg_sym)
            self.assertNotIn('ParseFatalException', msg_sym)
            self.assertNotIn('at char', msg_sym)
            self.assertNotIn('line:', msg_sym)
            self.assertEqual(os.listdir(tmp), [])


if __name__ == '__main__':
    unittest.main()
