"""Issue 270 — vertical panel moved center -> right pane, fullscreen icon,
Publish vertical (Cutroom Publish semantics, click-only) + button states.

Pins: curator /publish-vertical is locked-gated, hub-first, never renders,
never touches manifest/carousel, returns URL + commit; Beats forwarder is
POST-only, validated, click-only (no render/merge/assemble path calls it);
the page has no center vertical panel; the right pane has the video +
dotted fullscreen icon + Publish vertical with explicit disabled reasons,
publishing state, re-click guard, persistent copyable message.
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import beats_server as B  # noqa: E402

CURATOR_SRC = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(encoding="utf-8")
SERVER_SRC = (REPO_ROOT / "ddma" / "beats_server.py").read_text(encoding="utf-8")
PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")


def _route_bodies(src, prefix="if path == "):
    out = {}
    parts = re.split(r'\n        if path == "', src)
    for part in parts[1:]:
        m = re.match(r'(/api/[^"]+)"', part)
        if not m:
            continue
        body = part.split('\n        if path == "', 1)[0]
        out[m.group(1)] = body
    return out


def _curator_publish_vertical_block():
    start = CURATOR_SRC.find("parsed_url.path == '/publish-vertical'")
    assert start != -1, "curator /publish-vertical route missing"
    end = CURATOR_SRC.find("parsed_url.path == '/open-storyboard-in-editor'", start)
    assert end != -1
    return CURATOR_SRC[start:end]


class TestIssue270CuratorEndpoint(unittest.TestCase):
    def test_route_exists(self):
        self.assertIn("parsed_url.path == '/publish-vertical'", CURATOR_SRC)

    def test_locked_gated(self):
        block = _curator_publish_vertical_block()
        self.assertIn("is unlocked. Lock clip before publishing vertical", block)
        self.assertIn("403", block)

    def test_never_renders_or_substitutes(self):
        block = _curator_publish_vertical_block()
        self.assertNotIn("compile-clip", block)
        self.assertNotIn("compile_clip", block)
        self.assertIn("publish never renders", block)

    def test_horizontal_listing_untouched(self):
        # Issue 283: publish-vertical now rebuilds the player manifest +
        # episode page block (vertical-first pickup) in the same commit, but
        # the HORIZONTAL carousel regen stays out of the vertical path.
        block = _curator_publish_vertical_block()
        self.assertNotIn("availableClips", block)
        self.assertNotIn("regenerate_episodes_manifest", block)
        self.assertIn("carousel_sync", block)
        self.assertIn("write_player_manifest", block)
        self.assertIn("sync_episode_carousel", block)
        self.assertIn("rel_manifest", block)
        self.assertIn("rel_page", block)
        self.assertIn("vertical_published", block)
        self.assertIn("vertical_published_url", block)

    def test_returns_url_and_commit(self):
        block = _curator_publish_vertical_block()
        self.assertIn('"commit"', block)
        self.assertIn("rev-parse", block)
        self.assertIn('"already_published"', block)

    def test_hub_first_resolve(self):
        block = _curator_publish_vertical_block()
        self.assertIn("working_asset_hub_path", block)
        hub_pos = block.find("hub_vert")
        local_pos = block.find("local_vert")
        first_use = block.find("resolved_file = hub_vert")
        self.assertTrue(0 < hub_pos < first_use)
        self.assertIn("resolved_file = local_vert", block)


class TestIssue270BeatsForwarder(unittest.TestCase):
    def test_forwarder_in_do_post(self):
        post = SERVER_SRC.split("def do_POST", 1)[1]
        self.assertIn('path == "/api/beats/publish_vertical"', post)
        get = SERVER_SRC.split("def do_GET", 1)[1].split("def do_POST", 1)[0]
        self.assertNotIn("publish_vertical", get)

    def test_forwarder_targets_curator_publish_vertical(self):
        bodies = _route_bodies(SERVER_SRC)
        self.assertIn("/api/beats/publish_vertical", bodies)
        self.assertIn("/publish-vertical", bodies["/api/beats/publish_vertical"])

    def test_no_auto_publish_from_render_merge_assemble(self):
        bodies = _route_bodies(SERVER_SRC)
        for route in ("/api/beats/render_both", "/api/beats/merge_clip",
                      "/api/beats/design_artifacts", "/api/beats/manim_retrigger",
                      "/api/beats/composite_retrigger"):
            if route in bodies:
                self.assertNotIn("publish_vertical", bodies[route],
                                 "auto-publish leak in %s" % route)
        worker = SERVER_SRC.split("def _h2_run_render_both", 1)[1].split("\ndef ", 1)[0]
        self.assertNotIn("publish_vertical", worker)

    def test_live_validation_before_curator(self):
        import threading
        from http.server import ThreadingHTTPServer
        import urllib.request
        import urllib.error
        srv = ThreadingHTTPServer(("127.0.0.1", 0), B.BeatsHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        try:
            def post(body):
                req = urllib.request.Request(
                    "http://127.0.0.1:%d/api/beats/publish_vertical" % port,
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=15) as r:
                        return r.status, r.headers.get("Content-Type", ""), r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.headers.get("Content-Type", ""), e.read()
            for bad in ({}, {"ep": "252"}, {"ep": "252", "clip_num": "x"}):
                status, ctype, raw = post(bad)
                self.assertEqual(status, 400, bad)
                self.assertIn("application/json", ctype)
                self.assertFalse(json.loads(raw.decode("utf-8")).get("success", True))
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=10)


class TestIssue270ClientPanel(unittest.TestCase):
    def test_center_panel_gone(self):
        self.assertNotIn("lf-vertical-panel", PAGE_SRC)
        self.assertNotIn("Vertical 9:16 (Shorts)", PAGE_SRC)

    def test_right_pane_vertical_section(self):
        # Issue 271 supersedes the 270 placement: the vertical section is
        # a separate static card (lf-vertical-card), not configurator HTML.
        for token in ("lf-vertical-card", "lf-studio-vertical-player",
                      "btn-publish-vertical",
                      "toggleVerticalFullscreen", "triggerPublishVertical",
                      "lf-publish-vertical-message", "lf-publish-vertical-progress",
                      "copyPublishVerticalMessage", "lf-vertical-state",
                      "lf-vertical-note"):
            self.assertIn(token, PAGE_SRC, token)
        self.assertLess(PAGE_SRC.find('id="lf-vertical-card"'),
                        PAGE_SRC.find("cfgContainer.innerHTML ="))
        cfg_html = PAGE_SRC.split("cfgContainer.innerHTML =", 1)[1].split("renderConfiguratorSlot();", 1)[0]
        self.assertNotIn("lf-studio-vertical-player", cfg_html)
        self.assertNotIn("btn-publish-vertical", cfg_html)

    def test_fullscreen_icon_dotted_overlay(self):
        self.assertIn("&#x26F6;", PAGE_SRC)
        self.assertIn("1px dotted #fff", PAGE_SRC)
        self.assertIn("toggleVerticalFullscreen", PAGE_SRC)

    def test_vertical_video_keeps_native_controls(self):
        m = re.search(r'<video id="lf-studio-vertical-player"[^>]*>', PAGE_SRC)
        self.assertIsNotNone(m)
        self.assertIn("controls", m.group(0))

    def test_publish_button_default_disabled(self):
        m = re.search(r'<button[^>]*id="btn-publish-vertical"[^>]*>', PAGE_SRC)
        self.assertIsNotNone(m)
        self.assertIn("disabled", m.group(0))

    def test_publish_click_only(self):
        self.assertEqual(PAGE_SRC.count('onclick="triggerPublishVertical()"'), 1)
        fetch_sites = [m.start() for m in re.finditer("publish_vertical", PAGE_SRC)]
        self.assertTrue(fetch_sites)
        fn_start = PAGE_SRC.find("async function triggerPublishVertical")
        self.assertNotEqual(fn_start, -1)
        for pos in fetch_sites:
            if "async function triggerPublishVertical" in PAGE_SRC[max(0, pos - 200):pos]:
                continue
            self.assertTrue(fn_start < pos < fn_start + 4000,
                            "publish_vertical fetch outside triggerPublishVertical")


class TestIssue270NodeStates(unittest.TestCase):
    def _run_node(self, script):
        proc = subprocess.run(["node", "-e", script], capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, "node failed: " + proc.stderr.decode("utf-8", "replace")[:500])
        return json.loads(proc.stdout.decode("utf-8"))

    def test_refresh_states_and_fullscreen(self):
        harness = r"""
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
const window = { lfPubVert: {}, lfLastMergeStatus: {} };
// Issue 273: refreshVerticalPlayer is per-clip isolated (reads the active clip).
let lfActiveClipNum = 1;
function normClipNum(v) { return Number(v); }
function escapeHtml(s) { return String(s || ''); }
function showToast(s) {}
eval(extractFn('fmtBytesMB'));
eval(extractFn('refreshVerticalPlayer'));
eval(extractFn('toggleVerticalFullscreen'));
const out = {};
function snap(tag) {
    const st = getEl('lf-vertical-state'), pub = getEl('btn-publish-vertical'), vid = getEl('lf-studio-vertical-player');
    out[tag] = { state: st.textContent, pubDisabled: pub.disabled, pubTitle: pub.title, src: vid.getAttribute('src') };
}
refreshVerticalPlayer('252', 1, { vertical_status: 'vertical_done', vertical_path: 'x/252-1-vertical.mp4', vertical_duration: 167.233, vertical_message: '' });
snap('done');
refreshVerticalPlayer('252', 1, { vertical_status: 'vertical_failed', vertical_error: 'boom' });
snap('failed');
refreshVerticalPlayer('252', 1, { vertical_status: 'vertical_rendering', vertical_progress: 42, vertical_message: '' });
snap('rendering');
refreshVerticalPlayer('252', 1, { vertical_status: 'vertical_waiting', vertical_message: '' });
snap('waiting');
refreshVerticalPlayer('252', 1, null);
snap('absent');
const v = getEl('lf-studio-vertical-player'); v.requestFullscreen = function(){ this._fs = true; };
toggleVerticalFullscreen();
out.fs = (v._fs === true);
const checks = {
    done: out.done.state.indexOf('Vertical 1080x1920') !== -1 && out.done.state.indexOf('252-1-vertical.mp4') !== -1 && out.done.state.indexOf('167.23s') !== -1 && out.done.pubDisabled === false && out.done.src !== null,
    failed: out.failed.state.indexOf('Failed:') !== -1 && out.failed.pubDisabled === true,
    rendering: out.rendering.state.indexOf('Rendering vertical') !== -1 && out.rendering.state.indexOf('42%') !== -1 && out.rendering.pubDisabled === true,
    waiting: out.waiting.state.indexOf('Waiting for Mosaic') !== -1 && out.waiting.pubDisabled === true,
    absent: out.absent.state.indexOf('No vertical render yet') !== -1 && out.absent.pubDisabled === true,
    fs: out.fs === true
};
console.log(JSON.stringify(checks));
""".replace("__BEATS_HTML__", json.dumps(str(REPO_ROOT / "ddma" / "beats.html")))
        script = "const html = require('fs').readFileSync(%s, 'utf8');\n" % json.dumps(str(REPO_ROOT / "ddma" / "beats.html")) + harness
        checks = self._run_node(script)
        for name, ok in checks.items():
            self.assertTrue(ok, "node state check failed: %s" % name)


if __name__ == "__main__":
    unittest.main()
