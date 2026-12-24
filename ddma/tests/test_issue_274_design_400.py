"""Issue 274 — one-button pipeline failed "design HTTP 400".

Root causes: (1) the live Beats server ran pre-273 code whose rerender
pre-check refused kind/force_regen payloads without a stored storyboard;
(2) the client discarded the server's error body ("design HTTP " + status).

Pins: designPostError names the server reason (JSON error, non-JSON text,
empty body); the design-POST branch uses it; the live pre-check accepts a
kind-carrying fresh cast without a storyboard (404 no-such-clip, no job
queued) and refuses a bare rerender with the kind-picker message.
"""
import json
import shutil
import subprocess
import sys
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import beats_server as B  # noqa: E402

PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")


def _extract(name):
    marker = name if name.startswith("async ") else "function " + name
    start = PAGE_SRC.index(marker)
    depth, i = 0, PAGE_SRC.index("{", start)
    while i < len(PAGE_SRC):
        if PAGE_SRC[i] == "{":
            depth += 1
        elif PAGE_SRC[i] == "}":
            depth -= 1
            if depth == 0:
                return PAGE_SRC[start:i + 1]
        i += 1
    raise AssertionError("unclosed " + name)


DESIGN_POST_ERROR_SRC = _extract("async function designPostError")


class TestIssue274DesignPostError(unittest.TestCase):
    def _run(self, script):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        js = DESIGN_POST_ERROR_SRC + "\n" + script
        proc = subprocess.run([node, "-"], input=js,
                              capture_output=True, text=True,
                              encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip())

    def _err_case(self, status, ctype, body_fn):
        return self._run(
            "const res = { status: %d, headers: { get(k) { return %s; } }, "
            "json: async () => (%s), text: async () => (%s) };\n"
            "designPostError(res).then(e => console.log(JSON.stringify({msg: e.message})));"
            % (status, json.dumps(ctype), body_fn[0], body_fn[1]))

    def test_json_error_body_named(self):
        out = self._err_case(400, "application/json",
                             ("({error: 'no stored design for clip 0 (select a Manim kind in Beats Studio first)'})",
                              "''"))
        self.assertIn("design refused (HTTP 400)", out["msg"])
        self.assertIn("select a Manim kind in Beats Studio first", out["msg"])

    def test_non_json_body_included(self):
        out = self._err_case(502, "text/html",
                             ("(function(){ throw new Error('no json'); })()",
                              "'<html>proxy boom</html>'"))
        self.assertIn("design refused (HTTP 502)", out["msg"])
        self.assertIn("proxy boom", out["msg"])

    def test_empty_body_falls_back_to_restart_hint(self):
        out = self._err_case(400, "application/json",
                             ("({})", "''"))
        self.assertIn("design refused (HTTP 400)", out["msg"])
        self.assertIn("restart the Beats server", out["msg"])

    def test_design_post_branch_uses_parser(self):
        flow = PAGE_SRC.split("async function designRenderMerge", 1)[1].split(
            "async function renderClipManimPanel", 1)[0]
        self.assertIn("throw await designPostError(res1)", flow)
        self.assertNotIn("throw new Error('design HTTP '", flow)


class _LiveServer:
    def __init__(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), B.BeatsHandler)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever,
                                       kwargs={"poll_interval": 0.05},
                                       daemon=True)
        self.thread.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=10)

    def post(self, path, body=b"{}"):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, r.headers.get("Content-Type", ""), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type", ""), e.read()


class TestIssue274LivePrecheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live = _LiveServer()

    @classmethod
    def tearDownClass(cls):
        cls.live.close()

    def _post(self, payload):
        return self.live.post("/api/beats/design_artifacts",
                              json.dumps(payload).encode("utf-8"))

    def test_kind_fresh_cast_without_storyboard_passes_precheck(self):
        # Clip 99 exists in no plan: the pre-check must NOT fire — the
        # request reaches the no-such-clip check (and queues nothing).
        status, ctype, body = self._post({"ep": "253", "clip_num": 99,
                                          "rerender": True, "force_regen": True,
                                          "kind": "toc", "toc_items": ["a", "b"]})
        self.assertEqual(status, 404)
        data = json.loads(body.decode("utf-8"))
        self.assertIs(data.get("success"), False)
        self.assertIn("no such clip in plan", data.get("error", ""))

    def test_bare_rerender_without_storyboard_refused_with_reason(self):
        status, ctype, body = self._post({"ep": "253", "clip_num": 99,
                                          "rerender": True})
        self.assertEqual(status, 400)
        data = json.loads(body.decode("utf-8"))
        self.assertIs(data.get("success"), False)
        self.assertIn("select a Manim kind in Beats Studio first",
                      data.get("error", ""))


if __name__ == "__main__":
    unittest.main()
