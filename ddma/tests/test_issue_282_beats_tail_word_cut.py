"""Unit tests for Issue 282 (Beats cut the last word; caption+0.35s sliced
the sibilant "realities." -> "realt" on 253-3).

Pins:
  1. The acoustic tail probe extends the longform end past a sibilant
     decay the caption timing misses — but never past the sting start.
  2. Without a run file the caption fallback (last word end + 0.35s) is
     kept exactly (no behavior change, no failure).
  3. The extension only ever moves the end LATER, never earlier, and the
     detail names the acoustic tail (Req 1 traceability).

All run audio here is synthetic (ffmpeg-free wav written with the wave
module): a 440Hz "speech" tone with an exponential decay tail (the
sibilant) followed by a 880Hz "sting" tone. No hub, no fixtures.
"""
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
import wave

from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))

import spec_h2_composite_assembler as ASM  # noqa: E402


def _synth_run(path, speech_end=5.0, decay_end=5.8, sting_start=6.0,
               total=10.0, sr=16000):
    """Speech tone to speech_end, exponential decay to decay_end (the
    sibilant the caption misses), near-silence gap, sting tone onward."""
    n = int(total * sr)
    frames = bytearray()
    for i in range(n):
        t = i / float(sr)
        if t < speech_end:
            v = 0.30 * math.sin(2 * math.pi * 440.0 * t)
        elif t < decay_end:
            k = (t - speech_end) / max(1e-6, decay_end - speech_end)
            v = 0.30 * math.exp(-4.0 * k) * math.sin(2 * math.pi * 440.0 * t)
        elif t < sting_start:
            v = 0.001 * math.sin(2 * math.pi * 440.0 * t)
        else:
            v = 0.30 * math.sin(2 * math.pi * 880.0 * t)
        frames += struct.pack('<h', int(max(-1.0, min(1.0, v)) * 32767))
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(frames))


def _clip(caption_end=5.0, run_dur=10.0, sting_dur=4.0):
    return {
        "num": 3,
        "segments": [
            {"seg_index": 1, "type": "audio", "start": 0.0,
             "end": run_dur - sting_dur, "duration": run_dur - sting_dur},
            {"seg_index": 2, "type": "music", "label": "sting",
             "music_file": "sting.mp3", "duration": sting_dur},
        ],
        "_caption_words": [{"word": "realities.", "start": caption_end - 0.6,
                            "end": caption_end}],
    }


class Issue282AcousticTailTests(unittest.TestCase):
    def setUp(self):
        if shutil.which("ffmpeg") is None:
            self.skipTest("ffmpeg unavailable")
        self.tmp = tempfile.mkdtemp(prefix="h282_")
        self.run = os.path.join(self.tmp, "run.wav")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_acoustic_tail_extends_past_sibilant(self):
        # Caption ends at 5.0, acoustic decay runs to 5.8, sting at 6.0.
        # Caption fallback would cut at 5.35 — mid-sibilant.
        _synth_run(self.run)
        info = ASM.detect_trailing_sting_trim(_clip(), run_duration=10.0,
                                              run_path=self.run)
        self.assertEqual(info["status"], "strip")
        self.assertGreater(info["longform_end"], 5.35)
        self.assertLessEqual(info["longform_end"], 6.0)
        self.assertIn("acoustic tail", info["detail"])

    def test_caption_fallback_without_run(self):
        _synth_run(self.run)
        info = ASM.detect_trailing_sting_trim(_clip(), run_duration=10.0,
                                              run_path=None)
        self.assertEqual(info["status"], "strip")
        self.assertEqual(info["longform_end"], 5.35)
        self.assertIn("caption fallback", info["detail"])

    def test_extension_only_moves_later(self):
        # Decay ends at 5.2 (inside the 0.35 tail): end lands just past
        # 5.35 (valley guard), never earlier.
        _synth_run(self.run, decay_end=5.2)
        info = ASM.detect_trailing_sting_trim(_clip(), run_duration=10.0,
                                              run_path=self.run)
        self.assertGreaterEqual(info["longform_end"], 5.35)
        self.assertLess(info["longform_end"], 5.6)

    def test_speech_into_sting_caps_at_sting_start(self):
        # Speech (loud tone) runs past the sting start: end == sting start.
        _synth_run(self.run, speech_end=6.5, decay_end=6.9)
        info = ASM.detect_trailing_sting_trim(_clip(), run_duration=10.0,
                                              run_path=self.run)
        self.assertEqual(info["status"], "strip")
        self.assertEqual(info["longform_end"], 6.0)

    def test_missing_run_file_falls_back(self):
        info = ASM.detect_trailing_sting_trim(
            _clip(), run_duration=10.0,
            run_path=os.path.join(self.tmp, "nope.wav"))
        self.assertEqual(info["status"], "strip")
        self.assertEqual(info["longform_end"], 5.35)


if __name__ == '__main__':
    unittest.main()
