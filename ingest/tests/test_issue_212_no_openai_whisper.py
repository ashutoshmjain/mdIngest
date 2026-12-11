"""Issue 212: Ensure openai-whisper / Torch / CUDA plumbing is removed and failures are loud."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
INGEST_DIR = REPO_ROOT / "ingest"
DDMA_DIR = REPO_ROOT / "ddma"


class TestNoOpenAIWhisperPlumbing(unittest.TestCase):
    def test_requirements_excludes_openai_whisper_and_torch(self):
        reqs = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
        lines = [ln.strip().lower() for ln in reqs.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        for pkg in ("openai-whisper", "torch", "triton"):
            self.assertFalse(
                any(ln == pkg or ln.startswith(pkg + "=") or ln.startswith(pkg + "<") or ln.startswith(pkg + ">") for ln in lines),
                f"{pkg} must not be in requirements.txt",
            )
        self.assertTrue(any(ln.startswith("faster-whisper") for ln in lines))

    def test_runtime_sources_have_no_openai_whisper_imports(self):
        for rel in ("ingest/server.py", "ddma/ddma.py"):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("import whisper\n", src, f"stale 'import whisper' in {rel}")
            self.assertNotIn("import whisper.audio", src, f"stale 'import whisper.audio' in {rel}")
            self.assertNotIn("whisper.load_model", src, f"stale 'whisper.load_model' in {rel}")

    def test_faster_whisper_failure_raises_loudly_without_silent_fallback(self):
        if str(INGEST_DIR) not in sys.path:
            sys.path.insert(0, str(INGEST_DIR))
        import server as ingest_server  # noqa: E402

        with mock.patch.dict(ingest_server._FASTER_WHISPER_CACHE, {}, clear=True):
            with mock.patch("faster_whisper.WhisperModel", side_effect=RuntimeError("boom-fw")):
                with self.assertRaises(RuntimeError) as ctx:
                    ingest_server.run_faster_whisper_transcription("nonexistent.wav", model_name="large-v3-turbo")
        self.assertIn("faster-whisper transcription failed", str(ctx.exception))
        self.assertIn("boom-fw", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
