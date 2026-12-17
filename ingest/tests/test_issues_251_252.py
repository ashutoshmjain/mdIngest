"""Regression tests for Issue 251 (async Drive sync / no false timeout failure) and Issue 252 (restore cut persistence + preview_flow cuts)."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

INGEST_DIR = Path(__file__).resolve().parent.parent
if str(INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(INGEST_DIR))

import server as ingest_server


class TestIssues251And252(unittest.TestCase):
    def test_251_timeout_reverify_returns_synced_when_canonical_landed_and_pending_when_probe_times_out(self):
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

            (ep_dir / "podcast_254.mp3").write_bytes(b"N" * 4096)
            hub_mp3 = hub_audio / "podcast_254.mp3"

            def _fake_export(cid, custom_dest=""):
                hub_mp3.write_bytes(b"N" * 4096)
                return True, "exported"

            # Case A: sync-gdrive.sh times out, but Drive probe confirms canonical file landed -> synced!
            landed_drive = {
                "checked": True, "exists": True, "meta_exists": True,
                "size": 4096, "size_kb": 4, "mtime_iso": "2026-12-17 06:24:20",
                "conflicts": [], "error": "", "timed_out": False,
            }
            with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                 mock.patch.object(ingest_server, "PROJECT_ROOT", root), \
                 mock.patch.object(ingest_server, "resolve_hub_pickup_dir", return_value=hub_audio), \
                 mock.patch.object(ingest_server, "export_podcast_to_gdrive", side_effect=_fake_export), \
                 mock.patch.object(ingest_server, "_wait_for_bisync_lock_release", return_value=True), \
                 mock.patch.object(ingest_server.shutil, "which", return_value="/usr/bin/bash"), \
                 mock.patch.object(ingest_server.subprocess, "run", side_effect=subprocess.TimeoutExpired("bash", 900)), \
                 mock.patch.object(ingest_server, "_probe_gdrive_podcast_file", return_value=landed_drive):
                res_ok = ingest_server.sync_podcast_to_drive("254")
                self.assertTrue(res_ok["success"])
                self.assertTrue(res_ok["drive_synced"])
                self.assertEqual(res_ok["state"], "synced")

            # Case B: Both sync and probe time out -> pending_verification (NOT failed!)
            timeout_drive = {
                "checked": True, "exists": False, "meta_exists": False,
                "size": 0, "size_kb": 0, "mtime_iso": "",
                "conflicts": [], "error": "rclone lsl timed out after 90s", "timed_out": True,
            }
            with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                 mock.patch.object(ingest_server, "PROJECT_ROOT", root), \
                 mock.patch.object(ingest_server, "resolve_hub_pickup_dir", return_value=hub_audio), \
                 mock.patch.object(ingest_server, "export_podcast_to_gdrive", side_effect=_fake_export), \
                 mock.patch.object(ingest_server, "_wait_for_bisync_lock_release", return_value=True), \
                 mock.patch.object(ingest_server.shutil, "which", return_value="/usr/bin/bash"), \
                 mock.patch.object(ingest_server.subprocess, "run", side_effect=subprocess.TimeoutExpired("bash", 900)), \
                 mock.patch.object(ingest_server, "_probe_gdrive_podcast_file", return_value=timeout_drive):
                res_pend = ingest_server.sync_podcast_to_drive("254")
                self.assertEqual(res_pend["state"], "pending_verification")
                self.assertNotIn("Drive sync FAILED", res_pend["message"])

    def test_252_save_and_load_podcast_edit_persists_hub_and_local_and_pre_slices_skip_cuts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            hub_root = root / "dd_hub"
            with mock.patch.object(ingest_server, "SRC_DIR", src_dir), \
                 mock.patch.object(ingest_server, "get_dd_hub_root", return_value=hub_root):
                ok = ingest_server.save_podcast_edit("254", {
                    "cuts": [
                        {"id": "c1", "start": 0.0, "end": 10.0, "text": "intro"},
                        {"id": "c2", "start": 40.0, "end": 49.0, "text": "mission"},
                    ],
                    "stings": [],
                })
                self.assertTrue(ok)
                self.assertTrue((hub_root / "episodes" / "254" / "podcast_edit.json").exists())

                # Restore c2 -> save -> reload
                ok2 = ingest_server.save_podcast_edit("254", {
                    "cuts": [{"id": "c1", "start": 0.0, "end": 10.0, "text": "intro"}],
                    "stings": [],
                })
                self.assertTrue(ok2)
                reloaded = ingest_server.load_podcast_edit("254")
                self.assertEqual([c["id"] for c in reloaded["cuts"]], ["c1"])

        # _build_pre_slices must skip cut [92.0, 98.0] right before sting at 100.0
        pre = ingest_server._build_pre_slices(100.0, 10.0, [(92.0, 98.0)])
        total_pre = sum(d for _, d in pre)
        self.assertAlmostEqual(total_pre, 10.0, places=1)
        for ps, pd in pre:
            # No slice may overlap (92.0, 98.0)
            self.assertFalse(ps < 98.0 and (ps + pd) > 92.0, f"Pre-slice {(ps, pd)} overlaps cut (92, 98)")

    def test_252_restore_cut_dom_handler_waits_for_save_and_handles_failure_honestly(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        html = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")
        self.assertIn("handleCutWordClick(", html)
        self.assertIn("async function restoreCutById(", html)
        self.assertIn("Pending Check", html)
        self.assertIn("Syncing...", html)
        self.assertIn("function pollPodcastDriveStatus(", html)

        js = "\n".join(re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.DOTALL))

        def _extract(name):
            m = re.search(rf'(?:async\s+)?function\s+{re.escape(name)}\s*\([^)]*\)\s*\{{', js)
            self.assertIsNotNone(m, f"Missing {name}")
            depth, i = 0, m.end() - 1
            while i < len(js):
                if js[i] == '{':
                    depth += 1
                elif js[i] == '}':
                    depth -= 1
                    if depth == 0:
                        return js[m.start():i + 1]
                i += 1
            raise AssertionError(f"Unclosed {name}")

        harness = "\n\n".join(_extract(n) for n in ("savePodcastEditToServer", "restoreCutById", "undoLastCut")) + r"""
let selectedEpisode = { filename: '254.md' };
let currentPodcastData = {
    edit: {
        cuts: [
            { id: 'c1', start: 0, end: 10, text: 'intro cut' },
            { id: 'c2', start: 40.16, end: 49.34, text: 'which is exactly the mission' },
        ],
        stings: []
    }
};
let toasts = [];
let renders = 0;
function showToast(msg, opts) { toasts.push({ msg, opts }); }
function renderPodcastStudioView() { renders++; }

let failSave = true;
global.fetch = async (url, opts) => {
    const body = JSON.parse(opts.body);
    if (failSave) return { ok: false, status: 500, json: async () => ({ success: false }) };
    return { ok: true, status: 200, json: async () => ({ success: true, edit: body.edit }) };
};

(async () => {
    // 1. If save fails (500), cut must remain and error toast shown (no false 'Restored cut')
    await restoreCutById('c2', 40.16, 49.34);
    if (currentPodcastData.edit.cuts.length !== 2) throw new Error('Cut was dropped despite failed save');
    if (toasts[0].opts.level !== 'error') throw new Error('Expected error toast on failed restore save');

    // 2. If save succeeds (200), c2 is removed, persisted, and UI re-rendered
    failSave = false;
    await restoreCutById('c2', 40.16, 49.34);
    if (currentPodcastData.edit.cuts.length !== 1 || currentPodcastData.edit.cuts[0].id !== 'c1') {
        throw new Error('Expected c2 removed and c1 kept');
    }
    if (renders !== 1) throw new Error('Expected UI rerender after persisted restore');
    if (!toasts[1].msg.includes('Restored cut')) throw new Error('Expected Restored cut toast');
    console.log('ISSUES_251_252_DOM_OK');
})().catch(e => { console.error(e); process.exit(1); });
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(harness)
            tmp_js = tf.name
        try:
            proc = subprocess.run([node, tmp_js], capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"DOM harness failed:\n{proc.stderr}")
            self.assertIn("ISSUES_251_252_DOM_OK", proc.stdout)
        finally:
            os.unlink(tmp_js)


if __name__ == "__main__":
    unittest.main()
