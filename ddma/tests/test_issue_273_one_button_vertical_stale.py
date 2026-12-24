"""Issue 273: one button enables on kind/configurator change without a stored
storyboard (explicit persistent reason when disabled); vertical panel is
per-clip isolated (no stale P1 frame under other clips, absent state hides
the player); stale "press Render Both" text names the one button.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")
SERVER_SRC = (REPO_ROOT / "ddma" / "beats_server.py").read_text(encoding="utf-8")
CURATOR_SRC = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(encoding="utf-8")


def _extract(html_src, names):
    out = []
    for name in names:
        marker = name if "function " in name else "function " + name
        start = html_src.index(marker)
        depth, i = 0, html_src.index("{", start)
        while i < len(html_src):
            if html_src[i] == "{":
                depth += 1
            elif html_src[i] == "}":
                depth -= 1
                if depth == 0:
                    out.append(html_src[start:i + 1])
                    break
            i += 1
        else:
            raise AssertionError("unclosed " + name)
    return "\n".join(out)


GATE_FNS = _extract(PAGE_SRC, [
    "escapeHtml", "elementsMapHasValue", "syncConfiguratorFromDom",
    "collectConfiguratorPayload", "computeOneButtonGate",
    "refreshOneButtonGate", "applyOneButtonGate",
])

VERT_FNS = _extract(PAGE_SRC, [
    "fmtBytesMB", "refreshVerticalPlayer", "resetVerticalPanel",
])

_GATE_HARNESS_HEAD = r"""
let lfActiveClipNum = 0;
let lfConfigState = null;
let lfOneButtonBusy = {};
let lfOneButtonGate = {};
const elements = {};
function getEl(id) {
    if (!elements[id]) {
        elements[id] = {
            id, innerHTML: '', innerText: '', textContent: '', value: '',
            disabled: false, rows: 16, dataset: {},
            style: { setProperty(k, v) { this[k] = v; }, removeProperty(k) { delete this[k]; } },
            classList: { _s: new Set(), add(...c) { c.forEach(x => this._s.add(x)); },
                         remove(...c) { c.forEach(x => this._s.delete(x)); },
                         contains(x) { return this._s.has(x); } },
            _attrs: {},
            getAttribute(k) { return (k in this._attrs) ? this._attrs[k] : null; },
            setAttribute(k, v) { this._attrs[k] = v; },
            removeAttribute(k) { delete this._attrs[k]; },
            load() {}, pause() {}
        };
    }
    return elements[id];
}
const document = { getElementById: getEl };
function normClipNum(v) { return Number(v); }
"""


class TestIssue273GateRecompute(unittest.TestCase):
    def _run_gate(self, script):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        js = _GATE_HARNESS_HEAD + GATE_FNS + "\n" + script
        proc = subprocess.run([node, "-"], input=js_harness(js),
                              capture_output=True, text=True,
                              encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip())

    def _gate_case(self, state, dom):
        setup = "lfConfigState = %s;\n" % json.dumps(state)
        for el_id, val in dom.items():
            setup += "getEl(%s).value = %s;\n" % (json.dumps(el_id), json.dumps(val))
        setup += "console.log(JSON.stringify(computeOneButtonGate()));"
        return self._run_gate(setup)

    def test_stored_storyboard_enables(self):
        out = self._gate_case({"has_storyboard": True, "kind": "anchor",
                               "catalog": [], "toc_items": []}, {})
        self.assertTrue(out["enabled"])
        self.assertEqual(out["reason"], "")

    def test_toc_with_items_enables_without_stored(self):
        # Items live in the DOM box (the page syncs state from the DOM, so
        # the test drives the box the way typing/prefill does).
        out = self._gate_case({"has_storyboard": False, "kind": "toc",
                               "catalog": [], "toc_items": ["a", "b"]},
                              {"lf-cfg-kind": "toc",
                               "lf-cfg-toc-items": "a\nb"})
        self.assertTrue(out["enabled"])
        self.assertIn("fresh", out["reason"])
        self.assertIn("toc", out["reason"])

    def test_toc_without_items_stays_disabled(self):
        out = self._gate_case({"has_storyboard": False, "kind": "toc",
                               "catalog": [], "toc_items": []}, {})
        self.assertFalse(out["enabled"])
        self.assertIn("TOC item", out["reason"])

    def test_anchor_enables_without_stored(self):
        out = self._gate_case({"has_storyboard": False, "kind": "anchor",
                               "catalog": [], "toc_items": []},
                              {"lf-cfg-kind": "anchor"})
        self.assertTrue(out["enabled"])
        self.assertIn("fresh", out["reason"])

    def test_typed_toc_items_in_dom_enable(self):
        # Items typed in the box (not yet synced to state) still count:
        # syncConfiguratorFromDom reads the DOM first.
        out = self._gate_case({"has_storyboard": False, "kind": "toc",
                               "catalog": [], "toc_items": []},
                              {"lf-cfg-kind": "toc",
                               "lf-cfg-toc-items": "first\nsecond"})
        self.assertTrue(out["enabled"])

    def test_formula_without_equation_stays_disabled(self):
        out = self._gate_case({"has_storyboard": False, "kind": "formula",
                               "equation_ref": None, "catalog": [],
                               "toc_items": []},
                              {"lf-cfg-kind": "formula"})
        self.assertFalse(out["enabled"])
        self.assertIn("equation", out["reason"])

    def test_formula_with_catalog_enables(self):
        out = self._gate_case({"has_storyboard": False, "kind": "formula",
                               "equation_ref": 0,
                               "catalog": [{"norm": "a = b"}],
                               "toc_items": []},
                              {"lf-cfg-kind": "formula"})
        self.assertTrue(out["enabled"])

    def test_no_config_state_disables(self):
        out = self._run_gate("lfConfigState = null;\n"
                             "console.log(JSON.stringify(computeOneButtonGate()));")
        self.assertFalse(out["enabled"])

    def test_gate_refresh_hook_in_configurator(self):
        # Every kind/field edit funnels through updateConfiguratorPromptIfClean.
        seg = PAGE_SRC.split("function updateConfiguratorPromptIfClean", 1)[1][:1500]
        self.assertIn("refreshOneButtonGate", seg)
        self.assertIn("function refreshOneButtonGate", PAGE_SRC)

    def test_refresh_restores_button_after_design_lands(self):
        # After a fresh-cast run lands, has_storyboard flips true and the
        # gate recomputes to enabled (no stale disabled reason).
        out = self._run_gate(
            "lfConfigState = {has_storyboard: false, kind: 'toc', catalog: [], toc_items: []};\n"
            "getEl('lf-cfg-kind').value = 'toc';\n"
            "getEl('lf-design-render-merge');\n"
            "getEl('lf-drm-progress');\n"
            "refreshOneButtonGate();\n"
            "const before = lfOneButtonGate[0].enabled;\n"
            "lfConfigState.has_storyboard = true;\n"
            "refreshOneButtonGate();\n"
            "const after = lfOneButtonGate[0].enabled;\n"
            "const btn = getEl('lf-design-render-merge');\n"
            "console.log(JSON.stringify({before: before, after: after, disabled: btn.disabled}));\n")
        self.assertFalse(out["before"])
        self.assertTrue(out["after"])
        self.assertFalse(out["disabled"])


def js_harness(js):
    return js


class TestIssue273VerticalIsolation(unittest.TestCase):
    def _run_vert(self, script):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        head = (_GATE_HARNESS_HEAD
                + "const window = { lfPubVert: {}, lfLastMergeStatus: {} };\n"
                + "function escapeHtml(s) { return String(s || ''); }\n")
        js = head + VERT_FNS + "\n" + script
        proc = subprocess.run([node, "-"], input=js,
                              capture_output=True, text=True,
                              encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip())

    def _snap(self, active, cnum, ms_json, preset_src=None):
        setup = "lfActiveClipNum = %d;\n" % active
        if preset_src is not None:
            setup += ("getEl('lf-studio-vertical-player').setAttribute('src', %s);\n"
                      % json.dumps(preset_src))
            setup += "getEl('lf-studio-vertical-player').style.display = 'block';\n"
            setup += "getEl('lf-vertical-video-wrap').style.display = 'block';\n"
            setup += "getEl('lf-vertical-state').textContent = 'SENTINEL';\n"
        setup += ("refreshVerticalPlayer('253', %d, %s);\n" % (cnum, ms_json))
        setup += ("console.log(JSON.stringify({src: getEl('lf-studio-vertical-player').getAttribute('src'), "
                  "vis: getEl('lf-studio-vertical-player').style.display, "
                  "wrap: getEl('lf-vertical-video-wrap').style.display, "
                  "state: getEl('lf-vertical-state').textContent}));")
        return self._run_vert(setup)

    def test_done_sets_clip_keyed_src_with_buster(self):
        out = self._snap(1, 1, json.dumps({"vertical_status": "vertical_done",
                                           "vertical_path": "x/253-1-vertical.mp4",
                                           "vertical_duration": 134.65,
                                           "vertical_bytes": 14220000,
                                           "vertical_message": ""}))
        self.assertIn("clip_num=1", out["src"])
        self.assertIn("&v=", out["src"])
        self.assertEqual(out["vis"], "block")
        self.assertEqual(out["wrap"], "block")

    def test_other_clip_never_paints(self):
        # A stale P1 response arriving while P0 is active must not touch P0.
        out = self._snap(0, 1, json.dumps({"vertical_status": "vertical_done",
                                           "vertical_path": "x/253-1-vertical.mp4",
                                           "vertical_bytes": 1}),
                         preset_src="/api/beats/vertical_video?ep=253&clip_num=0")
        self.assertEqual(out["src"], "/api/beats/vertical_video?ep=253&clip_num=0")
        self.assertEqual(out["state"], "SENTINEL")

    def test_absent_hides_player_and_names_one_button(self):
        out = self._snap(2, 2, "null",
                         preset_src="/api/beats/vertical_video?ep=253&clip_num=1")
        self.assertIsNone(out["src"])
        self.assertEqual(out["vis"], "none")
        self.assertEqual(out["wrap"], "none")
        self.assertIn("No vertical render yet", out["state"])
        self.assertIn("Design + Render + Merge", out["state"])
        self.assertNotIn("Render Both", out["state"])

    def test_rendering_clears_stale_src(self):
        out = self._snap(3, 3, json.dumps({"vertical_status": "vertical_rendering",
                                           "vertical_progress": 42,
                                           "vertical_message": ""}),
                         preset_src="/api/beats/vertical_video?ep=253&clip_num=1")
        self.assertIsNone(out["src"])
        self.assertEqual(out["vis"], "none")
        self.assertIn("Rendering vertical", out["state"])

    def test_reset_clears_instantly(self):
        out = self._run_vert(
            "lfActiveClipNum = 0;\n"
            "getEl('lf-studio-vertical-player').setAttribute('src', '/api/beats/vertical_video?ep=253&clip_num=1');\n"
            "getEl('lf-studio-vertical-player').style.display = 'block';\n"
            "resetVerticalPanel(0);\n"
            "console.log(JSON.stringify({src: getEl('lf-studio-vertical-player').getAttribute('src'), "
            "vis: getEl('lf-studio-vertical-player').style.display, "
            "state: getEl('lf-vertical-state').textContent}));")
        self.assertIsNone(out["src"])
        self.assertEqual(out["vis"], "none")
        self.assertIn("Loading vertical state", out["state"])

    def test_no_press_render_both_in_page(self):
        self.assertNotIn("press Render Both", PAGE_SRC)
        self.assertNotIn("with Render Both first", PAGE_SRC)
        self.assertIn("press Design + Render + Merge", PAGE_SRC)

    def test_stale_guard_in_panel_and_player(self):
        panel = PAGE_SRC.split("async function renderClipManimPanel", 1)[1][:14000]
        self.assertIn("resetVerticalPanel(cNum)", panel)
        self.assertIn("normClipNum(lfActiveClipNum) !== normClipNum(cNum)", panel)
        player = PAGE_SRC.split("function refreshVerticalPlayer", 1)[1][:1200]
        self.assertIn("normClipNum(lfActiveClipNum) !== normClipNum(cNum)", player)


class TestIssue273ServerMessages(unittest.TestCase):
    def test_rerender_precheck_allows_configurator_design(self):
        seg = SERVER_SRC.split('if _is_rerender:', 1)[1].split(
            "if not targets:", 1)[0]
        self.assertIn("_has_configurator_design", seg)
        self.assertIn('data.get("force_regen")', seg)
        self.assertIn("select a Manim kind in Beats Studio first", seg)
        self.assertNotIn("run Design this clip first", seg)

    def test_vertical_404_names_one_button(self):
        self.assertIn("run Design + Render + Merge first", SERVER_SRC)
        self.assertNotIn("render it with Render Both first", SERVER_SRC)

    def test_curator_refusal_names_kind_picker(self):
        self.assertIn("select a Manim kind in Beats Studio first", CURATOR_SRC)
        self.assertNotIn("run Design this clip first", CURATOR_SRC)


if __name__ == "__main__":
    unittest.main()
