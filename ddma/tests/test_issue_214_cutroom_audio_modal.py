"""Issue 214: Cutroom Clip Audio Preview Modal, bottom player isolation, and JS syntax tests."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parents[1]
CURATOR_HTML = DDMA_DIR / "curator.html"
RUN_CURATOR = DDMA_DIR / "scratch" / "run_curator.py"


class TestIssue214CutroomAudioControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = CURATOR_HTML.read_text(encoding="utf-8")
        cls.py = RUN_CURATOR.read_text(encoding="utf-8")

    def test_curator_inline_scripts_parse_with_node(self):
        if not shutil.which("node"):
            self.skipTest("node not available")
        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", self.html, flags=re.S | re.I)
        self.assertGreater(len(scripts), 0, "expected inline script in curator.html")
        for idx, body in enumerate(scripts):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
                tf.write(body)
                tmp_path = Path(tf.name)
            try:
                res = subprocess.run(["node", "--check", str(tmp_path)], capture_output=True, text=True, timeout=15)
                self.assertEqual(res.returncode, 0, f"curator.html script[{idx}] SyntaxError:\n{res.stderr}")
            finally:
                tmp_path.unlink(missing_ok=True)

    def test_clip_audio_modal_controls_present(self):
        for elem_id in (
            "clipAudioModalOverlay",
            "clipPreviewAudioEl",
            "clipAudioModalTitle",
            "clipAudioStatusText",
            "clipAudioErrorBanner",
            "clipAudioMarkers",
            "clipAudioSlider",
            "clipAudioCurrTime",
            "clipAudioTotTime",
            "clipAudioRwBtn",
            "clipAudioPlayBtn",
            "clipAudioStopBtn",
            "clipAudioFfBtn",
            "clipAudioRebuildBtn",
            "closeClipAudioModalBtn",
        ):
            self.assertIn(f'id="{elem_id}"', self.html, f"missing modal element #{elem_id}")

    def test_single_playback_mutual_exclusion_and_no_recompile_reuse(self):
        # Opening/playing clip modal pauses bottom full-episode audio
        self.assertIn("function pauseFullEpisodeAudio()", self.html)
        self.assertIn("function pauseClipAudioModal()", self.html)
        self.assertIn("function stopClipAudioModal()", self.html)
        self.assertIn("function closeClipAudioModal()", self.html)
        # Bottom playBtn pauses clip modal before playing full audio
        self.assertIn("if (typeof pauseClipAudioModal === 'function') pauseClipAudioModal();", self.html)
        # Bottom bar enforces full episode audio URL, never hijacked by preview_
        self.assertIn("function ensureFullEpisodeAudioSrc()", self.html)
        self.assertIn("const expected = `/get-project-audio?id=${activeProjectId}`;", self.html)
        self.assertIn("if (!src.includes(expected)) {", self.html)
        # Same clip + segments fingerprint reuses compiled preview without recompiling
        self.assertIn("computeClipSegmentsFp(clip)", self.html)
        self.assertIn("const sameCompiled =", self.html)
        # Play button delegates to modal (never silently falls back to disconnected WebAudio)
        self.assertIn("openClipAudioModal(clipIdx, false);", self.html)

    def test_keyboard_shortcuts_routed_to_clip_modal_when_open(self):
        self.assertIn("const clipModalOpen = clipModal && clipModal.classList.contains('active');", self.html)
        self.assertIn("clipAudioModalOverlay.classList.add('active');", self.html)
        self.assertIn("clipAudioModalOverlay.classList.remove('active');", self.html)
        self.assertIn("if (!src.includes(expected)) {", self.html)
        self.assertIn("closeClipAudioModal();", self.html)
        self.assertIn("toggleClipAudioPlay();", self.html)
        self.assertIn("seekClipAudio(-10);", self.html)
        self.assertIn("seekClipAudio(10);", self.html)

    def test_compile_project_preview_supports_hub_only_episodes(self):
        marker = "elif parsed_url.path == '/compile-project-preview':"
        idx = self.py.find(marker)
        self.assertNotEqual(idx, -1)
        block = self.py[idx:idx + 1600]
        self.assertIn("_hub_project_info_readonly(ep_str)", block)
        self.assertIn("_resolve_hub_audio_readonly(ep_str)", block)

    def test_do_head_supports_get_project_audio(self):
        marker = "def do_HEAD(self):"
        idx = self.py.find(marker)
        self.assertNotEqual(idx, -1)
        block = self.py[idx:idx + 1200]
        self.assertIn("if parsed_url.path == '/get-project-audio':", block)
        self.assertIn('_resolve_project_audio_path(project_id)', block)
        self.assertIn('self.send_header("Accept-Ranges", "bytes")', block)


if __name__ == "__main__":
    unittest.main()
