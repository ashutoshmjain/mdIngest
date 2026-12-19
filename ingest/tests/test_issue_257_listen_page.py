"""Issue 257 — Smart-link listen pages (<repo>/listen/<N>.md), 254 onward.

Issue 258 correction: the artifact lives at <repo>/listen/<N>.md (NOT src/,
NOT SUMMARY, NOT mdbook-deployed). Research link is absolute.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ingest"))
import build_listen_pages as blp  # noqa: E402

URLS_4 = {
    "spotify": "https://open.spotify.com/episode/5G9bSFgHVJorFas3A3lRev",
    "apple_podcasts": "https://podcasts.apple.com/us/podcast/254-who-holds-the-keys/id1844532251?i=1000808082938",
    "fountain": "https://fountain.fm/episode/Hp1DkCwNWb5O3suuJlJv",
    "youtube_music": "https://music.youtube.com/podcast/53Xi4irhyJ4",
}
SHOW_FALLBACK = "https://open.spotify.com/show/7doWf0GON9JsG6r8igc7RE"
CANONICAL = "https://deepdive.shutri.com/254.html"


def _fixture(tmp, ep="254", platforms=None, title="254 : Who Holds the Keys?",
             cover=False, h1=True, canonical=CANONICAL):
    hub = Path(tmp) / "dd_hub"
    src = Path(tmp) / "src"
    listen = Path(tmp) / "listen"
    (hub / "episodes" / ep).mkdir(parents=True)
    src.mkdir(parents=True)
    (hub / "episodes" / ep / "podcast_urls.json").write_text(
        json.dumps({"episode": ep, "title": title, "canonical_url": canonical,
                    "platforms": dict(platforms if platforms is not None else URLS_4),
                    "fallback_show_urls": {"spotify": SHOW_FALLBACK}}),
        encoding="utf-8")
    if h1:
        (src / f"{ep}.md").write_text(f"# {title}\n\nBody.\n", encoding="utf-8")
    (src / "SUMMARY.md").write_text(
        "# Summary\n\n- [template](template.md)\n"
        f"    - [{title}]({ep}.md)\n",
        encoding="utf-8")
    if cover:
        (src / "img").mkdir(parents=True)
        (src / "img" / f"{ep}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return hub, src, listen


class TestIssue257ListenPage(unittest.TestCase):
    def test_four_verified_buttons_exact_urls_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp)
            res = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                        listen_dir=listen)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["buttons"],
                             ["spotify", "apple_podcasts", "fountain", "youtube_music"])
            page = (listen / "254.md").read_text(encoding="utf-8")
            for url in URLS_4.values():
                self.assertIn(url, page)
            idx = [page.index(URLS_4[k]) for k, _ in blp.PLATFORMS]
            self.assertEqual(idx, sorted(idx), "button order must follow PLATFORMS")
            self.assertIn("# 254 : Who Holds the Keys?", page)
            self.assertNotIn(SHOW_FALLBACK, page)
            self.assertIn(f'<a href="{CANONICAL}">Research page</a>', page)
            self.assertTrue(res["changed"])

    def test_missing_platform_hides_button_never_dead(self):
        with tempfile.TemporaryDirectory() as tmp:
            partial = {k: v for k, v in URLS_4.items() if k != "youtube_music"}
            hub, src, listen = _fixture(tmp, platforms=partial)
            res = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                        listen_dir=listen)
            self.assertTrue(res["ok"], res)
            page = (listen / "254.md").read_text(encoding="utf-8")
            self.assertNotIn("YouTube Music", page)
            self.assertNotIn('href=""', page)
            for url in partial.values():
                self.assertIn(url, page)

    def test_zero_verified_urls_refused_no_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, platforms={})
            res = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                        listen_dir=listen)
            self.assertFalse(res["ok"])
            self.assertFalse((listen / "254.md").exists())

    def test_missing_urls_file_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = Path(tmp) / "dd_hub"
            src = Path(tmp) / "src"
            listen = Path(tmp) / "listen"
            (hub / "episodes" / "254").mkdir(parents=True)
            src.mkdir(parents=True)
            res = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                        listen_dir=listen)
            self.assertFalse(res["ok"])
            self.assertFalse(listen.exists())

    def test_pre_254_refused_no_backfill(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, ep="253")
            res = blp.build_listen_page("253", src_dir=src, hub_root=hub,
                                        listen_dir=listen)
            self.assertFalse(res["ok"])
            self.assertIn("no backfill", res["reason"])
            self.assertFalse((listen / "253.md").exists())

    def test_cover_rendered_when_present_omitted_when_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, cover=True)
            res = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                        listen_dir=listen)
            self.assertTrue(res["cover"])
            page = (listen / "254.md").read_text(encoding="utf-8")
            self.assertIn("../img/254.png", page)
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp, cover=False)
            res = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                        listen_dir=listen)
            self.assertTrue(res["ok"], res)
            self.assertFalse(res["cover"])
            page = (listen / "254.md").read_text(encoding="utf-8")
            self.assertNotIn("<img", page)

    def test_summary_never_touched(self):
        # Issue 258: no SUMMARY entry, no deploy wiring.
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp)
            before = (src / "SUMMARY.md").read_text(encoding="utf-8")
            self.assertTrue(blp.build_listen_page(
                "254", src_dir=src, hub_root=hub, listen_dir=listen)["ok"])
            self.assertTrue(blp.build_listen_page(
                "254", src_dir=src, hub_root=hub, listen_dir=listen)["ok"])
            after = (src / "SUMMARY.md").read_text(encoding="utf-8")
            self.assertEqual(before, after)
            self.assertNotIn("listen/", after)

    def test_repeat_build_reports_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp)
            first = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                          listen_dir=listen)
            second = blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                           listen_dir=listen)
            self.assertTrue(first["changed"])
            self.assertFalse(second["changed"])

    def test_no_javascript_no_target_blank(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub, src, listen = _fixture(tmp)
            blp.build_listen_page("254", src_dir=src, hub_root=hub,
                                  listen_dir=listen)
            page = (listen / "254.md").read_text(encoding="utf-8")
            self.assertNotIn("<script", page.lower())
            self.assertNotIn("target=", page)

    def test_real_hub_254_has_four_verified_platforms(self):
        hub = blp.resolve_hub_root()
        urls_file = hub / "episodes" / "254" / "podcast_urls.json"
        if not urls_file.exists():
            self.skipTest(f"no hub 254 urls at {urls_file}")
        title, verified, research = blp._read_hub_urls("254", hub)
        self.assertEqual(title, "254 : Who Holds the Keys?")
        for key in ("spotify", "apple_podcasts", "fountain", "youtube_music"):
            self.assertTrue(verified.get(key), f"missing verified {key}")
        self.assertEqual(research, CANONICAL)


if __name__ == "__main__":
    unittest.main()
