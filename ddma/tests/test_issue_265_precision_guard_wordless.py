"""Issue 265 — precision must not cut into episode-wordless audio; real intro
offset everywhere; no silent partial excision; guard visible in Cutroom.

Root cause (252-13 "ina"): the precision fresh pass stretched the "the"
onset back to touch the guard word; the cut moved 0.36s early into
untranscribed speech; the timeline mapped the Draft selection with the old
2.0 intro assumption, persisting 0.07s as if it were the 0.52s selection.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO_ROOT, 'ddma'))

import draft_waveform as DW  # noqa: E402
import whisper_precision as WP  # noqa: E402


def _sine_wav(path, parts, rate=16000):
    """parts: [(seconds, amplitude)] sine 440Hz or silence (amp 0)."""
    import numpy as np
    sig = np.concatenate([
        (np.sin(2 * np.pi * 440.0 * np.arange(int(d * rate)) / rate) * a).astype(np.float32)
        if a > 0 else np.zeros(int(d * rate), dtype=np.float32)
        for d, a in parts
    ])
    pcm = (sig * 32767).astype(np.int16)
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return path


def _fixture_clip(intro_offset=1.7):
    clip = {
        'num': 99,
        'title': 'Fixture',
        'segments': [
            {'type': 'audio', 'start': 10.0, 'end': 12.0, 'duration': 2.0,
             'text': 'hello world one two three four'},
            {'type': 'music', 'duration': 5.5, 'fade_out': 2.0, 'overlap': 1.0,
             'file': 'sting.mp3'},
            {'type': 'audio', 'start': 20.0, 'end': 23.0, 'duration': 3.0,
             'text': 'second part here now then'},
        ],
    }
    if intro_offset is not None:
        clip['intro_offset'] = intro_offset
    return clip


class Issue265PinTests(unittest.TestCase):
    def test_wordless_gap_pin_speech_vs_silence(self):
        tmp = tempfile.mkdtemp(prefix='i265_')
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, 'gap.wav')
        _sine_wav(p, [(0.5, 0.0), (0.4, 0.2), (0.5, 0.0)])
        # Speech burst in the gap -> pin.
        self.assertTrue(WP.wordless_gap_has_speech(p, 0.5, 0.9))
        # True silence -> no pin.
        self.assertFalse(WP.wordless_gap_has_speech(p, 0.0, 0.5))
        self.assertFalse(WP.wordless_gap_has_speech(p, 1.2, 1.4))
        # Empty/inverted range -> no pin, never raises.
        self.assertFalse(WP.wordless_gap_has_speech(p, 0.5, 0.5))
        self.assertFalse(WP.wordless_gap_has_speech(os.path.join(tmp, 'nope.wav'), 0.0, 0.5))

    def test_polish_stays_inside_gap(self):
        tmp = tempfile.mkdtemp(prefix='i265_')
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, 'w.wav')
        _sine_wav(p, [(0.5, 0.15), (0.5, 0.0), (0.5, 0.15)])
        cut, moved, _note = WP.polish_in_gap(p, 0.4, 0.2, 0.6)
        self.assertGreaterEqual(cut, 0.2)
        self.assertLessEqual(cut, 0.6)

    def test_polish_end_never_crosses_guard(self):
        tmp = tempfile.mkdtemp(prefix='i265_')
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, 'e.wav')
        _sine_wav(p, [(0.3, 0.15), (0.4, 0.0), (0.5, 0.15)])
        # Word ends 0.30, guard word starts 0.45 (mid-silence): extension
        # must stop at guard - 20ms even though energy resumes after.
        cut, _moved, _note = WP.polish_end_for_phoneme_tail(p, 0.30, 0.45)
        self.assertLessEqual(cut, 0.43)


class Issue265IntroTests(unittest.TestCase):
    def _timeline(self, intro_offset, **kw):
        tmp = tempfile.mkdtemp(prefix='i265t_')
        self.addCleanup(shutil.rmtree, tmp, True)
        audio = os.path.join(tmp, 'a.wav')
        _sine_wav(audio, [(15.0, 0.05)])
        clip = _fixture_clip(intro_offset)
        args = dict(audio_path=audio, clip=clip, pad_s=0.5, num_bins=8,
                    run_precision=False)
        args.update(kw)
        return DW.build_mux_timeline_and_waveforms(**args)

    def test_intro_from_clip_no_explicit_arg(self):
        # Production caller path: no explicit intro arg (as in run_curator).
        wf = self._timeline(1.7)
        self.assertEqual(wf['intro_duration'], 1.7)
        segs = wf['segments']
        self.assertAlmostEqual(segs[0]['mux_start'], 0.0, places=2)
        # Intro-relative mapping proof through the production map path:
        # clip [2.2, 3.2] lands 0.5-1.5s into seg0's stored [10.0, 12.0].
        m = DW.map_clip_excision_to_segments(2.2, 3.2, segs, intro_duration_s=1.7)
        self.assertAlmostEqual(m[0]['start_s'], 10.5, places=2)
        self.assertAlmostEqual(m[0]['end_s'], 11.5, places=2)

    def test_intro_explicit_wins(self):
        wf = self._timeline(1.7, intro_duration_s=2.5)
        self.assertEqual(wf['intro_duration'], 2.5)

    def test_intro_missing_falls_back_packaging(self):
        wf = self._timeline(None)
        self.assertEqual(wf['intro_duration'], 1.7)

    def test_loud_defaults(self):
        with self.assertRaises(ValueError):
            DW.map_clip_excision_to_segments(1.0, 2.0, [], intro_duration_s=None)
        with self.assertRaises(ValueError):
            DW.build_transition_windows('', [], intro_duration_s=None)
        with self.assertRaises(ValueError):
            DW._build_compact_caption_lines([], intro_duration_s=None)

    def test_252_13_selection_maps_with_real_intro(self):
        # 252-13 shape: stored seg0 [2198.38, ...], selection [1.55, 2.07]
        # in clip time, intro 1.7. Full 0.52s cannot map (0.15s is pre-intro).
        clip = {
            'num': 13, 'title': 'Reality check', 'intro_offset': 1.7,
            'segments': [
                {'type': 'audio', 'start': 2198.38, 'end': 2205.58,
                 'duration': 7.2,
                 'text': 'the forensic reality check here now then'},
                {'type': 'music', 'duration': 5.5, 'fade_out': 2.0,
                 'overlap': 1.0, 'file': 'sting.mp3'},
            ],
        }
        segs = [{'type': 'audio', 'seg_index': 0, 'start': 2198.38,
                 'end': 2205.58, 'duration': 7.2, 'mux_start': 0.0,
                 'mux_end': 7.2, 'precision': {'cut_start': 2198.38,
                 'stored_start': 2198.38, 'delta_start': 0.0, 'warnings': []}}]
        res = DW.apply_clip_excision(1.55, 2.07, segs, intro_duration_s=1.7)
        self.assertEqual(res['selected_s'], 0.52)
        self.assertAlmostEqual(res['mapped_s'], 0.37, places=2)
        self.assertFalse(res['refused'])
        self.assertIsNotNone(res['warning'])
        self.assertIn('1.55', res['warning'])
        self.assertEqual(res['mapped'][0]['seg_index'], 0)
        self.assertAlmostEqual(res['mapped'][0]['start_s'], 2198.38, places=2)


class Issue265CoverageTests(unittest.TestCase):
    def _segs(self):
        return [{'type': 'audio', 'seg_index': 0, 'start': 100.0,
                 'end': 110.0, 'duration': 10.0, 'mux_start': 0.0,
                 'mux_end': 10.0}]

    def test_full_cover_no_warning(self):
        res = DW.apply_clip_excision(1.7 + 2.0, 1.7 + 4.0, self._segs(),
                                     intro_duration_s=1.7)
        self.assertFalse(res['refused'])
        self.assertIsNone(res['warning'])
        self.assertAlmostEqual(res['mapped_s'], res['selected_s'], places=2)

    def test_unmapped_only_refuses(self):
        segs = self._segs() + [{'type': 'music', 'seg_index': 1, 'duration': 5.5,
                                'mux_start': 10.0, 'mux_end': 15.0}]
        res = DW.apply_clip_excision(1.7 + 11.0, 1.7 + 13.0, segs,
                                     intro_duration_s=1.7)
        self.assertTrue(res['refused'])
        self.assertEqual(res['mapped'], [])
        self.assertIn('nothing persisted', res['warning'])

    def test_empty_selection_no_refusal(self):
        res = DW.apply_clip_excision(5.0, 5.0, self._segs(), intro_duration_s=1.7)
        self.assertFalse(res['refused'])
        self.assertIsNone(res['warning'])


class Issue265CacheTests(unittest.TestCase):
    def test_v4_key_differs_from_v3(self):
        v3, v4 = 'v3-tail-rms-polish', WP.CACHE_VERSION
        self.assertNotEqual(v3, v4)
        old = WP.CACHE_VERSION
        try:
            WP.CACHE_VERSION = v3
            k3 = WP._disk_cache_key('/a.mp3', 1.0, 2.0, 'm', 'text')
        finally:
            WP.CACHE_VERSION = old
        k4 = WP._disk_cache_key('/a.mp3', 1.0, 2.0, 'm', 'text')
        self.assertNotEqual(k3, k4)
        # A stale v3 file on disk is ignored by the v4 lookup.
        tmp = tempfile.mkdtemp(prefix='i265c_')
        self.addCleanup(shutil.rmtree, tmp, True)
        with open(os.path.join(tmp, k3 + '.json'), 'w', encoding='utf-8') as f:
            f.write('{"cut_start": 0.0}')
        orig = WP._cache_dir
        WP._cache_dir = lambda: tmp
        try:
            self.assertIsNone(WP._disk_cache_get(k4))
        finally:
            WP._cache_dir = orig


class Issue265LiveAudioTests(unittest.TestCase):
    def _canonical_audio(self):
        for p in (os.path.join(REPO_ROOT, 'ddma', 'projects', 'episode_252', '252.m4a'),
                  os.path.join(REPO_ROOT, 'src', 'ddma', 'docs', 'episodes', '252', 'podcast_252.mp3')):
            if os.path.exists(p):
                return p
        return None

    def test_pin_holds_on_real_252_13_audio(self):
        audio = self._canonical_audio()
        if not audio:
            self.skipTest('no 252 canonical audio in this clone')
        try:
            from faster_whisper import WhisperModel  # noqa
        except Exception:
            self.skipTest('faster-whisper not installed')
        plan_path = os.path.join(REPO_ROOT, 'ddma', 'projects',
                                 'episode_252', 'plan.json')
        if not os.path.exists(plan_path):
            self.skipTest('no 252 plan in this clone')
        import json
        with open(plan_path, encoding='utf-8') as f:
            plan = json.load(f)
        clips = plan if isinstance(plan, list) else plan.get('clips', [])
        clip = next((c for c in clips if str(c.get('num')) == '13'), None)
        if not clip or not (clip.get('segments') or [{}])[0].get('text'):
            self.skipTest('no 252-13 design in this plan')
        seg = clip['segments'][0]
        out = WP.precision_bounds_for_segment(
            audio, float(seg['start']), float(seg['end']), seg['text'])
        self.assertEqual(out['cut_start'], float(seg['start']))
        self.assertTrue(any('pinned' in str(w) for w in out.get('warnings', [])),
                        out.get('warnings'))


class Issue265WiringTests(unittest.TestCase):
    def test_accept_path_uses_precision_and_reports(self):
        src = open(os.path.join(REPO_ROOT, 'ddma', 'scratch', 'run_curator.py'),
                   encoding='utf-8').read()
        self.assertIn('run_precision=True', src)
        self.assertIn('apply_clip_excision', src)
        self.assertIn('"warnings"', src)
        self.assertIn('"persisted_s"', src)

    def test_guard_in_waveform_payload(self):
        src = open(os.path.join(REPO_ROOT, 'ddma', 'draft_waveform.py'),
                   encoding='utf-8').read()
        self.assertIn('precision_guard', src)


if __name__ == '__main__':
    unittest.main()
