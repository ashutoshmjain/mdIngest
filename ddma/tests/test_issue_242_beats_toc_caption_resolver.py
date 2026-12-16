"""Regression tests for Issue 242 — Beats TOC & all caption consumers use caption resolver."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DDMA_DIR = Path(__file__).resolve().parent.parent
SCRATCH_DIR = DDMA_DIR / "scratch"
for _p in (str(DDMA_DIR), str(SCRATCH_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import spec_h2_composite_assembler as H2
import toc_keywords as K


class TestIssue242BeatsTocCaptionResolver(unittest.TestCase):
    def _sample_words(self):
        # Rich enough for extract_keyword_toc to select 3+ keywords across a 120s clip
        tokens = [
            "Sycophancy", "gradient", "emerges", "during", "reinforcement", "learning", "feedback.",
            "Reward", "hacking", "distorts", "human", "preference", "optimization", "objectives.",
            "Alignment", "tax", "increases", "when", "sycophancy", "gradient", "dominates", "training.",
            "Deceptive", "alignment", "exploits", "reward", "hacking", "under", "evaluation", "pressure.",
            "Instrumental", "convergence", "drives", "power", "seeking", "across", "latent", "policies.",
            "Robust", "oversight", "mitigates", "sycophancy", "gradient", "and", "deceptive", "alignment.",
        ]
        out = []
        t = 100.0
        for w in tokens:
            out.append({"word": w, "start": round(t, 2), "end": round(t + 1.8, 2)})
            t += 2.2
        return out

    def _write_hub(self, root: Path, ep: str = "252", with_transcription: bool = True):
        ep_dir = root / "episodes" / ep
        ep_dir.mkdir(parents=True, exist_ok=True)
        words = self._sample_words()
        body_words = [
            {"word": w["word"], "start": round(w["start"] - 100.0, 2), "end": round(w["end"] - 100.0, 2)}
            for w in words
        ]
        clip_chunks = [
            {"start": 0.0, "end": 110.0, "text": " ".join(w["word"] for w in body_words), "words": body_words}
        ]
        plan = [
            {
                "num": 4,
                "title": "Sycophancy Gradient",
                "audio_duration": 120.0,
                "_caption_words": body_words,
                "segments": [
                    {"type": "audio", "start": 100.0, "end": 210.0, "duration": 110.0,
                     "text": " ".join(w["word"] for w in body_words)},
                    {"type": "music", "music_file": "sting.mp3", "duration": 5.5},
                ],
            },
            {
                "num": 5,
                "title": "Power Seeking",
                "audio_duration": 120.0,
                "caption_chunks": clip_chunks,
                "segments": [
                    {"type": "audio", "start": 100.0, "end": 210.0, "duration": 110.0,
                     "text": " ".join(w["word"] for w in body_words)},
                ],
            },
            {
                "num": 6,
                "title": "Transcription Only Clip",
                "audio_duration": 120.0,
                "segments": [
                    {"type": "audio", "start": 100.0, "end": 210.0, "duration": 110.0,
                     "text": " ".join(w["word"] for w in body_words)},
                    {"type": "music", "music_file": "sting.mp3", "duration": 5.5},
                ],
            },
        ]
        (ep_dir / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
        if with_transcription:
            trans = {"segments": [{"start": 99.0, "end": 212.0, "words": words}]}
            (ep_dir / "transcription.json").write_text(json.dumps(trans), encoding="utf-8")
        return ep_dir, plan

    def test_resolve_clip_timed_words_prefers_chunks_then_caption_words_then_transcription(self):
        with tempfile.TemporaryDirectory() as td:
            _, plan = self._write_hub(Path(td), with_transcription=True)

            # Clip 5: has caption_chunks -> uses caption_chunks
            t5, s5 = H2.resolve_clip_timed_words(plan[1], ep="252", dd_hub_root=td)
            self.assertEqual(s5, "caption_chunks")
            self.assertGreater(len(t5), 20)

            # Clip 4: has _caption_words only (no caption_chunks) -> uses plan
            t4, s4 = H2.resolve_clip_timed_words(plan[0], ep="252", dd_hub_root=td)
            self.assertEqual(s4, "plan")
            self.assertGreater(len(t4), 20)

            # Clip 6: neither caption_chunks nor _caption_words -> maps from hub transcription.json
            t6, s6 = H2.resolve_clip_timed_words(plan[2], ep="252", dd_hub_root=td)
            self.assertTrue(s6.startswith("transcription.json:"))
            self.assertGreater(len(t6), 20)

            # TOC keyword extraction succeeds for all three
            for timed in (t4, t5, t6):
                kw = K.extract_keyword_toc(timed, 120.0, title="Sycophancy Gradient")
                self.assertGreaterEqual(len(kw["items"]), 3)

    def test_suggest_toc_keywords_works_without_caption_chunks_and_fails_visibly_when_truly_missing(self):
        import run_curator as rc
        with tempfile.TemporaryDirectory() as td:
            _, plan = self._write_hub(Path(td), with_transcription=True)
            with mock.patch.object(rc, "load_plan", return_value=plan), \
                 mock.patch.object(rc, "resolve_dd_hub_root", return_value=td):
                # P4 (_caption_words only)
                sug4, err4 = rc.suggest_toc_keywords("episode_252", 4)
                self.assertIsNone(err4)
                self.assertGreaterEqual(len(sug4["items"]), 3)

                # P5 (caption_chunks)
                sug5, err5 = rc.suggest_toc_keywords("episode_252", 5)
                self.assertIsNone(err5)
                self.assertGreaterEqual(len(sug5["items"]), 3)

                # P6 (transcription.json only)
                sug6, err6 = rc.suggest_toc_keywords("episode_252", 6)
                self.assertIsNone(err6)
                self.assertGreaterEqual(len(sug6["items"]), 3)

        # Truly missing: no caption_chunks, no _caption_words, no transcription.json
        with tempfile.TemporaryDirectory() as td2:
            _, plan2 = self._write_hub(Path(td2), ep="99999", with_transcription=False)
            with mock.patch.object(rc, "load_plan", return_value=plan2), \
                 mock.patch.object(rc, "resolve_dd_hub_root", return_value=td2), \
                 mock.patch.object(rc, "DDMA_DIR", Path(td2)):
                sug_miss, err_miss = rc.suggest_toc_keywords("episode_99999", 6)
                self.assertIsNone(sug_miss)
                self.assertIsNotNone(err_miss)


if __name__ == "__main__":
    unittest.main()
