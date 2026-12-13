"""Tests for Issue 222: SEV1 CAPTIONS^3 anti-recursion invariants & caption excision semantics."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent.parent
SCRATCH_DIR = DDMA_DIR / "scratch"
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))

import ddma  # noqa: E402


def _make_test_mp4(path: Path, width: int, height: int, duration: float = 1.0, comment: str = "", color: str = "blue"):
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:r=25:d={duration:.2f}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration:.2f}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
    ]
    if comment:
        cmd.extend(["-metadata", f"comment={comment}"])
    cmd.append(str(path))
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, f"ffmpeg failed: {r.stderr}"


class TestIssue222AntiRecursionAndCaptions(unittest.TestCase):
    def test_is_packaged_vertical_master_guards(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            raw_square = p / "252-6-mosaic-run123.mp4"
            _make_test_mp4(raw_square, 1080, 1080, 0.5)
            is_pkg, reason = ddma._is_packaged_vertical_master(str(raw_square))
            self.assertFalse(is_pkg, f"Raw 1080x1080 Mosaic run should be accepted, got: {reason}")

            # 1080x1920 vertical master renamed to look like a run file must STILL be rejected!
            fake_run_vertical = p / "252-6-mosaic-fakevertical.mp4"
            _make_test_mp4(fake_run_vertical, 1080, 1920, 0.5)
            is_pkg, reason = ddma._is_packaged_vertical_master(str(fake_run_vertical))
            self.assertTrue(is_pkg)
            self.assertIn("1080x1920", reason)

            # Metadata-tagged packaged master must be rejected even if square
            tagged_square = p / "252-6-mosaic-tagged.mp4"
            _make_test_mp4(tagged_square, 1080, 1080, 0.5, comment="ddma_packaged_master=1")
            is_pkg, reason = ddma._is_packaged_vertical_master(str(tagged_square))
            self.assertTrue(is_pkg)
            self.assertIn("already-packaged", reason)

            # Forbidden packaged/draft filenames rejected immediately
            for bad_name in ("252-6-mosaic.mp4", "252-6.mp4", "252-6-draft.mp4"):
                bp = p / bad_name
                _make_test_mp4(bp, 1080, 1080, 0.5)
                is_pkg, _ = ddma._is_packaged_vertical_master(str(bp))
                self.assertTrue(is_pkg, f"{bad_name} must be rejected as body input")

    def test_caption_excisions_drop_words_and_shift_downstream(self):
        with tempfile.TemporaryDirectory() as td:
            ep_dir = Path(td) / "episodes" / "252"
            ep_dir.mkdir(parents=True, exist_ok=True)
            plan_path = ep_dir / "plan.json"
            trans_path = ep_dir / "transcription.json"

            # Simulated episode words: "Clip six. The Palisades shut down" in seg 0,
            # followed by music (5.0s, crossfade 1.0s), then seg 2 "More speech here."
            trans_data = {
                "segments": [
                    {
                        "words": [
                            {"word": "Clip", "start": 1150.50, "end": 1150.95},
                            {"word": "six.", "start": 1150.95, "end": 1151.50},
                            {"word": "The", "start": 1152.00, "end": 1152.35},
                            {"word": "Palisades", "start": 1152.35, "end": 1152.95},
                            {"word": "shut", "start": 1152.95, "end": 1153.25},
                            {"word": "down", "start": 1153.25, "end": 1153.60},
                            {"word": "More", "start": 1160.10, "end": 1160.45},
                            {"word": "speech", "start": 1160.45, "end": 1160.90},
                        ]
                    }
                ]
            }
            trans_path.write_text(json.dumps(trans_data), encoding="utf-8")

            clip = {
                "num": 6,
                "title": "Palisade's Shut Down",
                "text": "Clip six. The Palisades shut down More speech",
                "segments": [
                    {"type": "audio", "start": 1150.46, "end": 1154.00, "duration": 3.54},
                    {"type": "music", "duration": 5.0, "crossfade": 1.0, "silence_before": 0.2},
                    {"type": "audio", "start": 1160.00, "end": 1161.20, "duration": 1.20},
                ],
                "excisions": [
                    {"seg_index": 0, "start_s": 1150.46, "end_s": 1151.80, "duration_s": 1.34},
                ],
            }
            plan_path.write_text(json.dumps([clip]), encoding="utf-8")

            chunks = ddma.generate_clip_captions(
                clip,
                plan_file=str(plan_path),
                intro_offset=1.7,
                body_duration=8.0,
                has_outro=True,
                no_transcribe=True,
            )
            all_words = [w["word"].lower() for ch in chunks for w in ch.get("words", [])]
            self.assertNotIn("clip", all_words, "Excised word 'Clip' must NOT appear in captions")
            self.assertNotIn("six.", all_words, "Excised word 'six.' must NOT appear in captions")
            self.assertEqual(all_words[:4], ["the", "palisades", "shut", "down"])
            self.assertEqual(all_words[4:], ["more", "speech"])

            # Verify timing shifted earlier by ~1.34s:
            # "The" was at 1152.00 - 1150.46 = 1.54s body time; after excising [1150.46..1151.80],
            # it starts at 1152.00 - 1151.80 = 0.20s body time (+1.7s intro_offset = 1.90s).
            first_word = chunks[0]["words"][0]
            self.assertAlmostEqual(first_word["start"], 1.90, delta=0.05)

            # Verify downstream seg 2 ("More") also shifted earlier by 1.34s:
            # seg 0 surviving = 1154.00 - 1151.80 = 2.20s
            # music = +0.2 + 5.0 = 7.40s, crossfade -1.0 = 6.40s speech start
            # "More" rel = 1160.10 - 1160.00 = 0.10s -> body 6.50s + intro 1.70s = 8.20s
            more_word = [w for ch in chunks for w in ch.get("words", []) if w["word"].lower() == "more"][0]
            self.assertAlmostEqual(more_word["start"], 8.20, delta=0.06)

    def test_ground_truth_complete_rejects_generic_draft_master_without_mosaic_run(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ddma_root = root / "ddma"
            (ddma_root / "clips").mkdir(parents=True, exist_ok=True)
            hub = root / "hub"
            ep_dir = hub / "episodes" / "252"
            ep_dir.mkdir(parents=True, exist_ok=True)
            # Only generic 252-6.mp4 and 252-6-mosaic.mp4 exist — NO 252-6-mosaic-<run_id>.mp4!
            (ep_dir / "252-6.mp4").write_bytes(b"\x00" * 128)
            (ddma_root / "clips" / "252-6.mp4").write_bytes(b"\x00" * 128)
            (ddma_root / "clips" / "252-6-mosaic.mp4").write_bytes(b"\x00" * 128)
            (ddma_root / "clips" / "252-6-draft.mp4").write_bytes(b"\x00" * 128)

            driver = f"""
import sys, os, json
sys.path.insert(0, r'{SCRATCH_DIR}')
import run_curator as R
from pathlib import Path
R.DDMA_DIR = Path(r'{ddma_root}')
os.chdir(r'{ddma_root}')
c_no_run = {{'num': 6, 'title': 'Palisade', 'mosaic_run_id': '96499f88-missing'}}
c_no_id = {{'num': 6, 'title': 'Palisade'}}
c_pub = {{'num': 6, 'title': 'Palisade', 'published': True}}
print(json.dumps({{
    'gt_no_run': R._clip_ground_truth_complete('252', c_no_run),
    'hub_no_run': R._hub_mosaic_evidence_complete('252', c_no_run),
    'gt_no_id': R._clip_ground_truth_complete('252', c_no_id),
    'gt_pub': R._clip_ground_truth_complete('252', c_pub),
}}))
"""
            env = dict(os.environ)
            env["DD_HUB_ROOT"] = str(hub)
            p = subprocess.run([sys.executable, "-c", driver], capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
            res = json.loads([ln for ln in p.stdout.splitlines() if ln.strip()][-1])
            self.assertFalse(res["gt_no_run"], "Generic 252-6.mp4 without run file must NOT mark Mosaic complete")
            self.assertFalse(res["hub_no_run"], "Generic 252-6.mp4 without hub run file must NOT mark hub Mosaic complete")
            self.assertFalse(res["gt_no_id"], "Clip with no mosaic_run_id must NOT mark Mosaic complete")
            self.assertTrue(res["gt_pub"], "Published clip still counts as complete")

    def test_compile_clip_refuses_missing_mosaic_body_and_draft_stays_isolated(self):
        """Disposably reproduce Ep252-6:
        1) Draft compile (--force-draft) writes ONLY clips/252-6-draft.mp4 (never 252-6-mosaic.mp4 or hub 252-6.mp4).
        2) Non-draft compile (--source mosaic) when only 252-6-draft.mp4 / 252-6-mosaic.mp4 exist REFUSES loudly.
        3) With a real 1080x1080 raw Mosaic body 252-6-mosaic-runok.mp4, two consecutive compiles succeed,
           output 1080x1920 tagged ddma_packaged_master=1, and stay idempotent (no recursive nesting).
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "work"
            clips_dir = work / "clips"
            clips_dir.mkdir(parents=True, exist_ok=True)
            hub = root / "hub"
            ep_dir = hub / "episodes" / "252"
            ep_dir.mkdir(parents=True, exist_ok=True)
            pub_dir = root / "pub" / "src" / "ddma" / "docs" / "episodes" / "252" / "clips"
            pub_dir.mkdir(parents=True, exist_ok=True)

            # Create minimal canonical audio (.wav) + cut mp3 + title-card-music.mp3 + transcription.json
            ep_audio = ep_dir / "252.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=12", "-c:a", "pcm_s16le", str(ep_audio)],
                check=True, capture_output=True,
            )
            clip_mp3 = clips_dir / "252-6-Palisades.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-c:a", "libmp3lame", str(clip_mp3)],
                check=True, capture_output=True,
            )
            title_music = work / "title-card-music.mp3"
            subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=2", "-c:a", "libmp3lame", str(title_music)],
                check=True, capture_output=True,
            )
            (ep_dir / "transcription.json").write_text(json.dumps({
                "segments": [{"words": [
                    {"word": "The", "start": 1.0, "end": 1.3},
                    {"word": "Palisades", "start": 1.3, "end": 1.8},
                ]}]
            }), encoding="utf-8")

            plan = [{
                "num": 6,
                "title": "Palisade's Shut Down",
                "start": 0.5,
                "end": 4.5,
                "duration": 4.0,
                "locked": True,
                "visual_source": "mosaic",
                "segments": [{"type": "audio", "start": 0.5, "end": 4.5, "duration": 4.0}],
            }]
            plan_path = ep_dir / "plan.json"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")

            env = dict(os.environ)
            env["DD_HUB_ROOT"] = str(hub)
            env["DEEPDIVE_REPO_ROOT"] = str(root / "pub")

            def _run_compile(extra_kwargs: dict):
                driver = f"""
import sys, os
from pathlib import Path
sys.path.insert(0, r'{DDMA_DIR}')
import ddma
ddma.resolve_dd_hub_root = lambda: r'{hub}'
ddma.resolve_deepdive_publication_clips_dir = lambda ep: Path(r'{pub_dir}')
os.chdir(r'{work}')
ddma.compile_clip(
    num=6,
    plan_file=r'{plan_path}',
    master_dir=r'{clips_dir}',
    out_dir=r'{clips_dir}',
    music=r'{title_music}',
    **{extra_kwargs!r}
)
"""
                return subprocess.run(
                    [sys.executable, "-c", driver],
                    cwd=str(work), env=env, capture_output=True, text=True, timeout=90,
                )

            # 1) Draft compile (--force-draft) -> writes ONLY clips/252-6-draft.mp4
            r_draft = _run_compile({"force_draft": True})
            self.assertEqual(r_draft.returncode, 0, r_draft.stderr + r_draft.stdout)
            self.assertTrue((clips_dir / "252-6-draft.mp4").exists(), "Draft must create 252-6-draft.mp4")
            self.assertFalse((clips_dir / "252-6-mosaic.mp4").exists(), "Draft must NOT create 252-6-mosaic.mp4")
            self.assertFalse((ep_dir / "252-6.mp4").exists(), "Draft must NOT overwrite hub 252-6.mp4")

            # 2) Non-draft Mosaic compile with NO raw Mosaic run artifact -> MUST FAIL LOUDLY
            r_fail = _run_compile({"source": "mosaic", "force_draft": False})
            self.assertNotEqual(r_fail.returncode, 0, "Missing Mosaic body must refuse loudly, never fallback")
            self.assertIn("No raw Mosaic body artifact", r_fail.stderr + r_fail.stdout)

            # 3) Plant a real 1080x1080 raw Mosaic run artifact on hub and compile TWICE (idempotent, no nesting)
            plan[0]["mosaic_run_id"] = "runok222"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            raw_mosaic = ep_dir / "252-6-mosaic-runok222.mp4"
            _make_test_mp4(raw_mosaic, 1080, 1080, 4.0, color="darkgreen")

            for attempt in (1, 2):
                r_ok = _run_compile({"source": "mosaic", "force_draft": False})
                self.assertEqual(r_ok.returncode, 0, f"Attempt {attempt} failed: {r_ok.stderr}\n{r_ok.stdout}")
                self.assertIn("252-6-mosaic-runok222.mp4", r_ok.stdout, "Must always read raw hub Mosaic run file")
                master_out = ep_dir / "252-6.mp4"
                self.assertTrue(master_out.exists())
                is_pkg, reason = ddma._is_packaged_vertical_master(str(master_out))
                self.assertTrue(is_pkg, f"Master output must be tagged packaged master: {reason}")

    def test_curator_html_green_button_requires_mosaic_run_and_file(self):
        html = (DDMA_DIR / "curator.html").read_text(encoding="utf-8")
        self.assertIn("const isMosaicActive = hasMosaicRender && activeVisualSource === 'mosaic';", html)
        self.assertNotIn("const isMosaicActive = (hasMosaicRender || mosaicState === 'completed')", html)
        self.assertIn("const hasMosaic = Boolean(clip.mosaic_run_id) && Boolean(statusInfo.has_mosaic_file);", html)
        # JS syntax guard
        import re
        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)
        combined = "\n".join(scripts)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(combined)
            tf_path = tf.name
        try:
            r = subprocess.run(["node", "--check", tf_path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"curator.html JS syntax error: {r.stderr}")
        finally:
            os.unlink(tf_path)


if __name__ == "__main__":
    unittest.main()
