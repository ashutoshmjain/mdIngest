"""Issue 213: Hub-first read-only project discovery in Cutroom (parity with Beats)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parents[1]
SCRATCH_DIR = DDMA_DIR / "scratch"
if str(SCRATCH_DIR) not in sys.path:
    sys.path.insert(0, str(SCRATCH_DIR))

import run_curator as rc  # noqa: E402


class TestIssue213HubProjectDiscovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test_issue_213_")
        self.root = Path(self.tmp.name)
        self.projects = self.root / "projects"
        self.hub = self.root / "dd_hub"
        self.projects.mkdir()
        (self.hub / "episodes").mkdir(parents=True)
        (self.hub / "inputs").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_hub_only_episode_253_discovered_readonly(self):
        # Local has only episode_252
        p252 = self.projects / "episode_252"
        p252.mkdir()
        (p252 / "project_info.json").write_text(
            json.dumps({"id": "episode_252", "name": "Episode 252", "status": "ready"}),
            encoding="utf-8",
        )
        # Hub has episode 253 (valid plan + canonical .m4a) and 998 (no plan.json)
        e253 = self.hub / "episodes" / "253"
        e253.mkdir()
        (e253 / "plan.json").write_text(json.dumps([{"num": 0, "title": "Logic"}]), encoding="utf-8")
        i253 = self.hub / "inputs" / "253"
        i253.mkdir()
        (i253 / "253.m4a").write_bytes(b"fake-m4a")
        e998 = self.hub / "episodes" / "998"
        e998.mkdir()
        (e998 / "mosaic_jobs.json").write_text("{}", encoding="utf-8")

        got = rc.discover_projects(projects_dir=str(self.projects), hub_root=str(self.hub))
        ids = [p["id"] for p in got]
        self.assertEqual(ids, ["episode_252", "episode_253"])
        ep253 = got[1]
        self.assertEqual(ep253["status"], "ready")
        self.assertEqual(ep253["source"], "hub")
        self.assertEqual(ep253["audio_filename"], "253.m4a")
        # Read-only invariant: no local projects/episode_253 folder created
        self.assertFalse((self.projects / "episode_253").exists())

    def test_malformed_hub_plan_surfaces_visible_error(self):
        e254 = self.hub / "episodes" / "254"
        e254.mkdir()
        (e254 / "plan.json").write_text("{broken json", encoding="utf-8")

        got = rc.discover_projects(projects_dir=str(self.projects), hub_root=str(self.hub))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["id"], "episode_254")
        self.assertEqual(got[0]["status"], "error")
        self.assertIn("Malformed plan.json", got[0]["error"])

    def test_hub_audio_prefers_canonical_m4a_readonly(self):
        i253 = self.hub / "inputs" / "253"
        i253.mkdir()
        (i253 / "253.mp3").write_bytes(b"mp3")
        (i253 / "253.m4a").write_bytes(b"m4a")
        found = rc._resolve_hub_audio_readonly("253", hub_root=str(self.hub))
        self.assertTrue(found.endswith("253.m4a"))


if __name__ == "__main__":
    unittest.main()
