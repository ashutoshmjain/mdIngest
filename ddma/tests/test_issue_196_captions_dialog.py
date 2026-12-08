"""Issue 196: captions dialog must render authoritative saved chunks.

Server: /get-clip-captions (via get_clip_captions) returns the FULL saved
chunk list + count/coverage from disk (hub-first load_plan), and refuses
unknown clips instead of substituting. Client: the modal fetches this
before display, shows count + coverage, and Save refuses a truncated/stale
view (guard logic node-tested, structural wiring asserted here).
"""
import json
import os
import sys
import unittest

_cwd_at_collect = os.getcwd()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scratch"))
import run_curator as rc  # noqa: E402  (module chdirs to DDMA_DIR on import)
os.chdir(_cwd_at_collect)


def _write_plan(root, ep, clips):
    import pathlib
    d = pathlib.Path(root) / "projects" / ("episode_" + str(ep))
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.json").write_text(json.dumps(clips), encoding="utf-8")


def _clip(num, n_chunks, start=1.7, step=2.0):
    return {"num": num,
            "caption_chunks": [
                {"start": round(start + i * step, 2),
                 "end": round(start + (i + 1) * step, 2),
                 "text": "chunk %d" % i}
                for i in range(n_chunks)],
            "_caption_words": [],
            "source_start": 100.0, "source_end": 400.0}


class GetClipCaptions(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self._old = os.getcwd()
        os.chdir(self._td.name)
        _write_plan(self._td.name, 999, [_clip(1, 94), _clip(2, 0)])
        self.rc = rc

    def tearDown(self):
        os.chdir(self._old)
        self._td.cleanup()

    def test_full_chunks_count_coverage(self):
        d = self.rc.get_clip_captions("episode_999", 1)
        self.assertEqual(d["clip_num"], 1)
        self.assertEqual(d["count"], 94)
        self.assertEqual(len(d["caption_chunks"]), 94)
        self.assertAlmostEqual(d["first_start"], 1.7)
        self.assertAlmostEqual(d["last_end"], 1.7 + 94 * 2.0)
        self.assertEqual(d["caption_chunks"][0]["text"], "chunk 0")
        self.assertTrue(all(set(c.keys()) == {"start", "end", "text"}
                            for c in d["caption_chunks"]))

    def test_empty_clip_zeroes(self):
        d = self.rc.get_clip_captions("episode_999", 2)
        self.assertEqual(d["count"], 0)
        self.assertEqual(d["caption_chunks"], [])
        self.assertEqual(d["last_end"], 0.0)

    def test_unknown_clip_refused(self):
        with self.assertRaises(LookupError):
            self.rc.get_clip_captions("episode_999", 99)

    def test_unknown_project_refused(self):
        with self.assertRaises(LookupError):
            self.rc.get_clip_captions("episode_000", 1)


class DialogWiring(unittest.TestCase):
    def test_modal_fetches_authoritative(self):
        from pathlib import Path
        html = (Path(__file__).resolve().parent.parent
                / "curator.html").read_text(encoding="utf-8")
        self.assertIn("/get-clip-captions", html)
        self.assertIn("checkCaptionSaveGuard", html)
        # Modal open populates ONLY from the fetch response, never state.
        i = html.find("async function openClipTextModal")
        self.assertGreaterEqual(i, 0)
        body = html[i:i + 6000]
        # Issue 198: the fetch lives in loadAuthorityIntoModal now; open
        # clears + tokens + delegates.
        self.assertIn("loadAuthorityIntoModal", body)
        self.assertIn("clipCaptionReqToken", body)
        self.assertIn("clipCaptionAuthority", body)

    def test_save_gate_first(self):
        from pathlib import Path
        html = (Path(__file__).resolve().parent.parent
                / "curator.html").read_text(encoding="utf-8")
        i = html.find("saveBtn.addEventListener('click'")
        body = html[i:i + 2500]
        g = body.find("checkCaptionSaveGuard")
        o = body.find("clip.caption_chunks = orig.map")
        self.assertGreaterEqual(g, 0)
        self.assertLess(g, o)

    def test_poll_drops_stale_project(self):
        from pathlib import Path
        html = (Path(__file__).resolve().parent.parent
                / "curator.html").read_text(encoding="utf-8")
        self.assertIn("fetchPid !== activeProjectId", html)


if __name__ == "__main__":
    unittest.main()
