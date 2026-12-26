"""Issue 263 — derived website set (Option A: GitHub-presence, no hardcoding).

The website set is derived from data: GitHub-tracked MP4s + plan titles +
exactly two Issue-262 mock corrections. The retired registries live on as
golden fixtures in test_issue_260_clips_pill_player.py; this file proves the
generator reproduces them from data and that the committed 252/253 pages
stay byte-identical.
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import clips_player as cp  # noqa: E402


def _skip_no_src(testcase, num):
    p = REPO_ROOT / "src" / f"{num}.md"
    if not p.exists():
        testcase.skipTest(f"no src/{num}.md in this clone")
    if "oph-cliplist" not in p.read_text(encoding="utf-8"):
        testcase.skipTest("left-list player not in this clone (deepDive-only content)")
    return p.read_text(encoding="utf-8")


class TestIssue263DerivedWebsiteSet(unittest.TestCase):
    def test_corrections_table_is_exactly_two(self):
        self.assertEqual(cp.TITLE_CORRECTIONS, {
            (252, 0): "Artificial Survival Instinct",
            (252, 10): "AI Darwinian Evolution",
        })

    def test_rule_is_named(self):
        self.assertIn("GitHub", cp.WEBSITE_RULE)
        self.assertIn("git-tracked", cp.WEBSITE_RULE)

    def test_build_starts_at_zero(self):
        out = cp.build_derived_clips(254, [0, 1, 2], {0: "A", 1: "B", 2: "C"})
        self.assertEqual([n for n, _, _ in out], [0, 1, 2])
        self.assertEqual(out[0][1], "254-0 A")
        self.assertEqual(out[0][2], "ddma/docs/episodes/254/clips/254-0.mp4")

    def test_build_starts_above_zero_with_gap(self):
        out = cp.build_derived_clips(253, [4, 2], {2: "X", 4: "Y"})
        self.assertEqual([n for n, _, _ in out], [2, 4])
        self.assertEqual(out[0][1], "253-2 X")

    def test_build_correction_applies_only_to_listed_clip(self):
        out = cp.build_derived_clips(
            252, [0, 1, 10],
            {0: "Artificial Survival Instinct (ASI)", 1: "Myth of the single Prompt.",
             10: "AI Darwinian Elolution"})
        by_num = {n: t for n, t, _ in out}
        self.assertEqual(by_num[0], "252-0 Artificial Survival Instinct")
        self.assertEqual(by_num[10], "252-10 AI Darwinian Evolution")
        # Plan-verbatim everywhere else (period kept — matches the mock).
        self.assertEqual(by_num[1], "252-1 Myth of the single Prompt.")

    def test_build_missing_title_falls_back(self):
        out = cp.build_derived_clips(254, [3], {})
        self.assertEqual(out[0][1], "254-3 Clip 3")

    def _tracked_media_present(self, ep):
        import subprocess
        r = subprocess.run(
            ["git", "ls-files", "src/ddma/docs/episodes/%d/clips" % ep],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=30)
        return bool(r.stdout.strip())

    def test_derive_252_reproduces_golden(self):
        from test_issue_260_clips_pill_player import GOLDEN_252
        if not self._tracked_media_present(252):
            self.skipTest("no tracked website MP4s in this clone (mdIngest is code-only)")
        clips, meta = cp.derive_episode_clips(REPO_ROOT, 252)
        self.assertEqual(meta["website_source"], "git-tracked")
        self.assertEqual(clips, GOLDEN_252)

    def test_derive_253_reproduces_golden(self):
        from test_issue_260_clips_pill_player import GOLDEN_253, FORMATS_253
        if not self._tracked_media_present(253):
            self.skipTest("no tracked website MP4s in this clone (mdIngest is code-only)")
        clips, meta = cp.derive_episode_clips(REPO_ROOT, 253)
        # Issue 285: derive is vertical-aware via the player manifest.
        self.assertEqual(meta["website_source"], "player-manifest")
        self.assertEqual(clips, GOLDEN_253)
        self.assertEqual(meta["formats"], FORMATS_253)
        # 253-5.mp4 exists on disk (user worktree) but is NOT tracked:
        # GitHub-presence excludes it (live proof; 252-13 rotated into the
        # golden when the user published it).
        clips253x, _m2 = cp.derive_episode_clips(REPO_ROOT, 253)
        self.assertNotIn(5, [n for n, _, _ in clips253x])

    def test_252_page_block_golden(self):
        text = _skip_no_src(self, 252)
        clips, _ = cp.derive_episode_clips(REPO_ROOT, 252)
        expected = ("<!-- VIDEO_STRIP_START -->\n"
                    + cp.render_player_block(252, clips, trailer=cp.EP252_TRAILER)
                    + "<!-- VIDEO_STRIP_END -->")
        self.assertIn(expected, text)

    def test_253_page_block_golden(self):
        from test_issue_260_clips_pill_player import FORMATS_253
        text = _skip_no_src(self, 253)
        clips, meta = cp.derive_episode_clips(REPO_ROOT, 253)
        expected = ("<!-- VIDEO_STRIP_START -->\n"
                    + cp.render_player_block(253, clips, trailer=cp.EP253_TRAILER,
                                              formats=meta.get("formats")
                                              or FORMATS_253)
                    + "<!-- VIDEO_STRIP_END -->")
        self.assertIn(expected, text)


if __name__ == "__main__":
    unittest.main()
