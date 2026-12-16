"""Regression tests for Issue 243 — Clip Audit, Replace Audio, Reseed, Search Highlights."""
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INGEST_DIR = Path(__file__).resolve().parent.parent
if str(INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(INGEST_DIR))

import clip_audit as CA


def _make_words(phrase_times):
    """Build word dicts from [(text, start_sec), ...]."""
    out = []
    for text, start in phrase_times:
        t = float(start)
        for tok in text.split():
            out.append({"word": tok, "start": round(t, 2), "end": round(t + 0.4, 2)})
            t += 0.45
    return out


class TestIssue243ClipAudit(unittest.TestCase):
    def test_bug1_and_bug2_durations_over_limit_missing_duplicate_and_out_of_order(self):
        words = _make_words([
            ("Clip one the silicon wall intro", 0.0),
            ("In the next clip we will discuss keys", 80.0),  # generic: must NOT trigger cue
            ("Clip two math of signatures", 120.0),
            ("Clip three deep hardware", 330.0),              # Clip 2 is 210s -> Over 3:00
            # Clip 4 missing!
            ("Clip five corporate bouncer", 450.0),
            ("Clip 10 passkey mirage", 560.0),
            ("Clip 10 duplicate mention", 620.0),             # Duplicate Clip 10
            ("Clip 11 cloud sync", 700.0),
            ("Clip twenty-one terabyte relay", 800.0),        # Hyphenated twenty-one
            ("Clip twenty two durable equilibrium", 900.0),   # Two-word twenty two
            ("final words here", 980.0),
        ])
        audit = CA.audit_transcript_clips(words, total_duration=990.0)

        # Bug 1: count, over-3:00, worst
        self.assertEqual(audit["clips_found"], 8)
        self.assertGreaterEqual(audit["over_limit_count"], 1)
        self.assertEqual(audit["worst_clip"]["num"], 2)
        self.assertAlmostEqual(audit["worst_clip"]["duration"], 210.0, places=1)

        # Bug 2: missing, duplicates, generic ignored
        self.assertIn(4, audit["missing_numbers"])
        self.assertIn(12, audit["missing_numbers"])
        self.assertIn(20, audit["missing_numbers"])
        self.assertNotIn(21, audit["missing_numbers"])
        self.assertNotIn(22, audit["missing_numbers"])
        self.assertEqual([d["num"] for d in audit["duplicates"]], [10])
        self.assertGreaterEqual(audit["generic_mentions_count"], 1)

        # Bug 3: stings ONLY before spoken Clip+number cues, never generic 'clip'
        stings = CA.build_stings_from_audit(audit, words, total_duration=990.0)
        cue_stings = [s for s in stings if s.get("cue_num") is not None]
        self.assertEqual([s["cue_num"] for s in cue_stings], [2, 3, 5, 10, 11, 21, 22])
        # Verify NO sting near 80.0s ("in the next clip")
        self.assertFalse(any(abs(s["at"] - 80.0) < 5.0 for s in stings))

        # Bug 4: reseeded plan has fresh clips, body-relative _caption_words, no stale mosaic_run_id
        plan = CA.build_reseeded_plan_from_audit(audit, words, episode_title="Ep 254")
        self.assertEqual(len(plan), 8)
        self.assertEqual([c["cue_num"] for c in plan], [1, 2, 3, 5, 10, 11, 21, 22])
        for c in plan:
            self.assertNotIn("mosaic_run_id", c)
            self.assertNotIn("published", c)
            self.assertGreater(len(c["_caption_words"]), 0)
            self.assertTrue(bool(c.get("_caption_words_sig")))

    def test_cockpit_ui_clip_audit_button_states_search_persistence_and_preserved_features(self):
        html = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")

        # Clip Audit card & Accept/Reseed button
        self.assertIn('id="podcast-clip-audit-card"', html)
        self.assertIn('id="btn-accept-audit-reseed"', html)
        self.assertIn("Accept Audit + Place Stings + Reseed Cutroom", html)
        self.assertIn("/api/podcast/accept_audit_and_reseed", html)

        # Explicit button states: Upload vs Replace Audio (Archive Old)
        self.assertIn('id="btn-upload-audio"', html)
        self.assertIn('id="btn-replace-audio"', html)
        self.assertIn("Replace Audio (Archive Old)", html)
        self.assertIn("/api/podcast/replace_audio", html)
        self.assertIn("function updateSourceAudioButtonStates(", html)

        # Bug 5: Vim-style persistent search highlights + clear button
        self.assertIn("activeSearchQuery", html)
        self.assertIn("function applyTranscriptSearchHighlights(", html)
        self.assertIn("function clearTranscriptSearch()", html)
        self.assertIn('id="btn-tx-search-clear"', html)
        self.assertIn("Highlights persist during cut/sting/listen activity, Vim-style.", html)

        # Preserved features: four-sting chooser, place at cursor, click sting to listen flow, cut red crossed text
        self.assertIn("openStingPopover()", html)
        self.assertIn("togglePlayFlowPreview(", html)
        self.assertIn("tx-word tx-cut", html)
        self.assertIn("cutSelectedWords()", html)

        # Server does not auto-reseed during transcription
        srv = (INGEST_DIR / "server.py").read_text(encoding="utf-8")
        self.assertIn('if path == "/api/podcast/replace_audio":', srv)
        self.assertIn('if path == "/api/podcast/accept_audit_and_reseed":', srv)
        self.assertNotIn('transcription_jobs[cid]["progress"] = "Auto-structuring podcast stings & seeding Cutroom clips..."', srv)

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
