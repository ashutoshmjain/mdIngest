"""Regression tests for Issue 250 — Podcast cut boundary word clipping rules."""
import math
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

INGEST_DIR = Path(__file__).resolve().parent.parent
if str(INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(INGEST_DIR))

import podcast_boundaries as PB


def _write_stereo_wav(path: Path, mono: np.ndarray, sr: int = 16000):
    pcm = np.clip(mono * 32767.0, -32768, 32767).astype(np.int16)
    stereo = np.column_stack([pcm, pcm]).ravel()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())


class TestIssue250PodcastBoundaries(unittest.TestCase):
    def test_zero_gap_whisper_cut_preserves_retained_word_tail_and_silence_pad_and_zero_cross(self):
        sr = 16000
        dur = 2.0
        n = int(sr * dur)
        mono = np.zeros(n, dtype=np.float32)
        t = np.arange(n) / float(sr)

        # Retained word "architecture," actually sounds from 0.20s to 0.72s (Whisper ends early at 0.60s!)
        m1 = (t >= 0.20) & (t <= 0.72)
        mono[m1] = 0.25 * np.sin(2 * math.pi * 220 * t[m1])

        # True silence valley: 0.72s .. 0.92s (200ms)
        # Removed word "which" sounds from 0.92s to 1.25s (Whisper claims 0.60s..1.25s -> 0 gap!)
        m2 = (t >= 0.92) & (t <= 1.25)
        mono[m2] = 0.25 * np.sin(2 * math.pi * 330 * t[m2])

        # Silence valley: 1.25s .. 1.48s
        # Retained word "Exactly." sounds from 1.48s to 1.85s
        m3 = (t >= 1.48) & (t <= 1.85)
        mono[m3] = 0.25 * np.sin(2 * math.pi * 280 * t[m3])

        words = [
            {"word": "architecture,", "start": 0.20, "end": 0.60},
            {"word": "which", "start": 0.60, "end": 1.25},
            {"word": "Exactly.", "start": 1.48, "end": 1.85},
        ]
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "test.wav"
            _write_stereo_wav(wav, mono, sr=sr)

            ref_cuts, _, audit = PB.refine_podcast_boundaries(wav, words, [[0.60, 1.25]], [], total_dur=dur)
            self.assertEqual(len(ref_cuts), 1)
            new_cs, new_ce = ref_cuts[0]

            # Cut start MUST move past 0.72s to preserve the full tail of "architecture," + silence pad
            self.assertGreaterEqual(new_cs, 0.72, f"Cut start {new_cs} clipped retained word tail (0.72s)")
            self.assertLess(new_cs, 0.92, f"Cut start {new_cs} bled into removed word 'which' (0.92s)")

            # Cut end MUST land inside silence valley before "Exactly." (1.48s) with silence pad
            self.assertGreater(new_ce, 1.25)
            self.assertLessEqual(new_ce, 1.46, f"Cut end {new_ce} clipped retained word 'Exactly.' (1.48s)")

            # Neither boundary should be ambiguous
            for a in audit:
                self.assertFalse(a["ambiguous"], f"Unexpected ambiguity: {a}")

            # Verify zero-crossing / near-zero amplitude at splice
            for splice_t in (new_cs, new_ce):
                k = int(round(splice_t * sr))
                self.assertLess(abs(float(mono[k])), 0.01)

    def test_ambiguous_boundary_without_silence_valley_is_flagged_visibly(self):
        sr = 16000
        t = np.arange(sr) / float(sr)
        # Continuous loud speech with NO silence valley
        mono = 0.3 * np.sin(2 * math.pi * 300 * t).astype(np.float32)
        res = PB.find_silence_valley_and_zero_cross(mono, sr, 0.2, 0.6, prefer="mid")
        self.assertTrue(res["ambiguous"])
        self.assertIn("no clean silence valley", res["reason"])

    def test_server_render_pipeline_has_no_speech_fade_and_keeps_music_fade_only(self):
        srv = (INGEST_DIR / "server.py").read_text(encoding="utf-8")
        idx = srv.index("def render_podcast_pipeline(")
        end = srv.index("def find_best_sentence_boundary(", idx)
        body = srv[idx:end]
        # Rule 5: no afade=t=in on speech slices (only afade=t=out on music stings)
        self.assertNotIn("afade=t=in", body)
        self.assertIn("slice_and_concat_wav_hard", body)
        # Rule 6: music stings retain fade-out
        self.assertIn("afade=t=out", body)


if __name__ == "__main__":
    unittest.main()
