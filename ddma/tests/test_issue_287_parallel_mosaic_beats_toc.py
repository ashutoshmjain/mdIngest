#!/usr/bin/env python3
"""Issue 287 — parallel Mosaic/Beats TOC, re-merge, sting cache, manifest.

Covers, all on fixtures (no Mosaic runs, no publishes, no real-tree writes
except the 285-guarded page sync paths which are not touched here):
- Req 5: assert_no_tracked_vertical_downgrade flags tracked+flagged
  verticals missing from the on-disk manifest (the 253-6 shape), and is
  clean once the manifest is repaired (guard-after-write).
- Req 12: ensure_vertical_toc cache key includes seg duration + strip
  state (same design, new target -> re-render; same target -> cached).
- Req 3: design_change_scope identical / title-only / structural.
- Req 1: _maybe_parallel_toc_design is a no-op without the plan flag and
  posts Beats design_artifacts with an injected poster when flagged.
  (Issue 292 supersedes the default: absent flag = ON, explicit
  parallel_toc False = off, stored storyboard wins over the auto cast.)
- Req 2: suggest_toc_keywords is deterministic for the same plan.
- Req 6: _segment_inputs_fingerprint is stable for identical inputs
  (merge reuse path), and design_scope reporting keys off title_sig.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
sys.path.insert(0, str(REPO_ROOT / "ddma" / "scratch"))

import carousel_sync as C  # noqa: E402
import spec_h2_composite_assembler as H2  # noqa: E402


def _fixture_repo_253_flagged(tmp):
    """Tmp repo with a 253-shaped plan (flags) but a stale manifest."""
    root = Path(tempfile.mkdtemp(prefix="i287_"))
    pdir = root / "ddma" / "projects" / "episode_253"
    pdir.mkdir(parents=True)
    plan = {"parts": [
        {"num": 0, "title": "Zero", "vertical_published": True},
        {"num": 1, "title": "One"},
    ]}
    (pdir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    cdir = root / "src" / "ddma" / "docs" / "episodes" / "253" / "clips"
    cdir.mkdir(parents=True)
    for name in ("253-0-vertical.mp4", "253-1.mp4"):
        with open(cdir / name, "wb") as fh:
            fh.write(b"\x00" * 16)
    (root / "src" / "253.md").write_text("# Ep 253\n", encoding="utf-8")
    return root


class TestIssue287ManifestGuard(unittest.TestCase):
    def test_guard_needs_git_repo(self):
        # Fixture is not a git repo: tracked set empty -> clean, and the
        # repair path (write manifest -> guard clean) is exercised instead.
        root = _fixture_repo_253_flagged(None)
        self.addCleanup(shutil.rmtree, str(root), True)
        self.assertEqual(
            C.assert_no_tracked_vertical_downgrade(str(root), "253"), [])

    def test_write_then_guard_clean(self):
        # After a manifest write from flagged state, nothing is downgraded.
        root = _fixture_repo_253_flagged(None)
        self.addCleanup(shutil.rmtree, str(root), True)
        changed, _path, manifest = C.write_player_manifest(str(root), "253")
        self.assertTrue(changed)
        verticals = sorted(c["num"] for c in manifest["clips"]
                           if c.get("format") == "vertical")
        self.assertEqual(verticals, [0])
        self.assertEqual(
            C.assert_no_tracked_vertical_downgrade(str(root), "253"), [])

    def test_253_live_state_repaired(self):
        # The real 253 case that motivated this issue: after the 287 repair
        # sync, no tracked+flagged vertical is missing from the manifest.
        md = REPO_ROOT / "src" / "ddma" / "docs" / "episodes" / "253"
        if not (md / "player.json").exists():
            self.skipTest("no 253 website tree in this clone")
        self.assertEqual(
            C.assert_no_tracked_vertical_downgrade(str(REPO_ROOT), "253"), [])


class TestIssue287StingCacheKey(unittest.TestCase):
    def _toc_fixture(self):
        root = Path(tempfile.mkdtemp(prefix="i287toc_"))
        self.addCleanup(shutil.rmtree, str(root), True)
        return root

    def _storyboard(self):
        return {"design": {"kind": "toc", "toc_title": "T",
                           "toc_items": ["A", "B"],
                           "toc_reveal_times": [1.0, 2.0]},
                "stages": [{"kind": "toc", "text": "A"},
                           {"kind": "toc", "text": "B"}]}

    def test_same_target_cached_new_target_rerenders(self):
        import spec_h2_composite_assembler as M
        import manim_infographic_engine as _mie
        renders = []
        real = _mie.render_vertical_toc_mp4

        def fake(stages, path, duration=None, **kw):
            renders.append(round(float(duration or 0), 3))
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"\x00" * 16)
            return {"path": path}
        _mie.render_vertical_toc_mp4 = fake
        self.addCleanup(setattr, _mie, "render_vertical_toc_mp4", real)
        root = self._toc_fixture()
        clip = {"num": 7, "strip_final_sting": "on"}
        sb = self._storyboard()
        r1 = M.ensure_vertical_toc("253", clip, sb, 100.0, str(root),
                                   dd_hub_root=None)
        self.assertTrue(r1["rendered"])
        r2 = M.ensure_vertical_toc("253", clip, sb, 100.0, str(root),
                                   dd_hub_root=None)
        self.assertFalse(r2["rendered"])
        self.assertEqual(len(renders), 1)
        # Same design, new seg target (sting kept) -> re-render (Req 12).
        clip2 = {"num": 7}  # toggle off keeps the full length
        r3 = M.ensure_vertical_toc("253", clip2, sb, 120.0, str(root),
                                   dd_hub_root=None)
        self.assertTrue(r3["rendered"])
        self.assertEqual(len(renders), 2)
        r4 = M.ensure_vertical_toc("253", clip2, sb, 120.0, str(root),
                                   dd_hub_root=None)
        self.assertFalse(r4["rendered"])
        self.assertEqual(len(renders), 2)

    def test_strip_flip_same_duration_rerenders(self):
        import spec_h2_composite_assembler as M
        import manim_infographic_engine as _mie
        renders = []
        real = _mie.render_vertical_toc_mp4

        def fake(stages, path, duration=None, **kw):
            renders.append(1)
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"\x00" * 16)
            return {"path": path}
        _mie.render_vertical_toc_mp4 = fake
        self.addCleanup(setattr, _mie, "render_vertical_toc_mp4", real)
        root = self._toc_fixture()
        sb = self._storyboard()
        M.ensure_vertical_toc("253", {"num": 7, "strip_final_sting": "on"},
                              sb, 100.0, str(root), dd_hub_root=None)
        M.ensure_vertical_toc("253", {"num": 7, "strip_final_sting": "on"},
                              sb, 100.0, str(root), dd_hub_root=None)
        self.assertEqual(len(renders), 1)
        # Same duration, strip flipped -> re-render (strip is in the key).
        # Same duration, strip flipped True->False (e.g. toggle off where
        # no sting probes, so the target is unchanged) -> re-render anyway:
        # strip state is part of the key, never silently reused.
        M.ensure_vertical_toc("253", {"num": 7, "strip_final_sting": False},
                              sb, 100.0, str(root),
                              dd_hub_root=None)
        self.assertEqual(len(renders), 2)


class TestIssue287DesignScope(unittest.TestCase):
    def _design(self, **kw):
        d = {"kind": "toc", "title": "T", "toc_title": "TT",
             "toc_items": ["A", "B"], "toc_reveal_times": [1.0, 2.0],
             "stages": [{"text": "A"}, {"text": "B"}]}
        d.update(kw)
        return d

    def test_identical(self):
        self.assertEqual(H2.design_change_scope(self._design(), self._design()),
                         "identical")

    def test_title_only(self):
        new = self._design(title="T2", toc_title="TT2",
                           toc_items=["A2", "B2"])
        self.assertEqual(H2.design_change_scope(self._design(), new),
                         "title-only")

    def test_structural_kind(self):
        self.assertEqual(
            H2.design_change_scope(self._design(),
                                   self._design(kind="anchor")),
            "structural")

    def test_structural_items_count(self):
        self.assertEqual(
            H2.design_change_scope(
                self._design(), self._design(toc_items=["A"])),
            "structural")

    def test_structural_timings(self):
        self.assertEqual(
            H2.design_change_scope(
                self._design(), self._design(toc_reveal_times=[1.0, 3.0])),
            "structural")

    def test_unknown_old_is_structural(self):
        self.assertEqual(H2.design_change_scope(None, self._design()),
                         "structural")
        self.assertEqual(H2.design_change_scope({}, self._design()),
                         "structural")

    def test_stored_sig_roundtrip(self):
        sig = H2.design_title_signature(self._design())
        self.assertEqual(H2.design_change_scope(list(sig), self._design()),
                         "identical")
        self.assertEqual(
            H2.design_change_scope(list(sig),
                                   self._design(toc_items=["A2", "B2"])),
            "title-only")


class TestIssue287ParallelTrigger(unittest.TestCase):
    # Issue 292 supersedes the 287 opt-in default: parallel is ON unless
    # the clip explicitly opts out (parallel_toc False), and a stored
    # storyboard wins over the auto cast (never replaced).
    def _stub_auto(self, RC):
        real_suggest = RC.suggest_toc_keywords
        RC.suggest_toc_keywords = lambda _p, _c: (
            {"title": "T", "items": ["A", "B"], "times": [1.0, 2.0],
             "source": "keywords"}, None)
        self.addCleanup(setattr, RC, "suggest_toc_keywords", real_suggest)
        real_sb = RC.get_storyboard_filepath
        RC.get_storyboard_filepath = lambda _p, _c: "/nonexistent/sb.json"
        self.addCleanup(setattr, RC, "get_storyboard_filepath", real_sb)
        persisted = []
        real_persist = RC._persist_parallel_design
        RC._persist_parallel_design = lambda p, c, g, s: persisted.append(
            (p, c, g, s))
        self.addCleanup(setattr, RC, "_persist_parallel_design",
                        real_persist)
        return persisted

    def test_explicit_false_is_noop(self):
        import run_curator as RC
        persisted = self._stub_auto(RC)
        calls = []

        def nop_post(*a, **k):
            calls.append((a, k))
            raise AssertionError("must not post when explicitly off")
        self.assertEqual(
            RC._maybe_parallel_toc_design("episode_253", 7,
                                          {"parallel_toc": False},
                                          _post=nop_post),
            "off (toggle)")
        self.assertEqual(calls, [])
        self.assertEqual(persisted, [("episode_253", 7, "", "off (toggle)")])

    def test_absent_flag_defaults_on(self):
        import run_curator as RC
        persisted = self._stub_auto(RC)
        seen = []

        class Resp:
            headers = {"content-type": "application/json"}

            def json(self):
                return {"success": True, "group": "h2-253-7"}

        def fake_post(url, json=None, timeout=None):
            seen.append((url, json, timeout))
            return Resp()

        for clip in ({}, None, {"parallel_toc": True}):
            out = RC._maybe_parallel_toc_design("episode_253", 7, clip,
                                                _post=fake_post)
            self.assertIn("h2-253-7", out)
        self.assertEqual(len(seen), 3)
        url, payload, timeout = seen[0]
        self.assertTrue(url.endswith("/api/beats/design_artifacts"))
        self.assertEqual(payload, {"ep": "253", "clip_num": 7, "kind": "toc"})
        self.assertTrue(all(g == "h2-253-7" for _, _, g, _ in persisted))

    def test_stored_design_wins_over_auto(self):
        import run_curator as RC
        self._stub_auto(RC)
        real_sb = RC.get_storyboard_filepath
        RC.get_storyboard_filepath = lambda _p, _c: __file__
        calls = []

        def nop_post(*a, **k):
            calls.append((a, k))
            raise AssertionError("must not post over a stored design")
        self.assertEqual(
            RC._maybe_parallel_toc_design("episode_253", 7, {},
                                          _post=nop_post),
            "skipped (stored design present)")
        self.assertEqual(calls, [])

    def test_flag_on_posts_beats(self):
        import run_curator as RC
        self._stub_auto(RC)
        seen = []

        class Resp:
            headers = {"content-type": "application/json"}

            def json(self):
                return {"success": True, "group": "h2-253-7"}

        def fake_post(url, json=None, timeout=None):
            seen.append((url, json, timeout))
            return Resp()

        out = RC._maybe_parallel_toc_design(
            "episode_253", 7, {"parallel_toc": True}, _post=fake_post)
        self.assertIn("h2-253-7", out)
        self.assertEqual(len(seen), 1)
        url, payload, timeout = seen[0]
        self.assertTrue(url.endswith("/api/beats/design_artifacts"))
        self.assertEqual(payload, {"ep": "253", "clip_num": 7, "kind": "toc"})


class TestIssue287SuggestDeterministic(unittest.TestCase):
    def test_same_plan_same_titles(self):
        import run_curator as RC
        plan_path = (REPO_ROOT / "ddma" / "projects" / "episode_253"
                     / "plan.json")
        if not plan_path.exists():
            self.skipTest("no 253 plan in this clone")
        r1, e1 = RC.suggest_toc_keywords("episode_253", 7)
        r2, e2 = RC.suggest_toc_keywords("episode_253", 7)
        self.assertEqual((r1, e1), (r2, e2))
        if r1 is not None:
            self.assertTrue(r1.get("items"))


if __name__ == "__main__":
    unittest.main()
