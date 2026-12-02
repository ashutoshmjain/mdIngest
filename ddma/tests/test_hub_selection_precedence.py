"""Tests for Issues 172+173: saved workspace selection beats stale DD_HUB_ROOT.

Covers the ddma-side resolvers (beats_server, archetype_studio, ddma,
batch_archetype_pipeline, mosaic_runner, manim_fresh_design) plus the Cutroom
server via subprocess (run_curator must not be imported in-process: it chdirs
the process at import). Fixture layout per test (all under tmp_path):

    tmp/ingest/settings.json  -> {"dd_hub_root": <sel_hub>}   (selection)
    tmp/ddma/settings.json    -> {"dd_hub_root": <legacy_hub>} (legacy)
    tmp/stale/  sel/  leg/    -> existing dirs (stale env, selection hub, legacy hub)

Stale env is injected with mock.patch.dict so the real process env is restored.
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

DDMA_DIR = Path(__file__).resolve().parent.parent
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))

import beats_server as B
import archetype_studio as A
import ddma as DCLI
import batch_archetype_pipeline as BATCH
import mosaic_runner as MOSAIC
import manim_fresh_design as MFD


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _fixture(tmp):
    tmp = Path(tmp)
    stale = tmp / "stale"
    sel = tmp / "sel"
    leg = tmp / "leg"
    for d in (stale, sel, leg):
        d.mkdir(parents=True, exist_ok=True)
    _write(tmp / "ingest" / "settings.json", {"dd_hub_root": str(sel)})
    _write(tmp / "ddma" / "settings.json", {"dd_hub_root": str(leg)})
    return {"stale": str(stale), "sel": str(sel), "leg": str(leg),
            "ddma_dir": tmp / "ddma", "root": tmp}


class _EnvCase(unittest.TestCase):
    def setUp(self):
        os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)

    def tearDown(self):
        os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)

    def _env(self, fx, extra=None):
        d = {"DD_HUB_ROOT": fx["stale"]}
        if extra:
            d.update(extra)
        return mock.patch.dict(os.environ, d, clear=False)


class TestBeatsSelectionFirst(_EnvCase):
    def test_selection_wins_over_stale_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]):
                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)
                got = B.resolve_dd_hub_root()
                self.assertEqual(str(got), fx["sel"])
                prov = B._hub_provenance()
                self.assertEqual(prov["hub_source"], "selection")
                self.assertEqual(prov["hub_ignored_stale_env"], fx["stale"])
                # process env repaired to the selection (children inherit it)
                self.assertEqual(os.environ.get("DD_HUB_ROOT"), fx["sel"])

    def test_stale_env_conflict_warns_naming_both(self):
        import tempfile, io
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]):
                from contextlib import redirect_stdout
                buf = io.StringIO()
                with redirect_stdout(buf):
                    B._reconcile_hub_env(fx["sel"], "selection")
                out = buf.getvalue()
                self.assertIn(fx["stale"], out)
                self.assertIn(fx["sel"], out)
                self.assertIn("saved selection wins", out)

    def test_legacy_wins_when_no_selection(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            with self._env(fx), mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]):
                self.assertEqual(str(B.resolve_dd_hub_root()), fx["leg"])

    def test_env_seed_when_nothing_saved(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            with self._env(fx), mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]):
                self.assertEqual(str(B.resolve_dd_hub_root()), fx["stale"])
                self.assertEqual(B._hub_provenance()["hub_source"], "env-seed")

    def test_saved_but_nonexistent_falls_back_to_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            _write(Path(t) / "ingest" / "settings.json",
                   {"dd_hub_root": str(Path(t) / "gone")})
            (Path(t) / "ddma" / "settings.json").unlink()
            with self._env(fx), mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]):
                self.assertEqual(str(B.resolve_dd_hub_root()), fx["stale"])

    def test_unconfigured(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("DD_HUB_ROOT", None)
                os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)
                with mock.patch.object(B, "DDMA_DIR", fx["ddma_dir"]):
                    self.assertIsNone(B.resolve_dd_hub_root())


class TestArchetypeSelectionFirst(_EnvCase):
    def test_selection_wins_over_stale_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), \
                    mock.patch.object(A, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(A, "SETTINGS_PATH", str(fx["ddma_dir"] / "settings.json")):
                self.assertEqual(A._resolve_dd_hub_root(), fx["sel"])
                self.assertEqual(os.environ.get("DD_HUB_ROOT"), fx["sel"])

    def test_env_seed_when_nothing_saved(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            with self._env(fx), \
                    mock.patch.object(A, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(A, "SETTINGS_PATH", str(fx["ddma_dir"] / "settings.json")):
                self.assertEqual(A._resolve_dd_hub_root(), fx["stale"])

    def test_hub_run_file_found_via_selection_despite_stale_env(self):
        # Lookup-level V1: the exact primitive Beats openability uses --
        # run-ID artifact resolved under the SELECTED hub, stale env present.
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            run = Path(fx["sel"]) / "episodes" / "250" / "250-5-mosaic-rid123.mp4"
            run.parent.mkdir(parents=True, exist_ok=True)
            run.write_bytes(b"\x00" * 64)
            with self._env(fx), \
                    mock.patch.object(A, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(A, "SETTINGS_PATH", str(fx["ddma_dir"] / "settings.json")):
                self.assertTrue(A._h2_hub_run_file_exists(
                    "250", {"num": 5, "mosaic_run_id": "rid123"}))
                self.assertFalse(A._h2_hub_run_file_exists(
                    "250", {"num": 5, "mosaic_run_id": "nope"}))


class TestDdmacliSelectionFirst(_EnvCase):
    def test_selection_wins_over_stale_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), mock.patch.object(DCLI, "DDMA_HOME", str(fx["ddma_dir"])):
                self.assertEqual(DCLI.resolve_dd_hub_root(), fx["sel"])

    def test_env_seed_when_nothing_saved(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            with self._env(fx), mock.patch.object(DCLI, "DDMA_HOME", str(fx["ddma_dir"])):
                self.assertEqual(DCLI.resolve_dd_hub_root(), fx["stale"])


class TestBatchAndMosaicSelectionFirst(_EnvCase):
    def test_batch_selection_wins(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), mock.patch.object(BATCH, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(BATCH, "settings", {"dd_hub_root": fx["leg"]}):
                self.assertEqual(BATCH._resolve_hub_root(), fx["sel"])

    def test_batch_env_seed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            with self._env(fx), mock.patch.object(BATCH, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(BATCH, "settings", {}):
                self.assertEqual(BATCH._resolve_hub_root(), fx["stale"])

    def test_mosaic_selection_wins(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), mock.patch.object(MOSAIC, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(MOSAIC, "settings", {"dd_hub_root": fx["leg"]}):
                self.assertEqual(MOSAIC.resolve_hub_root(), fx["sel"])

    def test_mosaic_env_seed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            with self._env(fx), mock.patch.object(MOSAIC, "GITHUB_ROOT", str(Path(t))), \
                    mock.patch.object(MOSAIC, "settings", {}):
                self.assertEqual(MOSAIC.resolve_hub_root(), fx["stale"])


class TestManimLinksSelectionFirst(_EnvCase):
    def test_explicit_hub_root_still_wins(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), mock.patch.object(MFD, "_LINKS_HERE", str(fx["ddma_dir"])):
                self.assertEqual(MFD._resolve_hub_root_for_links(fx["leg"]), fx["leg"])

    def test_selection_wins_over_stale_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            with self._env(fx), mock.patch.object(MFD, "_LINKS_HERE", str(fx["ddma_dir"])):
                self.assertEqual(MFD._resolve_hub_root_for_links(), fx["sel"])


class TestCuratorSelectionFirstSubprocess(_EnvCase):
    """run_curator chdirs the process at import: exercise it in a subprocess
    with a stale DD_HUB_ROOT in the launching env (the WSL repro shape)."""

    DRIVER = (
        "import sys, os, json; sys.path.insert(0, r'@SCRATCH@'); "
        "import run_curator as R; from pathlib import Path; "
        "R.DDMA_DIR = Path(r'@DDMA@'); os.chdir(r'@CWD@'); "
        "print(json.dumps({'hub': R.resolve_dd_hub_root(), "
        "'sel': R._hub_selection(), "
        "'asset': R.read_working_asset('250', '250-5-mosaic-rid123.mp4', quiet=True)}))"
    )

    def _run(self, fx, cwd):
        env = dict(os.environ)
        env["DD_HUB_ROOT"] = fx["stale"]
        env.pop("_DD_HUB_STALE_WARNED_FOR", None)
        scratch = str(DDMA_DIR / "scratch")
        code = self.DRIVER.replace("@SCRATCH@", scratch).replace(
            "@DDMA@", str(fx["ddma_dir"])).replace("@CWD@", str(cwd))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True,
                           text=True, cwd=cwd, env=env, timeout=120)
        self.assertEqual(p.returncode, 0, msg=p.stderr[-2000:])
        # The resolver logs its stale-env WARNING to stdout ahead of the
        # JSON payload: the payload is always the last line.
        lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
        self.assertTrue(lines, msg="driver printed nothing: " + p.stderr[-2000:])
        if len(lines) > 1:
            self.warn_lines = [ln for ln in lines[:-1] if "DD_HUB_ROOT" in ln]
        return json.loads(lines[-1])

    def test_selection_wins_over_stale_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            asset = Path(fx["sel"]) / "episodes" / "250" / "250-5-mosaic-rid123.mp4"
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(b"\x00" * 64)
            self.warn_lines = []
            out = self._run(fx, t)
            self.assertEqual(out["hub"], fx["sel"])
            self.assertEqual(list(out["sel"]), [fx["sel"], "selection"])
            # Lookup-level V1: the run-ID working asset resolves under the
            # SELECTED hub (the has_mosaic_file primitive), stale env present.
            self.assertEqual(Path(out["asset"]), asset)
            self.assertTrue(
                any(fx["stale"] in ln and fx["sel"] in ln for ln in self.warn_lines),
                msg="stale-env conflict warning missing: %r" % (self.warn_lines,))

    def test_legacy_cwd_settings_when_no_selection(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            _write(Path(t) / "settings.json", {"dd_hub_root": fx["leg"]})
            out = self._run(fx, t)
            self.assertEqual(out["hub"], fx["leg"])
            self.assertEqual(list(out["sel"]), [fx["leg"], "legacy"])

    def test_env_seed_when_nothing_saved(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            out = self._run(fx, t)
            self.assertEqual(out["hub"], fx["stale"])


if __name__ == "__main__":
    unittest.main()
