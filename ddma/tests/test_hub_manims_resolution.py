"""Tests for Issue 175: Beats resolves Manim from the hub manims/ slot.

Fixture hub layout (all under tmp_path):

    hub/manims/250-8.mp4            (the Cutroom-synced Manim reel)
    ingest/settings.json            (Workspace selection -> hub)

No local ddma/clips/*manim*, no hub episodes/250/*manim*, no storyboard
unless a test adds one. Stale DD_HUB_ROOT env is present throughout, so
these tests also pin Issues 172/173 precedence for the Manim paths.
"""
import json
import os
import unittest
from pathlib import Path
from unittest import mock

DDMA_DIR = Path(__file__).resolve().parent.parent

import beats_server as B
import archetype_studio as A
import spec_h2_composite_assembler as H2


def _fixture(tmp):
    tmp = Path(tmp)
    hub = tmp / "hub"
    (hub / "manims").mkdir(parents=True, exist_ok=True)
    reel = hub / "manims" / "250-8.mp4"
    reel.write_bytes(b"\x00" * 4096)
    ingest = tmp / "ingest"
    ingest.mkdir(parents=True, exist_ok=True)
    (ingest / "settings.json").write_text(json.dumps({"dd_hub_root": str(hub)}),
                                          encoding="utf-8")
    ddma_dir = tmp / "ddma"
    (ddma_dir / "clips").mkdir(parents=True, exist_ok=True)
    return {"hub": hub, "reel": reel, "ddma_dir": ddma_dir, "root": tmp,
            "stale": str(tmp / "stale-hub")}


class _EnvCase(unittest.TestCase):
    def setUp(self):
        os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)

    def tearDown(self):
        os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)

    def _stale_env(self, fx):
        Path(fx["stale"]).mkdir(parents=True, exist_ok=True)
        return mock.patch.dict(os.environ, {"DD_HUB_ROOT": fx["stale"]}, clear=False)


class TestManimsSlotDetection(_EnvCase):
    """V1: hub manims/{ep}-{n}.mp4 only -> has_manim true everywhere."""

    def test_archetype_sees_hub_manims_via_selection(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._stale_env(fx), \
                    mock.patch.object(A, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(A, "SCRIPT_DIR", str(fx["ddma_dir"])), \
                    mock.patch.object(A, "SETTINGS_PATH",
                                        str(fx["ddma_dir"] / "settings.json")):
                self.assertTrue(A._h2_manim_artifact_exists("250", 8))
                self.assertFalse(A._h2_manim_artifact_exists("250", 9))

    def test_find_manim_clip_media_serves_hub_manims(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._stale_env(fx), \
                    mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]), \
                    mock.patch.object(B, "DD_HUB_ROOT", fx["hub"]):
                found = B.find_manim_clip_media("250", 8)
                self.assertIsNotNone(found)
                self.assertEqual(Path(found), fx["reel"])
                self.assertIsNone(B.find_manim_clip_media("250", 9))

    def test_merge_resolver_uses_hub_manims(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._stale_env(fx):
                found = H2.resolve_manim_infographic_for_merge(
                    fx["ddma_dir"], "250", 8, fx["hub"])
                self.assertIsNotNone(found)
                self.assertEqual(Path(found), fx["reel"])

    def test_local_render_still_wins_over_hub_manims(self):
        """The hub slot is a fallback: a fresher local render is preferred."""
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            local = fx["ddma_dir"] / "clips" / "250-8-infographic.mp4"
            local.write_bytes(b"\x00" * 4096)
            with self._stale_env(fx), \
                    mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]), \
                    mock.patch.object(B, "DD_HUB_ROOT", fx["hub"]):
                found = B.find_manim_clip_media("250", 8)
                self.assertEqual(Path(found), local)
            with self._stale_env(fx):
                found = H2.resolve_manim_infographic_for_merge(
                    fx["ddma_dir"], "250", 8, fx["hub"])
                self.assertEqual(Path(found), local)


class TestNoStoryboardHonesty(_EnvCase):
    """V2: hub Manim + no storyboard -> render shown, design unavailable.

    The client inputs: the artifact lookup succeeds while the storyboard
    file is absent. (Panel/configurator rendering is verified live, V5.)
    """

    def test_render_present_storyboard_absent(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            sb = (fx["ddma_dir"] / "projects" / "episode_250" / "storyboards"
                  / "clip_8_storyboard.json")
            self.assertFalse(sb.exists())
            with self._stale_env(fx), \
                    mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]), \
                    mock.patch.object(B, "DD_HUB_ROOT", fx["hub"]):
                found = B.find_manim_clip_media("250", 8)
                self.assertIsNotNone(found)
                self.assertEqual(found.name, "250-8.mp4")


class TestStoryboardPlusHubManim(_EnvCase):
    """V3: storyboard + hub Manim -> stored design path unchanged."""

    def test_stored_design_composes_with_hub_render(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            sb = (fx["ddma_dir"] / "projects" / "episode_250" / "storyboards"
                  / "clip_8_storyboard.json")
            sb.parent.mkdir(parents=True, exist_ok=True)
            sb.write_text(json.dumps({"design": {"kind": "anchor",
                                                  "label": "COST OF NULLITY"},
                                        "stages": [],
                                        "total_duration": 170.0}),
                          encoding="utf-8")
            with self._stale_env(fx), \
                    mock.patch.object(A, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(A, "SCRIPT_DIR", str(fx["ddma_dir"])), \
                    mock.patch.object(A, "SETTINGS_PATH",
                                        str(fx["ddma_dir"] / "settings.json")):
                self.assertTrue(A._h2_manim_artifact_exists("250", 8))
            stored = json.loads(sb.read_text(encoding="utf-8"))
            self.assertEqual(stored["design"]["kind"], "anchor")


class TestLookupsAreReadOnly(_EnvCase):
    """Viewing resolves; nothing is written (no render spawned by reads)."""

    def test_lookups_leave_hub_and_repo_untouched(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            before = sorted(p.stat().st_mtime_ns
                            for p in fx["hub"].rglob("*") if p.is_file())
            with self._stale_env(fx), \
                    mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]), \
                    mock.patch.object(B, "DD_HUB_ROOT", fx["hub"]), \
                    mock.patch.object(A, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(A, "SETTINGS_PATH",
                                        str(fx["ddma_dir"] / "settings.json")):
                B.find_manim_clip_media("250", 8)
                A._h2_manim_artifact_exists("250", 8)
                H2.resolve_manim_infographic_for_merge(
                    fx["ddma_dir"], "250", 8, fx["hub"])
            after = sorted(p.stat().st_mtime_ns
                           for p in fx["hub"].rglob("*") if p.is_file())
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
