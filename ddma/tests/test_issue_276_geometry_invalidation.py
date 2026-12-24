"""Issue 276 — vertical geometry cache invalidation.

253-2's re-run after the 275 top-safe-zone change produced a
byte-identical blob: the vertical TOC/stack cache key did not include
the geometry, so nothing invalidated the stale v1 layout.

Pins: the fingerprint key includes the sidecar version + stack params
(a version/stack bump changes the key); a seeded v1-era TOC cache entry
misses and re-renders (then hits); the outcome message names cached vs
re-rendered + the geometry version, and that note rides the job into
the copyable per-format line.
"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "ddma"))
import spec_h2_composite_assembler as H2  # noqa: E402


def _toc_storyboard():
    return {"design": {"kind": "toc", "title": "T",
                       "toc_items": ["Alpha", "Beta"]},
            "stages": [{"start": 0.0, "end": 5.0, "kind": "toc",
                        "title": "T", "text": "Alpha Beta",
                        "visual": {"type": "toc"}}]}


class TestIssue276FingerprintInvalidates(unittest.TestCase):
    def test_version_bump_changes_key(self):
        sb = _toc_storyboard()
        fp_v2 = H2._vertical_toc_design_fingerprint(sb)
        old = H2.VERTICAL_SIDECAR_VERSION
        try:
            H2.VERTICAL_SIDECAR_VERSION = old + 1
            fp_v3 = H2._vertical_toc_design_fingerprint(sb)
        finally:
            H2.VERTICAL_SIDECAR_VERSION = old
        self.assertNotEqual(fp_v2, fp_v3)
        self.assertEqual(fp_v2, H2._vertical_toc_design_fingerprint(sb))

    def test_stack_params_in_key(self):
        sb = _toc_storyboard()
        fp_base = H2._vertical_toc_design_fingerprint(sb)
        old = H2.VERT_MOS_H
        try:
            H2.VERT_MOS_H = old + 10
            fp_moved = H2._vertical_toc_design_fingerprint(sb)
        finally:
            H2.VERT_MOS_H = old
        self.assertNotEqual(fp_base, fp_moved)
        self.assertEqual(fp_base, H2._vertical_toc_design_fingerprint(sb))

    def test_design_fields_still_in_key(self):
        sb = _toc_storyboard()
        fp1 = H2._vertical_toc_design_fingerprint(sb)
        sb2 = json.loads(json.dumps(sb))
        sb2["design"]["toc_items"] = ["Alpha", "Gamma"]
        self.assertNotEqual(fp1, H2._vertical_toc_design_fingerprint(sb2))


class TestIssue276StaleCacheMisses(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="i276_"))
        self.addCleanup(lambda: shutil.rmtree(str(self.tmp),
                                             ignore_errors=True))
        (self.tmp / "clips").mkdir(parents=True, exist_ok=True)

    def _seed_v1_cache(self, sb):
        # A v1-era TOC cache entry: same design, but the fingerprint was
        # computed without geometry (any non-matching string reproduces
        # the miss — the v1 key simply differs from the v2 key).
        local = self.tmp / "clips" / "253-2-vertical-toc.mp4"
        local.write_bytes(b"\x00" * 64)
        sidecar = local.with_suffix(".json")
        sidecar.write_text(json.dumps({"version": 1,
                                       "design_fingerprint": "v1-era-key-without-geometry",
                                       "duration": 10.0, "stages": 1}),
                           encoding="utf-8")
        return local, sidecar

    def test_v1_entry_misses_then_hits(self):
        import manim_infographic_engine as E
        sb = _toc_storyboard()
        local, sidecar = self._seed_v1_cache(sb)
        calls = []
        real = E.render_vertical_toc_mp4

        def _stub(stages, path, duration=10.0, on_scene=None):
            calls.append((len(stages), str(path)))
            Path(str(path)).write_bytes(b"\x00" * 64)
        try:
            E.render_vertical_toc_mp4 = _stub
            first = H2.ensure_vertical_toc("253", {"num": 2}, sb, 10.0,
                                          str(self.tmp), None)
        finally:
            E.render_vertical_toc_mp4 = real
        self.assertEqual(len(calls), 1, "stale v1 entry must miss")
        self.assertTrue(first["rendered"])
        have = json.loads(sidecar.read_text(encoding="utf-8"))
        self.assertEqual(have["design_fingerprint"],
                         H2._vertical_toc_design_fingerprint(sb))
        self.assertEqual(have.get("geometry_version"),
                         H2.VERTICAL_SIDECAR_VERSION)
        try:
            E.render_vertical_toc_mp4 = _stub
            second = H2.ensure_vertical_toc("253", {"num": 2}, sb, 10.0,
                                           str(self.tmp), None)
        finally:
            E.render_vertical_toc_mp4 = real
        self.assertEqual(len(calls), 1, "fresh v2 entry must hit")
        self.assertFalse(second["rendered"])


class TestIssue276GeometryNote(unittest.TestCase):
    def test_note_names_version_and_cache_state(self):
        self.assertEqual(
            H2._vertical_geometry_note(True),
            "geometry v%d, TOC re-rendered" % H2.VERTICAL_SIDECAR_VERSION)
        self.assertEqual(
            H2._vertical_geometry_note(False),
            "geometry v%d, TOC cached" % H2.VERTICAL_SIDECAR_VERSION)

    def test_merge_return_carries_note_and_message(self):
        src = (REPO_ROOT / "ddma" / "spec_h2_composite_assembler.py"
               ).read_text(encoding="utf-8")
        seg = src.split("return {\"status\": \"vertical_done\"", 1)[1][:600]
        self.assertIn("\"geometry_note\"", seg)
        self.assertIn("_vertical_geometry_note", seg)

    def test_worker_copies_note_to_job_and_outcome(self):
        src = (REPO_ROOT / "ddma" / "beats_server.py").read_text(
            encoding="utf-8")
        self.assertIn("j[\"note\"] = str(v_info.get(\"geometry_note\")", src)
        self.assertIn("vertical_geometry_note=str(vert_res.get(\"geometry_note\")", src)

    def test_client_line_names_note(self):
        src = (REPO_ROOT / "ddma" / "beats.html").read_text(encoding="utf-8")
        flow = src.split("async function designRenderMerge", 1)[1].split(
            "async function renderClipManimPanel", 1)[0]
        self.assertIn("j.note", flow)
        self.assertIn("' [' + j.note + ']'", flow)


if __name__ == "__main__":
    unittest.main()
