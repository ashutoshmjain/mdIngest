"""Issue 250: Sample-accurate, RMS-refined, zero-crossing podcast cut & sting boundaries.

Implements Rules 1-8 without a second Whisper run and without mutating ddma render paths:
  1. Existing transcript identifies retained word before/after cut, removed span, and guards.
  2. Acoustic RMS check on original decoded PCM audio finds true speech attack/tail & silence valley.
  3. Preserves full retained word head/tail plus natural silence pad (default 35ms).
  4. Final splice snaps to a zero-crossing inside the silence valley.
  5. Speech stays full volume with hard boundaries (ZERO afade in/out on speech).
  6. Fades apply ONLY to music/stings (fade-out); speech enters at full volume.
  7. Ambiguous boundaries (no clean silence valley) are reported visibly in the audit.
  8. Sample-accurate PCM WAV slicing eliminates AAC/M4A fast-seek drift.
"""
from __future__ import annotations

import os
import wave
from pathlib import Path
from typing import Any

import numpy as np

AMBIGUOUS_RMS_THRESHOLD = 0.018
SILENCE_FLOOR_MIN = 0.0030
SILENCE_PAD_S = 0.035
FRAME_MS = 10
HOP_MS = 5
ZERO_CROSS_WINDOW_S = 0.015


def load_wav_mono(wav_path: str | Path) -> tuple[np.ndarray, int]:
    """Read a 16-bit PCM WAV into a float32 mono array in [-1, 1] and sample rate."""
    with wave.open(str(wav_path), "rb") as wf:
        n_ch = wf.getnchannels()
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if n_ch > 1:
        arr = arr.reshape(-1, n_ch).mean(axis=1)
    return arr, sr


def snap_sample_to_zero_crossing(
    mono: np.ndarray,
    sr: int,
    target_sample: int,
    lo_sample: int,
    hi_sample: int,
    window_s: float = ZERO_CROSS_WINDOW_S,
) -> int:
    """Snap target_sample to the nearest zero-crossing inside [lo_sample, hi_sample]."""
    n = len(mono)
    lo = max(1, min(n - 1, lo_sample))
    hi = max(lo, min(n - 1, hi_sample))
    center = max(lo, min(hi, int(target_sample)))
    span = int(round(window_s * sr))
    s_lo = max(lo, center - span)
    s_hi = min(hi, center + span)

    best_idx = center
    best_dist = None
    # Vectorized sign-change detection in [s_lo, s_hi]
    seg_prev = mono[s_lo - 1 : s_hi]
    seg_curr = mono[s_lo : s_hi + 1]
    crossings = np.flatnonzero((seg_prev == 0.0) | (seg_curr == 0.0) | ((seg_prev < 0.0) != (seg_curr < 0.0)))
    if len(crossings) > 0:
        abs_indices = s_lo + crossings
        dists = np.abs(abs_indices - center)
        best_idx = int(abs_indices[int(np.argmin(dists))])
        return best_idx
    # Fallback: lowest-amplitude sample in window
    best_idx = int(s_lo + int(np.argmin(np.abs(mono[s_lo : s_hi + 1]))))
    return best_idx


def find_silence_valley_and_zero_cross(
    mono: np.ndarray,
    sr: int,
    win_start_s: float,
    win_end_s: float,
    prefer: str = "mid",
    pad_s: float = SILENCE_PAD_S,
) -> dict[str, Any]:
    """Locate the true silence valley inside [win_start_s, win_end_s] and snap to zero-crossing.

    prefer:
      - 'after_retained': preserve full tail of retained word on the LEFT + pad_s into valley.
      - 'before_retained': preserve full attack of retained word on the RIGHT - pad_s into valley.
      - 'mid': lowest-RMS point inside the silence valley (for sting split points).
    """
    n = len(mono)
    dur_total = n / float(sr) if sr > 0 else 0.0
    ws = max(0.0, min(dur_total, float(win_start_s)))
    we = max(ws, min(dur_total, float(win_end_s)))
    lo_s = int(round(ws * sr))
    hi_s = int(round(we * sr))

    frame_len = max(1, int(round(sr * FRAME_MS / 1000.0)))
    hop_len = max(1, int(round(sr * HOP_MS / 1000.0)))

    if hi_s - lo_s < frame_len:
        mid_s = snap_sample_to_zero_crossing(mono, sr, (lo_s + hi_s) // 2, lo_s, hi_s)
        rms = float(np.sqrt(np.mean(mono[lo_s : max(lo_s + 1, hi_s)] ** 2))) if hi_s > lo_s else 0.0
        return {
            "sample": mid_s,
            "time": round(mid_s / float(sr), 4),
            "min_rms": round(rms, 5),
            "ambiguous": rms > AMBIGUOUS_RMS_THRESHOLD,
            "reason": "narrow search window" if rms > AMBIGUOUS_RMS_THRESHOLD else "",
        }

    # Compute 10ms RMS envelope with 5ms hop
    starts = np.arange(lo_s, hi_s - frame_len + 1, hop_len)
    rms_vals = np.array(
        [float(np.sqrt(np.mean(mono[s : s + frame_len] ** 2))) for s in starts],
        dtype=np.float32,
    )
    min_idx = int(np.argmin(rms_vals))
    min_rms = float(rms_vals[min_idx])
    ambiguous = min_rms > AMBIGUOUS_RMS_THRESHOLD
    valley_thresh = max(SILENCE_FLOOR_MIN, min_rms * 2.5)
    pad_samples = int(round(pad_s * sr))

    # Find indices considered silent (inside valley)
    silent_mask = rms_vals <= valley_thresh
    if not np.any(silent_mask):
        target_s = int(starts[min_idx] + frame_len // 2)
    else:
        if prefer == "after_retained":
            # Keep full tail of left retained word: find first silent frame at or after last active frame before valley
            # Walk forward from min_idx? Wait: find the start of the contiguous silent run containing min_idx
            run_lo = min_idx
            while run_lo > 0 and silent_mask[run_lo - 1]:
                run_lo -= 1
            run_hi = min_idx
            while run_hi + 1 < len(rms_vals) and silent_mask[run_hi + 1]:
                run_hi += 1
            valley_start_s = int(starts[run_lo])
            valley_end_s = int(starts[run_hi] + frame_len)
            target_s = min(valley_end_s, valley_start_s + pad_samples)
            lo_clamp, hi_clamp = valley_start_s, valley_end_s
        elif prefer == "before_retained":
            # Keep full attack of right retained word: start of contiguous silent run containing min_idx
            run_lo = min_idx
            while run_lo > 0 and silent_mask[run_lo - 1]:
                run_lo -= 1
            run_hi = min_idx
            while run_hi + 1 < len(rms_vals) and silent_mask[run_hi + 1]:
                run_hi += 1
            valley_start_s = int(starts[run_lo])
            valley_end_s = int(starts[run_hi] + frame_len)
            target_s = max(valley_start_s, valley_end_s - pad_samples)
            lo_clamp, hi_clamp = valley_start_s, valley_end_s
        else:
            # 'mid': deepest point of silence valley
            run_lo = min_idx
            while run_lo > 0 and silent_mask[run_lo - 1]:
                run_lo -= 1
            run_hi = min_idx
            while run_hi + 1 < len(rms_vals) and silent_mask[run_hi + 1]:
                run_hi += 1
            lo_clamp = int(starts[run_lo])
            hi_clamp = int(starts[run_hi] + frame_len)
            target_s = int(starts[min_idx] + frame_len // 2)

        snapped = snap_sample_to_zero_crossing(mono, sr, target_s, lo_clamp, hi_clamp)
        return {
            "sample": snapped,
            "time": round(snapped / float(sr), 4),
            "min_rms": round(min_rms, 5),
            "ambiguous": ambiguous,
            "reason": (f"no clean silence valley (min_rms={min_rms:.4f})" if ambiguous else ""),
        }

    snapped = snap_sample_to_zero_crossing(mono, sr, target_s, lo_s, hi_s)
    return {
        "sample": snapped,
        "time": round(snapped / float(sr), 4),
        "min_rms": round(min_rms, 5),
        "ambiguous": ambiguous,
        "reason": (f"no clean silence valley (min_rms={min_rms:.4f})" if ambiguous else ""),
    }


def _neighbor_words(words: list[dict], t: float) -> tuple[dict | None, dict | None]:
    before = [w for w in words if float(w.get("end", 0.0)) <= t + 0.03]
    after = [w for w in words if float(w.get("start", 0.0)) >= t - 0.03]
    return (before[-1] if before else None), (after[0] if after else None)


def refine_podcast_boundaries(
    wav_path: str | Path,
    words: list[dict],
    merged_cuts: list[list[float]],
    sting_times: list[float],
    total_dur: float | None = None,
) -> tuple[list[tuple[float, float]], list[float], list[dict[str, Any]]]:
    """Refine every cut boundary and sting split point using RMS + zero-crossing on PCM WAV.

    Returns (refined_cuts, refined_sting_times, audit_entries).
    """
    mono, sr = load_wav_mono(wav_path)
    dur = float(total_dur) if (total_dur and total_dur > 0) else (len(mono) / float(sr))
    words = sorted(words or [], key=lambda w: float(w.get("start", 0.0)))
    audit: list[dict[str, Any]] = []

    refined_cuts: list[tuple[float, float]] = []
    for idx, (cs, ce) in enumerate(merged_cuts):
        cs = float(cs)
        ce = float(ce)

        # --- Cut START (preserve left retained word tail) ---
        if cs <= 0.05:
            new_cs = 0.0
            audit.append({
                "kind": "cut_start", "index": idx, "raw_t": round(cs, 3), "refined_t": 0.0,
                "delta_ms": round((0.0 - cs) * 1000.0, 1),
                "left_word": "", "right_word": "", "min_rms": 0.0, "ambiguous": False, "reason": "start_of_file",
            })
        else:
            lw, rw = _neighbor_words(words, cs)
            l_end = float(lw["end"]) if lw else cs
            r_start = float(rw["start"]) if rw else cs
            r_end = float(rw["end"]) if rw else (cs + 0.4)
            # If Whisper gave 0 gap, scan slightly into the removed word's leading pause
            if r_start - l_end < 0.08:
                win_lo = max(0.0, l_end - 0.02)
                win_hi = min(ce, max(r_start + 0.25, r_start + 0.65 * max(0.0, r_end - r_start)))
            else:
                win_lo = max(0.0, l_end)
                win_hi = min(ce, r_start)
            res = find_silence_valley_and_zero_cross(mono, sr, win_lo, win_hi, prefer="after_retained", pad_s=0.050)
            new_cs = res["time"]
            audit.append({
                "kind": "cut_start", "index": idx, "raw_t": round(cs, 3), "refined_t": new_cs,
                "delta_ms": round((new_cs - cs) * 1000.0, 1),
                "left_word": str((lw or {}).get("word") or "").strip(),
                "right_word": str((rw or {}).get("word") or "").strip(),
                "min_rms": res["min_rms"], "ambiguous": res["ambiguous"], "reason": res["reason"],
            })

        # --- Cut END (preserve right retained word attack) ---
        if ce >= dur - 0.05:
            new_ce = round(dur, 4)
            audit.append({
                "kind": "cut_end", "index": idx, "raw_t": round(ce, 3), "refined_t": new_ce,
                "delta_ms": round((new_ce - ce) * 1000.0, 1),
                "left_word": "", "right_word": "", "min_rms": 0.0, "ambiguous": False, "reason": "end_of_file",
            })
        else:
            lw, rw = _neighbor_words(words, ce)
            l_start = float(lw["start"]) if lw else (ce - 0.4)
            l_end = float(lw["end"]) if lw else ce
            r_start = float(rw["start"]) if rw else ce
            if r_start - l_end < 0.08:
                win_lo = max(new_cs, min(l_end - 0.25, l_end - 0.55 * max(0.0, l_end - l_start)))
                win_hi = min(dur, r_start + 0.02)
            else:
                win_lo = max(new_cs, l_end)
                win_hi = min(dur, r_start)
            res = find_silence_valley_and_zero_cross(mono, sr, win_lo, win_hi, prefer="before_retained", pad_s=0.050)
            new_ce = res["time"]
            audit.append({
                "kind": "cut_end", "index": idx, "raw_t": round(ce, 3), "refined_t": new_ce,
                "delta_ms": round((new_ce - ce) * 1000.0, 1),
                "left_word": str((lw or {}).get("word") or "").strip(),
                "right_word": str((rw or {}).get("word") or "").strip(),
                "min_rms": res["min_rms"], "ambiguous": res["ambiguous"], "reason": res["reason"],
            })

        if new_ce > new_cs + 0.02:
            refined_cuts.append((new_cs, new_ce))

    # --- Sting split points (mid-valley zero-crossing, preserving both neighbors) ---
    refined_stings: list[float] = []
    for idx, st_t in enumerate(sting_times):
        st_t = float(st_t)
        if st_t >= dur - 0.5:
            # Outro: extend slightly into trailing silence if Whisper collapsed last word
            win_lo = max(0.0, st_t - 0.1)
            win_hi = dur
            res = find_silence_valley_and_zero_cross(mono, sr, win_lo, win_hi, prefer="after_retained")
            new_t = max(st_t, res["time"])
        else:
            lw, rw = _neighbor_words(words, st_t)
            l_end = float(lw["end"]) if lw else max(0.0, st_t - 0.15)
            r_start = float(rw["start"]) if rw else min(dur, st_t + 0.15)
            if r_start - l_end < 0.06:
                win_lo = max(0.0, st_t - 0.2)
                win_hi = min(dur, st_t + 0.2)
            else:
                win_lo = max(0.0, l_end)
                win_hi = min(dur, r_start)
            res = find_silence_valley_and_zero_cross(mono, sr, win_lo, win_hi, prefer="mid")
            new_t = res["time"]
        refined_stings.append(new_t)
        lw, rw = _neighbor_words(words, st_t)
        audit.append({
            "kind": "sting", "index": idx, "raw_t": round(st_t, 3), "refined_t": new_t,
            "delta_ms": round((new_t - st_t) * 1000.0, 1),
            "left_word": str((lw or {}).get("word") or "").strip(),
            "right_word": str((rw or {}).get("word") or "").strip(),
            "min_rms": res["min_rms"], "ambiguous": res["ambiguous"], "reason": res["reason"],
        })

    return refined_cuts, refined_stings, audit


def slice_and_concat_wav_hard(
    src_wav: str | Path,
    keep_ranges: list[tuple[float, float]],
    out_wav: str | Path,
) -> float:
    """Sample-accurately concatenate keep_ranges from src_wav with ZERO speech fades (Rule 5).

    Returns output duration in seconds.
    """
    with wave.open(str(src_wav), "rb") as wf_in:
        params = wf_in.getparams()
        sr = wf_in.getframerate()
        n_frames = wf_in.getnframes()
        total_written = 0
        with wave.open(str(out_wav), "wb") as wf_out:
            wf_out.setparams(params)
            for ks, ke in keep_ranges:
                s_idx = max(0, min(n_frames, int(round(float(ks) * sr))))
                e_idx = max(s_idx, min(n_frames, int(round(float(ke) * sr))))
                count = e_idx - s_idx
                if count <= 0:
                    continue
                wf_in.setpos(s_idx)
                wf_out.writeframes(wf_in.readframes(count))
                total_written += count
    return round(total_written / float(sr), 4) if sr > 0 else 0.0
