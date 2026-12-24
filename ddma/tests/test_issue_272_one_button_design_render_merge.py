"""Issue 272: one button "Design + Render + Merge both formats" above the
configurator; Design-this-clip / Re-render-both / Re-merge removed (Patch
stays separate); per-stage/per-format progress; persistent copyable result.
"""
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")


class TestIssue272SinglePipelineButton(unittest.TestCase):
    def test_one_button_singularity_and_placement(self):
        # Exactly one pipeline button; the three old buttons are gone.
        self.assertEqual(PAGE_SRC.count('id="btn-design-render-merge"'), 1)
        for gone in ('id="btn-design-this-clip"', 'id="btn-merge-this-clip"',
                     'id="btn-render-both"'):
            self.assertNotIn(gone, PAGE_SRC)
        for gone_fn in ("function designArtifacts(",
                        "function triggerClipMerge(",
                        "function rerenderBothFormats(",
                        "function pollRenderBothStatus(",
                        "function renderRenderBothStatus(",
                        "function showRenderBothError(",
                        "function setRenderBothProgress("):
            self.assertNotIn(gone_fn, PAGE_SRC)
        # The static card sits directly above the configurator in the right
        # pane (source order = visual order).
        self.assertLess(PAGE_SRC.index('id="lf-one-button-card"'),
                        PAGE_SRC.index('id="lf-manim-configurator"'))
        self.assertIn("getElementById('lf-manim-configurator')", PAGE_SRC)

    def test_pipeline_order_design_then_render_then_merge(self):
        flow = PAGE_SRC.split("async function designRenderMerge", 1)[1].split(
            "async function renderClipManimPanel", 1)[0]
        i_design = flow.index("/api/beats/design_artifacts")
        i_await_design = flow.index("awaitDesignGroup")
        i_render = flow.index("triggerRenderBoth")
        i_await_merge = flow.index("awaitRenderBothGroup")
        self.assertLess(i_design, i_await_design)
        self.assertLess(i_await_design, i_render)
        self.assertLess(i_render, i_await_merge)

    def test_pipeline_never_casts_fresh(self):
        # Issue 273: the design step is the deterministic path only.
        # force_regen is conditional — false when a stored design exists
        # (consume it), true only for a fresh cast from the configurator
        # when none exists. No unconditional fresh cast anywhere in flow.
        flow = PAGE_SRC.split("async function designRenderMerge", 1)[1].split(
            "async function renderClipManimPanel", 1)[0]
        self.assertIn("force_regen", flow)
        self.assertIn("rerender", flow)
        self.assertIn("force_regen: freshCast", flow)
        self.assertIn("has_storyboard", flow)
        self.assertNotIn("force_regen: true", flow)
        self.assertNotIn("force_regen:true", flow.replace(" ", ""))

    def test_no_stored_design_is_reported_refusal(self):
        flow = PAGE_SRC.split("async function designRenderMerge", 1)[1].split(
            "async function renderClipManimPanel", 1)[0]
        self.assertIn("has_storyboard", flow)
        self.assertIn("No stored design", flow)
        # The refusal returns before the first fetch of the pipeline.
        self.assertLess(flow.index("No stored design"),
                        flow.index("/api/beats/design_artifacts"))

    def test_merge_failure_names_format(self):
        seg = PAGE_SRC.split("function awaitRenderBothGroup", 1)[1][:2600]
        self.assertIn("j.format", seg)
        self.assertIn("merge failed", seg)

    def test_patch_stays_separate(self):
        self.assertIn('id="btn-patch-lf-chapter"', PAGE_SRC)
        self.assertIn("function patchActiveLongformChapter(", PAGE_SRC)


if __name__ == "__main__":
    unittest.main()
