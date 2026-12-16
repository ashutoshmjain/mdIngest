"""Endpoint-level regression tests for Issue 246 — Replace Audio HTTP 500 datetime fix & persistent copyable messages."""
import base64
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

INGEST_DIR = Path(__file__).resolve().parent.parent
if str(INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(INGEST_DIR))

import server as ingest_server


class TestIssue246ReplaceAudioAndMessages(unittest.TestCase):
    def _post_json(self, base_url: str, path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as he:
            return he.code, json.loads(he.read().decode("utf-8"))

    def test_replace_audio_and_accept_audit_endpoints_end_to_end_and_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            proj_root = root / "repo"
            hub_root = root / "dd_hub"
            ep_src = src_dir / "ddma" / "docs" / "episodes" / "254"
            ep_proj = proj_root / "ddma" / "projects" / "episode_254"
            ep_hub = hub_root / "episodes" / "254"
            for d in (ep_src, ep_proj, ep_hub):
                d.mkdir(parents=True, exist_ok=True)

            # Seed old artifacts to be archived
            (ep_src / "254.m4a").write_bytes(b"OLD_AUDIO_BYTES")
            (ep_src / "transcription.json").write_text('{"segments": []}', encoding="utf-8")
            (ep_src / "plan.json").write_text('[{"num": 0, "mosaic_run_id": "stale"}]', encoding="utf-8")
            (ep_src / "podcast_edit.json").write_text('{"cuts": [], "stings": []}', encoding="utf-8")
            (ep_hub / "plan.json").write_text('[{"num": 0, "mosaic_run_id": "stale"}]', encoding="utf-8")
            (ep_proj / "plan.json").write_text('[{"num": 0, "mosaic_run_id": "stale"}]', encoding="utf-8")

            httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ingest_server.IngestRequestHandler)
            port = httpd.server_address[1]
            base_url = f"http://127.0.0.1:{port}"
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                     mock.patch.object(ingest_server, "PROJECT_ROOT", proj_root), \
                     mock.patch.object(ingest_server, "get_dd_hub_root", return_value=hub_root):

                    # 1. Invalid base64 must fail WITHOUT creating partial archive
                    st_bad, body_bad = self._post_json(base_url, "/api/podcast/replace_audio", {
                        "clean_id": "254",
                        "audio_base64": "!!!NOT_VALID_BASE64!!!",
                        "ext": "m4a",
                    })
                    self.assertNotEqual(st_bad, 200)
                    self.assertFalse(body_bad.get("success", True))
                    self.assertTrue((ep_src / "254.m4a").exists(), "Invalid payload must not archive old audio")
                    self.assertFalse((ep_src / "archive").exists(), "No partial archive dir on bad payload")

                    # 2. Valid replace_audio succeeds (HTTP 200), archives old files, imports new, no reseed
                    new_b64 = base64.b64encode(b"NEW_AUDIO_V2").decode("ascii")
                    st1, body1 = self._post_json(base_url, "/api/podcast/replace_audio", {
                        "clean_id": "254",
                        "audio_base64": new_b64,
                        "ext": "m4a",
                    })
                    self.assertEqual(st1, 200, f"replace_audio failed: {body1}")
                    self.assertTrue(body1["success"])
                    self.assertFalse(body1["reseeded"])
                    self.assertGreaterEqual(body1["archived_count"], 4)
                    self.assertEqual((ep_src / "254.m4a").read_bytes(), b"NEW_AUDIO_V2")
                    self.assertFalse((ep_src / "plan.json").exists(), "Old plan.json must be archived, not reseeded")
                    self.assertFalse((ep_hub / "plan.json").exists(), "Old hub plan.json must be archived")

                    # 3. Idempotent retry of replace_audio also succeeds cleanly
                    new_b64_v3 = base64.b64encode(b"NEW_AUDIO_V3").decode("ascii")
                    st2, body2 = self._post_json(base_url, "/api/podcast/replace_audio", {
                        "clean_id": "254",
                        "audio_base64": new_b64_v3,
                        "ext": "m4a",
                    })
                    self.assertEqual(st2, 200, f"retry replace_audio failed: {body2}")
                    self.assertTrue(body2["success"])
                    self.assertEqual((ep_src / "254.m4a").read_bytes(), b"NEW_AUDIO_V3")

                    # 4. Write a fresh transcription.json and call accept_audit_and_reseed
                    words = [
                        {"word": "Clip", "start": 0.0, "end": 0.4},
                        {"word": "one", "start": 0.4, "end": 0.8},
                        {"word": "silicon", "start": 0.8, "end": 1.3},
                        {"word": "wall", "start": 1.3, "end": 1.8},
                        {"word": "Clip", "start": 50.0, "end": 50.4},
                        {"word": "two", "start": 50.4, "end": 50.8},
                        {"word": "math", "start": 50.8, "end": 51.4},
                        {"word": "proof", "start": 51.4, "end": 52.0},
                    ]
                    trans = {"text": "Clip one silicon wall Clip two math proof", "segments": [{"id": 0, "start": 0.0, "end": 52.0, "text": "Clip one silicon wall Clip two math proof", "words": words}]}
                    (ep_src / "transcription.json").write_text(json.dumps(trans), encoding="utf-8")

                    st3, body3 = self._post_json(base_url, "/api/podcast/accept_audit_and_reseed", {
                        "clean_id": "254",
                    })
                    self.assertEqual(st3, 200, f"accept_audit_and_reseed failed: {body3}")
                    self.assertTrue(body3["success"])
                    self.assertEqual(body3["clips_seeded"], 2)
                    self.assertGreaterEqual(body3["stings_placed"], 1)
                    self.assertTrue((ep_hub / "plan.json").exists())
                    hub_plan = json.loads((ep_hub / "plan.json").read_text(encoding="utf-8"))
                    self.assertEqual(len(hub_plan), 2)
                    self.assertNotIn("mosaic_run_id", hub_plan[0])
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_server_has_no_broken_datetime_datetime_and_ui_messages_are_persistent_copyable(self):
        srv = (INGEST_DIR / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("datetime.datetime.now()", srv)

        html = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")
        # Persistent copyable toast: no auto-hide 2500ms timeout, has Copy & Dismiss buttons
        self.assertNotIn("setTimeout(() => t.classList.remove('show'), 2500)", html)
        self.assertIn('id="toast-copy-btn"', html)
        self.assertIn('id="toast-dismiss-btn"', html)
        self.assertIn("function copyToastMessage()", html)
        self.assertIn("function dismissToast()", html)
        self.assertIn("function setPersistentStatusBox(", html)
        self.assertIn("user-select: text;", html)

        # Valid JS syntax
        scripts = re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.DOTALL)
        node = shutil.which("node")
        if node:
            for idx, sc in enumerate(scripts):
                if not sc.strip():
                    continue
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
                    tf.write(sc)
                    tmp_js = tf.name
                try:
                    p = subprocess.run([node, "--check", tmp_js], capture_output=True, text=True)
                    self.assertEqual(p.returncode, 0, f"cockpit.html script #{idx} syntax error: {p.stderr}")
                finally:
                    os.unlink(tmp_js)


if __name__ == "__main__":
    unittest.main()
