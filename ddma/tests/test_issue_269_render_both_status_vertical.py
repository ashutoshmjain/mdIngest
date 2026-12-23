"""Issue 269 — Render Both status moved do_POST -> do_GET, poller/POST
hardened against non-JSON responses, vertical 9:16 player with explicit
states.

Pins: GET /api/beats/render_both_status is wired (JSON 404 for an unknown
group, not the generic HTML "Endpoint not found"); POST no longer serves the
status route; GET /api/beats/vertical_video is wired (its own 404 message,
not the generic one); the page serves the vertical player, the hardened
fetch paths, and every vertical_status value the server can emit.
"""
import json
import re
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

SERVER_SRC = (REPO_ROOT / "ddma" / "beats_server.py").read_text(encoding="utf-8")
PAGE_SRC = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")


def _do_get_region():
    return SERVER_SRC.split("def do_GET", 1)[1].split("def do_POST", 1)[0]


def _do_post_region():
    return SERVER_SRC.split("def do_POST", 1)[1]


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

    def get(self, path):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                return r.status, r.headers.get("Content-Type", ""), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type", ""), e.read()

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


class TestIssue269StatusRoutePlacement(unittest.TestCase):
    def test_status_served_from_do_get_not_do_post(self):
        self.assertIn("/api/beats/render_both_status", _do_get_region())
        self.assertNotIn("/api/beats/render_both_status", _do_post_region())

    def test_render_both_launch_stays_post(self):
        self.assertIn('path == "/api/beats/render_both"', _do_post_region())


class TestIssue269LiveStatusGet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live = _LiveServer()

    @classmethod
    def tearDownClass(cls):
        cls.live.close()

    def test_get_unknown_group_is_json_not_html(self):
        status, ctype, body = self.live.get(
            "/api/beats/render_both_status?group=no-such-group-269")
        self.assertEqual(status, 404)
        self.assertIn("application/json", ctype)
        data = json.loads(body.decode("utf-8"))
        self.assertIs(data.get("success"), False)
        self.assertIn("unknown render group", data.get("error", ""))

    def test_post_status_route_is_gone(self):
        # The old POST-only route 404d as HTML ("Unexpected token '<'").
        # After the move, POST must NOT return the JSON status shape.
        status, ctype, body = self.live.post(
            "/api/beats/render_both_status", b'{"group":"x"}')
        self.assertEqual(status, 404)
        self.assertNotIn("application/json", ctype)
        self.assertNotIn(b"unknown render group", body)

    def test_vertical_video_route_wired(self):
        status, _ctype, body = self.live.get(
            "/api/beats/vertical_video?ep=252&clip_num=99")
        self.assertEqual(status, 404)
        text = body.decode("utf-8", "replace")
        self.assertIn("Vertical composite not found", text)
        self.assertNotIn("Endpoint not found", text)


class TestIssue269ClientHardening(unittest.TestCase):
    def test_poller_checks_status_and_content_type(self):
        # Issue 272: the phase-2 step (triggerRenderBoth) is POST-only —
        # no status poller on that path. The pipeline awaiter
        # (awaitRenderBothGroup) keeps the 269 hardening instead.
        self.assertIn("function awaitRenderBothGroup", PAGE_SRC)
        seg = PAGE_SRC.split("function awaitRenderBothGroup", 1)[1][:1500]
        self.assertIn("application/json", seg)
        self.assertIn("!res.ok", seg.replace(" ", ""))
        trig = PAGE_SRC.split("async function triggerRenderBoth", 1)[1].split(
            "function fmtBytesMB", 1)[0]
        self.assertNotIn("render_both_status", trig)

    def test_post_handler_checks_status_and_content_type(self):
        seg = PAGE_SRC.split("async function triggerRenderBoth", 1)[1][:2500]
        self.assertIn("application/json", seg)
        self.assertIn("!res.ok", seg.replace(" ", ""))
        self.assertIn("render refused", seg)

    def test_status_failure_is_persistent_and_copyable(self):
        # Issue 272: the one-button pipeline reports via showDrmMessage
        # (persistent, copyable); showRenderBothError is gone.
        self.assertNotIn("function showRenderBothError", PAGE_SRC)
        self.assertIn("function showDrmMessage", PAGE_SRC)
        self.assertIn("copyDrmMessage", PAGE_SRC)
        seg = PAGE_SRC.split("function showDrmMessage", 1)[1][:1200]
        self.assertIn("lf-drm-message", seg)

    def test_server_status_value_vocabulary_covered_by_page(self):
        emitted = set(re.findall(r'vertical_status="([a-z_]+)"', SERVER_SRC))
        self.assertTrue(emitted, "no vertical_status values found in server")
        for value in sorted(emitted):
            self.assertIn(value, PAGE_SRC,
                          "page never handles server vertical_status %r" % value)

    def test_vertical_player_and_states_present(self):
        self.assertIn("lf-studio-vertical-player", PAGE_SRC)
        self.assertIn("function refreshVerticalPlayer", PAGE_SRC)
        self.assertIn("api/beats/vertical_video?ep=", PAGE_SRC)
        for state_text in ("No vertical render yet",
                           "Vertical 1080x1920 \u2014 ",
                           "Rendering vertical",
                           "Waiting for Mosaic run",
                           "Failed: "):
            self.assertIn(state_text, PAGE_SRC)


if __name__ == "__main__":
    unittest.main()
