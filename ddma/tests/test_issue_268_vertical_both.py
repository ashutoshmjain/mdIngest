"""Issue 268 — vertical longform + Render Both.

Pins: 1080x1920 full-bleed stack geometry; strip ASS is ditto the Cutroom
Mosaic ribbon (same styles/assets/animation, recentered); vertical TOC
codegen draws rows only from the same storyboard stages; vertical refuses
non-TOC designs (never substitutes); one Render Both button; endpoint +
retry shapes; outcome rank keeps both formats.
"""
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import spec_h2_composite_assembler as H2  # noqa: E402
import manim_fresh_design as F  # noqa: E402


def _toc_stage(items, visible, bright, start=0.0, end=10.0, title="T"):
    return {"start": start, "end": end, "kind": "toc", "title": title,
            "text": " ".join(items),
            "visual": {"type": "toc", "title": title, "items": list(items),
                       "toc_visible": visible, "toc_bright": bright,
                       "reveal_times": [start] * len(items)}}


class TestIssue268VerticalLayout(unittest.TestCase):
    def test_frame_contract_exact_stack(self):
        # Issue 281: strip 250-370 compressed, square mosaic 390-1110,
        # TOC box 1110-1498 (rows end above the 22% notch at y=1498).
        self.assertEqual((H2.VERT_W, H2.VERT_H), (1080, 1920))
        self.assertEqual(H2.VERT_STRIP_Y0, 250)
        self.assertEqual(H2.VERT_STRIP_H, 120)
        self.assertEqual((H2.VERT_MOS_X, H2.VERT_MOS_Y,
                          H2.VERT_MOS_W, H2.VERT_MOS_H), (180, 390, 720, 720))
        self.assertEqual((H2.VERT_MANIM_Y, H2.VERT_MANIM_H), (1110, 388))
        self.assertEqual(H2.VERT_STRIP_Y0 + H2.VERT_STRIP_H + H2.VERT_MOS_GAP,
                         H2.VERT_MOS_Y)
        self.assertEqual(H2.VERT_MOS_Y + H2.VERT_MOS_H, H2.VERT_MANIM_Y)
        self.assertEqual(H2.VERT_MANIM_Y + H2.VERT_MANIM_H, 1498)
        self.assertEqual(H2.VERT_STRIP_RIBBON_Y, 308)
        self.assertEqual(H2.VERTICAL_SIDECAR_VERSION, 3)

    def test_filter_graph_boxes_and_audio(self):
        filt = H2.vertical_segment_filter()
        self.assertIn("s=1080x1920", filt)
        self.assertIn("scale=720:720", filt)
        self.assertNotIn("crop=1080:", filt)
        self.assertIn("overlay=180:390", filt)
        self.assertIn("overlay=0:1110", filt)
        self.assertIn("subtitles=", filt)
        self.assertNotIn("karaoke", filt.lower())
        self.assertNotIn("drawtext", filt)

    def test_build_cmd_maps_run_audio_and_cuts(self):
        sidecar = Path(os.environ.get("TEMP", ".")) / "i268-vf-test.txt"
        argv = H2.build_vertical_segment_cmd("run.mp4", "toc.mp4",
                                             "strip.ass", 75.5, "out.mp4",
                                             sidecar)
        self.assertEqual(argv[0], "ffmpeg")
        self.assertIn("run.mp4", argv)
        self.assertIn("toc.mp4", argv)
        self.assertIn("0:a?", argv)
        self.assertIn("75.5", argv)
        self.assertTrue(sidecar.exists())
        self.assertIn("overlay=0:1110", sidecar.read_text(encoding="utf-8"))

    def test_vertical_paths_never_clobber_horizontal(self):
        v = str(H2.canonical_clip_vertical_path("DD", "252", 10))
        self.assertTrue(v.endswith("252-10-vertical.mp4"))
        self.assertNotIn("segment", v)


class TestIssue268StripDitto(unittest.TestCase):
    def _ass(self):
        return H2.vertical_strip_ass_text(10.0)

    def test_styles_match_cutroom_mosaic(self):
        ddma_src = (REPO_ROOT / "ddma" / "ddma.py").read_text(encoding="utf-8")
        for style_line in (
            "Style: HostRibbon,Arial,17,&H00CBD5E1,&H00CBD5E1,&H00000000,&H00000000,1,0,0,0,100,100,2.5,0,1,0,0,5,40,40,60,1",
            "Style: MicShape,Arial,18,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,40,40,60,1",
        ):
            self.assertIn(style_line, ddma_src)
            self.assertIn(style_line, self._ass())

    def test_same_nodes_recentered_no_captions(self):
        a = self._ass()
        self.assertIn("PlayResX: 1080", a)
        self.assertIn("PlayResY: 1920", a)
        for x in ("pos(420,", "pos(660,", "pos(540,", "pos(475,", "pos(605,"):
            self.assertIn(x, a)
        self.assertIn("pos(420,308)", a)  # Issue 281: ribbon recentered in the compressed 120 strip
        self.assertIn("SATOSHA", a)
        self.assertIn("SATOSHI", a)
        self.assertNotIn("Style: Caption", a)
        self.assertNotIn("Style: Footer", a)
        self.assertNotIn("INSTRUCTION", a)

    def test_mic_blink_matches_mosaic(self):
        a = self._ass()
        self.assertIn("\\c&H00FFFFFF&\\p1}", a)
        self.assertIn("\\c&H00334155&\\p1}", a)
        ddma_src = (REPO_ROOT / "ddma" / "ddma.py").read_text(encoding="utf-8")
        for frag in ("t_curr + 0.48", "t_curr + period", "period = 0.8",
                     "m -10 -24 b -10 -32 10 -32 10 -24"):
            self.assertIn(frag, ddma_src)
        self.assertIn("m -10 -24 b -10 -32 10 -32 10 -24", a)


class TestIssue268VerticalTocCodegen(unittest.TestCase):
    def test_rows_only_no_chrome(self):
        st = _toc_stage(["Alpha Row", "Beta Row"], 2, 1)
        code = F.render_stage_manim_code_vertical_toc(st, "VProbe", 10.0)
        compile(code, "<vtoc>", "exec")
        self.assertIn("Alpha Row", code)
        self.assertIn("Beta Row", code)
        self.assertIn("_vtoc_1", code)
        self.assertIn("scale_to_fit_width(7.0)", code)
        # Issue 278: translucent wash BEHIND the active row's white text.
        self.assertIn("Rectangle(width=_vtoc_hw", code)
        self.assertIn(F.TOC_HIGHLIGHT_COLOR, code)
        self.assertIn("fill_opacity=%s" % F.TOC_HIGHLIGHT_OPACITY, code)
        self.assertLess(F.VERT_TOC_HIGHLIGHT_H, F.VERT_TOC_ROW_STEP)
        self.assertNotIn('"#000000"', code)
        self.assertLess(code.index("self.add(_vtoc_hl)"),
                        code.index("FadeIn(VGroup("))
        for banned in ("_chrome_bottom", "deepDive podcast", "TOC footer",
                       "_sent", "FadeIn(_sent", "karaoke", '"TOC"',
                       "SurroundingRectangle("):
            self.assertNotIn(banned, code)

    def test_rows_fixed_positions_in_frame(self):
        st = _toc_stage(["R%d" % i for i in range(6)], 6, 5)
        code = F.render_stage_manim_code_vertical_toc(st, "VProbe", 10.0)
        ys = [float(y) for y in re.findall(r"move_to\(\[0, (-?\d+\.\d+), 0\]\)", code)]
        self.assertEqual(len(ys), 6)
        half_h = (float(F.VERT_TOC_H) / 1080.0 * 8.0) / 2.0
        for y in ys:
            self.assertLess(abs(y), half_h)
        self.assertEqual(ys, sorted(ys, reverse=True))
        self.assertLess(ys[0] - ys[-1], 2 * half_h)

    def test_all_rows_visible_with_wash_behind(self):
        # Issue 278: every stage scene shows ALL rows from its first frame,
        # ALL in white; the translucent wash sits BEHIND the stage's active
        # item text (bright=0 -> row 0, bright=1 -> row 1).
        early = F.render_stage_manim_code_vertical_toc(
            _toc_stage(["One", "Two"], 1, 0), "VProbe", 10.0)
        late = F.render_stage_manim_code_vertical_toc(
            _toc_stage(["One", "Two"], 2, 1), "VProbe", 10.0)
        compile(early, "<vtoc>", "exec")
        compile(late, "<vtoc>", "exec")
        for code in (early, late):
            self.assertIn("One", code)
            self.assertIn("Two", code)
            self.assertIn("_vtoc_hl", code)
            self.assertIn("Rectangle(width=_vtoc_hw", code)
            self.assertNotIn('"#000000"', code)
            self.assertIn('color="#FFFFFF"', code)
            self.assertLess(code.index("self.add(_vtoc_hl)"),
                            code.index("FadeIn(VGroup("))
        self.assertIn(".move_to(_vtoc_0.get_center())", early)
        self.assertIn(".move_to(_vtoc_1.get_center())", late)
        # past rows dimmed, future rows normal
        self.assertIn('color="#888888"', late)
        self.assertIn('color="#FFFFFF"', early)

    def test_vertical_header_geometry(self):
        import manim_infographic_engine as E
        self.assertIn("config.pixel_width = 1080", E.MANIM_VERTICAL_TOC_HEADER)
        self.assertIn("config.pixel_height = 388", E.MANIM_VERTICAL_TOC_HEADER)
        self.assertIn("config.frame_width = 8.0", E.MANIM_VERTICAL_TOC_HEADER)
        self.assertIn(F.MOSAIC_MATCH_BG, E.MANIM_VERTICAL_TOC_HEADER)


class TestIssue268Refusals(unittest.TestCase):
    def _sb(self, kind):
        return {"design": {"kind": kind, "title": "T",
                           "toc_items": ["A", "B"]},
                "stages": [{"start": 0.0, "end": 5.0, "kind": kind,
                             "title": "T", "text": "A B",
                             "visual": {"type": kind}}]}

    def test_vertical_needs_toc(self):
        with self.assertRaises(H2.VerticalUnsupported):
            H2.ensure_vertical_toc("252", {"num": 14}, self._sb("diagram"),
                                   10.0, str(REPO_ROOT / "ddma"))

    def test_merge_vertical_needs_toc_before_render(self):
        import tempfile
        hub = Path(tempfile.mkdtemp(prefix="i268hub_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(str(hub),
                                                            ignore_errors=True))
        run = hub / "episodes" / "252" / "252-14-mosaic-deadbeef.mp4"
        run.parent.mkdir(parents=True, exist_ok=True)
        p = subprocess.run(["ffmpeg", "-y", "-v", "error",
                            "-f", "lavfi", "-i", "color=c=black:s=1080x1080:r=30:d=1",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(run)],
                           capture_output=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr.decode()[-500:])
        clip = {"num": 14, "mosaic_run_id": "deadbeef",
                "segments": []}
        with self.assertRaises(H2.VerticalUnsupported):
            H2.merge_clip_vertical("252", clip, 15, str(REPO_ROOT / "ddma"),
                                    str(hub), storyboard=self._sb("anchor"))

    def test_merge_vertical_waits_for_mosaic(self):
        clip = {"num": 14, "segments": []}
        out = H2.merge_clip_vertical("252", clip, 15,
                                     str(REPO_ROOT / "ddma"), None,
                                     storyboard=self._sb("toc"))
        self.assertEqual(out["status"], "waiting_for_mosaic")
        self.assertEqual(out["format"], "vertical")


class TestIssue268Wiring(unittest.TestCase):
    def test_render_both_routes_present(self):
        src = (REPO_ROOT / "ddma" / "beats_server.py").read_text(
            encoding="utf-8")
        self.assertIn('path == "/api/beats/render_both"', src)
        self.assertIn('path == "/api/beats/render_both_status"', src)
        self.assertIn("H2_RENDER_FORMATS", src)
        self.assertIn("_h2_merge_clip_vertical_after_design", src)

    def test_outcome_rank_keeps_both_formats(self):
        import beats_server as B
        self.assertEqual(B._h2_merge_outcome_rank({"status": "merged"}), 3)
        self.assertEqual(B._h2_merge_outcome_rank({"status": "failed"}), 2)
        self.assertEqual(B._h2_merge_outcome_rank({"status": "merged",
                                                  "vertical_status": "vertical_failed"}), 3)
        self.assertEqual(B._h2_merge_outcome_rank({"vertical_status": "vertical_done"}), 3)
        self.assertEqual(B._h2_merge_outcome_rank({"vertical_status": "vertical_failed"}), 2)
        self.assertEqual(B._h2_merge_outcome_rank({}), 1)

    def test_single_pipeline_button(self):
        # Issue 272 supersedes the 268/271 buttons: ONE button above the
        # configurator, "Design + Render + Merge both formats". The old
        # Design-this-clip / Re-render-both / Re-merge buttons are gone;
        # triggerRenderBoth stays as the internal phase-2 step (POST-only).
        html = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")
        self.assertEqual(html.count('id="btn-design-render-merge"'), 1)
        self.assertIn("Design + Render + Merge both formats", html)
        self.assertNotIn('id="btn-render-both"', html)
        self.assertNotIn('id="btn-design-this-clip"', html)
        self.assertNotIn('id="btn-merge-this-clip"', html)
        self.assertNotIn("btn-rerender-manim", html)
        self.assertNotIn("renderBothRetryFormats", html)
        self.assertIn("function designRenderMerge(", html)
        self.assertIn("function triggerRenderBoth(", html)
        self.assertNotIn("function rerenderBothFormats(", html)
        self.assertNotIn("function pollRenderBothStatus(", html)
        self.assertNotIn("function renderRenderBothStatus(", html)
        for other in ("btn-render-horizontal", "btn-render-vertical",
                      "Render Horizontal", "Render Vertical"):
            self.assertNotIn(other, html)

    def test_rerender_always_means_both_formats(self):
        # Issue 271 replaces test_retry_rule_only_failed_format, and Issue
        # 272 folds the flow into designRenderMerge: the combined flow posts
        # both formats, never a failed-only subset.
        html = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")
        flow = html.split("async function designRenderMerge", 1)[1][:3000]
        self.assertIn("['horizontal', 'vertical']", flow)
        self.assertIn("triggerRenderBoth", flow)


if __name__ == "__main__":
    unittest.main()
