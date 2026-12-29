#!/usr/bin/env python3
"""Issue 288 — a newly published vertical must land in the manifest.

Regression test for the 253-7 shape: the vertical file was committed by
the publish while player.json and the episode page still listed only
clips 0-6. Cause chain: (a) the manifest was computed before the file
was staged (git-tracked-only website set), and/or (b) the publish was
served by a stale curator predating the stage-before-manifest fix.

Covers, on a tmp git repo (never the real tree, no servers):
- untracked vertical file -> manifest excludes the clip (the trap);
- staged-then-manifest (the fixed publish order) -> clip listed vertical
  and the downgrade guard is clean;
- stale on-disk manifest (clip missing) with tracked+flagged file ->
  assert_no_tracked_vertical_downgrade flags exactly that clip.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))

import carousel_sync as C  # noqa: E402


def _git(root, *args):
    r = subprocess.run(["git"] + list(args), cwd=str(root),
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise AssertionError("git %s failed: %s" % (args, r.stderr[-500:]))
    return r.stdout.strip()


class TestIssue288NewClipManifest(unittest.TestCase):
    def _fixture_repo(self):
        if not shutil.which("git"):
            self.skipTest("no git on PATH")
        root = Path(tempfile.mkdtemp(prefix="i288_"))
        self.addCleanup(shutil.rmtree, str(root), True)
        _git(root, "init", "-q")
        _git(root, "config", "user.email", "test@test")
        _git(root, "config", "user.name", "test")
        _git(root, "config", "commit.gpgsign", "false")
        plan = {"parts": [
            {"num": 0, "title": "Zero", "vertical_published": True},
            {"num": 1, "title": "One", "vertical_published": True},
        ]}
        pdir = root / "ddma" / "projects" / "episode_299"
        pdir.mkdir(parents=True)
        (pdir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        cdir = root / "src" / "ddma" / "docs" / "episodes" / "299" / "clips"
        cdir.mkdir(parents=True)
        with open(cdir / "299-0-vertical.mp4", "wb") as fh:
            fh.write(b"\x00" * 16)
        with open(cdir / "299-0.mp4", "wb") as fh:
            fh.write(b"\x00" * 16)
        with open(cdir / "299-1.mp4", "wb") as fh:
            fh.write(b"\x00" * 16)
        # Player-format seed page (Issue 260 format): the player block is
        # rebuilt wholesale by _sync_player_page, so the seed carries one
        # clip and the socials trailer; clip 1 arrives via the sync.
        (root / "src" / "299.md").write_text(
            "# Ep 299\n\n<!-- VIDEO_STRIP_START -->\n"
            '<div class="oph-cliplist-wrap">\n'
            '  <div class="oph-cliplist">\n'
            '    <button class="oph-clipbtn" data-clip="0"'
            ' onclick="window.oph_clip_select(0)">299-0 Zero</button>\n'
            "  </div>\n"
            '  <div class="oph-clipstage"><video id="oph-clip-player">'
            '<source src="ddma/docs/episodes/299/clips/299-0.mp4">'
            "</video></div>\n"
            "</div>\n"
            "<script>\n"
            "  window.OPH_CLIPS_299 = [\n"
            '    { src: "ddma/docs/episodes/299/clips/299-0.mp4",'
            ' cap: "299-0 Zero", v: 0 },\n'
            "  ];\n"
            "</script>\n"
            "<!-- OPH_SOCIALS_START -->\n"
            "<center>socials</center>\n"
            "<!-- OPH_SOCIALS_END -->\n"
            "<!-- VIDEO_STRIP_END -->\n", encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "fixture")
        return root, cdir

    def _staged_vertical(self, root, cdir, num, title):
        with open(cdir / ("299-%d-vertical.mp4" % num), "wb") as fh:
            fh.write(b"\x00" * 16)
        plan_path = (root / "ddma" / "projects" / "episode_299" / "plan.json")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["parts"].append({"num": num, "title": title,
                              "vertical_published": True})
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        _git(root, "add", "--", str(plan_path.relative_to(root)),
             str((cdir / ("299-%d-vertical.mp4" % num)).relative_to(root)))

    def test_untracked_file_excluded_then_staged_included(self):
        # The trap (253-7 shape): flag set, file on disk but untracked ->
        # the tracked-only website set excludes it.
        root, cdir = self._fixture_repo()
        with open(cdir / "299-1-vertical.mp4", "wb") as fh:
            fh.write(b"\x00" * 16)
        manifest = C.player_manifest(str(root), "299")
        fmts = {c["num"]: c["format"] for c in manifest["clips"]}
        self.assertNotEqual(fmts.get(1), "vertical")
        # The fixed publish order (stage BEFORE manifest, Issue 287):
        # once staged, the same computation lists it vertical.
        _git(root, "add", "--",
             str((cdir / "299-1-vertical.mp4").relative_to(root)))
        manifest = C.player_manifest(str(root), "299")
        fmts = {c["num"]: c["format"] for c in manifest["clips"]}
        self.assertEqual(fmts.get(1), "vertical")

    def test_new_clip_end_to_end_write_then_guard_clean(self):
        # Full new-clip flow: stage file -> write manifest -> page sync ->
        # guard clean; page carries the new vertical src.
        import importlib.util
        _spec = importlib.util.spec_from_file_location(
            "clips_player",
            str(REPO_ROOT / "ingest" / "clips_player.py"))
        sys.modules["clips_player"] = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(sys.modules["clips_player"])
        root, cdir = self._fixture_repo()
        self._staged_vertical(root, cdir, 1, "One")
        changed, _path, manifest = C.write_player_manifest(str(root), "299")
        self.assertTrue(changed)
        res = C.sync_episode_carousel(str(root), "299")
        self.assertTrue(res.get("success"), res)
        self.assertIn(1, res.get("after", []))
        text = (root / "src" / "299.md").read_text(encoding="utf-8")
        self.assertIn("299-1-vertical.mp4", text)
        self.assertEqual(
            C.assert_no_tracked_vertical_downgrade(str(root), "299"), [])

    def test_stale_manifest_flags_new_clip(self):
        # Stale disk manifest (clip missing) with tracked+flagged file ->
        # the guard names exactly that clip (the 253-7 detection).
        root, cdir = self._fixture_repo()
        self._staged_vertical(root, cdir, 1, "One")
        C.write_player_manifest(str(root), "299")
        mpath = C.manifest_path(str(root), "299")
        disk = json.loads(Path(mpath).read_text(encoding="utf-8"))
        disk["clips"] = [c for c in disk["clips"] if c["num"] != 1]
        Path(mpath).write_text(json.dumps(disk), encoding="utf-8")
        self.assertEqual(
            C.assert_no_tracked_vertical_downgrade(str(root), "299"), [1])

    def test_curator_sha_present(self):
        sys.path.insert(0, str(REPO_ROOT / "ddma" / "scratch"))
        import run_curator as RC
        self.assertTrue(isinstance(RC.CURATOR_CODE_SHA, str))
        self.assertTrue(len(RC.CURATOR_CODE_SHA) > 0)


if __name__ == "__main__":
    unittest.main()
