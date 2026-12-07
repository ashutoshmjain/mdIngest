"""Issue 193: cockpit.html inline script must parse.

A single stray `${{` in a template literal (Issue 192's sting toast) killed
the ENTIRE page script: ledger never loaded, console showed
`Uncaught SyntaxError: Unexpected token '.'`. The Issue-192 node tests passed
anyway because they only extracted the pure-math block. This test extracts
EVERY inline classic <script> block from ingest/cockpit.html and runs
`node --check` on each, so the suite goes red while the page is dead.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

INGEST_DIR = Path(__file__).resolve().parent.parent
HTML = INGEST_DIR / "cockpit.html"


def inline_scripts():
    text = HTML.read_text(encoding="utf-8")
    blocks = []
    for m in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
                         text, re.S):
        if m.group(1).strip():
            blocks.append(m.group(1))
    return blocks


class CockpitJsSyntax(unittest.TestCase):
    def test_inline_scripts_parse(self):
        blocks = inline_scripts()
        self.assertGreater(len(blocks), 0, "no inline script found")
        failures = []
        for i, body in enumerate(blocks):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                             encoding="utf-8") as f:
                f.write(body)
                name = f.name
            r = subprocess.run(["node", "--check", name],
                               capture_output=True, text=True)
            import os
            os.unlink(name)
            if r.returncode != 0:
                failures.append((i, r.stderr.strip().splitlines()[-1]
                                 if r.stderr.strip() else "unknown error"))
        self.assertEqual(failures, [],
                         "inline script block(s) fail node --check: %r"
                         % (failures,))

    def test_no_double_brace_template(self):
        # The exact Issue-193 shape: `${{` inside a template literal is never
        # valid in this codebase's hand-written JS.
        for i, body in enumerate(inline_scripts()):
            self.assertNotIn("${{", body,
                              "block %d contains '${{{{' (Issue 193)" % i)


if __name__ == "__main__":
    unittest.main()
