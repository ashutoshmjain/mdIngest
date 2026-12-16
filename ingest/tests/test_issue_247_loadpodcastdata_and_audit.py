"""Regression tests for Issue 247 — loadPodcastData undefined audit & DOM execution of Replace/Accept flows."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

INGEST_DIR = Path(__file__).resolve().parent.parent


def _extract_js_function(js: str, fn_name: str) -> str:
    m = re.search(rf'(?:async\s+)?function\s+{re.escape(fn_name)}\s*\([^)]*\)\s*\{{', js)
    if not m:
        raise AssertionError(f"Function {fn_name} not found in cockpit.html")
    start = m.start()
    depth = 0
    i = m.end() - 1
    while i < len(js):
        ch = js[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return js[start : i + 1]
        i += 1
    raise AssertionError(f"Unclosed brace for function {fn_name}")


class TestIssue247LoadPodcastDataAndAudit(unittest.TestCase):
    def test_no_loadPodcastData_and_no_undefined_inline_handlers_in_cockpit(self):
        html = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")
        self.assertNotIn("loadPodcastData", html)

        scripts = re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.DOTALL)
        js = "\n".join(scripts)
        declared = set(re.findall(r'\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(', js))
        declared |= set(re.findall(r'\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=', js))
        declared |= set(re.findall(r'\bwindow\.([A-Za-z_$][\w$]*)\s*=', js))

        # External local scripts loaded by cockpit.html
        for ext_name in ("shared-settings.js", "workspace-link.js", "lightning-widget.js"):
            ext_path = INGEST_DIR / ext_name
            if ext_path.exists():
                ext_js = ext_path.read_text(encoding="utf-8")
                declared |= set(re.findall(r'\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(', ext_js))
                declared |= set(re.findall(r'\bwindow\.([A-Za-z_$][\w$]*)\s*=', ext_js))

        builtins = {
            "if", "for", "while", "switch", "return", "typeof", "alert", "confirm", "prompt",
            "parseInt", "parseFloat", "Number", "String", "Boolean", "encodeURIComponent",
            "decodeURIComponent", "setTimeout", "clearTimeout", "console", "document", "window", "event",
        }
        missing_inline = []
        for attr in re.findall(r'\bon(?:click|change|input|keydown|keyup|submit|mouseover|mouseout)="([^"]*)"', html):
            for fn in re.findall(r'(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(', attr):
                if fn not in declared and fn not in builtins:
                    missing_inline.append(fn)
        self.assertEqual(missing_inline, [], f"Undefined inline HTML handlers in cockpit.html: {missing_inline}")

    def test_dom_execution_replace_upload_accept_and_refresh_error_distinction(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")

        html = (INGEST_DIR / "cockpit.html").read_text(encoding="utf-8")
        js = "\n".join(re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', html, re.DOTALL))

        fn_names = [
            "escapeHtml",
            "showToast",
            "setPersistentStatusBox",
            "updateSourceAudioButtonStates",
            "formatAuditTime",
            "formatAuditDur",
            "renderPodcastClipAudit",
            "handlePodcastAudioFileSelected",
            "acceptClipAuditAndReseed",
        ]
        extracted = "\n\n".join(_extract_js_function(js, name) for name in fn_names)

        harness = extracted + r"""

// Minimal DOM & globals harness
function makeEl(id) {
    const classes = new Set();
    return {
        id,
        innerText: '',
        innerHTML: '',
        disabled: false,
        style: {},
        classList: {
            add: (...cs) => cs.forEach(c => classes.add(c)),
            remove: (...cs) => cs.forEach(c => classes.delete(c)),
            contains: (c) => classes.has(c),
        },
    };
}
const els = {};
[
    'toast', 'toast-msg', 'transcribe-status-text', 'clip-audit-action-note',
    'btn-upload-audio', 'btn-replace-audio', 'replace-audio-hint',
    'btn-transcribe', 'btn-accept-audit-reseed', 'podcast-clip-audit-card',
    'clip-audit-status-pill', 'clip-audit-alerts', 'clip-audit-summary', 'clip-audit-tbody'
].forEach(id => { els[id] = makeEl(id); });

global.document = { getElementById: (id) => els[id] || null };
let selectedEpisode = { filename: '254.md' };
let currentPodcastData = { has_audio: true, has_transcription: true };
let pendingAudioUploadMode = 'replace';
let lastToastMessage = '';
const consoleErrors = [];
const origErr = console.error;
console.error = (...a) => consoleErrors.push(a.join(' '));

global.FileReader = class {
    readAsDataURL(f) {
        this.result = 'data:audio/mp4;base64,QUFBQQ==';
        if (this.onload) this.onload();
    }
};

let syncCalls = [];
let audioStatusCalls = [];
let forceSyncError = false;

async function syncPodcastStudio(fn) {
    syncCalls.push(fn);
    if (forceSyncError) throw new Error('Simulated refresh failure');
    if (pendingAudioUploadMode === 'replace') {
        currentPodcastData = { has_audio: true, has_transcription: false, clip_audit: null };
    } else {
        currentPodcastData = {
            has_audio: true, has_transcription: true, audit_accepted: true,
            clip_audit: { clips_found: 2, over_limit_count: 0, missing_numbers: [], duplicates: [], out_of_order: [], rows: [], has_issues: false }
        };
    }
    updateSourceAudioButtonStates(currentPodcastData);
    renderPodcastClipAudit(currentPodcastData);
}
async function loadAudioStatus(fn) { audioStatusCalls.push(fn); }

global.fetch = async (url, opts) => {
    if (url === '/api/podcast/replace_audio') {
        return { ok: true, status: 200, json: async () => ({ success: true, message: 'Archived 4 old artifact(s) and imported 254.m4a. Run Transcribe Audio next.' }) };
    }
    if (url === '/api/podcast/accept_audit_and_reseed') {
        return { ok: true, status: 200, json: async () => ({ success: true, message: 'Placed 20 sting(s) and reseeded Cutroom with 20 clip(s).' }) };
    }
    throw new Error('Unexpected URL: ' + url);
};

(async () => {
    // 1. Replace upload -> succeeds, calls syncPodcastStudio (not undefined loadPodcastData!), updates buttons
    await handlePodcastAudioFileSelected({ files: [{ name: 'new_254.m4a' }] });
    if (syncCalls.length !== 1 || syncCalls[0] !== '254.md') throw new Error('syncPodcastStudio not called after replace');
    if (els['btn-replace-audio'].style.display !== 'none') throw new Error('Replace button should be hidden after archive before transcribe');
    if (els['btn-upload-audio'].disabled !== false) throw new Error('Upload button should be enabled');
    if (!els['transcribe-status-text'].innerHTML.includes('Archived 4 old artifact(s)')) throw new Error('Missing persistent success box');
    if (els['toast'].classList.contains('toast-error')) throw new Error('Toast must not be error on replace success');

    // 2. Accept audit -> succeeds, calls syncPodcastStudio, marks Accepted
    pendingAudioUploadMode = 'accept';
    currentPodcastData = { has_audio: true, has_transcription: true };
    await acceptClipAuditAndReseed();
    if (syncCalls.length !== 2) throw new Error('syncPodcastStudio not called after accept');
    if (els['clip-audit-status-pill'].innerText !== 'Accepted') throw new Error('Expected Accepted pill');
    if (!els['clip-audit-action-note'].innerHTML.includes('Placed 20 sting(s)')) throw new Error('Missing accept persistent success box');

    // 3. Upload succeeds but UI refresh throws -> must distinguish upload OK vs refresh failed
    pendingAudioUploadMode = 'replace';
    forceSyncError = true;
    await handlePodcastAudioFileSelected({ files: [{ name: 'new_254.m4a' }] });
    const errText = els['transcribe-status-text'].innerHTML;
    if (!errText.includes('Audio uploaded OK') || !errText.includes('UI refresh failed')) {
        throw new Error('Did not distinguish upload OK from refresh failure: ' + errText);
    }
    if (errText.includes('Audio upload failed')) {
        throw new Error('Falsely reported Audio upload failed when only refresh failed');
    }

    if (consoleErrors.length > 0) throw new Error('Unexpected console errors: ' + consoleErrors.join('; '));
    console.log('ISSUE_247_DOM_HARNESS_OK');
})().catch(e => {
    origErr(e && e.stack ? e.stack : String(e));
    process.exit(1);
});
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(harness)
            tmp_js = tf.name
        try:
            proc = subprocess.run([node, tmp_js], capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, f"DOM harness failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
            self.assertIn("ISSUE_247_DOM_HARNESS_OK", proc.stdout)
        finally:
            os.unlink(tmp_js)


if __name__ == "__main__":
    unittest.main()
