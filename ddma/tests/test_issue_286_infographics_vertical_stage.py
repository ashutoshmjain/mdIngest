#!/usr/bin/env python3
"""Issue 286 — Infographics vertical stage (9:16) at/after episode 253.

Contract:
- player.json is the ONLY vertical source: Infographics resolves each clip
  src from the manifest verbatim (vertical-first, Cutroom fallback, clip 0);
  a re-rendered -vertical file without the Publish-vertical flag never
  enters the manifest, so the client never probes for -vertical files.
- 9:16 stage for vertical clips (tall-916 wrapper class + canvas backing
  store), square legacy stage for horizontal; the stage follows the chapter
  (resize on timeline change); taller chapter index beside the tall stage;
  mobile keeps the stacked layout with no overflow.
- deepDive-only (web content): skips where the docs tree is absent.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_JS = REPO_ROOT / "ddma" / "docs" / "player.js"
PUB_JS = REPO_ROOT / "src" / "ddma" / "docs" / "player.js"
DEV_CSS = REPO_ROOT / "ddma" / "docs" / "style.css"
PUB_CSS = REPO_ROOT / "src" / "ddma" / "docs" / "style.css"
MANIFEST_253 = (REPO_ROOT / "src" / "ddma" / "docs" / "episodes"
                / "253" / "player.json")


def _skip_no_docs(testcase):
    for p in (DEV_JS, PUB_JS, DEV_CSS, PUB_CSS, MANIFEST_253):
        if not p.exists():
            testcase.skipTest("Infographics web content is deepDive-only")


class TestIssue286ManifestPickup(unittest.TestCase):
    def test_253_manifest_vertical_first(self):
        _skip_no_docs(self)
        manifest = json.loads(MANIFEST_253.read_text(encoding="utf-8"))
        got = [(c["num"], c["format"]) for c in manifest["clips"]]
        # Issue 287: clips 4-6 published vertical after 286; Issue 288:
        # clip 7 repaired into the manifest. The manifest follows the plan
        # flags + tracked files, not a hardcoded list.
        self.assertEqual(got, [(0, "vertical"), (1, "vertical"),
                               (2, "vertical"), (3, "vertical"),
                               (4, "vertical"), (5, "vertical"),
                               (6, "vertical"), (7, "vertical")])
        srcs = {c["num"]: c["src"] for c in manifest["clips"]}
        for n in (0, 1, 2, 3, 4, 5, 6, 7):
            self.assertTrue(srcs[n].endswith("-vertical.mp4"), n)

    def test_player_fetches_manifest(self):
        _skip_no_docs(self)
        text = DEV_JS.read_text(encoding="utf-8")
        self.assertIn("player.json", text)
        self.assertIn("playerManifestMap", text)

    def test_manifest_src_verbatim_no_vertical_probe(self):
        _skip_no_docs(self)
        text = DEV_JS.read_text(encoding="utf-8")
        # Vertical srcs arrive only inside the manifest: the client never
        # constructs a -vertical filename and never HEAD-probes for one.
        self.assertNotIn("-vertical.mp4", text)
        self.assertIn("entry.src", text)

    def test_fallback_for_unlisted_clips(self):
        _skip_no_docs(self)
        text = DEV_JS.read_text(encoding="utf-8")
        self.assertIn("${clipsDir}/${currentEpisodeId}-${clipNum}.mp4", text)


class TestIssue286VerticalStage(unittest.TestCase):
    def test_stage_follows_clip_format(self):
        _skip_no_docs(self)
        text = DEV_JS.read_text(encoding="utf-8")
        self.assertIn("activeClipFormat", text)
        self.assertIn("tall-916", text)
        self.assertIn("16 / 9", text)
        # Resize runs on every chapter change (per-clip layout switch).
        changed = text.split("function onTimelineItemChanged", 1)[1]
        changed = changed.split("function syncVolumeAndFade", 1)[0]
        self.assertIn("resizeViewport()", changed)

    def test_square_legacy_preserved(self):
        _skip_no_docs(self)
        text = DEV_JS.read_text(encoding="utf-8")
        self.assertIn("viewport.width = size;", text)
        self.assertIn("viewport.height = size;", text)

    def test_css_tall_stage_and_index(self):
        _skip_no_docs(self)
        css = DEV_CSS.read_text(encoding="utf-8")
        self.assertIn(".canvas-wrapper.tall-916", css)
        self.assertIn("aspect-ratio: 9 / 16;", css)
        self.assertIn("max-height: 860px;", css)

    def test_mobile_no_overflow(self):
        _skip_no_docs(self)
        css = DEV_CSS.read_text(encoding="utf-8")
        mobile = css.split("@media", 1)[1]
        self.assertIn(".canvas-wrapper.tall-916", mobile)
        self.assertIn("max-width: 100%;", mobile)

    def test_player_js_parses(self):
        _skip_no_docs(self)
        if not shutil.which("node"):
            self.skipTest("no node on PATH")
        r = subprocess.run(["node", "--check", str(DEV_JS)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_published_copies_in_sync(self):
        _skip_no_docs(self)
        self.assertEqual(DEV_JS.read_bytes(), PUB_JS.read_bytes())
        self.assertEqual(DEV_CSS.read_bytes(), PUB_CSS.read_bytes())


if __name__ == "__main__":
    unittest.main()
