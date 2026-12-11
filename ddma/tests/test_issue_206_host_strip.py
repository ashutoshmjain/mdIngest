"""Issues 206/207: horizontal host strip copies the vertical-clip ribbon.

Pins the regenerated strip_249.mp4 / strip_250.mp4 geometry:
- 1920x120, ~3.0s loop (same container contract the segment filter
  stream-loops);
- Issue 207: the EXACT vertical Yeti mic (ASS path from ddma/ddma.py
  write_exact_ass, ported control-point for control-point): filled
  capsule + cradle + stand, stand-base bottom on the name cap-bottom
  line, extending upward — no circle-outline substitute;
- Issue 207: vertical blink cadence (period 0.8s: ON 0.48s perfect
  white, OFF 0.32s dim RGB(85,65,51));
- Issue 206 (unchanged): names at x=590/1330, short dim connector
  dashes between mic and each name, black background.

Skipped when the episode asset is absent (mdIngest carries no assets/).
"""
import os
import subprocess
import unittest

DDMA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DIM_MEAN = (85.0, 65.0, 51.0)  # vertical blink off-state (ASS BGR 334155)


def _probe(path):
    p = subprocess.run(
        ["ffprobe", "-hide_banner", "-loglevel", "error",
         "-select_streams", "v:0",
         "-show_entries", "stream=width,height,avg_frame_rate,duration",
         "-of", "default=noprint_wrappers=1", path],
        capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("ffprobe failed for %s" % path)
    out = {}
    for ln in p.stdout.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _frame(path, ss=0.2):
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        png = tf.name
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-ss", str(ss), "-i", path, "-frames:v", "1", png],
        capture_output=True, check=True)
    try:
        from PIL import Image
        import numpy as np
        return np.array(Image.open(png).convert("RGB")).astype(int)
    finally:
        try:
            os.remove(png)
        except OSError:
            pass


def _lit_rows(gray, x0, x1, thresh=40):
    import numpy as np
    band = gray[:, x0:x1]
    rows = np.where((band > thresh).any(axis=1))[0]
    return (int(rows.min()), int(rows.max())) if len(rows) else None


class StripGeometry(unittest.TestCase):
    STRIPS = ("strip_249.mp4", "strip_250.mp4")

    def _asset(self, name):
        return os.path.join(DDMA_DIR, "assets", name)

    def test_container_contract(self):
        for name in self.STRIPS:
            with self.subTest(strip=name):
                p = self._asset(name)
                if not os.path.exists(p):
                    self.skipTest("no %s (assets live in deepDive only)" % name)
                info = _probe(p)
                self.assertEqual(int(info["width"]), 1920)
                self.assertEqual(int(info["height"]), 120)
                self.assertAlmostEqual(float(info["duration"]), 3.0, places=1)

    def test_yeti_baseline_names_connectors(self):
        import numpy as np
        for name in self.STRIPS:
            with self.subTest(strip=name):
                p = self._asset(name)
                if not os.path.exists(p):
                    self.skipTest("no %s (assets live in deepDive only)" % name)
                img = _frame(p, ss=0.2)  # blink ON phase
                g = img.max(axis=2)
                names_l = _lit_rows(g, 520, 660)
                names_r = _lit_rows(g, 1260, 1400)
                conn_l = _lit_rows(g, 740, 810)
                conn_r = _lit_rows(g, 1110, 1180)
                mic = _lit_rows(g, 930, 990)
                for label, val in (("names-L", names_l), ("names-R", names_r),
                                   ("conn-L", conn_l), ("conn-R", conn_r),
                                   ("mic", mic)):
                    self.assertIsNotNone(val, "%s lit" % label)
                # names untouched: same rows and x-centers as the v6 strip
                self.assertEqual(names_l, names_r)
                self.assertTrue(78 <= names_l[0] <= 80 and 90 <= names_l[1] <= 92)
                # Yeti: bottom on the name cap-bottom line, extends upward
                self.assertLessEqual(abs(mic[1] - names_l[1]), 2)
                self.assertLess(mic[0], names_l[0] - 20)
                # connectors sit on the name center line, between mic/names
                mid = (names_l[0] + names_l[1]) // 2
                self.assertLessEqual(abs(conn_l[0] - mid), 3)
                self.assertLessEqual(abs(conn_r[0] - mid), 3)
                # ON phase: perfect white
                self.assertEqual(int(img[20:100, 930:990, :].max()), 255)

    def test_blink_off_state_dim(self):
        import numpy as np
        for name in self.STRIPS:
            with self.subTest(strip=name):
                p = self._asset(name)
                if not os.path.exists(p):
                    self.skipTest("no %s (assets live in deepDive only)" % name)
                img = _frame(p, ss=0.6)  # blink OFF phase
                m = img[20:100, 930:990, :]
                ys, xs = np.where(m.max(axis=2) > 40)
                self.assertGreater(len(ys), 100)  # mic still drawn, not gone
                mean = m[ys, xs].mean(axis=0)
                for got, want in zip(mean, DIM_MEAN):
                    self.assertLessEqual(abs(got - want), 12)
                # names stay full white through the blink
                self.assertEqual(int(img[78:92, 520:660, :].max()), 255)
                self.assertEqual(int(img[78:92, 1260:1400, :].max()), 255)


if __name__ == "__main__":
    unittest.main()
