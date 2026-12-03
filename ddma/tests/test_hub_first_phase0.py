"""Hub-first Phase 0: viewing is read-only (content rule, no auto-spawn).

Defect spec: defect-specs/deepdive-spec-hub-first-build.md, Phase 0.
- Beats storyboard view defaults to auto_merge=0; spawn only behind an
  explicit/background action.
- Merge freshness is size+sha content rule (segment sidecar), never mtimes.
- No copy-on-read writes (transcription path included).
- Cold clone (empty local cache, hub only) shows published truth with zero
  writes on view.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))
REPO_DIR = DDMA_DIR.parent

import spec_h2_composite_assembler as H2


EP = "249"
CLIP_NUM = 1
RUN_ID = "abc123"


def _clip_dict():
    return {
        "num": CLIP_NUM,
        "title": "Phase zero fixture",
        "mosaic_run_id": RUN_ID,
        "segments": [
            {"duration": 60.0, "crossfade_next": 0.0},
            {"duration": 60.0, "crossfade_next": 0.0},
        ],
    }


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class Phase0Fixture(unittest.TestCase):
    def setUp(self):
        self.fx = Path(tempfile.mkdtemp(prefix="hf_p0_"))
        self.ddma = self.fx / "ddma"
        self.hub = self.fx / "hub"
        plan_dir = self.ddma / "projects" / f"episode_{EP}"
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / "plan.json").write_text(
            json.dumps({"clips": [_clip_dict()]}), encoding="utf-8")
        (plan_dir / "storyboards").mkdir(exist_ok=True)
        (plan_dir / "storyboards" / f"clip_{CLIP_NUM}_storyboard.json").write_text(
            json.dumps({"design": {"kind": "anchor", "label": "FIX"}}),
            encoding="utf-8")
        self.manim = self.ddma / "clips" / f"{EP}-{CLIP_NUM}-infographic.mp4"
        (self.ddma / "clips").mkdir(parents=True, exist_ok=True)
        self.run = (self.hub / "episodes" / EP /
                    f"{EP}-{CLIP_NUM}-mosaic-{RUN_ID}.mp4")
        _write(self.manim, b"manim-bytes-249-1")
        _write(self.run, b"run-bytes-249-1")

    def tearDown(self):
        shutil.rmtree(self.fx, ignore_errors=True)

    def _snapshot(self):
        snap = {}
        for root, _dirs, files in os.walk(self.fx):
            for f in files:
                p = Path(root) / f
                try:
                    st = p.stat()
                    snap[str(p.relative_to(self.fx))] = (st.st_size,
                                                         st.st_mtime_ns)
                except OSError:
                    pass
        return snap

    def test_spawn_gated_default_off(self):
        src = (DDMA_DIR / "beats_server.py").read_text(encoding="utf-8")
        gate = re.search(
            r'params\.get\("auto_merge", \["0"\]\)\[0\]\) == "1"\s*\n'
            r'\s*or _h2_should_auto_merge\(_last_outcome,\s*\n'
            r'\s*readiness\)\):\s*\n'
            r'\s*_spawned = _h2_spawn_auto_merge_if_needed\(', src)
        self.assertIsNotNone(
            gate, "view must default auto_merge=0; spawn only on ==1 or "
                  "the A5 background trigger")
        # def + gated view call + explicit merge-now call = 3 occurrences.
        self.assertEqual(src.count("_h2_spawn_auto_merge_if_needed("), 3)
        view_block = re.search(
            r'A view never\s*\n\s*# re-merges unchanged inputs', src)
        self.assertIsNotNone(view_block)
        h2m = re.search(r'def _h2_merge_clip_after_manim\(.*?\):', src,
                        re.S)
        self.assertIsNotNone(h2m)
        rec = re.search(r'inputs_fp=_rd\.get\("inputs_fp"\)', src)
        self.assertIsNotNone(
            rec, "failure outcome must record the content inputs_fp")
        guard = re.search(
            r'_last_outcome\.get\("inputs_fp"\)\s*\n\s*and '
            r'_last_outcome\.get\("inputs_fp"\) == readiness\.get\('
            r'"inputs_fp"\)', src)
        self.assertIsNotNone(
            guard, "same-failed guard must compare content fingerprints")

    def test_should_auto_merge_background_trigger(self):
        sys.path.insert(0, str(DDMA_DIR))
        try:
            import beats_server as beats
        finally:
            if str(DDMA_DIR) in sys.path:
                sys.path.remove(str(DDMA_DIR))
        needs = {"merge_state": "needs_merge", "has_run_file": True,
                 "has_manim": True,
                 "inputs_fp": {"run_name": "r", "manim_size": 3}}
        # First time mergeable, or run landed after a pre-run wait: spawn.
        self.assertTrue(beats._h2_should_auto_merge(None, needs))
        self.assertTrue(beats._h2_should_auto_merge(
            {"merge_state": "waiting_for_mosaic"}, needs))
        # Same-inputs failure: never re-spawn from a view.
        self.assertFalse(beats._h2_should_auto_merge(
            {"status": "failed", "inputs_fp": dict(needs["inputs_fp"])},
            needs))
        # Changed inputs after a failure: spawn (retry on new inputs).
        changed = dict(needs)
        changed["inputs_fp"] = {"run_name": "r2", "manim_size": 9}
        self.assertTrue(beats._h2_should_auto_merge(
            {"status": "failed", "inputs_fp": dict(needs["inputs_fp"])},
            changed))
        # Already merged, or not mergeable: never spawn.
        self.assertFalse(beats._h2_should_auto_merge(
            {"status": "merged"}, needs))
        self.assertFalse(beats._h2_should_auto_merge(
            None, {"merge_state": "waiting_for_mosaic"}))

    def test_fingerprint_ignores_mtimes(self):
        clip = _clip_dict()
        fp1 = H2._segment_inputs_fingerprint(EP, clip, str(self.ddma),
                                             str(self.hub), str(self.manim),
                                             str(self.run))
        for p in (self.manim, self.run,
                  self.ddma / "projects" / f"episode_{EP}" / "storyboards" /
                  f"clip_{CLIP_NUM}_storyboard.json"):
            os.utime(p, (1_700_000_000, 1_700_000_000))
        fp2 = H2._segment_inputs_fingerprint(EP, clip, str(self.ddma),
                                             str(self.hub), str(self.manim),
                                             str(self.run))
        self.assertEqual(fp1, fp2, "fingerprint must be mtime-independent")
        _write(self.manim, b"manim-bytes-249-1-CHANGED")
        fp3 = H2._segment_inputs_fingerprint(EP, clip, str(self.ddma),
                                             str(self.hub), str(self.manim),
                                             str(self.run))
        self.assertNotEqual(fp1, fp3, "size change must alter fingerprint")

    def test_sidecar_roundtrip_content_rule(self):
        clip = _clip_dict()
        seg = self.ddma / "clips" / f"{EP}-{CLIP_NUM}-segment.mp4"
        _write(seg, b"segment-bytes")
        fp = H2._segment_inputs_fingerprint(EP, clip, str(self.ddma),
                                            str(self.hub), str(self.manim),
                                            str(self.run))
        self.assertTrue(H2._write_segment_sidecar(str(self.ddma), EP,
                                                  CLIP_NUM, str(seg), 120.0,
                                                  fp))
        sidecar = H2._read_segment_sidecar(str(self.ddma), EP, CLIP_NUM)
        self.assertTrue(H2._segment_fresh_by_content(str(seg), sidecar, fp))
        self.assertFalse(H2._segment_fresh_by_content(str(seg), {}, fp),
                         "missing sidecar must not read fresh")
        fp_changed = dict(fp)
        fp_changed["manim_size"] = int(fp_changed.get("manim_size", 0)) + 1
        self.assertFalse(H2._segment_fresh_by_content(str(seg), sidecar,
                                                      fp_changed))

    def test_adopt_legacy_segment_no_render(self):
        clip = _clip_dict()
        # Stub frame assets (merge checks existence only on the adopt path;
        # never copy repo binaries into fixtures — mdIngest has no assets/).
        assets = self.ddma / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        _write(assets / f"chrome_{EP}.png", b"stub-chrome")
        _write(assets / f"strip_{EP}.mp4", b"stub-strip")
        seg = self.ddma / "clips" / f"{EP}-{CLIP_NUM}-segment.mp4"
        _write(seg, b"legacy-segment-bytes")
        probe = (lambda p: 120.0 if "segment" in str(p).replace("\\", "/")
                 else None)
        out = H2.merge_clip_segment(EP, clip, 21, str(self.ddma),
                                    str(self.hub), probe=probe)
        self.assertEqual(out.get("status"), "merged")
        self.assertTrue(out.get("adopted"), "legacy segment must be adopted")
        leftovers = list((self.ddma / "clips").glob("*.part.mp4"))
        self.assertEqual(leftovers, [], "adopt must not start a render")
        sidecar = H2._read_segment_sidecar(str(self.ddma), EP, CLIP_NUM)
        self.assertTrue(sidecar, "adopt must stamp a sidecar")
        self.assertTrue(H2._segment_fresh_by_content(
            str(seg), sidecar,
            H2._segment_inputs_fingerprint(EP, clip, str(self.ddma),
                                           str(self.hub), str(self.manim),
                                           str(self.run))))

    def test_cold_cache_view_zero_writes(self):
        before = self._snapshot()
        H2.canonical_clip_segment_path(str(self.ddma), EP, CLIP_NUM,
                                       str(self.hub))
        H2.resolve_existing_clip_segment_path(str(self.ddma), EP, CLIP_NUM,
                                              str(self.hub))
        H2.resolve_manim_infographic_for_merge(str(self.ddma), EP, CLIP_NUM,
                                               str(self.hub))
        H2._segment_inputs_fingerprint(EP, _clip_dict(), str(self.ddma),
                                       str(self.hub), str(self.manim),
                                       str(self.run))
        rd = H2.inspect_clip_merge_readiness(EP, _clip_dict(),
                                             str(self.ddma), str(self.hub))
        self.assertEqual(rd.get("merge_state"), "needs_merge")
        self.assertNotIn("mtime", (rd.get("reason") or "").lower(),
                         "reason must speak content, not mtimes")
        self.assertEqual(self._snapshot(), before,
                         "view path must not write anything")

    def test_transcription_no_copy_on_read(self):
        src = (REPO_DIR / "ingest" / "server.py").read_text(encoding="utf-8")
        fn = re.search(r'def get_episode_transcription_json_path'
                       r'\(clean_id: str\)(.*?)(?=\ndef |\Z)', src, re.S)
        self.assertIsNotNone(fn)
        self.assertNotIn("copy2", fn.group(1),
                         "transcription lookup must not copy on read")
        sys.path.insert(0, str(REPO_DIR / "ingest"))
        try:
            import server as ingest_server
        except Exception as e:  # pragma: no cover - env dependent
            self.skipTest(f"ingest server import unavailable: {e}")
            return
        try:
            # Episode with no repo copy: hub-only file must resolve to the
            # hub path directly, and no repo copy may be staged.
            only_hub_ep = "997"
            hub_tx = (self.hub / "episodes" / only_hub_ep /
                      "transcription.json")
            _write(hub_tx, b'{"words": []}')
            local_copy = (REPO_DIR / "src" / "ddma" / "docs" / "episodes" /
                          only_hub_ep / "transcription.json")
            self.assertFalse(local_copy.exists())
            orig = ingest_server.get_dd_hub_root
            ingest_server.get_dd_hub_root = lambda: self.hub
            try:
                found = ingest_server.get_episode_transcription_json_path(
                    only_hub_ep)
            finally:
                ingest_server.get_dd_hub_root = orig
            self.assertEqual(Path(found), hub_tx)
            self.assertFalse(local_copy.exists(),
                             "lookup must not stage a repo copy")
        finally:
            if str(REPO_DIR / "ingest") in sys.path:
                sys.path.remove(str(REPO_DIR / "ingest"))

    def test_beats_html_surfaces_merge_reason(self):
        html = (DDMA_DIR / "beats.html").read_text(encoding="utf-8")
        self.assertIn("needReason", html)
        self.assertIn("mergeStatus.reason", html)


if __name__ == "__main__":
    unittest.main()
