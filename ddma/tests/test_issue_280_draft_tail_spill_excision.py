"""Unit tests for Issue 280 (Draft tail spill + excision mapping).

P3-like fixture: last audio segment stored [705.42, 812.0] with the tail
announcement ("Clip", "4", ...) starting at ep 809.10 — inside the stored
bounds (the spill). Caption chunks end at "realities." (clip 161.96).

Pins:
  1. A tail-region selection maps to an end-trim excision (word-snapped,
     never mid-word, never below the anchor) instead of erroring "maps to
     no speech audio".
  2. Speech selections behave exactly as before (no tail involvement).
  3. Sting/music/outro selections are refused with the region named.
  4. Mixed selections excise speech + trim tail, naming both.
  5. The spill trace names stored end vs next word vs sting/outro layout.
"""
import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, 'ddma'))

import draft_waveform as DW  # noqa: E402


INTRO = 1.7


def _out_segs():
    return [
        {"type": "audio", "seg_index": 1, "label": "Audio 1",
         "start": 600.0, "end": 660.0,
         "stored_start": 600.0, "stored_end": 660.0,
         "mux_start": 0.0, "mux_end": 60.0},
        {"type": "music", "label": "Music",
         "stored_start": 660.0, "stored_end": 663.0,
         "mux_start": 60.0, "mux_end": 63.0},
        {"type": "audio", "seg_index": 3, "label": "Audio 2",
         "start": 705.42, "end": 812.0,
         "stored_start": 705.42, "stored_end": 812.0,
         "mux_start": 150.0, "mux_end": 160.26},
        {"type": "music", "label": "Conclusions",
         "stored_start": 812.0, "stored_end": 815.0,
         "mux_start": 160.26, "mux_end": 163.26},
    ]


def _tail_map(seg_end=812.0):
    # 279 tail extension: anchor "realities." ep 808.52 -> clip 161.96.
    def _w(word, es, ee):
        return {"word": word, "ep_start": es, "ep_end": ee,
                "start": round(161.96 + (es - 808.52), 3),
                "end": round(161.96 + (ee - 808.52), 3),
                "origin": "tail"}
    words = [_w("Clip", 809.10, 809.40), _w("4", 809.50, 809.70),
             _w("announces", 809.80, 810.30)]
    words[0]["origin"] = "guard"
    return {"anchor_clip": 161.96, "anchor_ep": 808.52,
            "tail_end_clip": words[-1]["end"],
            "seg_index": 3, "seg_src_end": seg_end, "words": words}


class Issue280TailExcisionTests(unittest.TestCase):
    def test_evidence_selection_maps_to_trim(self):
        # The exact evidence range [163.00, 165.09].
        res = DW.apply_clip_excision(163.00, 165.09, _out_segs(), INTRO,
                                     tail_map=_tail_map())
        self.assertFalse(res["refused"], res["warning"])
        trims = [m for m in res["mapped"] if m.get("kind") == "tail-trim"]
        self.assertEqual(len(trims), 1)
        t = trims[0]
        # Selection starts mid-"4" (ep 809.56): snap DOWN to "Clip" end.
        self.assertEqual(t["seg_index"], 3)
        self.assertEqual(t["start_s"], 809.40)
        self.assertEqual(t["end_s"], 812.0)
        self.assertAlmostEqual(t["duration_s"], 2.60, places=2)
        self.assertIn("4", t["note"])
        # The part past tail coverage is named as dropped sting/outro.
        self.assertIn("sting", res["warning"])

    def test_trim_never_cuts_anchor_word(self):
        # Selection starting before the anchor trims at the anchor itself.
        res = DW.apply_clip_excision(160.0, 163.5, _out_segs(), INTRO,
                                     tail_map=_tail_map())
        self.assertFalse(res["refused"], res["warning"])
        trims = [m for m in res["mapped"] if m.get("kind") == "tail-trim"]
        self.assertEqual(len(trims), 1)
        # Selection tail starts at the anchor: trim floor is the anchor.
        self.assertEqual(trims[0]["start_s"], 808.52)
        # Speech part is also excised.
        exc = [m for m in res["mapped"] if m.get("kind") != "tail-trim"]
        self.assertTrue(exc)
        self.assertIn("tail trim", res["warning"])

    def test_speech_selection_unchanged(self):
        res = DW.apply_clip_excision(152.0, 155.0, _out_segs(), INTRO,
                                     tail_map=_tail_map())
        self.assertFalse(res["refused"], res["warning"])
        self.assertEqual(len(res["mapped"]), 1)
        self.assertNotIn("kind", res["mapped"][0])
        self.assertIsNone(res["warning"])

    def test_speech_selection_no_tail_map_unchanged(self):
        res = DW.apply_clip_excision(152.0, 155.0, _out_segs(), INTRO)
        self.assertFalse(res["refused"], res["warning"])
        self.assertEqual(len(res["mapped"]), 1)

    def test_intro_selection_refused_at_accept_only(self):
        # Intro-region selections (before first speech) keep the pre-280
        # contract: the client allows local removal (transition scrub,
        # smoke check 12), the server refuses at Accept — nothing persisted.
        res = DW.apply_clip_excision(1.00, 1.45, _out_segs(), INTRO,
                                     tail_map=_tail_map())
        self.assertTrue(res["refused"])
        self.assertEqual(res["mapped"], [])

    def test_music_selection_refused_with_region(self):
        res = DW.apply_clip_excision(62.0, 63.0, _out_segs(), INTRO,
                                     tail_map=_tail_map())
        self.assertTrue(res["refused"])
        self.assertIn("maps to no speech audio", res["warning"])
        self.assertIn("sting/music", res["warning"])
        self.assertEqual(res["mapped"], [])

    def test_outro_selection_refused_with_region(self):
        res = DW.apply_clip_excision(166.0, 167.0, _out_segs(), INTRO,
                                     tail_map=_tail_map())
        self.assertTrue(res["refused"])
        self.assertIn("outro", res["warning"])

    def test_tail_past_stored_end_refused(self):
        # Nothing to trim when the tail maps at/past the stored end.
        res = DW.apply_clip_excision(163.00, 163.50, _out_segs(), INTRO,
                                     tail_map=_tail_map(seg_end=809.0))
        self.assertTrue(res["refused"])
        self.assertIn("nothing to trim", res["warning"])

    def test_split_pure_function(self):
        sp = DW.split_selection_speech_tail(152.0, 155.0, _out_segs(), INTRO,
                                            _tail_map())
        self.assertEqual(len(sp["speech"]), 1)
        self.assertIsNone(sp["tail"])
        self.assertIsNone(sp["refused"])
        sp = DW.split_selection_speech_tail(163.00, 164.00, _out_segs(), INTRO,
                                            _tail_map())
        self.assertEqual(sp["speech"], [])
        self.assertIsNotNone(sp["tail"])
        self.assertIsNone(sp["refused"])
        sp = DW.split_selection_speech_tail(62.0, 63.0, _out_segs(), INTRO,
                                            _tail_map())
        self.assertIsNotNone(sp["refused"])

    def test_build_tail_map_from_chunks(self):
        chunks = [{"word": "the", "start": 10.0, "end": 10.2},
                  {"word": "realities.", "start": 11.5, "end": 161.96}]
        transcript = [{"word": "the", "start": 100.0, "end": 100.2},
                      {"word": "realities.", "start": 808.0, "end": 808.52},
                      {"word": "Clip", "start": 809.10, "end": 809.40}]
        tm = DW.build_tail_map(chunks, transcript,
                               {"start": 705.42, "end": 812.0, "seg_index": 3},
                               guard_word="Clip")
        self.assertIsNotNone(tm)
        self.assertEqual(tm["anchor_clip"], 161.96)
        self.assertEqual(tm["anchor_ep"], 808.52)
        self.assertEqual(tm["seg_index"], 3)
        self.assertEqual(len(tm["words"]), 1)
        self.assertEqual(tm["words"][0]["origin"], "guard")
        self.assertIsNone(DW.build_tail_map(chunks, [], {"start": 1.0, "end": 2.0}))
        self.assertIsNone(DW.build_tail_map([], transcript, {"start": 1.0, "end": 2.0}))

    def test_spill_trace_names_overshoot(self):
        tail, trace = DW.build_tail_context_words(
            [{"word": "realities.", "start": 11.5, "end": 161.96}],
            [{"word": "realities.", "start": 808.0, "end": 808.52},
             {"word": "Clip", "start": 809.10, "end": 809.40}],
            705.42, 812.0, guard_word="Clip")
        segs = ([dict(s, stored_end=812.0 if s.get("seg_index") == 3 else s.get("stored_end"))
                 for s in _out_segs()])
        st = DW.build_spill_trace(segs, [{"id": "3_to_outro"}], tail, trace)
        self.assertTrue(st["available"], st.get("reason"))
        self.assertIn("overshoots", st["verdict"])
        self.assertIn("Clip", st["verdict"])
        self.assertIn("outro card present", st["verdict"])
        self.assertEqual(st["stored_end"], 812.0)
        # No audio segments -> unavailable, never a raise.
        st2 = DW.build_spill_trace([], [], [], {"reason": "x"})
        self.assertFalse(st2["available"])


if __name__ == '__main__':
    unittest.main()
