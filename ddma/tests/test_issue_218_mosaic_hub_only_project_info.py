"""Issue 218 — Unit tests for hub-only Mosaic preflight & export (no project_info.json required)."""

import http.client
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
sys.path.insert(0, str(REPO_ROOT / "ddma" / "scratch"))


class TestIssue218MosaicHubOnlyProjectInfo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.py_curator = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(encoding="utf-8")

    def test_no_hard_project_info_requirement_in_export_to_mosaic(self):
        self.assertNotIn('project_info.json for project {project_id} not found', self.py_curator)
        self.assertIn('dry_run', self.py_curator)
        self.assertIn('"paid_call_made": False', self.py_curator)
        self.assertIn('_resolve_canonical_plan_and_audio(project_id)', self.py_curator)

    def test_hub_only_episode_dry_run_preflight_succeeds_without_local_project_info_and_zero_paid_calls(self):
        import run_curator

        with tempfile.TemporaryDirectory() as tmp:
            hub = Path(tmp) / "dd_hub"
            ep_dir = hub / "episodes" / "888"
            inp_dir = hub / "inputs" / "888"
            ep_dir.mkdir(parents=True, exist_ok=True)
            inp_dir.mkdir(parents=True, exist_ok=True)

            plan = [
                {
                    "num": 2,
                    "title": "Hub Only Test Clip",
                    "locked": True,
                    "text": "Quantum black holes radiate via Hawking radiation.",
                    "segments": [
                        {"type": "audio", "start": 10.0, "end": 18.0, "text": "Quantum black holes radiate via Hawking radiation."}
                    ],
                }
            ]
            (ep_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            (inp_dir / "888.m4a").write_bytes(b"\x00\x00\x00\x18ftypM4A ")

            local_cwd = Path(tmp) / "local_ddma"
            local_cwd.mkdir(parents=True, exist_ok=True)
            # Explicitly NO local projects/episode_888/project_info.json!

            orig_cwd = os.getcwd()
            os.chdir(str(local_cwd))
            try:
                with mock.patch.object(run_curator, "resolve_dd_hub_root", return_value=str(hub)), \
                     mock.patch.object(run_curator, "load_settings", return_value={"mosaic_api_key": "test-key", "mosaic_agent_id": "test-agent"}), \
                     mock.patch.object(run_curator.requests, "post", side_effect=AssertionError("PAID MOSAIC CALL FORBIDDEN IN DRY RUN")) as m_post, \
                     mock.patch.object(run_curator.requests, "get", side_effect=AssertionError("MOSAIC API GET FORBIDDEN IN DRY RUN")) as m_get:

                    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), run_curator.RangeHTTPRequestHandler)
                    port = srv.server_address[1]
                    t = threading.Thread(target=srv.serve_forever, daemon=True)
                    t.start()
                    try:
                        # 1. Hub-only episode 888 dry-run preflight -> 200 OK
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                        conn.request("POST", "/export-to-mosaic?id=episode_888&num=2&dry_run=true", body="{}", headers={"Content-Type": "application/json"})
                        resp = conn.getresponse()
                        data = json.loads(resp.read().decode("utf-8"))
                        conn.close()

                        self.assertEqual(resp.status, 200, data)
                        self.assertTrue(data["success"])
                        self.assertTrue(data["dry_run"])
                        self.assertFalse(data["paid_call_made"])
                        self.assertTrue(data["preflight_ok"])
                        self.assertTrue(data["ready_for_confirmation"])
                        self.assertTrue(data["credentials_configured"])
                        self.assertGreater(data["prompt_length"], 50)
                        self.assertIn("888", data["plan_path"])
                        self.assertIn("888.m4a", data["audio_path"])
                        self.assertEqual(m_post.call_count, 0)
                        self.assertEqual(m_get.call_count, 0)
                        # Confirm NO local projects/episode_888/ was created on preflight
                        self.assertFalse((local_cwd / "projects" / "episode_888").exists())

                        # 2. Truly missing hub episode 99999 -> visible error (500)
                        conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                        conn2.request("POST", "/export-to-mosaic?id=episode_99999&num=2&dry_run=true", body="{}", headers={"Content-Type": "application/json"})
                        resp2 = conn2.getresponse()
                        err_data = json.loads(resp2.read().decode("utf-8"))
                        conn2.close()

                        self.assertEqual(resp2.status, 500)
                        self.assertIn("error", err_data)
                        self.assertNotIn("project_info.json", err_data["error"])
                    finally:
                        srv.shutdown()
                        srv.server_close()
            finally:
                os.chdir(orig_cwd)


if __name__ == "__main__":
    unittest.main()
