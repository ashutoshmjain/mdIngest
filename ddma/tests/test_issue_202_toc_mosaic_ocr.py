"""Unit tests for Issue 202 — TOC from Mosaic segment titles via OCR
(contract as amended by Issue 204: the OCR extraction PATH is removed
from the TOC flow — design, re-render, suggest and the endpoint now use
the transcript keyword map. The mosaic_toc_ocr LIBRARY module and its
pure-unit tests stay: band helpers, run merging, even selection and the
synthetic end-to-end still pin the module. The resolution contract is
now explicit typed items > transcript keywords > visible failure, never
transcript fragments, never Gemini, never OCR).

Pins: band OCR helpers; run merging; even selection; resolution contract
(explicit > keywords > visible fail); reveal-time stage mapping from
keyword/stored times; factory prompt keeps the segment-title rule
(Mosaic titles remain useful in shared clips); re-render reuses stored
times.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import manim_fresh_design as F
import mosaic_toc_ocr as O


def _ocr(at_titles):
    return [{"title": t, "at": a} for t, a in at_titles]


class TestNormalizeTitle(unittest.TestCase):
    def test_strips_leading_numbering(self):
        self.assertEqual(O.normalize_title("2. Post-training Flywheels"),
                         "Post-training Flywheels")
        self.assertEqual(O.normalize_title("4. Market Selection"),
                         "Market Selection")
        self.assertEqual(O.normalize_title("- Frozen Weights"),
                         "Frozen Weights")

    def test_strips_trailing_punctuation(self):
        self.assertEqual(O.normalize_title("Weights are Locked."),
                         "Weights are Locked")

    def test_drops_symbol_tokens(self):
        self.assertEqual(O.normalize_title("Weights are +"), "Weights are")

    def test_filters_chrome(self):
        for chrome in ("Motion Graphics", "mption Graphics",
                       "deepDive podcast", "SUBSCRIBE"):
            self.assertEqual(O.normalize_title(chrome), "", chrome)

    def test_drops_tiny_and_empty(self):
        self.assertEqual(O.normalize_title(""), "")
        self.assertEqual(O.normalize_title("1."), "")
        self.assertEqual(O.normalize_title("ab"), "")


class TestSelectOutline(unittest.TestCase):
    def test_short_list_unchanged_chronological(self):
        cands = [{"title": "B", "at": 20.0}, {"title": "A", "at": 2.0}]
        self.assertEqual(O.select_outline(cands),
                         [{"title": "A", "at": 2.0},
                          {"title": "B", "at": 20.0}])

    def test_nine_selects_six_even_including_first_last(self):
        cands = [{"title": "T%d" % i, "at": float(i * 10)} for i in range(9)]
        sel = O.select_outline(cands)
        self.assertEqual(len(sel), 6)
        self.assertEqual(sel[0]["title"], "T0")
        self.assertEqual(sel[-1]["title"], "T8")
        ats = [c["at"] for c in sel]
        self.assertEqual(ats, sorted(ats))
        # even spread: middle picks land near the 2/5 and 3/5 marks
        self.assertIn(sel[2]["title"], ("T3", "T4"))
        self.assertIn(sel[3]["title"], ("T4", "T5"))


class TestMergeRuns(unittest.TestCase):
    def _run(self, title, first, last=None, count=3):
        return {"title": title, "first": float(first),
                "last": float(last if last is not None else first),
                "count": count}

    def test_gap_merge_same_title(self):
        runs = [self._run("Alpha", 25.0, 26.0, 2),
                self._run("Alpha", 28.0, 29.0, 2)]
        merged = O._merge_runs(runs)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["first"], 25.0)
        self.assertEqual(merged[0]["count"], 4)

    def test_family_merge_word_by_word_build(self):
        runs = [self._run("Post-training", 108.0, 108.0, 1),
                self._run("Post-training Flywheels", 109.0, 115.0, 7)]
        merged = O._merge_runs(runs)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["title"], "Post-training Flywheels")
        self.assertEqual(merged[0]["first"], 108.0)

    def test_distinct_segments_not_merged(self):
        runs = [self._run("Frozen Weights", 51.0, 58.0, 5),
                self._run("Post-training Flywheels", 108.0, 115.0, 7)]
        self.assertEqual(len(O._merge_runs(runs)), 2)


class TestCacheMatch(unittest.TestCase):
    def test_match_and_mismatches(self):
        fp = {"sha1": "abc", "size": 10}
        cache = {"mosaic_run_id": "r1", "video_sha1": "abc", "video_size": 10,
                 "titles": []}
        self.assertTrue(O.cache_entry_matches(cache, "r1", fp))
        self.assertFalse(O.cache_entry_matches(cache, "r2", fp))
        self.assertFalse(O.cache_entry_matches(
            cache, "r1", {"sha1": "zzz", "size": 10}))
        self.assertFalse(O.cache_entry_matches(cache, "r1", {"sha1": "abc"}))
        self.assertFalse(O.cache_entry_matches({}, "r1", fp))
        self.assertFalse(O.cache_entry_matches(None, "r1", fp))


def _chunks(text, start=0.0, step=1.0):
    words, t = [], start
    for w in str(text).split():
        words.append({"word": w, "start": round(t, 2), "end": round(t + step, 2)})
        t += step
    return [{"start": start, "end": round(t, 2), "text": text, "words": words}]


class TestResolveContract(unittest.TestCase):
    def _tw(self, text):
        import toc_keywords as K
        return K.timed_words_from_chunks(_chunks(text))

    def test_explicit_wins_over_keywords(self):
        reports, parts = [], []
        items, times = F._resolve_toc_items(
            "tr", "T", ["Typed One", "Typed Two"], None,
            self._tw("alpha beta gamma delta epsilon " * 8),
            120.0, "", reports, parts)
        self.assertEqual(items, ["Typed One", "Typed Two"])

    def test_keywords_used_and_reported(self):
        reports, parts = [], []
        tw = self._tw("mind bending dimensional filter quiet ocean "
                      "aristotle syllogisms truth tables binary decisions "
                      "algebraic constraints carving reality precondition "
                      "existence invisible eight dimensional harbor " * 3)
        items, times = F._resolve_toc_items(
            "tr", "T", None, None, tw, 200.0, "", reports, parts)
        self.assertTrue(2 <= len(items) <= 6)
        self.assertTrue(any("transcript_keywords" in r for r in reports))

    def test_too_few_keywords_raises(self):
        with self.assertRaises(Exception) as ctx:
            F._resolve_toc_items("tr", "T", None, None,
                                 self._tw("yeah so like stuff " * 8),
                                 120.0, "", [], [])
        self.assertIn("credible keyword", str(ctx.exception))

    def test_no_items_no_words_raises_no_fragments(self):
        long_tr = ("The myth of the single prompt. Your single chat window is "
                   "not giving the AI a will to live. Stateless inference "
                   "freezes every session.")
        with self.assertRaises(Exception) as ctx:
            F._resolve_toc_items(long_tr, "T", None, None, [], 60.0, "",
                                 [], [])
        msg = str(ctx.exception)
        self.assertIn("type short outline titles", msg)
        # no transcript sentence may leak through the failure
        self.assertNotIn("Your single chat window", msg)


class TestRevealTimes(unittest.TestCase):
    TR = ("First hook sentence here. Second sentence follows it. "
          "Third ends it. Fourth carries on. Fifth concludes the clip. "
          "Sixth and last wraps up.")

    def _art(self, items, times=None):
        return F.design_clip_artifact(
            self.TR, "Clip T", 172.0, [], genai_mod=None, clip_num=5,
            kind="toc", toc_items=items, toc_times=times)[0]

    def test_times_stored_and_mapped_to_stages(self):
        items = ["One", "Two", "Three", "Four", "Five", "Six"]
        times = [5.0, 30.0, 60.0, 100.0, 140.0, 170.0]
        art = self._art(items, times)
        d = art["design"]
        self.assertEqual(d["toc_reveal_times"], times)
        # title-only stage shows nothing yet (first reveal after 0)
        self.assertEqual(art["stages"][0]["visual"].get("toc_visible"), 0)
        stages = [s for s in art["stages"] if s.get("kind") == "toc"]
        visibles = [s["visual"].get("toc_visible") for s in stages]
        self.assertEqual(visibles[0], 0)
        self.assertTrue(visibles[1] >= 1)
        # last stage holds everything
        self.assertEqual(visibles[-1], 6)
        # monotone reveal across the build stages
        self.assertEqual(visibles, sorted(visibles))

    def test_no_times_even_spread_preserved(self):
        # even spread starts the first item at 0.0, so there is no
        # title-only stage: the first stage already reveals item one.
        art, _ = F.design_clip_artifact(
            self.TR, "Clip T", 60.0, [], genai_mod=None, clip_num=5,
            kind="toc", toc_items=["one", "two", "three"])
        stages = [s for s in art["stages"] if s.get("kind") == "toc"]
        visibles = [s["visual"].get("toc_visible") for s in stages]
        self.assertEqual(visibles, [1, 2, 3])
        brights = [s["visual"].get("toc_bright") for s in stages]
        self.assertEqual(brights, [0, 1, -1])

    def test_rerender_reuses_stored_times(self):
        art = self._art(["One", "Two"], [5.0, 55.0])
        sb = {"design": dict(art["design"]),
              "stages": [dict(s) for s in art["stages"]],
              "scenes": [dict(s) for s in art["stages"]]}
        out, changed = F.apply_configurator_overrides_to_storyboard(
            sb, self.TR, "Clip T", 172.0, [], kind="toc")
        self.assertFalse(changed)

    def test_rerender_regenerates_without_times(self):
        # stored items but no stored times: re-render derives even-spread
        # times (Issue 204: no OCR anywhere in the loop).
        art = self._art(["One", "Two"], [5.0, 55.0])
        art["design"].pop("toc_reveal_times", None)
        sb = {"design": dict(art["design"]),
              "stages": [dict(s) for s in art["stages"]],
              "scenes": [dict(s) for s in art["stages"]]}
        out, changed = F.apply_configurator_overrides_to_storyboard(
            sb, self.TR, "Clip T", 172.0, [], kind="toc",
            directive="a new instruction")
        self.assertTrue(changed)
        self.assertEqual(len(out["design"]["toc_reveal_times"]), 2)
        self.assertNotIn("toc_ocr", out["design"])


class TestFactoryPrompt(unittest.TestCase):
    def _factory_file(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return os.path.join(here, "..", "scratch",
                            "mosaic_factory_defaults.json")

    def test_segment_title_rule_present(self):
        data = json.load(open(self._factory_file(), encoding="utf-8"))
        prompt = data["mosaic_default_prompt"]
        self.assertIn("SEGMENT TITLES", prompt)
        self.assertIn("3 to 5 words", prompt)
        self.assertIn("same screen position and same style", prompt)


class TestEndToEndSynthetic(unittest.TestCase):
    """Render title cards with PIL, mux to mp4, extract via the module.

    Gated on Tesseract + ffmpeg presence; the live 252 run covers the
    real-video path.
    """
    TITLES = [("Alpha Segment", 0), ("Beta Segment", 6), ("Gamma Segment", 12)]

    @unittest.skipUnless(O.find_tesseract() and shutil.which("ffmpeg"),
                         "tesseract/ffmpeg unavailable")
    def test_synthetic_run_recovers_titles(self):
        from PIL import Image, ImageDraw, ImageFont
        tmp = tempfile.mkdtemp(prefix="toc202_")
        try:
            font = None
            for candidate in (r"C:\Windows\Fonts\arial.ttf",
                              r"C:\Windows\Fonts\segoeui.ttf"):
                if os.path.isfile(candidate):
                    try:
                        font = ImageFont.truetype(candidate, 72)
                        break
                    except Exception:
                        continue
            if font is None:
                self.skipTest("no usable TTF on this machine")
            frames_dir = os.path.join(tmp, "fr")
            os.makedirs(frames_dir)
            fps = 2
            total = 18
            for i in range(total * fps):
                t = i / float(fps)
                title = ""
                for text, start in self.TITLES:
                    if t >= start:
                        title = text
                im = Image.new("RGB", (1080, 1080), (0, 0, 0))
                if title:
                    dr = ImageDraw.Draw(im)
                    dr.text((540, 850), title, font=font, fill="white",
                            anchor="mm")
                im.save(os.path.join(frames_dir, "f%04d.png" % i))
            mp4 = os.path.join(tmp, "syn.mp4")
            r = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-framerate", str(fps),
                 "-i", os.path.join(frames_dir, "f%04d.png"),
                 "-pix_fmt", "yuv420p", mp4],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr[-500:])
            out = O.extract_segment_titles(mp4, fps=1.0, workdir=tmp)
            got = [c["title"] for c in out["titles"]]
            for text, _ in self.TITLES:
                self.assertIn(text, got)
            ats = [c["at"] for c in out["titles"]]
            self.assertEqual(ats, sorted(ats))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _syn_video(tmp, titles, size=(1080, 1080), band="bottom", fps=2,
              total=18):
    """Render title cards with PIL and mux to mp4. Returns the mp4 path.

    band="bottom" draws at y=850 (segment-title zone low); band="top"
    draws at y=80 (segment-title zone high).
    """
    from PIL import Image, ImageDraw, ImageFont
    font = None
    for candidate in (r"C:\Windows\Fonts\arial.ttf",
                      r"C:\Windows\Fonts\segoeui.ttf"):
        if os.path.isfile(candidate):
            try:
                font = ImageFont.truetype(candidate, 72)
                break
            except Exception:
                continue
    if font is None:
        raise unittest.SkipTest("no usable TTF on this machine")
    frames_dir = os.path.join(tmp, "fr")
    os.makedirs(frames_dir)
    y = 80 if band == "top" else 850
    for i in range(total * fps):
        t = i / float(fps)
        title = ""
        for text, start in titles:
            if t >= start:
                title = text
        im = Image.new("RGB", size, (0, 0, 0))
        if title:
            dr = ImageDraw.Draw(im)
            dr.text((size[0] // 2, y), title, font=font, fill="white",
                    anchor="mm")
        im.save(os.path.join(frames_dir, "f%04d.png" % i))
    mp4 = os.path.join(tmp, "syn_%s.mp4" % band)
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-framerate", str(fps),
         "-i", os.path.join(frames_dir, "f%04d.png"),
         "-pix_fmt", "yuv420p", mp4],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg mux failed: %s" % r.stderr[-500:])
    return mp4


class TestMultiBand(unittest.TestCase):
    TITLES = [("Alpha Segment", 0), ("Beta Segment", 6), ("Gamma Segment", 12)]

    @unittest.skipUnless(O.find_tesseract() and shutil.which("ffmpeg"),
                         "tesseract/ffmpeg unavailable")
    def test_top_band_titles_recovered(self):
        tmp = tempfile.mkdtemp(prefix="toc203_")
        try:
            mp4 = _syn_video(tmp, self.TITLES, band="top")
            out = O.extract_segment_titles(mp4, fps=1.0, workdir=tmp)
            self.assertEqual(out["diag"].get("band"), "top")
            got = [c["title"] for c in out["titles"]]
            for text, _ in self.TITLES:
                self.assertIn(text, got)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @unittest.skipUnless(O.find_tesseract() and shutil.which("ffmpeg"),
                         "tesseract/ffmpeg unavailable")
    def test_bottom_band_still_wins_for_low_titles(self):
        tmp = tempfile.mkdtemp(prefix="toc203_")
        try:
            mp4 = _syn_video(tmp, self.TITLES, band="bottom")
            out = O.extract_segment_titles(mp4, fps=1.0, workdir=tmp)
            self.assertEqual(out["diag"].get("band"), "bottom")
            got = [c["title"] for c in out["titles"]]
            for text, _ in self.TITLES:
                self.assertIn(text, got)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @unittest.skipUnless(O.find_tesseract() and shutil.which("ffmpeg"),
                         "tesseract/ffmpeg unavailable")
    def test_empty_bands_fail_visibly(self):
        tmp = tempfile.mkdtemp(prefix="toc203_")
        try:
            from PIL import Image
            frames_dir = os.path.join(tmp, "fr")
            os.makedirs(frames_dir)
            for i in range(10):
                Image.new("RGB", (1080, 1080), (0, 0, 0)).save(
                    os.path.join(frames_dir, "f%04d.png" % i))
            mp4 = os.path.join(tmp, "blank.mp4")
            r = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-framerate", "2",
                 "-i", os.path.join(frames_dir, "f%04d.png"),
                 "-pix_fmt", "yuv420p", mp4],
                capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0)
            out = O.extract_segment_titles(mp4, fps=1.0, workdir=tmp)
            self.assertEqual(out["titles"], [])
            self.assertTrue(out["diag"].get("ok"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestClampReport(unittest.TestCase):
    TR = ("First hook sentence here. Second follows it. Third ends it. "
          "Fourth carries on. Fifth concludes the clip. Sixth wraps up.")

    def test_times_beyond_body_clamped_with_report(self):
        art, _ = F.design_clip_artifact(
            self.TR, "Clip T", 60.0, [], genai_mod=None, clip_num=5,
            kind="toc", toc_items=["One", "Two"], toc_times=[5.0, 500.0])
        d = art["design"]
        self.assertEqual(d["toc_reveal_times"], [5.0, 60.0])
        self.assertTrue(any("toc-reveal: clamped" in r
                            for r in d.get("reports", [])))
        stages = [s for s in art["stages"] if s.get("kind") == "toc"]
        self.assertEqual(stages[-1]["visual"].get("toc_visible"), 2)


class TestStructuredErrors(unittest.TestCase):
    def test_curator_detail_extracted_from_500_body(self):
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.abspath(__file__)), ".."))
        import beats_server as B
        payload = json.dumps(
            {"success": False,
             "error": "TOC/OCR ep 253 clip 0: only 0 credible"}).encode()

        class Fake500(Exception):
            code = 500

            def read(self):
                return payload

        self.assertEqual(
            B._curator_error_detail(Fake500()),
            "TOC/OCR ep 253 clip 0: only 0 credible")

    def test_curator_detail_none_on_empty_body(self):
        sys.path.insert(0, os.path.join(
            os.path.dirname(os.path.abspath(__file__)), ".."))
        import beats_server as B

        class FakeEmpty(Exception):
            code = 500

            def read(self):
                return b""

        self.assertIsNone(B._curator_error_detail(FakeEmpty()))

    def test_missing_transcript_error_names_clip_and_next_action(self):
        # Issue 204: no timestamped transcript words -> visible failure
        # naming the clip and the next action (transcribe or type items).
        sys.path.insert(
            0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "..", "scratch"))
        import run_curator as rc
        real_load = rc.load_plan
        try:
            rc.load_plan = lambda project_id: [
                {"num": 0, "title": "Clip Zero"}]
            sug, err = rc.suggest_toc_keywords("episode_253", 0)
        finally:
            rc.load_plan = real_load
        self.assertIsNone(sug)
        self.assertIn("clip 0", err)
        self.assertIn("type short outline titles", err)


if __name__ == "__main__":
    unittest.main()
