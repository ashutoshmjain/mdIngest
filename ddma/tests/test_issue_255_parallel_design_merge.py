"""Issue 255 — Parallel Beats designs (different clips) must each complete + merge.

Same-clip designs serialize with an explicit busy state (HTTP 409 naming the
running group); different clips run in parallel. The hub merge-outcome shadow
read-modify-write is locked so parallel merges cannot clobber each other.
Client: one poll interval per design group, per-group persistent copyable
status sections, and no cross-group progress wipes.
"""

import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DDMA_DIR = REPO_ROOT / "ddma"
EP = "252"


def _import_beats():
    sys.path.insert(0, str(DDMA_DIR))
    try:
        import beats_server as beats
        return beats
    finally:
        if str(DDMA_DIR) in sys.path:
            sys.path.remove(str(DDMA_DIR))


class TestIssue255ParallelDesignMerge(unittest.TestCase):
    def test_same_clip_busy_different_clip_free(self):
        beats = _import_beats()
        gid = "h2-252-testbusy"
        seed = {"ep": EP, "finished": False,
                "jobs": [{"clip": 9, "status": "running", "progress": 40,
                           "stage": "rendering"}]}
        with beats.H2_DESIGN_LOCK:
            beats.H2_DESIGN_GROUPS[gid] = seed
        try:
            self.assertEqual(beats._h2_clip_has_active_design(EP, 9), gid)
            self.assertEqual(beats._h2_clip_has_active_design(EP, "9"), gid)
            self.assertIsNone(beats._h2_clip_has_active_design(EP, 10),
                              "different clip must proceed in parallel")
            self.assertIsNone(beats._h2_clip_has_active_design("253", 9),
                              "different episode must not match")
        finally:
            with beats.H2_DESIGN_LOCK:
                beats.H2_DESIGN_GROUPS.pop(gid, None)

    def test_finished_group_and_terminal_job_not_busy(self):
        beats = _import_beats()
        gid = "h2-252-testdone"
        with beats.H2_DESIGN_LOCK:
            beats.H2_DESIGN_GROUPS[gid] = {
                "ep": EP, "finished": True,
                "jobs": [{"clip": 9, "status": "done"}]}
            beats.H2_DESIGN_GROUPS[gid + "-run"] = {
                "ep": EP, "finished": False,
                "jobs": [{"clip": 10, "status": "failed",
                           "error": "boom"}]}
        try:
            self.assertIsNone(beats._h2_clip_has_active_design(EP, 9))
            self.assertIsNone(beats._h2_clip_has_active_design(EP, 10),
                              "terminal (failed) job must not block a retry")
        finally:
            with beats.H2_DESIGN_LOCK:
                beats.H2_DESIGN_GROUPS.pop(gid, None)
                beats.H2_DESIGN_GROUPS.pop(gid + "-run", None)

    def test_design_artifacts_refuses_same_clip_with_409(self):
        src = (DDMA_DIR / "beats_server.py").read_text(encoding="utf-8")
        self.assertIn("_h2_clip_has_active_design", src)
        self.assertIn("status=409", src)
        self.assertIn("already running", src)

    def test_parallel_shadow_writes_keep_both_clips(self):
        beats = _import_beats()
        with tempfile.TemporaryDirectory() as hub:
            orig = beats.resolve_dd_hub_root
            beats.resolve_dd_hub_root = lambda: hub
            keys = [(EP, 9), (EP, 10)]
            for k in keys:
                with beats.H2_CLIP_MERGE_LOCK:
                    beats.H2_CLIP_MERGE_OUTCOMES.pop(k, None)
            try:
                def _rec(clip):
                    for _ in range(5):
                        beats._h2_record_merge_outcome(
                            EP, clip, status="merged",
                            merge_state="merged", segment_path=f"s{clip}",
                            progress=100)

                threads = [threading.Thread(target=_rec, args=(c,))
                           for c in (9, 10, 9, 10)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=30)
                shadow = (Path(hub) / "episodes" / EP
                          / "beats_merge_outcomes.json")
                self.assertTrue(shadow.exists())
                with open(shadow, encoding="utf-8") as f:
                    data = json.load(f)
                self.assertEqual(data.get("9", {}).get("status"), "merged")
                self.assertEqual(data.get("10", {}).get("status"), "merged")
            finally:
                beats.resolve_dd_hub_root = orig
                for k in keys:
                    with beats.H2_CLIP_MERGE_LOCK:
                        beats.H2_CLIP_MERGE_OUTCOMES.pop(k, None)

    def test_client_polls_per_group_and_keeps_sections(self):
        html = (DDMA_DIR / "beats.html").read_text(encoding="utf-8")
        # One interval per design group — parallel designs each complete.
        self.assertIn("lfDesignPolls", html)
        self.assertNotIn("lfDesignPoll = null", html)
        # Only the declaration may reset the map; finish/error paths must
        # clear per-group clips instead of wiping parallel progress.
        self.assertEqual(html.count("lfActiveJobsByClip = {};"), 1)
        # Per-group persistent copyable status, never a whole-panel overwrite.
        self.assertIn("data-design-group", html)
        # Scope to the design-status renderer: its whole-panel overwrite is
        # gone (per-group sections instead). Other panels (Assemble) are out
        # of scope for this issue.
        start = html.index("async function renderDesignStatus")
        end = html.index("async function pollDesignStatus")
        design_fn = html[start:end]
        self.assertNotIn("panel.innerHTML = html", design_fn)
        self.assertIn("section.innerHTML = html", design_fn)
        self.assertIn("user-select:text;", html)

    def test_client_preserves_design_merge_strip_states(self):
        html = (DDMA_DIR / "beats.html").read_text(encoding="utf-8")
        # Issue 272: the old per-step buttons are folded into the ONE
        # pipeline button; the strip toggle and merged-both-formats
        # reporting survive.
        for token in ("Design + Render + Merge both formats",
                      "Strip final sting", "merged both formats"):
            self.assertIn(token, html)

    def test_beats_inline_scripts_parse_with_node(self):
        html = (DDMA_DIR / "beats.html").read_text(encoding="utf-8")
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
                            html, flags=re.DOTALL | re.IGNORECASE)
        self.assertTrue(blocks, "no inline scripts found")
        for i, js in enumerate(blocks):
            if not js.strip():
                continue
            cp = subprocess.run(["node", "--check"], input=js, text=True,
                                encoding="utf-8",
                                capture_output=True, timeout=60)
            self.assertEqual(cp.returncode, 0,
                             f"inline script {i} syntax error:\n{cp.stderr}")


if __name__ == "__main__":
    unittest.main()
