"""Issue 256 — Windows smoke harness must force UTF-8 stdio (no PYTHONUTF8 workaround)."""

import inspect
import io
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import smoke_regression  # noqa: E402


class TestIssue256WindowsSmokeUtf8(unittest.TestCase):
    def test_force_utf8_stdio_exists_and_no_raise_idempotent(self):
        self.assertTrue(callable(smoke_regression._force_utf8_stdio))
        smoke_regression._force_utf8_stdio()
        smoke_regression._force_utf8_stdio()

    def test_main_forces_utf8_before_any_output(self):
        src = inspect.getsource(smoke_regression.main)
        self.assertIn("_force_utf8_stdio()", src)
        # The forcer must run before argparse/output setup, not after the table print.
        self.assertLess(src.index("_force_utf8_stdio()"),
                        src.index("ArgumentParser"))

    def test_cp1252_stdout_is_the_crash_and_utf8_replace_is_the_fix(self):
        # Documents the incident: a cp1252-strict stream cannot print the
        # pause glyph from browser check details; UTF-8 with replace can.
        line = "| 9 | Browser CDP suite | **PASS** | 1.23s | play ⏸ at 12.5s — OK |"
        raw = io.BytesIO()
        cp1252 = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
        with self.assertRaises(UnicodeEncodeError):
            cp1252.write(line)
            cp1252.flush()
        raw2 = io.BytesIO()
        utf8 = io.TextIOWrapper(raw2, encoding="utf-8", errors="replace")
        utf8.write(line + "\n")
        utf8.flush()
        decoded = raw2.getvalue().decode("utf-8")
        self.assertIn("⏸", decoded)
        self.assertIn("— OK", decoded)

    def test_no_pythonutf8_env_dependence(self):
        src = (REPO_ROOT / "scripts" / "smoke_regression.py").read_text(encoding="utf-8")
        self.assertNotIn("PYTHONUTF8", src)


if __name__ == "__main__":
    unittest.main()
