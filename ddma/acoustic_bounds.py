"""Shared acoustic boundary helpers (Issues 87/205, ingest-time use).

RETIRED on the render paths (Issue 208): the mux-video cut, Draft
compile, and transcript preview no longer call the word-start / word-end /
segment-boundary / render-end decision functions below. Whisper precision
alignment (ddma/whisper_precision.py) decides every speech bound from
selected-word identity; the ONLY acoustic step at render is the
gap-constrained zero-crossing polish (snap_to_zero_crossing, via the
precision polisher -- strictly inside the inter-word gap, never across
a word). The decision functions below remain SOLELY for ingest-time plan
building (parse_spoken_cue_tripartite_plan, cast_tripartite_plan_with_
gemini, build_rough_cut_segments), which is out of the Issue 208 scope.


Single source of truth for speech start/end resolution used by the CLI
cut path, the Draft compile path, the preview endpoint and the tests.
No GUI/C dependencies: RMS energy on 16 kHz PCM via the local ffmpeg
binary (the mhWaveEdit concept, pure Python implementation).

Rule: bounds only ever EXTEND through active speech into the RMS silence
valley (or to the next-segment guard); the final cut snaps to a
zero-crossing inside the valley. Stored plan segments are never mutated —
every consumer recomputes deterministically from the same inputs, so
preview, Draft, Mosaic-source audio and captions share one bound.
"""
import os
import subprocess
from typing import Dict, List, Optional, Tuple

def resolve_acoustic_word_end(raw_end: float, next_word_start: Optional[float] = None, audio_path: Optional[str] = None) -> float:
    """
    Extends a Whisper word end timestamp into the natural breath pause so trailing sibilants/plosives
    (e.g., "-es" in "senses") are never clipped in half.
    Uses an 180ms sibilant safety cushion clamped 40ms before next_word_start, refined by 16kHz PCM RMS energy if audio_path is available.
    """
    max_extend = min(0.32, max(0.0, (next_word_start - raw_end) - 0.04)) if next_word_start is not None else 0.22
    if max_extend <= 0.02:
        return round(raw_end, 2)
    default_ext = round(raw_end + min(0.18, max_extend), 2)
    if not audio_path or not os.path.exists(audio_path):
        return default_ext
    try:
        import numpy as np
        win_start = max(0.0, raw_end - 0.05)
        win_dur = 0.05 + max_extend
        p = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{win_start:.3f}", "-t", f"{win_dur:.3f}", "-i", audio_path, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        arr = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        if len(arr) < 160:
            return default_ext
        last_active_t = raw_end + min(0.12, max_extend)
        for i in range(800, len(arr) - 160, 160):
            rms = float(np.sqrt(np.mean(arr[i:i + 160] ** 2)))
            t_frame = win_start + (i + 160) / 16000.0
            if rms > 0.0020:
                last_active_t = t_frame + 0.03
        return round(min(raw_end + max_extend, max(raw_end + min(0.12, max_extend), last_active_t)), 2)
    except Exception:
        return default_ext


def resolve_acoustic_word_start(raw_start: float, prev_word_end: Optional[float] = None, audio_path: Optional[str] = None) -> float:
    """
    Extends a Whisper word start timestamp backward into the preceding breath/silence pause
    so initial consonants, plosives, and attack transients (e.g., 'Cl-' in 'Clip', 'P', 'T', 'S', 'Th-')
    are never cut in half.
    Uses a 120ms attack safety cushion clamped 40ms after prev_word_end, refined by 16kHz PCM RMS energy if audio_path is available.
    """
    max_backup = min(0.35, max(0.0, (raw_start - prev_word_end) - 0.04)) if prev_word_end is not None else min(0.25, max(0.0, raw_start))
    if max_backup <= 0.02:
        return round(raw_start, 2)
    default_start = round(max(0.0, raw_start - min(0.12, max_backup)), 2)
    if not audio_path or not os.path.exists(audio_path):
        return default_start
    try:
        import numpy as np
        win_start = max(0.0, raw_start - max_backup)
        win_dur = max_backup + 0.05
        p = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{win_start:.3f}", "-t", f"{win_dur:.3f}", "-i", audio_path, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        arr = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        if len(arr) < 160:
            return default_start

        start_sample = int(round(max_backup * 16000))
        onset_sample = start_sample
        frame_len = 160  # 10ms frame at 16kHz

        # Tolerance for brief intra-word silences (e.g. stop closures):
        # keep walking through up to 8 consecutive silent frames (80ms)
        # instead of breaking at the first one. Resets on speech. Clamps
        # below (win_start/raw_start) still bound the result.
        silent_frames = 0
        cur = start_sample
        while cur >= frame_len:
            frame = arr[cur - frame_len : cur]
            rms = float(np.sqrt(np.mean(frame ** 2)))
            if rms > 0.0020:
                cur -= frame_len
                onset_sample = cur
                silent_frames = 0
            else:
                silent_frames += 1
                if silent_frames > 8:
                    break
                cur -= frame_len

        cushion_samples = int(0.030 * 16000)  # 30ms pre-attack cushion into breath pause
        resolved_sample = max(0, onset_sample - cushion_samples)
        resolved_time = win_start + resolved_sample / 16000.0
        return round(min(raw_start, max(win_start, resolved_time)), 2)
    except Exception:
        return default_start


def resolve_segment_boundary(raw_w1_end: float, raw_w2_start: float, audio_path: Optional[str] = None) -> tuple:
    """
    Mutually-exclusive acoustic boundary resolver between two adjacent speech segments (Seg 1 end -> Seg 2 start):
    1. Scans 16kHz PCM audio between raw_w1_end and raw_w2_start to locate the minimum-RMS silence valley.
    2. Prioritizes the second segment's first word onset (`w2_start`), ensuring the starting word of Seg 2
       is 100% captured in Seg 2 and never bleeds into the end of Seg 1.
    3. Clamps Seg 1's end (`w1_end`) strictly at or before the silence valley (`w1_end <= valley_t <= w2_start`),
       guaranteeing zero word repetition across segment boundaries.
    """
    if not audio_path or not os.path.exists(audio_path):
        mid = round((raw_w1_end + max(raw_w1_end, raw_w2_start)) / 2.0, 2)
        w2_s = resolve_acoustic_word_start(max(raw_w2_start, mid), prev_word_end=raw_w1_end)
        w1_e = resolve_acoustic_word_end(raw_w1_end, next_word_start=w2_s)
        if w1_e > w2_s:
            w1_e = mid
            w2_s = mid
        return w1_e, w2_s

    try:
        import numpy as np
        win_start = max(0.0, raw_w1_end - 0.05)
        win_end = max(raw_w2_start + 0.05, raw_w1_end + 0.35)
        p = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{win_start:.3f}", "-t", f"{win_end - win_start:.3f}", "-i", audio_path, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        arr = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        valley_t = (raw_w1_end + max(raw_w1_end, raw_w2_start)) / 2.0
        min_rms = 999.0
        search_lo = raw_w1_end - 0.02
        search_hi = max(raw_w2_start + 0.02, raw_w1_end + 0.32)
        for i in range(0, max(1, len(arr) - 160), 80):
            t_cur = win_start + (i + 80) / 16000.0
            if search_lo <= t_cur <= search_hi:
                rms = float(np.sqrt(np.mean(arr[i:i + 160] ** 2)))
                if rms < min_rms:
                    min_rms = rms
                    valley_t = t_cur

        eff_w2_start = max(raw_w2_start, valley_t)
        w2_start = resolve_acoustic_word_start(eff_w2_start, prev_word_end=raw_w1_end, audio_path=audio_path)
        w2_start = max(round(valley_t, 2), w2_start)
        w1_end = resolve_acoustic_word_end(raw_w1_end, next_word_start=w2_start, audio_path=audio_path)
        w1_end = min(round(valley_t, 2), w1_end, w2_start)
        return round(w1_end, 2), round(w2_start, 2)
    except Exception:
        mid = round((raw_w1_end + max(raw_w1_end, raw_w2_start)) / 2.0, 2)
        return mid, mid

QUIET_RMS = 0.0020
VALLEY_FRAMES = 12
FRAME_HOP = 160
SAMPLE_RATE = 16000


def _decode_mono_16k(audio_path, ss, dur):
    """Decode [ss, ss+dur) to mono 16k float32 in [-1, 1]. Returns [] on failure."""
    import numpy as np
    try:
        p = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "%.3f" % max(0.0, ss),
             "-t", "%.3f" % max(0.01, dur), "-i", audio_path,
             "-f", "s16le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        arr = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        return arr
    except Exception:
        import numpy as _np
        return _np.array([], dtype=_np.float32)


def _frame_rms(arr, i):
    import numpy as np
    seg = arr[i:i + FRAME_HOP]
    if len(seg) < FRAME_HOP:
        return 0.0
    return float(np.sqrt(np.mean(seg ** 2)))


def snap_to_zero_crossing(audio_path, t, window=0.02):
    """Snap t to the nearest sign change within +-window seconds.

    Returns (snapped_t, moved). Falls back to t when undecodable or when
    no sign change exists in the window.
    """
    try:
        arr = _decode_mono_16k(audio_path, t - window - 0.03, 2 * window + 0.06)
        if len(arr) < FRAME_HOP * 2:
            return round(t, 3), False
        import numpy as np
        center = len(arr) // 2
        span = int(window * SAMPLE_RATE)
        best, best_dist = None, None
        lo = max(1, center - span)
        hi = min(len(arr) - 1, center + span)
        for i in range(lo, hi):
            if arr[i - 1] == 0 or arr[i] == 0 or (arr[i - 1] < 0) != (arr[i] < 0):
                d = abs(i - center)
                if best_dist is None or d < best_dist:
                    best_dist, best = d, i
        if best is None:
            return round(t, 3), False
        snapped = t + (best - center) / SAMPLE_RATE
        return round(snapped, 3), abs(snapped - t) > 1e-9
    except Exception:
        return round(t, 3), False


def words_in_range(chunks, start, end, pad=0.5):
    """Flatten caption_chunks words overlapping [start-pad, end+pad]."""
    out = []
    for ch in (chunks or []):
        for w in (ch.get("words") or []):
            try:
                ws, we = float(w.get("start")), float(w.get("end"))
            except (TypeError, ValueError):
                continue
            if we >= start - pad and ws <= end + pad and str(w.get("word") or "").strip():
                out.append({"word": str(w.get("word")), "start": ws, "end": we})
    out.sort(key=lambda d: d["start"])
    return out


def resolve_segment_end_for_render(s_end, next_guard_start=None, audio_path=None,
                                   words=None):
    """Resolve one speech segment end for exact-cut rendering (Issue 205).

    Searches forward from the stored end through active speech/sibilance
    to the RMS silence valley (anchored past the last overlapping word
    when word timings are given), then snaps to a zero-crossing inside
    the valley. Bounds only extend; the cut never moves earlier than the
    stored end and never reaches the next guard.

    Returns (end, reports, warning). warning is None on the clean path.
    """
    reports, warning = [], None
    try:
        s_end = float(s_end)
    except (TypeError, ValueError):
        return 0.0, reports, "unparseable stored end - kept as 0.0"
    if audio_path is None or not os.path.exists(audio_path):
        return round(s_end, 2), reports, "no audio to resolve against - stored end kept"
    anchor = s_end
    if words:
        try:
            wends = [float(w.get("end")) for w in words
                     if float(w.get("start", 0.0)) <= s_end + 0.5
                     and float(w.get("end", 0.0)) >= s_end - 1.0]
            if wends:
                anchor = max(s_end, max(wends))
        except (TypeError, ValueError):
            pass
    if next_guard_start is not None:
        try:
            guard = float(next_guard_start) - 0.02
        except (TypeError, ValueError):
            guard = None
    else:
        guard = None
    cap = anchor + 2.0
    if guard is not None:
        cap = min(cap, guard)
    if cap <= anchor + 1e-9:
        return round(s_end, 2), reports, "guard at/before stored end - stored end kept"
    arr = _decode_mono_16k(audio_path, anchor - 0.05, (cap - anchor) + 0.10)
    if len(arr) < FRAME_HOP * (VALLEY_FRAMES + 1):
        return round(s_end, 2), reports, "audio undecodable - stored end kept"
    base = anchor - 0.05
    n_frames = len(arr) // FRAME_HOP
    quiet_run, valley_t, last_active = 0, None, anchor
    for f in range(n_frames):
        t0 = base + f * FRAME_HOP / SAMPLE_RATE
        if t0 < anchor - 1e-9:
            continue
        r = _frame_rms(arr, f * FRAME_HOP)
        if r > QUIET_RMS:
            quiet_run = 0
            last_active = t0 + FRAME_HOP / SAMPLE_RATE
        else:
            quiet_run += 1
            if quiet_run >= VALLEY_FRAMES and valley_t is None:
                valley_t = t0 - (VALLEY_FRAMES - 1) * FRAME_HOP / SAMPLE_RATE
                break
    if valley_t is not None:
        end = valley_t
        reports.append("render-end: stored %.2f -> valley %.2f (anchor %.2f)"
                       % (s_end, valley_t, anchor))
    else:
        end = min(last_active + 0.18, cap)
        warning = ("no 120ms silence valley within %.1fs of %.2f - "
                   "kept last-active +0.18s cushion" % (cap - anchor, s_end))
        reports.append("render-end: stored %.2f -> last-active %.2f (no valley)"
                       % (s_end, end))
    if guard is not None and end > guard:
        end = guard
        warning = (warning + "; " if warning else "") + "clamped to next-segment guard"
    if end < s_end:
        end = s_end
    snapped, moved = snap_to_zero_crossing(audio_path, end)
    if moved:
        reports.append("render-end: zero-cross snap %.3f -> %.3f" % (end, snapped))
        end = snapped
    if end - s_end > 1.0:
        w2 = ("too-far extension (+%.2fs) - stored bound may be mid-word; "
              "kept valley result" % (end - s_end))
        warning = (warning + "; " + w2) if warning else w2
    return round(end, 3), reports, warning


def resolved_bounds_for_segments(segments, audio_path, chunks=None):
    """Apply render-time end resolution to every audio segment.

    segments: plan-style [{"type","start","end",...}] (episode-time base,
    matching audio_path). chunks: optional caption_chunks for word anchors.
    Returns ({seg_idx: (start, end)}, reports, warnings). Starts are left
    untouched (start resolution lives in the cut back-off / plan build).
    """
    out, reports, warnings = {}, [], []
    audio_idx = [i for i, s in enumerate(segments)
                 if str(s.get("type") or "") == "audio"]
    for pos, i in enumerate(audio_idx):
        seg = segments[i]
        try:
            s_end = float(seg.get("end"))
        except (TypeError, ValueError):
            continue
        guard = None
        if pos + 1 < len(audio_idx):
            try:
                guard = float(segments[audio_idx[pos + 1]].get("start"))
            except (TypeError, ValueError):
                guard = None
        words = None
        if chunks:
            try:
                s_start = float(seg.get("start"))
                words = words_in_range(chunks, s_start - 0.5, s_end + 3.5)
            except (TypeError, ValueError):
                words = None
        end, rep, warn = resolve_segment_end_for_render(s_end, guard, audio_path, words)
        try:
            s_start = float(seg.get("start"))
        except (TypeError, ValueError):
            s_start = 0.0
        out[i] = (s_start, end)
        reports.extend(rep)
        if warn:
            warnings.append("seg %d: %s" % (i, warn))
        if abs(end - s_end) > 1e-9:
            reports.append("render-end: seg %d stored %.2f -> resolved %.3f"
                           % (i, s_end, end))
    return out, reports, warnings
