"""Unit tests for Issue 279 (Draft selection preview words + tail bleed).

P3-like fixture: the clip's captioned words end at "realities." while the
compiled tail audio contains the next clip's announcement ("Clip 4 ...").

Pins:
  1. The preview word source extends past the last captioned word with the
     episode-transcript guard/next-segment words, mapped to clip
     coordinates with times + the full mapping trace — a tail selection
     over voiced audio never reports "no words" again.
  2. The end-cut walk is hard-bounded by the transcript next word when no
     Whisper guard exists (tail bleed), and the bound is reported.
  3. Missing transcript / missing anchor keeps the pre-279 behavior
     (unavailable trace, never a substitution, never a raise).
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
import wave

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, 'ddma'))

import draft_waveform as DW  # noqa: E402
import whisper_precision as WP  # noqa: E402


def _sine_wav(path, parts, rate=16000):
    """parts: [(seconds, amplitude)] sine 440Hz or silence (amp 0)."""
    import numpy as np
    sig = np.concatenate([
        (np.sin(2 * np.pi * 440.0 * np.arange(int(d * rate)) / rate) * a).astype(np.float32)
        if a > 0 else np.zeros(int(d * rate), dtype=np.float32)
        for d, a in parts
    ])
    pcm = (sig * 32767).astype(np.int16)
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return path


def _p3_transcript():
    # Episode-time words around the clip-3 tail ("realities." ends the clip;
    # "Clip 4 ..." is the next clip's announcement bleeding into the tail).
    words = [
        ("the", 98.0, 98.2), ("underlying", 98.2, 98.7), ("realities.", 99.8, 100.4),
        ("Clip", 101.1, 101.4), ("4", 101.5, 101.7), ("announces", 101.8, 102.3),
        ("itself", 102.4, 102.8),
    ]
    return [{"word": w, "start": s, "end": e} for w, s, e in words]


def _p3_chunk_words(clip_end=12.4):
    # Clip-video coords: captioned words end at "realities." == clip_end.
    words = [
        ("the", 10.0, 10.2), ("underlying", 10.2, 10.7), ("realities.", 11.8, clip_end),
    ]
    return [{"word": w, "start": s, "end": e} for w, s, e in words]


class Issue279TailSelectionTests(unittest.TestCase):
    def test_select_following_words_finds_clip4(self):
        following, anchor = DW.select_following_words(
            _p3_transcript(), 98.0, 103.0, "realities.")
        self.assertIsNotNone(anchor)
        self.assertEqual(anchor["word"], "realities.")
        self.assertEqual([w["word"] for w in following],
                         ["Clip", "4", "announces", "itself"])

    def test_tail_maps_to_clip_coords_after_anchor(self):
        tail, trace = DW.build_tail_context_words(
            _p3_chunk_words(clip_end=12.4), _p3_transcript(),
            98.0, 103.0, guard_word="Clip")
        self.assertTrue(trace["available"], trace)
        self.assertEqual(trace["anchor_word"], "realities.")
        self.assertEqual(trace["anchor_clip_end"], 12.4)
        self.assertEqual(trace["seg_ep_span"], [98.0, 103.0])
        # First tail word is the guard, the rest are next-segment words.
        self.assertEqual([w["origin"] for w in tail],
                         ["guard", "tail", "tail", "tail"])
        # Mapped clip times continue past the anchor (anchor ep end 100.4).
        self.assertAlmostEqual(tail[0]["start"], 12.4 + (101.1 - 100.4), places=2)
        self.assertGreater(tail[0]["start"], 12.4)
        for w in tail:
            self.assertIn("ep_start", w)
            self.assertIn("ep_end", w)
            self.assertLess(w["start"], w["end"])
        # Times strictly increase (no overlap with the captioned anchor).
        starts = [w["start"] for w in tail]
        self.assertEqual(starts, sorted(starts))

    def test_tail_selection_overlaps_clip4_not_empty(self):
        # The 0.72s tail selection from the evidence overlaps "Clip"/"4".
        tail, trace = DW.build_tail_context_words(
            _p3_chunk_words(clip_end=12.4), _p3_transcript(),
            98.0, 103.0, guard_word="Clip")
        self.assertTrue(trace["available"], trace)
        sel_start = tail[0]["start"] - 0.05
        sel_end = sel_start + 0.72
        hits = [w for w in tail
                if float(w["start"]) < sel_end and float(w["end"]) > sel_start]
        self.assertTrue(hits, "tail selection must hit voiced words, never 'no words'")
        self.assertIn("Clip", [w["word"] for w in hits])

    def test_no_transcript_keeps_pre279_silence(self):
        tail, trace = DW.build_tail_context_words(
            _p3_chunk_words(), [], 98.0, 103.0, guard_word="Clip")
        self.assertEqual(tail, [])
        self.assertFalse(trace["available"])
        self.assertIn("no transcript", trace["reason"])

    def test_anchor_missing_keeps_pre279_silence(self):
        chunks = [{"word": "unrelated", "start": 10.0, "end": 10.5}]
        tail, trace = DW.build_tail_context_words(
            chunks, _p3_transcript(), 98.0, 103.0)
        self.assertEqual(tail, [])
        self.assertFalse(trace["available"])
        self.assertIn("anchor word", trace["reason"])

    def test_loader_missing_transcript_reports(self):
        words, src = DW.load_episode_transcript_words(
            "999", ddma_dir=os.path.join(REPO_ROOT, "ddma"), dd_hub_root=None)
        self.assertEqual(words, [])
        self.assertTrue(src)


class Issue279GuardClampTests(unittest.TestCase):
    def test_select_next_transcript_word_picker(self):
        words = _p3_transcript()
        w, s = WP.select_next_transcript_word(words, 100.4)
        self.assertEqual((w, s), ("Clip", 101.1))
        # Strictly-after semantics: exactly at a word start does not select it.
        w2, _ = WP.select_next_transcript_word(words, 101.1)
        self.assertEqual(w2, "4")
        self.assertEqual(WP.select_next_transcript_word(words, 999.0), (None, None))
        self.assertEqual(WP.select_next_transcript_word([], 1.0), (None, None))
        self.assertEqual(WP.select_next_transcript_word(None, 1.0), (None, None))

    def test_polish_clamped_before_next_word(self):
        tmp = tempfile.mkdtemp(prefix='i279_')
        self.addCleanup(shutil.rmtree, tmp, True)
        # Continuous voiced energy past f_end (simulated bleed): without a
        # guard the walk extends toward +0.30; the transcript next word at
        # 0.70 must hard-bound it (minus the 20ms margin).
        p = _sine_wav(os.path.join(tmp, 'bleed.wav'), [(1.2, 0.2)])
        free_end, _, _ = WP.polish_end_for_phoneme_tail(p, 0.5, None)
        cut_end, _, note = WP.polish_end_for_phoneme_tail(
            p, 0.5, None, next_word_start=0.70, next_word_text="Clip")
        self.assertLessEqual(cut_end, 0.68 + 1e-9)
        self.assertGreater(free_end, cut_end)
        self.assertIn("transcript-guard", note)
        self.assertIn("Clip", note)

    def test_polish_whisper_guard_still_wins_when_tighter(self):
        tmp = tempfile.mkdtemp(prefix='i279_')
        self.addCleanup(shutil.rmtree, tmp, True)
        p = _sine_wav(os.path.join(tmp, 'gap.wav'), [(0.6, 0.2), (0.6, 0.0)])
        cut_end, _, note = WP.polish_end_for_phoneme_tail(
            p, 0.5, 0.60, next_word_start=5.0, next_word_text="later")
        self.assertLessEqual(cut_end, 0.60 - 0.02 + 1e-9)
        self.assertNotIn("transcript-guard", note)

    def test_accept_and_cut_thread_following_words(self):
        for path, sym in ((os.path.join(REPO_ROOT, 'ddma', 'ddma.py'), 'following_words'),
                          (os.path.join(REPO_ROOT, 'ddma', 'scratch', 'run_curator.py'), 'following_words')):
            with open(path, encoding='utf-8') as f:
                src = f.read()
            self.assertIn(sym, src, path)

    def test_tail_trace_in_waveform_payload(self):
        with open(os.path.join(REPO_ROOT, 'ddma', 'scratch', 'run_curator.py'),
                  encoding='utf-8') as f:
            src = f.read()
        for sym in ('tail_context', 'build_tail_context_words', 'load_episode_transcript_words'):
            self.assertIn(sym, src)


if __name__ == '__main__':
    unittest.main()
