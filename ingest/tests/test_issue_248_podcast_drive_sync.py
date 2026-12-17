"""Regression tests for Issue 248/249 — Single-writer Drive sync, conflict detection, and probe timeout."""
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

                # Simulate Drive still having old size -> drive_synced must stay False
                fake_drive = {"checked": True, "exists": True, "meta_exists": True, "size": 3000, "size_kb": 2, "mtime_iso": "2026-12-14 20:12:36", "conflicts": [], "error": ""}
                with mock.patch.object(ingest_server, "_probe_gdrive_podcast_file", return_value=fake_drive):
                    st2 = ingest_server.get_podcast_sync_status("254", check_drive=True)
                    self.assertFalse(st2["drive_synced"])

    def test_conflict_suffixes_force_drive_synced_false_even_when_canonical_matches(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            hub_audio = root / "dd_hub" / "audio"
            ep_dir = src_dir / "ddma" / "docs" / "episodes" / "254"
            ep_dir.mkdir(parents=True, exist_ok=True)
            hub_audio.mkdir(parents=True, exist_ok=True)

            (ep_dir / "podcast_254.mp3").write_bytes(b"A" * 4096)
            (hub_audio / "podcast_254.mp3").write_bytes(b"A" * 4096)
            (hub_audio / "podcast_254.mp3..path1").write_bytes(b"A" * 4096)

            fake_drive = {
                "checked": True, "exists": True, "meta_exists": True,
                "size": 4096, "size_kb": 4, "mtime_iso": "2026-12-16 18:14:19",
                "conflicts": ["podcast_254.mp3..path2"], "error": "",
            }
            with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                 mock.patch.object(ingest_server, "resolve_hub_pickup_dir", return_value=hub_audio), \
                 mock.patch.object(ingest_server, "_probe_gdrive_podcast_file", return_value=fake_drive):
                st = ingest_server.get_podcast_sync_status("254", check_drive=True)
                self.assertFalse(st["drive_synced"], "Must NEVER report drive_synced=True when conflict suffixes exist")
                self.assertIn("podcast_254.mp3..path1", st["conflicts"])
                self.assertIn("podcast_254.mp3..path2", st["conflicts"])

    def test_single_writer_sync_uses_bisync_script_never_direct_copyto(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            hub_audio = root / "dd_hub" / "audio"
            ep_dir = src_dir / "ddma" / "docs" / "episodes" / "254"
            ep_dir.mkdir(parents=True, exist_ok=True)
            hub_audio.mkdir(parents=True, exist_ok=True)
            sync_script = root / "rclone" / "sync-gdrive.sh"
            sync_script.parent.mkdir(parents=True, exist_ok=True)
            sync_script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")

            (ep_dir / "podcast_254.mp3").write_bytes(b"X" * 4096)
            hub_mp3 = hub_audio / "podcast_254.mp3"

            def _fake_export(cid, custom_dest=""):
                hub_mp3.write_bytes(b"X" * 4096)
                return True, "exported"

            fake_proc = mock.Mock(returncode=1, stdout="", stderr="bisync failed")
            fake_drive = {"checked": True, "exists": False, "meta_exists": False, "size": 0, "size_kb": 0, "mtime_iso": "", "conflicts": [], "error": "rclone lsl timed out after 60s"}

            with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                 mock.patch.object(ingest_server, "PROJECT_ROOT", root), \
                 mock.patch.object(ingest_server, "resolve_hub_pickup_dir", return_value=hub_audio), \
                 mock.patch.object(ingest_server, "export_podcast_to_gdrive", side_effect=_fake_export), \
                 mock.patch.object(ingest_server, "_wait_for_bisync_lock_release", return_value=True), \
                 mock.patch.object(ingest_server.shutil, "which", return_value="/usr/bin/bash"), \
                 mock.patch.object(ingest_server.subprocess, "run", return_value=fake_proc) as m_run, \
                 mock.patch.object(ingest_server, "_probe_gdrive_podcast_file", return_value=fake_drive):
                res = ingest_server.sync_podcast_to_drive("254")
                self.assertFalse(res["success"])
                self.assertFalse(res["drive_synced"])
                self.assertIn("bisync failed", res["error"])
                # Verify sync-gdrive.sh was invoked (never direct rclone copyto)
                called_cmd = m_run.call_args[0][0]
                self.assertIn(str(sync_script), called_cmd)
                self.assertNotIn("copyto", called_cmd)

    def test_cockpit_ui_and_server_source_no_direct_copyto_for_podcast_sync(self):
        srv = (INGEST_DIR / "server.py").read_text(encoding="utf-8")
        # Ensure sync_podcast_to_drive does not invoke rclone copyto
        idx = srv.index("def sync_podcast_to_drive(")
        end = srv.index("def export_podcast_to_gdrive(", idx)
        body = srv[idx:end]
        self.assertNotIn('"copyto"', body)
        self.assertNotIn("'copyto'", body)
        self.assertIn("sync-gdrive.sh", body)
        self.assertIn("--max-depth", srv)

        html = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")
        self.assertIn('id="podcast-drive-sync-panel"', html)
        self.assertIn('id="btn-sync-podcast-drive"', html)
        self.assertIn('id="btn-check-podcast-drive"', html)
        self.assertIn("Conflict!", html)


if __name__ == "__main__":
    unittest.main()
