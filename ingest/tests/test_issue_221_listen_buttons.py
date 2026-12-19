"""Issue 221 — Unit tests for hub-first Listen buttons updater, fallbacks, and Cockpit sync."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import update_listen_buttons as ulb  # noqa: E402


class TestIssue221EpisodeListenButtons(unittest.TestCase):
    def test_episode_urls_render_three_buttons_without_youtube_music(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = Path(tmp) / "dd_hub"
            src = Path(tmp) / "src"
            (hub / "episodes" / "253").mkdir(parents=True)
            src.mkdir(parents=True)

            (hub / "episodes" / "253" / "podcast_urls.json").write_text(
                json.dumps({
                    "episode": "253",
                    "platforms": {
                        "spotify": "https://open.spotify.com/episode/6UNnC92yDHK7c6QgYFkCLc",
                        "apple_podcasts": "https://podcasts.apple.com/us/podcast/253-reimagining-logic/id1844532251?i=1000806880166",
                        "fountain": "https://fountain.fm/episode/SCYdfo8Mglx8VnholoMP",
                        "youtube_music": "https://music.youtube.com/watch?v=SHOULD_NOT_APPEAR",
                    },
                }),
                encoding="utf-8",
            )
            md = src / "253.md"
            md.write_text(
                '# Emergent Observer Octonion Logic\n\n'
                '<center><a href="https://open.spotify.com/show/7doWf0GON9JsG6r8igc7RE">Spotify</a></center>\n',
                encoding="utf-8",
            )

            # Read-only status before update: needs_update=True, file untouched
            before = ulb.check_listen_buttons_status("253", src_dir=src, hub_root=hub)
            self.assertTrue(before["has_hub_urls"])
            self.assertFalse(before["in_sync"])
            self.assertTrue(before["needs_update"])
            self.assertNotIn("LISTEN_BUTTONS_START", md.read_text(encoding="utf-8"))

            # Run updater
            ok = ulb.update_episode_listen_buttons("253", src_dir=src, hub_root=hub)
            self.assertTrue(ok)
            updated = md.read_text(encoding="utf-8")
            self.assertIn("<!-- LISTEN_BUTTONS_START -->", updated)
            self.assertIn("<!-- LISTEN_BUTTONS_END -->", updated)
            self.assertIn("https://open.spotify.com/episode/6UNnC92yDHK7c6QgYFkCLc", updated)
            self.assertIn("https://podcasts.apple.com/us/podcast/253-reimagining-logic/id1844532251?i=1000806880166", updated)
            self.assertIn("https://fountain.fm/episode/SCYdfo8Mglx8VnholoMP", updated)
            self.assertNotIn("youtube", updated.lower())
            self.assertIn("# Emergent Observer Octonion Logic", updated)

            # Status after update: in_sync=True, needs_update=False
            after = ulb.check_listen_buttons_status("253", src_dir=src, hub_root=hub)
            self.assertTrue(after["in_sync"])
            self.assertFalse(after["needs_update"])

    def test_missing_json_and_per_platform_fallbacks(self):
        # Fixture numbers stay below 254: the fallback contract below is the
        # legacy path (Issue 258 routes 254+ to verified-only blocks).
        with tempfile.TemporaryDirectory() as tmp:
            hub = Path(tmp) / "dd_hub"
            src = Path(tmp) / "src"
            (hub / "episodes" / "191").mkdir(parents=True)
            src.mkdir(parents=True)

            # Case 1: missing podcast_urls.json -> all 3 show fallbacks
            md_miss = src / "190.md"
            md_miss.write_text("# Ep 190\n", encoding="utf-8")
            self.assertTrue(ulb.update_episode_listen_buttons("190", src_dir=src, hub_root=hub))
            txt_miss = md_miss.read_text(encoding="utf-8")
            self.assertIn(ulb.DEFAULT_FALLBACKS["spotify"], txt_miss)
            self.assertIn(ulb.DEFAULT_FALLBACKS["apple_podcasts"], txt_miss)
            self.assertIn(ulb.DEFAULT_FALLBACKS["fountain"], txt_miss)

            # Case 2: partial platforms (Spotify episode URL only, Apple & Fountain absent)
            (hub / "episodes" / "191" / "podcast_urls.json").write_text(
                json.dumps({
                    "episode": "191",
                    "platforms": {"spotify": "https://open.spotify.com/episode/ONLY_SPOTIFY"},
                    "fallback_show_urls": {"apple_podcasts": "https://podcasts.apple.com/show/CUSTOM_FALLBACK"},
                }),
                encoding="utf-8",
            )
            md_part = src / "191.md"
            md_part.write_text("# Ep 191\n", encoding="utf-8")
            self.assertTrue(ulb.update_episode_listen_buttons("191", src_dir=src, hub_root=hub))
            txt_part = md_part.read_text(encoding="utf-8")
            self.assertIn("https://open.spotify.com/episode/ONLY_SPOTIFY", txt_part)
            self.assertIn("https://podcasts.apple.com/show/CUSTOM_FALLBACK", txt_part)
            self.assertIn(ulb.DEFAULT_FALLBACKS["fountain"], txt_part)

    def test_cockpit_and_server_wiring_and_js_syntax(self):
        srv_py = (REPO_ROOT / "ingest" / "server.py").read_text(encoding="utf-8")
        self.assertIn("check_listen_buttons_status(clean_id)", srv_py)
        self.assertIn("update_episode_listen_buttons(ep_num)", srv_py)

        html = (REPO_ROOT / "ingest" / "cockpit.html").read_text(encoding="utf-8")
        self.assertIn('id="listen-buttons-sync-badge"', html)
        scripts = re.findall(r"<script\b[^>]*>([\s\S]*?)</script>", html, flags=re.IGNORECASE)
        for idx, code in enumerate(s for s in scripts if s.strip()):
            # Issue 256 family: UTF-8 stdin (Windows cp1252 cannot encode page glyphs).
            cp = subprocess.run(["node", "--check"], input=code, text=True,
                                encoding="utf-8", capture_output=True)
            self.assertEqual(cp.returncode, 0, f"cockpit.html inline script #{idx + 1} syntax error:\n{cp.stderr}")


if __name__ == "__main__":
    unittest.main()
