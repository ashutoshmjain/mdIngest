"""Issues 190-191: Patch = ordered segment-list concat, cross-drive safe.

- Patch rebuilds the master from the per-clip merged segments with the same
  stream-copy concat Assemble uses (no head/tail re-encode).
- The new master is written to a temp file IN THE DESTINATION directory,
  verified, then atomically replaced within that directory: no cross-drive
  rename (WinError 17), old master intact on failure.
"""
import hashlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))


def _ffmpeg(*args):
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *args],
                       capture_output=True, text=True)
    assert r.returncode == 0, (args, r.stderr[-300:])


def _seg(path, color):
    _ffmpeg("-f", "lavfi", "-i",
            f"color=c={color}:size=320x240:d=1:rate=30",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(path))


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def _concat(segs, out):
    lst = out.parent / "order.txt"
    with open(lst, "w", encoding="utf-8") as f:
        for s in segs:
            f.write("file '%s'\n" % str(s).replace("\\", "/"))
    _ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
            str(out))


def _dur(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except Exception:
        return -1.0


class PatchConcatFixture(unittest.TestCase):
    def setUp(self):
        self.fx = Path(tempfile.mkdtemp(prefix="hf_190_"))
        self.ddma = self.fx / "ddma"
        self.dest = self.fx / "gdrive" / "video"  # stand-in for G: dd_hub/video
        self.dest.mkdir(parents=True, exist_ok=True)
        self.colors = ["red", "green", "blue"]
        self.segs = []
        for i, c in enumerate(self.colors):
            p = self.ddma / "clips" / f"250-{i}-segment.mp4"
            p.parent.mkdir(parents=True, exist_ok=True)
            _seg(p, c)
            self.segs.append(str(p))
        self.master = self.dest / "podcast_250.mp4"
        _concat(self.segs, self.master)
        self.master_dur = _dur(self.master)
        self.assertGreater(self.master_dur, 2.5)
        sys.path.insert(0, str(DDMA_DIR))
        try:
            import beats_server as beats
            self.beats = beats
        finally:
            if str(DDMA_DIR) in sys.path:
                sys.path.remove(str(DDMA_DIR))
        self._orig = {}
        for name in ("DDMA_DIR", "DD_HUB_ROOT", "_h2_load_episode_plan_clips",
                     "_h2_composite_master", "_h2_record_merge_outcome",
                     "_hub_configured"):
            self._orig[name] = getattr(beats, name, None)

    def tearDown(self):
        for name, val in self._orig.items():
            setattr(self.beats, name, val)
        shutil.rmtree(self.fx, ignore_errors=True)

    def _clips(self):
        return [{"num": i, "title": f"Part {i}"} for i in range(3)]

    def _wire(self, new_seg_index=1, new_color="yellow", fail_merge=False,
              missing=None):
        beats = self.beats
        new_seg = self.ddma / "clips" / "250-1-segment-new.mp4"
        if not fail_merge:
            _seg(new_seg, new_color)
        beats.DDMA_DIR = self.ddma
        beats.DD_HUB_ROOT = self.fx / "hub"
        beats._hub_configured = lambda: False
        beats._h2_load_episode_plan_clips = lambda ep: self._clips()
        beats._h2_composite_master = lambda ep: self.master
        beats._h2_record_merge_outcome = lambda *a, **k: None

        import spec_h2_composite_assembler as h2a
        self._orig_merge = h2a.merge_clip_segment
        self._orig_ready = h2a.inspect_clip_merge_readiness

        def fake_merge(**kw):
            if fail_merge:
                raise RuntimeError("no Manim yet (refused)")
            return {"segment_path": str(new_seg), "duration": _dur(new_seg)}

        def fake_ready(ep, c, ddma_dir, dd_hub_root):
            n = int(c.get("num", -1))
            if missing is not None and n == missing:
                return {"has_segment": False, "segment_path": None}
            return {"has_segment": True,
                    "segment_path": self.segs[n]}

        h2a.merge_clip_segment = fake_merge
        h2a.inspect_clip_merge_readiness = fake_ready

        def restore():
            h2a.merge_clip_segment = self._orig_merge
            h2a.inspect_clip_merge_readiness = self._orig_ready
        self.addCleanup(restore)

    def test_patch_replaces_one_segment_concat_only(self):
        self._wire()
        before = _sha(self.master)
        t0 = time.time()
        ok, msg = self.beats._h2_patch_clip("250", 1)
        elapsed = time.time() - t0
        print(f"patch elapsed: {elapsed:.1f}s")
        self.assertTrue(ok, msg)
        self.assertLess(elapsed, 60.0, "concat-class time, not minutes")
        self.assertNotEqual(_sha(self.master), before,
                            "master content must change")
        self.assertAlmostEqual(_dur(self.master), self.master_dur, delta=0.15)
        leftovers = list(self.dest.glob("*.part.mp4")) + list(
            self.fx.rglob("*longform-master-new.mp4"))
        self.assertEqual(leftovers, [],
                         "no cross-drive temp, no legacy new-master file")

    def test_patch_failure_leaves_master_intact(self):
        self._wire(fail_merge=True)
        before = _sha(self.master)
        ok, msg = self.beats._h2_patch_clip("250", 1)
        self.assertFalse(ok)
        self.assertEqual(_sha(self.master), before,
                         "failed patch must not touch the master")
        self.assertEqual(list(self.dest.glob("*.part.mp4")), [])

    def test_patch_refuses_when_other_segment_missing(self):
        self._wire(missing=2)
        before = _sha(self.master)
        ok, msg = self.beats._h2_patch_clip("250", 1)
        self.assertFalse(ok, "must refuse, not splice a partial master")
        self.assertIn("no merged segment", msg)
        self.assertEqual(_sha(self.master), before)


if __name__ == "__main__":
    unittest.main()
