"""Issue 206: horizontal host strip copies the vertical-clip ribbon.

Pins the regenerated strip_249.mp4 / strip_250.mp4 geometry:
- 1920x120, ~3.0s loop (same container contract the segment filter
  stream-loops);
- mic stand-base bottom on the same line as the name cap-bottoms, mic
  extending upward (vertical: y_mic on the name baseline);
- one short dim connector dash between mic and each name (vertical "─");
- mic rendered perfect white (max channel 255, no blink-dim state);
- names untouched at x=590/1330 (HOST_NAME_LEFT_X/RIGHT_X).

Skipped when the episode asset is absent (mdIngest carries no assets/).
"""
import os
import subprocess
import unittest

DDMA_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


def _frame_rows(path, ss=1.0):
    import numpy as np
    from PIL import Image
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        png = tf.name
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-ss", str(ss), "-i", path, "-frames:v", "1", png],
        capture_output=True, check=True)
    try:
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

    def test_shared_baseline_mic_connectors_white(self):
        import numpy as np
        for name in self.STRIPS:
            with self.subTest(strip=name):
                p = self._asset(name)
                if not os.path.exists(p):
                    self.skipTest("no %s (assets live in deepDive only)" % name)
                img = _frame_rows(p)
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
                # mic bottom on the name cap-bottom line, extending upward
                self.assertLessEqual(abs(mic[1] - names_l[1]), 2)
                self.assertLess(mic[0], names_l[0] - 20)
                # connectors sit on the name center line, between mic/names
                mid = (names_l[0] + names_l[1]) // 2
                self.assertLessEqual(abs(conn_l[0] - mid), 3)
                self.assertLessEqual(abs(conn_r[0] - mid), 3)
                # mic perfect white somewhere in its column
                self.assertEqual(int(img[25:95, 930:990, :].max()), 255)


if __name__ == "__main__":
    unittest.main()
