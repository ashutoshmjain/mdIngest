"""Issue 209 Part B — Cross-platform waveform extraction, gap-constrained
zero-crossing / silence snapping, guard validation, and mux<->source timeline
mapping for the Cutroom Draft Waveform Fine-Tuner.

Runs identically on Windows, WSL, and Docker using ffmpeg + numpy + Issue 208
whisper_precision (zero mhWaveEdit dependency).
"""

from __future__ import annotations

import math
import os
import subprocess
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


SAMPLE_RATE = 16000


def decode_pcm_window(
    audio_path: str,
    start_s: float,
    end_s: float,
    sample_rate: int = SAMPLE_RATE,
) -> Tuple[np.ndarray, float]:
    """Decode [start_s, end_s] from audio_path into mono float32 PCM [-1, 1].

    Returns (samples_float32, actual_start_s).
    """
    ss = max(0.0, float(start_s))
    dur = max(0.01, float(end_s) - ss)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-ss", f"{ss:.4f}",
        "-t", f"{dur:.4f}",
        "-i", str(audio_path),
        "-ac", "1",
        "-ar", str(sample_rate),
        "-f", "s16le",
        "pipe:1",
    ]
    res = subprocess.run(cmd, capture_output=True, check=True)
    raw = res.stdout
    if not raw:
        return np.zeros(0, dtype=np.float32), ss
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return arr, ss


def extract_waveform_peaks(
    audio_path: str,
    start_s: float,
    end_s: float,
    num_bins: int = 480,
    sample_rate: int = SAMPLE_RATE,
) -> Dict[str, Any]:
    """Extract normalized [min, max] peak pairs for canvas waveform rendering."""
    samples, actual_start = decode_pcm_window(audio_path, start_s, end_s, sample_rate=sample_rate)
    actual_end = actual_start + (len(samples) / float(sample_rate) if len(samples) else max(0.0, end_s - actual_start))
    if len(samples) == 0:
        return {
            "win_start": round(actual_start, 3),
            "win_end": round(actual_end, 3),
            "bins": 0,
            "peaks": [],
        }
    bins = max(16, min(int(num_bins), len(samples)))
    # Split into equal-sized chunks and take min/max per bin
    edges = np.linspace(0, len(samples), bins + 1, dtype=np.int64)
    peaks: List[List[float]] = []
    for i in range(bins):
        lo_i, hi_i = int(edges[i]), int(edges[i + 1])
        if hi_i <= lo_i:
            peaks.append([0.0, 0.0])
        else:
            chunk = samples[lo_i:hi_i]
            peaks.append([round(float(chunk.min()), 4), round(float(chunk.max()), 4)])
    return {
        "win_start": round(actual_start, 3),
        "win_end": round(actual_end, 3),
        "bins": len(peaks),
        "peaks": peaks,
    }


def snap_zero_crossing_in_gap(
    audio_path: str,
    target_s: float,
    lo_s: float,
    hi_s: float,
    sample_rate: int = SAMPLE_RATE,
) -> Dict[str, Any]:
    """Snap target_s to nearest zero-crossing strictly inside [lo_s, hi_s].

    Gap-constrained only: NEVER leaves [lo_s, hi_s] and NEVER decides words.
    """
    lo_c = max(0.0, min(float(lo_s), float(hi_s)))
    hi_c = max(lo_c, max(float(lo_s), float(hi_s)))
    target_c = max(lo_c, min(hi_c, float(target_s)))
    if hi_c - lo_c < 0.002:
        return {"snapped_s": round(target_c, 4), "moved": False, "note": "gap < 2ms: kept cursor"}
    try:
        samples, actual_start = decode_pcm_window(audio_path, lo_c, hi_c, sample_rate=sample_rate)
    except Exception as e:
        return {"snapped_s": round(target_c, 4), "moved": False, "note": f"decode failed: {str(e)[:80]}"}
    if len(samples) < 3:
        return {"snapped_s": round(target_c, 4), "moved": False, "note": "too few samples in gap"}

    target_idx = int(round((target_c - actual_start) * sample_rate))
    target_idx = max(0, min(len(samples) - 1, target_idx))
    # Sign changes: s[i-1] * s[i] <= 0 (excluding flat zero runs by picking transitions or exact zero)
    s0 = samples[:-1]
    s1 = samples[1:]
    crossings = np.where((s0 * s1 <= 0.0) & ((s0 != 0.0) | (s1 != 0.0)))[0] + 1
    if len(crossings) == 0:
        return {"snapped_s": round(target_c, 4), "moved": False, "note": "no zero-crossing in gap"}
    best_idx = int(crossings[np.argmin(np.abs(crossings - target_idx))])
    snapped = actual_start + (best_idx / float(sample_rate))
    snapped = max(lo_c, min(hi_c, snapped))
    return {
        "snapped_s": round(snapped, 4),
        "moved": abs(snapped - target_c) >= 0.0001,
        "note": "zero-crossing in silence gap",
    }


def snap_silence_in_gap(
    audio_path: str,
    target_s: float,
    lo_s: float,
    hi_s: float,
    window_ms: float = 20.0,
    sample_rate: int = SAMPLE_RATE,
) -> Dict[str, Any]:
    """Snap target_s to quietest RMS point strictly inside [lo_s, hi_s].

    Gap-constrained only: NEVER leaves [lo_s, hi_s] and NEVER decides words.
    """
    lo_c = max(0.0, min(float(lo_s), float(hi_s)))
    hi_c = max(lo_c, max(float(lo_s), float(hi_s)))
    target_c = max(lo_c, min(hi_c, float(target_s)))
    if hi_c - lo_c < 0.004:
        return {"snapped_s": round(target_c, 4), "moved": False, "rms_db": -96.0, "note": "gap < 4ms: kept cursor"}
    try:
        samples, actual_start = decode_pcm_window(audio_path, lo_c, hi_c, sample_rate=sample_rate)
    except Exception as e:
        return {"snapped_s": round(target_c, 4), "moved": False, "rms_db": -96.0, "note": f"decode failed: {str(e)[:80]}"}
    if len(samples) < 8:
        return {"snapped_s": round(target_c, 4), "moved": False, "rms_db": -96.0, "note": "too few samples in gap"}

    win_n = max(4, min(len(samples), int(round((window_ms / 1000.0) * sample_rate))))
    hop_n = max(1, win_n // 4)
    best_rms = float("inf")
    best_center = (len(samples) // 2)
    target_idx = int(round((target_c - actual_start) * sample_rate))
    for start_i in range(0, max(1, len(samples) - win_n + 1), hop_n):
        seg = samples[start_i:start_i + win_n]
        rms = float(np.sqrt(np.mean(seg * seg)))
        center = start_i + win_n // 2
        if rms < best_rms - 1e-6 or (abs(rms - best_rms) <= 1e-6 and abs(center - target_idx) < abs(best_center - target_idx)):
            best_rms = rms
            best_center = center

    snapped = actual_start + (best_center / float(sample_rate))
    snapped = max(lo_c, min(hi_c, snapped))
    rms_db = round(20.0 * math.log10(max(best_rms, 1e-5)), 1)
    return {
        "snapped_s": round(snapped, 4),
        "moved": abs(snapped - target_c) >= 0.0001,
        "rms_db": rms_db,
        "note": f"closest silence in gap ({rms_db} dB)",
    }


def validate_bound_against_guards(
    side: str,
    new_s: float,
    precision_meta: Optional[Dict[str, Any]],
    override: bool = False,
) -> Dict[str, Any]:
    """Check a proposed speech bound against selected words and guard words.

    Returns {"ok": bool, "blocked": bool, "warnings": list[str]}.
    """
    warnings: List[str] = []
    if not precision_meta:
        return {"ok": True, "blocked": False, "warnings": []}

    val = float(new_s)
    if side == "start":
        g_end = precision_meta.get("guard_before_end")
        g_word = precision_meta.get("guard_before")
        f_start = precision_meta.get("fresh_start")
        if g_end is not None and val < float(g_end) - 0.002:
            warnings.append(
                f"Start {val:.3f}s includes guard word {g_word!r} (ends at {float(g_end):.3f}s)"
            )
        if f_start is not None and val > float(f_start) + 0.04:
            warnings.append(
                f"Start {val:.3f}s crosses selected first word (starts at {float(f_start):.3f}s)"
            )
    elif side == "end":
        g_start = precision_meta.get("guard_after_start")
        g_word = precision_meta.get("guard_after")
        f_end = precision_meta.get("fresh_end")
        if g_start is not None and val > float(g_start) + 0.002:
            warnings.append(
                f"End {val:.3f}s includes guard word {g_word!r} (starts at {float(g_start):.3f}s)"
            )
        if f_end is not None and val < float(f_end) - 0.04:
            warnings.append(
                f"End {val:.3f}s crosses selected last word (ends at {float(f_end):.3f}s)"
            )

    blocked = bool(warnings) and not bool(override)
    return {"ok": not blocked, "blocked": blocked, "warnings": warnings}


def _short_music_label(seg: Dict[str, Any], idx: int) -> str:
    raw = str(seg.get("file") or seg.get("name") or seg.get("label") or "").strip()
    if raw:
        base = os.path.splitext(os.path.basename(raw))[0]
        if "bluesy" in base.lower():
            return "Bluesy"
        if "howling" in base.lower():
            return "Howling"
        if "conclusion" in base.lower() or "deepdive" in base.lower() or "outro" in base.lower():
            return "Conclusions"
        return base[:16]
    return f"Music {idx + 1}"


def build_mux_timeline_and_waveforms(
    audio_path: str,
    clip: Dict[str, Any],
    texts_by_idx: Optional[Dict[int, str]] = None,
    pad_s: float = 2.5,
    num_bins: int = 480,
    run_precision: bool = True,
    intro_duration_s: float = 2.0,
) -> Dict[str, Any]:
    """Build the complete mux timeline + per-speech waveform + Issue 208 alignment.

    Terminology:
      - middle 4 items (Audio 1 -> Music -> Audio 2 -> Music sting) = mux
      - all 6 items (Intro + mux + Outro) = Clip
    Speech has NO fades; music preserves segment-defined duration/fade-out/overlap.
    """
    import whisper_precision as wp  # local ddma module

    segments = clip.get("segments") or []
    out_segs: List[Dict[str, Any]] = []
    mux_cursor = 0.0
    speech_counter = 0

    for idx, seg in enumerate(segments):
        stype = str(seg.get("type") or "audio")
        if stype == "audio":
            speech_counter += 1
            s_start = float(seg.get("start") or 0.0)
            s_end = float(seg.get("end") or s_start)
            text = (texts_by_idx.get(idx) if texts_by_idx and texts_by_idx.get(idx) else seg.get("text")) or ""
            sel_toks = wp.selected_tokens(text)
            precision_data: Optional[Dict[str, Any]] = None
            align_error = ""

            if run_precision and audio_path and os.path.exists(audio_path):
                if sel_toks:
                    try:
                        precision_data = wp.precision_bounds_for_segment(
                            audio_path, s_start, s_end, text, cache=True
                        )
                    except Exception as e:
                        align_error = str(e)
                else:
                    align_error = "No selected transcript text for this speech segment"

            eff_start = float(precision_data["cut_start"]) if precision_data else s_start
            eff_end = float(precision_data["cut_end"]) if precision_data else s_end
            dur = max(0.0, eff_end - eff_start)

            # Extract waveform over [eff_start - pad_s, eff_end + pad_s]
            win_start = max(0.0, min(s_start, eff_start) - float(pad_s))
            win_end = max(s_end, eff_end) + float(pad_s)
            waveform = (
                extract_waveform_peaks(audio_path, win_start, win_end, num_bins=num_bins)
                if (audio_path and os.path.exists(audio_path))
                else {"win_start": round(win_start, 3), "win_end": round(win_end, 3), "bins": 0, "peaks": []}
            )

            # Safe inter-word gaps for Z (zero-cross) and S (silence) snapping
            g_before_end = precision_data.get("guard_before_end") if precision_data else None
            g_after_start = precision_data.get("guard_after_start") if precision_data else None
            f_start = precision_data.get("fresh_start") if precision_data else eff_start
            f_end = precision_data.get("fresh_end") if precision_data else eff_end

            start_gap = [
                round(float(g_before_end) if g_before_end is not None else max(win_start, f_start - 0.5), 4),
                round(float(f_start), 4),
            ]
            end_gap = [
                round(float(f_end), 4),
                round(float(g_after_start) if g_after_start is not None else (f_end + 0.5), 4),
            ]

            out_segs.append({
                "seg_index": idx,
                "type": "audio",
                "label": f"Audio {speech_counter}",
                "stored_start": round(s_start, 3),
                "stored_end": round(s_end, 3),
                "start": round(eff_start, 3),
                "end": round(eff_end, 3),
                "duration": round(dur, 3),
                "mux_start": round(mux_cursor, 3),
                "mux_end": round(mux_cursor + dur, 3),
                "text": text,
                "selected_first": sel_toks[0] if sel_toks else "",
                "selected_last": sel_toks[-1] if sel_toks else "",
                "precision": precision_data,
                "alignment_error": align_error,
                "start_gap": start_gap,
                "end_gap": end_gap,
                "waveform": waveform,
            })
            mux_cursor += dur
        else:
            # Music / sting segment: preserve segment-defined duration, fade-out, overlap unchanged
            dur = float(seg.get("duration") or 0.0)
            if dur <= 0.0 and seg.get("end") is not None and seg.get("start") is not None:
                dur = max(0.0, float(seg["end"]) - float(seg["start"]))
            if dur <= 0.0:
                dur = 4.0
            overlap = float(seg.get("overlap") or seg.get("crossfade") or 0.0)
            eff_advance = max(0.0, dur - overlap)
            out_segs.append({
                "seg_index": idx,
                "type": stype,
                "label": _short_music_label(seg, idx),
                "file": seg.get("file") or "",
                "duration": round(dur, 3),
                "fade_out": seg.get("fade_out"),
                "overlap": round(overlap, 3),
                "mux_start": round(mux_cursor, 3),
                "mux_end": round(mux_cursor + eff_advance, 3),
            })
            mux_cursor += eff_advance

    return {
        "clip_num": clip.get("num"),
        "title": clip.get("title") or f"Part {clip.get('num')}",
        "intro_duration": round(float(intro_duration_s), 3),
        "total_mux_duration": round(mux_cursor, 3),
        "segments": out_segs,
        "provenance": clip.get("_precision_provenance") or {},
    }
