"""Tests for Issue 174: published Mosaic clips must not heal-compile or show
Failed/95% on view.

run_curator chdirs the process at import, so the heal + status helpers are
exercised in a subprocess driver (same pattern as the 172/173 curator test).
Fixture layout per test (all under tmp_path):

    tmp/ddma/                            (fake ddma root = driver CWD)
      clips/                             (local cache; warmed from hub by heal)
      projects/episode_250/mosaic_jobs.json   (stale disk records)
    tmp/hub/episodes/250/                (DD_HUB_ROOT fixture hub)
      250-5-mosaic-rid5.mp4 + 250-5.mp4   (clip 5: source + master)
      250-9-mosaic-rid9.mp4              (clip 9: source only)

Plan clips:
    5: published, run_id rid5, hub source+master, stale disk FAILED.
    6: unpublished, run_id rid6, no files anywhere, stale disk FAILED.
    7: published, run_id rid7, no files anywhere, stale disk auto-compiling 95.
    9: unpublished, run_id rid9, hub source only, LIVE in-memory rendering 40%.
   10: unpublished, run_id rid10, no files anywhere, stale disk FAILED.
   11: unpublished, run_id rid11, LOCAL-ONLY source, stale disk FAILED.

Expected: 5 + 7 reconcile to completed with zero compile workers for them;
6 + 10 keep showing failed; 9 keeps showing live processing (no double
compile, no reconcile); 11 (local-only, unpublished, no hub evidence) still
heals via the pre-existing Case 2 worker.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
SCRATCH_DIR = DDMA_DIR / "scratch"


def _seed_hub(hub):
    ep = Path(hub) / "episodes" / "250"
    ep.mkdir(parents=True, exist_ok=True)
    (ep / "250-5-mosaic-rid5.mp4").write_bytes(b"\x00" * 64)
    (ep / "250-5.mp4").write_bytes(b"\x00" * 64)
    (ep / "250-9-mosaic-rid9.mp4").write_bytes(b"\x00" * 64)
    return str(ep)


DRIVER = """
import sys, os, json, time
sys.path.insert(0, r'@SCRATCH@')
import run_curator as R
from pathlib import Path
R.DDMA_DIR = Path(r'@DDMA@')
os.chdir(r'@CWD@')
calls = {'compile': []}
R._heal_compile_and_mark = lambda pid, cn, rid: calls['compile'].append([pid, str(cn), rid])
R.load_settings = lambda: {}
R.mosaic_runs.clear()
seed = json.loads(@SEEDQ@)
Path('projects/episode_250').mkdir(parents=True, exist_ok=True)
Path('projects/episode_250/mosaic_jobs.json').write_text(json.dumps(seed), encoding='utf-8')
R.mosaic_runs[('episode_250', 9)] = {'status': 'rendering', 'progress': 40,
    'error': None, 'run_id': 'rid9', 'start_time': time.time(), 'last_update': time.time()}
Path('clips/250-11-mosaic-rid11.mp4').write_bytes(b"\\x00" * 64)
plan = [
    {'num': 5, 'title': 'c5', 'published': True, 'mosaic_run_id': 'rid5', 'visual_source': 'mosaic'},
    {'num': 6, 'title': 'c6', 'mosaic_run_id': 'rid6'},
    {'num': 7, 'title': 'c7', 'published': True, 'mosaic_run_id': 'rid7'},
    {'num': 9, 'title': 'c9', 'mosaic_run_id': 'rid9'},
    {'num': 10, 'title': 'c10', 'mosaic_run_id': 'rid10'},
    {'num': 11, 'title': 'c11', 'mosaic_run_id': 'rid11'},
]
R.heal_mosaic_project_state('episode_250', plan)
time.sleep(5)
by_num = {c['num']: c for c in plan}
disk = R.load_mosaic_jobs('episode_250')
mem = {str(k[1]): v for k, v in R.mosaic_runs.items() if k[0] == 'episode_250'}
out = {'calls': calls, 'disk': disk, 'mem': mem, 'gt': {}, 'eff': {},
       'asset5': R.read_working_asset('250', '250-5-mosaic-rid5.mp4', quiet=True)}
for n, c in by_num.items():
    out['gt'][str(n)] = R._clip_ground_truth_complete('250', c)
    job = dict(disk.get(n, {}))
    if ('episode_250', n) in R.mosaic_runs:
        job = dict(R.mosaic_runs[('episode_250', n)])
    out['eff'][str(n)] = R._effective_mosaic_clip_status('episode_250', '250', n, c, job)
print(json.dumps(out))
"""


def _run_driver(t):
    root = Path(t)
    ddma_root = root / "ddma"
    (ddma_root / "clips").mkdir(parents=True, exist_ok=True)
    hub = root / "hub"
    _seed_hub(hub)
    seed = {
        "5": {"status": "failed", "progress": 0, "error": "compile-clip exited with code 1",
              "run_id": "rid5", "start_time": 1.0, "last_update": 1.0},
        "6": {"status": "failed", "progress": 0, "error": "compile-clip exited with code 1",
              "run_id": "rid6", "start_time": 1.0, "last_update": 1.0},
        "7": {"status": "auto-compiling", "progress": 95, "error": None,
              "run_id": "rid7", "start_time": 1.0, "last_update": 1.0},
        "9": {"status": "rendering", "progress": 40, "error": None,
              "run_id": "rid9", "start_time": 1.0, "last_update": 1.0},
        "10": {"status": "failed", "progress": 0, "error": "compile-clip exited with code 1",
               "run_id": "rid10", "start_time": 1.0, "last_update": 1.0},
        "11": {"status": "failed", "progress": 0, "error": "compile-clip exited with code 1",
               "run_id": "rid11", "start_time": 1.0, "last_update": 1.0},
    }
    code = (DRIVER.replace("@SCRATCH@", str(SCRATCH_DIR))
            .replace("@DDMA@", str(ddma_root))
            .replace("@CWD@", str(ddma_root))
            .replace("@SEEDQ@", json.dumps(json.dumps(seed))))
    env = dict(os.environ)
    env["DD_HUB_ROOT"] = str(hub)
    env.pop("_DD_HUB_STALE_WARNED_FOR", None)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, cwd=str(ddma_root), env=env, timeout=180)
    if p.returncode != 0:
        raise AssertionError("driver failed: " + p.stderr[-3000:])
    lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    if not lines:
        raise AssertionError("driver printed nothing: " + p.stderr[-3000:])
    return json.loads(lines[-1])


class TestPublishedHealStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = _run_driver(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_v1_failed_plus_published_reconciles_completed(self):
        out = self.out
        self.assertTrue(out["gt"]["5"], msg="clip 5 ground truth must hold")
        for store in ("mem", "disk"):
            job = out[store].get("5", {})
            self.assertEqual(job.get("status"), "completed", msg=store)
            self.assertEqual(job.get("progress"), 100, msg=store)
        self.assertTrue(out["asset5"] and out["asset5"].endswith("250-5-mosaic-rid5.mp4"),
                        msg="hub source must resolve (has_mosaic_file primitive)")
        self.assertTrue(os.path.exists(out["asset5"]))
        eff = out["eff"]["5"]
        self.assertEqual(eff.get("mosaic_state"), "completed")
        self.assertEqual(eff.get("mosaic_progress"), 100)

    def test_v1_no_compile_workers_for_ground_truth(self):
        got = [c for c in self.out["calls"]["compile"]]
        for pid, cn, rid in got:
            self.assertNotIn(cn, ("5", "7", "9"),
                             msg="ground-truth clip %s must not heal-compile" % cn)

    def test_local_only_interrupted_work_still_heals(self):
        out = self.out
        self.assertTrue(out["gt"]["11"], msg="local source is status ground truth")
        fired = [c for c in out["calls"]["compile"] if c[1] == "11"]
        self.assertTrue(fired, msg="local-only clip 11 must still heal-compile")
        eff = out["eff"]["11"]
        self.assertEqual(eff.get("mosaic_state"), "processing")

    def test_v2_stale_autocompiling_published_reconciles(self):
        out = self.out
        self.assertTrue(out["gt"]["7"], msg="published alone is ground truth")
        for store in ("mem", "disk"):
            job = out[store].get("7", {})
            self.assertEqual(job.get("status"), "completed", msg=store)
            self.assertEqual(job.get("progress"), 100, msg=store)
        eff = out["eff"]["7"]
        self.assertEqual(eff.get("mosaic_state"), "completed")

    def test_v3_live_run_keeps_processing(self):
        out = self.out
        eff = out["eff"]["9"]
        self.assertEqual(eff.get("mosaic_state"), "processing")
        self.assertEqual(eff.get("mosaic_progress"), 40)
        live = out["mem"].get("9", {})
        self.assertEqual(live.get("status"), "rendering",
                         msg="live run must not be reconciled away")

    def test_v3_genuine_failure_still_failed(self):
        out = self.out
        for n in ("6", "10"):
            self.assertFalse(out["gt"][n], msg="clip %s has no ground truth" % n)
            eff = out["eff"][n]
            self.assertEqual(eff.get("mosaic_state"), "failed", msg="clip " + n)
            for store in ("mem", "disk"):
                if n in out[store]:
                    self.assertNotEqual(out[store][n].get("status"), "completed",
                                        msg="%s clip %s" % (store, n))


if __name__ == "__main__":
    unittest.main()
