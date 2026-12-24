"""Issue 275 — vertical panel refresh, top safe zone, retain active clip.

Pins: (1) pipeline finish refreshes the vertical panel from the fresh
merge outcome for the still-active clip; reattached render_both groups
refresh on landing; (2) the 1080x1920 stack keeps the host strip below
the top 13% and the mosaic compressed with TOC rows above the bottom
27%; (3) a plain refresh keeps the last active episode+clip.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")


def _extract(names):
    out = []
    for name in names:
        if name.startswith("async ") or "function " in name:
            marker = name
        else:
            marker = "function " + name
        start = PAGE_SRC.index(marker)
        depth, i = 0, PAGE_SRC.index("{", start)
        while i < len(PAGE_SRC):
            if PAGE_SRC[i] == "{":
                depth += 1
            elif PAGE_SRC[i] == "}":
                depth -= 1
                if depth == 0:
                    out.append(PAGE_SRC[start:i + 1])
                    break
            i += 1
        else:
            raise AssertionError("unclosed " + name)
    return "\n".join(out)


class TestIssue275VerticalSafeZone(unittest.TestCase):
    def test_stack_geometry(self):
        import sys
        sys.path.insert(0, str(REPO_ROOT / "ddma"))
        import spec_h2_composite_assembler as H2
        # Top safe zone: 250px black; strip 250-490; mosaic 490-1008
        # compressed; TOC box 1008-1920 unchanged (rows end above 1402).
        self.assertEqual(H2.VERT_STRIP_Y0, 250)
        self.assertEqual((H2.VERT_MOS_Y, H2.VERT_MOS_H), (490, 518))
        self.assertEqual((H2.VERT_MANIM_Y, H2.VERT_MANIM_H), (1008, 912))
        self.assertEqual(H2.VERT_STRIP_Y0 + H2.VERT_STRIP_H
                         + H2.VERT_MOS_H + H2.VERT_MANIM_H, H2.VERT_H)
        self.assertEqual(H2.VERTICAL_SIDECAR_VERSION, 2)
        filt = H2.vertical_segment_filter()
        self.assertIn("crop=1080:518", filt)
        self.assertIn("overlay=0:490", filt)
        self.assertIn("overlay=0:1008", filt)

    def test_strip_below_top_hijack(self):
        import sys
        sys.path.insert(0, str(REPO_ROOT / "ddma"))
        import spec_h2_composite_assembler as H2
        # TikTok search eats ~13% (250px): the whole strip sits below it.
        self.assertGreaterEqual(H2.VERT_STRIP_Y0, int(0.13 * H2.VERT_H))
        self.assertIn("pos(420,%d)" % H2.VERT_STRIP_RIBBON_Y,
                      H2.vertical_strip_ass_text(10.0))

    def test_toc_rows_still_above_bottom_hijack(self):
        import sys
        sys.path.insert(0, str(REPO_ROOT / "ddma"))
        import spec_h2_composite_assembler as H2
        import manim_fresh_design as F
        # Bottom 27% hijack: y >= 1402. Rows unchanged from the 271 proof.
        self.assertEqual((H2.VERT_MANIM_Y, H2.VERT_MANIM_H), (1008, 912))
        px_per_unit = H2.VERT_MANIM_H / 6.7556
        safe_y = 3.3778 - (1920 * 0.73 - H2.VERT_MANIM_Y) / px_per_unit
        bottom_row = F.VERT_TOC_TOP_Y - (F.VERT_TOC_MAX_ROWS - 1) * F.VERT_TOC_ROW_STEP
        self.assertGreater(bottom_row - safe_y, 0.1)


_RETENTION_FNS = _extract([
    "beatsStoredClipMap", "beatsRememberClip",
    "async function refreshVerticalPanelFromOutcome",
])

_RETENTION_HEAD = r"""
let lfActiveClipNum = 0;
const _store = {};
const localStorage = { getItem(k) { return (k in _store) ? _store[k] : null; },
                       setItem(k, v) { _store[k] = String(v); } };
function normClipNum(v) { return Number(v); }
"""


class TestIssue275RetainClip(unittest.TestCase):
    def _run(self, script, extra=""):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        js = _RETENTION_HEAD + _RETENTION_FNS + "\n" + extra + "\n" + script
        proc = subprocess.run([node, "-"], input=js,
                              capture_output=True, text=True,
                              encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip())

    def test_remember_and_read_back(self):
        out = self._run(
            "beatsRememberClip('253', 0);\n"
            "beatsRememberClip('252', 5);\n"
            "console.log(JSON.stringify(beatsStoredClipMap()));")
        self.assertEqual(out, {"253": 0, "252": 5})

    def test_corrupt_storage_reads_empty(self):
        out = self._run(
            "localStorage.setItem('ddma-beats-clip', 'not-json{{{');\n"
            "console.log(JSON.stringify(beatsStoredClipMap()));")
        self.assertEqual(out, {})

    def test_init_prefers_stored_openable_clip(self):
        seg = PAGE_SRC.split("Issue 275: a plain refresh keeps", 1)[1][:900]
        self.assertIn("beatsStoredClipMap", seg)
        self.assertIn("openables.find(c => c.clip_num === storedClip)", seg)
        self.assertIn("openables.find(c => c.clip_num === lfActiveClipNum)", seg)

    def test_select_stores_clip(self):
        seg = PAGE_SRC.split("async function selectLfChapter", 1)[1][:800]
        self.assertIn("beatsRememberClip", seg)

    def test_finish_refreshes_panel_from_outcome(self):
        flow = PAGE_SRC.split("async function designRenderMerge", 1)[1].split(
            "async function renderClipManimPanel", 1)[0]
        self.assertIn("await refreshVerticalPanelFromOutcome(cleanId, cNum)", flow)

    def test_reattach_resumes_render_group_and_refreshes(self):
        seg = PAGE_SRC.split("async function reattachActiveBackgroundJobs", 1)[1][:2000]
        self.assertIn("render_both_status?ep=", seg)
        self.assertIn("clip_num=${activeClip}", seg)
        self.assertIn("refreshVerticalPanelFromOutcome(cleanId, activeClip)", seg)

    def test_outcome_refresh_guards_inactive_clip(self):
        seg = PAGE_SRC.split("async function refreshVerticalPanelFromOutcome", 1)[1][:900]
        self.assertIn("normClipNum(lfActiveClipNum) !== normClipNum(cNum)", seg)
        self.assertIn("refreshVerticalPlayer(ep, cNum, sdata.merge_status || null)", seg)


if __name__ == "__main__":
    unittest.main()
