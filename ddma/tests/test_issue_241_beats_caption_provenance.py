"""Regression tests for Issue 241 — Beats P4-P6 design caption provenance & recovery."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))

import spec_h2_composite_assembler as H2
import spec_h_composite_longform as H


class TestIssue241BeatsCaptionProvenance(unittest.TestCase):
    def _write_fixture_hub(self, root: Path, ep: str = "252", with_transcription: bool = True):
        ep_dir = root / "episodes" / ep
        ep_dir.mkdir(parents=True, exist_ok=True)
        plan = [
            {
                "num": 4,
                "title": "sycophancy gradient",
                "mosaic_run_id": "run-p4-test",
                "segments": [
                    {"type": "audio", "start": 100.0, "end": 104.0, "duration": 4.0, "text": "When models learn."},
                    {"type": "music", "music_file": "sting.mp3", "duration": 5.5},
                ],
            },
            {
                "num": 5,
                "title": "Mathematics Of Power-Seeking",
                "mosaic_run_id": "run-p5-test",
                "_caption_words": [
                    {"word": "Power", "start": 0.0, "end": 0.5},
                    {"word": "seeking.", "start": 0.5, "end": 1.1},
                ],
                "segments": [
                    {"type": "audio", "start": 200.0, "end": 202.0, "duration": 2.0, "text": "Power seeking."},
                    {"type": "music", "music_file": "sting.mp3", "duration": 5.5},
                ],
            },
        ]
        (ep_dir / "plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
        if with_transcription:
            trans = {
                "segments": [
                    {
                        "start": 99.5,
                        "end": 104.5,
                        "words": [
                            {"word": "When", "start": 100.1, "end": 100.5},
                            {"word": "models", "start": 100.5, "end": 101.2},
                            {"word": "learn.", "start": 101.2, "end": 102.0},
                        ],
                    }
                ]
            }
            (ep_dir / "transcription.json").write_text(json.dumps(trans), encoding="utf-8")
        return ep_dir, plan

    def test_plan_words_used_directly_when_present(self):
        with tempfile.TemporaryDirectory() as td:
            _, plan = self._write_fixture_hub(Path(td))
            words, src = H2.resolve_clip_caption_words(plan[1], ep="252", dd_hub_root=td)
            self.assertEqual(src, "plan")
            self.assertEqual([w["word"] for w in words], ["Power", "seeking."])

    def test_missing_plan_words_recovers_from_hub_transcription_without_mutating_segments(self):
        with tempfile.TemporaryDirectory() as td:
            ep_dir, plan = self._write_fixture_hub(Path(td))
            clip4 = plan[0]
            orig_segs = json.dumps(clip4["segments"], sort_keys=True)

            words, src = H2.resolve_clip_caption_words(clip4, ep="252", dd_hub_root=td)
            self.assertTrue(src.startswith("transcription.json:"))
            self.assertEqual([w["word"] for w in words], ["When", "models", "learn."])
            self.assertEqual(json.dumps(clip4["segments"], sort_keys=True), orig_segs)
            self.assertNotIn("_caption_words", clip4)  # read-only resolve does not mutate input

            # Validation passes with recovered words
            body_tuples = H2.extract_clip_body_words(clip4, ep="252", dd_hub_root=td)
            cap = H.validate_clip_captions(4, body_tuples, False)
            self.assertTrue(cap["ok"])

            # Trailing sting strip works with recovered words
            sting = H2.detect_trailing_sting_trim(dict(clip4, _caption_words=words), run_duration=9.5)
            self.assertEqual(sting["status"], "strip")

            # Explicit persist writes ONLY _caption_words and _caption_words_sig, leaving segments & run_id intact
            ok = H2.persist_recovered_caption_words(
                "252", 4, words, clip4["segments"], clip4.get("excisions"), dd_hub_root=td
            )
            self.assertTrue(ok)
            reloaded = json.loads((ep_dir / "plan.json").read_text(encoding="utf-8"))
            c4_after = next(c for c in reloaded if c["num"] == 4)
            self.assertEqual(c4_after["mosaic_run_id"], "run-p4-test")
            self.assertEqual(json.dumps(c4_after["segments"], sort_keys=True), orig_segs)
            self.assertEqual([w["word"] for w in c4_after["_caption_words"]], ["When", "models", "learn."])
            self.assertTrue(bool(c4_after.get("_caption_words_sig")))

    def test_truly_missing_captions_and_transcription_reports_missing(self):
        with tempfile.TemporaryDirectory() as td:
            _, plan = self._write_fixture_hub(Path(td), with_transcription=False)
            words, src = H2.resolve_clip_caption_words(plan[0], ep="252", dd_hub_root=td)
            self.assertEqual(words, [])
            self.assertEqual(src, "missing")
            cap = H.validate_clip_captions(4, words, False)
            self.assertFalse(cap["ok"])
            self.assertIn("no caption data", cap["exception"])


if __name__ == "__main__":
    unittest.main()
