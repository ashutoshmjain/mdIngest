"""Tests for Issue 226: Low-energy final phoneme tail RMS polish inside guard gap."""
import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

DDMA_DIR = Path(__file__).resolve().parent.parent
RUN_CURATOR = DDMA_DIR / "scratch" / "run_curator.py"
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))

import whisper_precision as wp  # noqa: E402


def _write_synthetic_tail_wav(path: Path, sr: int = 16000, guard_start: float = 1.45):
    """Synthesize a speech word with a 25ms plosive stop-closure dip + low-energy
    trailing phoneme ('-ty' at -36 dB) followed by silence and a loud guard word."""
    dur = 2.0
    n = int(dur * sr)
    t = np.arange(n, dtype=np.float32) / float(sr)
    rng = np.random.default_rng(42)
    # Room floor at ~ -65 dB
    sig = rng.normal(0.0, 10 ** (-65.0 / 20.0), size=n).astype(np.float32)

    def add_tone(t0, t1, db, freq=300.0):
        i0, i1 = int(t0 * sr), min(n, int(t1 * sr))
        amp = (10 ** (db / 20.0)) * math.sqrt(2.0)
        sig[i0:i1] += (amp * np.sin(2.0 * math.pi * freq * t[i0:i1])).astype(np.float32)

    # Main word "reali-" [0.50..0.95s] at -22 dB
    add_tone(0.50, 0.95, -22.0, 260.0)
    # 25ms /t/ stop closure [0.95..0.975s] at room floor
    # Low-energy trailing "-ty" [0.975..1.055s] at -36 dB
    add_tone(0.975, 1.055, -36.0, 1400.0)
    # Guard word "Now" at [guard_start .. guard_start + 0.30] at -18 dB
    add_tone(guard_start, min(dur, guard_start + 0.30), -18.0, 320.0)

    pcm16 = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return sig, sr


class TestIssue226WordTailRmsPolish(unittest.TestCase):
    def test_low_energy_final_phoneme_preserved_and_guard_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "reality_tail.wav"
            sig, sr = _write_synthetic_tail_wav(wav_p, guard_start=1.45)

            # Whisper estimated end lands on the /t/ stop closure at 0.960s, before "-ty" [0.975..1.055s]
            cut_end, moved, note = wp.polish_end_for_phoneme_tail(
                str(wav_p), whisper_end=0.960, guard_after_start=1.450
            )
            self.assertTrue(moved, f"Expected tail polish to extend past 0.960s, got note={note}")
            self.assertGreaterEqual(cut_end, 1.060, f"Final phoneme '-ty' [0.975..1.055s] must be fully included: cut_end={cut_end}")
            self.assertLess(cut_end, 1.430, f"Guard word at 1.450s must NEVER leak: cut_end={cut_end}")
            self.assertIn("tail-rms polish", note)

            # Waveform/RMS assertion: verify the sliced segment actually contains the audible -ty tail
            tail_slice = sig[int(0.975 * sr):int(min(cut_end, 1.055) * sr)]
            tail_rms_db = 20.0 * math.log10(max(float(np.sqrt(np.mean(tail_slice * tail_slice))), 1e-9))
            self.assertGreater(tail_rms_db, -40.0, f"Tail RMS must be audible (> -40 dB), got {tail_rms_db:.1f} dB")

    def test_tight_guard_boundary_never_leaks(self):
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "tight_guard.wav"
            _write_synthetic_tail_wav(wav_p, guard_start=1.02)

            cut_end, _moved, _note = wp.polish_end_for_phoneme_tail(
                str(wav_p), whisper_end=0.960, guard_after_start=1.020
            )
            self.assertLessEqual(cut_end, 1.000, f"Must respect 20ms guard margin before 1.020s: cut_end={cut_end}")

    def test_draft_compile_never_passes_skip_precision_to_ddma_cut(self):
        rc_src = RUN_CURATOR.read_text(encoding="utf-8")
        idx = rc_src.find("def _start_async_draft_compile(")
        self.assertNotEqual(idx, -1)
        block = rc_src[idx:idx + 3500]
        self.assertNotIn('cut_cmd.append("--skip-precision")', block, "Draft must never bypass cached whisper_precision bounds in ddma.py cut")


if __name__ == "__main__":
    unittest.main()
