"""Issue 184: Vault-first Mosaic default prompt precedence & gold fallback tests."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DDMA_DIR = Path(__file__).resolve().parents[1]
SCRATCH_DIR = DDMA_DIR / "scratch"
if str(SCRATCH_DIR) not in sys.path:
    sys.path.insert(0, str(SCRATCH_DIR))

import run_curator as rc  # noqa: E402


class TestIssue184MosaicPromptVaultPrecedence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.orig_cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self):
        os.chdir(self.orig_cwd)
        self.tmp.cleanup()

    def test_vault_prompt_beats_poisoned_local_settings(self):
        vault = self.root / "vault_settings.json"
        gold = rc.get_factory_mosaic_prompt()
        vault.write_text(json.dumps({"mosaic_default_prompt": gold}), encoding="utf-8")
        (self.root / "settings.json").write_text(
            json.dumps({"mosaic_default_prompt": "unified-prompt-999"}), encoding="utf-8"
        )
        with mock.patch.object(rc, "vault_settings_path", return_value=str(vault)):
            got = rc.get_mosaic_default_prompt()
        self.assertEqual(got.strip(), gold.strip())
        self.assertNotIn("unified-prompt-999", got)

    def test_vault_without_prompt_falls_back_to_gold_not_local_junk(self):
        vault = self.root / "vault_settings.json"
        vault.write_text(json.dumps({"theme": "midnight"}), encoding="utf-8")
        (self.root / "settings.json").write_text(
            json.dumps({"mosaic_default_prompt": "unified-prompt-999"}), encoding="utf-8"
        )
        gold = rc.get_factory_mosaic_prompt()
        with mock.patch.object(rc, "vault_settings_path", return_value=str(vault)):
            got = rc.get_mosaic_default_prompt()
        self.assertEqual(got.strip(), gold.strip())
        self.assertNotIn("unified-prompt-999", got)

    def test_missing_vault_falls_back_to_local_then_gold(self):
        missing_vault = self.root / "no_such_vault" / "settings.json"
        (self.root / "settings.json").write_text(
            json.dumps({"mosaic_default_prompt": "LOCAL CUSTOM PROMPT"}), encoding="utf-8"
        )
        with mock.patch.object(rc, "vault_settings_path", return_value=str(missing_vault)):
            self.assertEqual(rc.get_mosaic_default_prompt(), "LOCAL CUSTOM PROMPT")

        (self.root / "settings.json").write_text(json.dumps({}), encoding="utf-8")
        with mock.patch.object(rc, "vault_settings_path", return_value=str(missing_vault)):
            self.assertEqual(
                rc.get_mosaic_default_prompt().strip(),
                rc.get_factory_mosaic_prompt().strip(),
            )

    def test_factory_prompt_never_returns_poisoned_stored_value(self):
        vault = self.root / "vault_settings.json"
        vault.write_text(
            json.dumps({"mosaic_default_prompt": "unified-prompt-999"}), encoding="utf-8"
        )
        (self.root / "settings.json").write_text(
            json.dumps({"mosaic_default_prompt": "unified-prompt-999"}), encoding="utf-8"
        )
        with mock.patch.object(rc, "vault_settings_path", return_value=str(vault)):
            factory = rc.get_factory_mosaic_prompt()
        self.assertIn("MOTION DESIGN INSTRUCTIONS (YOUTUBE SHORTS", factory)
        self.assertNotIn("unified-prompt-999", factory)

    def test_build_mosaic_prompt_with_context_quantum_black_holes(self):
        vault = self.root / "vault_settings.json"
        gold = rc.get_factory_mosaic_prompt()
        vault.write_text(json.dumps({"mosaic_default_prompt": gold}), encoding="utf-8")
        (self.root / "settings.json").write_text(
            json.dumps({"mosaic_default_prompt": "unified-prompt-999"}), encoding="utf-8"
        )
        with mock.patch.object(rc, "vault_settings_path", return_value=str(vault)):
            full = rc.build_mosaic_prompt_with_context(
                "Quantum Black Holes",
                transcript="Quantum black holes. We are connecting zero divisors.",
            )
        self.assertIn("MOTION DESIGN INSTRUCTIONS (YOUTUBE SHORTS", full)
        self.assertIn("DYNAMIC CLIP CONTEXT", full)
        self.assertIn("Visual Theme / Topic: Quantum Black Holes", full)
        self.assertNotIn("unified-prompt-999", full)

    def test_issue_185_load_settings_vault_credentials_beat_poisoned_local(self):
        vault = self.root / "vault_settings.json"
        vault.write_text(
            json.dumps({
                "mosaic_api_key": "vault-key-placeholder-12345",
                "mosaic_agent_id": "vault-agent-id-uuid",
                "mosaic_mogr_node_id": "vault-mogr-node-uuid",
            }),
            encoding="utf-8",
        )
        (self.root / "settings.json").write_text(
            json.dumps({
                "mosaic_api_key": "",
                "mosaic_agent_id": "agent-updated-from-beats",
                "mosaic_mogr_node_id": "",
            }),
            encoding="utf-8",
        )
        with mock.patch.object(rc, "vault_settings_path", return_value=str(vault)):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MOSAIC_API_KEY", None)
                s = rc.load_settings()
        self.assertEqual(s.get("mosaic_api_key"), "vault-key-placeholder-12345")
        self.assertEqual(s.get("mosaic_agent_id"), "vault-agent-id-uuid")
        self.assertEqual(s.get("mosaic_mogr_node_id"), "vault-mogr-node-uuid")

    def test_issue_185_export_mosaic_uses_load_settings_not_raw_local_file(self):
        src = (SCRATCH_DIR / "run_curator.py").read_text(encoding="utf-8")
        marker = "elif parsed_url.path == '/export-to-mosaic':"
        idx = src.find(marker)
        self.assertNotEqual(idx, -1, "/export-to-mosaic handler not found")
        block = src[idx:idx + 1800]
        self.assertIn("settings = load_settings()", block)
        self.assertNotIn('settings_path = "settings.json"', block)

    def test_issue_186_ddma_python_resolves_typer_capable_venv(self):
        if str(DDMA_DIR) not in sys.path:
            sys.path.insert(0, str(DDMA_DIR))
        import venv_python
        venv_python.clear_cache()
        py = rc._ddma_python()
        self.assertTrue(os.path.isfile(py), f"resolved python missing: {py}")
        import subprocess as _sp
        chk = _sp.run([py, "-c", "import typer"], capture_output=True, text=True, timeout=8)
        self.assertEqual(chk.returncode, 0, f"_ddma_python() {py} cannot import typer: {chk.stderr}")

    def test_issue_186_run_mosaic_pipeline_uses_ddma_python(self):
        src = (SCRATCH_DIR / "run_curator.py").read_text(encoding="utf-8")
        self.assertIn('cut_cmd = [_ddma_python(), "ddma.py", "cut"', src)
        self.assertIn('mux_draft_cmd = [_ddma_python(), "ddma.py", "mux-clip"', src)
        self.assertIn('comp_master_cmd = [_ddma_python(), "ddma.py", "compile-clip"', src)

    def test_issue_187_resolve_python_finds_manim_and_typer_venv(self):
        if str(DDMA_DIR) not in sys.path:
            sys.path.insert(0, str(DDMA_DIR))
        import venv_python
        venv_python.clear_cache()

        # 1. Self-contained test (passes in clean clones like mdIngest / CI):
        #    a repo-local .venv/bin/python that can import manim+typer wins over
        #    an incapable sys.executable.
        fake_repo = self.root / "fake_repo"
        fake_anchor = fake_repo / "ddma" / "venv_python.py"
        fake_anchor.parent.mkdir(parents=True, exist_ok=True)
        fake_anchor.write_text("# anchor\n", encoding="utf-8")
        if sys.platform == "win32":
            # Windows cannot execute POSIX #!/bin/sh scripts; verify Scripts/python.exe
            # discovery while stubbing _probe_python for the synthetic placeholder exe.
            fake_bin = fake_repo / ".venv" / "Scripts" / "python.exe"
            fake_bin.parent.mkdir(parents=True, exist_ok=True)
            fake_bin.write_bytes(b"")
            with mock.patch.object(venv_python, "_can_import_current", return_value=False), \
                    mock.patch.object(
                        venv_python, "_probe_python",
                        side_effect=lambda exe, mods: os.path.realpath(exe) == os.path.realpath(str(fake_bin)),
                    ):
                picked = venv_python.resolve_python(("manim", "typer"), anchor=str(fake_anchor))
        else:
            fake_bin = fake_repo / ".venv" / "bin" / "python"
            fake_bin.parent.mkdir(parents=True, exist_ok=True)
            fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            os.chmod(str(fake_bin), 0o755)
            with mock.patch.object(venv_python, "_can_import_current", return_value=False):
                picked = venv_python.resolve_python(("manim", "typer"), anchor=str(fake_anchor))
        self.assertEqual(os.path.realpath(picked), os.path.realpath(str(fake_bin)))

        # 2. Live check when this repo has a .venv (e.g. deepDive on WSL):
        venv_python.clear_cache()
        if (DDMA_DIR.parent / ".venv").is_dir():
            py = venv_python.resolve_python(("manim", "typer"))
            self.assertTrue(os.path.isfile(py), f"resolved python missing: {py}")
            import subprocess as _sp
            chk = _sp.run([py, "-c", "import manim, typer"], capture_output=True, text=True, timeout=10)
            self.assertEqual(chk.returncode, 0, f"resolve_python {py} cannot import manim+typer: {chk.stderr}")

    def test_issue_187_no_bare_sys_executable_for_manim_or_beats_subprocesses(self):
        manim_eng = (DDMA_DIR / "manim_infographic_engine.py").read_text(encoding="utf-8")
        self.assertNotIn('sys.executable, "-m", "manim"', manim_eng)
        self.assertIn('_resolve_python(("manim",))', manim_eng)

        arch = (DDMA_DIR / "archetype_studio.py").read_text(encoding="utf-8")
        self.assertNotIn('sys.executable, "-m", "manim"', arch)
        self.assertIn('_resolve_python(("manim",))', arch)

        beats = (DDMA_DIR / "beats_server.py").read_text(encoding="utf-8")
        self.assertNotIn('[sys.executable, "render_longform_parallel.py"', beats)
        self.assertIn('_resolve_python(("manim", "typer"))', beats)

        mrun = (DDMA_DIR / "mosaic_runner.py").read_text(encoding="utf-8")
        self.assertNotIn('sys.executable, "ddma.py"', mrun)

        srv = (DDMA_DIR.parent / "ingest" / "server.py").read_text(encoding="utf-8")
        self.assertIn('_resolve_suite_python(("typer",)), str(curator_script)', srv)
        self.assertIn('_resolve_suite_python(("manim",)), str(beats_script)', srv)


if __name__ == "__main__":
    unittest.main()
