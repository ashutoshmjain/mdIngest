"""Issue 264 — Publish appends old carousel card above left-list player.


Live defect: publishing 252-11 bootstrapped an old single-card carousel
above the player (two VIDEO_STRIP blocks) instead of rebuilding the player
in place. Root causes fixed: (a) the running curator predated the Issue-263
player branch (per-request import is served from sys.modules — a stale
process keeps the old path); (b) a second live /api/episode/sync_clips
route (legacy strip builder) shadowed the player-aware one.

This file pins: one route, legacy builder retired from endpoints, detector
matches the committed player shapes, publish-new-clip rebuilds the player
only, no silent fallback, and the staged-unpublished push guard.
"""

import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import carousel_sync as C  # noqa: E402
import clips_player as cp  # noqa: E402


def _has_git():
    return shutil.which("git") is not None


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True,
                   capture_output=True, timeout=60)


def _player_fixture(ep="250", page_nums=(0, 1, 2, 3), mp4_extra=(),
                    published=(), nl="\n"):
    """Tmp repo root: player page + mp4s on disk + plan. Returns (root, hub)."""
    root = Path(tempfile.mkdtemp(prefix="i264_"))
    hub = root / "hub"
    hub.mkdir()
    titles = {n: "Part %d" % n for n in list(page_nums) + list(mp4_extra)}
    clips = cp.build_derived_clips(ep, page_nums, titles)
    block = cp.render_player_block(int(ep), clips, trailer=cp.EP_SOCIALS_TRAILER)
    page = ("# Ep " + ep + nl + nl + "<!-- VIDEO_STRIP_START -->" + nl
            + block + "<!-- VIDEO_STRIP_END -->" + nl)
    (root / "src").mkdir(parents=True)
    (root / "src" / ("%s.md" % ep)).write_text(page, encoding="utf-8")
    clips_dir = root / "src" / "ddma" / "docs" / "episodes" / ep / "clips"
    clips_dir.mkdir(parents=True)
    for n in list(page_nums) + list(mp4_extra):
        (clips_dir / ("%s-%d.mp4" % (ep, n))).write_bytes(b"\x00" * 32)
    plan = [{"num": n, "title": titles[n], "locked": True,
             "mosaic_run_id": "run-%d" % n,
             "published": (n in published)}
            for n in sorted(set(list(page_nums) + list(mp4_extra)))]
    proj = root / "ddma" / "projects" / ("episode_%s" % ep)
    proj.mkdir(parents=True)
    (proj / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return root, hub


class TestIssue264PublishPlayerNoDup(unittest.TestCase):
    def test_single_sync_clips_route(self):
        server = (REPO_ROOT / "ingest" / "server.py").read_text(encoding="utf-8")
        self.assertEqual(server.count('if path == "/api/episode/sync_clips"'), 1)

    def test_legacy_strip_builder_retired_from_endpoints(self):
        # The legacy rebuild survives only behind rebuild_strip=True for
        # explicit callers; every endpoint call site must pass False, so
        # carousel_sync is the single strip writer on all live paths.
        server = (REPO_ROOT / "ingest" / "server.py").read_text(encoding="utf-8")
        calls = [ln.strip() for ln in server.splitlines()
                 if "sync_episode_clips_and_markdown(" in ln
                 and not ln.strip().startswith("def ")]
        self.assertTrue(calls, "no call sites found")
        for ln in calls:
            self.assertIn("rebuild_strip=False", ln, "legacy path used: %s" % ln)

    def test_detector_matches_committed_player_shapes(self):
        # Issue 283: the 253 page picks up published verticals + clip 0.
        # Issue 288: clip 7 repaired into the page.
        for ep, want in (("252", list(range(15))), ("253", [0, 1, 2, 3, 4, 5, 6, 7])):
            p = REPO_ROOT / "src" / ("%s.md" % ep)
            if not p.exists():
                self.skipTest("no src/%s.md in this clone" % ep)
            text = p.read_text(encoding="utf-8")
            if "oph-cliplist-wrap" not in text:
                self.skipTest("player not in this clone (deepDive-only content)")
            self.assertTrue(C._page_has_player(text, ep), "detector misses %s" % ep)
            self.assertEqual(C._list_page_clip_nums(text, ep), want)

    def test_publish_new_clip_rebuilds_player_only(self):
        root, hub = self._make_publish_env()
        self.addCleanup(shutil.rmtree, str(root), True)
        status, detail = C.sync_carousel_card(str(root), "250", 4, hub_root=str(hub))
        self.assertEqual(status, "card added", detail)
        text = (root / "src" / "250.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("<!-- VIDEO_STRIP_START -->"), 1)
        self.assertEqual(text.count("<!-- VIDEO_STRIP_END -->"), 1)
        self.assertNotIn("video-carousel-container", text)
        self.assertNotIn("oph_play_toggle", text)
        self.assertNotIn("autoplay", text)
        self.assertEqual(C._list_page_clip_nums(text, "250"), [0, 1, 2, 3, 4])
        self.assertEqual(text.count("TikTok"), 1)  # socials trailer not duplicated
        # Idempotent rerun.
        raw = (root / "src" / "250.md").read_bytes()
        status2, _d2 = C.sync_carousel_card(str(root), "250", 4, hub_root=str(hub))
        self.assertEqual(status2, "already present")
        self.assertEqual((root / "src" / "250.md").read_bytes(), raw)

    def _make_publish_env(self):
        root, hub = _player_fixture(page_nums=(0, 1, 2, 3), mp4_extra=(4,),
                                    published=(4,))
        return root, hub

    def test_no_markers_no_silent_fallback(self):
        root, hub = _player_fixture(page_nums=(0, 1, 2), mp4_extra=(3,))
        self.addCleanup(shutil.rmtree, str(root), True)
        page = root / "src" / "250.md"
        text = page.read_text(encoding="utf-8").replace("<!-- VIDEO_STRIP_END -->", "")
        page.write_text(text, encoding="utf-8")
        res = C.sync_episode_carousel(str(root), "250", hub_root=str(hub))
        self.assertFalse(res["success"])
        self.assertIn("markers", res.get("error", ""))
        # Nothing bootstrapped: still exactly one START, no old carousel.
        after = page.read_text(encoding="utf-8")
        self.assertEqual(after.count("<!-- VIDEO_STRIP_START -->"), 1)
        self.assertNotIn("video-carousel-container", after)

    def test_staged_unpublished_guard(self):
        if not _has_git():
            self.skipTest("git not available")
        root = Path(tempfile.mkdtemp(prefix="i264g_"))
        self.addCleanup(shutil.rmtree, str(root), True)
        # Explicit empty hub: the guard must read the fixture plan, never an
        # ambient hub plan leaked from another test's fixtures.
        empty_hub = root / "empty_hub"
        empty_hub.mkdir()
        (root / "src" / "ddma" / "docs" / "episodes" / "250" / "clips").mkdir(parents=True)
        proj = root / "ddma" / "projects" / "episode_250"
        proj.mkdir(parents=True)
        plan = [{"num": 0, "title": "Zero", "locked": True,
                 "mosaic_run_id": "r0", "published": True}]
        (proj / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        (root / "src" / "ddma" / "docs" / "episodes" / "250" / "clips" / "250-0.mp4"
         ).write_bytes(b"\x00" * 32)
        _git(root, "init", "-q")
        _git(root, "config", "user.email", "t@t.t")
        _git(root, "config", "user.name", "t")
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "base")
        # Published clip staged -> no warning.
        (root / "src" / "ddma" / "docs" / "episodes" / "250" / "clips" / "250-0.mp4"
         ).write_bytes(b"\x00" * 33)
        _git(root, "add", "-A")
        self.assertEqual(C.staged_unpublished_clip_warnings(str(root), hub_root=str(empty_hub)), [])
        _git(root, "reset", "-q")
        # Unpublished clip staged -> warning names it.
        plan.append({"num": 1, "title": "One", "locked": True,
                     "mosaic_run_id": "r1"})
        (proj / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        (root / "src" / "ddma" / "docs" / "episodes" / "250" / "clips" / "250-1.mp4"
         ).write_bytes(b"\x00" * 32)
        _git(root, "add", "-A")
        warns = C.staged_unpublished_clip_warnings(str(root), hub_root=str(empty_hub))
        self.assertEqual(len(warns), 1)
        self.assertIn("250-1.mp4", warns[0])
        self.assertIn("published", warns[0])

    def test_old_page_still_card_path(self):
        root, hub = _player_fixture(page_nums=(0,), mp4_extra=(1,))
        self.addCleanup(shutil.rmtree, str(root), True)
        page = root / "src" / "250.md"
        text = page.read_text(encoding="utf-8")
        start = text.index("<!-- VIDEO_STRIP_START -->")
        end = text.index("<!-- VIDEO_STRIP_END -->") + len("<!-- VIDEO_STRIP_END -->")
        cards = C.render_video_strip(
            C.render_card("250", 0, "250-0 Part 0", nl="\n"), nl="\n")
        page.write_text(text[:start] + cards + text[end:], encoding="utf-8")
        plan_path = root / "ddma" / "projects" / "episode_250" / "plan.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        for c in plan:
            if c.get("num") == 1:
                c["published"] = True
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        status, _d = C.sync_carousel_card(str(root), "250", 1, hub_root=str(hub))
        self.assertEqual(status, "card added")
        after = page.read_text(encoding="utf-8")
        self.assertNotIn("oph-cliplist-wrap", after)
        self.assertEqual(C._list_page_clip_nums(after, "250"), [0, 1])


if __name__ == "__main__":
    unittest.main()
