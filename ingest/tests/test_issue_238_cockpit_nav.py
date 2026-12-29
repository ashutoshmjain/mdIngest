"""Tests for Issue 238 / Issue 240 — Cockpit COCKPIT brand and top-right nav.

Issue 291 Slice A supersedes the 4-button rule: 5 nav items with the
current app filled, plus a header episode select shared with Beats/Cutroom.
The SHUTRI-free brand and per-link episode preservation below still hold."""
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
    def test_cockpit_brand_and_four_button_top_right_nav(self):
        html_path = INGEST_DIR / "cockpit.html"
        with io.open(html_path, encoding="utf-8") as fh:
            html = fh.read()

        # Issue 240: top-left brand is COCKPIT (not SHUTRI MD²)
        brand_m = re.search(r'<div class="brand-section">([\s\S]*?)</div>', html)
        self.assertIsNotNone(brand_m, "Missing .brand-section in cockpit.html")
        self.assertIn('id="cockpit-brand-wordmark"', brand_m.group(1))
        self.assertIn(">COCKPIT<", brand_m.group(1))
        self.assertNotIn("S H U T R I", html)
        self.assertNotIn("SHUTRI MD", html)
        # Issue 291: the header episode select shares the brand row
        # (same component as Beats/Cutroom).
        self.assertIn('id="cockpit-ep"', brand_m.group(1))

        # Issue 291 supersedes the 4-button rule: 5 items, current filled.
        m = re.search(r'<nav class="cockpit-app-nav"[^>]*>([\s\S]*?)</nav>', html)
        self.assertIsNotNone(m, "Missing .cockpit-app-nav in cockpit.html")
        nav_html = m.group(1)

        labels = [t.strip() for t in re.findall(r'<(?:a|span) [^>]*>([^<]+)</(?:a|span)>', nav_html)]
        self.assertEqual(labels, ["Workspace", "Cockpit", "Cutroom", "Beats Studio", "Docs"])
        cur = re.findall(r'aria-current="page"[^>]*>([^<]+)<', nav_html)
        self.assertEqual(cur, ["Cockpit"])

        self.assertIn('id="btn-workspace"', nav_html)
        self.assertNotIn('id="btn-nav-cockpit"', nav_html)
        self.assertNotIn('id="btn-nav-cockpit"', html)
        self.assertIn('id="btn-nav-cutroom"', nav_html)
        self.assertIn('id="btn-nav-beats"', nav_html)
        self.assertIn('id="btn-nav-docs"', nav_html)

        # Middle Research / Podcast / Reels tabs preserved
        self.assertIn('id="tab-btn-research"', html)
        self.assertIn('id="tab-btn-narrative"', html)
        self.assertIn('id="tab-btn-media"', html)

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
