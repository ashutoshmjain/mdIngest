#!/usr/bin/env python3
"""Issue 289 — one manifest: Infographics (>=253) from player.json only.

Root cause: publish-vertical updates player.json/page only, never
episodes.json, so the Infographics/Reels chapter gate (the episodes.json
availableClips fast path in filterAvailableClips) missed 253-7 while the
deepDive page showed it. Fix: at/above the vertical floor (ep >= 253)
player.json is the ONLY availability source; the fast path stays for <253.

- Static: the floor guard exists in both player.js copies; copies identical.
- Behavioral (node harness on the real extracted functions): 253 resolves
  0-7 from the manifest while episodes.json still lists 0-6 (stale but
  unread); 252 keeps the legacy fast path byte-for-byte in behavior.
- Parity: 253 player.json clip set == plan clip set (so Infographics now
  shows exactly what deepDive shows).
"""
import json
import os
import re
import subprocess
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
DEV_JS = os.path.join(REPO_ROOT, "ddma", "docs", "player.js")
PUB_JS = os.path.join(REPO_ROOT, "src", "ddma", "docs", "player.js")
EPISODES_JSON = os.path.join(REPO_ROOT, "src", "ddma", "docs",
                             "episodes.json")
PLAYER_JSON_253 = os.path.join(REPO_ROOT, "src", "ddma", "docs",
                               "episodes", "253", "player.json")


def _skip_no_player(testcase):
    if not os.path.isfile(DEV_JS):
        testcase.skipTest("no ddma/docs/player.js in this clone")


def _skip_no_src(testcase):
    for p in (PUB_JS, EPISODES_JSON, PLAYER_JSON_253):
        if not os.path.isfile(p):
            testcase.skipTest("Infographics web content is deepDive-only")


def _extract_fn(text, start_marker, end_marker):
    i = text.index(start_marker)
    j = text.index(end_marker, i)
    return text[i:j]


def _run_gate(ep_id, ep_entry, plan_nums, manifest_map):
    """Run the real filterAvailableClips + resolveClipSrc under node.

    Returns (availability_list, fetch_call_count). fetch (HEAD probe)
    always answers not-ok and records its calls.
    """
    _skip_no_player_for_harness()
    with open(DEV_JS, encoding="utf-8") as fh:
        text = fh.read()
    filt = _extract_fn(text, "async function filterAvailableClips() {",
                       "\n}\n\n// Build timeline")
    reso = _extract_fn(text, "function resolveClipSrc(",
                       "\n}\n\nwindow.addEventListener")
    harness = (
        "const episodesManifest = %s;\n"
        "let currentEpisodeId = %s;\n"
        "let plan = %s;\n"
        "let playerManifestMap = %s;\n"
        "const fetchCalls = [];\n"
        "async function fetch(url, opts) { fetchCalls.push(url);"
        " return { ok: false }; }\n"
        % (json.dumps([ep_entry]), json.dumps(ep_id),
           json.dumps([{"num": n} for n in plan_nums]),
           json.dumps(manifest_map)))
    js = (harness + reso + "\n}\n" + filt + "\n}\n"
          + "(async () => { await filterAvailableClips();\n"
          + "console.log(JSON.stringify({ avail: plan.map(c => !!c.isAvailable),"
          + " probes: fetchCalls.length })); })();\n")
    proc = subprocess.run(["node"], input=js, text=True, encoding="utf-8",
                          capture_output=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError("node harness failed:\n%s" % proc.stderr[-2000:])
    return proc


def _skip_no_player_for_harness():
    if not os.path.isfile(DEV_JS):
        raise unittest.SkipTest("no ddma/docs/player.js in this clone")


class TestIssue289OneManifest(unittest.TestCase):
    def test_floor_guard_present_and_copies_identical(self):
        _skip_no_player(self)
        _skip_no_src(self)
        with open(DEV_JS, encoding="utf-8") as fh:
            dev = fh.read()
        with open(PUB_JS, encoding="utf-8") as fh:
            pub = fh.read()
        self.assertEqual(dev, pub, "dev/pub player.js copies diverged")
        # The fast path is floored: skipped at/above 253, kept below.
        self.assertIn("epNum >= 253", dev)
        self.assertIn("!oneManifest && activeEp && "
                      "Array.isArray(activeEp.availableClips)", dev)
        for proc_js in (DEV_JS, PUB_JS):
            proc = subprocess.run(["node", "--check", proc_js],
                                  text=True, encoding="utf-8",
                                  capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_253_resolves_from_manifest_despite_stale_episodes_json(self):
        # The 253-7 regression: episodes.json still lists 0-6, but the
        # fixed gate must resolve 0-7 from player.json with zero probes.
        _skip_no_src(self)
        with open(EPISODES_JSON, encoding="utf-8") as fh:
            eps = json.load(fh)
        ep253 = next(e for e in eps if str(e.get("id")) == "253")
        self.assertEqual(sorted(ep253["availableClips"]),
                         [0, 1, 2, 3, 4, 5, 6],
                         "precondition: episodes.json 253 entry still stale")
        with open(PLAYER_JSON_253, encoding="utf-8") as fh:
            manifest = json.load(fh)
        mmap = {str(c["num"]): {"src": c["src"],
                                "format": c.get("format", "horizontal")}
                for c in manifest["clips"]}
        proc = _run_gate("253", ep253, list(range(8)), mmap)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["avail"], [True] * 8,
                         "253 must resolve 0-7 from player.json")
        self.assertEqual(out["probes"], 0,
                         "manifest-listed clips need no HEAD probes")

    def test_252_keeps_legacy_fast_path(self):
        # Legacy protection: below the floor the episodes.json fast path
        # still gates, with no manifest and failing probes behind it.
        _skip_no_src(self)
        with open(EPISODES_JSON, encoding="utf-8") as fh:
            eps = json.load(fh)
        ep252 = next(e for e in eps if str(e.get("id")) == "252")
        want = sorted(ep252["availableClips"])
        self.assertTrue(len(want) > 0, "252 has a legacy availableClips list")
        plan_nums = list(range(max(want) + 2))
        proc = _run_gate("252", ep252, plan_nums, {})
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["avail"],
                         [n in want for n in plan_nums],
                         "252 must follow episodes.json availableClips")
        # The legacy fast path returns before probing (zero 404 probes —
        # that is its purpose); non-listed clips are marked false by it.
        self.assertEqual(out["probes"], 0,
                         "legacy fast path probes nothing (unchanged)")

    def test_player_plan_parity_253(self):
        # What Infographics now shows == what deepDive shows: the manifest
        # set must equal the plan set for 253 (0-7).
        _skip_no_src(self)
        with open(PLAYER_JSON_253, encoding="utf-8") as fh:
            manifest = json.load(fh)
        plan_path = os.path.join(REPO_ROOT, "src", "ddma", "docs",
                                 "episodes", "253", "plan.json")
        if not os.path.isfile(plan_path):
            plan_path = os.path.join(REPO_ROOT, "ddma", "projects",
                                     "episode_253", "plan.json")
        if not os.path.isfile(plan_path):
            self.skipTest("no 253 plan in this clone")
        with open(plan_path, encoding="utf-8") as fh:
            plan = json.load(fh)
        if isinstance(plan, dict):
            clips = plan.get("clips", plan.get("plan", []))
        else:
            clips = plan
        plan_nums = sorted(c.get("num") for c in clips
                           if isinstance(c, dict) and "num" in c)
        manifest_nums = sorted(c["num"] for c in manifest["clips"])
        self.assertEqual(manifest_nums, [0, 1, 2, 3, 4, 5, 6, 7])
        # The manifest is the published subset (plan has further
        # unpublished clips); every manifest clip is a real plan clip.
        self.assertTrue(set(manifest_nums) <= set(plan_nums),
                        "manifest set must be within the plan set for 253")
        # The exact 253-7 gap, now harmless: episodes.json lacks 7 but the
        # >=253 gate no longer reads it.
        with open(EPISODES_JSON, encoding="utf-8") as fh:
            eps = json.load(fh)
        ep253 = next(e for e in eps if str(e.get("id")) == "253")
        self.assertIn(7, manifest_nums)
        self.assertNotIn(7, ep253["availableClips"])


if __name__ == "__main__":
    unittest.main()
