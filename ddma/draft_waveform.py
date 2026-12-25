"""Issue 209 Part B — Cross-platform waveform extraction, gap-constrained
zero-crossing / silence snapping, guard validation, and mux<->source timeline
mapping for the Cutroom Draft Waveform Fine-Tuner.

Runs identically on Windows, WSL, and Docker using ffmpeg + numpy + Issue 208
whisper_precision (zero mhWaveEdit dependency).
"""

from __future__ import annotations

import json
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


#: Packaging constant (Issue 265): the compiled clip lays body audio at
#: intro video (1.5s) + gap (0.2s). Clip plan values (intro_offset) win when
#: present; this fallback exists only so a missing field never silently
#: becomes the old wrong 2.0 default.
PACKAGING_BODY_OFFSET_S = 1.7


def _resolve_intro_duration_s(intro_duration_s, clip):
    """Issue 265: explicit arg > clip plan intro_offset > packaging 1.7.

    The old 2.0 default silently shifted every timeline mapping 0.3s
    against the compiled clip; 2.0 is no longer reachable by omission.
    """
    if intro_duration_s is not None:
        return float(intro_duration_s)
    if isinstance(clip, dict) and clip.get("intro_offset") is not None:
        try:
            return float(clip.get("intro_offset"))
        except (TypeError, ValueError):
            pass
    return float(PACKAGING_BODY_OFFSET_S)


def _norm_word_token(text):
    return "".join(str(text or "").lower().split())


def load_episode_transcript_words(ep, ddma_dir=None, dd_hub_root=None):
    """Issue 279: episode-transcript [{word, start, end}] (episode time).

    Hub-first candidate order (same as resolve_clip_caption_words): hub
    episodes/<ep>/transcription.json, local projects/episode_<ep>/, local
    docs/episodes/<ep>/. Parses faster-whisper JSON (segments[].words[]).
    Returns (words, source_desc); ([], reason) on any failure — the caller
    keeps the pre-279 behavior, never a substituted source.
    """
    ep_s = str(ep or "").strip()
    cands = []
    if dd_hub_root and ep_s:
        cands.append(os.path.join(str(dd_hub_root), "episodes", ep_s, "transcription.json"))
    if ddma_dir and ep_s:
        cands.append(os.path.join(str(ddma_dir), "projects", "episode_%s" % ep_s, "transcription.json"))
        cands.append(os.path.join(str(ddma_dir), "docs", "episodes", ep_s, "transcription.json"))
    trans_path = next((p for p in cands if p and os.path.exists(p) and os.path.getsize(p) > 0), None)
    if trans_path is None:
        return [], "missing (no transcription.json at %d hub/local candidates)" % len(cands)
    try:
        with open(trans_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return [], "unreadable (%s)" % str(e)[:80]
    words = []
    try:
        for seg in (data.get("segments") if isinstance(data, dict) else []) or []:
            for w in (seg.get("words") if isinstance(seg, dict) else []) or []:
                if not isinstance(w, dict):
                    continue
                try:
                    ws, we = float(w.get("start")), float(w.get("end"))
                except (TypeError, ValueError):
                    continue
                wt = str(w.get("word") or w.get("text") or "").strip()
                if wt:
                    words.append({"word": wt, "start": ws, "end": we})
    except Exception as e:
        return [], "unparseable (%s)" % str(e)[:80]
    if not words:
        return [], "empty (no word timings in %s)" % os.path.basename(trans_path)
    return words, "transcription.json:%s" % trans_path


def select_following_words(transcript_words, seg_ep_start, seg_ep_end, last_token,
                           limit_n=20, limit_s=6.0):
    """Issue 279: words after the segment's last selected word (pure).

    Anchors on the LAST transcript word matching last_token inside
    [seg_ep_start-2, seg_ep_end+2], then returns up to limit_n following
    words starting within limit_s of the anchor. Returns
    (following, anchor) where anchor is {word, start, end, index} or None.
    """
    anchor = None
    try:
        lo = float(seg_ep_start) - 2.0
        hi = float(seg_ep_end) + 2.0
    except (TypeError, ValueError):
        return [], None
    want = _norm_word_token(last_token)
    if not want:
        return [], None
    words = list(transcript_words or [])
    for i, w in enumerate(words):
        if not isinstance(w, dict):
            continue
        try:
            ws = float(w.get("start"))
        except (TypeError, ValueError):
            continue
        if lo <= ws <= hi and _norm_word_token(w.get("word")) == want:
            try:
                we = float(w.get("end"))
            except (TypeError, ValueError):
                we = ws
            anchor = {"word": str(w.get("word") or ""), "start": ws, "end": we, "index": i}
    if anchor is None:
        return [], None
    following = []
    try:
        cap = float(anchor["start"]) + float(limit_s)
    except (TypeError, ValueError):
        cap = None
    for w in words[anchor["index"] + 1: anchor["index"] + 1 + int(limit_n)]:
        if not isinstance(w, dict):
            continue
        try:
            ws, we = float(w.get("start")), float(w.get("end"))
        except (TypeError, ValueError):
            continue
        if cap is not None and ws > cap + 0.001:
            break
        wt = str(w.get("word") or "").strip()
        if wt:
            following.append({"word": wt, "start": ws, "end": we})
    return following, anchor


def map_tail_words_to_clip(following, anchor_ep_end, anchor_clip_end, guard_word=""):
    """Issue 279: episode-time tail words -> clip-video coordinates (pure).

    clip_t = anchor_clip_end + (ep_t - anchor_ep_end): the tail extends the
    compiled timeline linearly past the last captioned word. Rounds to ms.
    The first word matching guard_word is flagged origin "guard", the rest
    "tail".
    """
    try:
        a_ep = float(anchor_ep_end)
        a_cl = float(anchor_clip_end)
    except (TypeError, ValueError):
        return []
    gw = _norm_word_token(guard_word)
    out = []
    for w in following or []:
        try:
            ws, we = float(w["start"]), float(w["end"])
        except (TypeError, ValueError):
            continue
        wt = str(w.get("word") or "").strip()
        if not wt:
            continue
        origin = "guard" if (gw and not out and _norm_word_token(wt) == gw) else "tail"
        out.append({
            "word": wt,
            "ep_start": round(ws, 3), "ep_end": round(we, 3),
            "start": round(a_cl + (ws - a_ep), 3),
            "end": round(a_cl + (we - a_ep), 3),
            "origin": origin,
        })
    return out


def build_tail_context_words(caption_chunk_words, transcript_words, seg_ep_start,
                             seg_ep_end, guard_word="", limit_n=20, limit_s=6.0):
    """Issue 279: preview words past the last captioned word (pure composer).

    caption_chunk_words: flat [{word, start, end}] in clip-video coords.
    Returns (tail_words, trace) where tail_words carry clip start/end +
    ep_start/ep_end + origin guard/tail, and trace records the full mapping
    (clip timeline -> episode transcript) for Req 2. Unavailable pieces
    return ([], {available: False, reason}) — never a substitution.
    """
    trace = {"available": False, "reason": "", "anchor_word": None,
             "anchor_ep_end": None, "anchor_clip_end": None,
             "seg_ep_span": None, "guard_word": str(guard_word or ""),
             "count": 0}
    try:
        segs, sege = float(seg_ep_start), float(seg_ep_end)
    except (TypeError, ValueError):
        trace["reason"] = "unparseable segment span"
        return [], trace
    trace["seg_ep_span"] = [round(segs, 3), round(sege, 3)]
    chunks = [w for w in (caption_chunk_words or [])
              if isinstance(w, dict) and str(w.get("word") or "").strip()]
    if not chunks:
        trace["reason"] = "no captioned words to anchor on"
        return [], trace
    if not transcript_words:
        trace["reason"] = "no transcript words"
        return [], trace
    last_cw = chunks[-1]
    try:
        anchor_clip_end = float(last_cw.get("end"))
    except (TypeError, ValueError):
        trace["reason"] = "unparseable anchor chunk end"
        return [], trace
    following, anchor = select_following_words(
        transcript_words, segs, sege, last_cw.get("word"),
        limit_n=limit_n, limit_s=limit_s)
    if anchor is None:
        trace["reason"] = "anchor word %r not in transcript span" % str(last_cw.get("word") or "")
        return [], trace
    trace.update({"available": True, "reason": "",
                  "anchor_word": anchor["word"], "anchor_ep_end": anchor["end"],
                  "anchor_clip_end": round(anchor_clip_end, 3)})
    tail = map_tail_words_to_clip(following, anchor["end"], anchor_clip_end,
                                  guard_word=guard_word)
    trace["count"] = len(tail)
    return tail, trace


def build_spill_trace(segments, transitions, tail_words, tail_trace):
    """Issue 280 Req 1: root-cause trace for tail spill (pure, read-only).

    Compares the last audio segment's stored end vs the first
    next-segment word (overshoot verdict), reports the precision cut when
    the mux ran with precision, and lays out the sting/outro assembly
    after the speech. Never raises (returns unavailable with a reason).
    """
    try:
        aud = [s for s in (segments or [])
               if isinstance(s, dict) and s.get("type") == "audio"]
        if not aud:
            return {"available": False, "reason": "no audio segments"}
        last = aud[-1]
        stored_end = last.get("stored_end")
        cut_end = (last.get("precision") or {}).get("cut_end") if isinstance(
            last.get("precision"), dict) else None
        after = []
        seen_last = False
        for s in segments or []:
            if not isinstance(s, dict):
                continue
            if s is last:
                seen_last = True
                continue
            if seen_last and s.get("type") in ("music", "sting"):
                after.append({"label": str(s.get("label") or ""),
                              "mux": [s.get("mux_start"), s.get("mux_end")]})
        outro = any(str(t.get("id") or "").endswith("_to_outro")
                    for t in (transitions or []) if isinstance(t, dict))
        tail_reason = ""
        try:
            tail_reason = str((tail_trace or {}).get("reason") or "")
        except Exception:
            tail_reason = ""
        if tail_words:
            fw0 = tail_words[0]
            try:
                fep = float(fw0.get("ep_start"))
                se = float(stored_end)
                if se > fep + 0.05:
                    verdict = (
                        "stored end %.3f overshoots the next word %r at %.3f "
                        "by %.2fs — the announcement is inside the stored "
                        "bounds (stale compile or pre-279 cut); trim + "
                        "recompile excludes it" % (
                            se, fw0.get("word"), fep, se - fep))
                else:
                    verdict = (
                        "stored end %.3f stops before the next word %r at %.3f; "
                        "heard bleed predates the guarded cut — recompile "
                        "applies it" % (se, fw0.get("word"), fep))
            except (TypeError, ValueError):
                verdict = "unparseable stored end; no verdict"
        else:
            verdict = ("no transcript words past the anchor (%s); "
                       "nothing audible beyond or transcript missing" % tail_reason)
        if cut_end is not None:
            try:
                verdict += " [precision cut_end=%.3f]" % float(cut_end)
            except (TypeError, ValueError):
                pass
        else:
            verdict += (" [precision not run in this view; cut_end "
                        "resolved at Accept/rebuild]")
        if after or outro:
            verdict += (" sting/outro assembly after speech: %s%s (the "
                        "outro card crossfades the final ~1s of body audio, "
                        "so body-tail bleed plays under the outro)" % (
                            ", ".join("%s@%s" % (a["label"], a["mux"]) for a in after) or "none",
                            "; outro card present" if outro else ""))
        return {"available": True, "reason": "",
                "last_audio_seg_index": last.get("seg_index"),
                "stored_end": stored_end,
                "precision_cut_end": cut_end,
                "after_layout": after,
                "outro_present": bool(outro),
                "verdict": verdict}
    except Exception as e:
        return {"available": False, "reason": "spill trace failed: %s" % str(e)[:120]}


def build_tail_map(cap_chunk_words, transcript_words, last_audio_seg, guard_word=""):
    """Issue 280: tail-region mapping for excision (pure composer, no I/O).

    last_audio_seg: plan-style {"start","end"} (episode time) + optional
    "seg_index". Returns tail_map | None. The map covers clip time past
    the last captioned word (the 279 tail extension) and attributes it to
    the last audio segment for trim conversion.
    """
    if not isinstance(last_audio_seg, dict):
        return None
    try:
        seg_start = float(last_audio_seg.get("start"))
        seg_end = float(last_audio_seg.get("end"))
    except (TypeError, ValueError):
        return None
    chunks = [w for w in (cap_chunk_words or [])
              if isinstance(w, dict) and str(w.get("word") or "").strip()]
    if not chunks or not transcript_words:
        return None
    try:
        anchor_clip_end = float(chunks[-1].get("end"))
    except (TypeError, ValueError):
        return None
    tail, trace = build_tail_context_words(
        chunks, transcript_words, seg_start, seg_end, guard_word=guard_word)
    if not trace.get("available") or not tail:
        return None
    try:
        tail_end_clip = max(float(w.get("end", 0.0)) for w in tail)
    except (TypeError, ValueError):
        return None
    return {
        "anchor_clip": round(anchor_clip_end, 3),
        "anchor_ep": round(float(trace["anchor_ep_end"]), 3),
        "tail_end_clip": round(tail_end_clip, 3),
        "seg_index": last_audio_seg.get("seg_index"),
        "seg_src_end": round(seg_end, 3),
        "words": tail,
    }


def split_selection_speech_tail(clip_start, clip_end, out_segs, intro_duration_s,
                                tail_map=None):
    """Issue 280: split a clip-time selection into speech / tail / beyond.

    speech: sub-ranges overlapping audio segments (excisable as today).
    tail: sub-range inside the tail map coverage (past the last captioned
    word, voiced next-segment audio — convertible to an end trim).
    beyond: remainder in music/intro/outro with no audio to remove.
    Returns {speech: [[a,b],...], tail: [a,b]|None, beyond: [[a,b],...],
    refused: reason|None} — refused only when neither speech nor tail hit.
    Pure function; the server stays authoritative at Accept.
    """
    try:
        cs, ce = float(clip_start), float(clip_end)
    except (TypeError, ValueError):
        return {"speech": [], "tail": None, "beyond": [],
                "refused": "unparseable selection bounds"}
    if ce <= cs + 0.001:
        return {"speech": [], "tail": None, "beyond": [],
                "refused": "empty selection"}
    try:
        intro = float(intro_duration_s)
    except (TypeError, ValueError):
        return {"speech": [], "tail": None, "beyond": [],
                "refused": "unparseable intro offset"}
    speech = []
    for s in out_segs or []:
        if not isinstance(s, dict) or s.get("type") != "audio":
            continue
        try:
            a = max(cs, intro + float(s.get("mux_start", 0.0)))
            b = min(ce, intro + float(s.get("mux_end", 0.0)))
        except (TypeError, ValueError):
            continue
        if b > a + 0.005:
            speech.append([round(a, 3), round(b, 3)])
    tail = None
    if isinstance(tail_map, dict):
        try:
            t0 = max(cs, float(tail_map.get("anchor_clip")))
            t1 = min(ce, float(tail_map.get("tail_end_clip")))
        except (TypeError, ValueError):
            t0, t1 = 0.0, 0.0
        # Tail wins only past the speech coverage (no double count).
        speech_end = max([b for _, b in speech], default=0.0)
        t0 = max(t0, speech_end)
        if t1 > t0 + 0.005:
            tail = [round(t0, 3), round(t1, 3)]
    covered = [[a, b] for a, b in speech]
    if tail is not None:
        covered.append(tail)
    covered.sort()
    beyond = []
    cur = cs
    for a, b in covered:
        if a > cur + 0.005:
            beyond.append([round(cur, 3), round(min(a, ce), 3)])
        cur = max(cur, b)
    if ce > cur + 0.005:
        beyond.append([round(cur, 3), round(ce, 3)])
    refused = None
    if not speech and tail is None:
        refused = ("selection maps to no speech audio%s; nothing persisted" % (
            " (sting/music/outro region)" if beyond else ""))
    return {"speech": speech, "tail": tail, "beyond": beyond, "refused": refused}


def map_tail_range_to_trim(tail_a, tail_b, tail_map):
    """Issue 280: tail clip range -> end-trim excision on the last audio seg.

    Snaps the trim point DOWN to a word boundary (the anchor word end or a
    tail word end at/before the range start) so no word is ever cut
    mid-way; never below the anchor. Returns {seg_index, start_s, end_s,
    ...} (a regular excision entry = end trim) or {refused: reason}.
    Pure function.
    """
    if not isinstance(tail_map, dict):
        return {"refused": "no tail map (transcript unavailable); tail not removable"}
    try:
        a_cl = float(tail_map.get("anchor_clip"))
        a_ep = float(tail_map.get("anchor_ep"))
        seg_end = float(tail_map.get("seg_src_end"))
        ta = max(float(tail_a), a_cl)
    except (TypeError, ValueError):
        return {"refused": "unparseable tail range or map"}
    mapped_start_ep = a_ep + (ta - a_cl)
    bounds = [a_ep]
    for w in tail_map.get("words") or []:
        if not isinstance(w, dict):
            continue
        try:
            # Episode coords: trim_to lives in episode time (an excision
            # start). Tail words carry both (ep_start/ep_end + clip
            # start/end) — snap on the episode end.
            _ep = w.get("ep_end", w.get("end"))
            we = float(_ep)
        except (TypeError, ValueError):
            continue
        if we <= mapped_start_ep + 0.001:
            bounds.append(we)
    trim_to = round(max(bounds), 3)
    if trim_to >= seg_end - 0.02:
        return {"refused": (
            "tail maps to %.3f, at/past the stored segment end %.3f; "
            "nothing to trim" % (trim_to, seg_end))}
    _bled = []
    for w in tail_map.get("words") or []:
        if not isinstance(w, dict):
            continue
        try:
            # Episode coords (same as the snap above).
            _ep = w.get("ep_start", w.get("start"))
            _ws = float(_ep)
        except (TypeError, ValueError):
            continue
        if _ws >= trim_to - 0.001:
            _bled.append(str(w.get("word") or ""))
    return {
        "seg_index": tail_map.get("seg_index"),
        "start_s": trim_to,
        "end_s": round(seg_end, 3),
        "duration_s": round(seg_end - trim_to, 3),
        "kind": "tail-trim",
        "note": "tail trim: seg end %.3f -> %.3f (removes bleed %s)" % (
            seg_end, trim_to, ", ".join(_bled) or "?"),
    }


def build_mux_timeline_and_waveforms(
    audio_path: str,
    clip: Dict[str, Any],
    texts_by_idx: Optional[Dict[int, str]] = None,
    pad_s: float = 2.5,
    num_bins: int = 480,
    run_precision: bool = True,
    intro_duration_s: float = None,
    following_words: Optional[list] = None,
) -> Dict[str, Any]:
    """Build the complete mux timeline + per-speech waveform + Issue 208 alignment.

    Terminology:
      - middle 4 items (Audio 1 -> Music -> Audio 2 -> Music sting) = mux
      - all 6 items (Intro + mux + Outro) = Clip
    Speech has NO fades; music preserves segment-defined duration/fade-out/overlap.
    following_words: optional episode-transcript words for the Issue 279
    transcript-guard clamp (tail bleed); None keeps pre-279 cuts exactly.
    """
    import whisper_precision as wp  # local ddma module

    # Issue 265: resolve once — explicit arg > clip plan intro_offset >
    # packaging 1.7. The old 2.0 default can never apply silently again.
    intro_duration_s = _resolve_intro_duration_s(intro_duration_s, clip)

    segments = clip.get("segments") or []
    clip_excisions = clip.get("excisions") or []
    out_segs: List[Dict[str, Any]] = []
    mux_cursor = 0.0
    speech_counter = 0
    total_persisted_removed_s = 0.0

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
                            audio_path, s_start, s_end, text, cache=True,
                            following_words=following_words,
                        )
                    except Exception as e:
                        align_error = str(e)
                else:
                    align_error = "No selected transcript text for this speech segment"

            eff_start = float(precision_data["cut_start"]) if precision_data else s_start
            eff_end = float(precision_data["cut_end"]) if precision_data else s_end
            raw_dur = max(0.0, eff_end - eff_start)

            # Issue 233: Account for already-persisted excisions on this segment so
            # Round-2+ Draft coordinates match the compiled Draft mp4 with zero drift.
            seg_cuts: List[Tuple[float, float]] = []
            for ex in clip_excisions:
                if not isinstance(ex, dict):
                    continue
                if ex.get("seg_index") != idx:
                    continue
                ea = max(eff_start, float(ex.get("start_s") or 0.0))
                eb = min(eff_end, float(ex.get("end_s") or 0.0))
                if eb > ea + 0.002:
                    seg_cuts.append((ea, eb))
            seg_cuts.sort()
            merged_cuts: List[List[float]] = []
            for ea, eb in seg_cuts:
                if not merged_cuts or ea > merged_cuts[-1][1] + 0.002:
                    merged_cuts.append([round(ea, 3), round(eb, 3)])
                else:
                    merged_cuts[-1][1] = round(max(merged_cuts[-1][1], eb), 3)
            excised_s = sum(b - a for a, b in merged_cuts)
            total_persisted_removed_s += excised_s
            dur = max(0.0, raw_dur - excised_s)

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
                "raw_duration": round(raw_dur, 3),
                "persisted_excisions": merged_cuts,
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

    precision_guard = []
    for _s in out_segs:
        _p = _s.get("precision") or {}
        if _p.get("cut_start") is not None or (_p.get("warnings") or _p.get("warning")):
            _warns = _p.get("warnings") or ([_p.get("warning")] if _p.get("warning") else [])
            precision_guard.append({
                "seg_index": _s.get("seg_index"),
                "label": _s.get("label"),
                "stored_start": _p.get("stored_start"),
                "cut_start": _p.get("cut_start"),
                "delta_start": _p.get("delta_start"),
                "stored_end": _p.get("stored_end"),
                "cut_end": _p.get("cut_end"),
                "delta_end": _p.get("delta_end"),
                "warnings": _warns,
            })

    return {
        "clip_num": clip.get("num"),
        "title": clip.get("title") or f"Part {clip.get('num')}",
        "intro_duration": round(float(intro_duration_s), 3),
        "total_mux_duration": round(mux_cursor, 3),
        "segments": out_segs,
        "transitions": build_transition_windows(
            audio_path, out_segs, half_window_s=3.0, num_bins=num_bins, intro_duration_s=intro_duration_s
        ),
        "caption_lines": _build_compact_caption_lines(out_segs, intro_duration_s=intro_duration_s),
        "provenance": clip.get("_precision_provenance") or {},
        "precision_guard": precision_guard,
    }


def _require_intro_duration_s(intro_duration_s, caller):
    """Issue 265: the old 2.0 default is gone — omission fails loudly."""
    if intro_duration_s is None:
        raise ValueError(
            "%s requires intro_duration_s (no default): pass the timeline's "
            "resolved value" % caller)
    return float(intro_duration_s)


def _build_compact_caption_lines(
    out_segs: List[Dict[str, Any]],
    intro_duration_s: float = None,
) -> List[Dict[str, Any]]:
    """Split speech segment text into short ~8-word timed caption lines for the compact strip."""
    intro_duration_s = _require_intro_duration_s(intro_duration_s, "_build_compact_caption_lines")
    lines: List[Dict[str, Any]] = []
    for seg in out_segs:
        if seg.get("type") != "audio":
            continue
        words = str(seg.get("text") or "").split()
        if not words:
            continue
        seg_start_clip = float(intro_duration_s) + float(seg.get("mux_start") or 0.0)
        seg_dur = max(0.2, float(seg.get("duration") or 0.2))
        chunk_size = 8
        total_w = len(words)
        for i in range(0, total_w, chunk_size):
            chunk = words[i:i + chunk_size]
            t0 = seg_start_clip + (i / total_w) * seg_dur
            t1 = seg_start_clip + (min(total_w, i + len(chunk)) / total_w) * seg_dur
            lines.append({
                "start": round(t0, 3),
                "end": round(t1, 3),
                "text": " ".join(chunk),
                "seg_index": seg.get("seg_index"),
            })
    return lines


def build_transition_windows(
    audio_path: str,
    out_segs: List[Dict[str, Any]],
    half_window_s: float = 3.0,
    num_bins: int = 480,
    intro_duration_s: float = None,
) -> List[Dict[str, Any]]:
    """Build ordered 6-second (3s before + 3s after) transition windows for the Draft Scalpel.

    Lists real clip transitions (e.g. Intro -> Audio 1, Audio 1 -> Bluesy,
    Bluesy -> Audio 2, Audio 2 -> Conclusions, etc.) rather than whole segments.
    """
    intro_duration_s = _require_intro_duration_s(intro_duration_s, "build_transition_windows")
    transitions: List[Dict[str, Any]] = []
    if not out_segs:
        return transitions

    def _make_transition(tid: str, label: str, seg: Dict[str, Any], side: str, other_label: str) -> Dict[str, Any]:
        anchor_s = float(seg["start"] if side == "start" else seg["end"])
        mux_edge = float(seg["mux_start"] if side == "start" else seg["mux_end"])
        win_start = max(0.0, round(anchor_s - half_window_s, 3))
        win_end = round(win_start + (2.0 * half_window_s), 3)
        wf = (
            extract_waveform_peaks(audio_path, win_start, win_end, num_bins=num_bins)
            if (audio_path and os.path.exists(audio_path))
            else {"win_start": win_start, "win_end": win_end, "bins": 0, "peaks": []}
        )
        p = seg.get("precision") or {}
        if side == "start":
            guard_word = p.get("guard_before")
            guard_bound = p.get("guard_before_end")
            selected_word = seg.get("selected_first") or ""
            selected_bound = p.get("fresh_start")
            gap = seg.get("start_gap") or [max(win_start, anchor_s - 0.3), anchor_s]
        else:
            guard_word = p.get("guard_after")
            guard_bound = p.get("guard_after_start")
            selected_word = seg.get("selected_last") or ""
            selected_bound = p.get("fresh_end")
            gap = seg.get("end_gap") or [anchor_s, min(win_end, anchor_s + 0.3)]

        return {
            "id": tid,
            "label": label,
            "seg_index": seg["seg_index"],
            "seg_label": seg["label"],
            "side": side,  # "start" | "end"
            "other_label": other_label,
            "anchor_s": round(anchor_s, 3),
            "whisper_ref_s": round(anchor_s, 3),
            "seg_start": seg["start"],
            "seg_end": seg["end"],
            "mux_t": round(mux_edge, 3),
            "clip_t": round(float(intro_duration_s) + mux_edge, 3),
            "win_start": win_start,
            "win_end": win_end,
            "window_duration": round(win_end - win_start, 3),
            "gap": gap,
            "guard_word": guard_word,
            "guard_bound_s": guard_bound,
            "selected_word": selected_word,
            "selected_bound_s": selected_bound,
            "precision": seg.get("precision"),
            "alignment_error": seg.get("alignment_error") or "",
            "waveform": wf,
        }

    # 1. Leading transition: Intro -> first segment (when first is speech)
    first = out_segs[0]
    if first.get("type") == "audio":
        transitions.append(_make_transition(
            f"intro_to_{first['seg_index']}",
            f"Intro → {first['label']}",
            first,
            "start",
            "Intro",
        ))

    # 2. Internal transitions between adjacent mux segments
    for i in range(len(out_segs) - 1):
        prev_s = out_segs[i]
        next_s = out_segs[i + 1]
        p_is_audio = prev_s.get("type") == "audio"
        n_is_audio = next_s.get("type") == "audio"
        if p_is_audio and not n_is_audio:
            transitions.append(_make_transition(
                f"{prev_s['seg_index']}_to_{next_s['seg_index']}",
                f"{prev_s['label']} → {next_s['label']}",
                prev_s,
                "end",
                next_s["label"],
            ))
        elif (not p_is_audio) and n_is_audio:
            transitions.append(_make_transition(
                f"{prev_s['seg_index']}_to_{next_s['seg_index']}",
                f"{prev_s['label']} → {next_s['label']}",
                next_s,
                "start",
                prev_s["label"],
            ))
        elif p_is_audio and n_is_audio:
            transitions.append(_make_transition(
                f"{prev_s['seg_index']}_end_to_{next_s['seg_index']}",
                f"{prev_s['label']} (end) → {next_s['label']}",
                prev_s,
                "end",
                next_s["label"],
            ))
            transitions.append(_make_transition(
                f"{prev_s['seg_index']}_to_{next_s['seg_index']}_start",
                f"{prev_s['label']} → {next_s['label']} (start)",
                next_s,
                "start",
                prev_s["label"],
            ))

    # 3. Trailing transition: last segment -> Outro (when last is speech)
    last = out_segs[-1]
    if last.get("type") == "audio":
        transitions.append(_make_transition(
            f"{last['seg_index']}_to_outro",
            f"{last['label']} → Outro",
            last,
            "end",
            "Outro",
        ))

    return transitions


# ---------------------------------------------------------------------------
# Issue 220 — Select-a-sound excision math, anti-click splice, assembled 6s preview
# ---------------------------------------------------------------------------

def subtract_excisions_from_interval(
    start_s: float,
    end_s: float,
    excisions: Optional[List[Dict[str, Any]]],
    min_piece_s: float = 0.03,
) -> List[Tuple[float, float]]:
    """Subtract non-destructive excision ranges from [start_s, end_s].

    Handles start trims, interior excisions, end trims, and multiple overlapping
    excisions cleanly. Returns sorted surviving sub-intervals [(a, b), ...].
    """
    s0, e0 = float(start_s), float(end_s)
    if e0 <= s0:
        return []
    if not excisions:
        return [(round(s0, 4), round(e0, 4))]

    cuts: List[Tuple[float, float]] = []
    for ex in excisions:
        try:
            a = max(s0, float(ex.get("start_s", ex.get("start", 0.0))))
            b = min(e0, float(ex.get("end_s", ex.get("end", 0.0))))
            if b > a + 0.002:
                cuts.append((a, b))
        except (TypeError, ValueError):
            continue
    if not cuts:
        return [(round(s0, 4), round(e0, 4))]

    cuts.sort()
    merged: List[Tuple[float, float]] = [cuts[0]]
    for a, b in cuts[1:]:
        pa, pb = merged[-1]
        if a <= pb + 0.002:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))

    pieces: List[Tuple[float, float]] = []
    cur = s0
    for a, b in merged:
        if a - cur >= min_piece_s:
            pieces.append((round(cur, 4), round(a, 4)))
        cur = max(cur, b)
    if e0 - cur >= min_piece_s:
        pieces.append((round(cur, 4), round(e0, 4)))
    return pieces


def extract_peaks_from_samples(
    samples: np.ndarray,
    num_bins: int = 480,
    sample_rate: int = SAMPLE_RATE,
) -> Dict[str, Any]:
    """Compute normalized [min, max] peak pairs directly from a mono float32 array."""
    dur = len(samples) / float(sample_rate) if len(samples) else 0.0
    if len(samples) == 0:
        return {"duration": 0.0, "bins": 0, "peaks": []}
    bins = max(16, min(int(num_bins), len(samples)))
    edges = np.linspace(0, len(samples), bins + 1, dtype=np.int64)
    peaks: List[List[float]] = []
    for i in range(bins):
        lo_i, hi_i = int(edges[i]), int(edges[i + 1])
        if hi_i <= lo_i:
            peaks.append([0.0, 0.0])
        else:
            chunk = samples[lo_i:hi_i]
            peaks.append([round(float(chunk.min()), 4), round(float(chunk.max()), 4)])
    return {"duration": round(dur, 3), "bins": len(peaks), "peaks": peaks}


def _nearest_zero_cross_idx(samples: np.ndarray, idx: int, radius: int = 80) -> int:
    """Find nearest sign-change index within +/- radius samples (default +/-5ms at 16kHz)."""
    n = len(samples)
    if n < 3:
        return max(0, min(n - 1, idx))
    lo = max(1, idx - radius)
    hi = min(n - 1, idx + radius)
    if hi <= lo:
        return max(0, min(n - 1, idx))
    seg0 = samples[lo - 1:hi - 1]
    seg1 = samples[lo:hi]
    cross = np.where((seg0 * seg1 <= 0.0) & ((seg0 != 0.0) | (seg1 != 0.0)))[0]
    if len(cross) == 0:
        return max(0, min(n - 1, idx))
    abs_cross = cross + lo
    return int(abs_cross[np.argmin(np.abs(abs_cross - idx))])


def splice_pcm_excisions(
    samples: np.ndarray,
    sample_rate: int,
    win_start_s: float,
    excisions: Optional[List[Dict[str, Any]]],
    anti_click_ms: float = 5.0,
) -> Tuple[np.ndarray, float]:
    """Remove excision ranges (in clip-time seconds) from samples and join cleanly.

    Applies nearest zero-crossing snap (+/-5ms) and an inaudibly short 5ms
    anti-click crossfade ONLY across internal splice joins (no onset/tail fade).
    Returns (repaired_samples, total_removed_s).
    """
    n = len(samples)
    if n == 0 or not excisions:
        return samples, 0.0
    win_end_s = win_start_s + (n / float(sample_rate))
    surviving = subtract_excisions_from_interval(win_start_s, win_end_s, excisions, min_piece_s=0.01)
    if not surviving:
        return np.zeros(0, dtype=np.float32), round(n / float(sample_rate), 3)

    xf_n = max(2, int(round((anti_click_ms / 1000.0) * sample_rate)))
    chunks: List[np.ndarray] = []
    for a_s, b_s in surviving:
        i0 = max(0, min(n, int(round((a_s - win_start_s) * sample_rate))))
        i1 = max(i0, min(n, int(round((b_s - win_start_s) * sample_rate))))
        if i0 > 0:
            i0 = _nearest_zero_cross_idx(samples, i0, radius=xf_n)
        if i1 < n:
            i1 = _nearest_zero_cross_idx(samples, i1, radius=xf_n)
        if i1 > i0:
            chunks.append(samples[i0:i1].copy())

    if not chunks:
        return np.zeros(0, dtype=np.float32), round(n / float(sample_rate), 3)
    if len(chunks) == 1:
        repaired = chunks[0]
    else:
        out = chunks[0]
        for nxt in chunks[1:]:
            ov = min(xf_n, len(out) // 2, len(nxt) // 2)
            if ov >= 2:
                fade_out = np.linspace(1.0, 0.0, ov, dtype=np.float32)
                fade_in = 1.0 - fade_out
                joined = out[-ov:] * fade_out + nxt[:ov] * fade_in
                out = np.concatenate([out[:-ov], joined, nxt[ov:]])
            else:
                out = np.concatenate([out, nxt])
        repaired = out

    removed_s = max(0.0, (n - len(repaired)) / float(sample_rate))
    return repaired, round(removed_s, 3)


def encode_pcm_to_mp3_bytes(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Encode mono float32 PCM [-1, 1] into seek-accurate CBR MP3 bytes via ffmpeg stdin/stdout.

    Issue 234: Use CBR (-b:a 128k) instead of VBR (-q:a 4) when piping to stdout,
    because piped VBR MP3 cannot write a Xing seek table and drifts seconds on browser seek.
    """
    if len(samples) == 0:
        return b""
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
        "-c:a", "libmp3lame", "-b:a", "128k", "-f", "mp3", "pipe:1",
    ]
    res = subprocess.run(cmd, input=pcm, capture_output=True, check=True)
    return res.stdout


def _probe_media_duration(media_path: str) -> float:
    """Probe media file duration in seconds via ffprobe (returns 0.0 on error)."""
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(media_path),
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=15,
        ).strip()
        return max(0.0, float(out))
    except Exception:
        return 0.0


def build_assembled_transition_preview(
    media_path: str,
    clip_t: float,
    half_window_s: float = 3.0,
    excisions_clip: Optional[List[Dict[str, Any]]] = None,
    num_bins: int = 480,
    sel_start_rel: Optional[float] = None,
    sel_end_rel: Optional[float] = None,
    want_mp3: bool = False,
    full_clip: bool = False,
) -> Dict[str, Any]:
    """Extract the 6s transition (or Full Clip) scrub space, splice excisions, return peaks and/or MP3."""
    if full_clip:
        media_dur = _probe_media_duration(media_path)
        win_start = 0.0
        win_end = round(max(1.0, media_dur), 3)
    else:
        win_start = max(0.0, round(float(clip_t) - float(half_window_s), 3))
        win_end = round(win_start + 2.0 * float(half_window_s), 3)
    samples, actual_start = decode_pcm_window(media_path, win_start, win_end, sample_rate=SAMPLE_RATE)
    repaired, removed_s = splice_pcm_excisions(samples, SAMPLE_RATE, actual_start, excisions_clip or [])

    if want_mp3:
        play_samples = repaired
        if sel_start_rel is not None and sel_end_rel is not None and sel_end_rel > sel_start_rel:
            s0 = max(0, min(len(repaired), int(round(float(sel_start_rel) * SAMPLE_RATE))))
            s1 = max(s0, min(len(repaired), int(round(float(sel_end_rel) * SAMPLE_RATE))))
            play_samples = repaired[s0:s1]
        return {
            "mp3_bytes": encode_pcm_to_mp3_bytes(play_samples, SAMPLE_RATE),
            "duration": round(len(play_samples) / float(SAMPLE_RATE), 3),
            "total_removed_s": removed_s,
        }

    wf = extract_peaks_from_samples(repaired, num_bins=num_bins, sample_rate=SAMPLE_RATE)
    return {
        "win_start_clip": round(actual_start, 3),
        "win_end_clip": round(actual_start + (len(samples) / float(SAMPLE_RATE)), 3),
        "original_duration": round(len(samples) / float(SAMPLE_RATE), 3),
        "duration": wf["duration"],
        "total_removed_s": removed_s,
        "bins": wf["bins"],
        "peaks": wf["peaks"],
    }


def _repaired_seg_offset_to_source(
    src_start: float,
    src_end: float,
    offset_s: float,
    persisted_cuts: List[List[float]],
) -> float:
    """Convert an offset inside an already-excised speech segment back to original source time."""
    remaining = max(0.0, float(offset_s))
    cur = float(src_start)
    for cut in (persisted_cuts or []):
        ca, cb = float(cut[0]), float(cut[1])
        if cb <= cur:
            continue
        keep = max(0.0, ca - cur)
        if remaining <= keep:
            return round(min(src_end, cur + remaining), 3)
        remaining -= keep
        cur = max(cur, cb)
    return round(min(src_end, cur + remaining), 3)


def map_clip_excision_to_segments(
    clip_start: float,
    clip_end: float,
    out_segs: List[Dict[str, Any]],
    intro_duration_s: float = None,
) -> List[Dict[str, Any]]:
    """Map an excision range [clip_start, clip_end] in assembled Clip time to speech segment source ranges.

    Handles both fresh clips and Round-2+ clips that already have persisted excisions
    (stepping over each segment's ``persisted_excisions`` so source timestamps stay exact).
    """
    intro_duration_s = _require_intro_duration_s(intro_duration_s, "map_clip_excision_to_segments")
    mapped: List[Dict[str, Any]] = []
    a = float(clip_start)
    b = float(clip_end)
    if b <= a + 0.005:
        return mapped
    for seg in out_segs:
        if seg.get("type") != "audio":
            continue
        seg_clip_s = float(intro_duration_s) + float(seg.get("mux_start") or 0.0)
        seg_clip_e = float(intro_duration_s) + float(seg.get("mux_end") or seg_clip_s)
        ov_a = max(a, seg_clip_s)
        ov_b = min(b, seg_clip_e)
        if ov_b > ov_a + 0.005:
            src_base = float(seg.get("start") or 0.0)
            src_end = float(seg.get("end") or src_base)
            persisted = seg.get("persisted_excisions") or []
            src_a = _repaired_seg_offset_to_source(src_base, src_end, ov_a - seg_clip_s, persisted)
            src_b = _repaired_seg_offset_to_source(src_base, src_end, ov_b - seg_clip_s, persisted)
            if src_b > src_a + 0.005:
                mapped.append({
                    "seg_index": int(seg["seg_index"]),
                    "start_s": src_a,
                    "end_s": src_b,
                    "duration_s": round(src_b - src_a, 3),
                })
    return mapped


def apply_clip_excision(clip_start, clip_end, out_segs, intro_duration_s=None,
                        tail_map=None):
    """Issue 265: map a clip-time selection with NO silent partial.

    Returns {"mapped": [...], "selected_s":, "mapped_s":, "unmapped": [[a,b],...],
    "refused": bool, "warning": str|None}. A selection that maps to nothing
    is REFUSED (never persisted); a partial selection persists what maps and
    names the dropped seconds in a copyable warning. Callers persist
    selected_s/note on the excision entry and echo the outcome.
    Issue 280: tail_map covers the voiced tail past the last captioned
    word — a tail-only selection converts to an end-trim excision on the
    last audio segment (subtract handles end trims); a mixed selection
    excises the speech part and trims the tail part. Pure sting/music/
    intro/outro selections are still refused, now naming the region.
    """
    intro_duration_s = _require_intro_duration_s(intro_duration_s, "apply_clip_excision")
    a = float(clip_start)
    b = float(clip_end)
    selected_s = round(max(0.0, b - a), 3)
    # Issue 280: split speech / tail / beyond first; speech maps per
    # sub-range through the established path, tail converts to a trim.
    split = split_selection_speech_tail(a, b, out_segs, intro_duration_s, tail_map)
    mapped = []
    for sa, sb in split["speech"]:
        mapped.extend(map_clip_excision_to_segments(
            sa, sb, out_segs, intro_duration_s=intro_duration_s))
    trim_notes = []
    if split["tail"] is not None:
        _trim = map_tail_range_to_trim(split["tail"][0], split["tail"][1], tail_map)
        if _trim.get("refused"):
            split["beyond"].append(split["tail"])
            split["beyond"].sort()
            trim_notes.append("tail not trimmable: %s" % _trim["refused"])
        else:
            mapped.append(_trim)
            trim_notes.append(_trim["note"])
    mapped_s = round(sum(float(m.get("duration_s") or 0.0) for m in mapped), 3)
    unmapped = split["beyond"]
    refused = (not mapped) and selected_s > 0.005
    warning = None
    if refused:
        warning = ("selection [%.2f, %.2f]s maps to no speech audio; "
                   "nothing persisted" % (a, b))
        if trim_notes:
            warning += " (%s)" % " | ".join(trim_notes)
        if unmapped:
            warning += (" (sting/music/outro region %s)" % (
                ", ".join("[%.2f, %.2f]" % (u[0], u[1]) for u in unmapped)))
    else:
        parts = []
        if unmapped:
            parts.append("dropped clip ranges %s (sting/music/outro region, no speech source)" % (
                ", ".join("[%.2f, %.2f]" % (u[0], u[1]) for u in unmapped)))
        parts.extend(trim_notes)
        if parts:
            warning = ("selection [%.2f, %.2f]s persists %.3fs of %.3fs; %s" % (
                a, b, mapped_s, selected_s, " | ".join(parts)))
    return {"mapped": mapped, "selected_s": selected_s, "mapped_s": mapped_s,
            "unmapped": unmapped, "refused": refused, "warning": warning}
