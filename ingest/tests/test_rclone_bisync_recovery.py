"""Issue 189: rclone/sync-gdrive.sh guarded auto-resync recovery & safety tests.

Runs real `rclone bisync` against isolated `/tmp` local-to-local directories
(zero network/Drive calls, deterministic, fast).
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SYNC_SCRIPT = REPO_ROOT / "rclone" / "sync-gdrive.sh"
FILTERS_FILE = REPO_ROOT / "rclone" / "bisync-filters.txt"


@unittest.skipUnless(shutil.which("rclone") and shutil.which("flock"), "rclone/flock required")
class TestRcloneBisyncRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="test_issue_189_")
        self.root = Path(self.tmp.name)
        self.p1 = self.root / "local_hub"
        self.p2 = self.root / "remote_hub"
        self.wd = self.root / "workdir"
        self.bak = self.root / "backups"
        self.log = self.root / "bisync.log"
        self.lock = self.root / "bisync.lock"
        self.filters = self.root / "bisync-filters.txt"
        shutil.copy2(FILTERS_FILE, self.filters)
        for d in (self.p1, self.p2, self.wd, self.bak):
            d.mkdir(parents=True, exist_ok=True)
        # Seed one baseline file so bisync has non-empty trees
        (self.p1 / "episodes" / "250").mkdir(parents=True, exist_ok=True)
        (self.p1 / "episodes" / "250" / "baseline.txt").write_text("v1\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _env(self, **overrides):
        env = dict(os.environ)
        env.update({
            "DD_HUB_LOCAL": str(self.p1),
            "DD_HUB_REMOTE": str(self.p2),
            "FILTERS_FILE": str(self.filters),
            "RCLONE_HUB_LOG": str(self.log),
            "RCLONE_HUB_LOCK": str(self.lock),
            "RCLONE_BACKUP_ROOT": str(self.bak),
            "RCLONE_WORKDIR": str(self.wd),
            "RCLONE_MAX_DELETES": "10",
            "RCLONE_AUTO_RESYNC": "1",
        })
        env.update(overrides)
        return env

    def _run(self, *args, **env_overrides):
        return subprocess.run(
            ["bash", str(SYNC_SCRIPT), *args],
            env=self._env(**env_overrides),
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_missing_listings_triggers_guarded_autoresync_and_recovers(self):
        # 1. Establish initial baseline via explicit --resync
        r0 = self._run("--resync")
        self.assertEqual(r0.returncode, 0, self.log.read_text(encoding="utf-8"))
        self.assertTrue((self.p2 / "episodes" / "250" / "baseline.txt").exists())

        # 2. Simulate Issue 189 corruption: real .lst renamed to .lst-err while .lst-dry lingers
        lst_files = list(self.wd.glob("*.lst"))
        self.assertGreaterEqual(len(lst_files), 2)
        for lf in lst_files:
            shutil.copy2(lf, str(lf) + "-dry")
            lf.rename(str(lf) + "-err")

        # 3. Add stranded 250-12 segment + sidecar on Path1 (WSL)
        ep_dir = self.p1 / "episodes" / "250"
        (ep_dir / "250-12-segment.mp4").write_bytes(b"SEGMENT-BYTES-250-12")
        (ep_dir / "250-12-segment.json").write_text('{"clip": 12}\n', encoding="utf-8")

        # 4. Run normal sync (no --resync) -> must auto-recover via guarded --resync
        r1 = self._run()
        log_txt = self.log.read_text(encoding="utf-8")
        self.assertEqual(r1.returncode, 0, log_txt)
        self.assertIn("AUTO-RESYNC: missing prior bisync listings detected", log_txt)
        self.assertIn("OK: AUTO-RESYNC completed", log_txt)
        self.assertTrue((self.p2 / "episodes" / "250" / "250-12-segment.mp4").exists())
        self.assertTrue((self.p2 / "episodes" / "250" / "250-12-segment.json").exists())
        # Timestamped backup created for local files in the resync plan
        self.assertTrue(any(self.bak.rglob("250-12-segment.mp4")), "expected local backup before resync")
        # Real .lst listings restored
        self.assertGreaterEqual(len(list(self.wd.glob("*.lst"))), 2)

        # 5. Next normal incremental bisync succeeds cleanly WITHOUT auto-resync
        log_before = len(log_txt)
        r2 = self._run()
        new_log = self.log.read_text(encoding="utf-8")[log_before:]
        self.assertEqual(r2.returncode, 0, new_log)
        self.assertIn("OK: bisync completed", new_log)
        self.assertNotIn("AUTO-RESYNC", new_log)

    def test_dry_run_failure_does_not_clobber_real_workdir_listings(self):
        r0 = self._run("--resync")
        self.assertEqual(r0.returncode, 0)
        before = sorted(p.name for p in self.wd.glob("*.lst"))
        self.assertGreaterEqual(len(before), 2)

        # Trigger a failing dry-run against a bogus remote
        r1 = self._run("--dry-run", DD_HUB_REMOTE="nonexistent_remote_189:dd_hub")
        self.assertNotEqual(r1.returncode, 0)
        after = sorted(p.name for p in self.wd.glob("*.lst"))
        self.assertEqual(before, after, "failed dry-run must never destroy real .lst files")

    def test_mass_delete_abort_guard_blocks_and_never_autoresyncs(self):
        # Seed enough kept files so deleting 3 stays under rclone's built-in 50%
        # limit and specifically exercises our MAX_DELETES=1 abort guard (exit 2).
        for i in range(8):
            (self.p1 / f"keep_{i}.txt").write_text(f"k{i}\n", encoding="utf-8")
        for i in range(3):
            (self.p1 / f"del_{i}.txt").write_text(f"d{i}\n", encoding="utf-8")
        self.assertEqual(self._run("--resync").returncode, 0)

        for i in range(3):
            (self.p1 / f"del_{i}.txt").unlink()

        r = self._run(RCLONE_MAX_DELETES="1")
        log_txt = self.log.read_text(encoding="utf-8")
        self.assertEqual(r.returncode, 2, log_txt)
        self.assertIn("ABORT (exit 2)", log_txt)
        self.assertNotIn("AUTO-RESYNC", log_txt)
        # Remote files preserved
        for i in range(3):
            self.assertTrue((self.p2 / f"del_{i}.txt").exists())

    def test_non_listing_error_propagates_failure_without_autoresync(self):
        r = self._run(DD_HUB_REMOTE="nonexistent_remote_189:dd_hub")
        log_txt = self.log.read_text(encoding="utf-8")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("FAIL", log_txt)
        self.assertNotIn("AUTO-RESYNC", log_txt)


if __name__ == "__main__":
    unittest.main()
