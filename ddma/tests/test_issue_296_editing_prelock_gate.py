#!/usr/bin/env python3
"""Issue 296 — Editing pre-lock gate.

- Req: Editing is active on unlocked/pre-lock clips and disabled with a
  reason once locked (editing invalidates the downstream Mosaic run).
  This supersedes the 294 locked-only polarity on both the server
  mutations and the Cutroom button/modal.
"""
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
RUN_CURATOR_SRC = (REPO_ROOT / "ddma" / "scratch" / "run_curator.py").read_text(
    encoding="utf-8")
CURATOR_HTML = (REPO_ROOT / "ddma" / "curator.html").read_text(
    encoding="utf-8")


def _block(route, nxt):
    seg = RUN_CURATOR_SRC.split("'%s'" % route)[1]
    return seg.split("'%s'" % nxt)[0]


class TestIssue296ServerGate(unittest.TestCase):
    def test_mutations_refuse_locked_with_reason(self):
        for route, nxt in (("/clip-excise", "/clip-unexcise"),
                           ("/clip-unexcise", "/draft-accept")):
            block = _block(route, nxt)
            self.assertIn('if target_clip.get("locked"):', block, route)
            self.assertNotIn('if not target_clip.get("locked"):', block,
                             route)
            self.assertIn("403", block, route)
            self.assertIn('"reason": "locked"', block, route)
            self.assertIn("Unlock clip to edit", block, route)

    def test_reads_stay_open_when_locked(self):
        # Viewing words/joins/ledger never requires unlock.
        for route, nxt in (("/clip-words", "/clip-joins"),
                           ("/clip-joins", "/clip-join-audio"),
                           ("/clip-join-audio", "/clip-excise")):
            block = _block(route, nxt)
            self.assertNotIn("403", block, route)
            self.assertNotIn('target_clip.get("locked")', block, route)


class TestIssue296ClientGate(unittest.TestCase):
    def test_button_active_unlocked_disabled_locked(self):
        self.assertIn("const editingBtnHtml = !isLocked", CURATOR_HTML)
        self.assertIn("Locked — unlock clip to edit words", CURATOR_HTML)
        # The disabled copy carries the reason in its title.
        self.assertIn(
            "editing invalidates the Mosaic run and draft", CURATOR_HTML)

    def test_modal_refuses_locked_with_reason(self):
        start = CURATOR_HTML.index(
            "Issue 296: pre-lock gate — locked clips refuse")
        block = CURATOR_HTML[start:start + 600]
        self.assertIn("if (clip.locked)", block)
        self.assertIn("is locked — unlock it to edit words", block)
        # The open modal is the pre-lock surface.
        self.assertIn("unlocked — pre-lock editing", CURATOR_HTML)


if __name__ == "__main__":
    unittest.main()
