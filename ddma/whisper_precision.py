"""Whisper precision alignment for mux-video speech bounds (Issue 208).

Precision-clipping principle: selected transcript words are authority.
Rendered speech must contain exactly the selected words -- no prior/next
words, no clipped selected phonemes.

Pipeline (per mux-video speech audio segment, i.e. Clip items 2 and 4 --
never the music stings, intro card, or outro card):
  1. Extract source-audio context around the stored bounds (bounded
     padding; Whisper rerun scope is speech audio only).
  2. Rerun local faster-whisper word timestamps on that short context
     (same engine family as episode transcription; never the full episode).
  3. Sequence-align fresh words to the selected words (segment text =
     authority for word identity/order). Previous/next unselected fresh
     words are hard guards.
  4. Derive exact source bounds from the aligned first/last selected
     words. delta = fresh bound - old mapped bound.
  5. Polish the cut: nearest zero-crossing strictly INSIDE the
     inter-word silence gap (guard end .. selected start, selected
     end .. guard start). The polisher must never cross a word, add or
     remove words, or override Whisper bounds.

Ambiguous alignment or a missing first/last selected word is a VISIBLE
failure (warn loudly, keep stored deterministic bounds) -- never a
silent acoustic fallback.

The acoustic word-start/word-end resolvers are retired as boundary
authority on the render paths (cut, Draft compile, preview endpoint).
mhWaveEdit-style zero-crossing survives only as the gap-constrained
polisher above.

Terminology (authoritative): items 2-5 = mux video; items 1-6 = Clip.
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile

MODEL_DEFAULT = "large-v3-turbo"
PAD_BEFORE_S = 3.0
PAD_AFTER_S = 2.0
CACHE_LIMIT = 200

# Stage progress registry: key -> (pct, stage). The Mosaic initiating
# button surfaces these through the existing mosaic job-state channel;
# the Draft button returns the per-segment report in its response.
progress_registry = {}

_FW_MODELS = {}


def _cache_dir():
    d = os.path.join(tempfile.gettempdir(), "ddma_precision")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def normalize_token(tok):
    """Lowercase alphanumeric token (same convention as snap_quote_to_words)."""
    return re.sub(r"[^\w]", "", str(tok or "").lower())


def selected_tokens(text):
    return [t for t in (normalize_token(w) for w in str(text or "").split()) if t]


def _fw_model(model_name):
    if model_name not in _FW_MODELS:
        from faster_whisper import WhisperModel
        _FW_MODELS[model_name] = WhisperModel(
            model_name, device="cpu", compute_type="int8")
    return _FW_MODELS[model_name]


def _read_wav_float32(wav_path):
    """Read 16-bit PCM mono WAV as float32 numpy array (bypasses PyAV 19+ metadata_errors)."""
    import wave
    import numpy as np
    with wave.open(wav_path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        ch = wf.getnchannels()
    arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return arr


def whisper_words(wav_path, model_name=MODEL_DEFAULT):
    """Fresh (word, start, end) word timestamps for a short wav context."""
    model = _fw_model(model_name)
    out = []
    audio_input = wav_path
    try:
        if isinstance(wav_path, str) and wav_path.lower().endswith(".wav") and os.path.exists(wav_path):
            audio_input = _read_wav_float32(wav_path)
    except Exception:
        audio_input = wav_path
    segments_gen, _info = model.transcribe(audio_input, word_timestamps=True)
    for seg in segments_gen:
        for w in (seg.words or []):
            try:
                out.append({"word": str(w.word),
                            "start": float(w.start), "end": float(w.end)})
            except (TypeError, ValueError):
                continue
    return out


def extract_context(audio_path, start, end,
                    pad_before=PAD_BEFORE_S, pad_after=PAD_AFTER_S):
    """Slice [start-pad_before, end+pad_after] to a temp wav.

    Returns (wav_path, offset) where offset is the episode time of wav
    sample 0. Caller converts fresh times via t_ep = t_wav + offset.
    """
    ss = max(0.0, float(start) - pad_before)
    dur = max(0.5, float(end) - float(start) + pad_before + pad_after)
    fd, wav = tempfile.mkstemp(prefix="prec_ctx_", suffix=".wav")
    os.close(fd)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-ss", "%.3f" % ss, "-t", "%.3f" % dur, "-i", audio_path,
         "-ac", "1", "-ar", "16000", wav],
        check=True, capture_output=True)
    return wav, ss


def sequence_align(fresh, selected):
    """Align fresh Whisper words to the authoritative selected tokens.

    Returns (first_i, last_i, confidence, how) where fresh[first_i..last_i]
    is the span matching selected[0..n-1]. Guards are fresh[first_i-1]
    and fresh[last_i+1] (or None at context edges). Raises LookupError on
    ambiguous/missing alignment (visible failure, never silent).
    """
    if not selected:
        raise LookupError("no selected words to align against")
    fnorm = [normalize_token(w.get("word")) for w in fresh]
    n, m = len(selected), len(fnorm)
    # Pass 1: exact contiguous full match.
    hits = []
    for i in range(0, max(0, m - n) + 1):
        if fnorm[i:i + n] == selected:
            hits.append(i)
    if len(hits) == 1:
        return hits[0], hits[0] + n - 1, 1.0, "exact"
    if len(hits) > 1:
        raise LookupError("ambiguous alignment: %d exact matches for "
                          "selected span starting %r" % (len(hits), selected[0]))
    # Pass 2: global DP alignment (match +2 / mismatch -1 / gap -1).
    MATCH, MISMATCH, GAP = 2, -1, -1
    if m == 0:
        raise LookupError("fresh transcript empty: cannot align selected "
                          "span starting %r" % selected[0])
    NEG = float("-inf")
    score = [[NEG] * (m + 1) for _ in range(n + 1)]
    for j in range(m + 1):
        score[0][j] = GAP * j
    for i in range(1, n + 1):
        score[i][0] = GAP * i
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            s = MATCH if selected[i - 1] == fnorm[j - 1] else MISMATCH
            score[i][j] = max(score[i - 1][j - 1] + s,
                              score[i - 1][j] + GAP,
                              score[i][j - 1] + GAP)
    # Trace back from (n, m): collect fresh indices aligned to selected.
    aligned = {}
    i, j = n, m
    while i > 0 and j > 0:
        s = MATCH if selected[i - 1] == fnorm[j - 1] else MISMATCH
        if score[i][j] == score[i - 1][j - 1] + s:
            aligned[i - 1] = j - 1
            i -= 1
            j -= 1
        elif score[i][j] == score[i - 1][j] + GAP:
            i -= 1
        else:
            j -= 1
    if 0 not in aligned or (n - 1) not in aligned:
        raise LookupError("selected first/last word unaligned "
                          "(first=%r last=%r)" % (selected[0], selected[-1]))
    first_i, last_i = aligned[0], aligned[n - 1]
    if last_i < first_i:
        raise LookupError("inverted alignment span for selected "
                          "span starting %r" % selected[0])
    matched = sum(1 for k in range(n)
                  if k in aligned and fnorm[aligned[k]] == selected[k])
    identity = matched / n
    if identity < 0.85:
        raise LookupError("low alignment identity %.2f for selected span "
                          "starting %r" % (identity, selected[0]))
    return first_i, last_i, round(identity, 3), "dp-%.2f" % identity


def polish_in_gap(audio_path, bound, lo, hi):
    """Snap bound to the nearest zero-crossing strictly inside (lo, hi).

    Gap-constrained only: never crosses a word, never leaves the gap.
    Falls back to the bound itself (rounded to ms) with no movement when
    the gap is degenerate or undecodable. Returns (cut, moved, note).
    """
    try:
        bound = float(bound)
        lo = float(lo)
        hi = float(hi)
    except (TypeError, ValueError):
        return round(float(bound), 3), False, "unparseable inputs"
    if not (lo < bound < hi or abs(hi - lo) < 1e-9):
        if abs(hi - lo) < 1e-9:
            return round(bound, 3), False, "zero-width gap: kept Whisper bound"
    lo_c = min(lo, hi)
    hi_c = max(lo, hi)
    if hi_c - lo_c < 0.004:
        return round(bound, 3), False, "gap < 4ms: kept Whisper bound"
    try:
        from acoustic_bounds import snap_to_zero_crossing
        window = (hi_c - lo_c) / 2.0
        mid = (lo_c + hi_c) / 2.0
        snapped, moved = snap_to_zero_crossing(audio_path, mid, window=window)
        if moved and lo_c < snapped < hi_c:
            return snapped, True, "zero-cross in gap"
        return round(bound, 3), False, "no in-gap crossing: kept Whisper bound"
    except Exception as e:
        return round(bound, 3), False, "snap failed (%s): kept bound" % str(e)[:80]


def polish_end_for_phoneme_tail(audio_path, whisper_end, guard_after_start=None,
                                max_extend_s=0.30, guard_margin_s=0.020,
                                next_word_start=None, next_word_text=""):
    """Issue 226: Cheap local RMS energy tail polish strictly inside the post-word
    guard gap [whisper_end .. guard_after_start - guard_margin_s].

    Whisper remains the sole word-identity authority; this helper ONLY extends
    whisper_end past a trailing low-energy phoneme (e.g. plosive stop-closure +
    release like 'reality' -> '-ty', '-s', '-t', '-k') when audio energy stays
    above noise floor inside the guard gap, then snaps to a nearby zero-crossing.
    Never crosses into guard_after_start. Runs in ~10-15ms (local 0.5s slice).
    Returns (cut_end, moved, note).

    Issue 279: next_word_start/next_word_text carry the episode transcript's
    next word onset (same time base as whisper_end). When no Whisper guard
    exists, the transcript word acts as the guard — the walk can no longer
    extend into the next clip's announcement (tail bleed). When a Whisper
    guard exists, the tighter of the two bounds wins and the note names it.
    """
    import numpy as np
    f_end = float(whisper_end)
    _nxt = None
    if next_word_start is not None:
        try:
            _nxt = float(next_word_start)
        except (TypeError, ValueError):
            _nxt = None
    if guard_after_start is not None:
        hard_limit = float(guard_after_start) - float(guard_margin_s)
        _guard_note = "whisper-guard"
        if _nxt is not None and _nxt - float(guard_margin_s) < hard_limit - 0.001:
            hard_limit = _nxt - float(guard_margin_s)
            _guard_note = "transcript-guard %r (tighter than whisper guard)" % str(next_word_text or "")
    elif _nxt is not None:
        hard_limit = _nxt - float(guard_margin_s)
        _guard_note = "transcript-guard %r (no whisper guard)" % str(next_word_text or "")
    else:
        hard_limit = f_end + float(max_extend_s)
        _guard_note = ""
    search_limit = min(hard_limit, f_end + float(max_extend_s))
    # Issue 279: name the binding guard explicitly (transcript guard only
    # counts when it actually binds the walk, not when it sits far away).
    _guard_binds = bool(_guard_note) and (hard_limit < f_end + float(max_extend_s) - 0.001)
    if search_limit <= f_end + 0.015:
        _note = "guard gap <= 15ms: kept Whisper end"
        if _guard_binds:
            _note += " [%s]" % _guard_note
        return round(f_end, 3), False, _note

    sr = 16000
    pre_s = 0.15
    win_start = max(0.0, f_end - pre_s)
    win_dur = max(0.10, (search_limit + 0.04) - win_start)
    try:
        raw = subprocess.check_output(
            [
                "ffmpeg", "-v", "error",
                "-ss", f"{win_start:.3f}", "-t", f"{win_dur:.3f}",
                "-i", str(audio_path),
                "-ac", "1", "-ar", str(sr), "-f", "f32le", "-",
            ],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        pcm = np.frombuffer(raw, dtype=np.float32)
    except Exception as e:
        return polish_in_gap(audio_path, f_end, f_end, search_limit)

    if len(pcm) < int(0.05 * sr):
        return polish_in_gap(audio_path, f_end, f_end, search_limit)

    hop = int(0.010 * sr)   # 10ms frames
    frame = int(0.020 * sr) # 20ms RMS window
    n_frames = max(1, (len(pcm) - frame) // hop + 1)
    dbs = []
    times = []
    for k in range(n_frames):
        i0 = k * hop
        seg = pcm[i0:i0 + frame]
        rms = float(np.sqrt(np.mean(seg * seg))) if len(seg) else 0.0
        dbs.append(20.0 * np.log10(max(rms, 1e-9)))
        times.append(win_start + (i0 + frame * 0.5) / float(sr))

    pre_dbs = [d for t, d in zip(times, dbs) if (f_end - pre_s) <= t <= f_end]
    post_dbs = [d for t, d in zip(times, dbs) if f_end < t <= search_limit]
    if not post_dbs:
        return round(f_end, 3), False, "no post-word frames: kept Whisper end"

    ref_db = float(np.percentile(pre_dbs, 80)) if pre_dbs else -24.0
    floor_db = float(np.percentile(post_dbs, 15))
    # Threshold catches low-energy trailing phonemes (-33..-44 dB) while ignoring room floor (-50..-65 dB)
    tail_db = max(floor_db + 8.0, ref_db - 24.0)
    tail_db = max(-46.0, min(-28.0, tail_db))

    # Walk forward from f_end; allow a <=50ms plosive stop-closure dip (e.g. /t/ in 'reality')
    # before rejecting sustained silence.
    last_voiced_t = f_end
    silent_run_ms = 0
    max_dip_ms = 50
    for t, d in zip(times, dbs):
        if t < f_end:
            continue
        if t > search_limit:
            break
        if d >= tail_db:
            last_voiced_t = t
            silent_run_ms = 0
        else:
            silent_run_ms += 10
            if silent_run_ms > max_dip_ms:
                break

    if last_voiced_t > f_end + 0.005:
        target_end = min(search_limit, last_voiced_t + 0.030)
        snapped, moved, _ = polish_in_gap(
            audio_path, target_end, target_end, min(search_limit, target_end + 0.025)
        )
        final_end = round(min(search_limit, max(target_end, snapped)), 3)
        _tail_note = (
            f"tail-rms polish +{final_end - f_end:.3f}s (ref={ref_db:.1f}dB, floor={floor_db:.1f}dB, thr={tail_db:.1f}dB)"
        )
        if _guard_binds:
            _tail_note += " [%s]" % _guard_note
        return (final_end, True, _tail_note)

    # Even if no energy extended past f_end, polish cleanly in the gap without clipping
    return polish_in_gap(audio_path, f_end, f_end, search_limit)


CACHE_VERSION = "v5-transcript-tail-guard"
# v5 invalidates every v4 entry on purpose (Issue 279): v4 could extend a
# cut past the fresh end into the next clip's announcement when the Whisper
# context missed the guard word (tail bleed). v4 cache files simply miss
# the v5 key and are recomputed. The Draft clip signature keys on this
# version, so stale -draft.mp4 caches rebuild too.

def _disk_cache_key(audio_path, start, end, model_name, text):
    try:
        st = os.stat(audio_path)
        fingerprint = "%s|%d|%d" % (audio_path, st.st_mtime_ns, st.st_size)
    except OSError:
        fingerprint = str(audio_path)
    raw = "|".join([CACHE_VERSION, fingerprint, "%.3f" % start, "%.3f" % end,
                    model_name, hashlib.sha1(str(text or "").encode("utf-8")).hexdigest()])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _disk_cache_get(key):
    try:
        p = os.path.join(_cache_dir(), key + ".json")
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return None


def _disk_cache_put(key, value):
    try:
        d = _cache_dir()
        with open(os.path.join(d, key + ".json"), "w", encoding="utf-8") as f:
            json.dump(value, f)
        files = sorted((os.path.join(d, f) for f in os.listdir(d)),
                       key=lambda p: os.path.getmtime(p))
        for stale in files[:-CACHE_LIMIT]:
            try:
                os.remove(stale)
            except OSError:
                pass
    except Exception:
        pass


def wordless_gap_has_speech(audio_path, gap_start, gap_end, threshold=0.03):
    """Issue 265: True when [gap_start, gap_end] holds speech-level energy.

    The episode Whisper pass left this stretch wordless; energy decides
    whether it is true silence (safe to cut into) or untranscribed speech
    (cutting here buries an "ina"). Threshold 0.03 RMS sits ~20dB above the
    room-silence floor (~0.001-0.003) and well below word energy (~0.1+).
    Never raises: unreadable audio reads as silence (no pin).
    """
    import numpy as np
    gap_start = float(gap_start)
    gap_end = float(gap_end)
    if gap_end <= gap_start + 0.005:
        return False
    try:
        raw = subprocess.check_output(
            [
                "ffmpeg", "-v", "error",
                "-ss", f"{gap_start:.3f}", "-t", f"{gap_end - gap_start:.3f}",
                "-i", str(audio_path),
                "-ac", "1", "-ar", "16000", "-f", "f32le", "-",
            ],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        pcm = np.frombuffer(raw, dtype=np.float32)
    except Exception:
        return False
    if len(pcm) == 0:
        return False
    return float(np.sqrt(np.mean(pcm * pcm))) >= float(threshold)


def select_next_transcript_word(following_words, after_t):
    """Issue 279: first episode-transcript word starting strictly after
    after_t (episode time). Pure function over [{word, start, ...}].
    Returns (word_text, start) or (None, None)."""
    try:
        aft = float(after_t)
    except (TypeError, ValueError):
        return None, None
    best = None
    for w in following_words or []:
        if not isinstance(w, dict):
            continue
        try:
            ws = float(w.get("start"))
        except (TypeError, ValueError):
            continue
        if ws > aft + 0.001 and (best is None or ws < best[1]):
            best = (str(w.get("word") or ""), ws)
    if best is None:
        return None, None
    return best


def precision_bounds_for_segment(audio_path, stored_start, stored_end, text,
                                 model_name=MODEL_DEFAULT, cache=True,
                                 progress_key=None, following_words=None):
    """Whisper precision bounds for one mux-video speech segment.

    text = authoritative selected words (segment text). Returns a dict:
    stored_start/stored_end, fresh_start/fresh_end (episode-time Whisper
    bounds of first/last selected words), guard_before_end/guard_after_start
    (or None), cut_start/cut_end (gap-polished), delta_start/delta_end,
    confidence, how, warnings. Raises LookupError on ambiguous alignment.
    """
    try:
        s_start, s_end = float(stored_start), float(stored_end)
    except (TypeError, ValueError):
        raise LookupError("unparseable stored bounds %r/%r"
                          % (stored_start, stored_end))
    sel = selected_tokens(text)
    if not sel:
        raise LookupError("empty selected text: nothing to align")
    # Issue 279: episode-transcript words after the segment, for the
    # transcript-guard clamp (tail bleed). Pure selection here; the clamp
    # itself happens in polish_end_for_phoneme_tail per branch below.
    _following = list(following_words or []) if following_words else []

    def _prog(pct, stage):
        if progress_key is not None:
            progress_registry[progress_key] = (pct, stage)

    key = _disk_cache_key(audio_path, s_start, s_end, model_name, text)
    if cache:
        hit = _disk_cache_get(key)
        if hit:
            hit = dict(hit)
            hit["cached"] = True
            return hit
    _prog(5, "extract-context")
    wav, offset = extract_context(audio_path, s_start, s_end)
    try:
        _prog(20, "whisper-transcribe")
        fresh = whisper_words(wav, model_name)
        fresh_ep = [dict(w, start=w["start"] + offset, end=w["end"] + offset)
                    for w in fresh]
        _prog(70, "sequence-align")
        first_i, last_i, conf, how = sequence_align(fresh_ep, sel)
        f_start = float(fresh_ep[first_i]["start"])
        f_end = float(fresh_ep[last_i]["end"])
        g_before = fresh_ep[first_i - 1] if first_i > 0 else None
        g_after = fresh_ep[last_i + 1] if last_i + 1 < len(fresh_ep) else None
        g_before_end = float(g_before["end"]) if g_before else None
        g_after_start = float(g_after["start"]) if g_after else None
        _prog(85, "polish-cut")
        warnings = []
        if g_before_end is not None and g_before_end < f_start:
            cut_start, moved, note = polish_in_gap(
                audio_path, f_start, g_before_end, f_start)
        elif g_before_end is not None:
            # Issue 265: fresh onset touches the guard word, so there is no
            # pre-gap to polish in — and [guard_end .. stored_start] is
            # episode-wordless. If that stretch holds speech energy, the
            # fresh onset is stretched over untranscribed speech ("ina"):
            # pin to the stored bound instead of burying the fragment.
            if (f_start < float(s_start) - 0.005 and wordless_gap_has_speech(
                    audio_path, g_before_end, s_start)):
                cut_start, moved, note = round(float(s_start), 3), False, \
                    ("pinned: fresh onset covers wordless speech "
                     "(guard %r touches onset)" % g_before.get("word"))
                warnings.append(note)
            else:
                cut_start, moved, note = round(f_start, 3), False, \
                    "no pre-gap: kept Whisper onset"
                warnings.append("selected onset touches guard word %r"
                                % g_before.get("word"))
        else:
            lo = max(offset, f_start - 0.5)
            cut_start, moved, note = polish_in_gap(audio_path, f_start, lo, f_start)
            warnings.append("no guard word before selection (context edge)")
        start_note = note
        # Issue 279: episode-transcript next word after the fresh end — the
        # guard against tail bleed when the Whisper context missed the next
        # word (or as a second opinion when it did not).
        _nxt_word, _nxt_start = select_next_transcript_word(_following, f_end)
        _transcript_guard = None
        if _nxt_start is not None:
            _transcript_guard = {"word": _nxt_word, "start": round(_nxt_start, 3)}
        def _polish_end(_guard):
            return polish_end_for_phoneme_tail(
                audio_path, f_end, _guard,
                next_word_start=_nxt_start, next_word_text=_nxt_word or "")
        if g_after_start is not None and f_end < g_after_start:
            cut_end, moved_e, note_e = _polish_end(g_after_start)
        elif g_after_start is not None:
            # Issue 265 symmetric-end analysis: this branch keeps f_end
            # EXACTLY (no movement), so the cut cannot teleport into
            # episode-wordless audio the way the start branch could; the
            # energy-following extension (polish_end_for_phoneme_tail) is
            # hard-bounded by guard_after_start - 20ms ("never crosses").
            # No pin needed here.
            cut_end, moved_e, note_e = round(f_end, 3), False, \
                "no post-gap: kept Whisper end"
            warnings.append("selected end touches guard word %r"
                            % g_after.get("word"))
            if _transcript_guard is not None and _nxt_start < g_after_start - 0.001:
                warnings.append(
                    "transcript next word %r at %.3f precedes whisper guard %r at %.3f "
                    "(cut kept at fresh end; verify guard order)"
                    % (_nxt_word, _nxt_start, g_after.get("word"), g_after_start))
        else:
            cut_end, moved_e, note_e = _polish_end(None)
            warnings.append("no guard word after selection (context edge)")
            if _transcript_guard is not None:
                warnings.append(
                    "transcript-guard %r at %.3f bounds the tail (no whisper guard)"
                    % (_nxt_word, _nxt_start))
        end_note = note_e
        out = {
            "stored_start": s_start, "stored_end": s_end,
            "fresh_start": round(f_start, 3), "fresh_end": round(f_end, 3),
            "guard_before": (g_before.get("word") if g_before else None),
            "guard_before_end": g_before_end,
            "guard_after": (g_after.get("word") if g_after else None),
            "guard_after_start": g_after_start,
            "transcript_guard": _transcript_guard,
            "cut_start": cut_start, "cut_end": cut_end,
            "delta_start": round(f_start - s_start, 3),
            "delta_end": round(f_end - s_end, 3),
            "confidence": conf, "how": how,
            "start_note": start_note, "end_note": end_note,
            "warnings": warnings, "cached": False,
        }
        _prog(100, "done")
        if cache:
            _disk_cache_put(key, out)
        return out
    finally:
        try:
            os.remove(wav)
        except OSError:
            pass


def apply_precision_to_segments(segments, audio_path, texts=None,
                                model_name=MODEL_DEFAULT, cache=True,
                                progress_prefix=None, label="precision",
                                following_words=None):
    """Apply Whisper precision bounds to every audio segment with text.

    segments: plan-style [{"type","start","end","text"...}] (episode time
    base, matching audio_path). texts: optional {seg_index: text} override
    (authoritative selected words) for segments whose own "text" is absent.
    following_words: optional episode-transcript [{word,start,...}] used as
    the transcript-guard against tail bleed (Issue 279); each segment picks
    its own next word. None keeps the pre-279 behavior exactly.
    Returns (adjusted_segments, report_lines, warn_lines). Adjusted segments
    are copies with start/end replaced by gap-polished Whisper bounds.
    Segments without usable text keep stored bounds with a loud warning
    (visible failure, never silent acoustic fallback). Stored input is
    never mutated.
    """
    adjusted, reports, warns = [], [], []
    audio_idx = [i for i, s in enumerate(segments or [])
                 if str(s.get("type") or "") == "audio"]
    for pos, i in enumerate(audio_idx):
        seg = dict(segments[i])
        try:
            s_start = float(seg.get("start"))
            s_end = float(seg.get("end"))
        except (TypeError, ValueError):
            warns.append("%s: seg %d unparseable bounds kept" % (label, i))
            adjusted.append(seg)
            continue
        text = (texts.get(i) if texts and texts.get(i) else seg.get("text")) or ""
        if not selected_tokens(text):
            warns.append("%s: seg %d no selected text: stored bounds kept "
                         "(%.2f-%.2f)" % (label, i, s_start, s_end))
            adjusted.append(seg)
            continue
        pkey = ((progress_prefix or label), i) if progress_prefix else None
        try:
            r = precision_bounds_for_segment(
                audio_path, s_start, s_end, text,
                model_name=model_name, cache=cache, progress_key=pkey,
                following_words=following_words)
        except LookupError as e:
            warns.append("%s: seg %d ALIGNMENT FAILED (%s): stored bounds "
                         "kept (%.2f-%.2f)" % (label, i, e, s_start, s_end))
            adjusted.append(seg)
            continue
        except Exception as e:
            warns.append("%s: seg %d precision error (%s): stored bounds kept"
                         % (label, i, str(e)[:120]))
            adjusted.append(seg)
            continue
        # Deterministic clamp against the neighboring source segment so a
        # fresh bound can never cross into adjacent source audio.
        if pos + 1 < len(audio_idx):
            try:
                nxt = float(segments[audio_idx[pos + 1]].get("start"))
                if r["cut_end"] > nxt - 0.02:
                    r["cut_end"] = round(nxt - 0.02, 3)
                    r["warnings"] = list(r.get("warnings") or []) + \
                        ["clamped to next source start"]
            except (TypeError, ValueError):
                pass
        if r["cut_end"] < r["cut_start"]:
            warns.append("%s: seg %d degenerate precision span: stored "
                         "bounds kept" % (label, i))
            adjusted.append(seg)
            continue
        seg["start"], seg["end"] = r["cut_start"], r["cut_end"]
        try:
            seg["duration"] = round(r["cut_end"] - r["cut_start"], 3)
        except Exception:
            pass
        g = "guard<%s|%s>" % (r["guard_before"], r["guard_after"])
        reports.append(
            "%s: seg %d stored %.2f-%.2f -> whisper %.3f-%.3f "
            "(delta %+0.3f/%+0.3f) cut %.3f-%.3f [%s conf=%s %s | end=%s]%s" % (
                label, i, s_start, s_end, r["fresh_start"], r["fresh_end"],
                r["delta_start"], r["delta_end"], r["cut_start"], r["cut_end"],
                g, r["confidence"], r["how"], r.get("end_note", ""),
                (" cached" if r.get("cached") else "")))
        for w in (r.get("warnings") or []):
            warns.append("%s: seg %d: %s" % (label, i, w))
        adjusted.append(seg)
    # Preserve non-audio segments in place.
    out = [dict(s) for s in (segments or [])]
    for pos, i in enumerate(audio_idx):
        out[i] = adjusted[pos]
    return out, reports, warns
