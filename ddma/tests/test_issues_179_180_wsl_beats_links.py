"""Regression tests for Issues 179 + 180 (WSL Beats Manim & Workspace links).

Defect spec: defect-specs/deepdive-spec-wsl-beats-manim-workspace-links.md
- Issue 179:
  - Cold-cache fixture (hub segment+sidecar authored from -infographic.mp4,
    local cache empty OR holding a stale/vertical-fallback local segment)
    serves hub geometry unchanged with zero writes on view.
  - Missing composite segment with hub manims/{ep}-{c}.mp4 serves hub Manim
    read-only (never Mosaic-only short / blank); missing-Manim state is
    explicit ("no_manim" / "no Manim yet").
  - Vertical 1080x1920 Manim input crops exact 740x740 pane at (170, 590)
    in segment_filter(art_is_vertical=True); default square path unchanged.
  - Explicit auto_merge=0 on view suppresses background merge spawning.
- Issue 180:
  - workspace-link.js (ddma/ and ingest/ byte-identical) normalizes loopback
    hostnames (127.0.0.1, ::1, [::1], empty) to localhost while keeping LAN /
    Docker / cloud hostnames unchanged.
  - Curator POST /api/cockpit/launch host normalizer (_normalize_loopback_host)
    handles IPv4, IPv6, empty, and LAN host headers identically.
  - No 127.0.0.1:8001/beats.html leak in ingest/landing.html or ingest/server.py.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = DDMA_DIR.parent
for _p in (str(DDMA_DIR), str(DDMA_DIR / "scratch")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import beats_server as BS
import spec_h2_composite_assembler as H2


EP = "250"
RUN_ID = "run-abc-123"


def _clip(num):
    return {
        "num": num,
        "title": f"Part {num}",
        "mosaic_run_id": RUN_ID,
        "segments": [{"duration": 150.59, "crossfade": 0.0}],
    }


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _snapshot(root):
    snap = {}
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            p = Path(dirpath) / fn
            try:
                st = p.stat()
                snap[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
    return snap


class TestIssue179ColdCacheAndGeometry(unittest.TestCase):
    def setUp(self):
        self.fx = Path(tempfile.mkdtemp(prefix="iss179_"))
        self.ddma = self.fx / "ddma"
        self.hub = self.fx / "hub"
        (self.ddma / "clips").mkdir(parents=True, exist_ok=True)
        (self.hub / "episodes" / EP).mkdir(parents=True, exist_ok=True)
        (self.hub / "manims").mkdir(parents=True, exist_ok=True)
        self.old_ddma = BS.DDMA_DIR
        self.old_hub = BS.DD_HUB_ROOT
        BS.DDMA_DIR = self.ddma
        BS.DD_HUB_ROOT = self.hub

    def tearDown(self):
        BS.DDMA_DIR = self.old_ddma
        BS.DD_HUB_ROOT = self.old_hub
        shutil.rmtree(self.fx, ignore_errors=True)

    def _seed_hub_infographic_segment(self, clip_num):
        run_p = self.hub / "episodes" / EP / f"{EP}-{clip_num}-mosaic-{RUN_ID}.mp4"
        _write(run_p, b"mosaic-run-bytes-" + str(clip_num).encode())
        hub_manim = self.hub / "manims" / f"{EP}-{clip_num}.mp4"
        _write(hub_manim, b"vertical-manim-reel-" + str(clip_num).encode())
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{clip_num}-segment.mp4"
        seg_bytes = b"clean-windows-composite-segment-" + str(clip_num).encode()
        _write(hub_seg, seg_bytes)
        hub_sc = self.hub / "episodes" / EP / f"{EP}-{clip_num}-segment.json"
        sidecar = {
            "version": 2,
            "segment_size": len(seg_bytes),
            "segment_sha256": "deadbeef",
            "segment_duration": 151.0,
            "inputs": {
                "ep": EP,
                "clip": clip_num,
                "run_name": run_p.name,
                "run_size": len(run_p.read_bytes()),
                "manim_name": f"{EP}-{clip_num}-infographic.mp4",
                "manim_size": 8937528,
                "design_sha": "windows-storyboard-sha",
                "expected_duration": 150.59,
                "strip": {"on": True, "status": "no_trailing_sting",
                          "end": None, "trim": 0.0},
            },
        }
        hub_sc.write_text(json.dumps(sidecar, indent=2), encoding="utf-8")
        return hub_seg, hub_sc, hub_manim, run_p

    def test_cold_cache_empty_serves_hub_segment_zero_writes(self):
        hub_seg, _sc, _hm, _rp = self._seed_hub_infographic_segment(0)
        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, _clip(0), str(self.ddma), str(self.hub))
        served = BS.find_clip_media(EP, 0)
        self.assertEqual(rd["merge_state"], "merged")
        self.assertTrue(rd["segment_fresh"])
        self.assertEqual(Path(rd["segment_path"]), hub_seg)
        self.assertEqual(served, hub_seg)
        self.assertEqual(_snapshot(self.fx), before, "view must perform zero writes")

    def test_stale_local_vertical_segment_does_not_shadow_clean_hub_segment(self):
        hub_seg, _sc, hub_manim, run_p = self._seed_hub_infographic_segment(0)
        # Simulate WSL's broken local segment built later (newer mtime) from 250-0.mp4
        local_seg = self.ddma / "clips" / f"{EP}-0-segment.mp4"
        bad_bytes = b"displaced-wsl-segment"
        _write(local_seg, bad_bytes)
        local_sc = self.ddma / "clips" / f"{EP}-0-segment.json"
        local_sc.write_text(json.dumps({
            "version": 1,
            "segment_size": len(bad_bytes),
            "segment_sha256": "badbad",
            "segment_duration": 151.0,
            "inputs": {
                "ep": EP,
                "clip": 0,
                "run_name": run_p.name,
                "run_size": len(run_p.read_bytes()),
                "manim_name": hub_manim.name,
                "manim_size": len(hub_manim.read_bytes()),
                "design_sha": "wsl-stale-sha",
                "expected_duration": 150.59,
            },
        }), encoding="utf-8")
        # Make local segment strictly newer than hub segment
        os.utime(hub_seg, (1_700_000_000, 1_700_000_000))
        os.utime(local_seg, (1_800_000_000, 1_800_000_000))

        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, _clip(0), str(self.ddma), str(self.hub))
        served = BS.find_clip_media(EP, 0)
        self.assertEqual(rd["merge_state"], "merged")
        self.assertEqual(Path(rd["segment_path"]), hub_seg,
                         "hub -infographic.mp4 segment must win over local fallback segment")
        self.assertEqual(served, hub_seg,
                         "find_clip_media must serve clean hub segment, not newer displaced local")
        self.assertEqual(_snapshot(self.fx), before, "view must perform zero writes")

    def test_clip1_sidecarless_local_segment_falls_back_to_hub_manim(self):
        # No hub segment; unverified sidecar-less local segment + hub manims/250-1.mp4
        hub_manim = self.hub / "manims" / f"{EP}-1.mp4"
        _write(hub_manim, b"hub-manim-clip-1")
        local_seg = self.ddma / "clips" / f"{EP}-1-segment.mp4"
        _write(local_seg, b"legacy-unverified-local-segment")
        before = _snapshot(self.fx)
        served = BS.find_clip_media(EP, 1)
        self.assertEqual(served, hub_manim,
                         "cold clone must not serve unverified sidecar-less local segment")
        self.assertEqual(_snapshot(self.fx), before, "view must perform zero writes")

    def test_clip2_no_segment_serves_hub_manim_over_mosaic_short(self):
        # No segment anywhere; both hub manims/250-2.mp4 and hub episodes/250/250-2.mp4 exist
        hub_manim = self.hub / "manims" / f"{EP}-2.mp4"
        hub_mosaic_short = self.hub / "episodes" / EP / f"{EP}-2.mp4"
        _write(hub_manim, b"hub-manim-clip-2-formula")
        _write(hub_mosaic_short, b"hub-mosaic-short-clip-2")
        before = _snapshot(self.fx)
        served = BS.find_clip_media(EP, 2)
        self.assertEqual(served, hub_manim,
                         "Beats must show hub Manim read-only when no segment exists")
        self.assertEqual(_snapshot(self.fx), before, "view must perform zero writes")

    def test_missing_manim_state_is_explicit_not_blank(self):
        rd = H2.inspect_clip_merge_readiness(EP, _clip(3), str(self.ddma), str(self.hub))
        self.assertFalse(rd["has_manim"])
        self.assertEqual(rd["merge_state"], "no_manim")
        self.assertEqual(rd["reason"], "no Manim yet")

    def test_segment_filter_vertical_crops_exact_740_pane(self):
        f_sq = H2.segment_filter(1, 14, art_is_vertical=False)
        self.assertIn("[1:v]setsar=1[art]", f_sq)
        self.assertNotIn("crop=", f_sq)
        f_vert = H2.segment_filter(1, 14, art_is_vertical=True)
        self.assertIn("[1:v]crop=740:740:170:590,setsar=1[art]", f_vert)
        self.assertIn("[base][art]overlay=220:130[tl]", f_vert)
        self.assertIn("[tl][mos]overlay=960:130,", f_vert)

    def test_beats_view_passes_auto_merge_zero_and_server_honors_it(self):
        beats_html = (DDMA_DIR / "beats.html").read_text(encoding="utf-8")
        self.assertIn("/api/beats/storyboard?ep=' + encodeURIComponent(ep) + '&clip_num=' + cNum + '&auto_merge=0'",
                      beats_html)
        beats_py = (DDMA_DIR / "beats_server.py").read_text(encoding="utf-8")
        self.assertIn('elif str(params.get("auto_merge", [""])[0]) == "0":', beats_py)


def _make_test_mp4(path: Path, width: int, height: int, duration: float,
                   with_stale_footer_chrome: bool = False,
                   with_gutter_spill: bool = False):
    """Synthesize a tiny real MP4 via ffmpeg for geometry/provenance tests.

    Issue 277: the longform frame has no footer, so a valid segment reads
    black in the former footer band. with_stale_footer_chrome draws the OLD
    footer divider rule (y=994, x=100..1820) to simulate a stale segment
    rendered with the retired chrome — the geometry probe must reject it.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    vf_parts = []
    if with_stale_footer_chrome:
        # The retired Spec H2 composite footer divider rule at y=994 across x=100..1820
        vf_parts.append("drawbox=x=100:y=994:w=1720:h=2:color=0x8a8a8a:t=fill")
    if with_gutter_spill:
        # Simulates an uncropped 1080x1920 vertical overlay spilling into y=935..985
        vf_parts.append("drawbox=x=240:y=940:w=500:h=40:color=white:t=fill")
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:d={duration:.2f}:r=10",
    ]
    if vf_parts:
        cmd += ["-vf", ",".join(vf_parts)]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True, capture_output=True, timeout=30)


class TestIssue179ProvenanceAdoption(unittest.TestCase):
    """Regression suite for Issue 179 follow-up: read-only legacy hub provenance
    adoption, displaced vertical-crop rejection, and zero writes on view."""

    def setUp(self):
        if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
            self.skipTest("ffmpeg/ffprobe required for geometry provenance tests")
        self.tmp = tempfile.TemporaryDirectory()
        self.fx = Path(self.tmp.name)
        self.ddma = self.fx / "ddma"
        self.hub = self.fx / "hub"
        (self.ddma / "clips").mkdir(parents=True)
        (self.ddma / "projects" / f"episode_{EP}" / "storyboards").mkdir(parents=True)
        (self.hub / "episodes" / EP).mkdir(parents=True)
        (self.hub / "manims").mkdir(parents=True)
        self._orig_ddma = BS.DDMA_DIR
        self._orig_hub = BS.DD_HUB_ROOT
        BS.DDMA_DIR = self.ddma
        BS.DD_HUB_ROOT = self.hub

    def tearDown(self):
        BS.DDMA_DIR = self._orig_ddma
        BS.DD_HUB_ROOT = self._orig_hub
        self.tmp.cleanup()

    def _clip_with_dur(self, c_num, dur_s=2.0):
        c = _clip(c_num)
        c["duration"] = dur_s
        c["segments"] = [{"duration": dur_s, "crossfade": 0.0}]
        return c

    def test_cold_cache_legacy_hub_segment_adopted_readonly_zero_writes(self):
        c_num = 4
        clip = self._clip_with_dur(c_num, dur_s=2.0)
        exp_dur = round(float(H2.clip_ground_zero_duration(clip)), 2)

        hub_manim = self.hub / "manims" / f"{EP}-{c_num}.mp4"
        hub_run = self.hub / "episodes" / EP / f"{EP}-{c_num}-mosaic-{RUN_ID}.mp4"
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.mp4"
        _make_test_mp4(hub_manim, 1080, 1920, 2.0)
        _write(hub_run, b"mosaic-run-bytes")
        # Legacy hub segment: valid 1920x1080 + black lower frame (no footer) + matching duration, NO sidecar!
        _make_test_mp4(hub_seg, 1920, 1080, exp_dur)

        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, clip, str(self.ddma), str(self.hub))
        served = BS.find_clip_media(EP, c_num)

        self.assertEqual(rd["merge_state"], "merged", f"got {rd}")
        self.assertTrue(rd["ready"])
        self.assertEqual(rd["provenance"], "adopted_legacy_hub")
        self.assertEqual(Path(rd["segment_path"]), hub_seg)
        self.assertEqual(served, hub_seg)
        self.assertEqual(_snapshot(self.fx), before, "legacy hub adoption must perform ZERO writes on view")

    def test_stale_legacy_hub_segment_stale_footer_chrome_rejected(self):
        # Issue 277: a legacy segment rendered with the retired footer chrome
        # (bright rule/labels in the former footer band) is stale and must be
        # rejected for re-merge — never adopted as fresh.
        c_num = 5
        clip = self._clip_with_dur(c_num, dur_s=2.0)
        exp_dur = round(float(H2.clip_ground_zero_duration(clip)), 2)

        hub_manim = self.hub / "manims" / f"{EP}-{c_num}.mp4"
        hub_run = self.hub / "episodes" / EP / f"{EP}-{c_num}-mosaic-{RUN_ID}.mp4"
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.mp4"
        _make_test_mp4(hub_manim, 1080, 1920, 2.0)
        _write(hub_run, b"mosaic-run-bytes")
        # Stale legacy hub segment: 1920x1080 + matching duration, but the old
        # footer chrome still drawn in the lower band!
        _make_test_mp4(hub_seg, 1920, 1080, exp_dur, with_stale_footer_chrome=True)

        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, clip, str(self.ddma), str(self.hub))
        served = BS.find_clip_media(EP, c_num)

        self.assertEqual(rd["merge_state"], "needs_merge")
        self.assertFalse(rd["ready"])
        self.assertEqual(rd["provenance"], "stale_legacy_hub")
        self.assertIn("stale footer chrome", rd["reason"])
        self.assertEqual(served, hub_manim, "stale-footer legacy hub segment must NOT be served")
        self.assertEqual(_snapshot(self.fx), before, "stale check must perform ZERO writes on view")

    def test_displaced_legacy_hub_segment_gutter_spill_rejected(self):
        # A black-band segment with content spilling into the lower gutter
        # (e.g. an uncropped vertical overlay) is displaced and rejected.
        c_num = 15
        clip = self._clip_with_dur(c_num, dur_s=2.0)
        exp_dur = round(float(H2.clip_ground_zero_duration(clip)), 2)

        hub_manim = self.hub / "manims" / f"{EP}-{c_num}.mp4"
        hub_run = self.hub / "episodes" / EP / f"{EP}-{c_num}-mosaic-{RUN_ID}.mp4"
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.mp4"
        _make_test_mp4(hub_manim, 1080, 1920, 2.0)
        _write(hub_run, b"mosaic-run-bytes")
        _make_test_mp4(hub_seg, 1920, 1080, exp_dur, with_gutter_spill=True)

        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, clip, str(self.ddma), str(self.hub))
        served = BS.find_clip_media(EP, c_num)

        self.assertEqual(rd["merge_state"], "needs_merge")
        self.assertFalse(rd["ready"])
        self.assertEqual(rd["provenance"], "stale_legacy_hub")
        self.assertIn("lower gutter off-canvas", rd["reason"])
        self.assertEqual(served, hub_manim, "displaced legacy hub segment must NOT be served")
        self.assertEqual(_snapshot(self.fx), before, "stale check must perform ZERO writes on view")

    def test_stale_legacy_hub_segment_duration_mismatch_rejected(self):
        c_num = 6
        clip = self._clip_with_dur(c_num, dur_s=10.0)

        hub_manim = self.hub / "manims" / f"{EP}-{c_num}.mp4"
        hub_run = self.hub / "episodes" / EP / f"{EP}-{c_num}-mosaic-{RUN_ID}.mp4"
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.mp4"
        _make_test_mp4(hub_manim, 1080, 1920, 2.0)
        _write(hub_run, b"mosaic-run-bytes")
        # Valid black frame, but 2s instead of ~10s+ -> duration mismatch!
        _make_test_mp4(hub_seg, 1920, 1080, 2.0)

        rd = H2.inspect_clip_merge_readiness(EP, clip, str(self.ddma), str(self.hub))
        self.assertEqual(rd["merge_state"], "needs_merge")
        self.assertEqual(rd["provenance"], "stale_legacy_hub")
        self.assertIn("duration mismatch", rd["reason"])

    def test_stale_vertical_sidecar_without_art_crop_rejected_and_fixed_after_crop(self):
        # P10 regression: sidecar built from 1080x1920 vertical manims/250-10.mp4
        # BEFORE the Issue 179 crop fix lacks art_crop -> must be rejected as stale!
        c_num = 10
        clip = self._clip_with_dur(c_num, dur_s=2.0)
        hub_manim = self.hub / "manims" / f"{EP}-{c_num}.mp4"
        hub_run = self.hub / "episodes" / EP / f"{EP}-{c_num}-mosaic-{RUN_ID}.mp4"
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.mp4"
        _make_test_mp4(hub_manim, 1080, 1920, 2.0)
        _write(hub_run, b"mosaic-run-bytes")
        _make_test_mp4(hub_seg, 1920, 1080, 2.0, with_gutter_spill=True)

        fp_cur = H2._segment_inputs_fingerprint(EP, clip, str(self.ddma), str(self.hub), hub_manim, hub_run)
        self.assertEqual(fp_cur.get("art_crop"), H2.VERTICAL_ART_CROP_TAG)

        # Write pre-crop-fix sidecar (identical inputs EXCEPT missing art_crop)
        stale_inputs = dict(fp_cur)
        stale_inputs.pop("art_crop", None)
        hub_sc = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.json"
        _write(hub_sc, json.dumps({
            "version": 1,
            "segment_size": hub_seg.stat().st_size,
            "segment_sha256": "abc",
            "segment_duration": 2.0,
            "inputs": stale_inputs,
        }).encode("utf-8"))

        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, clip, str(self.ddma), str(self.hub))
        served = BS.find_clip_media(EP, c_num)
        self.assertEqual(rd["merge_state"], "needs_merge")
        self.assertEqual(rd["provenance"], "stale_vertical_crop")
        self.assertIn("without 740x740 crop", rd["reason"])
        self.assertEqual(served, hub_manim, "stale vertical-without-crop segment must NOT be served")
        self.assertEqual(_snapshot(self.fx), before, "stale check must perform ZERO writes")

        # Now stamp the post-crop-fix sidecar (with art_crop) -> accepted as merged!
        _write(hub_sc, json.dumps({
            "version": 1,
            "segment_size": hub_seg.stat().st_size,
            "segment_sha256": "def",
            "segment_duration": 2.0,
            "inputs": fp_cur,
        }).encode("utf-8"))
        rd2 = H2.inspect_clip_merge_readiness(EP, clip, str(self.ddma), str(self.hub))
        served2 = BS.find_clip_media(EP, c_num)
        self.assertEqual(rd2["merge_state"], "merged")
        self.assertEqual(rd2["provenance"], "verified_sidecar")
        self.assertEqual(served2, hub_seg)

    def test_beats_html_surfaces_provenance_and_reason(self):
        beats_html = (DDMA_DIR / "beats.html").read_text(encoding="utf-8")
        self.assertIn("adopted_legacy_hub", beats_html)
        self.assertIn("adopted legacy hub segment (verified read-only)", beats_html)
        self.assertIn("verified_hub_sidecar", beats_html)
        self.assertIn("if (hasManim || (mergeStatus && mergeStatus.state === 'merged'))", beats_html)
        self.assertIn("provenance: String(ms.provenance || '')", beats_html)

    def test_p11_hub_segment_sidecar_no_storyboard_no_local_run_is_merged_zero_writes(self):
        """Issue 179 P11 corner case: hub segment + sidecar with valid geometry
        must report merged (ready=True) even when there is NO local storyboard,
        NO local Mosaic run record (mosaic_run_id=None), and NO local clips/.
        Strictly zero writes on view.
        """
        c_num = 11
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.mp4"
        hub_sc = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.json"
        hub_run = self.hub / "episodes" / EP / f"{EP}-{c_num}-mosaic-run-p11.mp4"
        hub_manim = self.hub / "manims" / f"{EP}-{c_num}.mp4"
        _make_test_mp4(hub_seg, 1920, 1080, 2.0)
        _write(hub_run, b"hub-mosaic-run-p11")
        _write(hub_manim, b"hub-vertical-manim-p11")
        _write(hub_sc, json.dumps({
            "version": 2,
            "segment_size": hub_seg.stat().st_size,
            "segment_sha256": "p11sha",
            "segment_duration": 2.0,
            "inputs": {
                "ep": EP,
                "clip": c_num,
                "run_name": hub_run.name,
                "run_size": hub_run.stat().st_size,
                "manim_name": f"{EP}-{c_num}-infographic.mp4",
                "manim_size": 123456,
                "design_sha": "p11design",
                "expected_duration": 2.0,
                "strip": {"on": True, "status": "no_trailing_sting",
                          "end": None, "trim": 0.0},
            },
        }).encode("utf-8"))

        # Clip record has NO mosaic_run_id / run_id and NO local storyboard.
        clip_no_local_run = {"num": c_num, "visual_source": "mosaic"}
        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, clip_no_local_run, str(self.ddma), str(self.hub))
        served = BS.find_clip_media(EP, c_num)
        self.assertEqual(rd["merge_state"], "merged")
        self.assertTrue(rd["ready"])
        self.assertEqual(rd["provenance"], "verified_hub_sidecar")
        self.assertEqual(served, hub_seg)
        self.assertEqual(_snapshot(self.fx), before, "P11 hub-truth view must perform ZERO writes")

    def test_p11_hub_first_plan_clips_beats_stale_local_plan_zero_writes(self):
        """_h2_load_episode_plan_clips reads dd_hub/episodes/<ep>/plan.json first
        so a stale local projects/episode_<ep>/plan.json missing mosaic_run_id
        cannot mask hub truth.
        """
        local_plan = self.ddma / "projects" / f"episode_{EP}" / "plan.json"
        hub_plan = self.hub / "episodes" / EP / "plan.json"
        _write(local_plan, json.dumps({"clips": [{"num": 11, "mosaic_run_id": None}]}).encode("utf-8"))
        _write(hub_plan, json.dumps({"clips": [{"num": 11, "mosaic_run_id": "run-p11-hub"}]}).encode("utf-8"))
        before = _snapshot(self.fx)
        clips = BS._h2_load_episode_plan_clips(EP)
        self.assertEqual(clips[0].get("mosaic_run_id"), "run-p11-hub")
        self.assertEqual(_snapshot(self.fx), before, "plan load must perform ZERO writes")

    def test_p10_stale_vertical_crop_without_run_id_stays_honestly_grey_zero_writes(self):
        """P10 corner case: stale pre-crop vertical segment must NEVER be adopted
        by the P11 hub-sidecar truth path, even if mosaic_run_id is missing or present.
        """
        c_num = 10
        hub_seg = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.mp4"
        hub_sc = self.hub / "episodes" / EP / f"{EP}-{c_num}-segment.json"
        hub_manim = self.hub / "manims" / f"{EP}-{c_num}.mp4"
        hub_run = self.hub / "episodes" / EP / f"{EP}-{c_num}-mosaic-run-p10.mp4"
        _make_test_mp4(hub_seg, 1920, 1080, 2.0, with_gutter_spill=True)
        _make_test_mp4(hub_manim, 1080, 1920, 2.0)
        _write(hub_run, b"hub-mosaic-run-p10")
        _write(hub_sc, json.dumps({
            "version": 1,
            "segment_size": hub_seg.stat().st_size,
            "segment_sha256": "p10stale",
            "segment_duration": 2.0,
            "inputs": {
                "ep": EP,
                "clip": c_num,
                "run_name": hub_run.name,
                "run_size": hub_run.stat().st_size,
                "manim_name": f"{EP}-{c_num}.mp4",
                "manim_size": hub_manim.stat().st_size,
                "expected_duration": 2.0,
            },
        }).encode("utf-8"))

        clip = {"num": c_num, "mosaic_run_id": "run-p10", "segments": [{"duration": 2.0}]}
        before = _snapshot(self.fx)
        rd = H2.inspect_clip_merge_readiness(EP, clip, str(self.ddma), str(self.hub))
        self.assertEqual(rd["merge_state"], "needs_merge")
        self.assertFalse(rd["ready"])
        self.assertEqual(rd["provenance"], "stale_vertical_crop")
        self.assertIn("740x740 crop", rd["reason"])
        self.assertEqual(_snapshot(self.fx), before, "P10 stale check must perform ZERO writes")


class TestIssue180WorkspaceLinks(unittest.TestCase):
    def test_workspace_link_js_byte_identical(self):
        a = (DDMA_DIR / "workspace-link.js").read_bytes()
        b = (REPO_DIR / "ingest" / "workspace-link.js").read_bytes()
        self.assertEqual(a, b, "ddma/workspace-link.js and ingest/workspace-link.js must be byte-identical")
        sa = (DDMA_DIR / "shared-settings.js").read_bytes()
        sb = (REPO_DIR / "ingest" / "shared-settings.js").read_bytes()
        self.assertEqual(sa, sb, "ddma/shared-settings.js and ingest/shared-settings.js must be byte-identical")

    def test_workspace_link_js_hostname_normalization_via_node(self):
        if shutil.which("node") is None:
            self.skipTest("node not installed")
        js_path = str((DDMA_DIR / "workspace-link.js").resolve()).replace("\\", "/")
        script = f"""
const wl = require({json.dumps(js_path)});
const cases = ['127.0.0.1', 'localhost', '::1', '[::1]', '', '192.168.1.42', 'studio.local'];
const out = {{}};
for (const h of cases) {{
  out[h] = {{
    norm: wl.normalizeLoopbackHost(h),
    ws: wl.workspaceBaseUrl(h),
    cut: wl.cutroomBaseUrl(h),
    beats: wl.beatsBaseUrl(h),
  }};
}}
console.log(JSON.stringify(out));
"""
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        res = json.loads(proc.stdout)
        for lb in ("127.0.0.1", "localhost", "::1", "[::1]", ""):
            self.assertEqual(res[lb]["norm"], "localhost", f"loopback {lb!r}")
            self.assertEqual(res[lb]["ws"], "http://localhost:8088/")
            self.assertEqual(res[lb]["cut"], "http://localhost:8000/")
            self.assertEqual(res[lb]["beats"], "http://localhost:8001/")
        for lan in ("192.168.1.42", "studio.local"):
            self.assertEqual(res[lan]["norm"], lan, f"LAN {lan!r} must stay unchanged")
            self.assertEqual(res[lan]["ws"], f"http://{lan}:8088/")
            self.assertEqual(res[lan]["cut"], f"http://{lan}:8000/")
            self.assertEqual(res[lan]["beats"], f"http://{lan}:8001/")

    def test_curator_cockpit_launch_host_normalization(self):
        import run_curator as RC
        fn = RC._normalize_loopback_host
        for lb in ("127.0.0.1:8000", "127.0.0.1", "localhost:8000", "[::1]:8000", "::1", ""):
            self.assertEqual(fn(lb), "localhost", f"Host header {lb!r} must normalize to localhost")
        self.assertEqual(fn("192.168.1.42:8000"), "192.168.1.42")
        self.assertEqual(fn("studio.local:8000"), "studio.local")
        self.assertEqual(fn("[fe80::1]:8000"), "[fe80::1]")

    def test_no_127_beats_url_leak_in_ingest(self):
        landing = (REPO_DIR / "ingest" / "landing.html").read_text(encoding="utf-8")
        server_py = (REPO_DIR / "ingest" / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("http://127.0.0.1:8001/beats.html", landing)
        self.assertNotIn("http://127.0.0.1:8001/beats.html", server_py)


if __name__ == "__main__":
    unittest.main()
