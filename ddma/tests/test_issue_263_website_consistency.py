"""Issue 263 — clips website consistency root cause (Option A: GitHub-presence).

One explicit source set drives the player list: GitHub-tracked MP4s. The sync
learns the player format (no old-carousel bootstrap on player pages), status
reports the website set under website_clips (never "published") plus a
copyable divergence report (plan-ready vs website vs page).
"""

import io
import json
import os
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


class Issue263Fixture(unittest.TestCase):
    def _make_tree(self, ep="250", nl="\n", player=False, page_nums=(),
                   mp4s=(), plan_extra=None, git_init=False):
        root = Path(tempfile.mkdtemp(prefix="i263_"))
        hub = root / "hub"
        hub.mkdir()
        titles = {n: "Part %d" % n for n in list(page_nums) + list(mp4s)}
        titles.update({2: "Octo", 3: "Bracket", 4: "Catalog"})
        if player:
            clips = cp.build_derived_clips(ep, page_nums, titles)
            block = cp.render_player_block(int(ep), clips, trailer=cp.EP_SOCIALS_TRAILER)
            page = ("# Ep " + ep + nl + nl + "<!-- VIDEO_STRIP_START -->" + nl
                    + block + "<!-- VIDEO_STRIP_END -->" + nl)
        else:
            cards = nl.join(C.render_card(ep, n, titles.get(n, "Part %d" % n), nl=nl)
                            for n in page_nums)
            strip = C.render_video_strip(cards, nl=nl)
            page = "# Ep " + ep + nl + nl + strip + nl + "body" + nl
        (root / "src").mkdir(parents=True)
        (root / "src" / ("%s.md" % ep)).write_text(page, encoding="utf-8")
        clips_dir = root / "src" / "ddma" / "docs" / "episodes" / ep / "clips"
        clips_dir.mkdir(parents=True)
        for n in mp4s:
            (clips_dir / ("%s-%d.mp4" % (ep, n))).write_bytes(b"\x00" * 32)
        plan = []
        for n in sorted(set(list(page_nums) + list(mp4s) + [0, 1])):
            entry = {"num": n, "title": titles.get(n, "Part %d" % n),
                     "locked": n in (0, 1, 2, 3, 4),
                     "mosaic_run_id": ("run-%d" % n) if n in (0, 1, 2, 3, 4) else None}
            plan.append(entry)
        if plan_extra:
            plan.extend(plan_extra)
        proj = root / "ddma" / "projects" / ("episode_%s" % ep)
        proj.mkdir(parents=True)
        (proj / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        if git_init:
            _git(root, "init", "-q")
            _git(root, "config", "user.email", "t@t.t")
            _git(root, "config", "user.name", "t")
            _git(root, "add", "-A")
            _git(root, "commit", "-qm", "fixture")
        self.addCleanup(shutil.rmtree, str(root), True)
        return root, hub

    # -- website set ------------------------------------------------------
    def test_git_tracked_excludes_untracked(self):
        if not _has_git():
            self.skipTest("git not available")
        root, _ = self._make_tree(mp4s=(2, 3, 4), git_init=True)
        (root / "src" / "ddma" / "docs" / "episodes" / "250" / "clips" / "250-5.mp4"
         ).write_bytes(b"\x00" * 32)  # on disk, NOT committed
        nums, source = C.website_clip_nums(str(root), "250")
        self.assertEqual(source, "git-tracked")
        self.assertEqual(nums, [2, 3, 4])

    def test_disk_fallback_without_git(self):
        root, _ = self._make_tree(mp4s=(0, 2))
        (root / ".git").mkdir()  # not a repo; git ls-files fails -> fallback
        nums, source = C.website_clip_nums(str(root), "250")
        self.assertEqual(source, "disk")
        self.assertEqual(nums, [0, 2])

    # -- page parsing ------------------------------------------------------
    def test_page_parse_player_union_starts_above_zero(self):
        root, _ = self._make_tree(player=True, page_nums=(2, 3, 4), mp4s=(2, 3, 4))
        text = (root / "src" / "250.md").read_text(encoding="utf-8")
        self.assertEqual(C._list_page_clip_nums(text, "250"), [2, 3, 4])

    def test_page_parse_old_carousel_unchanged(self):
        root, _ = self._make_tree(player=False, page_nums=(0, 1), mp4s=(0, 1))
        text = (root / "src" / "250.md").read_text(encoding="utf-8")
        self.assertEqual(C._list_page_clip_nums(text, "250"), [0, 1])

    # -- status + divergence -----------------------------------------------
    def test_status_keys_and_divergence(self):
        root, hub = self._make_tree(player=True, page_nums=(2, 3, 4), mp4s=(2, 3, 4))
        st = C.check_carousel_sync_status(str(root), "250", hub_root=str(hub))
        self.assertNotIn("published_clips", st)
        self.assertNotIn("published_count", st)
        self.assertEqual(st["website_clips"], [2, 3, 4])
        self.assertEqual(st["page_clips"], [2, 3, 4])
        self.assertTrue(st["in_sync"])
        self.assertEqual(st["website_source"], "disk")
        # Plan-ready is 0..4 (locked+mosaic); 0,1 have no MP4 -> named.
        self.assertEqual(st["plan_ready_clips"], [0, 1, 2, 3, 4])
        self.assertEqual(st["ready_missing_from_website"], [0, 1])
        self.assertEqual(st["website_not_ready"], [])
        lines = st["divergence_lines"]
        self.assertTrue(any("0, 1" in ln and "missing from website" in ln for ln in lines))
        self.assertTrue(any(ln.startswith("rule: website set =") for ln in lines))

    def test_divergence_names_unready_clip_on_website(self):
        root, hub = self._make_tree(player=True, page_nums=(2, 3, 7), mp4s=(2, 3, 7))
        st = C.check_carousel_sync_status(str(root), "250", hub_root=str(hub))
        self.assertEqual(st["website_not_ready"], [7])
        self.assertTrue(any("not plan-ready: 7" in ln for ln in st["divergence_lines"]))

    def test_status_is_readonly_on_player_page(self):
        root, hub = self._make_tree(player=True, page_nums=(2, 3), mp4s=(2, 3, 4))
        page = root / "src" / "250.md"
        before = page.read_bytes()
        st = C.check_carousel_sync_status(str(root), "250", hub_root=str(hub))
        self.assertEqual(st["missing_in_page"], [4])
        self.assertEqual(page.read_bytes(), before)

    # -- backfill into player --------------------------------------------------
    def test_backfill_player_in_place_no_second_carousel(self):
        root, hub = self._make_tree(player=True, page_nums=(2, 3), mp4s=(2, 3, 4))
        res = C.sync_episode_carousel(str(root), "250", hub_root=str(hub))
        self.assertTrue(res["success"])
        self.assertEqual(res["added"], [4])
        text = (root / "src" / "250.md").read_text(encoding="utf-8")
        self.assertEqual(C._list_page_clip_nums(text, "250"), [2, 3, 4])
        self.assertNotIn("video-carousel-container", text)
        self.assertEqual(text.count("<!-- VIDEO_STRIP_START -->"), 1)
        self.assertIn("TikTok", text)  # socials trailer preserved
        # Idempotent byte-identical rerun.
        raw = (root / "src" / "250.md").read_bytes()
        res2 = C.sync_episode_carousel(str(root), "250", hub_root=str(hub))
        self.assertFalse(res2["changed"])
        self.assertEqual(res2["added"], [])
        self.assertEqual((root / "src" / "250.md").read_bytes(), raw)

    def test_simulated_next_clip_add(self):
        if not _has_git():
            self.skipTest("git not available")
        root, hub = self._make_tree(player=True, page_nums=(2, 3, 4),
                                    mp4s=(2, 3, 4), git_init=True)
        clips_dir = root / "src" / "ddma" / "docs" / "episodes" / "250" / "clips"
        (clips_dir / "250-5.mp4").write_bytes(b"\x00" * 32)
        _git(root, "add", "-A")
        _git(root, "commit", "-qm", "clip 5 mp4")
        res = C.sync_episode_carousel(str(root), "250", hub_root=str(hub))
        self.assertTrue(res["changed"])
        self.assertEqual(res["added"], [5])
        text = (root / "src" / "250.md").read_text(encoding="utf-8")
        self.assertEqual(C._list_page_clip_nums(text, "250"), [2, 3, 4, 5])
        self.assertEqual(text.count("<!-- VIDEO_STRIP_START -->"), 1)
        self.assertNotIn("video-carousel-container", text)
        # No plan entry for 5 yet -> "Clip 5" fallback label (rule: plan title, else fallback).
        self.assertIn("250-5 Clip 5", text)

    # -- single-clip vs backfill parity -----------------------------------------
    def test_single_clip_player_path_matches_backfill_set(self):
        root, hub = self._make_tree(
            player=True, page_nums=(2, 3), mp4s=(2, 3, 4),
            plan_extra=[{"num": 4, "title": "New Clip", "locked": True,
                         "mosaic_run_id": "run-4", "published": True}])
        # Backfill ignores the publish flag (Option A: no publish gate).
        res = C.sync_episode_carousel(str(root), "250", hub_root=str(hub))
        self.assertEqual(res["added"], [4])
        # Single-clip refuses without published:true (publish-context gate,
        # explicit intentional difference), then matches the backfill set.
        root2, hub2 = self._make_tree(
            player=True, page_nums=(2, 3), mp4s=(2, 3, 4),
            plan_extra=[{"num": 4, "title": "New Clip", "locked": True,
                         "mosaic_run_id": "run-4"}])
        status, _detail = C.sync_carousel_card(str(root2), "250", 4, hub_root=str(hub2))
        self.assertTrue(status.startswith("not added (plan does not mark"))
        text = (root2 / "src" / "250.md").read_text(encoding="utf-8")
        self.assertNotIn("250-4", text)

    def test_old_carousel_page_gets_no_player_markers(self):
        root, hub = self._make_tree(player=False, page_nums=(0,), mp4s=(0, 1))
        plan_path = root / "ddma" / "projects" / "episode_250" / "plan.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        for c in plan:
            if c.get("num") == 1:
                c["published"] = True
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        status, _detail = C.sync_carousel_card(str(root), "250", 1, hub_root=str(hub))
        self.assertEqual(status, "card added")
        text = (root / "src" / "250.md").read_text(encoding="utf-8")
        self.assertNotIn("oph-cliplist-wrap", text)
        self.assertEqual(C._list_page_clip_nums(text, "250"), [0, 1])

    def test_plan_ready_definition(self):
        root, hub = self._make_tree(mp4s=(0, 1, 2, 3, 4))
        ready, _path = C.plan_ready_nums(str(root), "250", hub_root=str(hub))
        self.assertEqual(ready, [0, 1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
