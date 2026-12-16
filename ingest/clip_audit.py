"""Issue 243: Clip Audit, strict spoken Clip+number cue parser, sting placement, and Cutroom reseed.

Pure, hub-first, deterministic helpers imported by ingest/server.py.
- Bug 1: Compute clip count, per-clip durations, over-3:00 count, and worst clip upfront from transcript.
- Bug 2: Audit spoken Clip+number sequence individually (missing, duplicate, out-of-order) with timestamps/text.
- Bug 3: Place stings ONLY immediately before spoken Clip+number cues; generic 'clip' never triggers.
- Bug 4: Build reseeded Cutroom plan.json from audited cues, invalidating stale artifacts/status.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

MAX_CLIP_SEC = 180.0

_UNIT_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS_WORDS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
}
_GENERIC_PRECEDING = {
    "next", "previous", "last", "final", "this", "that", "each", "every", "another",
}

STING_POOL = [
    "Bluesy Vibes (Sting) - Doug Maxwell_Media Right Productions.mp3",
    "Howling (Sting) - Gunnar Olsen.mp3",
    "Demilitarized Zone (Sting) - Ethan Meixsell.mp3",
    "Double Helix (Sting) - Ethan Meixsell.mp3",
]


def _clean_token(raw: Any) -> str:
    return re.sub(r"[^a-z0-9\-]", "", str(raw or "").strip().lower())


def parse_spoken_number(words: list[dict], idx: int) -> tuple[int | None, int]:
    """Parse a spoken integer starting at words[idx].

    Returns (number, tokens_consumed) or (None, 0).
    Supports Arabic digits ('10', '21'), English words ('one'..'nineteen', 'twenty'),
    hyphenated ('twenty-one'), and two-word compounds ('twenty', 'one').
    """
    if idx < 0 or idx >= len(words):
        return None, 0
    tok = _clean_token(words[idx].get("word"))
    if not tok:
        return None, 0
    if tok.isdigit():
        val = int(tok)
        if 0 <= val <= 99:
            return val, 1
        return None, 0
    if tok in _UNIT_WORDS:
        return _UNIT_WORDS[tok], 1
    if "-" in tok:
        parts = tok.split("-", 1)
        if parts[0] in _TENS_WORDS and parts[1] in _UNIT_WORDS and 1 <= _UNIT_WORDS[parts[1]] <= 9:
            return _TENS_WORDS[parts[0]] + _UNIT_WORDS[parts[1]], 1
    if tok in _TENS_WORDS:
        base = _TENS_WORDS[tok]
        if idx + 1 < len(words):
            nxt = _clean_token(words[idx + 1].get("word"))
            if nxt in _UNIT_WORDS and 1 <= _UNIT_WORDS[nxt] <= 9:
                return base + _UNIT_WORDS[nxt], 2
        return base, 1
    return None, 0


def _snippet(words: list[dict], center_idx: int, before: int = 2, after: int = 6) -> str:
    lo = max(0, center_idx - before)
    hi = min(len(words), center_idx + after)
    return " ".join(str(w.get("word") or "").strip() for w in words[lo:hi]).strip()


def _title_after_cue(words: list[dict], after_idx: int, cue_num: int) -> str:
    """Derive a clean short title from the 2..6 words spoken right after 'Clip N'."""
    toks = []
    for w in words[after_idx : after_idx + 6]:
        raw = str(w.get("word") or "").strip()
        if not raw:
            continue
        toks.append(raw)
        if raw.endswith((".", "?", "!", ":", ";")) and len(toks) >= 2:
            break
    cleaned = re.sub(r"[\.\?\!\:\;,]+$", "", " ".join(toks)).strip()
    if not cleaned:
        return f"Clip {cue_num}"
    # Title-case lightly without destroying acronyms
    out_words = []
    for t in cleaned.split()[:6]:
        out_words.append(t if (t.isupper() and len(t) > 1) else t.capitalize())
    return " ".join(out_words)


def audit_transcript_clips(
    words: list[dict],
    total_duration: float | None = None,
    max_clip_sec: float = MAX_CLIP_SEC,
) -> dict[str, Any]:
    """Audit spoken 'Clip N' cues from word-level transcript timestamps.

    Strictly matches exact word 'clip' immediately followed by a spoken number.
    Generic 'clip' mentions (e.g. 'in the next clip...') are recorded in
    `generic_mentions` and NEVER trigger a cue or sting.
    """
    words = words or []
    if total_duration is None or total_duration <= 0:
        total_duration = float(words[-1].get("end", 0.0)) if words else 0.0
    total_duration = round(float(total_duration), 2)

    raw_cues: list[dict[str, Any]] = []
    generic_mentions: list[dict[str, Any]] = []

    i = 0
    n = len(words)
    while i < n:
        tok = _clean_token(words[i].get("word"))
        if tok == "clip":
            prev_tok = _clean_token(words[i - 1].get("word")) if i > 0 else ""
            num, consumed = parse_spoken_number(words, i + 1)
            st = round(float(words[i].get("start", 0.0)), 2)
            if num is None:
                generic_mentions.append({
                    "start": st,
                    "word_idx": i,
                    "snippet": _snippet(words, i),
                    "reason": "generic_clip_no_number",
                })
                i += 1
                continue
            if prev_tok in _GENERIC_PRECEDING:
                generic_mentions.append({
                    "start": st,
                    "word_idx": i,
                    "snippet": _snippet(words, i),
                    "reason": f"generic_preceding_{prev_tok}",
                })
                i += 1
                continue
            end_tok_idx = i + consumed
            en = round(float(words[end_tok_idx].get("end", st)), 2)
            raw_phrase = " ".join(
                str(words[k].get("word") or "").strip() for k in range(i, end_tok_idx + 1)
            ).strip()
            raw_cues.append({
                "num": num,
                "start": st,
                "end": en,
                "word_idx": i,
                "after_idx": end_tok_idx + 1,
                "raw_phrase": raw_phrase,
                "snippet": _snippet(words, i),
                "title": _title_after_cue(words, end_tok_idx + 1, num),
            })
            i = end_tok_idx + 1
            continue
        i += 1

    # Classify duplicates and out-of-order cues
    seen_nums: set[int] = set()
    primary_cues: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    out_of_order: list[dict[str, Any]] = []
    max_seen_num = -1

    for cue in raw_cues:
        cnum = cue["num"]
        if cnum in seen_nums:
            dup = dict(cue, status="duplicate")
            duplicates.append(dup)
            continue
        seen_nums.add(cnum)
        status = "ok"
        if cnum < max_seen_num:
            status = "out_of_order"
            out_of_order.append(dict(cue, status="out_of_order", prev_max=max_seen_num))
        else:
            max_seen_num = cnum
        primary_cues.append(dict(cue, status=status))

    # Compute durations for primary cues in chronological order
    clips: list[dict[str, Any]] = []
    for idx, cue in enumerate(primary_cues):
        st = float(cue["start"])
        en = float(primary_cues[idx + 1]["start"]) if idx + 1 < len(primary_cues) else total_duration
        dur = round(max(0.0, en - st), 2)
        over = dur > max_clip_sec
        st_label = cue["status"]
        if st_label == "ok" and over:
            st_label = "over"
        clips.append({
            "num": cue["num"],
            "cue_label": f"Clip {cue['num']}",
            "title": cue["title"],
            "start": round(st, 2),
            "end": round(en, 2),
            "duration": dur,
            "over_limit": over,
            "status": st_label,
            "word_idx": cue["word_idx"],
            "snippet": cue["snippet"],
        })

    # Sequence completeness check (1..max_num, or min..max if 0 is used)
    missing_numbers: list[int] = []
    if clips:
        lo_num = min(1, min(c["num"] for c in clips))
        hi_num = max(c["num"] for c in clips)
        present = {c["num"] for c in clips}
        missing_numbers = [k for k in range(lo_num, hi_num + 1) if k not in present]

    # Unified display rows ordered by clip number (including missing rows)
    rows: list[dict[str, Any]] = []
    if clips:
        by_num = {c["num"]: c for c in clips}
        lo_num = min(1, min(c["num"] for c in clips))
        hi_num = max(c["num"] for c in clips)
        for k in range(lo_num, hi_num + 1):
            if k in by_num:
                rows.append(by_num[k])
            else:
                rows.append({
                    "num": k,
                    "cue_label": f"Clip {k}",
                    "title": "",
                    "start": None,
                    "end": None,
                    "duration": None,
                    "over_limit": False,
                    "status": "missing",
                    "word_idx": None,
                    "snippet": "",
                })

    over_clips = [c for c in clips if c["over_limit"]]
    worst = max(clips, key=lambda c: c["duration"]) if clips else None

    return {
        "total_duration": total_duration,
        "max_clip_sec": max_clip_sec,
        "clips_found": len(clips),
        "under_limit_count": len(clips) - len(over_clips),
        "over_limit_count": len(over_clips),
        "worst_clip": {
            "num": worst["num"],
            "cue_label": worst["cue_label"],
            "duration": worst["duration"],
            "start": worst["start"],
        } if worst else None,
        "missing_numbers": missing_numbers,
        "duplicates": duplicates,
        "out_of_order": out_of_order,
        "generic_mentions_count": len(generic_mentions),
        "generic_mentions": generic_mentions[:25],
        "clips": clips,
        "rows": rows,
        "has_issues": bool(missing_numbers or duplicates or out_of_order or over_clips),
    }


def build_stings_from_audit(
    audit: dict[str, Any],
    words: list[dict],
    total_duration: float | None = None,
) -> list[dict[str, Any]]:
    """Place stings ONLY immediately before spoken Clip+number cues (Bug 3).

    Generic 'clip' mentions never trigger a sting. Alternating Bluesy Vibes / Howling
    stings are placed immediately before each spoken Clip N cue after the opening clip,
    plus deepDive-conclusion.mp3 at the end of the episode.
    """
    clips = audit.get("clips") or []
    words = words or []
    dur = float(total_duration or audit.get("total_duration") or 0.0)
    stings: list[dict[str, Any]] = []

    inter_idx = 0
    for idx, clip in enumerate(clips):
        if idx == 0:
            continue
        cue_start = float(clip["start"])
        if cue_start <= 2.0 or (dur > 0 and cue_start >= dur - 2.0):
            continue
        # Place immediately before the spoken 'Clip N' word
        w_idx = clip.get("word_idx")
        at_sec = cue_start
        if isinstance(w_idx, int) and w_idx > 0 and w_idx < len(words):
            prev_end = float(words[w_idx - 1].get("end", cue_start))
            at_sec = round(min(cue_start, max(prev_end, cue_start - 0.15)), 2)
        else:
            at_sec = round(cue_start, 2)

        music_file = (
            STING_POOL[0] if inter_idx % 2 == 0 else STING_POOL[1]
        )
        inter_idx += 1
        stings.append({
            "id": f"sting_clip_{clip['num']}_{int(at_sec * 10)}",
            "at": at_sec,
            "music_file": music_file,
            "mode": "fade_2s_xfade_10",
            "duck_db": -14,
            "duration": 5.5,
            "cue_num": clip["num"],
            "reason": f"Before {clip['cue_label']} ({clip.get('title') or clip['cue_label']})",
        })

    if words:
        outro_at = round(float(words[-1].get("end", dur)), 2)
        if outro_at > 5.0:
            stings.append({
                "id": f"sting_outro_{int(outro_at * 10)}",
                "at": outro_at,
                "music_file": "deepDive-conclusion.mp3",
                "mode": "fade_2s_xfade_10",
                "duck_db": -14,
                "duration": 5.5,
                "reason": "Episode Finale Sign-Off",
            })

    return stings


def build_reseeded_plan_from_audit(
    audit: dict[str, Any],
    words: list[dict],
    episode_title: str = "",
) -> list[dict[str, Any]]:
    """Build a fresh Cutroom plan.json directly from audited spoken Clip N cues (Bug 4).

    Invalidates all stale Mosaic/publish/render fields and populates body-relative
    _caption_words + _caption_words_sig so Beats/Cutroom work cleanly out of the box.
    """
    clips = audit.get("clips") or []
    words = words or []
    plan: list[dict[str, Any]] = []

    for idx, clip in enumerate(clips):
        st = round(float(clip["start"]), 2)
        en = round(float(clip["end"]), 2)
        dur = round(max(0.0, en - st), 2)
        clip_words = [
            w for w in words
            if st - 0.02 <= ((float(w.get("start", 0.0)) + float(w.get("end", 0.0))) / 2.0) <= en + 0.02
        ]
        seg_text = " ".join(str(w.get("word") or "").strip() for w in clip_words).strip()
        sting_file = STING_POOL[idx % len(STING_POOL)]
        segments = [
            {
                "type": "audio",
                "start": st,
                "end": en,
                "duration": dur,
                "text": seg_text,
            },
            {
                "type": "music",
                "music_file": sting_file,
                "duration": 5.5,
            },
        ]
        body_words = [
            {
                "word": str(w.get("word") or "").strip(),
                "start": round(max(0.0, float(w.get("start", st)) - st), 2),
                "end": round(max(0.04, float(w.get("end", st)) - st), 2),
            }
            for w in clip_words
            if str(w.get("word") or "").strip()
        ]
        audio_sig = hashlib.md5(
            json.dumps({"segments": segments, "excisions": []}, sort_keys=True).encode("utf-8")
        ).hexdigest()

        title = clip.get("title") or clip.get("cue_label") or f"Clip {clip['num']}"
        if idx == 0 and episode_title and title.lower().startswith("clip "):
            title = episode_title

        plan.append({
            "num": idx,
            "cue_num": clip["num"],
            "title": title,
            "start": st,
            "end": en,
            "duration": round(dur + 5.5, 2),
            "audio_duration": dur,
            "locked": False,
            "segments": segments,
            "_caption_words": body_words,
            "_caption_words_sig": audio_sig,
        })

    return plan
