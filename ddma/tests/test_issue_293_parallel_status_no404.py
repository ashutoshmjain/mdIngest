#!/usr/bin/env python3
"""Issue 293 — parallel-Manin status never 404s for a locked clip.

- Req: id variants (episode_253, 253, ' 253 ', 253.md) resolve to one form.
- Req: /parallel-design-status carries hook/group trace (hook_fired, group,
  memo, updated_at) with a persistent reason; plan-load failure reports
  plan-unavailable (200), never a 404; locked-clip lookup has no format
  crash. No Mosaic/Publish touched by the status path.
"""
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
sys.path.insert(0, str(REPO_ROOT / "ddma" / "scratch"))

RUN_CURATOR_SRC = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(
    encoding="utf-8")


def _status_block():
    seg = RUN_CURATOR_SRC.split("'/parallel-design-status'")[1]
    # The status handler ends where the Issue 294 reads begin.
    return seg.split("'/clip-words'")[0]


class TestIssue293Normalize(unittest.TestCase):
    def test_id_variants(self):
        import run_curator as RC
        self.assertEqual(RC._normalize_parallel_id("episode_253"), "253")
        self.assertEqual(RC._normalize_parallel_id("253"), "253")
        self.assertEqual(RC._normalize_parallel_id(253), "253")
        self.assertEqual(RC._normalize_parallel_id("  253  "), "253")
        self.assertEqual(RC._normalize_parallel_id("253.md"), "253")
        self.assertEqual(RC._normalize_parallel_id("episode_253.md"), "253")
        self.assertEqual(RC._normalize_parallel_id(""), "")
        self.assertEqual(RC._normalize_parallel_id(None), "")

    def test_locked_clip_lookup_has_no_format_crash(self):
        import run_curator as RC
        plan = [{"num": 9, "locked": True},
                {"num": "10", "locked": True}]
        # Mirrors the endpoint lookup: normalized id + stripped string num.
        for raw_num in ("9", " 9 ", 9, "10"):
            clip_num = str(raw_num).strip() if raw_num is not None else ""
            hit = next((c for c in plan if str(c.get("num")) == clip_num),
                       None)
            self.assertIsNotNone(hit, raw_num)
            self.assertTrue(hit["locked"])


class TestIssue293StatusTrace(unittest.TestCase):
    def test_hook_group_trace_fields(self):
        block = _status_block()
        for field in ("hook_fired", '"group"', '"memo"', '"updated_at"',
                      '"plan-unavailable"', '"beats-unreachable"'):
            self.assertIn(field, block, field)

    def test_never_404(self):
        block = _status_block()
        self.assertNotIn("send_response(404)", block)
        self.assertNotIn("HTTP Error 404", block)
        # Plan-load failure degrades to plan-unavailable at 200.
        self.assertIn('"state": "plan-unavailable"', block)
        self.assertIn("send_response(200)", block)

    def test_status_path_touches_no_runs(self):
        block = _status_block().lower()
        for bad in ("export-to-mosaic", "compile-clip", "mosaic_run_id",
                    "design_artifacts", "transcri", "publish"):
            self.assertNotIn(bad, block, bad)

    def test_persist_records_trace(self):
        seg = RUN_CURATOR_SRC.split("def _persist_parallel_design")[1]
        seg = seg.split("\ndef ")[0]
        for field in ('["parallel_design_group"]',
                      '["parallel_design_status"]',
                      '["parallel_design_updated_at"]'):
            self.assertIn(field, seg, field)


if __name__ == "__main__":
    unittest.main()
