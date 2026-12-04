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
            "version": 1,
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
