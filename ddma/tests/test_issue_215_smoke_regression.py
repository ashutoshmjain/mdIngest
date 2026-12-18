"""Issue 215 — Unit tests for scripts/smoke_regression.py harness."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import smoke_regression  # noqa: E402


class TestIssue215SmokeRegressionHarness(unittest.TestCase):
    def test_cdp_harness_js_parses_with_node(self):
        js = smoke_regression.CDP_HARNESS_JS.replace("__SMOKE_CFG_JSON__", json.dumps({"cdp_port": 9235}))
        # Issue 256 family: stdin must be UTF-8 or node never sees the JS
        # (Windows cp1252 cannot encode →/⏸ in the harness source).
        cp = subprocess.run(["node", "--check"], input=js, text=True,
                            encoding="utf-8", capture_output=True)
        self.assertEqual(cp.returncode, 0, f"CDP_HARNESS_JS syntax error:\n{cp.stderr}")

    def test_disposable_write_smoke_passes_without_touching_real_hub(self):
        res = smoke_regression._run_disposable_write_smoke()
        self.assertEqual(res.status, "PASS", res.details)
        self.assertIn("real dd_hub untouched", res.details)

    def test_venv_python_resolves_project_venv(self):
        py = smoke_regression._resolve_venv_python(REPO_ROOT)
        self.assertTrue(Path(py).exists(), f"Resolved python missing: {py}")

    def test_harness_enforces_no_mosaic_or_publish_or_transcription(self):
        src = (REPO_ROOT / "scripts" / "smoke_regression.py").read_text(encoding="utf-8")
        self.assertNotIn("/trigger-mosaic", src)
        self.assertNotIn("/publish-clip", src)
        self.assertNotIn("/transcribe", src)
        self.assertIn("Invariant: repo residue unchanged", src)
        self.assertIn("Page.captureScreenshot", src)


if __name__ == "__main__":
    unittest.main()
