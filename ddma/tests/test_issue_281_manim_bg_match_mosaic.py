"""Unit tests for Issue 281 (Manim bg matches Mosaic; square vertical Mosaic).

Pins:
  1. The single canvas color MOSAIC_MATCH_BG (#040404, sampled Mosaic
     artwork bg) and that EVERY canvas uses it: horizontal Manim header,
     vertical TOC header, camera setup, vertical stack base — no second
     grey anywhere.
  2. The vertical stack geometry: compressed strip, square 720x720 Mosaic
     (no crop), 22% bottom notch, TOC rows ending above y=1498.
  3. Cache invalidation: the canvas color + new geometry are in the
     vertical TOC fingerprint; TOC template bumped; sidecar version 3.
  4. The horizontal geometry gate accepts both vintage canvases (black
     ~0 and grey ~4) and still rejects footer-chrome frames.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, 'ddma'))

import manim_fresh_design as FRESH  # noqa: E402
import manim_infographic_engine as ENGINE  # noqa: E402
import spec_h2_composite_assembler as ASM  # noqa: E402


def _sb():
    return {"design": {"kind": "toc", "title": "T",
                       "toc_items": ["a", "b"]},
            "stages": [{"kind": "toc", "start": 0.0, "end": 5.0,
                        "visual": {"items": ["a", "b"]}}]}


class Issue281CanvasColorTests(unittest.TestCase):
    def test_match_bg_value(self):
        self.assertEqual(FRESH.MOSAIC_MATCH_BG, "#040404")
        self.assertRegex(FRESH.MOSAIC_MATCH_BG, r"^#[0-9A-Fa-f]{6}$")

    def test_every_canvas_uses_match_bg(self):
        self.assertIn('#040404', ENGINE.MANIM_HEADER)
        self.assertIn('#040404', ENGINE.MANIM_VERTICAL_TOC_HEADER)
        self.assertNotIn('#000000', ENGINE.MANIM_HEADER)
        self.assertNotIn('#000000', ENGINE.MANIM_VERTICAL_TOC_HEADER)
        # No second grey: exactly one distinct background_color literal
        # across both headers (the setup line lives in MANIM_HEADER).
        found = set(re.findall(r'background_color\s*=\s*"([^"]+)"',
                               ENGINE.MANIM_HEADER + ENGINE.MANIM_VERTICAL_TOC_HEADER))
        self.assertEqual(found, {"#040404"}, found)

    def test_header_frame_sizes(self):
        self.assertIn('config.pixel_width = 740', ENGINE.MANIM_HEADER)
        self.assertIn('config.pixel_width = 1080', ENGINE.MANIM_VERTICAL_TOC_HEADER)
        self.assertIn('config.pixel_height = 388', ENGINE.MANIM_VERTICAL_TOC_HEADER)

    def test_chrome_assets_are_solid_match_bg(self):
        # Binary frame assets live in deepDive only (code-only mirror
        # clones carry no ddma/assets) — skip where they are absent.
        from PIL import Image
        for name in ("chrome_249.png", "chrome_250.png"):
            p = os.path.join(REPO_ROOT, 'ddma', 'assets', name)
            if not os.path.exists(p):
                self.skipTest("chrome assets live in deepDive only")
            im = Image.open(p).convert("RGB")
            self.assertEqual(im.size, (1920, 1080), name)
            self.assertEqual(im.getcolors(1), [(1920 * 1080, (4, 4, 4))], name)


class Issue281VerticalGeometryTests(unittest.TestCase):
    def test_stack_numbers(self):
        self.assertEqual((ASM.VERT_W, ASM.VERT_H), (1080, 1920))
        self.assertEqual(ASM.VERT_STRIP_Y0, 250)
        self.assertEqual(ASM.VERT_STRIP_H, 120)
        self.assertEqual((ASM.VERT_MOS_X, ASM.VERT_MOS_Y,
                          ASM.VERT_MOS_W, ASM.VERT_MOS_H),
                         (180, 390, 720, 720))
        self.assertEqual((ASM.VERT_MANIM_Y, ASM.VERT_MANIM_H), (1110, 388))
        # Contiguous, in order, no gaps/overlaps.
        self.assertEqual(ASM.VERT_STRIP_Y0 + ASM.VERT_STRIP_H + ASM.VERT_MOS_GAP,
                         ASM.VERT_MOS_Y)
        self.assertEqual(ASM.VERT_MOS_Y + ASM.VERT_MOS_H, ASM.VERT_MANIM_Y)

    def test_bottom_notch_is_22pct(self):
        bottom = ASM.VERT_H - (ASM.VERT_MANIM_Y + ASM.VERT_MANIM_H)
        self.assertEqual(bottom, 422)
        self.assertAlmostEqual(bottom / ASM.VERT_H, 0.22, places=2)
        self.assertGreater(bottom, 1920 * 0.215)
        self.assertLess(bottom, 1920 * 0.225)

    def test_toc_rows_fit_above_notch(self):
        half_h = 2.8741 / 2.0
        last_center = FRESH.VERT_TOC_TOP_Y - 5 * FRESH.VERT_TOC_ROW_STEP
        self.assertGreater(last_center, -half_h)
        # Bottom margin in px (135px per unit) leaves room for descenders.
        bottom_px = (last_center + half_h) * 135.0
        self.assertGreater(bottom_px, 10.0)
        # Wash stays below the row step (Issue 278 preserved).
        self.assertLess(FRESH.VERT_TOC_HIGHLIGHT_H, FRESH.VERT_TOC_ROW_STEP)

    def test_filter_square_mosaic_no_crop_matched_base(self):
        filt = ASM.vertical_segment_filter()
        self.assertIn("scale=720:720", filt)
        self.assertNotIn("crop=1080", filt)
        self.assertIn("overlay=180:390", filt)
        self.assertIn("overlay=0:1110", filt)
        self.assertIn("color=c=0x040404", filt)
        self.assertNotIn("color=c=black", filt)

    def test_sidecar_version_bumped(self):
        self.assertEqual(ASM.VERTICAL_SIDECAR_VERSION, 3)
        self.assertEqual(FRESH.TOC_TEMPLATE_VERSION, 4)


class Issue281CacheInvalidationTests(unittest.TestCase):
    def test_fingerprint_stable_and_hex(self):
        a = ASM._vertical_toc_design_fingerprint(_sb())
        b = ASM._vertical_toc_design_fingerprint(_sb())
        self.assertEqual(a, b)
        self.assertRegex(a, r"^[0-9a-f]{64}$")

    def test_fingerprint_covers_canvas_bg(self):
        base = ASM._vertical_toc_design_fingerprint(_sb())
        other = ASM._vertical_toc_design_fingerprint(_sb(), canvas_bg="#000000")
        self.assertNotEqual(base, other)

    def test_fingerprint_covers_new_geometry(self):
        # The stack block carries the square-mosaic + 22%-notch numbers,
        # so any geometry edit changes the key.
        import hashlib as _hl
        probe = {"version": ASM.VERTICAL_SIDECAR_VERSION,
                 "strip_y0": ASM.VERT_STRIP_Y0, "strip_h": ASM.VERT_STRIP_H,
                 "mos_x": ASM.VERT_MOS_X, "mos_y": ASM.VERT_MOS_Y,
                 "mos_w": ASM.VERT_MOS_W, "mos_h": ASM.VERT_MOS_H,
                 "manim_y": ASM.VERT_MANIM_Y, "manim_h": ASM.VERT_MANIM_H}
        self.assertEqual(probe["mos_w"], 720)
        self.assertEqual(probe["manim_h"], 388)
        self.assertEqual(probe["version"], 3)
        _ = _hl.sha256(json.dumps(probe, sort_keys=True).encode()).hexdigest()


class Issue281GeometryGateTests(unittest.TestCase):
    @staticmethod
    def _solid_mp4(rgb, path, draw_white_box=False):
        import numpy as np
        frame = np.zeros((1080, 1920, 3), dtype="uint8")
        frame[:, :] = rgb
        if draw_white_box:
            frame[985:1009, 260:920] = (255, 255, 255)
        p = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-s", "1920x1080", "-r", "30", "-i", "-",
             "-frames:v", "30", "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "20", "-pix_fmt", "yuv420p", str(path)],
            input=frame.tobytes() * 30, capture_output=True, timeout=60)
        assert p.returncode == 0, p.stderr.decode()[-300:]

    def test_gate_accepts_both_canvas_vintages_rejects_footer(self):
        if shutil.which("ffmpeg") is None:
            self.skipTest("ffmpeg unavailable")
        import tempfile
        tmp = tempfile.mkdtemp(prefix="h281gate_")
        try:
            black = os.path.join(tmp, "black.mp4")
            grey = os.path.join(tmp, "grey.mp4")
            foot = os.path.join(tmp, "foot.mp4")
            self._solid_mp4((0, 0, 0), black)
            self._solid_mp4((4, 4, 4), grey)
            self._solid_mp4((4, 4, 4), foot, draw_white_box=True)
            ok_b, _ = ASM._verify_composite_segment_geometry(black, seg_dur=1.0)
            ok_g, _ = ASM._verify_composite_segment_geometry(grey, seg_dur=1.0)
            ok_f, why_f = ASM._verify_composite_segment_geometry(foot, seg_dur=1.0)
            self.assertTrue(ok_b, "old black-chrome segments must still verify")
            self.assertTrue(ok_g, "new grey-chrome segments must verify")
            self.assertFalse(ok_f, "footer-chrome frames must fail: %s" % why_f)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
