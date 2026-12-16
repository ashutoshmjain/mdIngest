"""Tests for Issue 238 — Cockpit top-right Workspace/Cockpit/Cutroom/Beats Studio/Docs nav."""
import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

INGEST_DIR = Path(__file__).resolve().parent.parent


class TestIssue238CockpitNav(unittest.TestCase):
    def test_cockpit_top_right_nav_order_active_episode_context_and_js_syntax(self):
        html_path = INGEST_DIR / "cockpit.html"
        with io.open(html_path, encoding="utf-8") as fh:
            html = fh.read()

        m = re.search(r'<nav class="cockpit-app-nav"[^>]*>([\s\S]*?)</nav>', html)
        self.assertIsNotNone(m, "Missing .cockpit-app-nav in cockpit.html")
        nav_html = m.group(1)

        labels = [t.strip() for t in re.findall(r'<a [^>]*>([^<]+)</a>', nav_html)]
        self.assertEqual(labels, ["Workspace", "Cockpit", "Cutroom", "Beats Studio", "Docs"])

        self.assertIn('id="btn-workspace"', nav_html)
        self.assertIn('id="btn-nav-cockpit"', nav_html)
        self.assertIn('aria-current="page"', nav_html)
        self.assertIn('id="btn-nav-cutroom"', nav_html)
        self.assertIn('id="btn-nav-beats"', nav_html)
        self.assertIn('id="btn-nav-docs"', nav_html)

        # Episode context preservation in updateCockpitAppNavLinks()
        self.assertIn("function updateCockpitAppNavLinks()", html)
        self.assertIn("?project=episode_${encodeURIComponent(epNum)}", html)
        self.assertIn("?ep=${encodeURIComponent(epNum)}", html)
        self.assertIn("docs/documentation.html", html)

        # Valid JS syntax
        scripts = re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.DOTALL)
        node = shutil.which("node")
        if node:
            for idx, sc in enumerate(scripts):
                if not sc.strip():
                    continue
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
                    tf.write(sc)
                    tmp_js = tf.name
                try:
                    p = subprocess.run([node, "--check", tmp_js], capture_output=True, text=True)
                    self.assertEqual(p.returncode, 0, f"cockpit.html script #{idx} syntax error: {p.stderr}")
                finally:
                    os.unlink(tmp_js)


if __name__ == "__main__":
    unittest.main()
