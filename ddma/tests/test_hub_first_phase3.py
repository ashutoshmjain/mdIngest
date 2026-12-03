"""Hub-first Phase 3: lease file + enforcement + takeover together.

Defect spec: defect-specs/deepdive-spec-hub-first-build.md, Phase 3.
Soft lease: live foreign lease -> read-only default + warn; explicit
takeover only. Heartbeat 15-30 s (20 s).
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))
REPO_DIR = DDMA_DIR.parent
INGEST_DIR = REPO_DIR / "ingest"

import hub_lease as HL


def _holder(host, app="beats"):
    now = time.time()
    return {"host": host, "app": app, "pid": 111, "since": now,
            "heartbeat": now}


class Phase3Lease(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="hf_p3_")
        self.hub = Path(self._tmp.name) / "hub"
        (self.hub / "vault").mkdir(parents=True, exist_ok=True)
        self._was_allowed = HL.writes_allowed()

    def tearDown(self):
        HL.set_read_only(not self._was_allowed)
        self._tmp.cleanup()

    def test_heartbeat_interval_in_band(self):
        self.assertGreaterEqual(HL.HEARTBEAT_INTERVAL_S, 15.0)
        self.assertLessEqual(HL.HEARTBEAT_INTERVAL_S, 30.0)
        self.assertGreater(HL.STALE_AFTER_S, HL.HEARTBEAT_INTERVAL_S)

    def test_acquire_refresh_release(self):
        a = _holder("hostA")
        self.assertTrue(HL.acquire(str(self.hub), a))
        self.assertEqual(HL.read_lease(str(self.hub))["host"], "hostA")
        time.sleep(0.01)
        self.assertTrue(HL.refresh(str(self.hub), a))
        self.assertTrue(HL.release(str(self.hub), a))
        self.assertEqual(HL.read_lease(str(self.hub)), {})
        self.assertFalse(HL.release(str(self.hub), a))

    def test_no_host_no_lease(self):
        self.assertFalse(HL.acquire(str(self.hub), {"app": "x"}))
        self.assertFalse(HL.acquire(str(self.hub), {}))

    def test_takeover_trio(self):
        a, b = _holder("hostA"), _holder("hostB")
        self.assertTrue(HL.acquire(str(self.hub), a))
        # B cannot steal a live lease...
        self.assertFalse(HL.acquire(str(self.hub), b))
        self.assertTrue(HL.holder_live(HL.read_lease(str(self.hub))))
        # ...goes read-only while A is live (no steal)...
        self.assertFalse(HL.monitor_once(str(self.hub), "beats", b))
        self.assertFalse(HL.writes_allowed())
        self.assertEqual(HL.read_lease(str(self.hub))["host"], "hostA")
        # ...but a stale lease is acquirable...
        lease = HL.read_lease(str(self.hub))
        lease["heartbeat"] = time.time() - (HL.STALE_AFTER_S + 10)
        p = HL.lease_path(str(self.hub))
        with open(str(p), "w", encoding="utf-8") as f:
            json.dump(lease, f)
        self.assertFalse(HL.holder_live(HL.read_lease(str(self.hub))))
        self.assertTrue(HL.acquire(str(self.hub), b))
        # ...and a live holder cannot be clobbered without force...
        self.assertFalse(HL.acquire(str(self.hub), a))
        # ...while explicit takeover succeeds and names the predecessor.
        self.assertTrue(HL.acquire(str(self.hub), a, force=True))
        self.assertEqual(HL.read_lease(str(self.hub))["took_over_from"],
                         "hostB")

    def test_monitor_claims_free_and_observes_foreign(self):
        me = _holder("hostME")
        # Free lease: monitor claims, writes allowed.
        self.assertTrue(HL.monitor_once(str(self.hub), "beats", me))
        self.assertTrue(HL.writes_allowed())
        self.assertEqual(HL.read_lease(str(self.hub))["host"], "hostME")
        # Live foreign lease: monitor drops to read-only without stealing.
        other = _holder("hostOTHER")
        self.assertTrue(HL.acquire(str(self.hub), other, force=True))
        self.assertFalse(HL.monitor_once(str(self.hub), "beats", me))
        self.assertFalse(HL.writes_allowed())
        self.assertEqual(HL.read_lease(str(self.hub))["host"], "hostOTHER")

    def test_heartbeat_loop_refreshes_then_stops(self):
        stop = threading.Event()
        t = HL.start_monitor(str(self.hub), "beats",
                             interval=0.05, stop=stop)
        time.sleep(0.35)
        first = HL.read_lease(str(self.hub))
        self.assertTrue(first, "monitor must claim the free lease")
        hb1 = float(first["heartbeat"])
        time.sleep(0.25)
        hb2 = float(HL.read_lease(str(self.hub))["heartbeat"])
        self.assertGreaterEqual(hb2, hb1)
        stop.set()
        t.join(timeout=5.0)
        self.assertFalse(t.is_alive())

    def test_enforcement_skips_hub_shadows_when_read_only(self):
        sys.path.insert(0, str(DDMA_DIR))
        try:
            import beats_server as beats
        finally:
            if str(DDMA_DIR) in sys.path:
                sys.path.remove(str(DDMA_DIR))
        orig = beats.resolve_dd_hub_root
        beats.resolve_dd_hub_root = lambda: str(self.hub)
        key = ("249", 1)
        beats.H2_CLIP_MERGE_OUTCOMES.pop(key, None)
        shadow = self.hub / "episodes" / "249" / "beats_merge_outcomes.json"
        try:
            HL.set_read_only(True)
            beats._h2_record_merge_outcome("249", 1, status="merged",
                                           merge_state="merged", progress=100)
            self.assertFalse(shadow.exists(),
                             "read-only must skip the hub shadow")
            HL.set_read_only(False)
            beats._h2_record_merge_outcome("249", 1, status="merged",
                                           merge_state="merged", progress=100)
            self.assertTrue(shadow.exists())
        finally:
            beats.resolve_dd_hub_root = orig
            beats.H2_CLIP_MERGE_OUTCOMES.pop(key, None)

    def test_enforcement_skips_segment_mirror_when_read_only(self):
        import spec_h2_composite_assembler as H2
        ddma = Path(self._tmp.name) / "ddma"
        (ddma / "clips").mkdir(parents=True, exist_ok=True)
        seg = ddma / "clips" / "249-1-segment.mp4"
        seg.write_bytes(b"segment-bytes")
        fp = {"ep": "249", "clip": 1}
        HL.set_read_only(True)
        try:
            self.assertTrue(H2._write_segment_sidecar(
                str(ddma), "249", 1, str(seg), 120.0, fp, str(self.hub)))
            self.assertTrue((ddma / "clips" / "249-1-segment.json").exists())
            self.assertFalse(
                (self.hub / "episodes" / "249" / "249-1-segment.mp4").exists(),
                "read-only must skip the segment upload")
        finally:
            HL.set_read_only(False)

    def test_takeover_route_is_explicit(self):
        src = (INGEST_DIR / "server.py").read_text(encoding="utf-8")
        anchor = 'if path == "/api/workspace/takeover":'
        self.assertEqual(src.count(anchor), 1)
        block = src.split(anchor, 1)[1].split(
            'if path == "/api/payload/extract":', 1)[0]
        self.assertIn("force=True", block)
        self.assertIn("local_holder", block)
        for token in ("save_settings", "unlink", "rmtree"):
            self.assertNotIn(token, block)

    def test_panel_has_takeover(self):
        html = (INGEST_DIR / "landing.html").read_text(encoding="utf-8")
        self.assertIn('id="workspace-lease"', html)
        self.assertIn("fetch('/api/workspace/takeover', {method: 'POST'})",
                      html)
        self.assertIn("confirm('Take over hub writes", html)


if __name__ == "__main__":
    unittest.main()
