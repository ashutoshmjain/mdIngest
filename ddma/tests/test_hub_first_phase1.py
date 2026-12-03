"""Hub-first Phase 1: hub homes, upload on merge, hub-shadow jobs.

Defect spec: defect-specs/deepdive-spec-hub-first-build.md, Phase 1.
- Merged segments + sidecars upload to hub episodes/<ep>/ on merge.
- Cold clones reuse a fresh hub segment by content rule (no re-render).
- Merge outcomes (Beats) and mosaic jobs (Cutroom) shadow to the hub
  with completed-wins reconciliation.
- The hub mosaics/ slot is a derived export copy only, never read as truth.
"""
import json
import os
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
        "title": "Phase one fixture",
        "mosaic_run_id": RUN_ID,
        "segments": [
            {"duration": 60.0, "crossfade_next": 0.0},
            {"duration": 60.0, "crossfade_next": 0.0},
        ],
    }


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


class Phase1Fixture(unittest.TestCase):
    def setUp(self):
        self.fx = Path(tempfile.mkdtemp(prefix="hf_p1_"))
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
        # Stub frame assets (merge checks existence only on the adopt and
        # reuse paths; never copy repo binaries into fixtures — the
        # code-only mdIngest mirror has no assets/ directory).
        assets = self.ddma / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        _write(assets / f"chrome_{EP}.png", b"stub-chrome")
        _write(assets / f"strip_{EP}.mp4", b"stub-strip")
        self.manim = self.ddma / "clips" / f"{EP}-{CLIP_NUM}-infographic.mp4"
        (self.ddma / "clips").mkdir(parents=True, exist_ok=True)
        self.run = (self.hub / "episodes" / EP /
                    f"{EP}-{CLIP_NUM}-mosaic-{RUN_ID}.mp4")
        _write(self.manim, b"manim-bytes-249-1")
        _write(self.run, b"run-bytes-249-1")
        self.probe = (lambda p: 120.0
                      if "segment" in str(p).replace("\\", "/") else None)

    def tearDown(self):
        shutil.rmtree(self.fx, ignore_errors=True)

    def test_upload_on_merge_adopt(self):
        seg = self.ddma / "clips" / f"{EP}-{CLIP_NUM}-segment.mp4"
        _write(seg, b"legacy-segment-bytes")
        out = H2.merge_clip_segment(EP, _clip_dict(), 21, str(self.ddma),
                                    str(self.hub), probe=self.probe)
        self.assertEqual(out.get("status"), "merged")
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{CLIP_NUM}-segment.mp4"
        self.assertTrue(hub_seg.exists(), "merge must upload the segment")
        self.assertEqual(hub_seg.read_bytes(), seg.read_bytes())
        hub_sc = self.hub / "episodes" / EP / f"{EP}-{CLIP_NUM}-segment.json"
        self.assertTrue(hub_sc.exists(), "merge must upload the sidecar")
        with open(hub_sc, encoding="utf-8") as f:
            hub_sidecar = json.load(f)
        fp = H2._segment_inputs_fingerprint(EP, _clip_dict(),
                                            str(self.ddma), str(self.hub),
                                            str(self.manim), str(self.run))
        self.assertEqual(hub_sidecar.get("inputs"), fp)

    def test_cold_clone_serves_hub_segment_no_rebuild(self):
        # Upload on merge (adopt path), then go cold: local segment +
        # sidecar gone, hub copies remain. The read path must report merged
        # from the hub copy without rebuilding and without copying it down.
        # (Explicit merge always rebuilds by design, so it is not invoked
        # here -- the fixture media are not real video.)
        seg = self.ddma / "clips" / f"{EP}-{CLIP_NUM}-segment.mp4"
        _write(seg, b"legacy-segment-bytes")
        out = H2.merge_clip_segment(EP, _clip_dict(), 21, str(self.ddma),
                                    str(self.hub), probe=self.probe)
        self.assertEqual(out.get("status"), "merged")
        self.assertTrue(out.get("adopted"))
        seg.unlink()
        (self.ddma / "clips" / f"{EP}-{CLIP_NUM}-segment.json").unlink()
        rd = H2.inspect_clip_merge_readiness(EP, _clip_dict(),
                                             str(self.ddma), str(self.hub))
        self.assertEqual(rd.get("merge_state"), "merged")
        self.assertEqual(rd.get("reason"), "segment ready")
        self.assertTrue(str(rd.get("segment_path") or "").startswith(
            str(self.hub)), "cold clone serves the hub segment")
        self.assertFalse(seg.exists(), "view must not copy the hub file down")
        leftovers = list((self.ddma / "clips").glob("*.part.mp4"))
        self.assertEqual(leftovers, [], "view must not start a render")

    def test_beats_shadow_completed_wins(self):
        sys.path.insert(0, str(DDMA_DIR))
        try:
            import beats_server as beats
        finally:
            if str(DDMA_DIR) in sys.path:
                sys.path.remove(str(DDMA_DIR))
        orig = beats.resolve_dd_hub_root
        beats.resolve_dd_hub_root = lambda: str(self.hub)
        key = (EP, CLIP_NUM)
        beats.H2_CLIP_MERGE_OUTCOMES.pop(key, None)
        try:
            beats._h2_record_merge_outcome(EP, CLIP_NUM, status="failed",
                                           merge_state="failed",
                                           error="boom", progress=100)
            shadow = self.hub / "episodes" / EP / "beats_merge_outcomes.json"
            self.assertTrue(shadow.exists())
            beats._h2_record_merge_outcome(EP, CLIP_NUM, status="merged",
                                           merge_state="merged",
                                           segment_path="s", progress=100)
            with open(shadow, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data[str(CLIP_NUM)]["status"], "merged")
            # A later 'failed' must not downgrade a stored 'merged'.
            beats._h2_record_merge_outcome(EP, CLIP_NUM, status="failed",
                                           merge_state="failed",
                                           error="late", progress=100)
            with open(shadow, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data[str(CLIP_NUM)]["status"], "merged",
                             "completed wins over later failure")
            # Cold process: in-memory miss falls back to the hub shadow.
            beats.H2_CLIP_MERGE_OUTCOMES.pop(key, None)
            got = beats._h2_get_merge_outcome(EP, CLIP_NUM)
            self.assertEqual(got.get("status"), "merged")
        finally:
            beats.resolve_dd_hub_root = orig
            beats.H2_CLIP_MERGE_OUTCOMES.pop(key, None)

    def test_curator_jobs_shadow_completed_wins(self):
        sys.path.insert(0, str(DDMA_DIR / "scratch"))
        try:
            import run_curator as curator
        finally:
            p = str(DDMA_DIR / "scratch")
            if p in sys.path:
                sys.path.remove(p)
        orig_root = curator.resolve_dd_hub_root
        orig_file = curator.get_mosaic_jobs_file
        local_jobs = self.fx / "projects" / "episode_249" / "mosaic_jobs.json"
        curator.resolve_dd_hub_root = lambda: str(self.hub)

        def _fx_jobs_file(project_id):
            local_jobs.parent.mkdir(parents=True, exist_ok=True)
            return str(local_jobs)

        curator.get_mosaic_jobs_file = _fx_jobs_file
        try:
            curator.save_mosaic_jobs("episode_249",
                                     {1: {"status": "completed",
                                          "updated_at": 200.0}})
            hub_jobs = (self.hub / "episodes" / EP / "mosaic_jobs.json")
            self.assertTrue(hub_jobs.exists())
            # Stale local 'failed' must lose to hub 'completed' on load.
            local_jobs.parent.mkdir(parents=True, exist_ok=True)
            local_jobs.write_text(json.dumps(
                {"1": {"status": "failed", "updated_at": 300.0}}),
                encoding="utf-8")
            loaded = curator.load_mosaic_jobs("episode_249")
            self.assertEqual(loaded[1]["status"], "completed",
                             "hub completed beats stale local failed")
            # Saving a failure must not downgrade the hub 'completed'.
            curator.save_mosaic_jobs("episode_249",
                                     {1: {"status": "failed",
                                          "updated_at": 400.0}})
            with open(hub_jobs, encoding="utf-8") as f:
                hub_data = json.load(f)
            self.assertEqual(hub_data["1"]["status"], "completed",
                             "shadow keeps completed over later failure")
        finally:
            curator.resolve_dd_hub_root = orig_root
            curator.get_mosaic_jobs_file = orig_file

    def test_mosaics_slot_never_read_as_truth(self):
        # The hub mosaics/ DIRECTORY (the slot) may only be named by the
        # compiled-reel exporter. Run files ({ep}-{n}-mosaic-<run_id>.mp4)
        # and locals like any_mosaics are episode truth, not the slot.
        hits = []
        for base in (DDMA_DIR, DDMA_DIR / "scratch"):
            for path in sorted(base.glob("*.py")):
                try:
                    text = path.read_text(encoding="utf-8")
                except Exception:
                    continue
                for i, line in enumerate(text.splitlines(), 1):
                    if ('"mosaics"' in line or "'mosaics'" in line
                            or "/mosaics" in line or "{mosaics" in line):
                        hits.append((path.name, i, line.strip()))
        files = {h[0] for h in hits}
        self.assertEqual(files, {"ddma.py"},
                         f"only the exporter may name the mosaics/ slot: {hits}")
        for _fn, _ln, line in hits:
            self.assertTrue(
                any(k in line for k in (
                    "Sync compiled reel", "hub_reel_folder",
                    "mosaics,manims")),
                f"mosaics/ reference must be the export write: {line}")


if __name__ == "__main__":
    unittest.main()
