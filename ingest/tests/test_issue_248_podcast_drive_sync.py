"""Regression tests for Issue 248 — Podcast render Drive sync + local-vs-Drive visibility."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

INGEST_DIR = Path(__file__).resolve().parent.parent
if str(INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(INGEST_DIR))

import server as ingest_server


class TestIssue248PodcastDriveSync(unittest.TestCase):
    def test_sync_status_detects_stale_hub_and_distinguishes_local_vs_drive(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            hub_audio = root / "dd_hub" / "audio"
            ep_dir = src_dir / "ddma" / "docs" / "episodes" / "254"
            ep_dir.mkdir(parents=True, exist_ok=True)
            hub_audio.mkdir(parents=True, exist_ok=True)

            hub_mp3 = hub_audio / "podcast_254.mp3"
            hub_mp3.write_bytes(b"OLD" * 1000)
            old_t = time.time() - 3600
            os.utime(hub_mp3, (old_t, old_t))

            local_mp3 = ep_dir / "podcast_254.mp3"
            local_mp3.write_bytes(b"NEW" * 500)

            with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                 mock.patch.object(ingest_server, "resolve_hub_pickup_dir", return_value=hub_audio):
                st = ingest_server.get_podcast_sync_status("254", check_drive=False)
                self.assertTrue(st["local"]["exists"])
                self.assertTrue(st["hub"]["exists"])
                self.assertTrue(st["hub_stale"], "Newer local render must flag hub_stale=True")
                self.assertFalse(st["drive_synced"])

                # Simulate Drive still having old size -> drive_synced must stay False (never false success)
                fake_drive = {"checked": True, "exists": True, "size": 3000, "size_kb": 2, "mtime_iso": "2026-12-14 20:12:36", "error": ""}
                with mock.patch.object(ingest_server, "_probe_gdrive_podcast_file", return_value=fake_drive):
                    st2 = ingest_server.get_podcast_sync_status("254", check_drive=True)
                    self.assertFalse(st2["drive_synced"])

    def test_sync_podcast_to_drive_reports_failure_honestly_when_rclone_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            hub_audio = root / "dd_hub" / "audio"
            ep_dir = src_dir / "ddma" / "docs" / "episodes" / "254"
            ep_dir.mkdir(parents=True, exist_ok=True)
            hub_audio.mkdir(parents=True, exist_ok=True)

            local_mp3 = ep_dir / "podcast_254.mp3"
            local_mp3.write_bytes(b"X" * 4096)
            hub_mp3 = hub_audio / "podcast_254.mp3"

            def _fake_export(cid, custom_dest=""):
                hub_mp3.write_bytes(b"X" * 4096)
                return True, "exported"

            fake_proc = mock.Mock(returncode=1, stdout="", stderr="403 rateLimitExceeded")
            fake_drive = {"checked": True, "exists": False, "size": 0, "size_kb": 0, "mtime_iso": "", "error": "403 rateLimitExceeded"}

            with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                 mock.patch.object(ingest_server, "resolve_hub_pickup_dir", return_value=hub_audio), \
                 mock.patch.object(ingest_server, "export_podcast_to_gdrive", side_effect=_fake_export), \
                 mock.patch.object(ingest_server.shutil, "which", return_value="/usr/bin/rclone"), \
                 mock.patch.object(ingest_server.subprocess, "run", return_value=fake_proc), \
                 mock.patch.object(ingest_server, "_probe_gdrive_podcast_file", return_value=fake_drive):
                res = ingest_server.sync_podcast_to_drive("254")
                self.assertFalse(res["success"])
                self.assertTrue(res["local_ready"])
                self.assertTrue(res["hub_staged"])
                self.assertFalse(res["drive_synced"])
                self.assertIn("403 rateLimitExceeded", res["error"])
                self.assertIn("Drive sync FAILED", res["message"])

    def test_cockpit_ui_has_drive_sync_visibility_and_retry_controls(self):
        html = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")
        self.assertIn('id="podcast-drive-sync-panel"', html)
        self.assertIn('id="podcast-drive-sync-pill"', html)
        self.assertIn('id="btn-sync-podcast-drive"', html)
        self.assertIn('id="btn-check-podcast-drive"', html)
        self.assertIn("function renderPodcastDriveSyncStatus(", html)
        self.assertIn("async function checkPodcastDriveStatus()", html)
        self.assertIn("async function syncPodcastToDrive()", html)
        self.assertIn("/api/podcast/drive_status", html)
        self.assertIn("/api/podcast/sync_drive", html)


if __name__ == "__main__":
    unittest.main()
