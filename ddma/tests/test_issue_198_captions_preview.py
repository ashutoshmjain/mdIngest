"""Issue 198: generated (unsaved) caption preview for zero-authority clips.

preview_clip_captions runs the same chunker/timing compile uses
(generate_clip_captions over transcription.json-mapped words) on a COPY of
the clip: it never writes the plan, never mutates saved state, and never
transcribes (no_transcribe + no audio). Unknown clips are refused; clips
that already have saved chunks need no preview; clips with no word source
report preview=False (dialog shows blank + disabled).
"""
import copy
import hashlib
import json
import os
import sys
import unittest

_cwd_at_collect = os.getcwd()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scratch"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import run_curator as rc  # noqa: E402  (module chdirs to DDMA_DIR on import)
os.chdir(_cwd_at_collect)


def _write_project(root, ep, clips, transcription=None):
    import pathlib
    d = pathlib.Path(root) / "projects" / ("episode_" + str(ep))
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.json").write_text(json.dumps(clips), encoding="utf-8")
    if transcription is not None:
        (d / "transcription.json").write_text(json.dumps(transcription),
                                              encoding="utf-8")
    return d / "plan.json"


def _words(t0, n, step=0.8, dur=0.6):
    return [{"word": "w%d" % i,
             "start": round(t0 + i * step, 2),
             "end": round(t0 + i * step + dur, 2)} for i in range(n)]


def _clip(num, saved=0):
    chunks = [{"start": 1.5 + i, "end": 2.5 + i, "text": "saved %d" % i}
              for i in range(saved)]
    return {"num": num, "caption_chunks": chunks, "text": "",
            "segments": [{"type": "audio", "start": 100.0, "end": 110.0,
                          "duration": 10.0}],
            "start": 100.0, "end": 110.0}


class PreviewClipCaptions(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self._old = os.getcwd()
        os.chdir(self._td.name)
        trans = {"segments": [{"words": _words(100.5, 12)}]}
        self.plan_path = _write_project(self._td.name, 997,
                                        [_clip(1), _clip(2), _clip(3, saved=5)],
                                        transcription=trans)
        self.before = self.plan_path.read_bytes()

    def tearDown(self):
        os.chdir(self._old)
        self._td.cleanup()

    def test_preview_generates_chunks(self):
        d = rc.preview_clip_captions("episode_997", 1)
        self.assertTrue(d["preview"], d)
        self.assertEqual(d["clip_num"], 1)
        self.assertGreater(d["count"], 0)
        self.assertEqual(d["count"], len(d["caption_chunks"]))
        self.assertTrue(all(set(c.keys()) == {"start", "end", "text"}
                            for c in d["caption_chunks"]))
        # Coverage through the clip body (body 0..10 + intro offset).
        self.assertLess(d["caption_chunks"][0]["start"], 3.0)
        self.assertGreater(d["last_end"], 5.0)

    def test_preview_writes_nothing(self):
        before = hashlib.sha256(self.before).hexdigest()
        rc.preview_clip_captions("episode_997", 1)
        after = hashlib.sha256(self.plan_path.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        # Saved state untouched: still zero chunks.
        d = rc.get_clip_captions("episode_997", 1)
        self.assertEqual(d["count"], 0)

    def test_saved_clip_needs_no_preview(self):
        d = rc.preview_clip_captions("episode_997", 3)
        self.assertFalse(d["preview"])
        self.assertIn("saved", d["reason"])

    def test_unknown_clip_refused(self):
        with self.assertRaises(LookupError):
            rc.preview_clip_captions("episode_997", 99)

    def test_no_word_source_no_preview(self):
        import pathlib
        root = pathlib.Path(self._td.name)
        d = root / "projects" / "episode_996"
        d.mkdir(parents=True, exist_ok=True)
        (d / "plan.json").write_text(json.dumps([_clip(1)]), encoding="utf-8")
        out = rc.preview_clip_captions("episode_996", 1)
        self.assertFalse(out["preview"], out)
        self.assertIn("reason", out)


class DialogWiring198(unittest.TestCase):
    def test_modal_clears_and_guards_zero(self):
        from pathlib import Path
        html = (Path(__file__).resolve().parent.parent
                / "curator.html").read_text(encoding="utf-8")
        i = html.find("async function openClipTextModal")
        self.assertGreaterEqual(i, 0)
        body = html[i:i + 9000]
        # Token + immediate clear + sole-state loader.
        self.assertIn("clipCaptionReqToken", body)
        self.assertIn("loadAuthorityIntoModal", body)
        self.assertIn("/get-clip-captions-preview", html)
        self.assertIn("No saved captions yet", html)
        # No browser-state fallback anywhere in the modal flow.
        self.assertNotIn("last browser state", html)
        # Save persists preview edits via mapPreviewSave.
        s = html.find("saveBtn.addEventListener('click'")
        self.assertGreaterEqual(s, 0)
        self.assertIn("mapPreviewSave", html[s:s + 3000])


if __name__ == "__main__":
    unittest.main()
