"""Unit tests for scripts/verify_post_push.py (Issue 181).

All tests run in isolated temporary git repositories (including local bare remotes)
so they are 100% read-only against real clones, GitHub remotes, and dd_hub.
"""
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VERIFY_SCRIPT = REPO_ROOT / "scripts" / "verify_post_push.py"
FANOUT_SCRIPT = REPO_ROOT / "scripts" / "check_fanout.py"


def _load_verify_module():
    spec = importlib.util.spec_from_file_location("verify_post_push", str(VERIFY_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["verify_post_push"] = mod
    spec.loader.exec_module(mod)
    return mod


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_repo_with_bare_remote(work: Path, bare: Path) -> None:
    bare.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    work.mkdir(parents=True, exist_ok=True)
    _git(work, "init", "-b", "master")
    _git(work, "config", "user.email", "test@example.com")
    _git(work, "config", "user.name", "Test Builder")
    _git(work, "remote", "add", "origin", str(bare))


class TestVerifyPostPush(unittest.TestCase):
    def setUp(self):
        self.vpp = _load_verify_module()
        self.tmp = Path(tempfile.mkdtemp(prefix="vpp_test_"))
        self.dd = self.tmp / "deepDive"
        self.md = self.tmp / "mdIngest"
        self.dd_bare = self.tmp / "deepDive.git"
        self.md_bare = self.tmp / "mdIngest.git"

        _init_repo_with_bare_remote(self.dd, self.dd_bare)
        _init_repo_with_bare_remote(self.md, self.md_bare)

        # Shared mirrored files
        for repo in (self.dd, self.md):
            (repo / "ingest" / "tests").mkdir(parents=True, exist_ok=True)
            (repo / "ddma").mkdir(parents=True, exist_ok=True)
            (repo / "rclone").mkdir(parents=True, exist_ok=True)
            (repo / "scripts").mkdir(parents=True, exist_ok=True)
            (repo / "ingest" / "server.py").write_text("# server v1\n", encoding="utf-8")
            (repo / "ddma" / "ddma.py").write_text("# ddma v1\n", encoding="utf-8")
            for rf in ("bisync-filters.txt", "disable-sync.sh", "sync-gdrive.sh", "sync-lease.sh"):
                (repo / "rclone" / rf).write_text(f"# {rf}\n", encoding="utf-8")
            (repo / "settings.template.json").write_text('{"dd_hub_root": ""}\n', encoding="utf-8")
            (repo / "requirements.txt").write_text("pytest\n", encoding="utf-8")
            (repo / "scripts" / "verify_post_push.py").write_text(
                VERIFY_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8"
            )
            (repo / "scripts" / "smoke_regression.py").write_text("# smoke v1\n", encoding="utf-8")
            (repo / "ingest" / "tests" / "test_smoke.py").write_text(
                "import unittest\n\nclass Smoke(unittest.TestCase):\n"
                "    def test_ok(self):\n        self.assertEqual(1 + 1, 2)\n",
                encoding="utf-8",
            )

        # deepDive-only files: check_fanout.py + spec with Build Summary
        fanout_src = FANOUT_SCRIPT if FANOUT_SCRIPT.exists() else (REPO_ROOT.parent / "deepDive" / "scripts" / "check_fanout.py")
        if fanout_src.exists():
            shutil.copy2(fanout_src, self.dd / "scripts" / "check_fanout.py")
        else:
            # Minimal real byte-compare checker when running in a standalone mdIngest clone
            (self.dd / "scripts" / "check_fanout.py").write_text(
                "import os, sys\nfrom pathlib import Path\n"
                "dd = Path(os.environ['DEEPDIVE_DIR'])\n"
                "md = Path(os.environ['MDINGEST_DIR'])\n"
                "if (dd / 'ingest' / 'server.py').read_bytes() != (md / 'ingest' / 'server.py').read_bytes():\n"
                "    print('FAIL (modified copy -- blob mismatch): ingest/server.py')\n"
                "    sys.exit(1)\n"
                "print('ok: ingest/server.py -> ingest/server.py')\n"
                "print('All pairs in sync.')\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )

        (self.dd / "defect-specs").mkdir(parents=True, exist_ok=True)
        (self.dd / "defect-specs" / "deepdive-spec-issue-181-test.md").write_text(
            "# Test Spec\n\n## Build Summary\n- Verified all checks cleanly.\n",
            encoding="utf-8",
        )

        for repo in (self.dd, self.md):
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "initial")
            _git(repo, "push", "-u", "origin", "master")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_checks_pass_and_exit_zero(self):
        rc = self.vpp.main([
            "--deepdive", str(self.dd),
            "--mdingest", str(self.md),
            "--tests", "ingest/tests/test_smoke.py",
        ])
        self.assertEqual(rc, 0)

    def test_remote_head_mismatch_fails(self):
        # Local commit in deepDive NOT pushed to bare remote
        (self.dd / "README.md").write_text("unpushed\n", encoding="utf-8")
        _git(self.dd, "add", "README.md")
        _git(self.dd, "commit", "-m", "unpushed")

        res = self.vpp.check_remote_heads(self.dd, self.md)
        self.assertFalse(res.passed)
        self.assertIn("MISMATCH", "\n".join(res.details))

    def test_fanout_drift_fails(self):
        (self.md / "ingest" / "server.py").write_text("# drifted\n", encoding="utf-8")
        res = self.vpp.check_fanout_parity(self.dd, self.md)
        self.assertFalse(res.passed)

    def test_spec_missing_build_summary_fails(self):
        (self.dd / "defect-specs" / "deepdive-spec-issue-181-test.md").write_text(
            "# Test Spec\n\nNo summary yet.\n", encoding="utf-8"
        )
        res = self.vpp.check_spec_and_summary(self.dd, self.md)
        self.assertFalse(res.passed)
        self.assertIn("Build Summary", "\n".join(res.details))

    def test_mdingest_plan_and_media_leakage_fails(self):
        (self.md / "ddma" / "plan.json").write_text("{}\n", encoding="utf-8")
        (self.md / "ddma" / "leak.mp4").write_bytes(b"fake-mp4")
        res = self.vpp.check_mdingest_no_leakage(self.md)
        self.assertFalse(res.passed)
        joined = "\n".join(res.details)
        self.assertIn("ddma/plan.json", joined)
        self.assertIn("ddma/leak.mp4", joined)

    def test_dirty_tree_residue_reported_and_never_deleted(self):
        untracked = self.dd / "untracked_residue.txt"
        untracked.write_text("keep me\n", encoding="utf-8")
        dirty, _ = self.vpp.collect_repo_residue(self.dd)
        self.assertTrue(any("untracked_residue.txt" in d for d in dirty))
        self.assertTrue(untracked.exists())

    def test_unexpected_test_failure_causes_nonzero_exit(self):
        bad_test = self.dd / "ingest" / "tests" / "test_fail_sample.py"
        bad_test.write_text(
            "import unittest\n\nclass Bad(unittest.TestCase):\n"
            "    def test_boom(self):\n        self.assertEqual(1, 2)\n",
            encoding="utf-8",
        )
        rc = self.vpp.main([
            "--deepdive", str(self.dd),
            "--mdingest", str(self.md),
            "--tests", "ingest/tests/test_fail_sample.py",
        ])
        self.assertNotEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
