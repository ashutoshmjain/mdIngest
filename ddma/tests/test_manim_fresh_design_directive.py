"""Unit tests for per-clip Manim design directives (Spec H2 X, Part A5).

Pins: "anchor" forces kind anchor (reported); an equation name matching a
catalog entry picks that catalog member (never invented); an equation name
matching nothing degrades to anchor WITH a directive-unmatched report;
empty directive behaves exactly as today (no directive keys stored).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import manim_fresh_design as F


CATALOG = [
    {"section": "4.",
     "text": "modular flow of the observer algebra",
     "norm": F.normalize_eq("modular flow of the observer algebra")},
    {"section": "4.",
     "text": "thermal time arrow and entropy growth",
     "norm": F.normalize_eq("thermal time arrow and entropy growth")},
]

TR = "First hook sentence here. Second sentence follows it. Third ends it."


class TestDirective(unittest.TestCase):
    def test_anchor_forces_anchor(self):
        art, reports = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="make this an anchor")
        d = art["design"]
        self.assertEqual(d["kind"], "anchor")
        self.assertEqual(d["directive"], "make this an anchor")
        self.assertEqual(d["directive_report"],
                         "directive-honored: forced anchor")
        self.assertTrue(any("directive-honored: forced anchor" in r
                            for r in reports))

    def test_negated_anchor_does_not_force(self):
        self.assertFalse(F._directive_forces_anchor("no anchor here"))
        self.assertFalse(F._directive_forces_anchor("without anchor"))
        self.assertTrue(F._directive_forces_anchor("anchor only"))

    def test_equation_name_picks_catalog_member(self):
        art, reports = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="use the thermal-time equation")
        d = art["design"]
        self.assertEqual(d["kind"], "formula")
        self.assertEqual(d["equation_norm"], CATALOG[1]["norm"])
        self.assertEqual(d["directive"], "use the thermal-time equation")
        self.assertTrue(d["directive_report"].startswith(
            "directive-honored: equation "))
        # The picked equation is a catalog member, never invented.
        self.assertIn(d["equation_norm"], [c["norm"] for c in CATALOG])

    def test_unmatched_equation_degrades_reported(self):
        art, reports = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="use the blorpt equation")
        d = art["design"]
        self.assertEqual(d["kind"], "anchor")
        self.assertIsNone(d["equation_norm"])
        self.assertEqual(d["directive"], "use the blorpt equation")
        self.assertTrue(d["directive_report"].startswith(
            "directive-unmatched:"))
        self.assertTrue(any("directive-unmatched:" in r for r in reports))

    def test_topic_hint_keeps_valid_design(self):
        art, reports = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="lean into the mirror idea")
        d = art["design"]
        self.assertIn(d["kind"], ("anchor", "formula", "diagram"))
        self.assertEqual(d["directive"], "lean into the mirror idea")
        if d["kind"] == "formula":
            self.assertIn(d["equation_norm"],
                          [c["norm"] for c in CATALOG])

    def test_empty_directive_is_historical(self):
        art, reports = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5,
            directive="")
        d = art["design"]
        self.assertNotIn("directive", d)
        self.assertNotIn("directive_report", d)
        art2, _ = F.design_clip_artifact(
            TR, "Clip T", 60.0, CATALOG, genai_mod=None, clip_num=5)
        d2 = art2["design"]
        self.assertEqual(d["kind"], d2["kind"])
        self.assertEqual(d.get("equation_norm"), d2.get("equation_norm"))


class TestClip3FormulaLandingAndHonestCompletion(unittest.TestCase):
    """Spec H2 XXV: Clip 3 FORMULA tex_tmp lifecycle + equation_tex backfill + honest completion check."""

    def test_v1_formula_tex_tmp_kept_until_after_manim_render_and_backfills_equation_tex(self):
        from pathlib import Path
        ddma_dir = Path(__file__).resolve().parent.parent
        curator_src = (ddma_dir / "scratch" / "run_curator.py").read_text(encoding="utf-8")

        # 1. Verify tex_tmp cleanup happens AFTER render_manim_infographic_mp4
        idx_mk = curator_src.find('tex_tmp = _tf.mkdtemp(prefix="texrows_')
        self.assertNotEqual(idx_mk, -1)
        idx_render = curator_src.find("_manim_engine.render_manim_infographic_mp4(", idx_mk)
        idx_rm = curator_src.find("shutil.rmtree(tex_tmp, ignore_errors=True)", idx_mk)
        self.assertNotEqual(idx_render, -1)
        self.assertNotEqual(idx_rm, -1)
        self.assertLess(
            idx_render,
            idx_rm,
            "render_manim_infographic_mp4 must run BEFORE shutil.rmtree(tex_tmp) so SVGMobject files exist during Manim render",
        )

        # 2. Verify apply_configurator_overrides_to_storyboard backfills equation_tex even when same_kind and same_slot
        cat = [
            {
                "section": "2.1 The Cancellation Law and Integral Domains",
                "text": "a ( x − y ) = 0",
                "norm": "a ( x − y ) = 0",
                "tex": "a(x - y) = 0",
            }
        ]
        art, _ = F.design_clip_artifact(TR, "Cancellation Law", 60.0, cat, kind="formula", equation_ref=0)
        sb = {
            "clip_num": 3,
            "clip_title": "Cancellation Law",
            "total_duration": 60.0,
            "design": dict(art["design"]),  # no equation_tex yet
            "scenes": art["stages"],
            "stages": art["stages"],
        }
        self.assertNotIn("equation_tex", sb["design"])
        updated, changed = F.apply_configurator_overrides_to_storyboard(
            sb, TR, "Cancellation Law", 60.0, cat,
            clip_num=3, kind="formula", equation_ref=0, ep_num="250"
        )
        self.assertTrue(changed)
        self.assertEqual(updated["design"]["kind"], "formula")
        self.assertEqual(updated["design"]["equation_ref"], 0)
        self.assertEqual(updated["design"]["equation_tex"], "a(x - y) = 0")

    def test_v2_honest_complete_fails_when_no_video_file_produced(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import beats_server

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_ddma = td_path / "ddma"
            fake_hub = td_path / "dd_hub"
            (fake_ddma / "clips").mkdir(parents=True)
            (fake_hub / "episodes" / "250").mkdir(parents=True)

            with mock.patch.object(beats_server, "DDMA_DIR", fake_ddma), \
                 mock.patch.object(beats_server, "DD_HUB_ROOT", fake_hub):
                # When no video file exists at any of the 4 paths, _h2_verify_manim_video_landed must raise
                with self.assertRaises(RuntimeError) as ctx:
                    beats_server._h2_verify_manim_video_landed("250", 3)
                self.assertIn("Manim render produced no video file for ep 250 clip 3", str(ctx.exception))

                # Also verify _h2_run_design_group marks the job "failed" (never "done") when curator reports "done"
                # without producing a video file at any of the 4 checked paths
                group_id = "test-h2-250-honest"
                beats_server.H2_DESIGN_GROUPS[group_id] = {
                    "ep": "250",
                    "finished": False,
                    "cancelled": False,
                    "jobs": [
                        {
                            "clip": 3,
                            "status": "queued",
                            "progress": 0,
                            "stage": "",
                            "force_regen": False,
                            "rerender": True,
                            "body_words": [(0.0, 0.5, "Clip"), (0.5, 1.0, "three.")],
                        }
                    ],
                }

                class _FakeResp:
                    def __init__(self, payload):
                        self._raw = __import__("json").dumps(payload).encode("utf-8")
                    def read(self):
                        return self._raw
                    def __enter__(self):
                        return self
                    def __exit__(self, *args):
                        return False

                def _fake_urlopen(req, timeout=30):
                    url = req.full_url
                    if "/generate-manim-infographic" in url:
                        return _FakeResp({"accepted": True, "job_id": "job-250-3", "design": {"kind": "formula"}})
                    if "/generate-manim-status" in url:
                        return _FakeResp({"success": True, "state": "done", "progress": 100, "stage": "done", "detail": {"success": True}})
                    raise AssertionError(f"Unexpected URL: {url}")

                try:
                    with mock.patch.object(beats_server, "_h2_load_episode_plan_clips", return_value=[{"num": 3, "title": "Cancellation Law", "text": TR}]), \
                         mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen), \
                         mock.patch("time.sleep", return_value=None):
                        beats_server._h2_run_design_group(group_id)
                    job = beats_server.H2_DESIGN_GROUPS[group_id]["jobs"][0]
                    self.assertEqual(job["status"], "failed", "Job with no produced video file must report 'failed', never 'done'")
                    self.assertIn("Manim render produced no video file for ep 250 clip 3", job.get("error", ""))

                    # Once a non-empty video file exists at one of the 4 checked paths, _h2_verify_manim_video_landed succeeds
                    vid_path = fake_ddma / "clips" / "250-3-infographic.mp4"
                    vid_path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
                    resolved = beats_server._h2_verify_manim_video_landed("250", 3)
                    self.assertEqual(resolved, vid_path)
                finally:
                    beats_server.H2_DESIGN_GROUPS.pop(group_id, None)


class TestManimLinksKindAndQrCode(unittest.TestCase):
    """Spec F (Part F / V8): Manim LINKS kind configurator dropdown, single scannable QR code render, and fallback."""

    def test_v8_links_kind_design_fallback_and_qr_decode(self):
        import json
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path
        try:
            import cv2
        except ImportError:
            self.skipTest("cv2 (opencv-python) not installed in this environment")
        import numpy as np
        import manim_infographic_engine as engine

        ddma_dir = Path(__file__).resolve().parent.parent
        beats_html = (ddma_dir / "beats.html").read_text(encoding="utf-8")

        # 1. Verify configurator offers LINKS as fourth Kind and has #lf-cfg-link dropdown with all 5 platforms
        self.assertIn('<option value="links"', beats_html)
        self.assertIn('id="lf-cfg-link"', beats_html)
        for opt in ("web", "spotify", "apple_podcasts", "fountain", "youtube_music"):
            self.assertIn(f"v: '{opt}'", beats_html)

        # 2. Design a LINKS clip choosing Spotify with real dissemination URLs
        links_map = {
            "web": "https://deepdive.shutri.com/251.html",
            "spotify": "https://open.spotify.com/episode/2tBjjAeAcEkM5b7AkXfWeW",
            "apple_podcasts": "https://podcasts.apple.com/us/podcast/deep-dive-with-gemini/id1844532251",
            "fountain": "https://fountain.fm/show/7LBvZT6ffpGyubvk8aSF",
            "youtube_music": "https://music.youtube.com",
            "has_podcast_urls": True,
        }
        art, reports = F.design_clip_artifact(
            TR,
            "Intension and the Active Attention",
            12.0,
            CATALOG,
            clip_num=1,
            kind="links",
            link_platform="spotify",
            links_map=links_map,
            ep_num="251",
        )
        design = art["design"]
        self.assertEqual(design["kind"], "links")
        self.assertEqual(design["link_platform"], "spotify")
        self.assertEqual(design["link_label"], "Spotify")
        self.assertEqual(design["link_url"], links_map["spotify"])
        self.assertIn("kind-forced: links; link-picked: spotify", design.get("directive_report", ""))

        # 3. Verify fallback when podcast_urls.json is missing / platform link unavailable: falls back to web QR code, reported
        missing_links_map = {
            "web": "https://deepdive.shutri.com/251.html",
            "spotify": "",
            "apple_podcasts": "",
            "fountain": "",
            "youtube_music": "",
            "has_podcast_urls": False,
        }
        fb_art, fb_reports = F.design_clip_artifact(
            TR,
            "Intension and the Active Attention",
            12.0,
            CATALOG,
            clip_num=1,
            kind="links",
            link_platform="spotify",
            links_map=missing_links_map,
            ep_num="251",
        )
        fb_design = fb_art["design"]
        self.assertEqual(fb_design["kind"], "links")
        self.assertEqual(fb_design["link_platform"], "web")
        self.assertEqual(fb_design["link_label"], "Web")
        self.assertEqual(fb_design["link_url"], "https://deepdive.shutri.com/251.html")
        self.assertIn("link-fallback-web:", fb_design.get("directive_report", ""))

        # 4. Render the LINKS frame (740x740) in a temp dir outside the repo and decode the QR code from the rendered MP4 frame
        tmp_dir = Path(tempfile.mkdtemp(prefix="v8_links_qr_"))
        try:
            audio_mp3 = tmp_dir / "251-1.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "4", "-q:a", "9", str(audio_mp3)],
                capture_output=True,
                check=True,
            )
            out_mp4 = tmp_dir / "251-1-infographic.mp4"
            stage = dict(art["stages"][0])
            stage["start"], stage["end"] = 0.0, 4.0
            stage["_render_archetype"] = "LINKS"
            stage["_render_title"] = "Intension and the Active Attention"
            stage["_render_ep"] = "251"

            # Confirm generated Manim code contains footer LINKS + Ep 251 and NO raw URL text object
            code = F.render_stage_manim_code(stage, "LinksStage1", 4.0)
            self.assertIn('"LINKS"', code)
            self.assertIn('"deepDive podcast \\u00b7 Ep 251"' if "\\u00b7" in code else "deepDive podcast · Ep 251", code)
            self.assertIn('"Spotify"', code)
            self.assertNotIn(links_map["spotify"], code, "Frame must show the QR code, not a text URL")

            engine.render_manim_infographic_mp4([stage], str(audio_mp3), str(out_mp4), duration=4.0)
            self.assertTrue(out_mp4.exists() and out_mp4.stat().st_size > 0)

            frame_png = tmp_dir / "frame.png"
            subprocess.run(
                ["ffmpeg", "-y", "-ss", "1.0", "-i", str(out_mp4), "-frames:v", "1", str(frame_png)],
                capture_output=True,
                check=True,
            )
            img = cv2.imread(str(frame_png))
            self.assertIsNotNone(img)
            self.assertEqual(img.shape, (740, 740, 3))

            detector = cv2.QRCodeDetector()
            decoded_url, points, _ = detector.detectAndDecode(img)
            self.assertEqual(
                decoded_url,
                links_map["spotify"],
                f"Rendered 740x740 Manim LINKS frame QR code must decode to {links_map['spotify']!r}, got {decoded_url!r}",
            )
            # Confirm QR bounding box sits fully inside the 740x740 pane clear of top title and bottom footer
            pts = points[0]
            min_x, min_y = float(np.min(pts[:, 0])), float(np.min(pts[:, 1]))
            max_x, max_y = float(np.max(pts[:, 0])), float(np.max(pts[:, 1]))
            self.assertGreater(min_x, 150.0)
            self.assertLess(max_x, 590.0)
            self.assertGreater(min_y, 120.0)
            self.assertLess(max_y, 520.0)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
