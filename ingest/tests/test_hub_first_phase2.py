"""Hub-first Phase 2: Workspace agreement/presence panel, no behavior change.

Defect spec: defect-specs/deepdive-spec-hub-first-build.md, Phase 2.
The endpoint only reads; the panel only displays. Nothing is enforced,
nothing is written, no defaults change.
"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

INGEST_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(INGEST_DIR))

import server as S


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _snapshot(root):
    snap = {}
    for base, _dirs, files in os.walk(root):
        for f in files:
            p = Path(base) / f
            try:
                st = p.stat()
                snap[str(p.relative_to(root))] = (st.st_size,
                                                   st.st_mtime_ns)
            except OSError:
                pass
    return snap


class Phase2Agreement(unittest.TestCase):
    def _hub(self, tmp, name="hub"):
        hub = Path(tmp) / name
        (hub / "episodes" / "249").mkdir(parents=True, exist_ok=True)
        _write_json(hub / "vault" / "settings.json", {"dd_hub_root": "x"})
        _write_json(hub / "episodes" / "249" / "beats_merge_outcomes.json",
                    {"1": {"status": "merged", "updated_at": 10.0},
                     "2": {"status": "failed", "updated_at": 11.0}})
        _write_json(hub / "episodes" / "249" / "mosaic_jobs.json",
                    {"3": {"status": "completed", "updated_at": 12.0}})
        return hub

    def test_agree_single_source(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="hf_p2_") as tmp:
            tmp = Path(tmp)
            hub = self._hub(tmp)
            fx_ingest = tmp / "ing_settings.json"
            _write_json(fx_ingest, {"dd_hub_root": str(hub)})
            with mock.patch.object(S, "SETTINGS_FILE", fx_ingest), \
                 mock.patch.object(S, "PROJECT_ROOT", tmp / "ddma_root"), \
                 mock.patch.dict(os.environ, {"DD_HUB_ROOT": str(hub)},
                                 clear=False):
                rep = S.workspace_agreement(hub=str(hub))
            self.assertTrue(rep["sources"]["agree"])
            self.assertTrue(rep["readable"])
            self.assertTrue(rep["vault_settings_present"])
            self.assertNotIn("SOURCES DIFFER", rep["agreement_text"])
            kinds = {a["ep"]: a["kinds"]
                     for a in rep["presence"]["hub_activity"]}
            self.assertEqual(kinds.get("249"), ["beats:1-done",
                                                "mosaic:1-done"])

    def test_differ_sources_reported(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="hf_p2_") as tmp:
            tmp = Path(tmp)
            hub = self._hub(tmp)
            alt = tmp / "alt"
            alt.mkdir(exist_ok=True)
            fx_ingest = tmp / "ing_settings.json"
            fx_ddma = tmp / "ddma_root" / "ddma" / "settings.json"
            _write_json(fx_ingest, {"dd_hub_root": str(hub)})
            _write_json(fx_ddma, {"dd_hub_root": str(alt)})
            with mock.patch.object(S, "SETTINGS_FILE", fx_ingest), \
                 mock.patch.object(S, "PROJECT_ROOT", tmp / "ddma_root"), \
                 mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("DD_HUB_ROOT", None)
                rep = S.workspace_agreement(hub=str(hub))
            self.assertFalse(rep["sources"]["agree"])
            self.assertEqual(rep["sources"]["ingest_settings"], str(hub))
            self.assertEqual(rep["sources"]["ddma_settings"], str(alt))
            self.assertIn("SOURCES DIFFER", rep["agreement_text"])
            self.assertIn(str(hub), rep["agreement_text"])
            self.assertIn(str(alt), rep["agreement_text"])

    def test_presence_no_lease_yet(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="hf_p2_") as tmp:
            hub = self._hub(tmp)
            rep = S.workspace_agreement(hub=str(hub))
            self.assertFalse(rep["presence"]["lease"]["present"])
            self.assertIn("no lease yet", rep["presence_text"])

    def test_presence_lease_reported(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="hf_p2_") as tmp:
            hub = self._hub(tmp)
            (hub / "vault" / "lease.json").write_text("{}", encoding="utf-8")
            rep = S.workspace_agreement(hub=str(hub))
            self.assertTrue(rep["presence"]["lease"]["present"])
            self.assertIn("lease present", rep["presence_text"])

    def test_agreement_reads_nothing_writes_nothing(self):
        import tempfile
        with tempfile.TemporaryDirectory(prefix="hf_p2_") as tmp:
            hub = self._hub(tmp)
            before = _snapshot(hub)
            S.workspace_agreement(hub=str(hub))
            self.assertEqual(_snapshot(hub), before)

    def test_route_is_read_only(self):
        src = (INGEST_DIR / "server.py").read_text(encoding="utf-8")
        anchor = 'if path == "/api/workspace/agreement":'
        self.assertEqual(src.count(anchor), 1)
        block = src.split(anchor, 1)[1].split(
            'if path == "/api/workspace/browse":', 1)[0]
        self.assertIn("workspace_agreement()", block)
        for token in ("save_settings", '"w"', "'w'", "makedirs", "replace(",
                      "copy2", "unlink", "mkdir", "POST", "rename"):
            self.assertNotIn(token, block,
                             f"agreement route must not write ({token})")

    def test_panel_displays_only(self):
        html = (INGEST_DIR / "landing.html").read_text(encoding="utf-8")
        self.assertIn('id="workspace-agreement"', html)
        self.assertIn('id="workspace-presence"', html)
        self.assertIn("fetch('/api/workspace/agreement')", html)
        loader = html.split("async function loadAgreement()", 1)[1]
        loader = loader.split("async function ", 1)[0]
        self.assertNotIn("POST", loader)
        self.assertNotIn("PUT", loader)


if __name__ == "__main__":
    unittest.main()
