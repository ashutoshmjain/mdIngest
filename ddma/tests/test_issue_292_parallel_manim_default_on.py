#!/usr/bin/env python3
"""Issue 292 — parallel Manim default-on with Cutroom toggle.

- Req 1: _parallel_toc_enabled matrix (absent/None/True/other = on,
  explicit False = off); toggle markup in the Cutroom card, locked-gated,
  default checked.
- Req 2: /parallel-design-status + Cutroom status line reattach from the
  plan-stored group (no Mosaic touch).
- Req 3: Beats preserves unsubmitted TOC edits across panel re-renders;
  rerender path stays deterministic (toc overrides, no fresh design).
- Req 4: Merge Mosaic one-click button states (waiting / needs-Manim /
  ready / merged / retry) keyed to hasManim + run presence; sting toggle
  stays re-merge-only.
- Req 5: failure isolation — Manim failure text never blocks Mosaic
  (Cutroom line says so); no test triggers Mosaic/Publish.
"""
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
sys.path.insert(0, str(REPO_ROOT / "ddma" / "scratch"))

CURATOR_HTML = (REPO_ROOT / "ddma" / "curator.html").read_text(
    encoding="utf-8")
BEATS_HTML = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")
RUN_CURATOR_SRC = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(
    encoding="utf-8")


class TestIssue292DefaultOn(unittest.TestCase):
    def test_enabled_matrix(self):
        import run_curator as RC
        for clip in (None, {}, {"parallel_toc": True},
                     {"parallel_toc": 1}, {"parallel_toc": "yes"}):
            self.assertTrue(RC._parallel_toc_enabled(clip), clip)
        self.assertFalse(RC._parallel_toc_enabled({"parallel_toc": False}))

    def test_endpoints_present(self):
        for route in ("'/clip-parallel-manim'", "'/parallel-design-status'"):
            self.assertIn(route, RUN_CURATOR_SRC, route)
        # Toggle writes ONLY the flag (mirror of /clip-lock, no runs):
        # the handler block between the two endpoints never mentions runs.
        seg = RUN_CURATOR_SRC.split("'/clip-parallel-manim'")[1].split(
            "'/parallel-design-status'")[0].lower()
        self.assertIn('target_clip["parallel_toc"] = desired_on', seg)
        self.assertNotIn("export-to-mosaic", seg)
        self.assertNotIn("compile-clip", seg)
        self.assertNotIn("design_artifacts", seg)


class TestIssue292CutroomCard(unittest.TestCase):
    def test_toggle_markup(self):
        self.assertIn("parallelManimToggle_${index}", CURATOR_HTML)
        self.assertIn("Parallel Manim in Beats Studio", CURATOR_HTML)
        self.assertIn("/clip-parallel-manim", CURATOR_HTML)
        # Default ON: checked unless the flag is explicitly False.
        self.assertIn("clip.parallel_toc !== false", CURATOR_HTML)
        # Locked gating mirrors Mosaic (disabled grey when unlocked).
        self.assertIn("Lock clip first to enable parallel Manim",
                      CURATOR_HTML)

    def test_status_line_and_poll(self):
        self.assertIn('id="parallelDesignLine_${index}"', CURATOR_HTML)
        self.assertIn("/parallel-design-status", CURATOR_HTML)
        self.assertIn("pollParallelDesignStatus", CURATOR_HTML)
        # Failure isolation is stated on every outcome line.
        self.assertGreater(
            CURATOR_HTML.count("Mosaic unaffected"), 3)
        # The toggle handler + status poller never start a run: scope
        # the check to those two blocks (listener + poll function).
        start = CURATOR_HTML.index("parallelManimToggle_${index}`)?")
        end = CURATOR_HTML.index("card.querySelector(`#lockCardBtn", start)
        toggle_block = CURATOR_HTML[start:end]
        self.assertIn("/clip-parallel-manim", toggle_block)
        for bad in ("export-to-mosaic", "compile-clip", "design_artifacts",
                    "mosaic_run_id"):
            self.assertNotIn(bad, toggle_block, bad)
        fn_start = CURATOR_HTML.index(
            "async function pollParallelDesignStatus(idx)")
        fn_end = CURATOR_HTML.index("function exportToMosaic(clipIdx", fn_start)
        poll_block = CURATOR_HTML[fn_start:fn_end]
        self.assertIn("/parallel-design-status", poll_block)
        for bad in ("export-to-mosaic", "compile-clip", "design_artifacts"):
            self.assertNotIn(bad, poll_block, bad)


class TestIssue292BeatsPanel(unittest.TestCase):
    def test_toc_edit_preservation(self):
        self.assertIn("_keepTocEdits", BEATS_HTML)
        self.assertIn("never revert to stored/proposal text", BEATS_HTML)
        # Snapshot compares DOM against prior same-clip state ...
        self.assertIn("lf-cfg-toc-items", BEATS_HTML)
        self.assertIn("lf-cfg-toc-title", BEATS_HTML)
        # ... and the rebuilt state carries the user values back.
        self.assertIn("lfConfigState.toc_items = _keepTocEdits.items",
                      BEATS_HTML)
        self.assertIn("lfConfigState.toc_title = _keepTocEdits.title",
                      BEATS_HTML)

    def test_rerender_stays_deterministic(self):
        self.assertIn("elif is_rerender:", RUN_CURATOR_SRC)
        self.assertIn("toc_items=req_toc_items", RUN_CURATOR_SRC)
        self.assertIn("toc_title=req_toc_title", RUN_CURATOR_SRC)

    def test_merge_button_states(self):
        self.assertIn('id="btn-merge-mosaic"', BEATS_HTML)
        self.assertIn("Merge Mosaic (waiting…)", BEATS_HTML)
        self.assertIn("Merge Mosaic (needs Manim)", BEATS_HTML)
        self.assertIn("Merged ✓", BEATS_HTML)
        self.assertIn("Retry merge", BEATS_HTML)
        # One click reuses the stored-artifact merge path (no re-render).
        self.assertIn('onclick="remergeOnly()"', BEATS_HTML)
        # Sting toggle stays re-merge-only (Issue 287 behavior kept).
        self.assertIn('id="btn-remerge-only"', BEATS_HTML)


if __name__ == "__main__":
    unittest.main()
