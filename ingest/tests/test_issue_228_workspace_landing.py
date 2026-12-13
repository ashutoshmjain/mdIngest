"""Tests for Issue 228: Workspace landing page live hub-first overview & UI invariants."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INGEST_DIR = Path(__file__).resolve().parent.parent
LANDING_HTML = INGEST_DIR / "landing.html"
if str(INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(INGEST_DIR))

import server as S  # noqa: E402


class TestIssue228WorkspaceLanding(unittest.TestCase):
    def test_seeded_hub_counts_are_live_and_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hub = root / "dd_hub"
            src = root / "src"
            src.mkdir(parents=True, exist_ok=True)
            (src / "SUMMARY.md").write_text(
                "- [deepDive](./cover.md)\n- [mempool](mempool.md)\n- [Ep 252](252.md)\n- [Ep 253](253.md)\n",
                encoding="utf-8",
            )
            (src / "252.md").write_text("# Implicit Survival\n", encoding="utf-8")
            (src / "253.md").write_text("# Reimagining Logic\n", encoding="utf-8")

            # Seed ep 252 (complete with longform) + ep 253 (in progress) + synthetic 999 (ignored)
            ep252 = hub / "episodes" / "252"
            ep252.mkdir(parents=True, exist_ok=True)
            (ep252 / "podcast_urls.json").write_text(json.dumps({
                "title": "252 : Implicit Survival",
                "platforms": {"spotify": "https://open.spotify.com/episode/a", "fountain": "https://fountain.fm/episode/b"}
            }), encoding="utf-8")
            (ep252 / "plan.json").write_text(json.dumps([
                {"num": 1, "published": True, "rendered_duration": 180.0},
                {"num": 2, "published": True, "rendered_duration": 180.0},
            ]), encoding="utf-8")
            (ep252 / "252-longform.mp4").write_bytes(b"\x00" * 64)
            (ep252 / "cover.webp").write_bytes(b"\x00" * 32)

            ep253 = hub / "episodes" / "253"
            ep253.mkdir(parents=True, exist_ok=True)
            (ep253 / "podcast_urls.json").write_text(json.dumps({
                "title": "253 : Reimagining Logic",
                "platforms": {"spotify": "https://open.spotify.com/episode/c", "apple_podcasts": "https://podcasts.apple.com/x"}
            }), encoding="utf-8")
            (ep253 / "plan.json").write_text(json.dumps([
                {"num": 1, "published": True, "rendered_duration": 180.0},
                {"num": 2, "published": False, "duration": 180.0},
            ]), encoding="utf-8")
            (ep253 / "transcription.json").write_text(json.dumps({
                "segments": [{"start": 0.0, "end": 1800.0}]
            }), encoding="utf-8")

            # Synthetic fixture >= 900 should NOT hijack latest_episode
            (hub / "episodes" / "999").mkdir(parents=True, exist_ok=True)

            before_files = sorted(str(p) for p in root.rglob("*"))
            ov = S.compute_workspace_overview(hub_root=hub, src_dir=src, use_cache=False)
            after_files = sorted(str(p) for p in root.rglob("*"))
            self.assertEqual(before_files, after_files, "Overview must be 100% read-only (no heal-on-view)")

            self.assertTrue(ov["hub_ok"])
            self.assertFalse(ov["empty_hub"])
            self.assertEqual(ov["stats"]["research_pages"], 2)
            self.assertEqual(ov["stats"]["podcasts"], 2)
            self.assertEqual(ov["stats"]["clips_published"], 3)
            self.assertEqual(ov["stats"]["longform_films"], 1)
            # 1800s transcription + 4*180s clips = 2520s = 0.7h
            self.assertAlmostEqual(ov["stats"]["media_hours"], 0.7, delta=0.05)
            # web, spotify, fountain, apple_podcasts, youtube = 5
            self.assertEqual(ov["stats"]["platforms"], 5)
            self.assertEqual(ov["latest_episode"]["number"], "253")
            self.assertIn("Clips 1/2", ov["latest_episode"]["status_line"])
            self.assertEqual(ov["latest_episode"]["continue_app"], "cutroom")

    def test_empty_hub_degrades_gracefully(self):
        with tempfile.TemporaryDirectory() as td:
            ov = S.compute_workspace_overview(
                hub_root=Path(td) / "missing_hub",
                src_dir=Path(td) / "missing_src",
                use_cache=False,
            )
            self.assertTrue(ov["success"])
            self.assertFalse(ov["hub_ok"])
            self.assertTrue(ov["empty_hub"])
            self.assertIsNone(ov["latest_episode"])
            self.assertEqual(ov["stats"]["research_pages"], 0)
            self.assertEqual(ov["stats"]["clips_published"], 0)

    def test_landing_html_invariants_and_js_syntax(self):
        html = LANDING_HTML.read_text(encoding="utf-8")
        # Exact app card taglines
        self.assertIn("Research in.<br>Episode out.", html)
        self.assertIn("Precision clips<br>under three minutes.", html)
        self.assertIn("Longform film,<br>beat by beat.", html)
        self.assertIn("The published<br>knowledge river.", html)
        # Login placeholder + no fake password input
        self.assertIn("Login placeholder", html)
        self.assertNotIn('type="password"', html)
        # Research drop + paste & base audio upload (never auto-transcribes)
        self.assertIn('id="research-paste-input"', html)
        self.assertIn("savePastedResearch()", html)
        self.assertIn("Upload only. Transcription starts deliberately in Cockpit—never automatically.", html)
        # No Workspace settings door; footer pointer only
        self.assertIn("Settings live inside Cockpit / Cutroom / Beats · bottom-left", html)
        self.assertNotIn("openSettingsModal", html)
        # Inline JS syntax check
        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write("\n".join(scripts))
            tf_path = tf.name
        try:
            r = subprocess.run(["node", "--check", tf_path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"landing.html JS syntax error: {r.stderr}")
        finally:
            os.unlink(tf_path)


if __name__ == "__main__":
    unittest.main()
