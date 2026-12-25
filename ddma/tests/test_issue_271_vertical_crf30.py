"""Issue 271 — vertical CRF30 encode, separate card, one Re-render button
(parallel per-format %), TOC safe zone, size/duration/resolution display.

Pins: VERTICAL_CODEC (libx264/veryfast/CRF30) + AAC 96k only in the vertical
build (horizontal keeps CRF20, no -b:a); TOC rows clear the bottom-27%
platform hijack; exactly one button (Re-render both formats); the render
worker runs one thread per format; bytes recorded on jobs + outcomes and
shown in the message + panel.
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import spec_h2_composite_assembler as H2  # noqa: E402
import manim_fresh_design as F  # noqa: E402
import beats_server as B  # noqa: E402

SERVER_SRC = (REPO_ROOT / "ddma" / "beats_server.py").read_text(encoding="utf-8")
PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")


class TestIssue271Encode(unittest.TestCase):
    def test_vertical_codec_quality_targeted(self):
        self.assertEqual(H2.VERTICAL_CODEC, ("libx264", "veryfast", 30))
        self.assertEqual(H2.VERTICAL_AUDIO_BITRATE, "96k")

    def test_vertical_build_args(self):
        sidecar = Path(__import__("os").environ.get("TEMP", ".")) / "i271-vf.txt"
        argv = H2.build_vertical_segment_cmd("run.mp4", "toc.mp4",
                                             "strip.ass", 75.5, "out.mp4",
                                             sidecar)
        self.assertEqual(argv[0], "ffmpeg")
        for flag in ("-preset", "veryfast", "-crf", "30", "-b:a", "96k"):
            self.assertIn(flag, argv)
        self.assertNotIn("192k", argv)
        self.assertNotIn("-r", argv)  # fps unchanged: source fps, no -r flag

    def test_horizontal_encode_untouched(self):
        self.assertEqual(H2.SEGMENT_CODEC, ("libx264", "veryfast", 20))
        inputs = {"chrome": "c.mp4", "art": "a.mp4", "run": "r.mp4",
                  "strip": "s.mp4", "artifact": "r.mp4"}
        argv = H2.build_segment_cmd("252", 1, inputs, 75.5, "out.mp4",
                                    total_clips=21)
        self.assertIn("20", argv[argv.index("-crf") + 1])
        self.assertNotIn("-b:a", argv)


class TestIssue271SafeZone(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(F.VERT_TOC_MAX_ROWS, 6)
        self.assertEqual(F.VERT_TOC_TOP_Y, 0.81)
        self.assertEqual(F.VERT_TOC_ROW_STEP, 0.42)
        self.assertEqual(F.VERT_TOC_FONT_SIZE, 20)

    def test_all_rows_clear_hijack(self):
        # Manim box: VERT_MANIM_H px at final-frame y=VERT_MANIM_Y..
        # (Issue 281: 388px at y=1110..1498). Hijack: bottom 22%.
        frame_h = 8.0 * float(F.VERT_TOC_H) / 1080.0
        px_per_unit = H2.VERT_MANIM_H / frame_h
        notch_y = H2.VERT_H * 0.78
        safe_y = frame_h / 2.0 - (notch_y - H2.VERT_MANIM_Y) / px_per_unit
        bottom_row = F.VERT_TOC_TOP_Y - (F.VERT_TOC_MAX_ROWS - 1) * F.VERT_TOC_ROW_STEP
        rows = [F.VERT_TOC_TOP_Y - i * F.VERT_TOC_ROW_STEP
                for i in range(F.VERT_TOC_MAX_ROWS)]
        self.assertTrue(all(y > safe_y for y in rows),
                        "rows=%s safe_y=%.3f" % (rows, safe_y))
        self.assertGreater(bottom_row - safe_y, 0.1)

    def test_codegen_small_text_and_positions(self):
        items = ["R%d" % i for i in range(6)]
        visual = {"type": "toc", "title": "T", "items": items,
                  "toc_visible": 6, "toc_bright": 5,
                  "reveal_times": [0.0] * 6}
        code = F.render_stage_manim_code_vertical_toc(
            {"start": 0.0, "end": 10.0, "kind": "toc", "text": "t",
             "visual": visual}, "V271", 10.0)
        self.assertIn("font_size=20", code)
        self.assertNotIn("font_size=26", code)
        self.assertIn("scale_to_fit_width(7.0)", code)
        ys = [float(y) for y in re.findall(r"move_to\(\[0, ([-\d.]+), 0\]\)", code)]
        self.assertEqual(len(ys), 6)
        half_h = (8.0 * float(F.VERT_TOC_H) / 1080.0) / 2.0
        self.assertTrue(all(abs(y) < half_h for y in ys), ys)
        self.assertEqual(ys[0], F.VERT_TOC_TOP_Y)


    def test_toc_fingerprint_covers_layout(self):
        sb = {"design": {"kind": "toc", "title": "T", "toc_items": ["A", "B"]},
              "stages": [{"start": 0.0, "end": 5.0, "kind": "toc"}]}
        import manim_fresh_design as _fresh
        fp1 = H2._vertical_toc_design_fingerprint(sb)
        old_top = _fresh.VERT_TOC_TOP_Y
        try:
            _fresh.VERT_TOC_TOP_Y = old_top + 1.0
            fp2 = H2._vertical_toc_design_fingerprint(sb)
        finally:
            _fresh.VERT_TOC_TOP_Y = old_top
        self.assertNotEqual(fp1, fp2)
        self.assertEqual(fp1, H2._vertical_toc_design_fingerprint(sb))


    def test_separate_vertical_card(self):
        for token in ("lf-vertical-card", "lf-studio-vertical-player",
                      "btn-publish-vertical", "toggleVerticalFullscreen",
                      "triggerPublishVertical", "lf-publish-vertical-message",
                      "lf-publish-vertical-progress", "copyPublishVerticalMessage",
                      "lf-vertical-state", "lf-vertical-note"):
            self.assertIn(token, PAGE_SRC, token)
        card_start = PAGE_SRC.find('id="lf-vertical-card"')
        cfg_start = PAGE_SRC.find("cfgContainer.innerHTML =")
        self.assertTrue(0 < card_start < cfg_start,
                        "vertical card must be static right-pane markup, not configurator HTML")
        cfg_html = PAGE_SRC.split("cfgContainer.innerHTML =", 1)[1].split("renderConfiguratorSlot();", 1)[0]
        self.assertNotIn("lf-studio-vertical-player", cfg_html)
        self.assertNotIn("btn-publish-vertical", cfg_html)


    def test_reattach_forwards_bytes(self):
        import threading
        from http.server import ThreadingHTTPServer
        import urllib.request
        srv = ThreadingHTTPServer(("127.0.0.1", 0), B.BeatsHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/api/beats/storyboard?ep=253&clip_num=1&auto_merge=0" % port,
                    timeout=60) as r:
                data = json.loads(r.read().decode("utf-8"))
            ms = data.get("merge_status") or {}
            self.assertEqual(ms.get("vertical_status"), "vertical_done")
            vpath = ms.get("vertical_path")
            self.assertTrue(vpath)
            self.assertEqual(ms.get("vertical_bytes"), __import__("os").path.getsize(vpath))
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=10)


class TestIssue271OneButton(unittest.TestCase):
    def test_exactly_one_button_new_label(self):
        # Issue 272 supersedes the 271 label: ONE pipeline button above the
        # configurator; the separate Re-render button is gone.
        self.assertEqual(PAGE_SRC.count('id="btn-design-render-merge"'), 1)
        self.assertIn("Design + Render + Merge both formats", PAGE_SRC)
        self.assertNotIn('id="btn-render-both"', PAGE_SRC)
        self.assertNotIn(">Re-render both formats</button>", PAGE_SRC)
        self.assertNotIn(">Render Both</button>", PAGE_SRC)

    def test_old_button_and_flow_gone(self):
        self.assertNotIn("btn-rerender-manim", PAGE_SRC)
        self.assertNotIn("rerenderActiveClipManim", PAGE_SRC)
        self.assertNotIn("lf-rerender-progress-status", PAGE_SRC)
        self.assertNotIn("renderBothRetryFormats", PAGE_SRC)
        # Issue 272 folds Design-this-clip / Re-render-both / Re-merge into
        # the one pipeline button (Patch stays separate).
        self.assertNotIn('id="btn-design-this-clip"', PAGE_SRC)
        self.assertNotIn('id="btn-merge-this-clip"', PAGE_SRC)
        self.assertNotIn("function designArtifacts(", PAGE_SRC)
        self.assertNotIn("function triggerClipMerge(", PAGE_SRC)
        self.assertNotIn("function rerenderBothFormats(", PAGE_SRC)
        self.assertNotIn("function pollRenderBothStatus(", PAGE_SRC)
        self.assertNotIn("function renderRenderBothStatus(", PAGE_SRC)

    def test_combined_flow_functions(self):
        # Issue 272: the combined flow lives in designRenderMerge —
        # deterministic design, then both formats in parallel.
        self.assertIn("function designRenderMerge(", PAGE_SRC)
        self.assertIn("function triggerRenderBoth(", PAGE_SRC)
        self.assertIn("function awaitDesignGroup(", PAGE_SRC)
        self.assertIn("function awaitRenderBothGroup(", PAGE_SRC)
        self.assertEqual(PAGE_SRC.count('onclick="designRenderMerge()"'), 1)
        flow = PAGE_SRC.split("async function designRenderMerge", 1)[1][:3000]
        self.assertIn("design_artifacts", flow)
        self.assertIn("rerender", flow)
        self.assertIn("awaitDesignGroup", flow)
        self.assertIn("triggerRenderBoth", flow)

    def test_per_format_progress_ui(self):
        self.assertIn("function setRenderBothFormatProgress(", PAGE_SRC)
        self.assertIn("parallel threads", PAGE_SRC)
        self.assertIn("Horizontal", PAGE_SRC)


class TestIssue271ParallelWorker(unittest.TestCase):
    def test_one_thread_per_format(self):
        body = SERVER_SRC.split("def _h2_run_render_both", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("def _run_one_format", body)
        self.assertIn("threading.Thread", body)
        self.assertIn(".join()", body)
        self.assertNotIn("Runs the requested formats sequentially", body)

    def test_bytes_recorded(self):
        body = SERVER_SRC.split("def _h2_run_render_both", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('j["bytes"]', body)
        self.assertIn("segment_bytes=", SERVER_SRC)
        self.assertIn("vertical_bytes=", SERVER_SRC)


class TestIssue271SizesNode(unittest.TestCase):
    def _run_node(self, script):
        proc = subprocess.run(["node", "-e", script], capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, "node failed: " + proc.stderr.decode("utf-8", "replace")[:300])
        return json.loads(proc.stdout.decode("utf-8"))

    def _harness(self):
        return r"""
function extractFn(name) {
    const start = html.indexOf('function ' + name + '(');
    const idx = start;
    if (idx === -1) throw new Error('Missing function ' + name);
    let depth = 0, i = html.indexOf('{', idx);
    for (; i < html.length; i++) {
        if (html[i] === '{') depth++;
        else if (html[i] === '}') {
            depth--;
            if (depth === 0) return html.slice(idx, i + 1);
        }
    }
    throw new Error('Unclosed ' + name);
}
function mkEl() { return { textContent: '', innerHTML: '', disabled: false, title: '', style: {}, _attrs: {}, getAttribute(k){ return (k in this._attrs) ? this._attrs[k] : null; }, setAttribute(k,v){ this._attrs[k]=v; }, removeAttribute(k){ delete this._attrs[k]; }, load(){}, pause(){} }; }
const els = {};
function getEl(id) { if (!els[id]) els[id] = mkEl(); return els[id]; }
const document = { getElementById: (id) => getEl(id), fullscreenElement: null, exitFullscreen(){} };
const window = { lfPubVert: {}, lfLastMergeStatus: {}, lfLastRenderBothMessage: '' };
// Issue 273: refreshVerticalPlayer is per-clip isolated (reads the active clip).
let lfActiveClipNum = 1;
function normClipNum(v) { return Number(v); }
function escapeHtml(s) { return String(s || ''); }
function showToast(s) {}
eval(extractFn('fmtBytesMB'));
eval(extractFn('refreshVerticalPlayer'));
eval(extractFn('renderBothMessageHtml'));
const out = {};
refreshVerticalPlayer('252', 1, { vertical_status: 'vertical_done', vertical_path: 'x/252-1-vertical.mp4', vertical_duration: 167.23, vertical_bytes: 14915493, vertical_message: '' });
out.panel = getEl('lf-vertical-state').textContent;
out.pubEnabled = (getEl('btn-publish-vertical').disabled === false);
const rb = renderBothMessageHtml('252', 1, { vertical_status: 'vertical_done', segment_path: 'h/252-1-segment.mp4', segment_duration: 167.23, segment_bytes: 90000000, vertical_path: 'x/252-1-vertical.mp4', vertical_duration: 167.23, vertical_bytes: 14915493 });
out.msg = rb.text;
const checks = {
    panelSize: out.panel.indexOf('167.23s') !== -1 && out.panel.indexOf('14.22MB') !== -1 && out.panel.indexOf('1080x1920') !== -1,
    pubEnabled: out.pubEnabled === true,
    msgH: out.msg.indexOf('1920x1080') !== -1 && out.msg.indexOf('85.83MB') !== -1,
    msgV: out.msg.indexOf('1080x1920') !== -1 && out.msg.indexOf('14.22MB') !== -1
};
console.log(JSON.stringify(checks));
"""

    def test_sizes_in_message_and_panel(self):
        script = "const html = require('fs').readFileSync(%s, 'utf8');\n" % json.dumps(str(REPO_ROOT / "ddma" / "beats.html")) + self._harness()
        checks = self._run_node(script)
        for name, ok in checks.items():
            self.assertTrue(ok, "size check failed: %s" % name)


if __name__ == "__main__":
    unittest.main()
