"""Spec H2 — composite assembler (defect-specs/deepdive-spec-h2-composite-assembler.md).

Ports the proven 249 trial build scripts into app code — it does NOT invent
a new assembler. Reference implementation ported verbatim in behavior:

- v6 frame scripts in 249-composite-test-v6/:
  gen_v6.py      -> build_caption_ass (karaoke ASS writer)
  build_v6.py    -> SEGMENT_FILTER + build_segment_cmd (ffmpeg per-clip build)
  strip_v6.py    -> host-strip constants (1920x120, 3.0 s loop, mic geometry)
  mkconcat6.py   -> write_concat_list (ffmpeg concat demuxer list)
  measure_v6.py  -> frame-measurement expectations (trial geometry evidence)
  abtest.py      -> caption line-spacing finding (hard-placed lines, ASS
                    LineSpacing field ignored by the renderer)
- full-build script in 249-composite-test-full/:
  gen_full.py        -> same caption builder over clips 3..20 (its
                      title_band_ass static-band fallback for caption-less
                      clips 3/4 is prototype-only and is NOT ported: a clip
                      with no caption data is a reported exception per H2 s2)
  build_full.py    -> same segment builder with run IDs from the plan
                      (mosaic_run_id) instead of the v6 hardcoded table
  mkconcat_full.py -> concat list over v6 segs 0-2 + full segs 3-20
  gen_art.py       -> Manim artifact stage-time rule (stages at sentence
                      boundaries of the clip transcript, title first) —
                      recorded here as plan_artifact_timings descriptors
  full_artifacts.py -> the sustained-artifact shape (one continuous scene
                      per clip): ambient + title Write + staged FadeIns
  inv.py / ffall.py -> run-artifact inventory + duration probe pattern
                      (delegated to spec_h.health_check_run_artifacts)
  redownload_missing.py -> heal path (re-download by run ID, hub write
                      only; delegated, never a fresh run without the word)
  hooks.py / offset.py / plan_struct.py -> diagnosis scripts: caption
                      chunks carry a +1.5 s offset and must NOT be used;
                      body-relative _caption_words are the caption source

What this module does NOT do (guardrails):
- never triggers Mosaic: build_segment_cmd only DESCRIBES the ffmpeg argv;
  execution happens solely through the manual UI retrigger path;
- never substitutes: no compiled clip, no generically-named body file
  without run-ID provenance, no fresh run without the user's word;
- never invents a left pane: a clip with no Manim artifact is reported
  not-ready, never a silent Mosaic-only segment;
- captions required per clip: missing data is a reported exception, and
  the kill rule stands (imported from spec_h, not redefined).
"""

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

SPEC_ID = "deepdive-spec-h2-composite-assembler"
TRIAL_EPISODE = "249"

# --------------------------------------------------------------------------
# 1. Frame contract (hard-coded style elements — a recode, never a retrigger)
# --------------------------------------------------------------------------
FRAME_W = 1920
FRAME_H = 1080
CHROME_W = 1920
CHROME_H = 1080
HOST_STRIP_W = 1920
HOST_STRIP_H = 120
HOST_STRIP_LOOP_S = 3.0
HOST_NAME_LEFT_X = 590    # SATOSHA center: above left-panel center
HOST_NAME_RIGHT_X = 1330  # SATOSHI center: above right-panel center
HOST_BG = (0, 0, 0)       # strip video bg (baked into strip_249/250.mp4, still black;
                        # Issue 281 notes the strip-vs-grey-chrome edge at y=120 as a known
                        # remaining boundary — the strip loop has no in-repo generator)
PANEL_SIZE = 740          # left Manim 740x740 + right Mosaic 740x740
ART_POS = (220, 130)      # left pane overlay origin in the 1920x1080 frame (10px below host strip, Spec H2 XXIX)
MOS_POS = (960, 130)      # right pane overlay origin (10px below host strip, Spec H2 XXIX)
MOSAIC_SRC_SIZE = 1080    # run artifact body render, scaled exact, NEVER cropped
CHROME_FRAMERATE = 30
SEGMENT_CODEC = ("libx264", "veryfast", 20)  # codec, preset, crf (trial)
# Issue 271: the vertical 1080x1920 Shorts cut is quality-targeted (mostly
# black frames / thin lines / slow motion compress well): CRF30 + AAC 96k.
# Horizontal keeps SEGMENT_CODEC (CRF20) — unchanged by this issue.
VERTICAL_CODEC = ("libx264", "veryfast", 30)
VERTICAL_AUDIO_BITRATE = "96k"

# Issue 195: trailing music sting strip (longform excludes the final sting;
# shorts/Mosaic runs keep it). Cut at the sting start (or last speech +
# natural tail when the sting timing is unprovable); never clip speech.
STING_STRIP_TAIL_S = 0.35       # natural tail after last speech (fallback cut)
STING_STRIP_VIDEO_FADE_S = 0.5  # baked video-only fade-out at segment end
STING_STRIP_AUDIO_FADE_S = 0.1  # anti-click audio fade-out (audio only)
STING_STRIP_MIN_S = 1.0         # trailing music shorter than this is ignored
SEGMENT_SIDECAR_VERSION = 2     # v2: inputs fingerprint carries strip keys

# Captions band (below the strip, karaoke yellow current word; trial sizes —
# half the too-big early sample — baked in, never per-clip).
CAPTION_FONT_SIZE = 28
CAPTION_LINE_TOP_PX = 42  # hard-placed line tops; the ASS LineSpacing field
CAPTION_Y_SINGLE = 162    # is ignored by the renderer (trial abtest.py)
CAPTION_Y_FIRST = 141
CAPTION_Y_SECOND = 183
CAPTION_MAX_LINE_CHARS = 40
CAPTION_LINE_BREAK_GAP_S = 0.9
CAPTION_FILL_FROM_ZERO_S = 0.5  # first event starts here -> hold first line at 0.0

# Concat joints: the trial's 1-tick DTS overlaps at the joints are a known
# cosmetic artifact — accepted and reported, not silently re-timed.
CONCAT_JOINT_NOTE = "1-tick DTS overlaps at concat joints (trial-known cosmetic)"


def composite_frame_spec():
    """Fixed 1920x1080 layout descriptor (spec H2 section 1 / XXIX Issue 163)."""
    return {
        "frame": (FRAME_W, FRAME_H),
        "chrome": {"size": (CHROME_W, CHROME_H), "framerate": CHROME_FRAMERATE},
        "host_strip": {"size": (HOST_STRIP_W, HOST_STRIP_H),
                       "origin": (0, 0),
                       "loop_s": HOST_STRIP_LOOP_S,
                       "names": ("SATOSHA", "SATOSHI"),
                       "name_centers_x": (HOST_NAME_LEFT_X, HOST_NAME_RIGHT_X),
                       "vertical": "mic-base level", "mics": 1,
                       "background": "pure black, no visible band"},
        "captions_band": None,
        "middle_band": {"left": f"Manim {PANEL_SIZE}x{PANEL_SIZE}",
                        "right": f"Mosaic {PANEL_SIZE}x{PANEL_SIZE}",
                        "origins": {"art": ART_POS, "mosaic": MOS_POS}},
        # Issue 277: no footer anywhere in the longform frame — pure-black
        # chrome (no rule line, no labels, no per-clip center text).
        "footer": None,
    }


# --------------------------------------------------------------------------
# Segments ground zero for CONTENT (spec H2 s2: the clip's `segments` list
# decides which audio/stings/order — start/end/duration/audio_duration/
# rendered_duration are derived bookkeeping and may be stale, never read them
# for timing). DURATION comes from the clip's Mosaic run file via ffprobe
# (clip_composite_duration); segments-minus-crossfades is fallback only.
# --------------------------------------------------------------------------
def segments_hash(segments):
    """Audio signature of a clip's segments list (md5 of canonical JSON).

    Same construction as the compile path (_audio_sig in ddma.py): the
    Mosaic run path records this alongside the run ID when a run completes,
    and the assembler compares it against the clip's current segments.
    """
    return hashlib.md5(json.dumps(segments or [], sort_keys=True
                                  ).encode("utf-8")).hexdigest()


def clip_ground_zero_duration(clip):
    """Segments-minus-crossfades fallback (content ground zero, NOT timing).

    Sums audio/music segment durations minus crossfades, mirroring the
    Cutroom display (sum of segments minus crossfades). Segments still decide
    CONTENT (which audio/stings/order — golden rule stands); they no longer
    decide DURATION. Used only when no run file exists for the clip.
    """
    total = sum(float(s.get("duration", 0) or 0)
                for s in (clip.get("segments") or []))
    xfades = sum(float(s.get("crossfade", 0) or 0)
                 for s in (clip.get("segments") or []))
    return total - xfades


def probe_run_duration(run_path, probe=None):
    """ffprobe the run artifact's duration (Spec H heal-pattern probe).

    probe: optional callable(path_str) -> float (test seam, same role as the
    probe param of spec_h.verify_run_artifact / health_check_run_artifacts).
    Without it, runs ffprobe format=duration. Returns a float or None —
    never raises, never substitutes another file: the caller passes the real
    run-ID artifact path only.
    """
    try:
        if probe is not None:
            return float(probe(str(run_path)))
        if shutil.which("ffprobe") is None:
            return None
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(run_path)],
            capture_output=True, text=True, timeout=15)
        if p.returncode == 0 and p.stdout.strip():
            return float(p.stdout.strip())
    except Exception:
        pass
    return None


def resolve_clip_run_path(ep, clip, dd_hub_root=None, run_path=None):
    """Resolve the clip's real run-ID artifact path (never a substitute).

    Returns a Path or None. Only the canonical
    {ep}-{clip}-mosaic-{run_id}.mp4 (via spec_h.canonical_run_artifact_path)
    or an explicitly passed run_path is ever returned — never the compiled
    clip, never a generically-named body file.
    """
    if run_path is not None:
        return Path(run_path)
    run_id = (clip.get("mosaic_run_id") or clip.get("run_id") or "").strip() \
        if isinstance(clip, dict) else ""
    if not run_id or dd_hub_root is None:
        return None
    import spec_h_composite_longform as spec_h
    return spec_h.canonical_run_artifact_path(
        dd_hub_root, ep, clip.get("num"), run_id)


def clip_composite_duration(clip, ep=None, dd_hub_root=None, run_path=None,
                            probe=None):
    """Clip composite duration: the RUN FILE decides duration.

    Probes the clip's Mosaic run file via ffprobe (heal-pattern probe) and
    returns that duration. Falls back to segments-minus-crossfades ONLY when
    no run file exists (missing run_id or file absent) or the probe yields
    nothing. Segments still decide CONTENT (golden rule); this decides
    DURATION so both panes render to the same length. Read-only: never
    triggers Mosaic, never substitutes another file.
    """
    candidate = resolve_clip_run_path(ep, clip, dd_hub_root, run_path) \
        if (run_path is not None or (ep is not None
                                     and dd_hub_root is not None)) else None
    if candidate is not None and Path(candidate).exists():
        probed = probe_run_duration(candidate, probe=probe)
        if probed is not None:
            return probed
    return clip_ground_zero_duration(clip)


def clip_composite_duration_explained(clip, ep=None, dd_hub_root=None,
                                      run_path=None, probe=None):
    """Same as clip_composite_duration plus the source of the number.

    Returns (duration, source) where source is "run-file-probe" or
    "segments-fallback (no run file)". The Manim side renders to the same
    duration so both panes stay in sync.
    """
    candidate = resolve_clip_run_path(ep, clip, dd_hub_root, run_path) \
        if (run_path is not None or (ep is not None
                                     and dd_hub_root is not None)) else None
    if candidate is not None and Path(candidate).exists():
        probed = probe_run_duration(candidate, probe=probe)
        if probed is not None:
            return probed, "run-file-probe"
    return clip_ground_zero_duration(clip), "segments-fallback (no run file)"


def clip_strip_toggle(clip):
    """Per-clip "Strip final sting" toggle (Issue 195). Default ON.

    Absent/None/True -> True (strip); explicit False -> keep full Mosaic
    length. Persisted on the plan clip dict by /api/beats/set_strip_final_sting.
    """
    v = (clip or {}).get("strip_final_sting", True)
    if v is None:
        return True
    return bool(v)


def _acoustic_speech_tail_end(run_path, caption_end, sting_start):
    """Acoustic end of the last speech in the run (Issue 282, read-only).

    Caption word timings routinely end early (Whisper marks the last voiced
    frame; sibilant frication + room decay run on) — cutting at caption end
    + 0.35s sliced "realities." to "realt" on 253-3 (strong frication was
    still present 0.35s past the caption end, decay audible for ~1s).
    Scans the run forward from the caption end for the last above-floor
    20ms RMS frame, then adds a 0.25s valley guard. The result only ever
    EXTENDS the caption-based end and never passes sting_start. Returns
    None on any failure (caller keeps the caption fallback — a merge must
    never fail because of this probe). Pure stdlib (array module).
    """
    try:
        import array as _arr
        cap = float(caption_end)
        st = float(sting_start)
        if not (st > cap):
            return None
        if not run_path or not os.path.exists(str(run_path)):
            return None
        if shutil.which("ffmpeg") is None:
            return None
        w0 = max(0.0, cap - 0.2)
        w1 = min(st, cap + 8.0)  # speech never trails the caption by 8s; bounds cost
        if w1 <= w0 + 0.05:
            return None
        p = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "%.3f" % w0, "-t", "%.3f" % (w1 - w0),
             "-i", str(run_path), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        if not p.stdout or len(p.stdout) < 640:
            return None
        pcm = _arr.array("h", p.stdout)
        n = len(pcm)
        step = 320  # 20ms frames at 16kHz
        floor = 0.010 * 32768.0
        last_active = None
        for i in range(0, n - step + 1, step):
            seg = pcm[i:i + step]
            mean_sq = sum(x * x for x in seg) / float(len(seg))
            if mean_sq > floor * floor:
                last_active = w0 + (i + step) / 16000.0
        if last_active is None:
            return None
        return round(min(st, last_active + 0.25), 3)
    except Exception:
        return None


def design_title_signature(design):
    """Issue 287 Req 3: the title-relevant slice of a clip design.

    (kind, titles, item count + texts, reveal timings rounded, stage
    count). Two designs with equal structural keys but different title
    text are a "title-only" change; anything else structural is
    "structural".
    """
    if not isinstance(design, dict):
        return ["unknown"]

    def _rt(v):
        try:
            return round(float(v), 3)
        except Exception:
            return 0.0

    items = design.get("toc_items") or []
    times = design.get("toc_reveal_times") or []
    stages = design.get("stages") or []
    # JSON-native (lists, not tuples): title_sig is stamped into merge
    # sidecars, and a tuple would never equal its JSON round-trip.
    return [str(design.get("kind") or ""),
            str(design.get("title") or ""),
            str(design.get("toc_title") or ""),
            [str(t) for t in items],
            [_rt(t) for t in times],
            len(stages)]


def design_change_scope(old_design, new_design):
    """Issue 287 Req 3: "identical" | "title-only" | "structural".

    old_design may be a design dict or a stored title-signature
    tuple/list (as stamped in merge sidecars); a missing/unknown old
    design cannot be proven title-only, so "structural".
    """
    try:
        new_sig = design_title_signature(new_design)
    except Exception:
        return "structural"
    try:
        if isinstance(old_design, (list, tuple)):
            old_sig = tuple(old_design)
        else:
            old_sig = design_title_signature(old_design)
    except Exception:
        return "structural"
    if not old_sig or old_sig == ["unknown"]:
        return "structural"
    if list(old_sig) == list(new_sig):
        return "identical"
    if (len(old_sig) == len(new_sig) == 6
            and old_sig[0] == new_sig[0]
            and len(old_sig[3]) == len(new_sig[3])
            and list(old_sig[4]) == list(new_sig[4])
            and old_sig[5] == new_sig[5]):
        return "title-only"
    return "structural"


def detect_trailing_sting_trim(clip, run_duration=None, run_path=None,
                               probe=None):
    """Decide the longform end for a clip with a trailing music sting.

    Returns a dict: {status, toggle_on, sting_start, longform_end,
    trim_seconds, run_duration, detail} where status is one of:
      "strip"             trailing sting proven, cut at sting start
                          (or last speech + tail, whichever is earlier)
      "no_trailing_sting" last plan segment is not music (unchanged)
      "ambiguous_overlap" sting starts at/before last speech (report,
                          never cut speech)
      "unproven"         missing run/words/timing (report, no cut)
      "off"              toggle OFF (keep full Mosaic length)

    Never guesses: without plan proof the segment is left full-length.
    """
    info = {"status": "unproven", "toggle_on": clip_strip_toggle(clip),
            "sting_start": None, "longform_end": None, "trim_seconds": 0.0,
            "run_duration": None, "detail": ""}
    if not info["toggle_on"]:
        info["status"] = "off"
        info["detail"] = "strip toggle OFF — keeping full Mosaic length"
        return info
    segs = (clip or {}).get("segments") or []
    last = (segs[-1] or {}) if segs else {}
    if not segs or str(last.get("type") or "").lower() != "music" \
            or not last.get("music_file"):
        info["status"] = "no_trailing_sting"
        info["detail"] = "no trailing music segment in plan"
        return info
    if not any(str((s or {}).get("type") or "").lower() == "audio"
               and float((s or {}).get("duration") or 0) > 0
               for s in segs[:-1]):
        info["detail"] = "trailing music but no speech segments before it"
        return info
    sting_len = float(last.get("duration") or 0)
    if sting_len < STING_STRIP_MIN_S:
        info["detail"] = ("trailing music too short to strip "
                          "(%.2fs)" % sting_len)
        return info
    run_dur = run_duration
    if (run_dur is None or not run_dur > 0) and run_path is not None:
        try:
            run_dur = probe_run_duration(str(run_path), probe=probe)
        except Exception:
            run_dur = None
    if run_dur is None or not run_dur > 0:
        info["detail"] = "Mosaic run duration unknown (no run file)"
        return info
    info["run_duration"] = round(float(run_dur), 3)
    sting_start = float(run_dur) - sting_len
    if not (0 < sting_start < float(run_dur)):
        info["detail"] = "sting start outside run bounds"
        return info
    info["sting_start"] = round(sting_start, 3)
    words = (clip or {}).get("_caption_words") or []
    last_end = None
    try:
        ends = [float(w.get("end")) for w in words
                if w.get("end") is not None]
        last_end = max(ends) if ends else None
    except Exception:
        last_end = None
    if last_end is None:
        info["detail"] = "no caption word timings to guard speech"
        return info
    if sting_start < float(last_end):
        info["status"] = "ambiguous_overlap"
        info["detail"] = ("trailing sting starts at %.2fs but last speech "
                          "ends at %.2fs — refusing to cut speech"
                          % (sting_start, float(last_end)))
        return info
    end = min(sting_start, float(last_end) + STING_STRIP_TAIL_S)
    # Issue 282: the caption end routinely predates the acoustic word end
    # (sibilant + decay). Extend to the probed acoustic tail when the run
    # file is available — only ever later, never past the sting start.
    acoustic_end = None
    try:
        if run_path is not None:
            acoustic_end = _acoustic_speech_tail_end(run_path, float(last_end),
                                                     sting_start)
    except Exception:
        acoustic_end = None
    if acoustic_end is not None and acoustic_end > end:
        end = min(sting_start, acoustic_end)
    info["status"] = "strip"
    info["longform_end"] = round(end, 3)
    info["trim_seconds"] = round(float(run_dur) - end, 3)
    info["detail"] = ("cut at %.2fs (sting %.2fs, last speech %.2fs%s), "
                      "trimming %.2fs" % (end, sting_start, float(last_end),
                                         ("; acoustic tail %.2fs" % acoustic_end)
                                         if acoustic_end is not None
                                         else "; caption fallback (no acoustic probe)",
                                         float(run_dur) - end))
    return info


def clip_longform_duration_explained(clip, ep=None, ddma_dir=None,
                                     dd_hub_root=None, probe=None):
    """Longform duration for chapters/timeline: the merged SEGMENT decides.

    Prefers the probed merged-segment file (post-strip length) when one
    exists; else the run-file probe; else the segments fallback. Read-only.
    """
    c_num = None
    try:
        c_num = int((clip or {}).get("num"))
    except Exception:
        pass
    if c_num is not None and ddma_dir is not None:
        try:
            seg = resolve_existing_clip_segment_path(
                str(ddma_dir), ep, c_num, dd_hub_root)
            if seg is not None:
                d = probe_run_duration(seg, probe=probe)
                if d is not None and d > 0:
                    return float(d), "merged-segment"
        except Exception:
            pass
    dur, src = clip_composite_duration_explained(
        clip, ep, dd_hub_root, probe=probe)
    return dur, src


def patch_expected_master_duration(m_dur, old_seg_dur, new_seg_dur):
    """Expected rebuilt-master duration for Patch (Issue 195).

    The rebuilt master swaps one segment: expected = old master - old
    segment + new segment. Returns None when any input is unknown (the
    caller then falls back to the legacy same-duration gate).
    """
    try:
        if m_dur is None or old_seg_dur is None or new_seg_dur is None:
            return None
        return float(m_dur) - float(old_seg_dur) + float(new_seg_dur)
    except Exception:
        return None


def _strip_fp_key(strip_info):
    """Small JSON-stable strip summary for fingerprints/sidecars."""
    try:
        s = strip_info or {}
        return {"on": bool(s.get("toggle_on")),
                "status": str(s.get("status") or ""),
                "end": s.get("longform_end"),
                "trim": s.get("trim_seconds", 0.0)}
    except Exception:
        return {"on": True, "status": "unproven", "end": None, "trim": 0.0}


class StaleRun(Exception):
    """The clip's run is stale: segments edited after the Mosaic run finished."""


class CaptionDataMissing(Exception):
    """The clip has no body-relative caption data — reported, never silent."""


class ManimPaneMissing(Exception):
    """The clip has no Manim artifact yet — not-ready, never a Mosaic-only
    segment and never an invented left pane."""


def check_run_freshness(clip, recorded_audio_sig):
    """Cutroom-edit rule (spec H2 s2): the run file still holds the OLD audio
    after a transcript-pane edit, and nothing in the app can tell except this
    comparison. A mismatch is a reported exception — never a silent reuse.
    """
    current = segments_hash(clip.get("segments"))
    if recorded_audio_sig != current:
        raise StaleRun(
            f"clip {clip.get('num')}: run audio signature stale "
            f"(recorded {recorded_audio_sig} != current {current}) — "
            "manual Mosaic retrigger required")
    return True


# --------------------------------------------------------------------------
# Captions: karaoke ASS from BODY-RELATIVE word timings (gen_v6.py /
# gen_full.py build_ass, ported verbatim in behavior). The compiled caption
# chunks carry a +1.5 s offset and must NOT be used. Clips with no words
# raise CaptionDataMissing — gen_full.title_band_ass (static band for
# caption-less clips 3/4) is prototype-only behavior and is NOT ported.
# --------------------------------------------------------------------------
YEL = r"{\c&H00FFFF&}"
WHT = r"{\c&HFFFFFF&}"


def ass_time(t):
    t = max(0.0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    return f"{h}:{m:02d}:{t:05.2f}"


def fix_proper_names(text):
    """Trial ASR fix (gen scripts): Conravelli -> Connes-Rovelli."""
    return text.replace("Conravelli", "Connes-Rovelli")


def build_caption_ass(clip_num, body_words, duration_s):
    """Build the karaoke ASS text for one clip from body-relative words.

    body_words: list of (start, end, word) from the clip's _caption_words.
    Returns (ass_text, event_count, first_start, last_end).
    Raises CaptionDataMissing when there are no words.
    """
    if not body_words:
        raise CaptionDataMissing(
            f"clip {clip_num}: no caption data — reported exception "
            "per spec H2 section 2 (never a silent static band)")
    words = [(float(s), float(e), fix_proper_names(str(t)))
             for (s, e, t) in body_words]
    lines, cur = [], []
    for i, (s, e, txt) in enumerate(words):
        cur.append((s, e, txt))
        curlen = sum(len(t) + 1 for _, _, t in cur)
        gap = (words[i + 1][0] - e) if i + 1 < len(words) else 99
        sent = txt.rstrip().endswith((".", "?", "!"))
        if gap > CAPTION_LINE_BREAK_GAP_S or curlen > CAPTION_MAX_LINE_CHARS \
                or (sent and len(cur) >= 4):
            lines.append(cur)
            cur = []
    if cur:
        lines.append(cur)
    blocks, cur_b = [], []
    for li, line in enumerate(lines):
        cur_b.append(line)
        last_txt = line[-1][2]
        gap = (lines[li + 1][0][0] - line[-1][1]) if li + 1 < len(lines) else 99
        if len(cur_b) == 2 or last_txt.rstrip().endswith(
                (".", "?", "!")) or gap > CAPTION_LINE_BREAK_GAP_S:
            blocks.append(cur_b)
            cur_b = []
    if cur_b:
        blocks.append(cur_b)
    evs = []
    for bi, block in enumerate(blocks):
        flat = [(wi, li, s, e, t)
                for li, line in enumerate(block)
                for wi, (s, e, t) in enumerate(line)]
        b_end = (blocks[bi + 1][0][0][0] if bi + 1 < len(blocks) else duration_s)
        nlines = len(block)
        ys = [CAPTION_Y_SINGLE] if nlines == 1 else [
            CAPTION_Y_FIRST, CAPTION_Y_SECOND][:nlines]
        for k, (wi, li, s, e, txt) in enumerate(flat):
            en = flat[k + 1][2] if k + 1 < len(flat) else b_end
            for li2, line in enumerate(block):
                parts = []
                for wj, (ss, ee, tt) in enumerate(line):
                    if li2 == li and wj == wi:
                        parts.append(YEL + tt + WHT)
                    else:
                        parts.append(tt)
                evs.append((s, en, ys[li2], " ".join(parts)))
    if evs and evs[0][0] > CAPTION_FILL_FROM_ZERO_S:
        first = " ".join(t for _, _, t in blocks[0][0])
        evs.insert(0, (0.0, evs[0][0], CAPTION_Y_SINGLE, WHT + first))
    evs.sort(key=lambda x: (x[0], x[2]))
    head = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920",
            "PlayResY: 1080", "ScaledBorderAndShadow: yes", "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, BackColour, "
            "Bold, Alignment, MarginV",
            "Style: Cap,Arial,28,&H00FFFFFF,&H80000000,0,8,160", "",
            "[Events]",
            "Format: Layer, Start, End, Style, Text"]
    body = [f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Cap,"
            f"{{\\pos(960,{y})}}{t}"
            for (s, e, y, t) in evs]
    return ("\n".join(head + body) + "\n", len(evs), evs[0][0], evs[-1][1])


def write_caption_ass(out_dir, clip_num, body_words, duration_s):
    """Write caps_{n}.ass beside the segment build (trial naming)."""
    text, nev, first, last = build_caption_ass(clip_num, body_words,
                                               duration_s)
    path = Path(out_dir) / f"caps_{clip_num}.ass"
    path.write_text(text, encoding="utf-8")
    return {"path": str(path), "events": nev,
            "first_start": first, "last_end": last}


# --------------------------------------------------------------------------
# Per-clip composite segment (build_v6.py / build_full.py, ported in
# behavior). Inputs: chrome base (looped), Manim art, run-ID Mosaic artifact,
# host-strip loop. Audio is the run artifact's, unchanged; duration is the
# Cutroom clip's duration (run artifact carries it).
#
# NOTE on the trial scripts' invocation: build_v6.py/build_full.py pass
# "-/filter_complex" with the filter text held in vf_{n}.txt — that flag
# spelling is not a working ffmpeg invocation (the filter belongs to
# -filter_complex_script). The filter GRAPH is the proven part and is ported
# exactly; this module emits the correct -filter_complex_script form and
# writes the same vf_{n}.txt sidecar the trial used for inspection.
# --------------------------------------------------------------------------
def probe_video_dimensions(video_path):
    """Probe (width, height) of a video file via ffprobe, or None on error."""
    try:
        if not video_path or not os.path.exists(str(video_path)):
            return None
        if shutil.which("ffprobe") is None:
            return None
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height",
             "-of", "csv=s=x:p=0", str(video_path)],
            capture_output=True, text=True, timeout=15)
        if p.returncode == 0 and "x" in p.stdout.strip():
            w_s, h_s = p.stdout.strip().splitlines()[0].split("x", 1)
            return int(w_s), int(h_s)
    except Exception:
        pass
    return None


VERTICAL_ART_CROP_TAG = f"{PANEL_SIZE}x{PANEL_SIZE}+170+590"
_GEOMETRY_PROBE_CACHE = {}


def is_vertical_manim_video(video_path):
    """True when video_path is a portrait 9:16 compiled Manim reel (e.g. 1080x1920)
    rather than a square 740x740 infographic."""
    dims = probe_video_dimensions(video_path)
    return bool(dims and dims[1] > dims[0])


def _is_stale_vertical_sidecar(sidecar, manim_p=None):
    """True when a segment sidecar was authored from a non-infographic vertical
    Manim reel (e.g. manims/{ep}-{c}.mp4) BEFORE the Issue 179 740x740 crop
    fix (lacks art_crop == VERTICAL_ART_CROP_TAG)."""
    if not isinstance(sidecar, dict) or not sidecar:
        return False
    sc_in = sidecar.get("inputs") or {}
    if not isinstance(sc_in, dict):
        return False
    sc_manim = str(sc_in.get("manim_name") or "")
    if not sc_manim or sc_manim.endswith("-infographic.mp4"):
        return False
    if sc_in.get("art_crop") == VERTICAL_ART_CROP_TAG:
        return False
    if manim_p is not None:
        return is_vertical_manim_video(manim_p)
    return True


def _verify_composite_segment_geometry(seg_path, seg_dur=None):
    """Read-only geometry verification for a 1920x1080 composite segment.

    Issue 277: the frame carries NO footer — the chrome is a solid canvas
    (Issue 281: MOSAIC_MATCH_BG #040404, was pure black) and no per-clip
    center text is drawn. Proves two invariants with zero writes:
      1. Exact 1920x1080 dimensions (rejects 1080x1920 reels, 740x740 squares,
         or corrupt/non-video files).
      2. Clean canvas lower frame: the former footer band (y=985..1009,
         x=260..920) AND the gutter between the 740x740 Manim box (y<=870)
         and that band (y=935..985, x=220..960) must both read canvas grey
         (mean <= 6.0 — covers both the old black chrome ~0 and the new
         #040404 chrome ~4, plus encoder noise). A stale segment rendered
         with the old footer chrome (rule line / labels / center text)
         pushes the mean far above 6, fails here and requires a re-merge —
         it is never adopted as fresh. An uncropped 1080x1920 vertical
         overlay at (220, 130) spills into the gutter, so displaced
         segments are deterministically rejected.

    Cached in-process by (path, size, mtime_ns).
    """
    try:
        if not seg_path or not os.path.exists(str(seg_path)):
            return False, "segment missing"
        st = os.stat(str(seg_path))
        cache_key = (str(seg_path), st.st_size, st.st_mtime_ns)
        cached = _GEOMETRY_PROBE_CACHE.get(cache_key)
        if cached is not None:
            return cached

        dims = probe_video_dimensions(seg_path)
        if dims != (FRAME_W, FRAME_H):
            res = (False, f"dimensions {dims} != {FRAME_W}x{FRAME_H}")
            _GEOMETRY_PROBE_CACHE[cache_key] = res
            return res

        if shutil.which("ffmpeg") is None:
            res = (False, "ffmpeg unavailable for geometry probe")
            _GEOMETRY_PROBE_CACHE[cache_key] = res
            return res

        if seg_dur is None:
            seg_dur = probe_run_duration(seg_path)
        t_sample = min(10.0, max(0.5, float(seg_dur) * 0.5)) if seg_dur and seg_dur > 0 else 1.0
        if seg_dur and seg_dur < 1.0:
            t_sample = max(0.0, float(seg_dur) * 0.5)

        p1 = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t_sample:.3f}", "-i", str(seg_path),
             "-vf", "crop=660:24:260:985,format=gray",
             "-frames:v", "1", "-f", "rawvideo", "-"],
            capture_output=True, timeout=15)
        raw1 = p1.stdout if p1.returncode == 0 else b""
        if len(raw1) < 660 * 24:
            res = (False, "unable to sample lower band")
            _GEOMETRY_PROBE_CACHE[cache_key] = res
            return res
        row_means = [sum(raw1[r * 660:(r + 1) * 660]) / 660.0 for r in range(24)]
        lower_band_mean = max(row_means) if row_means else 0.0

        p2 = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t_sample:.3f}", "-i", str(seg_path),
             "-vf", "crop=740:50:220:935,format=gray",
             "-frames:v", "1", "-f", "rawvideo", "-"],
            capture_output=True, timeout=15)
        raw2 = p2.stdout if p2.returncode == 0 else b""
        if len(raw2) < 740 * 50:
            res = (False, "unable to sample lower gutter")
            _GEOMETRY_PROBE_CACHE[cache_key] = res
            return res
        gutter_mean = sum(raw2) / float(len(raw2))

        if lower_band_mean > 6.0:
            res = (False, f"lower band off-canvas (mean={lower_band_mean:.1f} > 6.0 -- stale footer chrome, re-merge required)")
        elif gutter_mean > 6.0:
            res = (False, f"lower gutter off-canvas (mean={gutter_mean:.1f} > 6.0 -- displaced Manim)")
        else:
            res = (True, f"1920x1080, lower frame canvas ({lower_band_mean:.1f}), gutter clean ({gutter_mean:.1f})")
        _GEOMETRY_PROBE_CACHE[cache_key] = res
        return res
    except Exception as e:
        return False, f"geometry probe error: {e}"


def _hub_segment_adoptable_legacy(hub_seg_path, hub_sidecar, has_manim,
                                  has_run_file, stale_err, expected_dur,
                                  seg_dur=None):
    """Read-only provenance adoption for a legacy sidecar-less hub segment.

    Returns (adopted: bool, detail: str). Never writes to hub or local cache.
    Requires ALL of:
      - hub segment exists and has NO sidecar (sidecar-present segments are
        governed strictly by their content fingerprint),
      - both hub inputs (Manim + Mosaic run) are present and not stale,
      - duration matches expected Ground-Zero composite duration within 1.5s,
      - 1920x1080 dimensions + black lower frame (no footer) + clean lower gutter.
    """
    if not hub_seg_path or hub_sidecar or not os.path.exists(str(hub_seg_path)):
        return False, ""
    if not (has_manim and has_run_file and not stale_err):
        return False, "inputs incomplete or stale"
    if seg_dur is None:
        seg_dur = probe_run_duration(hub_seg_path)
    if not seg_dur or seg_dur <= 0:
        return False, "unreadable duration"
    if not expected_dur or expected_dur <= 0:
        return False, "expected duration unavailable"
    if abs(float(seg_dur) - float(expected_dur)) > 1.5:
        return False, f"duration mismatch ({seg_dur:.2f}s vs expected {expected_dur:.2f}s)"
    ok_geom, geom_detail = _verify_composite_segment_geometry(hub_seg_path, seg_dur=seg_dur)
    if not ok_geom:
        return False, f"geometry check failed ({geom_detail})"
    return True, f"adopted legacy hub segment ({geom_detail}, dur={seg_dur:.2f}s; read-only)"


def segment_filter(clip_num, total_clips, mask_legacy_stage_text_px=0,
                   art_is_vertical=False, strip_end_s=None):
    """Filter graph for clip n (Spec H2 XXIX / Issue 163: no karaoke ASS
    captions in the longform; the two 740x740 boxes sit at y=130, 10px
    below the 1920x120 host strip).

    Issue 277: no footer anywhere — the chrome is a pure-black frame
    (no rule line, no labels) and no per-clip center text is drawn.
    total_clips is still required from the episode plan via the caller
    (never hardcoded) for caller compatibility; it no longer affects
    the filter output.

    When art_is_vertical=True (Issue 179: Manim input is a 1080x1920
    compiled 9:16 short from dd_hub/manims/ rather than the 740x740
    -infographic.mp4), crops the exact 740x740 square pane at (170, 590)
    where ddma.py pads it, stripping the vertical short's own host strip
    and captions so the left pane is never displaced.
    """
    total = int(total_clips)
    if total <= 0:
        raise ValueError("segment_filter: total_clips must be positive "
                         "(derived from the episode plan, never hardcoded)")
    try:
        strip_end = float(strip_end_s) if strip_end_s is not None else None
    except Exception:
        strip_end = None
    strip_suffix = ""
    strip_audio = ""
    if (strip_end is not None and strip_end > STING_STRIP_VIDEO_FADE_S
            and STING_STRIP_VIDEO_FADE_S > 0):
        # Issue 195 transition: baked video-only fade-out at the stripped
        # segment end (the next segment hard-starts; Assemble/Patch stay
        # stream-copy). Audio gets only a 100ms anti-click fade; the fade
        # softens the hard cut, never covers content.
        strip_suffix = ",fade=t=out:st=%.3f:d=%.3f" % (
            strip_end - STING_STRIP_VIDEO_FADE_S, STING_STRIP_VIDEO_FADE_S)
        strip_audio = (";[2:a]afade=t=out:st=%.3f:d=%.3f[aout]" % (
            max(0.0, strip_end - STING_STRIP_AUDIO_FADE_S),
            STING_STRIP_AUDIO_FADE_S))
    # Issue 277: the per-clip center footer ("N/total") is gone — no
    # drawtext anywhere in the longform filter graph. clip_num is
    # retained in the signature for caller compatibility only.
    mask_h = int(mask_legacy_stage_text_px or 0)
    art_src = f"[1:v]crop={PANEL_SIZE}:{PANEL_SIZE}:170:590,setsar=1" if art_is_vertical else "[1:v]setsar=1"
    art_chain = (
        f"{art_src},drawbox=x=0:y=0:w={PANEL_SIZE}:h={mask_h}:color=black:t=fill[art];"
        if mask_h > 0 else
        f"{art_src}[art];"
    )
    return (art_chain +
            f"[2:v]scale={PANEL_SIZE}:{PANEL_SIZE},setsar=1[mos];"
            "[0:v][3:v]overlay=0:0[base];"
            f"[base][art]overlay={ART_POS[0]}:{ART_POS[1]}[tl];"
            f"[tl][mos]overlay={MOS_POS[0]}:{MOS_POS[1]}"
            + strip_suffix +
            ",format=yuv420p[v]"
            + strip_audio)


def resolve_segment_inputs(ep, clip_num, run_id, manim_artifact_path,
                           dd_hub_root, chrome_path, strip_path):
    """Resolve a clip's segment inputs with H2 guards (no execution).

    Raises ValueError when run_id is missing (never substitute the compiled
    clip or a generically-named body file); raises ManimPaneMissing when the
    Manim artifact is absent (never invent a left pane, never Mosaic-only).
    Missing run files are a reported exception for the by-run-ID heal path
    (spec_h.health_check_run_artifacts) — never a substitution.
    """
    import spec_h_composite_longform as spec_h
    if not run_id:
        raise ValueError(
            f"clip {clip_num}: no mosaic run_id — refusing to substitute "
            "compiled clip or generic body file (spec H2 s2)")
    run_path = spec_h.canonical_run_artifact_path(dd_hub_root, ep, clip_num,
                                                  run_id)
    if not Path(manim_artifact_path).exists():
        raise ManimPaneMissing(
            f"clip {clip_num}: no Manim artifact at {manim_artifact_path} — "
            "clip not-ready (spec H2 s2)")
    if not Path(run_path).exists():
        raise FileNotFoundError(
            f"clip {clip_num}: run artifact missing: {run_path} — "
            "re-download by run ID and report (spec H s5, never substitute)")
    return {"chrome": str(chrome_path), "art": str(manim_artifact_path),
            "run": str(run_path), "strip": str(strip_path),
            "artifact": run_path.name}


def build_segment_cmd(ep, clip_num, inputs, duration_s, out_path,
                      filter_sidecar_path=None, total_clips=None,
                      mask_legacy_stage_text_px=0, art_is_vertical=False,
                      strip_end_s=None):
    """Describe the per-clip ffmpeg build (no execution — manual trigger only).

    Writes the vf_{n}.txt sidecar holding the filter graph (trial naming) and
    returns the argv list. Audio: run artifact's, unchanged (-map 2:a?) —
    or [aout] with only a 100ms anti-click fade when strip_end_s is set
    (Issue 195). total_clips is the episode's clip count from the plan
    (threaded through from the caller, never hardcoded; retained for caller
    compatibility — Issue 277 draws no per-clip footer text).
    duration_s is the SEGMENT length (post-strip target
    when stripping); -t cuts both panes at the same frame.
    """
    if total_clips is None:
        raise ValueError("build_segment_cmd: total_clips is required "
                         "(episode clip count from the plan, never hardcoded)")
    sidecar = (Path(filter_sidecar_path) if filter_sidecar_path
               else Path(out_path).parent / f"vf_{clip_num}.txt")
    sidecar.write_text(
        segment_filter(clip_num, total_clips,
                       mask_legacy_stage_text_px=mask_legacy_stage_text_px,
                       art_is_vertical=art_is_vertical,
                       strip_end_s=strip_end_s),
        encoding="utf-8")
    codec, preset, crf = SEGMENT_CODEC
    try:
        _strip_on = (strip_end_s is not None
                     and float(strip_end_s) > STING_STRIP_VIDEO_FADE_S)
    except Exception:
        _strip_on = False
    audio_map = "[aout]" if _strip_on else "2:a?"
    return ["ffmpeg", "-y",
            "-loop", "1", "-framerate", str(CHROME_FRAMERATE),
            "-i", inputs["chrome"],
            "-i", inputs["art"],
            "-i", inputs["run"],
            "-stream_loop", "-1", "-i", inputs["strip"],
            "-filter_complex_script", str(sidecar),
            "-map", "[v]", "-map", audio_map,
            "-t", str(duration_s),
            "-c:v", codec, "-preset", preset, "-crf", str(crf),
            "-c:a", "aac", str(out_path)]


def write_concat_list(seg_paths, out_path):
    """Write the ffmpeg concat-demuxer list (mkconcat6/mkconcat_full naming:
    file '<segment path>' per line, in clip order)."""
    lines = [f"file '{p}'" for p in seg_paths]
    Path(out_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"path": str(out_path), "segments": len(lines),
            "joint_note": CONCAT_JOINT_NOTE}


# --------------------------------------------------------------------------
# 3. Design artifacts — initial render of the Manim side (planner only).
# One deliberate start; fans out one design call per clip, each from that
# clip's Cutroom transcript (audio as cut, never the whole transcript in
# one pass, never per beat — per-beat fires the spec H kill rule). Renders
# run as queued background jobs with per-clip progress; only exceptions
# are reported. This function plans the work; it starts nothing by itself.
# --------------------------------------------------------------------------
def plan_design_artifacts(clips):
    """Plan one Manim design call per clip (returns job descriptors)."""
    import spec_h_composite_longform as spec_h
    tracker = spec_h.KillRuleTracker()
    tracker.set_clip_count(len(clips))
    jobs = []
    for c in clips:
        tracker.note_design(c["clip"])  # per_beat=True would fire the rule
        jobs.append({"clip": c["clip"],
                     "source": "cutroom transcript (audio as cut)",
                     "whole_transcript_one_pass": False,
                     "per_beat": False,
                     "shape": "one sustained artifact, title first, stages "
                              "at sentence boundaries, at most one "
                              "diagram/formula (page-sourced, reuse "
                              "reported)",
                     "queue": "background, progress per clip, "
                              "exceptions-only reporting"})
    return {"jobs": jobs, "kill_status": tracker.status()}


# --------------------------------------------------------------------------
# 4. Retrigger — pause the preview, fix one side, re-stitch (planner only).
# Retrigger Manim re-renders only the left pane; retrigger Mosaic only the
# right pane (via the manual UI trigger — this module never starts a run).
# Either path re-stitches only that clip's segment; duration and the
# hard-coded frame never change (spec_h duration lock enforced).
# --------------------------------------------------------------------------
def plan_retrigger(ep, clip_num, side, duration_before, duration_after):
    """Plan a single-side restitch (returns the restitch descriptor)."""
    import spec_h_composite_longform as spec_h
    if side not in spec_h.RETRIGGER_SIDES:
        raise ValueError(f"unknown retrigger side {side!r} "
                         f"(want one of {spec_h.RETRIGGER_SIDES})")
    spec_h.retrigger_preserves_duration(duration_before, duration_after)
    other = "mosaic" if side == "manim" else "manim"
    return {"ep": ep, "clip": clip_num, "side": side,
            "untouched_side": other,
            "scope": "re-stitch only this clip's composite segment, "
                     "then re-gate the master before any push",
            "duration_locked": True, "frame_locked": True}


# --------------------------------------------------------------------------
# 5. Canonical per-clip composite segment path, per-clip merge, and
#    Assemble Master (Spec H2 XXVII, Issue 160).
# --------------------------------------------------------------------------
def canonical_clip_segment_path(ddma_dir, ep, clip_num, dd_hub_root=None):
    """Single canonical per-clip 1920x1080 composite segment path:
    <ddma_dir>/clips/{ep}-{clip_num}-segment.mp4.

    Used by the per-clip merge on Manim arrival, the Manim retrigger re-stitch,
    the Patch splice path, the player fallback (find_clip_media), and Assemble
    Master. If the local segment is absent and a hub copy exists at
    <dd_hub_root>/episodes/<ep>/{ep}-{clip_num}-segment.mp4, callers that read
    can fall back via resolve_existing_clip_segment_path.
    """
    return Path(ddma_dir) / "clips" / f"{ep}-{int(clip_num)}-segment.mp4"


def resolve_existing_clip_segment_path(ddma_dir, ep, clip_num, dd_hub_root=None):
    """Return the existing canonical per-clip composite segment Path (local first,
    then hub episodes/<ep>/), or None when the clip has not been merged yet."""
    c = int(clip_num)
    cands = [canonical_clip_segment_path(ddma_dir, ep, c)]
    if dd_hub_root is not None:
        cands.append(Path(dd_hub_root) / "episodes" / str(ep) / f"{ep}-{c}-segment.mp4")
    for p in cands:
        try:
            if p.exists() and p.stat().st_size > 0:
                return p
        except Exception:
            pass
    return None


def resolve_episode_frame_assets(ddma_dir, ep):
    """Resolve (chrome_path, strip_path) for episode <ep> from <ddma_dir>/assets/.

    Prefers chrome_<ep>.png / strip_<ep>.mp4; falls back to the shared frame
    template chrome_250.png / chrome_249.png and strip_250.mp4 / strip_249.mp4
    (the 1920x1080 frame chrome and 1920x120 host strip are episode-agnostic).
    """
    assets_dir = Path(ddma_dir) / "assets"
    chrome = assets_dir / f"chrome_{ep}.png"
    if not chrome.exists():
        for fb in ("chrome_250.png", "chrome_249.png"):
            cand = assets_dir / fb
            if cand.exists():
                chrome = cand
                break
    strip = assets_dir / f"strip_{ep}.mp4"
    if not strip.exists():
        for fb in ("strip_250.mp4", "strip_249.mp4"):
            cand = assets_dir / fb
            if cand.exists():
                strip = cand
                break
    return chrome, strip


def resolve_clip_caption_words(clip, ep=None, ddma_dir=None, dd_hub_root=None):
    """Resolve canonical body-relative caption word dicts for a clip (Issue 241).

    Order:
      1. clip['_caption_words'] when non-empty -> (words, 'plan').
      2. Deterministic read-only mapping from hub/local transcription.json +
         clip['segments'] (+ clip['excisions']) via ddma.extract_clip_words(...,
         no_transcribe=True). Never runs Whisper and never recuts duration.
      3. Empty -> ([], 'missing').
    """
    existing = (clip or {}).get("_caption_words") or []
    if existing:
        return list(existing), "plan"
    if not isinstance(clip, dict) or not (clip.get("segments") or []):
        return [], "missing"
    ep_s = str(ep).strip() if ep is not None else ""
    trans_candidates = []
    if dd_hub_root and ep_s:
        trans_candidates.append(Path(dd_hub_root) / "episodes" / ep_s / "transcription.json")
    if ddma_dir and ep_s:
        trans_candidates.append(Path(ddma_dir) / "projects" / f"episode_{ep_s}" / "transcription.json")
        trans_candidates.append(Path(ddma_dir) / "docs" / "episodes" / ep_s / "transcription.json")
    trans_path = next((p for p in trans_candidates if p.exists() and p.stat().st_size > 0), None)
    if trans_path is None:
        return [], "missing"
    try:
        import sys as _sys
        _ddma_pkg = str(Path(__file__).resolve().parent)
        if _ddma_pkg not in _sys.path:
            _sys.path.insert(0, _ddma_pkg)
        import ddma as _ddma_mod
        clip_copy = dict(clip)
        clip_copy.pop("_caption_words", None)
        clip_copy.pop("_caption_words_sig", None)
        derived = _ddma_mod.extract_clip_words(
            clip_copy,
            plan_file=str(trans_path.parent / "plan.json"),
            audio_path=None,
            force_whisper=False,
            no_transcribe=True,
        )
        if derived:
            return list(derived), f"transcription.json:{trans_path}"
    except Exception:
        pass
    return [], "missing"


def persist_recovered_caption_words(ep, clip_num, words, segments, excisions=None,
                                    dd_hub_root=None):
    """Atomically backfill ONLY _caption_words and _caption_words_sig on hub plan.json.

    Called only from explicit Beats write/design actions (never on read-only view).
    Preserves segments, mosaic_run_id, excisions, and clip duration untouched.
    """
    if not words or not dd_hub_root or not _hub_writes_allowed():
        return False
    import hashlib as _hl
    plan_path = Path(dd_hub_root) / "episodes" / str(ep) / "plan.json"
    if not plan_path.exists():
        return False
    try:
        raw = json.loads(plan_path.read_text(encoding="utf-8"))
        clips = raw if isinstance(raw, list) else raw.get("clips", [])
        audio_sig = _hl.md5(json.dumps({
            "segments": segments or [],
            "excisions": excisions or [],
        }, sort_keys=True).encode("utf-8")).hexdigest()
        updated = False
        for c in clips:
            try:
                if int(c.get("num", -1)) == int(clip_num):
                    c["_caption_words"] = list(words)
                    c["_caption_words_sig"] = audio_sig
                    updated = True
                    break
            except Exception:
                continue
        if not updated:
            return False
        tmp_path = plan_path.parent / f".plan.json.cap.{os.getpid()}.tmp"
        tmp_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(plan_path)
        return True
    except Exception:
        return False


def resolve_clip_timed_words(clip, ep=None, ddma_dir=None, dd_hub_root=None):
    """Resolve [(word, start_sec)] for TOC keyword extraction (Issue 242).

    Order:
      1. clip['caption_chunks'] via toc_keywords.timed_words_from_chunks -> (timed, 'caption_chunks')
      2. resolve_clip_caption_words (plan['_caption_words'] -> hub/local transcription.json
         segment mapping, no Whisper, no recut) -> (timed, src)
      3. Empty -> ([], 'missing')
    """
    import sys as _sys
    _ddma_pkg = str(Path(__file__).resolve().parent)
    if _ddma_pkg not in _sys.path:
        _sys.path.insert(0, _ddma_pkg)
    import toc_keywords as _kw

    chunks = (clip or {}).get("caption_chunks") or []
    timed = _kw.timed_words_from_chunks(chunks)
    if timed:
        return timed, "caption_chunks"
    raw_words, src = resolve_clip_caption_words(
        clip, ep=ep, ddma_dir=ddma_dir, dd_hub_root=dd_hub_root)
    if raw_words:
        timed = _kw.timed_words_from_caption_words(raw_words)
        if timed:
            return timed, src
    return [], "missing"


def resolve_clip_text(clip, ep=None, ddma_dir=None, dd_hub_root=None):
    """Resolve plain transcript text for a clip without requiring caption_chunks (Issue 242)."""
    if not isinstance(clip, dict):
        return ""
    chunks = clip.get("caption_chunks") or []
    txt = " ".join(str(ch.get("text") or "") for ch in chunks).strip()
    if txt:
        return txt
    seg_txt = " ".join(
        str(s.get("text") or "").strip()
        for s in (clip.get("segments") or [])
        if str(s.get("text") or "").strip()
    ).strip()
    if seg_txt:
        return seg_txt
    direct = str(clip.get("text") or "").strip()
    if direct:
        return direct
    raw_words, _ = resolve_clip_caption_words(
        clip, ep=ep, ddma_dir=ddma_dir, dd_hub_root=dd_hub_root)
    if raw_words:
        return " ".join(str(w.get("word") or "").strip() for w in raw_words if isinstance(w, dict)).strip()
    return ""


def extract_clip_body_words(clip, ep=None, ddma_dir=None, dd_hub_root=None):
    """Extract body-relative (start, end, word) tuples from a plan clip dict.

    Reads clip['_caption_words'] first (canonical body-relative words), and when
    ep is supplied falls back deterministically to hub/local transcription.json
    segment mapping (Issue 241). Never reads compiled chunks with the +1.5s
    intro offset.
    """
    raw_words, _src = resolve_clip_caption_words(
        clip, ep=ep, ddma_dir=ddma_dir, dd_hub_root=dd_hub_root)
    words = []
    for w in raw_words:
        if isinstance(w, dict):
            words.append((float(w.get("start", 0.0)),
                          float(w.get("end", 0.0)),
                          str(w.get("word", ""))))
        elif isinstance(w, (list, tuple)) and len(w) >= 3:
            words.append((float(w[0]), float(w[1]), str(w[2])))
    return words


def resolve_manim_infographic_for_merge(ddma_dir, ep, clip_num, dd_hub_root=None):
    """Locate the 740x740 Manim infographic MP4 ({ep}-{clip}-infographic.mp4) for merging.

    Note: the 1920x1080 composite left pane takes the 740x740 square Manim render
    ({ep}-{clip}-infographic.mp4), NOT the 1080x1920 vertical short ({ep}-{clip}-manim.mp4).
    Falls back to {ep}-{clip}-manim.mp4 only if -infographic.mp4 is absent,
    then to the hub manims/ slot (manims/{ep}-{clip}.mp4 holds the same
    -manim.mp4 bytes the compile syncs there). Read-only: never triggers
    a render, never substitutes another file.
    """
    c = int(clip_num)
    cands = [Path(ddma_dir) / "clips" / f"{ep}-{c}-infographic.mp4"]
    if dd_hub_root is not None:
        cands.append(Path(dd_hub_root) / "episodes" / str(ep) / f"{ep}-{c}-infographic.mp4")
    cands.append(Path(ddma_dir) / "clips" / f"{ep}-{c}-manim.mp4")
    if dd_hub_root is not None:
        cands.append(Path(dd_hub_root) / "episodes" / str(ep) / f"{ep}-{c}-manim.mp4")
        cands.append(Path(dd_hub_root) / "manims" / f"{ep}-{c}.mp4")
    for p in cands:
        try:
            if p.exists() and p.stat().st_size > 0:
                return p
        except Exception:
            pass
    return None


def _segment_inputs_fingerprint(ep, clip, ddma_dir, dd_hub_root, manim_p, run_p):
    """Content fingerprint of merge inputs (hub-first Phase 0: no mtimes).

    File NAMES + SIZES + design content + plan-duration math -- never absolute
    paths or mtimes, so rclone copies and cross-machine paths compare equal
    when the content is equal. All cheap stats except the storyboard bytes
    hash (KBs) and the plan-scenes fallback hash.
    """
    import hashlib as _hl
    c_num = int((clip or {}).get("num", 0))
    fp = {"ep": str(ep), "clip": c_num}
    try:
        fp["run_name"] = os.path.basename(str(run_p)) if run_p else ""
        fp["run_size"] = os.path.getsize(str(run_p)) if run_p and os.path.exists(str(run_p)) else 0
    except Exception:
        fp["run_name"], fp["run_size"] = "", 0
    try:
        fp["manim_name"] = os.path.basename(str(manim_p)) if manim_p else ""
        fp["manim_size"] = os.path.getsize(str(manim_p)) if manim_p and os.path.exists(str(manim_p)) else 0
    except Exception:
        fp["manim_name"], fp["manim_size"] = "", 0
    design_sha = ""
    try:
        sb_path = Path(ddma_dir) / "projects" / f"episode_{ep}" / "storyboards" / f"clip_{c_num}_storyboard.json"
        if sb_path.exists():
            design_sha = _hl.sha256(sb_path.read_bytes()).hexdigest()
            try:
                fp["title_sig"] = list(design_title_signature(
                    json.loads(sb_path.read_bytes()).get("design") or {}))
            except Exception:
                fp["title_sig"] = ["unknown"]
        else:
            scenes = (clip or {}).get("infographic_scenes") or []
            design_sha = "scenes:" + _hl.sha256(json.dumps(scenes, sort_keys=True).encode("utf-8")).hexdigest()
            try:
                fp["title_sig"] = list(design_title_signature(
                    {"stages": scenes,
                     "kind": (scenes[0].get("kind") if scenes else "")}))
            except Exception:
                fp["title_sig"] = ["unknown"]
    except Exception:
        design_sha = ""
    fp["design_sha"] = design_sha
    try:
        # Issue 277: TOC clips re-merge against the new rows-only +
        # highlighter templates. The key is TOC-scoped (other kinds get no
        # key, so their sidecars still match) — a sidecar-version bump would
        # force a full re-merge of every clip.
        _is_toc = False
        try:
            _sbp = Path(ddma_dir) / "projects" / f"episode_{ep}" / "storyboards" / f"clip_{c_num}_storyboard.json"
            if _sbp.exists():
                _d = json.loads(_sbp.read_bytes()).get("design") or {}
                _is_toc = str(_d.get("kind") or "").lower() == "toc"
            else:
                _scs = (clip or {}).get("infographic_scenes") or []
                _is_toc = any(str(s.get("kind") or "").lower() == "toc" for s in _scs)
        except Exception:
            _is_toc = False
        if _is_toc:
            try:
                import manim_fresh_design as _fresh277
                fp["toc_template"] = int(_fresh277.TOC_TEMPLATE_VERSION)
            except Exception:
                # No version available: leave the key off rather than stamp
                # a hardcoded stale one.
                pass
    except Exception:
        pass
    try:
        fp["expected_duration"] = round(float(clip_ground_zero_duration(clip or {})), 2)
    except Exception:
        fp["expected_duration"] = 0.0
    try:
        # Issue 195: the strip choice + computed end invalidate old
        # full-length segments (toggle flip or newly proven sting).
        _rp = str(run_p) if run_p else None
        fp["strip"] = _strip_fp_key(
            detect_trailing_sting_trim(clip or {}, run_path=_rp))
    except Exception:
        fp["strip"] = {"on": True, "status": "unproven",
                       "end": None, "trim": 0.0}
    try:
        if manim_p and is_vertical_manim_video(manim_p):
            fp["art_crop"] = VERTICAL_ART_CROP_TAG
    except Exception:
        pass
    return fp


def _segment_sidecar_path(ddma_dir, ep, c_num):
    return Path(ddma_dir) / "clips" / f"{ep}-{int(c_num)}-segment.json"


def _hub_writes_allowed():
    """Hub-first Phase 3: False when a live foreign lease read-onlys us."""
    try:
        import hub_lease
        return hub_lease.writes_allowed()
    except Exception:
        return True


def _hub_segment_sidecar_path(dd_hub_root, ep, c_num):
    """Hub shadow of a clip's segment sidecar (hub-first Phase 1)."""
    try:
        if dd_hub_root:
            return (Path(dd_hub_root) / "episodes" / str(ep)
                    / f"{ep}-{int(c_num)}-segment.json")
    except Exception:
        pass
    return None


def _read_segment_sidecar(ddma_dir, ep, c_num, dd_hub_root=None):
    """Local sidecar, else the hub shadow. Read-only (view-safe)."""
    for cand in (_segment_sidecar_path(ddma_dir, ep, c_num),
                 _hub_segment_sidecar_path(dd_hub_root, ep, c_num)):
        if cand is None:
            continue
        try:
            with open(str(cand), "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data:
                return data
        except Exception:
            pass
    return {}


def _write_segment_sidecar(ddma_dir, ep, c_num, segment_path, duration, inputs_fp,
                           dd_hub_root=None):
    """Stamp the content fingerprint beside a verified segment.

    Hub-first Phase 1: also shadows the segment bytes + sidecar to
    hub episodes/<ep>/ (upload on merge). Best-effort: hub failures
    never fail the local merge.
    """
    import hashlib as _hl
    seg_size, seg_sha = 0, ""
    try:
        seg_size = os.path.getsize(str(segment_path))
        h = _hl.sha256()
        with open(str(segment_path), "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        seg_sha = h.hexdigest()
    except Exception:
        pass
    sidecar = {"version": SEGMENT_SIDECAR_VERSION, "segment_size": seg_size, "segment_sha256": seg_sha,
               "segment_duration": duration, "inputs": inputs_fp}
    try:
        with open(_segment_sidecar_path(ddma_dir, ep, c_num), "w", encoding="utf-8") as f:
            json.dump(sidecar, f, indent=2)
    except Exception:
        return False
    try:
        if dd_hub_root and _hub_writes_allowed():
            hub_dir = Path(dd_hub_root) / "episodes" / str(ep)
            hub_dir.mkdir(parents=True, exist_ok=True)
            tmp_sc = hub_dir / f".{ep}-{int(c_num)}-segment.json.tmp"
            tmp_sc.write_text(json.dumps(sidecar, indent=2), encoding="utf-8")
            tmp_sc.replace(hub_dir / f"{ep}-{int(c_num)}-segment.json")
            hub_seg = hub_dir / f"{ep}-{int(c_num)}-segment.mp4"
            if str(segment_path) != str(hub_seg):
                tmp_seg = hub_dir / f".{ep}-{int(c_num)}-segment.mp4.tmp"
                shutil.copy2(str(segment_path), str(tmp_seg))
                tmp_seg.replace(hub_seg)
    except Exception:
        pass
    return True


def _read_sidecar_file(cand):
    """Read one JSON sidecar file if present, else {}."""
    if cand is None:
        return {}
    try:
        with open(str(cand), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data:
            return data
    except Exception:
        pass
    return {}


def _hub_segment_fresh_for_cold_clone(hub_seg_path, hub_sidecar, inputs_fp, manim_p):
    """True when the hub segment + hub sidecar was authored from a canonical
    740x740 `-infographic.mp4` on another machine while this cold clone only
    has the fallback `manims/{ep}-{c}.mp4` (or `-manim.mp4`), and the segment
    size + Mosaic run + expected duration all match (Issue 179)."""
    try:
        if not hub_seg_path or not hub_sidecar or not isinstance(hub_sidecar, dict):
            return False
        if int((hub_sidecar or {}).get("version", 1)) < SEGMENT_SIDECAR_VERSION:
            # Pre-strip sidecar (v1): the hub segment may still carry the
            # trailing sting — never adopt it as merged (Issue 195).
            return False
        if os.path.getsize(str(hub_seg_path)) != int(hub_sidecar.get("segment_size", -1)):
            return False
        sc_in = hub_sidecar.get("inputs") or {}
        if not isinstance(sc_in, dict) or not inputs_fp:
            return False
        sc_manim = str(sc_in.get("manim_name") or "")
        cur_manim = os.path.basename(str(manim_p)) if manim_p else ""
        if not sc_manim.endswith("-infographic.mp4"):
            return False
        if cur_manim.endswith("-infographic.mp4"):
            return False
        for k in ("ep", "clip", "run_name", "run_size", "expected_duration",
                 "strip"):
            if sc_in.get(k) != inputs_fp.get(k):
                return False
        return True
    except Exception:
        return False


def _hub_segment_verified_from_sidecar(hub_seg_path, hub_sidecar, dd_hub_root,
                                       ep, c_num, manim_p, clip):
    """Issue 179 (P11): Read-only hub-truth verification when a hub segment +
    sidecar exist but local storyboard / local Mosaic run record is missing.

    Returns (verified: bool, detail: str). Never writes to hub or local cache.
    Strictly rejects stale pre-crop vertical segments (P10) and segments whose
    recorded run_id conflicts with a newer mosaic_run_id in the clip plan.
    """
    try:
        if not hub_seg_path or not hub_sidecar or not isinstance(hub_sidecar, dict):
            return False, ""
        if not os.path.exists(str(hub_seg_path)):
            return False, ""
        if os.path.getsize(str(hub_seg_path)) != int(hub_sidecar.get("segment_size", -1)):
            return False, "hub segment size mismatch"
        sc_in = hub_sidecar.get("inputs") or {}
        if not isinstance(sc_in, dict):
            return False, "sidecar inputs missing"
        if str(sc_in.get("ep", "")) != str(ep) or int(sc_in.get("clip", -1)) != int(c_num):
            return False, "sidecar ep/clip mismatch"
        if _is_stale_vertical_sidecar(hub_sidecar, manim_p):
            return False, "stale pre-crop vertical segment"

        if int((hub_sidecar or {}).get("version", 1)) < SEGMENT_SIDECAR_VERSION:
            return False, ("sidecar predates sting-strip (v1) — "
                            "re-merge to strip the trailing sting")
        # Issue 195: the strip choice is user state, not machine state — a
        # hub segment built with a different strip setting must not verify.
        try:
            _truth_run = resolve_clip_run_path(ep, clip, dd_hub_root)
            _cur_strip = _strip_fp_key(detect_trailing_sting_trim(
                clip, run_path=str(_truth_run) if _truth_run else None))
        except Exception:
            _cur_strip = None
        if _cur_strip is None or sc_in.get("strip") != _cur_strip:
            return False, ("strip setting changed since sidecar "
                            "(toggle or sting proof) — re-merge")

        # If the plan explicitly names a mosaic_run_id, require the sidecar to
        # match that run_id so a newly triggered Mosaic run is never masked.
        plan_run_id = str((clip or {}).get("mosaic_run_id") or (clip or {}).get("run_id") or "").strip()
        sc_run_name = str(sc_in.get("run_name") or "").strip()
        if plan_run_id and (not sc_run_name or plan_run_id not in sc_run_name):
            return False, "sidecar run_name does not match plan mosaic_run_id"

        # If the sidecar's Mosaic run file is present on hub, verify its size matches.
        sc_run_size = int(sc_in.get("run_size") or 0)
        if sc_run_name and dd_hub_root is not None:
            hub_run_p = Path(dd_hub_root) / "episodes" / str(ep) / sc_run_name
            if hub_run_p.exists() and sc_run_size > 0:
                if hub_run_p.stat().st_size != sc_run_size:
                    return False, "hub run file size changed since sidecar"

        # Verify 1920x1080 composite geometry (black lower frame, clean gutter).
        ok_geom, geom_detail = _verify_composite_segment_geometry(
            hub_seg_path, seg_dur=hub_sidecar.get("segment_duration")
        )
        if not ok_geom:
            return False, f"geometry check failed ({geom_detail})"
        return True, f"hub segment verified (sidecar + {geom_detail}; read-only)"
    except Exception as e:
        return False, f"hub sidecar verification error: {e}"


def _segment_fresh_by_content(local_seg_path, sidecar, inputs_fp):
    """True only when the sidecar exists, matches current inputs, and the
    segment file size matches the stamped size. No mtimes involved."""
    try:
        if not sidecar or not isinstance(sidecar, dict):
            return False
        if sidecar.get("inputs") != inputs_fp:
            return False
        if not local_seg_path:
            return False
        if os.path.getsize(str(local_seg_path)) != int(sidecar.get("segment_size", -1)):
            return False
        return True
    except Exception:
        return False


def inspect_clip_merge_readiness(ep, clip, ddma_dir, dd_hub_root):
    """Inspect whether a clip has both sides ready, is waiting for a Mosaic run,
    has no Manim yet, or is already merged.

    Returns a dict:
      {
        "clip_num": int,
        "has_manim": bool,
        "manim_path": str or None,
        "manim_mtime": float or None,
        "has_run_id": bool,
        "run_id": str,
        "has_run_file": bool,
        "run_path": str or None,
        "run_mtime": float or None,
        "has_segment": bool,
        "segment_path": str or None,
        "segment_mtime": float or None,
        "segment_duration": float or None,
        "segment_fresh": bool,
        "merge_state": "merged" | "waiting_for_mosaic" | "needs_merge" | "no_manim" | "run_file_missing" | "stale_run",
        "reason": str,
      }
    """
    import spec_h_composite_longform as spec_h
    c_num = int((clip or {}).get("num", 0))
    manim_p = resolve_manim_infographic_for_merge(ddma_dir, ep, c_num, dd_hub_root)
    has_manim = manim_p is not None
    manim_mtime = manim_p.stat().st_mtime if has_manim else None

    run_id = str((clip or {}).get("mosaic_run_id") or (clip or {}).get("run_id") or "").strip()
    has_run_id = bool(run_id)
    run_p = None
    if has_run_id and dd_hub_root is not None:
        cand_hub = spec_h.canonical_run_artifact_path(dd_hub_root, ep, c_num, run_id)
        if cand_hub.exists() and cand_hub.stat().st_size > 0:
            run_p = cand_hub
    if run_p is None and has_run_id:
        cand_loc = Path(ddma_dir) / "clips" / f"{ep}-{c_num}-mosaic-{run_id}.mp4"
        if cand_loc.exists() and cand_loc.stat().st_size > 0:
            run_p = cand_loc
    has_run_file = run_p is not None
    run_mtime = run_p.stat().st_mtime if has_run_file else None

    # Check run freshness if recorded audio sig exists on the clip
    rec_sig = (clip or {}).get("mosaic_run_audio_sig") or (clip or {}).get("run_audio_sig")
    stale_err = ""
    if rec_sig and (clip or {}).get("segments"):
        try:
            check_run_freshness(clip, rec_sig)
        except StaleRun as sr:
            stale_err = str(sr)

    local_seg = canonical_clip_segment_path(ddma_dir, ep, c_num)
    try:
        local_seg_exists = local_seg.exists() and local_seg.stat().st_size > 0
    except Exception:
        local_seg_exists = False
    hub_seg = (Path(dd_hub_root) / "episodes" / str(ep) / f"{ep}-{c_num}-segment.mp4"
               if dd_hub_root is not None else None)
    try:
        hub_seg_exists = bool(hub_seg and hub_seg.exists() and hub_seg.stat().st_size > 0)
    except Exception:
        hub_seg_exists = False

    try:
        inputs_fp = _segment_inputs_fingerprint(ep, clip, ddma_dir, dd_hub_root, manim_p, run_p)
    except Exception:
        inputs_fp = {}

    local_sidecar = (_read_sidecar_file(_segment_sidecar_path(ddma_dir, ep, c_num))
                     if local_seg_exists else {})
    hub_sidecar = (_read_sidecar_file(_hub_segment_sidecar_path(dd_hub_root, ep, c_num))
                   if hub_seg_exists else {})

    # Hub-first Phase 0 + Issue 179: evaluate hub and local segments against
    # their own sidecars. On a cold clone (no local -infographic.mp4), a valid
    # hub segment authored from -infographic.mp4 wins over a stale or
    # vertical-fallback local cache segment. Legacy sidecar-less hub segments
    # are verified read-only via dimensions + duration + black-lower-frame geometry
    # (never blind duration-only adoption; never local-only unverified cache).
    hub_fresh_exact = bool(
        hub_seg_exists and _segment_fresh_by_content(hub_seg, hub_sidecar, inputs_fp))
    hub_fresh_cold = bool(
        hub_seg_exists and _hub_segment_fresh_for_cold_clone(
            hub_seg, hub_sidecar, inputs_fp, manim_p))
    local_fresh_exact = bool(
        local_seg_exists and _segment_fresh_by_content(local_seg, local_sidecar, inputs_fp))

    hub_fresh_sidecar_truth = False
    hub_sidecar_truth_detail = ""
    if not (hub_fresh_cold or local_fresh_exact or hub_fresh_exact) and hub_seg_exists and hub_sidecar and not stale_err:
        hub_fresh_sidecar_truth, hub_sidecar_truth_detail = _hub_segment_verified_from_sidecar(
            hub_seg, hub_sidecar, dd_hub_root, ep, c_num, manim_p, clip
        )

    hub_legacy_adopted = False
    hub_legacy_detail = ""
    if not (hub_fresh_cold or local_fresh_exact or hub_fresh_exact or hub_fresh_sidecar_truth) and hub_seg_exists and not hub_sidecar:
        _exp_dur = float(inputs_fp.get("expected_duration") or 0.0)
        _hub_dur = probe_run_duration(hub_seg)
        hub_legacy_adopted, hub_legacy_detail = _hub_segment_adoptable_legacy(
            hub_seg, hub_sidecar, has_manim, has_run_file, stale_err, _exp_dur, seg_dur=_hub_dur
        )

    provenance = "missing"
    if hub_fresh_cold:
        seg_p = hub_seg
        sidecar = hub_sidecar
        content_fresh = True
        provenance = "verified_cold_clone"
    elif local_fresh_exact:
        seg_p = local_seg
        sidecar = local_sidecar
        content_fresh = True
        provenance = "verified_sidecar"
    elif hub_fresh_exact:
        seg_p = hub_seg
        sidecar = hub_sidecar
        content_fresh = True
        provenance = "verified_sidecar"
    elif hub_fresh_sidecar_truth:
        seg_p = hub_seg
        sidecar = hub_sidecar
        content_fresh = True
        provenance = "verified_hub_sidecar"
    elif hub_legacy_adopted:
        seg_p = hub_seg
        sidecar = {}
        content_fresh = True
        provenance = "adopted_legacy_hub"
    else:
        seg_p = resolve_existing_clip_segment_path(ddma_dir, ep, c_num, dd_hub_root)
        sidecar = (local_sidecar if (seg_p == local_seg) else hub_sidecar) if seg_p else {}
        content_fresh = False

    has_segment = seg_p is not None
    seg_mtime = seg_p.stat().st_mtime if has_segment else None
    seg_dur = probe_run_duration(seg_p) if has_segment else None
    try:
        sting_strip = detect_trailing_sting_trim(
            clip or {}, run_path=str(run_p) if run_p else None)
    except Exception:
        sting_strip = {"status": "unproven", "toggle_on": True,
                      "sting_start": None, "longform_end": None,
                      "trim_seconds": 0.0, "run_duration": None,
                      "detail": "strip detection failed"}

    # A merged segment is fresh if it exists, matches content, and its local
    # filter sidecar (when serving local) uses the captionless Spec H2 XXIX layout.
    vf_sidecar = Path(ddma_dir) / "scratch" / f"{ep}-merge" / f"vf_{c_num}.txt"
    layout_current = True
    if has_segment and seg_p == local_seg and vf_sidecar.exists():
        try:
            vf_txt = vf_sidecar.read_text(encoding="utf-8")
            if "subtitles=" in vf_txt or f"overlay={ART_POS[0]}:{ART_POS[1]}" not in vf_txt:
                layout_current = False
        except Exception:
            pass

    segment_fresh = bool(
        has_segment and not stale_err and layout_current and content_fresh
        and (hub_fresh_sidecar_truth or (has_manim and has_run_file))
    )

    if stale_err:
        merge_state = "stale_run"
        provenance = "stale_run"
        reason = stale_err
    elif has_segment and segment_fresh:
        merge_state = "merged"
        if provenance == "adopted_legacy_hub":
            reason = hub_legacy_detail or "adopted legacy hub segment (read-only)"
        elif provenance == "verified_hub_sidecar":
            reason = hub_sidecar_truth_detail or "hub segment verified (read-only)"
        else:
            reason = "segment ready"
    elif not has_manim:
        merge_state = "no_manim"
        provenance = "no_manim"
        reason = "no Manim yet"
    elif not has_run_id:
        merge_state = "waiting_for_mosaic"
        provenance = "waiting_for_mosaic"
        reason = "waiting for Mosaic run (no mosaic_run_id in plan)"
    elif not has_run_file:
        merge_state = "run_file_missing"
        provenance = "run_file_missing"
        reason = f"Mosaic run file missing for run_id {run_id}"
    else:
        merge_state = "needs_merge"
        _stale_vert = _is_stale_vertical_sidecar(sidecar, manim_p)
        if _stale_vert:
            provenance = "stale_vertical_crop"
            reason = "segment built from vertical Manim without 740x740 crop -- click Merge now to rebuild"
        elif hub_seg_exists and not hub_sidecar:
            provenance = "stale_legacy_hub"
            reason = f"legacy hub segment rejected ({hub_legacy_detail}) -- click Merge now to rebuild"
        elif local_seg_exists and not sidecar:
            provenance = "unverified_local"
            if is_vertical_manim_video(manim_p):
                reason = "no hub composite segment; local cache segment is unverified/displaced -- click Merge now to build clean composite"
            else:
                reason = ("local segment present but no content fingerprint "
                          "-- merge once to adopt (no re-render when duration matches)")
        elif local_seg_exists:
            provenance = "inputs_changed"
            reason = "local segment content changed (inputs differ) -- re-merge"
        elif has_segment:
            provenance = "inputs_changed"
            reason = "hub segment content changed (inputs differ) -- re-merge"
        else:
            provenance = "missing"
            reason = "no composite segment (local or hub) -- click Merge now"

    return {
        "clip_num": c_num,
        "has_manim": has_manim,
        "manim_path": str(manim_p) if manim_p else None,
        "manim_mtime": manim_mtime,
        "has_run_id": has_run_id,
        "run_id": run_id,
        "has_run_file": has_run_file,
        "run_path": str(run_p) if run_p else None,
        "run_mtime": run_mtime,
        "has_segment": has_segment,
        "segment_path": str(seg_p) if seg_p else None,
        "segment_mtime": seg_mtime,
        "segment_duration": seg_dur,
        "segment_fresh": segment_fresh,
        "sting_strip": sting_strip,
        "ready": bool(merge_state == "merged"),
        "merge_state": merge_state,
        "provenance": provenance,
        "reason": reason,
        "inputs_fp": inputs_fp,
    }


def merge_clip_segment(ep, clip, total_clips, ddma_dir, dd_hub_root,
                       on_progress=None, probe=None, require_mosaic_run=False):
    """Build or rebuild one clip's 1920x1080 composite segment atomically.

    Reuses resolve_segment_inputs + write_caption_ass + build_segment_cmd.
    Writes to a temp file and renames onto canonical_clip_segment_path(ddma_dir, ep, clip_num)
    so an interrupted merge never leaves a corrupt segment in place (Spec H2 XXVII A6/A7).

    If the clip has no mosaic_run_id yet, returns:
      {"status": "waiting_for_mosaic", "reason": "waiting for Mosaic run", "segment_path": None}
    (not an error, per Spec H2 XXVII A5).
    Raises ManimPaneMissing, FileNotFoundError, StaleRun, CaptionDataMissing, or RuntimeError
    on real failures.
    """
    ep = str(ep)
    c_num = int(clip.get("num"))
    if on_progress:
        on_progress(5, "checking inputs")

    manim_p = resolve_manim_infographic_for_merge(ddma_dir, ep, c_num, dd_hub_root)
    if manim_p is None:
        raise ManimPaneMissing(
            f"clip {c_num}: no Manim artifact found — design Manim first (spec H2 s2)")

    run_id = str(clip.get("mosaic_run_id") or clip.get("run_id") or "").strip()
    if not run_id:
        if require_mosaic_run:
            raise ValueError(
                f"clip {c_num}: no mosaic run_id — refusing to substitute "
                "compiled clip or generic body file (spec H2 s2)")
        return {
            "status": "waiting_for_mosaic",
            "clip_num": c_num,
            "reason": "waiting for Mosaic run",
            "segment_path": None,
            "duration": None,
        }

    rec_sig = clip.get("mosaic_run_audio_sig") or clip.get("run_audio_sig")
    if rec_sig and clip.get("segments"):
        check_run_freshness(clip, rec_sig)

    chrome, strip = resolve_episode_frame_assets(ddma_dir, ep)
    if not chrome.exists() or not strip.exists():
        raise FileNotFoundError(
            f"clip {c_num}: episode {ep} frame assets missing at {chrome} / {strip}")

    # Resolve run file: canonical hub path first; if hub root doesn't have it but local clips/ does
    # (e.g. in a self-contained test fixture), stage or resolve via dd_hub_root.
    import spec_h_composite_longform as spec_h
    hub_run = spec_h.canonical_run_artifact_path(dd_hub_root, ep, c_num, run_id)
    eff_hub_root = Path(dd_hub_root)
    if not hub_run.exists():
        local_run = Path(ddma_dir) / "clips" / f"{ep}-{c_num}-mosaic-{run_id}.mp4"
        if local_run.exists() and local_run.stat().st_size > 0:
            try:
                hub_run.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(local_run, hub_run)
            except Exception:
                pass
    inputs = resolve_segment_inputs(
        ep, c_num, run_id, str(manim_p), str(eff_hub_root), str(chrome), str(strip))

    art_is_vertical = is_vertical_manim_video(manim_p)

    # Duration comes from the Mosaic run file via ffprobe (Spec H2 §2 / A3)
    dur = probe_run_duration(inputs["run"], probe=probe)
    if dur is None or dur <= 0:
        dur = clip_composite_duration(clip, ep, str(eff_hub_root),
                                      run_path=inputs["run"], probe=probe)
    if dur is None or dur <= 0:
        raise RuntimeError(f"clip {c_num}: could not probe positive duration from run {inputs['run']}")

    # Issue 195 + Issue 241: strip the trailing music sting for the longform (shorts
    # keep it). If _caption_words is missing from plan.json, derive deterministically
    # from hub/local transcription.json in-memory so speech guarding still works.
    _strip_clip = clip
    if not (clip or {}).get("_caption_words"):
        _rec_words, _ = resolve_clip_caption_words(
            clip, ep=ep, ddma_dir=ddma_dir, dd_hub_root=eff_hub_root)
        if _rec_words:
            _strip_clip = dict(clip, _caption_words=_rec_words)
    try:
        strip_info = detect_trailing_sting_trim(
            _strip_clip, run_duration=float(dur),
            run_path=str(inputs["run"]))
    except Exception as se:
        strip_info = {"status": "unproven", "toggle_on": True,
                      "sting_start": None, "longform_end": None,
                      "trim_seconds": 0.0, "run_duration": None,
                      "detail": "strip detection failed: %s" % se}
    seg_target = float(dur)
    strip_end = None
    if strip_info.get("status") == "strip" and strip_info.get("longform_end"):
        seg_target = float(strip_info["longform_end"])
        strip_end = float(strip_info["longform_end"])
        if not (0 < seg_target < float(dur)):
            # Degenerate: never cut to nothing; keep full length loudly.
            strip_info = dict(strip_info, status="unproven",
                              longform_end=None, trim_seconds=0.0,
                              detail=("computed end %.2fs outside run "
                                      "(0, %.2fs) — keeping full length"
                                      % (seg_target, float(dur))))
            seg_target = float(dur)
            strip_end = None

    # Issue 287 Req 3/4: report the design-change scope of this merge —
    # title-only changes reuse the Mosaic run + geometry cache and re-render
    # text/TOC layers only; structural changes re-render fully. Scope comes
    # from the last stamped sidecar title_sig vs the current design; the
    # merge itself always rebuilds explicitly (no silent reuse).
    _scope = "structural"
    try:
        _sb_now = Path(ddma_dir) / "projects" / f"episode_{ep}" / "storyboards" / f"clip_{c_num}_storyboard.json"
        _des_now = {}
        if _sb_now.exists():
            _des_now = json.loads(_sb_now.read_bytes()).get("design") or {}
        else:
            _des_now = {"stages": (clip or {}).get("infographic_scenes") or []}
        _last_sc = _read_segment_sidecar(ddma_dir, ep, c_num, eff_hub_root)
        _last_sig = ((_last_sc or {}).get("inputs") or {}).get("title_sig")
        if _last_sig:
            _scope = design_change_scope(_last_sig, _des_now)
        else:
            _scope = "structural"
    except Exception:
        _scope = "structural"

    # Hub-first Phase 0: adopt, don't re-render. A local segment of the
    # expected duration with no fingerprint yet gets stamped and treated as
    # merged. Explicit merge path only -- viewing never adopts (read-only).
    # Issue 179: skip adopt when Manim input is a 1080x1920 vertical reel
    # (pre-fix local segments built from vertical reels have displaced panes).
    _adopt_seg = canonical_clip_segment_path(ddma_dir, ep, c_num)
    if (not art_is_vertical
            and _adopt_seg.exists()
            and not _read_segment_sidecar(ddma_dir, ep, c_num, dd_hub_root)):
        try:
            _adopt_fp = _segment_inputs_fingerprint(ep, clip, ddma_dir, dd_hub_root, manim_p, inputs["run"])
        except Exception:
            _adopt_fp = {}
        try:
            _adopt_dur = probe_run_duration(str(_adopt_seg), probe=probe)
            _adopt_exp = seg_target
            if (_adopt_dur and _adopt_exp and abs(_adopt_dur - _adopt_exp) <= 1.0):
                _write_segment_sidecar(ddma_dir, ep, c_num, str(_adopt_seg), _adopt_dur, _adopt_fp,
                                      str(eff_hub_root))
                return {"status": "merged", "clip_num": c_num, "segment_path": str(_adopt_seg),
                        "duration": round(float(_adopt_dur), 3), "run_duration": round(float(_adopt_exp), 3),
                        "run_id": run_id, "manim_path": str(manim_p), "adopted": True,
                        "sting_strip": strip_info, "design_scope": _scope}
        except Exception:
            pass



    # Hub-first Phase 1 (corrected): NO reuse shortcut inside merge. An
    # explicit merge always rebuilds -- retrigger flows re-render the
    # Manim first and same-byte-size outputs must still produce a new
    # segment. Hub-segment reuse by content rule lives in the read path
    # (inspect_clip_merge_readiness + resolve_existing_clip_segment_path):
    # callers that see "merged" never invoke merge, so a cold clone
    # serves the hub copy without rebuilding and without copying it down.

    # Spec H2 XXIX (Issue 163): No karaoke ASS captions in the longform.
    # Do not write or apply caps_{c_num}.ass; remove any stale file if present.
    work_dir = Path(ddma_dir) / "scratch" / f"{ep}-merge"
    work_dir.mkdir(parents=True, exist_ok=True)
    stale_caps = work_dir / f"caps_{c_num}.ass"
    if stale_caps.exists():
        try:
            stale_caps.unlink()
        except OSError:
            pass

    dest_seg = canonical_clip_segment_path(ddma_dir, ep, c_num)
    dest_seg.parent.mkdir(parents=True, exist_ok=True)
    tmp_seg = work_dir / f"seg_{ep}_{c_num}.part.mp4"
    if tmp_seg.exists():
        try:
            tmp_seg.unlink()
        except OSError:
            pass

    # If the 740x740 Manim infographic on disk was rendered before Spec H2 XXIX
    # (i.e. its stored storyboard design does not yet record stage_text=False),
    # mask the legacy top stage-text band so re-merging immediately strips the
    # old spoken sentences even before a full Manim re-render.
    legacy_mask_px = 0
    sb_file = Path(ddma_dir) / "projects" / f"episode_{ep}" / "storyboards" / f"clip_{c_num}_storyboard.json"
    if sb_file.exists() and not str(ddma_dir).startswith("/tmp"):
        try:
            sb_obj = json.loads(sb_file.read_text(encoding="utf-8"))
            sb_des = (sb_obj.get("design") or {}) if isinstance(sb_obj, dict) else {}
            sb_kind = str(sb_des.get("kind") or "").lower()
            if sb_des.get("stage_text") is not False and sb_kind != "links":
                legacy_mask_px = 148 if sb_kind == "diagram" else 156
        except Exception:
            pass

    sidecar = work_dir / f"vf_{c_num}.txt"
    cmd = build_segment_cmd(
        ep, c_num, inputs, seg_target, str(tmp_seg),
        filter_sidecar_path=str(sidecar), total_clips=int(total_clips),
        mask_legacy_stage_text_px=legacy_mask_px,
        art_is_vertical=art_is_vertical,
        strip_end_s=strip_end)

    if on_progress:
        on_progress(25, "merging Manim + Mosaic segment")

    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(work_dir))
    if proc.returncode != 0 or not tmp_seg.exists() or tmp_seg.stat().st_size <= 0:
        try:
            if tmp_seg.exists():
                tmp_seg.unlink()
        except OSError:
            pass
        err_tail = (proc.stderr or proc.stdout or "")[-500:]
        raise RuntimeError(f"clip {c_num}: segment merge failed: {err_tail}")

    if on_progress:
        on_progress(92, "finalizing segment")

    # Atomic replace into canonical per-clip segment path
    tmp_seg.replace(dest_seg)
    seg_dur = probe_run_duration(dest_seg, probe=probe) or seg_target
    try:
        _stamp_fp = _segment_inputs_fingerprint(ep, clip, ddma_dir, dd_hub_root, manim_p, inputs["run"])
    except Exception:
        _stamp_fp = {}
    _write_segment_sidecar(ddma_dir, ep, c_num, str(dest_seg), seg_dur, _stamp_fp,
                           str(eff_hub_root))

    if on_progress:
        on_progress(100, "merged")

    return {
        "status": "merged",
        "clip_num": c_num,
        "segment_path": str(dest_seg),
        "duration": round(float(seg_dur), 3),
        "run_duration": round(float(dur), 3),
        "run_id": run_id,
        "manim_path": str(manim_p),
        "sting_strip": strip_info,
        "design_scope": _scope,
    }


def clip_hidden_from_longform(clip):

    """Hide flag for Assemble Master (Spec H2 XXX, Issue 164).



    A hidden clip is skipped when the master is assembled; its segment,

    Manim, and Mosaic run stay untouched. Stored on the plan clip dict as

    "hide_from_longform" (toggled via POST /api/beats/set_clip_hidden).

    Hidden clips can still be previewed. There is no footer numbering
    (Issue 277: no footer anywhere; segments carry no per-clip text,
    so omitting a segment changes nothing about labeling).

    """

    try:

        return bool((clip or {}).get("hide_from_longform", False))

    except Exception:

        return False



# --------------------------------------------------------------------------
# 6. Vertical longform per-clip composite (Spec H2 XXX, Issue 268).
# 1080x1920 full-bleed stack, no captions/title/bridge/footer.
# Issue 275 top safe zone (phone hijack: TikTok search eats ~top 13%).
# Issue 281: square Mosaic (no crop, full frame), compressed strip/TOC
# spacing, bottom notch 27%->22% (rows end above y=1498, not y=1402):
#   y 0-250    MOSAIC_MATCH_BG (top safe zone, nothing painted);
#   y 250-370  host strip (compressed 240->120; ribbon/mic recentered);
#   y 370-390  gap (host->Mosaic spacing spent on the square pane);
#   y 390-1110 Mosaic 720x720: the 1080x1080 run scaled exact (no crop,
#              no distortion, full frame); pillarbox n/a (exact fit);
#   y 1110-1498 Manim TOC 1080x388 rows-only (same storyboard stages,
#              rows end above y=1498 per the 22% notch).
# Audio is the run audio, same seg target as the horizontal segment.
# --------------------------------------------------------------------------
VERT_W, VERT_H = 1080, 1920
VERT_STRIP_Y0 = 250  # Issue 275: top safe zone (13% of 1920)
VERT_STRIP_H = 120  # Issue 281: compressed 240->120 (ribbon/mic recentered)
VERT_MOS_GAP = 20  # Issue 281: host->Mosaic spacing spent on the square pane
VERT_MOS_W = 720  # Issue 281: square pane (was 1080x518 center crop)
VERT_MOS_H = 720
VERT_MOS_X = (VERT_W - VERT_MOS_W) // 2  # centered (180)
VERT_MOS_Y = VERT_STRIP_Y0 + VERT_STRIP_H + VERT_MOS_GAP  # 390
VERT_MANIM_H = 388  # Issue 281: was 912 (TOC template renders 1080x388)
VERT_MANIM_Y = VERT_MOS_Y + VERT_MOS_H  # 1110; ends 1498 = bottom-22% line
VERT_STRIP_RIBBON_Y = VERT_STRIP_Y0 + 58  # ribbon/mic recentered in the 120 strip
VERTICAL_SPEC = {
    "frame": (VERT_W, VERT_H),
    "strip": {"y": VERT_STRIP_Y0, "h": VERT_STRIP_H, "source": "cutroom mosaic ribbon (ditto)"},
    "mosaic": {"x": VERT_MOS_X, "y": VERT_MOS_Y, "w": VERT_MOS_W, "h": VERT_MOS_H,
               "source": "run scaled exact, full frame, no crop"},
    "manim": {"y": VERT_MANIM_Y, "w": 1080, "h": VERT_MANIM_H, "source": "toc rows-only 1080x388"},
    "audio": "run audio, same seg target as horizontal",
    "overlays": "none (no captions, title, bridge, footer)",
}
VERTICAL_SIDECAR_VERSION = 3  # Issue 281: square mosaic + 22% notch (was 2: top-safe-zone geometry)


class VerticalUnsupported(Exception):
    """Vertical build refused: clip design is not TOC (Issue 268: TOC first)."""


class VerticalBuildError(Exception):
    """Vertical build failed after inputs validated (names format + reason)."""


def canonical_clip_vertical_path(ddma_dir, ep, clip_num):
    """Single canonical per-clip 1080x1920 vertical composite path:
    <ddma_dir>/clips/{ep}-{clip_num}-vertical.mp4 (hub copy alongside)."""
    return Path(ddma_dir) / "clips" / f"{ep}-{int(clip_num)}-vertical.mp4"


def resolve_existing_clip_vertical_path(ddma_dir, ep, clip_num, dd_hub_root=None):
    """Existing vertical composite (local first, then hub episodes/<ep>/)."""
    c = int(clip_num)
    cands = [canonical_clip_vertical_path(ddma_dir, ep, c)]
    if dd_hub_root is not None:
        cands.append(Path(dd_hub_root) / "episodes" / str(ep) / f"{ep}-{c}-vertical.mp4")
    for p in cands:
        try:
            if p.exists() and p.stat().st_size > 0:
                return p
        except OSError:
            continue
    return None


def _vertical_toc_design_fingerprint(storyboard, canvas_bg=None):
    """Content hash of the TOC design + stages driving the vertical pane.

    Issue 271: the renderer layout (row geometry + font size) is part of
    the key, so a template change invalidates stale TOC renders instead
    of reusing them forever. Issue 276: the stack geometry (top safe
    zone) and sidecar version are part of the key too, so a geometry
    bump invalidates the TOC/stack cache instead of reusing a stale
    layout (253-2 re-render reused the v1 file). Issue 277: the TOC
    template version + highlighter color are part of the key too, so
    the rows-only + highlighter change invalidates cached TOC renders.
    Issue 281: the Manim/stack canvas color is part of the key too, so a
    black-canvas TOC render is never reused once the grey canvas lands.
    canvas_bg overrides the module constant (test seam only).
    """
    import hashlib as _hl
    try:
        import manim_fresh_design as _fresh
        layout = [_fresh.VERT_TOC_TOP_Y, _fresh.VERT_TOC_ROW_STEP,
                  _fresh.VERT_TOC_FONT_SIZE, _fresh.VERT_TOC_MAX_ROWS,
                  _fresh.TOC_TEMPLATE_VERSION, _fresh.TOC_HIGHLIGHT_COLOR]
        bg = canvas_bg if canvas_bg is not None else _fresh.MOSAIC_MATCH_BG
    except Exception:
        layout, bg = None, canvas_bg
    try:
        stack = {"version": VERTICAL_SIDECAR_VERSION,
                 "strip_y0": VERT_STRIP_Y0, "strip_h": VERT_STRIP_H,
                 "mos_x": VERT_MOS_X, "mos_y": VERT_MOS_Y,
                 "mos_w": VERT_MOS_W, "mos_h": VERT_MOS_H,
                 "manim_y": VERT_MANIM_Y, "manim_h": VERT_MANIM_H}
    except Exception:
        stack = None
    d = (storyboard or {}).get("design") or {}
    payload = {"kind": d.get("kind"), "title": d.get("title"),
               "toc_items": d.get("toc_items"), "toc_layout": layout,
               "stack_geometry": stack, "canvas_bg": bg,
               "stages": (storyboard or {}).get("stages")}
    return _hl.sha256(json.dumps(payload, sort_keys=True,
                                 default=str).encode("utf-8")).hexdigest()


def _vertical_geometry_note(toc_rendered):
    """Short cache/geometry state for the vertical outcome message.

    Issue 276: the message states whether the TOC was re-rendered or
    reused from cache, and at which stack-geometry version — so a
    stale-layout reuse is visible instead of silent.
    """
    word = "re-rendered" if toc_rendered else "cached"
    return f"geometry v{VERTICAL_SIDECAR_VERSION}, TOC {word}"


def resolve_vertical_toc_paths(ddma_dir, ep, clip_num, dd_hub_root=None):
    """Local + hub slot for the cached vertical TOC render."""
    c = int(clip_num)
    local = Path(ddma_dir) / "clips" / f"{ep}-{c}-vertical-toc.mp4"
    hub = (Path(dd_hub_root) / "episodes" / str(ep) / f"{ep}-{c}-vertical-toc.mp4"
           if dd_hub_root is not None else None)
    return local, hub


def vertical_strip_ass_text(duration_s):
    """ASS text for the vertical host strip (Issue 268).

    Same source as ddma.write_ass_file: identical HostRibbon/MicShape
    style lines, identical x positions (SATOSHA 420, SATOSHI 660, mic
    540), identical 0.8 s blink (0.48 on / 0.32 off). Only the y is
    repositioned (ribbon/mic recentered in the 120 strip shifted below
    the top 13% safe zone, Issue 275, compressed Issue 281).
    Captions/footer deliberately absent: ribbon events only.
    """
    dur = max(0.5, float(duration_s or 0.0))
    y = VERT_STRIP_RIBBON_Y
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1080",
        "PlayResY: 1920",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: HostRibbon,Arial,17,&H00CBD5E1,&H00CBD5E1,&H00000000,&H00000000,1,0,0,0,100,100,2.5,0,1,0,0,5,40,40,60,1",
        "Style: MicShape,Arial,18,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,40,40,60,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        f"Dialogue: 1,0:00:00.00,{_ass_ts(dur)},HostRibbon,,0,0,0,,{{\\pos(420,{y})\\an6\\c&H00E2E8F0&\\b1\\fsp3}}SATOSHA",
        f"Dialogue: 1,0:00:00.00,{_ass_ts(dur)},HostRibbon,,0,0,0,,{{\\pos(660,{y})\\an4\\c&H00E2E8F0&\\b1\\fsp3}}SATOSHI",
        f"Dialogue: 1,0:00:00.00,{_ass_ts(dur)},HostRibbon,,0,0,0,,{{\\pos(475,{y})\\an5\\c&H00475569&}}─",
        f"Dialogue: 1,0:00:00.00,{_ass_ts(dur)},HostRibbon,,0,0,0,,{{\\pos(605,{y})\\an5\\c&H00475569&}}─",
    ]
    mic_shape = ('m -10 -24 b -10 -32 10 -32 10 -24 l 10 0 b 10 7 -10 7 -10 0 l -10 -24 '
                 'm -14 -5 b -14 13 14 13 14 -5 l 16 -5 b 16 17 -16 17 -16 -5 l -14 -5 '
                 'm -2 15 l 2 15 l 2 23 l 11 23 l 11 26 l -11 26 l -11 23 l -2 23')
    t_curr, period = 0.0, 0.8
    while t_curr < dur:
        t_on_end = min(dur, t_curr + 0.48)
        lines.append(
            f"Dialogue: 2,{_ass_ts(t_curr)},{_ass_ts(t_on_end)},MicShape,,0,0,0,,"
            f"{{\\pos(540,{y})\\an5\\fscx60\\fscy60\\c&H00FFFFFF&\\p1}}{mic_shape}{{\\p0}}")
        t_off_end = min(dur, t_curr + period)
        if t_on_end < t_off_end:
            lines.append(
                f"Dialogue: 2,{_ass_ts(t_on_end)},{_ass_ts(t_off_end)},MicShape,,0,0,0,,"
                f"{{\\pos(540,{y})\\an5\\fscx60\\fscy60\\c&H00334155&\\p1}}{mic_shape}{{\\p0}}")
        t_curr += period
    return "\n".join(lines) + "\n"


def _ass_ts(t):
    t = max(0.0, float(t))
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    cs = int(round((t - int(t)) * 100))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def vertical_segment_filter(strip_end_s=None):
    """Filter graph for the 1080x1920 vertical stack (Issue 268).

    Inputs: [0:v]/[0:a] run, [1:v] vertical TOC 1080x388. Base canvas is
    MOSAIC_MATCH_BG (Issue 281: sampled Mosaic artwork bg — the stack,
    the TOC video and the Manim panes all share one grey, no seam);
    square Mosaic scaled exact to 720x720 at x=180,y=390 (Issue 281: full
    frame, no crop, no distortion); TOC at y=1110 with rows above the
    bottom-22% hijack; ribbon ASS (strip file) burned over the full
    frame. Audio: run audio.
    """
    import manim_fresh_design as _fresh281
    _bg = str(_fresh281.MOSAIC_MATCH_BG).replace("#", "0x")
    return (
        f"[0:v]scale={VERT_MOS_W}:{VERT_MOS_H},setsar=1,fps=30[mos];"
        "[1:v]setsar=1,fps=30[man];"
        f"color=c={_bg}:s={VERT_W}x{VERT_H}:r=30:d=86400[base];"
        f"[base][mos]overlay={VERT_MOS_X}:{VERT_MOS_Y}[bm];"
        f"[bm][man]overlay=0:{VERT_MANIM_Y}[bv];"
        "[bv]subtitles='{strip_ass}'[v]"
    )


def build_vertical_segment_cmd(run_path, toc_path, strip_ass_path, duration_s,
                               out_path, filter_sidecar_path=None):
    """Describe the vertical ffmpeg build (no execution).

    Writes the vf_vertical_{n}.txt sidecar and returns argv. Audio is the
    run's, unchanged; -t cuts all panes at the same seg target."""
    sidecar = (Path(filter_sidecar_path) if filter_sidecar_path
               else Path(out_path).parent / "vf_vertical.txt")
    filt = vertical_segment_filter()
    strip_q = str(strip_ass_path).replace("\\", "/").replace(":", "\\:")
    sidecar.write_text(filt.replace("'{strip_ass}'", f"'{strip_q}'"),
                       encoding="utf-8")
    codec, preset, crf = VERTICAL_CODEC
    return ["ffmpeg", "-y",
            "-i", str(run_path),
            "-i", str(toc_path),
            "-filter_complex_script", str(sidecar),
            "-map", "[v]", "-map", "0:a?",
            "-t", str(duration_s),
            "-c:v", codec, "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", VERTICAL_AUDIO_BITRATE,
            "-movflags", "+faststart", str(out_path)]


def ensure_vertical_toc(ep, clip, storyboard, duration_s, ddma_dir,
                        dd_hub_root=None, on_progress=None, force=False):
    """Render the rows-only vertical TOC when the design changed (Issue 268).

    Same storyboard stages as the horizontal path; cached at
    clips/{ep}-{c}-vertical-toc.mp4 (+ hub slot) keyed by the design
    fingerprint, so a retry with unchanged design reuses it. Raises
    VerticalUnsupported when the clip design is not TOC.
    """
    from manim_infographic_engine import render_vertical_toc_mp4
    design = (storyboard or {}).get("design") or {}
    if str(design.get("kind") or "").lower() != "toc":
        raise VerticalUnsupported(
            f"vertical needs kind=toc (clip {clip.get('num')} is "
            f"{design.get('kind')}); re-design as TOC or render horizontal only")
    stages = [s for s in ((storyboard or {}).get("stages") or [])
              if str(s.get("kind") or "").lower() == "toc"]
    if not stages:
        raise VerticalBuildError(
            f"vertical: clip {clip.get('num')} TOC design has no toc stages")
    want_fp = _vertical_toc_design_fingerprint(storyboard)
    # Issue 287: the cached TOC is rendered FOR a seg target — a sting
    # toggle flip (or acoustic-tail change) keeps the design but moves the
    # target, so the cache key includes duration + strip state. Without
    # this, unchecking "strip" reuses the stripped-length TOC and the sting
    # stays absent. duration_s is rounded at every producer; compare exact.
    try:
        _tog = clip_strip_toggle(clip)
        _on = _tog[0] if isinstance(_tog, (list, tuple)) else _tog
        want_strip = "on" if _on else "off"
    except Exception:
        want_strip = "on"
    want_dur = round(float(duration_s), 3)
    local, hub = resolve_vertical_toc_paths(ddma_dir, ep, int(clip.get("num", 0)),
                                            dd_hub_root)
    sidecar = local.with_suffix(".json")
    if not force:
        try:
            if local.exists() and local.stat().st_size > 0 and sidecar.exists():
                have = json.loads(sidecar.read_text(encoding="utf-8"))
                have_dur = None
                try:
                    have_dur = round(float(have.get("duration")), 3)
                except Exception:
                    have_dur = None
                if (have.get("design_fingerprint") == want_fp
                        and have_dur == want_dur
                        and str(have.get("strip") or "on") == want_strip):
                    if on_progress:
                        on_progress(60, "vertical toc cached")
                    return {"path": str(local), "rendered": False,
                            "design_fingerprint": want_fp}
        except Exception:
            pass
    if on_progress:
        on_progress(20, "vertical toc render")

    def _toc_prog(i, n):
        if on_progress:
            on_progress(20 + int(40 * i / max(1, n)),
                        "vertical toc scene %d/%d" % (i, n))
    render_vertical_toc_mp4(stages, str(local), duration=duration_s,
                            on_scene=_toc_prog if on_progress else None)
    sidecar.write_text(json.dumps({"version": 1, "design_fingerprint": want_fp,
                                   "geometry_version": VERTICAL_SIDECAR_VERSION,
                                   "duration": want_dur,
                                   "strip": want_strip,
                                   "stages": len(stages)}, indent=2),
                       encoding="utf-8")
    if hub is not None:
        try:
            hub.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(local), str(hub))
        except Exception:
            pass
    if on_progress:
        on_progress(60, "vertical toc rendered")
    return {"path": str(local), "rendered": True,
            "design_fingerprint": want_fp}


def merge_clip_vertical(ep, clip, total_clips, ddma_dir, dd_hub_root,
                        on_progress=None, probe=None, storyboard=None):
    """Build the clip's 1080x1920 vertical composite (Issue 268).

    Mirrors merge_clip_segment: same run-ID guards (waiting_for_mosaic
    when the run is absent), same seg target (sting strip honored, audio
    identical). Raises VerticalUnsupported for non-TOC designs (never a
    substitution); VerticalBuildError names format + reason otherwise.
    Writes atomically to clips/{ep}-{c}-vertical.mp4 + hub slot.
    """
    import spec_h_composite_longform as spec_h
    c_num = int(clip.get("num", 0))
    if on_progress:
        on_progress(5, "vertical inputs")
    run_id = clip.get("mosaic_run_id")
    if not run_id:
        return {"status": "waiting_for_mosaic", "format": "vertical",
                "vertical_path": None,
                "message": f"clip {c_num}: no mosaic run_id yet (vertical waits too)"}
    run_p = Path(spec_h.canonical_run_artifact_path(dd_hub_root, ep, c_num, run_id))
    if not run_p.exists():
        return {"status": "waiting_for_mosaic", "format": "vertical",
                "vertical_path": None,
                "message": f"clip {c_num}: run artifact missing: {run_p.name} (vertical waits too)"}
    _dims = _probe_dims(run_p)
    try:
        _rw, _rh = int(_dims[0]), int(_dims[1])
    except Exception:
        raise VerticalBuildError(
            f"vertical clip {c_num}: cannot probe run dims {_dims}")
    if _rw != _rh or min(_rw, _rh) < VERT_MOS_W:
        raise VerticalBuildError(
            f"vertical clip {c_num}: run frame {(_rw, _rh)} is not square "
            f"(Issue 281: the {VERT_MOS_W}x{VERT_MOS_H} mosaic box shows the "
            f"full frame with no crop — a non-square run would distort)")
    if storyboard is None:
        storyboard = _load_clip_storyboard(ddma_dir, ep, c_num)
    if not storyboard:
        raise VerticalBuildError(
            f"vertical clip {c_num}: no storyboard design to render TOC from")
    # Same seg target as merge_clip_segment (Issue 195 strip honored).
    dur = _run_duration(run_p)
    try:
        strip_info = detect_trailing_sting_trim(clip or {}, run_duration=float(dur),
                                                run_path=str(run_p))
    except Exception as se:
        strip_info = {"status": "unproven", "toggle_on": True,
                      "sting_start": None, "longform_end": None,
                      "trim_seconds": 0.0, "run_duration": None,
                      "detail": "strip detection failed: %s" % se}
    seg_target = float(dur)
    if strip_info.get("status") == "strip" and strip_info.get("longform_end"):
        seg_target = float(strip_info["longform_end"])
        if not (0 < seg_target < float(dur)):
            seg_target = float(dur)
    if not (seg_target > 0):
        raise VerticalBuildError(
            f"vertical clip {c_num}: non-positive seg target {seg_target}")
    toc = ensure_vertical_toc(ep, clip, storyboard, seg_target, ddma_dir,
                              dd_hub_root, on_progress=on_progress)
    ass_path = (Path(ddma_dir) / "clips" /
                f"{ep}-{c_num}-vertical-strip.ass")
    ass_path.write_text(vertical_strip_ass_text(seg_target), encoding="utf-8")
    out_path = canonical_clip_vertical_path(ddma_dir, ep, c_num)
    tmp_path = out_path.with_suffix(".tmp.mp4")
    sidecar = out_path.parent / f"vf_vertical_{c_num}.txt"
    if on_progress:
        on_progress(70, "vertical stack")
    cmd = build_vertical_segment_cmd(run_p, toc["path"], ass_path,
                                     round(seg_target, 3), tmp_path, sidecar)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise VerticalBuildError(
            f"vertical clip {c_num}: ffmpeg stack failed: "
            f"{(proc.stderr or proc.stdout or '').strip()[-2000:]}")
    try:
        if tmp_path.exists() and tmp_path.stat().st_size > 0:
            os.replace(tmp_path, out_path)
    except OSError as e:
        raise VerticalBuildError(
            f"vertical clip {c_num}: atomic publish failed: {e}")
    if on_progress:
        on_progress(90, "vertical verify")
    _vdims = _probe_dims(out_path)
    try:
        _ok = (int(_vdims[0]), int(_vdims[1])) == (VERT_W, VERT_H)
    except Exception:
        _ok = False
    if not _ok:
        raise VerticalBuildError(
            f"vertical clip {c_num}: bad frame {_vdims}, want (1080, 1920)")
    _write_vertical_sidecar(ddma_dir, ep, c_num, out_path, seg_target,
                            toc, dd_hub_root)
    if on_progress:
        on_progress(100, "vertical done")
    return {"status": "vertical_done", "format": "vertical",
            "vertical_path": str(out_path),
            "duration": round(seg_target, 3),
            "toc_rendered": toc["rendered"],
            "geometry_note": _vertical_geometry_note(toc["rendered"]),
            "message": (f"clip {c_num}: vertical 1080x1920 ready at {out_path.name} "
                        f"({_vertical_geometry_note(toc['rendered'])})")}


def _write_vertical_sidecar(ddma_dir, ep, c_num, vertical_path, duration,
                            toc_info, dd_hub_root=None):
    sidecar = {"version": VERTICAL_SIDECAR_VERSION,
               "frame": [VERT_W, VERT_H],
               "vertical_duration": duration,
               "toc_rendered": bool((toc_info or {}).get("rendered")),
               "design_fingerprint": (toc_info or {}).get("design_fingerprint", "")}
    try:
        Path(str(vertical_path) + ".json").write_text(
            json.dumps(sidecar, indent=2), encoding="utf-8")
    except Exception:
        pass
    if dd_hub_root is not None:
        try:
            hub = Path(dd_hub_root) / "episodes" / str(ep) / f"{ep}-{c_num}-vertical.mp4"
            hub.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(vertical_path), str(hub))
        except Exception:
            pass
    return sidecar


def _load_clip_storyboard(ddma_dir, ep, c_num):
    try:
        p = (Path(ddma_dir) / "projects" / f"episode_{ep}" / "storyboards" /
             f"clip_{int(c_num)}_storyboard.json")
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _probe_dims(path):
    try:
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=15)
        w, h = p.stdout.strip().split(",")[:2]
        return (int(w), int(h))
    except Exception:
        return (0, 0)


def _run_duration(path):
    try:
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=15)
        return float(p.stdout.strip())
    except Exception:
        return 0.0


def assemble_episode_master_from_segments(ep, clips, ddma_dir, dd_hub_root,
                                          on_progress=None, probe=None):
    """Stitch already-merged per-clip segments, in clip order, into the episode's
    1920x1080 longform master (Spec H2 XXVII Part B).

    Refuses with a clear per-clip list if ANY non-hidden clip in the plan has no merged
    segment yet (or if a clip's merged segment is missing/failed) — never
    stitches a partial master silently (B3).

    Writes the master atomically (temp + rename) into the episode's longform
    slot that find_master_video(ep) resolves (local DDMA_DIR/clips/{ep}-longform-master.mp4
    and, when dd_hub_root/video exists or is writable, dd_hub/video/podcast_{ep}.mp4
    so find_master_video, Play Full, Patch, and Push movie to dd_hub pick it up
    unchanged). Never pushes to the distribution destination (episodes/<ep>/<ep>-longform.mp4);
    the existing Push movie to dd_hub endpoint + gate remain separate (B4).
    """
    ep = str(ep)
    ordered_clips = sorted(list(clips or []), key=lambda c: int(c.get("num", 0)))
    if not ordered_clips:
        raise ValueError(f"episode {ep}: plan has no clips to assemble")
    hidden_skipped = sorted(int(c.get("num", 0)) for c in ordered_clips if clip_hidden_from_longform(c))
    visible_clips = [c for c in ordered_clips if not clip_hidden_from_longform(c)]
    if not visible_clips:
        err_all_hidden = RuntimeError(
            f"Assemble Master refused \u2014 all {len(ordered_clips)} clip(s) are hidden (nothing to assemble)")
        err_all_hidden.missing_clips = []
        raise err_all_hidden

    if on_progress:
        on_progress(10, "verifying merged segments")

    missing = []
    seg_paths = []
    expected_total = 0.0
    for c in visible_clips:
        c_num = int(c.get("num", 0))
        info = inspect_clip_merge_readiness(ep, c, ddma_dir, dd_hub_root)
        if not info["has_segment"]:
            if not info["has_manim"] and not info["has_run_id"]:
                why = "no Manim yet and no Mosaic run yet"
            elif not info["has_manim"]:
                why = "no Manim yet"
            elif not info["has_run_id"]:
                why = "no Mosaic run yet"
            elif not info["has_run_file"]:
                why = f"Mosaic run file missing ({info['run_id']})"
            else:
                why = "not merged yet (merge failed or pending)"
            missing.append({"clip": c_num, "reason": why})
        elif info["merge_state"] == "stale_run":
            missing.append({"clip": c_num, "reason": info["reason"]})
        elif not info["segment_fresh"]:
            missing.append({"clip": c_num, "reason": "segment is stale (newer Manim or Mosaic run not yet merged)"})
        else:
            seg_paths.append(info["segment_path"])
            dur_c = info["segment_duration"]
            if dur_c is None:
                dur_c = clip_composite_duration(c, ep, dd_hub_root, probe=probe)
            expected_total += float(dur_c or 0.0)

    if missing:
        summary = "; ".join(f"Part {m['clip']}: {m['reason']}" for m in missing)
        err = RuntimeError(
            f"Assemble Master refused — {len(missing)}/{len(visible_clips)} clip(s) not merged: {summary}"
            + (f" [{len(hidden_skipped)} hidden clip(s) skipped: "
               + ", ".join("Part %d" % n for n in hidden_skipped) + "]" if hidden_skipped else ""))
        err.missing_clips = missing
        raise err

    if on_progress:
        on_progress(35, f"writing concat list ({len(seg_paths)} segments)")

    work_dir = Path(ddma_dir) / "scratch" / f"{ep}-assemble"
    work_dir.mkdir(parents=True, exist_ok=True)
    concat_txt = work_dir / f"concat_{ep}.txt"
    # Use forward slashes for ffmpeg concat demuxer compatibility across Windows and Linux
    norm_segs = [str(Path(p).resolve()).replace("\\", "/") for p in seg_paths]
    write_concat_list(norm_segs, str(concat_txt))

    tmp_master = work_dir / f"{ep}-longform-master.part.mp4"
    if tmp_master.exists():
        try:
            tmp_master.unlink()
        except OSError:
            pass

    if on_progress:
        on_progress(55, "stitching master via ffmpeg concat")

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "concat", "-safe", "0",
        "-i", str(concat_txt),
        "-c", "copy",
        str(tmp_master),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(work_dir))
    if proc.returncode != 0 or not tmp_master.exists() or tmp_master.stat().st_size <= 0:
        try:
            if tmp_master.exists():
                tmp_master.unlink()
        except OSError:
            pass
        err_tail = (proc.stderr or proc.stdout or "")[-500:]
        raise RuntimeError(f"Assemble Master ffmpeg concat failed: {err_tail}")

    if on_progress:
        on_progress(85, "finalizing master in longform slot")

    local_master = Path(ddma_dir) / "clips" / f"{ep}-longform-master.mp4"
    local_master.parent.mkdir(parents=True, exist_ok=True)
    tmp_master.replace(local_master)

    master_slot = local_master
    if dd_hub_root is not None and Path(dd_hub_root).exists():
        hub_video_dir = Path(dd_hub_root) / "video"
        hub_master = hub_video_dir / f"podcast_{ep}.mp4"
        try:
            hub_video_dir.mkdir(parents=True, exist_ok=True)
            tmp_hub = hub_video_dir / f"podcast_{ep}.part.mp4"
            shutil.copy2(local_master, tmp_hub)
            tmp_hub.replace(hub_master)
            master_slot = hub_master
        except Exception:
            pass

    probed_total = probe_run_duration(master_slot, probe=probe) or expected_total

    if on_progress:
        on_progress(100, "master ready")

    return {
        "status": "assembled",
        "ep": ep,
        "master_path": str(master_slot),
        "local_master_path": str(local_master),
        "segments_count": len(seg_paths),
        "hidden_skipped": hidden_skipped,
        "total_duration": round(float(probed_total), 3),
        "expected_duration": round(float(expected_total), 3),
    }
