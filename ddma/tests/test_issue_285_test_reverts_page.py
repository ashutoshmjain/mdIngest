#!/usr/bin/env python3
"""Issue 285 — the test suite must never revert the 253 vertical page.

- Guard: a rebuilt player block carries exactly the player manifest's srcs
  (no downgrade vertical->horizontal, no dropped clip).
- Fence: no test may call migrate_episode_page against the real tree
  (fixture-rooted only); the 267 revert is the reason.
"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
sys.path.insert(0, str(REPO_ROOT / "ddma"))

import clips_player as cp  # noqa: E402
import carousel_sync as cs  # noqa: E402


def _fixture_repo_299():
    """Tmp repo root with a vertical-mixed episode (>= floor, no collisions)."""
    root = Path(tempfile.mkdtemp(prefix="i285_"))
    plan = {"parts": [
        {"num": 0, "title": "Zero Part", "vertical_published": True},
        {"num": 1, "title": "One Part", "vertical_published": True},
        {"num": 2, "title": "Two Part"},
    ]}
    pdir = root / "ddma" / "projects" / "episode_299"
    pdir.mkdir(parents=True)
    (pdir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    cdir = root / "src" / "ddma" / "docs" / "episodes" / "299" / "clips"
    cdir.mkdir(parents=True)
    for name in ("299-0-vertical.mp4", "299-1-vertical.mp4", "299-2.mp4"):
        with open(cdir / name, "wb") as fh:
            fh.write(b"\x00" * 16)
    # Seed with the pre-285 legacy block (horizontal-only, no formats):
    # the sync must upgrade it to verticals.
    legacy = cp.build_derived_clips("299", [0, 1, 2],
                                    {0: "Zero Part", 1: "One Part",
                                     2: "Two Part"})
    block = cp.render_player_block(299, legacy, trailer=cp.EP_SOCIALS_TRAILER)
    (root / "src" / "299.md").write_text(
        "# Ep 299\n\n<!-- VIDEO_STRIP_START -->\n"
        + block + "<!-- VIDEO_STRIP_END -->\n", encoding="utf-8")
    return root


class TestIssue285PageManifestGuard(unittest.TestCase):
    def setUp(self):
        self.root = _fixture_repo_299()
        self.addCleanup(shutil.rmtree, str(self.root), True)

    def test_sync_block_matches_manifest_srcs(self):
        res = cs.sync_episode_carousel(str(self.root), "299")
        self.assertTrue(res.get("success"), res)
        text = (self.root / "src" / "299.md").read_text(encoding="utf-8")
        block_srcs = set(re.findall(
            r'ddma/docs/episodes/299/clips/299-[^"\s]+\.mp4', text))
        manifest = cs.player_manifest(str(self.root), "299")
        self.assertEqual(block_srcs, set(c["src"] for c in manifest["clips"]))

    def test_legacy_render_would_fail_the_guard(self):
        # The pre-285 derive (horizontal-only, no formats) drops clip 0 and
        # downgrades the verticals: its src set != manifest src set, so the
        # R3 guard rejects exactly this output.
        manifest = cs.player_manifest(str(self.root), "299")
        manifest_srcs = set(c["src"] for c in manifest["clips"])
        hnums = [0, 1, 2]
        titles = {0: "Zero Part", 1: "One Part", 2: "Two Part"}
        legacy = cp.build_derived_clips("299", hnums, titles)
        legacy_block = cp.render_player_block(299, legacy, trailer="")
        legacy_srcs = set(re.findall(
            r'ddma/docs/episodes/299/clips/299-[^"\s]+\.mp4', legacy_block))
        self.assertNotEqual(legacy_srcs, manifest_srcs)
        self.assertTrue(manifest_srcs - legacy_srcs)


class TestIssue285NoRealTreeWrites(unittest.TestCase):
    def test_migrate_calls_are_fixture_rooted(self):
        # Fence: every migrate_episode_page call in the test tree must live
        # in a file that also builds tmp fixtures (tempfile/mkdtemp).
        offenders = []
        for base in (REPO_ROOT / "ddma" / "tests", REPO_ROOT / "ingest" / "tests"):
            if not base.is_dir():
                continue
            for p in sorted(base.glob("test_*.py")):
                if p.name == Path(__file__).name:
                    continue  # this scanner only mentions the call in literals
                text = p.read_text(encoding="utf-8")
                if "migrate_episode_page(" in text and "mkdtemp" not in text:
                    offenders.append(p.name)
        self.assertEqual(offenders, [])

    def test_no_hardcoded_real_253_migrate(self):
        # The exact 267 revert shape must never come back: a migrate call
        # pointed at the real src/253.md.
        offenders = []
        for base in (REPO_ROOT / "ddma" / "tests", REPO_ROOT / "ingest" / "tests"):
            if not base.is_dir():
                continue
            for p in sorted(base.glob("test_*.py")):
                if p.name == Path(__file__).name:
                    continue  # this scanner only mentions the shape in literals
                text = p.read_text(encoding="utf-8")
                if 'src" / "253.md' in text:
                    if "migrate_episode_page(" in text:
                        offenders.append(p.name)
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
