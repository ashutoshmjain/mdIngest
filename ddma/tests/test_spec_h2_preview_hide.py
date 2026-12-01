"""Tests for Spec H2 XXX (Issue 164): Preview selection + Hide flag.

Preview is a client-side playlist over the merged segments served by
/api/beats/clip_media (no ffmpeg, no preview file, no new endpoint).
Hide is a persistent per-clip flag ("hide_from_longform" on the plan clip
dict): Assemble Master skips hidden clips, and the refuse rule counts only
non-hidden unmerged clips. Footer numbering is unchanged (segments are
baked at merge time).
"""
import sys
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))

import spec_h2_composite_assembler as H2


class TestClipHiddenFlag(unittest.TestCase):
    def test_default_visible(self):
        self.assertFalse(H2.clip_hidden_from_longform({}))
        self.assertFalse(H2.clip_hidden_from_longform(None))
        self.assertFalse(H2.clip_hidden_from_longform({"num": 3}))
        self.assertFalse(H2.clip_hidden_from_longform({"hide_from_longform": False}))

    def test_hidden_true(self):
        self.assertTrue(H2.clip_hidden_from_longform({"num": 3, "hide_from_longform": True}))


class TestAssembleSkipsHidden(unittest.TestCase):
    """Hide + assemble-skip against real ffmpeg fixtures (temp dirs only)."""

    @staticmethod
    def _make_test_media(fake_ddma: Path, fake_hub: Path, ep: str = "250"):
        import subprocess
        assets = fake_ddma / "assets"
        clips_dir = fake_ddma / "clips"
        sb_dir = fake_ddma / "projects" / f"episode_{ep}" / "storyboards"
        runs_dir = fake_hub / "episodes" / ep
        hub_video = fake_hub / "video"
        for d in (assets, clips_dir, sb_dir, runs_dir, hub_video):
            d.mkdir(parents=True, exist_ok=True)
        chrome = assets / f"chrome_{ep}.png"
        strip = assets / f"strip_{ep}.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
             "-i", "color=c=black:s=1920x1080:d=0.1", "-frames:v", "1", str(chrome)],
            check=True,
        )
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
             "-i", "color=c=0x112233:s=1920x170:r=24:d=1.0",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(strip)],
            check=True,
        )
        return chrome, strip, clips_dir, sb_dir, runs_dir, hub_video

    @staticmethod
    def _make_manim_mp4(dest: Path, color: str = "0x000000", duration: float = 2.0):
        import subprocess
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
             "-i", f"color=c={color}:s=740x740:r=24:d={duration:.2f}",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(dest)],
            check=True,
        )

    @staticmethod
    def _make_mosaic_run_mp4(dest: Path, duration: float = 2.40, freq: int = 440):
        import subprocess
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error",
             "-f", "lavfi", "-i", f"color=c=0x223344:s=1080x1080:r=24:d={duration:.2f}",
             "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:duration={duration:.2f}",
             "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(dest)],
            check=True,
        )

    @staticmethod
    def _probe_media(path: Path):
        import json
        import subprocess
        r = subprocess.run(
            ["ffprobe", "-v", "error",
             "-show_entries", "format=duration:stream=codec_type,width,height,duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, check=True,
        )
        info = json.loads(r.stdout or "{}")
        streams = info.get("streams", [])
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        dur = float(info.get("format", {}).get("duration") or v_stream.get("duration") or 0.0)
        return {"width": int(v_stream.get("width") or 0), "duration": dur}

    def _merge_three(self, fake_ddma, fake_hub, clips_dir, runs_dir, plan_clips):
        import beats_server as BS
        BS._h2_load_episode_plan_clips = lambda ep: plan_clips
        durations = {}
        for c in plan_clips:
            n = c["num"]
            self._make_manim_mp4(clips_dir / f"250-{n}-infographic.mp4", duration=1.80)
            self._make_mosaic_run_mp4(runs_dir / f"250-{n}-mosaic-{c['mosaic_run_id']}.mp4",
                                      duration=1.80, freq=400 + n * 40)
            r = BS._h2_merge_clip_after_manim("250", n)
            self.assertEqual(r["status"], "merged")
            durations[n] = r["duration"]
        return durations

    def test_hidden_merged_clip_skipped(self):
        import io
        import json
        import tempfile
        import time
        import beats_server as BS

        with tempfile.TemporaryDirectory() as td:
            old_ddma, old_hub, old_load = BS.DDMA_DIR, BS.DD_HUB_ROOT, BS._h2_load_episode_plan_clips
            try:
                fake_ddma = Path(td) / "ddma"
                fake_hub = Path(td) / "dd_hub"
                BS.DDMA_DIR = fake_ddma
                BS.DD_HUB_ROOT = fake_hub
                _, _, clips_dir, _, runs_dir, _ = self._make_test_media(fake_ddma, fake_hub, "250")
                plan_clips = [
                    {"num": 1, "title": "Part 1", "mosaic_run_id": "run_c1"},
                    {"num": 2, "title": "Part 2", "mosaic_run_id": "run_c2"},
                    {"num": 3, "title": "Part 3", "mosaic_run_id": "run_c3"},
                ]
                (fake_ddma / "projects" / "episode_250" / "plan.json").write_text(
                    json.dumps({"clips": plan_clips}), encoding="utf-8")
                durations = self._merge_three(fake_ddma, fake_hub, clips_dir, runs_dir, plan_clips)

                # Hide clip 2 (merged): assemble must skip it, footer math untouched
                plan_clips[1]["hide_from_longform"] = True
                raw_body = json.dumps({"ep": "250", "sync": True}).encode("utf-8")
                sent = {}
                h = BS.BeatsHandler.__new__(BS.BeatsHandler)
                h.path = "/api/beats/assemble_master"
                h.headers = {"Content-Length": str(len(raw_body))}
                h.rfile = io.BytesIO(raw_body)
                h.send_json = lambda data, status=200, _s=sent: _s.update({"status": status, "data": data})
                h.do_POST()
                self.assertEqual(sent.get("status"), 200, sent)
                self.assertTrue(sent["data"].get("success"))
                self.assertEqual(sent["data"].get("hidden_skipped"), [2])
                self.assertEqual(sent["data"].get("segments_count"), 2)

                master = BS.find_master_video("250")
                self.assertTrue(master.exists())
                m_probe = self._probe_media(master)
                self.assertEqual(m_probe["width"], 1920)
                self.assertAlmostEqual(m_probe["duration"],
                                        durations[1] + durations[3], delta=0.30)

                # Unhide: full 3-clip master again
                plan_clips[1]["hide_from_longform"] = False
                sent2 = {}
                h2 = BS.BeatsHandler.__new__(BS.BeatsHandler)
                h2.path = "/api/beats/assemble_master"
                h2.headers = {"Content-Length": str(len(raw_body))}
                h2.rfile = io.BytesIO(raw_body)
                h2.send_json = lambda data, status=200, _s=sent2: _s.update({"status": status, "data": data})
                h2.do_POST()
                self.assertEqual(sent2.get("status"), 200, sent2)
                self.assertEqual(sent2["data"].get("hidden_skipped"), [])
                m2 = self._probe_media(BS.find_master_video("250"))
                self.assertAlmostEqual(m2["duration"],
                                        durations[1] + durations[2] + durations[3], delta=0.30)
            finally:
                BS.DDMA_DIR = old_ddma
                BS.DD_HUB_ROOT = old_hub
                BS._h2_load_episode_plan_clips = old_load

    def test_refuse_counts_only_non_hidden_unmerged(self):
        import io
        import json
        import tempfile
        import time
        import beats_server as BS

        with tempfile.TemporaryDirectory() as td:
            old_ddma, old_hub, old_load = BS.DDMA_DIR, BS.DD_HUB_ROOT, BS._h2_load_episode_plan_clips
            try:
                fake_ddma = Path(td) / "ddma"
                fake_hub = Path(td) / "dd_hub"
                BS.DDMA_DIR = fake_ddma
                BS.DD_HUB_ROOT = fake_hub
                _, _, clips_dir, _, runs_dir, _ = self._make_test_media(fake_ddma, fake_hub, "250")
                plan_clips = [
                    {"num": 1, "title": "Part 1", "mosaic_run_id": "run_c1"},
                    {"num": 2, "title": "Part 2", "mosaic_run_id": "run_c2"},
                    {"num": 3, "title": "Part 3"},
                ]
                (fake_ddma / "projects" / "episode_250" / "plan.json").write_text(
                    json.dumps({"clips": plan_clips}), encoding="utf-8")
                BS._h2_load_episode_plan_clips = lambda ep: plan_clips
                for n in (1, 2):
                    self._make_manim_mp4(clips_dir / f"250-{n}-infographic.mp4", duration=1.80)
                    self._make_mosaic_run_mp4(
                        runs_dir / f"250-{n}-mosaic-run_c{n}.mp4", duration=1.80, freq=400)
                    self.assertEqual(BS._h2_merge_clip_after_manim("250", n)["status"], "merged")

                def post_assemble(payload):
                    raw = json.dumps(payload).encode("utf-8")
                    sent = {}
                    h = BS.BeatsHandler.__new__(BS.BeatsHandler)
                    h.path = "/api/beats/assemble_master"
                    h.headers = {"Content-Length": str(len(raw))}
                    h.rfile = io.BytesIO(raw)
                    h.send_json = lambda data, status=200, _s=sent: _s.update({"status": status, "data": data})
                    h.do_POST()
                    return sent

                # Clip 3 unmerged, not hidden -> refuse names only Part 3
                refused = post_assemble({"ep": "250"})
                self.assertEqual(refused.get("status"), 409)
                missing = refused["data"].get("missing_clips", [])
                self.assertEqual([m["clip"] for m in missing], [3])

                # Hide a merged clip too: still names only Part 3, reports the skip
                plan_clips[0]["hide_from_longform"] = True
                refused2 = post_assemble({"ep": "250"})
                self.assertEqual(refused2.get("status"), 409)
                self.assertEqual([m["clip"] for m in refused2["data"].get("missing_clips", [])], [3])
                self.assertEqual(refused2["data"].get("hidden_skipped"), [1])

                # Hide clip 3 as well: all unmerged are hidden -> proceeds with clip 2 only
                plan_clips[2]["hide_from_longform"] = True
                ok_sent = post_assemble({"ep": "250", "sync": True})
                self.assertEqual(ok_sent.get("status"), 200, ok_sent)
                self.assertEqual(ok_sent["data"].get("hidden_skipped"), [1, 3])
                self.assertEqual(ok_sent["data"].get("segments_count"), 1)
            finally:
                BS.DDMA_DIR = old_ddma
                BS.DD_HUB_ROOT = old_hub
                BS._h2_load_episode_plan_clips = old_load

    def test_all_hidden_refuses(self):
        import tempfile
        plan_clips = [
            {"num": 1, "title": "Part 1", "hide_from_longform": True},
            {"num": 2, "title": "Part 2", "hide_from_longform": True},
        ]
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(RuntimeError) as ctx:
                H2.assemble_episode_master_from_segments(
                    "250", plan_clips, Path(td) / "ddma", Path(td) / "dd_hub")
            self.assertEqual(getattr(ctx.exception, "missing_clips", None), [])

    def test_set_clip_hidden_endpoint(self):
        import io
        import json
        import tempfile
        import beats_server as BS

        with tempfile.TemporaryDirectory() as td:
            old_ddma, old_hub = BS.DDMA_DIR, BS.DD_HUB_ROOT
            try:
                fake_ddma = Path(td) / "ddma"
                BS.DDMA_DIR = fake_ddma
                BS.DD_HUB_ROOT = Path(td) / "dd_hub"
                plan_path = fake_ddma / "projects" / "episode_250" / "plan.json"
                plan_path.parent.mkdir(parents=True, exist_ok=True)
                plan_clips = [
                    {"num": 1, "title": "Part 1"},
                    {"num": 2, "title": "Part 2"},
                ]
                plan_path.write_text(json.dumps(plan_clips, indent=4), encoding="utf-8")

                def post_hide(clip_num, hidden):
                    raw = json.dumps({"ep": "250", "clip_num": clip_num, "hidden": hidden}).encode("utf-8")
                    sent = {}
                    h = BS.BeatsHandler.__new__(BS.BeatsHandler)
                    h.path = "/api/beats/set_clip_hidden"
                    h.headers = {"Content-Length": str(len(raw))}
                    h.rfile = io.BytesIO(raw)
                    h.send_json = lambda data, status=200, _s=sent: _s.update({"status": status, "data": data})
                    h.do_POST()
                    return sent

                r1 = post_hide(1, True)
                self.assertEqual(r1.get("status"), 200, r1)
                self.assertTrue(r1["data"].get("hidden"))
                saved = json.loads(plan_path.read_text(encoding="utf-8"))
                self.assertTrue(saved[0]["hide_from_longform"])
                self.assertNotIn("hide_from_longform", saved[1])

                r2 = post_hide(1, False)
                self.assertEqual(r2.get("status"), 200, r2)
                self.assertFalse(r2["data"].get("hidden"))

                r3 = post_hide(99, True)
                self.assertEqual(r3.get("status"), 404)
                self.assertFalse(r3["data"].get("success"))
            finally:
                BS.DDMA_DIR = old_ddma
                BS.DD_HUB_ROOT = old_hub

    def test_merge_status_reports_hidden(self):
        import json
        import tempfile
        import beats_server as BS

        with tempfile.TemporaryDirectory() as td:
            old_ddma, old_hub, old_load = BS.DDMA_DIR, BS.DD_HUB_ROOT, BS._h2_load_episode_plan_clips
            try:
                fake_ddma = Path(td) / "ddma"
                fake_hub = Path(td) / "dd_hub"
                BS.DDMA_DIR = fake_ddma
                BS.DD_HUB_ROOT = fake_hub
                plan_clips = [{"num": 1, "title": "Part 1", "hide_from_longform": True}]
                (fake_ddma / "projects" / "episode_250").mkdir(parents=True, exist_ok=True)
                (fake_ddma / "projects" / "episode_250" / "plan.json").write_text(
                    json.dumps({"clips": plan_clips}), encoding="utf-8")
                sb_dir = fake_ddma / "projects" / "episode_250" / "storyboards"
                sb_dir.mkdir(parents=True, exist_ok=True)
                (sb_dir / "clip_1_storyboard.json").write_text(
                    json.dumps({"clip_num": 1, "design": {"kind": "anchor"}}), encoding="utf-8")
                BS._h2_load_episode_plan_clips = lambda ep: plan_clips

                sent = {}
                h = BS.BeatsHandler.__new__(BS.BeatsHandler)
                h.path = "/api/beats/storyboard?ep=250&clip_num=1&auto_merge=0"
                h.send_json = lambda data, status=200, _s=sent: _s.update({"status": status, "data": data})
                h.do_GET()
                self.assertEqual(sent.get("status"), 200, sent)
                self.assertTrue(sent["data"]["merge_status"]["hidden"])
            finally:
                BS.DDMA_DIR = old_ddma
                BS.DD_HUB_ROOT = old_hub
                BS._h2_load_episode_plan_clips = old_load


class TestPreviewHideHtml(unittest.TestCase):
    def test_layout_and_handlers(self):
        beats_html = (Path(__file__).resolve().parent.parent / "beats.html").read_text(encoding="utf-8")
        # One Assemble Master button, living in the left pane above the clip list
        self.assertEqual(beats_html.count('id="btn-assemble-master"'), 1)
        self.assertLess(beats_html.index('id="btn-assemble-master"'),
                        beats_html.index('id="lf-chapter-strip"'))
        # Preview launcher + queue machinery
        self.assertIn('id="btn-preview-selection"', beats_html)
        self.assertIn('startPreview()', beats_html)
        self.assertIn('togglePreviewSelection(', beats_html)
        self.assertIn("addEventListener('ended', onLfPreviewEnded)", beats_html)
        self.assertIn('stopPreview()', beats_html)
        # Hide eye per row: a real inline SVG graphic, never a character or emoji
        self.assertIn('toggleClipHidden(', beats_html)
        self.assertIn('eyeOpenSvg165', beats_html)
        self.assertIn('eyeClosedSvg165', beats_html)
        self.assertIn('<svg width="20" height="14" viewBox="0 0 24 16"', beats_html)
        self.assertNotIn('u0001f441', beats_html)
        self.assertNotIn('u0001f6ab', beats_html)
        self.assertIn('set_clip_hidden', beats_html)
        self.assertIn('Hidden</span>', beats_html)
        # Play Clip / Play Full toggle stays in the central pane
        self.assertIn('id="btn-playback-mode-clip"', beats_html)
        self.assertIn('id="btn-playback-mode-master"', beats_html)
        # Checkbox is the only selection mechanism — no shift+click anywhere
        self.assertNotIn('shiftKey', beats_html)
        # Disabled-until-merged hint for unmerged clips
        self.assertIn('Not merged yet', beats_html)

    def test_preview_selection_order_node(self):
        import shutil
        import subprocess
        import tempfile
        if shutil.which("node") is None:
            self.skipTest("node not available")
        beats_html = (Path(__file__).resolve().parent.parent / "beats.html").read_text(encoding="utf-8")
        script = r"""
const fs = require('fs');
const html = fs.readFileSync("__BEATS_HTML__", 'utf8');
function extractFn(name) {
    const start = html.indexOf('function ' + name + '(');
    const asyncStart = html.indexOf('async function ' + name + '(');
    const idx = (asyncStart !== -1 && (start === -1 || asyncStart < start)) ? asyncStart : start;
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
let lfPreviewEp = null;
let lfPreviewSel = new Set();
let lfMergeState = {0:{merged:true},1:{merged:true},2:{merged:true},3:{merged:true},4:{merged:true},5:{merged:true},6:{merged:true},7:{merged:false}};
const toasts = [];
function beatsEpisode() { return '250'; }
function normClipNum(v) { const n = (typeof v === 'number') ? v : parseInt(v, 10); return (typeof n === 'number' && !Number.isNaN(n)) ? n : 1; }
function showToast(m) { toasts.push(String(m)); }
function renderLfChapterStrip() {}
function updatePreviewButton() {}
const document = { getElementById: (id) => null };
eval(extractFn('lfPreviewSelection'));
eval(extractFn('togglePreviewSelection'));
eval(extractFn('clearPreviewSelection'));
eval(extractFn('previewSelectionSorted'));
eval(extractFn('stopPreview'));
eval(extractFn('onLfPreviewEnded'));
eval(extractFn('renderPreviewStatus'));
// init selection state for ep 250 AFTER eval (first lfPreviewSelection call resets on ep change)
lfPreviewEp = '250';
lfMergeState = {0:{merged:true},1:{merged:true},2:{merged:true},3:{merged:true},4:{merged:true},5:{merged:true},6:{merged:true},7:{merged:false}};
// check out of order -> plays ascending
togglePreviewSelection(6, true);
togglePreviewSelection(2, true);
togglePreviewSelection(4, true);
const order = previewSelectionSorted();
// unmerged clip cannot be selected
togglePreviewSelection(7, true);
const afterUnmerged = previewSelectionSorted();
const refusedToast = toasts.some(t => t.indexOf('not merged yet') !== -1);
// uncheck removes
togglePreviewSelection(2, false);
const afterUncheck = previewSelectionSorted();
clearPreviewSelection();
const afterClear = previewSelectionSorted();
// stop control + status line while previewing clip 4 of [4, 6]
let lfPreviewActive = true;
let lfPreviewQueue = [4, 6];
let lfPreviewIdx = 0;
let lfTimelineIndex = null;
const statusEl = { style: {}, innerText: '' };
const stopEl = { style: {} };
const previewBtn = { style: {}, disabled: false, innerHTML: '' };
const selLine = { innerHTML: '' };
document.getElementById = (id) => {
    if (id === 'lf-preview-status') return statusEl;
    if (id === 'btn-stop-preview') return stopEl;
    if (id === 'btn-preview-selection') return previewBtn;
    if (id === 'lf-preview-sel-line') return selLine;
    return null;
};
let played = [];
playPreviewClip = async (cNum) => { played.push(cNum); };
renderPreviewStatus();
const statusDuring = statusEl.innerText;
const stopVisible = stopEl.style.display;
onLfPreviewEnded();
const idxAfterFirst = lfPreviewIdx;
onLfPreviewEnded();
const activeAfterEnd = lfPreviewActive;
const queueAfterEnd = lfPreviewQueue.slice();
const finishedToast = toasts.some(t => t.indexOf('Preview finished') !== -1);
console.log(JSON.stringify({ order, afterUnmerged, refusedToast, afterUncheck, afterClear, statusDuring, stopVisible, played, idxAfterFirst, activeAfterEnd, queueAfterEnd, finishedToast }));
""".replace("__BEATS_HTML__", (Path(__file__).resolve().parent.parent / "beats.html").as_posix())
        with tempfile.TemporaryDirectory() as td:
            js_path = Path(td) / "sel_test.js"
            js_path.write_text(script, encoding="utf-8")
            r = subprocess.run(["node", str(js_path)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        import json
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["order"], [2, 4, 6])
        self.assertEqual(out["afterUnmerged"], [2, 4, 6])
        self.assertTrue(out["refusedToast"])
        self.assertEqual(out["afterUncheck"], [4, 6])
        self.assertEqual(out["afterClear"], [])
        self.assertEqual(out["statusDuring"], "Previewing Part 4: Part 4 (1/2)")
        self.assertEqual(out["stopVisible"], "inline")
        self.assertEqual(out["played"], [6])
        self.assertEqual(out["idxAfterFirst"], 1)
        self.assertFalse(out["activeAfterEnd"])
        self.assertEqual(out["queueAfterEnd"], [])
        self.assertTrue(out["finishedToast"])


if __name__ == "__main__":
    unittest.main()
