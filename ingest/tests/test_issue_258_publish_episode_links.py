"""Issue 258 — Publish episode links (221+257 correction, 254 onward)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import update_listen_buttons as ulb  # noqa: E402

URLS_4 = {
    "spotify": "https://open.spotify.com/episode/5G9bSFgHVJorFas3A3lRev",
    "apple_podcasts": "https://podcasts.apple.com/us/podcast/254-who-holds-the-keys/id1844532251?i=1000808082938",
    "fountain": "https://fountain.fm/episode/Hp1DkCwNWb5O3suuJlJv",
    "youtube_music": "https://music.youtube.com/podcast/53Xi4irhyJ4",
}
SHOW_URLS = {
    "spotify": "https://open.spotify.com/show/7doWf0GON9JsG6r8igc7RE",
    "apple_podcasts": "https://podcasts.apple.com/us/podcast/deep-dive-with-gemini/id1844532251",
    "fountain": "https://fountain.fm/show/7LBvZT6ffpGyubvk8aSF",
}
TITLE = "254 : Who Holds the Keys?"


def _fixture(tmp, ep="254", platforms=None, show_block=True, markers=True):
    hub = Path(tmp) / "dd_hub"
    src = Path(tmp) / "src"
    listen = Path(tmp) / "listen"
    (hub / "episodes" / ep).mkdir(parents=True)
    src.mkdir(parents=True)
    (hub / "episodes" / ep / "podcast_urls.json").write_text(
        json.dumps({"episode": ep, "title": TITLE,
                    "canonical_url": "https://deepdive.shutri.com/254.html",
                    "platforms": dict(platforms if platforms is not None else URLS_4),
                    "fallback_show_urls": dict(SHOW_URLS)}),
        encoding="utf-8")
    if show_block and markers:
        block = ("<!-- LISTEN_BUTTONS_START -->\n<center>"
                 + "".join(f'<a href="{u}">X</a>' for u in SHOW_URLS.values())
                 + "</center>\n<!-- LISTEN_BUTTONS_END -->")
    elif show_block:
        block = ("<center>"
                 + "".join(f'<a href="{u}">X</a>' for u in SHOW_URLS.values())
                 + "</center>")
    else:
        block = "<!-- SOCIALS_END -->"
    (src / f"{ep}.md").write_text(f"# {TITLE}\n\nBody.\n\n{block}\n", encoding="utf-8")
    return hub, src, listen


class TestIssue258PublishEpisodeLinks(unittest.TestCase):
    def test_publish_embeds_exact_episode_urls_replacing_show_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp)
            res = ulb.publish_episode_links("254", src_dir=src, hub_root=hub,
                                            listen_dir=listen)
            self.assertTrue(res["success"], res)
            self.assertEqual(res["buttons"],
                             ["spotify", "apple_podcasts", "fountain", "youtube_music"])
            page = (src / "254.md").read_text(encoding="utf-8")
            for url in URLS_4.values():
                self.assertIn(url, page)
            for url in SHOW_URLS.values():
                self.assertNotIn(url, page)
            self.assertIn("YouTube Music", page)
            self.assertTrue(res["page_updated"])
            art = Path(res["artifact"])
            self.assertTrue(art.exists())
            for url in URLS_4.values():
                self.assertIn(url, art.read_text(encoding="utf-8"))

    def test_missing_platform_no_button_never_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            partial = {k: v for k, v in URLS_4.items() if k != "fountain"}
            hub, src, listen = _fixture(tmp, platforms=partial)
            res = ulb.publish_episode_links("254", src_dir=src, hub_root=hub,
                                            listen_dir=listen)
            self.assertTrue(res["success"], res)
            page = (src / "254.md").read_text(encoding="utf-8")
            self.assertNotIn("Fountain", page)
            self.assertNotIn(SHOW_URLS["fountain"], page)
            art = Path(res["artifact"]).read_text(encoding="utf-8")
            self.assertNotIn("Fountain", art)

    def test_pre_254_refused_nothing_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, ep="253")
            res = ulb.publish_episode_links("253", src_dir=src, hub_root=hub,
                                            listen_dir=listen)
            self.assertFalse(res["success"])
            self.assertIn("no backfill", res["error"])
            self.assertFalse(listen.exists())

    def test_no_verified_urls_refused_page_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, platforms={})
            before = (src / "254.md").read_text(encoding="utf-8")
            res = ulb.publish_episode_links("254", src_dir=src, hub_root=hub,
                                            listen_dir=listen)
            self.assertFalse(res["success"])
            self.assertEqual((src / "254.md").read_text(encoding="utf-8"), before)
            self.assertFalse(listen.exists())

    def test_repeat_publish_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp)
            first = ulb.publish_episode_links("254", src_dir=src, hub_root=hub,
                                              listen_dir=listen)
            second = ulb.publish_episode_links("254", src_dir=src, hub_root=hub,
                                               listen_dir=listen)
            self.assertTrue(first["success"] and second["success"])
            self.assertTrue(first["page_updated"])
            self.assertFalse(second["page_updated"])
            self.assertFalse(second["artifact_changed"])
            page = (src / "254.md").read_text(encoding="utf-8")
            self.assertEqual(page.count("<!-- LISTEN_BUTTONS_START -->"), 1)

    def test_block_inserted_before_socials_end_when_no_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, show_block=False)
            res = ulb.publish_episode_links("254", src_dir=src, hub_root=hub,
                                            listen_dir=listen)
            self.assertTrue(res["success"], res)
            page = (src / "254.md").read_text(encoding="utf-8")
            self.assertLess(page.index("LISTEN_BUTTONS_START"), page.index("SOCIALS_END"))

    def test_update_button_delegates_to_episode_block_for_254(self):
        # The 221 Update button must never regress a 258 Publish for 254+.
        import update_listen_buttons as legacy
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp)
            self.assertTrue(legacy.update_episode_listen_buttons(
                "254", src_dir=src, hub_root=hub))
            page = (src / "254.md").read_text(encoding="utf-8")
            for url in URLS_4.values():
                self.assertIn(url, page)
            self.assertIn("YouTube Music", page)
            for url in SHOW_URLS.values():
                self.assertNotIn(url, page)
            st = legacy.check_listen_buttons_status("254", src_dir=src, hub_root=hub)
            self.assertTrue(st["has_hub_urls"])
            self.assertTrue(st["in_sync"])

    def test_update_button_keeps_legacy_block_for_253(self):
        import update_listen_buttons as legacy
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, ep="253")
            (src / "253.md").write_text(
                "# Ep 253\n\n<!-- LISTEN_BUTTONS_START -->\n<center>old</center>\n"
                "<!-- LISTEN_BUTTONS_END -->\n", encoding="utf-8")
            self.assertTrue(legacy.update_episode_listen_buttons(
                "253", src_dir=src, hub_root=hub))
            page = (src / "253.md").read_text(encoding="utf-8")
            self.assertNotIn("YouTube Music", page)

    def test_verified_helper_matches_real_hub_254(self):
        hub = ulb.resolve_hub_root()
        urls_file = hub / "episodes" / "254" / "podcast_urls.json"
        if not urls_file.exists():
            self.skipTest(f"no hub 254 urls at {urls_file}")
        verified = ulb.read_verified_episode_urls("254", hub_root=hub)
        self.assertEqual(sorted(verified.keys()),
                         ["apple_podcasts", "fountain", "spotify", "youtube_music"])

    def test_server_endpoint_wiring(self):
        src = (REPO_ROOT / "ingest" / "server.py").read_text(encoding="utf-8")
        self.assertIn('"/api/episode/publish_episode_links"', src)
        self.assertIn("publish_episode_links(clean_id)", src)
        self.assertIn('"git", "add"', src)
        self.assertIn("listen/{clean_id}.md", src)
        self.assertIn("already published (no changes)", src)

    def test_cockpit_button_wiring(self):
        html = (REPO_ROOT / "ingest" / "cockpit.html").read_text(encoding="utf-8")
        self.assertEqual(html.count('id="btn-publish-episode-links"'), 1,
                         "exactly one Publish episode links button")
        self.assertIn("Publish episode links", html)
        self.assertIn("publish-links-note", html)
        self.assertIn("updatePublishLinksButton", html)
        self.assertIn("triggerPublishEpisodeLinks", html)
        self.assertIn("/api/episode/publish_episode_links", html)
        self.assertIn("verified_platforms", html)
        # Issue 259: the single copy lives in the Research dissemination
        # panel (beside the audio links), not in the Reels deck.
        panel_at = html.index('id="dissemination-panel-card"')
        btn_at = html.index('id="btn-publish-episode-links"')
        deck_end = html.index('id="right-deck-narrative"')
        listen_btns_at = html.index('id="btn-update-listen-buttons"')
        self.assertGreater(btn_at, panel_at)
        self.assertLess(btn_at, deck_end)
        self.assertLess(btn_at, listen_btns_at,
                        "no Reels-deck copy after the Listen Buttons card")

    def test_cockpit_inline_scripts_parse_with_node(self):
        import re
        import subprocess
        html = (REPO_ROOT / "ingest" / "cockpit.html").read_text(encoding="utf-8")
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
                            html, flags=re.DOTALL | re.IGNORECASE)
        inline = [b for b in blocks if b.strip()]
        self.assertGreater(len(inline), 0)
        for i, js in enumerate(inline):
            cp = subprocess.run(["node", "--check"], input=js, text=True,
                                encoding="utf-8", capture_output=True, timeout=60)
            self.assertEqual(cp.returncode, 0, f"inline script {i}:\n{cp.stderr}")


if __name__ == "__main__":
    unittest.main()
