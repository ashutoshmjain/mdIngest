#!/usr/bin/env python3
"""Issue 284 — vertical player stage (9:16) for 253+, horizontal fallback.

Contract:
- No formats (or no vertical entry) -> legacy square-stage output,
  byte-for-byte (pre-253 pages untouched).
- Vertical entries -> 9:16 initial stage when the first clip is vertical,
  per-clip v:1 flags, select() switches aspectRatio 9/16 <-> 16/9,
  select() re-fits the list after the aspect switch.
- Horizontal fallback clips carry no v flag and play 16:9.
- Mobile column stacks (column-reverse) retained, no overflow
  (max-width + height auto on the video element).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'ingest'))

import clips_player as cp


def _clips():
    return [(0, '253-0 A', 'ddma/docs/episodes/253/clips/253-0-vertical.mp4'),
            (4, '253-4 B', 'ddma/docs/episodes/253/clips/253-4.mp4')]


class VerticalStageTest(unittest.TestCase):
    def test_legacy_no_formats_square_stage(self):
        clips = _clips()
        block = cp.render_player_block(253, clips, trailer=cp.EP_SOCIALS_TRAILER)
        self.assertIn('aspect-ratio: 1/1;', block)
        self.assertNotIn('v: 1', block)
        self.assertNotIn('aspectRatio', block)

    def test_legacy_empty_formats_matches_none(self):
        clips = _clips()
        a = cp.render_player_block(253, clips, trailer=cp.EP_SOCIALS_TRAILER)
        b = cp.render_player_block(253, clips, trailer=cp.EP_SOCIALS_TRAILER,
                                   formats={})
        self.assertEqual(a, b)

    def test_legacy_all_horizontal_matches_none(self):
        clips = _clips()
        a = cp.render_player_block(253, clips, trailer=cp.EP_SOCIALS_TRAILER)
        b = cp.render_player_block(253, clips, trailer=cp.EP_SOCIALS_TRAILER,
                                   formats={0: 'horizontal', 4: 'horizontal'})
        self.assertEqual(a, b)

    def test_vertical_first_clip_stage_9_16(self):
        block = cp.render_player_block(
            253, _clips(), trailer=cp.EP_SOCIALS_TRAILER,
            formats={0: 'vertical', 4: 'horizontal'})
        self.assertIn('aspect-ratio: 9/16;', block)
        self.assertIn('object-fit: contain;', block)

    def test_horizontal_first_clip_stage_16_9(self):
        clips = [(4, '253-4 B', 'ddma/docs/episodes/253/clips/253-4.mp4'),
                 (0, '253-0 A', 'ddma/docs/episodes/253/clips/253-0-vertical.mp4')]
        block = cp.render_player_block(
            253, clips, trailer=cp.EP_SOCIALS_TRAILER,
            formats={0: 'vertical', 4: 'horizontal'})
        self.assertIn('aspect-ratio: 16/9;', block)

    def test_vertical_flag_only_on_vertical_clips(self):
        block = cp.render_player_block(
            253, _clips(), trailer=cp.EP_SOCIALS_TRAILER,
            formats={0: 'vertical', 4: 'horizontal'})
        self.assertIn('253-0-vertical.mp4", cap: "253-0 A", v: 1', block)
        self.assertIn('{ src: "ddma/docs/episodes/253/clips/253-4.mp4", '
                      'cap: "253-4 B" },', block)

    def test_select_switches_aspect_and_refits(self):
        block = cp.render_player_block(
            253, _clips(), trailer=cp.EP_SOCIALS_TRAILER,
            formats={0: 'vertical', 4: 'horizontal'})
        self.assertIn(
            "player.style.aspectRatio = clips[n].v ? '9 / 16' : '16 / 9';",
            block)
        self.assertIn('if (window.oph_clip_fit) window.oph_clip_fit();', block)

    def test_mobile_stack_retained_no_overflow(self):
        block = cp.render_player_block(
            253, _clips(), trailer=cp.EP_SOCIALS_TRAILER,
            formats={0: 'vertical', 4: 'horizontal'})
        self.assertIn('.oph-cliplist-wrap { flex-direction: column-reverse; }',
                      block)
        self.assertIn('max-width: 100%; height: auto;', block)


if __name__ == '__main__':
    unittest.main()
