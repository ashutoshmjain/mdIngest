"""Tests for Issue 239 — Cockpit right pane cleanup (production only, no Gemini/distribution panels)."""
import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

INGEST_DIR = Path(__file__).resolve().parent.parent


class TestIssue239CockpitRightPane(unittest.TestCase):
    def test_right_deck_narrative_keeps_four_production_panels_in_order_and_drops_gemini_distribution(self):
        html_path = INGEST_DIR / "cockpit.html"
        with io.open(html_path, encoding="utf-8") as fh:
            html = fh.read()

        m = re.search(
            r'<div class="right-deck-section" id="right-deck-narrative">([\s\S]*?)<!-- SECTION 3: MEDIA DECK',
            html,
        )
        self.assertIsNotNone(m, "Missing #right-deck-narrative section in cockpit.html")
        deck = m.group(1)

        # Kept panels in exact order
        kept = [
            "Podcast Generation &amp; Distribution",
            "Sync dd_hub/inputs",
            "Source Audio (dd_hub/inputs)",
            "Master Podcast Audio",
        ]
        positions = []
        for label in kept:
            idx = deck.find(label)
            self.assertGreaterEqual(idx, 0, f"Missing kept panel: {label}")
            positions.append(idx)
        self.assertEqual(positions, sorted(positions), f"Panels out of order: {list(zip(kept, positions))}")

        # Kept controls
        self.assertIn('id="btn-transcribe"', deck)
        self.assertIn('id="btn-render-master-deck"', deck)
        self.assertIn('id="podcast-master-audio-player"', deck)

        # Removed Gemini / distribution / Nostr panels
        removed = [
            "Gemini Music Director",
            'id="podcast-gemini-deck-card"',
            'id="btn-trigger-gemini-deck"',
            "Push Audio to dd_hub/audio",
            'id="btn-export-gdrive-deck"',
            "Long-Form Video Master",
            'id="podcast-video-deck-card"',
            "Push Video to dd_hub/video",
            "Nostr Pipeline (NIP-23)",
            'id="narrative-nostr-preview"',
        ]
        for forbidden in removed:
            self.assertNotIn(forbidden, deck, f"Removed panel/control still present: {forbidden}")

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
