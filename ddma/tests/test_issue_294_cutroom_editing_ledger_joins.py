#!/usr/bin/env python3
"""Issue 294 — Cutroom interior word/phrase delete with interval arithmetic.

- Req 1: body-timeline pieces mirror the JS pill walk (audio order, music
  advance, speech shift-back after a sting, 5ms per interior join);
  transcript-derived words stay coherent with the current excision set
  (pre-delete filter+shift via the compile-path mapping, post-delete
  served as-is), with a stored-words fallback.
- Req 2: each interior cut yields one join {body, before_ep, after_ep,
  seg_index, entry}; edge trims yield no join.
- Req 3: removed-words ledger groups records by entry id (legacy records
  without an entry form their own rows), with stored removed text,
  seconds, body + episode ranges; deterministic entry ids (xN).
- Duration mirrors the pill (body + intro + outro, last clip no outro).
- Server endpoints exist, are locked-gated, refuse (never substitute) on
  music-only / would-empty-segment / unknown-entry, and never trigger
  Mosaic, transcription, publish, or social paths.
"""
import json
import os
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
sys.path.insert(0, str(REPO_ROOT / "ddma" / "scratch"))

RUN_CURATOR_SRC = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(
    encoding="utf-8")
CURATOR_HTML = (REPO_ROOT / "ddma" / "curator.html").read_text(
    encoding="utf-8")


def _clip(**kw):
    base = {"num": 9, "locked": True, "intro_offset": 1.7,
            "segments": [
                {"type": "audio", "start": 100.0, "end": 110.0},
                {"type": "music", "duration": 5.5, "silence_before": 0.2,
                 "crossfade": 1.0},
                {"type": "audio", "start": 200.0, "end": 210.0},
            ],
            "_caption_words": [
                {"word": "w%d" % i, "start": 0.0 + i * 0.5,
                 "end": 0.4 + i * 0.5} for i in range(20)],
            "excisions": []}
    base.update(kw)
    return base


class TestIssue294Pieces(unittest.TestCase):
    def test_body_walk_matches_pill(self):
        import run_curator as RC
        pieces, body = RC._editing_body_pieces(_clip())
        # 10s speech, sting advances 5.7, speech shifts back 1.0, +10s.
        self.assertEqual(
            [(p[2], p[3], p[4]) for p in pieces],
            [(0, 100.0, 110.0), (2, 200.0, 210.0)])
        self.assertAlmostEqual(body, 10.0 + 0.2 + 5.5 - 1.0 + 10.0,
                               places=3)
        self.assertAlmostEqual(pieces[1][0], 10.0 + 0.2 + 5.5 - 1.0,
                               places=3)

    def test_interior_cut_deducts_5ms_join(self):
        import run_curator as RC
        c = _clip(excisions=[{"seg_index": 0, "start_s": 102.0,
                              "end_s": 104.0, "entry": "x1"}])
        pieces, body = RC._editing_body_pieces(c)
        self.assertEqual(len(pieces), 3)
        self.assertAlmostEqual(body, (10.0 - 2.0 - 0.005) + 5.7 - 1.0 + 10.0,
                               places=3)

    def test_duration_mirrors_pill(self):
        import run_curator as RC
        plan = [{"num": 9}, {"num": 10}]
        self.assertAlmostEqual(
            RC._editing_duration(_clip(), plan), 24.7 + 1.7 + 4.0, places=2)
        # Last clip: no outro.
        self.assertAlmostEqual(
            RC._editing_duration(_clip(), [{"num": 9}]), 24.7 + 1.7, places=2)
        self.assertEqual(RC._editing_duration(_clip(segments=[]), plan), 0.0)


class TestIssue294JoinsLedger(unittest.TestCase):
    def test_interior_cut_yields_one_join(self):
        import run_curator as RC
        c = _clip(excisions=[{"seg_index": 0, "start_s": 102.0,
                              "end_s": 104.0, "entry": "x1",
                              "text": "cut words"}])
        joins = RC._editing_joins(c)
        self.assertEqual(len(joins), 1)
        j = joins[0]
        self.assertEqual((j["before_ep"], j["after_ep"],
                          j["seg_index"], j["entry"]),
                         (102.0, 104.0, 0, "x1"))
        self.assertAlmostEqual(j["body"], 2.0, places=2)

    def test_edge_trim_yields_no_join(self):
        import run_curator as RC
        c = _clip(excisions=[{"seg_index": 0, "start_s": 100.0,
                              "end_s": 101.0, "entry": "x1"}])
        self.assertEqual(RC._editing_joins(c), [])

    def test_ledger_groups_by_entry_with_text(self):
        import run_curator as RC
        c = _clip(excisions=[
            {"seg_index": 0, "start_s": 102.0, "end_s": 103.0,
             "entry": "x1", "text": "hello"},
            {"seg_index": 2, "start_s": 205.0, "end_s": 206.5,
             "entry": "x1", "text": "world"},
            {"seg_index": 0, "start_s": 100.0, "end_s": 100.5},
        ])
        ledger = RC._editing_ledger(c)
        self.assertEqual([r["entry"] for r in ledger], ["x1", "legacy-1"])
        x1 = ledger[0]
        self.assertEqual(x1["text"], "hello world")
        self.assertAlmostEqual(x1["seconds"], 1.0 + 1.5, places=3)
        self.assertEqual((x1["start_ep"], x1["end_ep"]), (102.0, 206.5))
        self.assertIsNotNone(x1["start_body"])

    def test_stored_fallback_serves_verbatim(self):
        import run_curator as RC
        # No transcript available: the stored list is served verbatim
        # (no guessing, no shifting) with vintage "stored".
        c = _clip(excisions=[{"seg_index": 0, "start_s": 102.0,
                              "end_s": 104.0, "entry": "x1"}])
        words, vintage = RC._editing_current_words(c, None)
        self.assertEqual(vintage, "stored")
        self.assertEqual(len(words), 20)
        self.assertEqual(words[0]["word"], "w0")

    def test_transcript_derivation_matches_compile_path(self):
        import run_curator as RC
        import tempfile
        words = [{"word": "alpha", "start": 100.0, "end": 100.4},
                 {"word": "beta", "start": 102.5, "end": 102.9},
                 {"word": "gamma", "start": 105.0, "end": 105.4}]
        with tempfile.TemporaryDirectory() as tmp:
            proj = os.path.join(tmp, "projects", "episode_777")
            os.makedirs(proj)
            with open(os.path.join(proj, "transcription.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"segments": [{"words": words}]}, f)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                c = _clip(segments=[{"type": "audio", "start": 100.0,
                                     "end": 110.0}],
                          _caption_words=[],
                          excisions=[{"seg_index": 0, "start_s": 102.0,
                                      "end_s": 104.0, "entry": "x1"}])
                got, vintage = RC._editing_current_words(c, "777")
                self.assertEqual(vintage, "transcript")
                # beta sits in the excised span -> gone; gamma shifts by
                # the excised 2s (minus the 5ms compile-path join offset).
                self.assertEqual([w["word"] for w in got],
                                 ["alpha", "gamma"])
                gamma = got[1]
                self.assertAlmostEqual(gamma["start"], 105.0 - 100.0 - 2.0,
                                       places=1)
            finally:
                os.chdir(old)


class TestIssue294Endpoints(unittest.TestCase):
    def _block(self, route, nxt):
        seg = RUN_CURATOR_SRC.split("'%s'" % route)[1]
        return seg.split("'%s'" % nxt)[0]

    def test_routes_present_and_prelock_gated(self):
        # Issue 296: mutations refuse LOCKED clips (pre-lock gate) — the
        # 294 locked-only polarity is superseded.
        for route in ("'/clip-words'", "'/clip-joins'", "'/clip-join-audio'",
                      "'/clip-excise'", "'/clip-unexcise'"):
            self.assertIn(route, RUN_CURATOR_SRC, route)
        for route, nxt in (("/clip-excise", "/clip-unexcise"),
                           ("/clip-unexcise", "/draft-accept")):
            block = self._block(route, nxt)
            self.assertIn('if target_clip.get("locked"):', block, route)
            self.assertIn("403", block, route)
            self.assertIn('"reason": "locked"', block, route)

    def test_refusals_reported_never_substituted(self):
        excise = self._block("/clip-excise", "/clip-unexcise")
        for reason in ("music-only", "would-empty-segment",
                       "range-out-of-bounds", "already-excised",
                       "unknown-entry", "locked"):
            self.assertIn('"%s"' % reason, RUN_CURATOR_SRC, reason)
        # Refusals are success:false with a reason, not a swapped file.
        self.assertIn('"success": False, "reason"', excise)

    def test_no_mosaic_transcription_publish_triggers(self):
        # Reads must not write, compile, or start anything; mutations may
        # only invalidate + recompile Draft (skip_whisper). Transcript
        # access is read-only json.load in _editing_transcript_words.
        for route, nxt in (("/clip-words", "/clip-joins"),
                           ("/clip-joins", "/clip-join-audio"),
                           ("/clip-join-audio", "/clip-excise")):
            block = self._block(route, nxt).lower()
            for bad in ("save_plan", "_start_async", "export-to-mosaic",
                        "mosaic_run", "whisper", "publish-clip", "nostr",
                        "instagram"):
                self.assertNotIn(bad, block, "%s in %s" % (bad, route))
        for route, nxt in (("/clip-excise", "/clip-unexcise"),
                           ("/clip-unexcise", "/draft-accept")):
            block = self._block(route, nxt)
            for bad in ("export-to-mosaic", "get_faster_whisper_model",
                        ".transcribe(", "publish-clip", "nostr",
                        "instagram"):
                self.assertNotIn(bad, block, "%s in %s" % (bad, route))
            # The only compile started is the Draft recompile without
            # Whisper (Issue 198: reads never auto-transcribe).
            self.assertIn("_start_async_draft_compile", block, route)
            self.assertIn("skip_whisper=True", block, route)

    def test_transcript_access_is_read_only(self):
        seg = RUN_CURATOR_SRC.split("def _editing_transcript_words")[1]
        seg = seg.split("\ndef ")[0]
        self.assertIn('"r"', seg)
        self.assertIn("json.load", seg)
        for bad in ("transcribe(", "whisper", "save_plan", "export"):
            self.assertNotIn(bad, seg.lower(), bad)

    def test_join_audio_uses_fresh_slices_with_5ms_xfade(self):
        block = self._block("/clip-join-audio", "/clip-excise")
        self.assertIn("acrossfade=d=0.005", block)
        self.assertIn("_resolve_canonical_plan_and_audio", block)
        self.assertIn("Content-type', 'audio/mpeg", block)

    def test_excise_invalidates_and_recompiles_like_accept(self):
        block = self._block("/clip-excise", "/clip-unexcise")
        for key in ('"mosaic_run_id"', '"rendered_duration"',
                    '"_caption_words"', '"caption_chunks"'):
            self.assertIn(".pop(%s" % key, block, key)
        self.assertIn("_start_async_draft_compile", block)
        self.assertIn("skip_whisper=True", block)


class TestIssue294Modal(unittest.TestCase):
    def test_editing_button_and_modal_wired(self):
        for token in ("editingCardBtn_${index}", "clipEditingModalOverlay",
                      "openClipEditingModal", "clipEditingDeleteBtn",
                      "clipEditingModalLedger", "clipEditingJoinPlayBtn",
                      "/clip-excise", "/clip-unexcise", "/clip-words",
                      "/clip-joins", "/clip-join-audio"):
            self.assertIn(token, CURATOR_HTML, token)
        # Issue 296 pre-lock gate: active when unlocked, disabled grey
        # with a reason when locked.
        self.assertIn("const editingBtnHtml = !isLocked", CURATOR_HTML)
        self.assertIn("Locked — unlock clip to edit words", CURATOR_HTML)
        self.assertIn("if (clip.locked)", CURATOR_HTML)

    def test_modal_never_starts_runs_or_advances(self):
        # Scope to the added regions only (the page has pre-existing
        # Whisper/Mosaic surfaces elsewhere): the overlay div, the modal
        # functions, and the static wiring.
        html_start = CURATOR_HTML.index('id="clipEditingModalOverlay"')
        html_end = CURATOR_HTML.index("<!-- Issue 214", html_start)
        js_start = CURATOR_HTML.index(
            "Issue 294: Cutroom word-level Editing modal. Single contiguous")
        js_end = CURATOR_HTML.index(
            "// Setup Event Listeners for Clip Captions Modal", js_start)
        wire_start = CURATOR_HTML.index(
            "Issue 294: Editing modal static wiring")
        wire_end = CURATOR_HTML.index("if (edPlay)", wire_start) + 200
        block = (CURATOR_HTML[html_start:html_end]
                 + CURATOR_HTML[js_start:js_end]
                 + CURATOR_HTML[wire_start:wire_end]).lower()
        for bad in ("export-to-mosaic", "compile-clip", "design_artifacts",
                    "mosaic_run_id", "whisper", "transcribe"):
            self.assertNotIn(bad, block, bad)
        # Manual next clip: no auto-advance after a delete.
        self.assertIn("manual next clip", block)


if __name__ == "__main__":
    unittest.main()
