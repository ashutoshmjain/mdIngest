"""Tests for Issues 172+173 (ingest side): Workspace selection is authoritative.

The Workspace UI writes ingest/settings.json; a differing DD_HUB_ROOT env
must not silently win. Env remains a seed/fallback only. Fixture layout
(all under tmp_path):

    tmp/ingest/settings.json  -> {"dd_hub_root": <sel_hub>}   (selection)
    tmp/ddma/settings.json    -> {"dd_hub_root": <legacy_hub>} (legacy)
    tmp/stale/  sel/  leg/    -> existing dirs
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

INGEST_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(INGEST_DIR))

import server as S


def _write(path, data):
    path = Path(path)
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
    return {"stale": str(stale), "sel": str(sel), "leg": str(leg)}


class _EnvCase(unittest.TestCase):
    def setUp(self):
        os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)

    def tearDown(self):
        os.environ.pop("_DD_HUB_STALE_WARNED_FOR", None)

    def _patched(self, tmp):
        """Point the server at fixture settings; stale env present."""
        return (mock.patch.object(S, "SETTINGS_FILE", Path(tmp) / "ingest" / "settings.json"),
                mock.patch.object(S, "PROJECT_ROOT", Path(tmp)),
                mock.patch.dict(os.environ, {"DD_HUB_ROOT": str(Path(tmp) / "stale")},
                                clear=False))


class TestGetDdHubRoot(_EnvCase):
    def test_selection_wins_over_stale_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            sf, pr, en = self._patched(t)
            with sf, pr, en:
                self.assertEqual(S.get_dd_hub_root(), Path(fx["sel"]))
                self.assertEqual(os.environ.get("DD_HUB_ROOT"), fx["sel"])

    def test_legacy_wins_when_no_selection(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            sf, pr, en = self._patched(t)
            with sf, pr, en:
                self.assertEqual(S.get_dd_hub_root(), Path(fx["leg"]))

    def test_env_seed_when_nothing_saved(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            sf, pr, en = self._patched(t)
            with sf, pr, en:
                self.assertEqual(S.get_dd_hub_root(), Path(fx["stale"]))

    def test_saved_but_nonexistent_falls_back_to_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            _write(Path(t) / "ingest" / "settings.json",
                   {"dd_hub_root": str(Path(t) / "gone")})
            (Path(t) / "ddma" / "settings.json").unlink()
            sf, pr, en = self._patched(t)
            with sf, pr, en:
                self.assertEqual(S.get_dd_hub_root(), Path(fx["stale"]))

    def test_local_default_when_truly_unconfigured(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            sf, pr = (mock.patch.object(S, "SETTINGS_FILE", Path(t) / "ingest" / "settings.json"),
                      mock.patch.object(S, "PROJECT_ROOT", Path(t)))
            with sf, pr, mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("DD_HUB_ROOT", None)
                self.assertEqual(S.get_dd_hub_root(), Path(t) / "dd_hub")


class TestProvenance(_EnvCase):
    def test_conflict_visible_in_provenance(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            sf, pr, en = self._patched(t)
            with sf, pr, en:
                prov = S.get_dd_hub_provenance()
                self.assertEqual(prov["effective_hub_root"], fx["sel"])
                self.assertEqual(prov["hub_source"], "selection")
                self.assertEqual(prov["ignored_stale_dd_hub_env"], fx["stale"])
                merged = S.load_settings()
                self.assertEqual(merged["effective_hub_root"], fx["sel"])
                self.assertEqual(served_ignored := merged["ignored_stale_dd_hub_env"], fx["stale"])

    def test_no_conflict_no_ignored_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            sf, pr = (mock.patch.object(S, "SETTINGS_FILE", Path(t) / "ingest" / "settings.json"),
                      mock.patch.object(S, "PROJECT_ROOT", Path(t)))
            with sf, pr, mock.patch.dict(os.environ, {"DD_HUB_ROOT": fx["stale"]}, clear=False):
                prov = S.get_dd_hub_provenance()
                self.assertEqual(prov["hub_source"], "env-seed")
                self.assertEqual(prov["ignored_stale_dd_hub_env"], "")


class TestSaveSettingsRepairsEnv(_EnvCase):
    def test_workspace_selection_updates_process_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            sf, pr = (mock.patch.object(S, "SETTINGS_FILE", Path(t) / "ingest" / "settings.json"),
                      mock.patch.object(S, "PROJECT_ROOT", Path(t)))
            with sf, pr, mock.patch.dict(os.environ, {"DD_HUB_ROOT": fx["stale"]}, clear=False):
                before = S.get_dd_hub_root()
                self.assertEqual(before, Path(fx["stale"]))
                S.save_settings({"dd_hub_root": fx["sel"]})
                self.assertEqual(os.environ.get("DD_HUB_ROOT"), fx["sel"])
                self.assertEqual(S.get_dd_hub_root(), Path(fx["sel"]))

    def test_spawned_child_inherits_selected_hub(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            (Path(t) / "ingest" / "settings.json").unlink()
            (Path(t) / "ddma" / "settings.json").unlink()
            sf, pr = (mock.patch.object(S, "SETTINGS_FILE", Path(t) / "ingest" / "settings.json"),
                      mock.patch.object(S, "PROJECT_ROOT", Path(t)))
            with sf, pr, mock.patch.dict(os.environ, {"DD_HUB_ROOT": fx["stale"]}, clear=False):
                S.save_settings({"dd_hub_root": fx["sel"]})
                p = subprocess.run(
                    [sys.executable, "-c", "import os; print(os.environ.get('DD_HUB_ROOT',''))"],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(p.stdout.strip(), fx["sel"])


class TestListenButtonsResolver(_EnvCase):
    def test_selection_wins_over_stale_env(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            fx = _fixture(t)
            import update_listen_buttons as ULB
            with self._env_fx(fx), mock.patch.object(ULB, "SCRIPT_DIR", Path(t) / "ingest"):
                self.assertEqual(ULB.resolve_hub_root(), Path(fx["sel"]))

    def _env_fx(self, fx):
        return mock.patch.dict(os.environ, {"DD_HUB_ROOT": fx["stale"]}, clear=False)


if __name__ == "__main__":
    unittest.main()
