#!/usr/bin/env python3
"""Issue 295 — remove the render confirm dialog in Beats Studio.

- Req: no native confirm/alert anywhere in beats.html — one click on
  Design + Render + Merge (or Re-merge) starts; the gate still refuses
  when nothing is submittable; in-page progress + the persistent copyable
  result message carry the state; the busy guard absorbs double-clicks.
- Req: audit native confirm/alert (the Cutroom inventory lives in the
  Build Summary — Cutroom conversion is out of scope for this job).
"""
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")


def _flow(name, end_marker):
    return PAGE_SRC.split("async function " + name, 1)[1].split(
        end_marker, 1)[0]


class TestIssue295NoNativeDialog(unittest.TestCase):
    def test_no_native_confirm_or_alert_in_beats(self):
        self.assertNotIn("confirm(", PAGE_SRC)
        self.assertNotIn("alert(", PAGE_SRC)

    def test_one_click_starts_pipeline(self):
        flow = _flow("designRenderMerge",
                     "async function renderClipManimPanel")
        # The gate refusal is still first (nothing submittable -> toast).
        self.assertLess(flow.index("No stored design"),
                        flow.index("/api/beats/design_artifacts"))
        # No dialog between gate and start; busy guard absorbs double-click.
        self.assertIn("if (lfOneButtonBusy[cNum]) return;", flow)
        # Persistent in-page feedback survives the removal.
        self.assertIn("setOneButtonProgress(cNum, 2, 'design')", flow)
        self.assertIn("showDrmMessage(true,", flow)
        self.assertIn("lf-drm-message", PAGE_SRC)

    def test_remerge_needs_no_confirm_either(self):
        flow = _flow("remergeOnly", "async function designRenderMerge")
        self.assertIn("if (lfOneButtonBusy[cNum]) return;", flow)
        self.assertIn("setOneButtonProgress(cNum, 60, 're-merging')", flow)
        self.assertIn("showDrmMessage(true,", flow)

    def test_button_and_gate_untouched(self):
        self.assertEqual(PAGE_SRC.count('id="btn-design-render-merge"'), 1)
        self.assertEqual(PAGE_SRC.count('onclick="designRenderMerge()"'), 1)
        self.assertIn("computeOneButtonGate()", PAGE_SRC)


if __name__ == "__main__":
    unittest.main()
