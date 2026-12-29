#!/usr/bin/env python3
"""Issue 291 Slice A — shared header + status strip.

- One derivation (ddma/header_status.py): 253 matches the mock
  (Locked 8/16, Vertical 8/8, Master none, Page 8/8); older episodes run
  sane (248: master ready, page None -> grey n/a, never misleading);
  missing episode -> ok False.
- Header parity across Cockpit/Cutroom/Beats: brand app name (Beats Studio,
  never SHUTRI), EPISODE select, five nav items in mock order with the
  current app filled (aria-current + hs-nav-current), strip div present,
  identical hs core (hsStatClass/hsStatusHTML/hsRefreshStrip byte-equal).
- No behavior change: existing select wiring intact; the added script only
  fetches header_status (no Mosaic/publish URLs).
"""
import json
import os
import re
import subprocess
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, "ddma"))

import header_status as HS  # noqa: E402

PAGES = {
    "cockpit": os.path.join(REPO_ROOT, "ingest", "cockpit.html"),
    "cutroom": os.path.join(REPO_ROOT, "ddma", "curator.html"),
    "beats": os.path.join(REPO_ROOT, "ddma", "beats.html"),
}
BRANDS = {"cockpit": "COCKPIT", "cutroom": "Cutroom", "beats": "Beats Studio"}
NAV_ORDER = ["Workspace", "Cockpit", "Cutroom", "Beats Studio", "Docs"]
NAV_SELF = {"cockpit": "Cockpit", "cutroom": "Cutroom", "beats": "Beats Studio"}


def _skip_no_pages(testcase):
    for p in PAGES.values():
        if not os.path.isfile(p):
            testcase.skipTest("app pages absent in this clone")


def _skip_no_projects(testcase):
    # Plan files live only in deepDive; mdIngest is code-only.
    if not os.path.isdir(os.path.join(REPO_ROOT, "ddma", "projects")):
        testcase.skipTest("episode plans absent in this clone")


def _hs_script(text):
    """The added Issue-291 script block (core + page wiring)."""
    m = re.search(r"<script>\s*// Issue 291 Slice A.*?</script>",
                  text, re.DOTALL)
    return m.group(0) if m else ""


def _hs_core(script):
    """The three shared core functions, which must be byte-identical."""
    funcs = []
    for name in ("hsStatClass", "hsStatusHTML", "hsRefreshStrip"):
        m = re.search(r"(async )?function %s\(.*?^}" % name,
                      script, re.DOTALL | re.MULTILINE)
        if m:
            funcs.append(m.group(0))
    return "\n".join(funcs)


class TestIssue291Derivation(unittest.TestCase):
    def test_253_matches_mock(self):
        _skip_no_projects(self)
        st = HS.episode_header_status(REPO_ROOT, "253")
        self.assertTrue(st["ok"])
        self.assertEqual((st["locked"]["n"], st["locked"]["m"]), (8, 16))
        self.assertEqual((st["vertical"]["n"], st["vertical"]["m"]), (8, 8))
        self.assertEqual(st["master"]["state"], "none")
        self.assertEqual((st["page"]["n"], st["page"]["m"]), (8, 8))

    def test_older_episode_protected(self):
        _skip_no_projects(self)
        st = HS.episode_header_status(REPO_ROOT, "248")
        self.assertTrue(st["ok"])
        # Pre-player era: page stat is None (UI renders grey n/a),
        # never a misleading 0/m.
        self.assertIsNone(st["page"])
        self.assertEqual(st["locked"]["m"], 23)
        # Master lookup runs (ready when the file exists, none otherwise).
        self.assertIn(st["master"]["state"], ("ready", "none"))

    def test_missing_episode_not_ok(self):
        st = HS.episode_header_status(REPO_ROOT, "999")
        self.assertFalse(st["ok"])
        self.assertIn("episodes", st)

    def test_episode_options_sorted_local(self):
        _skip_no_projects(self)
        got = HS.episode_options(REPO_ROOT)
        proj = os.path.join(REPO_ROOT, "ddma", "projects")
        want = sorted(
            (n[len("episode_"):] for n in os.listdir(proj)
             if n.startswith("episode_") and os.path.isfile(
                 os.path.join(proj, n, "plan.json"))),
            key=lambda x: (0, int(x)) if x.isdigit() else (1, x))
        for w in want:
            self.assertIn(w, got)
        nums = [int(x) for x in got if x.isdigit()]
        self.assertEqual(nums, sorted(nums))

    def test_all_servers_use_one_derivation(self):
        routes = {"ddma/beats_server.py": "/api/beats/header_status",
                  "ddma/scratch/run_curator.py": "/api/header_status",
                  "ingest/server.py": "/api/header_status"}
        for rel, route in routes.items():
            with open(os.path.join(REPO_ROOT, rel),
                      encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("header_status", text, rel)
            self.assertIn("episode_header_status", text, rel)
            self.assertIn(route, text, rel)


class TestIssue291HeaderParity(unittest.TestCase):
    def test_brand_app_name(self):
        _skip_no_pages(self)
        for app, path in PAGES.items():
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn(BRANDS[app], text, app)
        with open(PAGES["beats"], encoding="utf-8") as fh:
            self.assertNotIn("SHUTRI", fh.read())

    def test_episode_select_present(self):
        _skip_no_pages(self)
        for app, path in PAGES.items():
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("EPISODE:", text, app)
            self.assertIn("<select", text, app)

    def test_nav_order_and_current_filled(self):
        _skip_no_pages(self)
        for app, path in PAGES.items():
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            # Sequential search: each nav item must follow the previous
            # one (brand wordmarks may repeat an item's text earlier).
            pos = 0
            for label in NAV_ORDER:
                nxt = text.index(">%s<" % label, pos)
                self.assertGreater(nxt, pos - 1, "%s nav %s" % (app, label))
                pos = nxt + 1
            cur = re.findall(r'aria-current="page"[^>]*>([^<]+)<', text)
            self.assertEqual(len(cur), 1, "%s exactly one current" % app)
            self.assertEqual(cur[0], NAV_SELF[app])
            self.assertIn("hs-nav-current", text, app)

    def test_strip_present(self):
        _skip_no_pages(self)
        for app, path in PAGES.items():
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn('id="app-status-strip"', text, app)
            self.assertIn("hs-shared-style", text, app)

    def test_hs_core_identical(self):
        _skip_no_pages(self)
        cores = {}
        for app, path in PAGES.items():
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            script = _hs_script(text)
            self.assertTrue(script, "%s has the hs script" % app)
            cores[app] = _hs_core(script)
            self.assertIn("function hsStatClass", cores[app], app)
            self.assertIn("function hsStatusHTML", cores[app], app)
            self.assertIn("function hsRefreshStrip", cores[app], app)
        self.assertEqual(cores["cockpit"], cores["cutroom"])
        self.assertEqual(cores["cutroom"], cores["beats"])

    def test_added_script_fetches_only_header_status(self):
        _skip_no_pages(self)
        for app, path in PAGES.items():
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            script = _hs_script(text)
            # The wiring calls hsRefreshStrip with a header_status URL; the
            # shared core takes the URL as a parameter (fetch(url)).
            self.assertGreaterEqual(script.count("header_status?ep="), 1, app)
            for u in re.findall(r"fetch\(([^)]+)\)", script):
                self.assertTrue(
                    "header_status" in u or u.strip() == "url",
                    "%s: %s" % (app, u))
            # No Mosaic/publish endpoint calls from the added script: the
            # only /api/ URL literals it contains are header_status ones
            # ("Vertical published" is strip text, not an endpoint).
            for u in re.findall(r"'(/api/[^']*)'", script):
                self.assertIn("header_status", u, "%s: %s" % (app, u))
            self.assertNotIn("mosaic", script.lower(), app)

    def test_existing_select_wiring_intact(self):
        _skip_no_pages(self)
        with open(PAGES["beats"], encoding="utf-8") as fh:
            beats = fh.read()
        self.assertIn('id="beats-ep" onchange="beatsLoad()"', beats)
        with open(PAGES["cutroom"], encoding="utf-8") as fh:
            cut = fh.read()
        self.assertIn("selectProject(this.value)", cut)
        with open(PAGES["cockpit"], encoding="utf-8") as fh:
            cock = fh.read()
        self.assertIn("loadEpisode(filename)", cock)

    def test_added_scripts_syntax(self):
        _skip_no_pages(self)
        for app, path in PAGES.items():
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            script = _hs_script(text)
            body = re.sub(r"</?script[^>]*>", "", script)
            proc = subprocess.run(
                ["node", "--check"], input=body, text=True,
                encoding="utf-8", capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0,
                             "%s hs script syntax:\n%s" % (app, proc.stderr))


if __name__ == "__main__":
    unittest.main()
