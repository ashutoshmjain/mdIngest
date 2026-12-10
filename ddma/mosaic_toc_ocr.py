"""Issue 202: TOC titles from Mosaic segment titles via OCR.

The Mosaic run artifact (``{ep}-{clip}-mosaic-{run_id}.mp4``) carries one
persistent segment title per segment in its bottom band. This module extracts
those titles (1 fps bottom-band sampling, Tesseract TSV, hash-dedupe so only
changed frames are OCR'd) and returns chronological (title, first-appearance)
pairs for the TOC design path.

Pure stdlib + PIL + tesseract CLI. No plan reads, no storyboard writes: the
caller (run_curator) resolves the video path and owns the cache. Never
invents titles; returns what is on screen or an empty list with diagnostics.
"""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile

from PIL import Image

# Title search bands, relative to frame height. Mosaic renders the
# persistent segment title low in the frame for some episodes (observed
# centre ~0.77-0.85 of 1080p, ep 252) and high for others (observed
# ~0.07-0.12 of 1080p, ep 253-0). Both bands are scanned; the band with
# more persistent title-grade text wins (bottom wins ties).
BANDS = (
    ("bottom", 0.63, 0.36),
    ("top", 0.01, 0.20),
)
CROP_SCALE = 2
SAMPLE_FPS = 1.0
# A line is title-grade when it is tall on screen and confidently read.
MIN_WORD_HEIGHT = 120  # px in the 2x crop (~60px source, ~5.5% of 1080p)
MAX_WORD_HEIGHT_FRAC = 2.0  # of crop height; net for absurd boxes only
# (Issue 203: tesseract word boxes on glow titles can exceed the crop
# height — observed legit 1.3x on the 432px top-band crop — while real
# garbage like "SIN" at 2.7x still trips it; conf + persistence do the
# rest of the filtering).
MIN_MEAN_CONF = 70.0
MIN_ALPHA_CHARS = 3
MAX_TITLE_CHARS = 120

# Sum-of-absolute-differences on a 16x16 gray thumb above which a frame
# is re-OCR'd. Calibrated against two failure modes: glow shimmer on a
# static title (real video, SAD up to ~240) and same-layout title swaps
# ("Alpha Segment" -> "Beta Segment", SAD 143) that a coarse thumb nearly
# misses. Only truly frozen frames (SAD <= 40) inherit the previous OCR;
# everything else is re-read — re-OCR is cheap (~0.15s on the small band
# crop) and the run-merger below repairs shimmer fragmentation.
FRAME_CHANGE_SAD = 40

# On-screen chrome that is never a segment title (word-boundary match).
_CHROME_WORDS = (
    "graphics", "mosaic", "subscribe", "deepdive", "deep",
    "podcast", "link", "bio", "follow",
)
_CHROME_RE = re.compile(
    r"\b(%s)\b" % "|".join(_CHROME_WORDS), re.IGNORECASE)

_LEAD_NUM_RE = re.compile(
    r"^\s*(?:\d{1,2}\s*[.):\-\xe2\x80\x93\xe2\x80\x94]\s*|#\d+\s+|[\u2022\-\*\u2013\u2014]\s+)")

# Candidate titles ending in one of these are word-by-word build states
# ("Weights are" on the way to the completed title), not segment titles.
_DANGLING_ENDS = frozenset(
    "are is was were be been am the a an of to in on at and or but with "
    "for from by vs as it this that these those".split())

_TESSERACT_DEFAULT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def find_tesseract():
    """Locate the tesseract CLI, or None when unavailable."""
    if os.path.isfile(_TESSERACT_DEFAULT):
        return _TESSERACT_DEFAULT
    found = shutil.which("tesseract")
    if found:
        return found
    return None


def video_duration_sec(video_path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", video_path],
        capture_output=True, text=True, timeout=60,
        encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("ffprobe failed on %s: %s" % (video_path, r.stderr.strip()[:200]))
    return float(r.stdout.strip())


def video_fingerprint(video_path):
    """Stable identity for the OCR cache: sha1 + size."""
    h = hashlib.sha1()
    with open(video_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return {"sha1": h.hexdigest(), "size": os.path.getsize(video_path)}


def sample_band_frames(video_path, outdir, fps=SAMPLE_FPS,
                       y0_frac=0.63, band_frac=0.36, tag="band"):
    """Extract 1 fps band crops (2x). Returns sorted png paths."""
    os.makedirs(outdir, exist_ok=True)
    vf = ("fps=%.1f,crop=iw:ih*%.2f:0:ih*%.2f,scale=iw*%d:ih*%d"
          % (fps, band_frac, y0_frac, CROP_SCALE, CROP_SCALE))
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", video_path, "-vf", vf,
         os.path.join(outdir, "%s%%04d.png" % tag)],
        capture_output=True, text=True, timeout=600,
        encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("ffmpeg band sampling failed: %s" % r.stderr.strip()[:300])
    prefix = tag
    return sorted(os.path.join(outdir, f)
                  for f in os.listdir(outdir)
                  if f.startswith(prefix) and f.endswith(".png"))


def frame_signature(image_path):
    """16x16 gray thumbnail vector for frame-change comparison."""
    im = Image.open(image_path).convert("L").resize((16, 16), Image.BILINEAR)
    return list(im.tobytes())


def _sig_dist(a, b):
    return sum(abs(x - y) for x, y in zip(a, b))


def ocr_tsv_lines(image_path, tesseract):
    """Tesseract TSV words grouped into lines.

    Returns [(text, max_word_height_px, mean_conf)] in reading order.
    Decodes as UTF-8 with replacement: Tesseract emits UTF-8 TSV and the
    Windows console locale (cp1252) would otherwise crash the reader
    thread on non-Latin bytes (Issue 203).
    """
    r = subprocess.run([tesseract, image_path, "stdout", "--psm", "6", "tsv"],
                       capture_output=True, text=True, timeout=120,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("tesseract failed: %s" % r.stderr.strip()[:200])
    lines = {}
    order = []
    crop_h = None
    try:
        crop_h = Image.open(image_path).size[1]
    except Exception:
        crop_h = None
    for row in r.stdout.splitlines()[1:]:
        parts = row.split("\t")
        if len(parts) < 12:
            continue
        try:
            level = int(parts[0])
        except ValueError:
            continue
        if level != 5:
            continue
        word = parts[11].strip()
        if not word:
            continue
        try:
            height = int(parts[8])
            conf = float(parts[10])
        except ValueError:
            continue
        key = (parts[1], parts[2], parts[3], parts[4])
        if key not in lines:
            lines[key] = {"words": [], "heights": [], "confs": []}
            order.append(key)
        lines[key]["words"].append(word)
        lines[key]["heights"].append(height)
        lines[key]["confs"].append(conf)
    out = []
    for key in order:
        g = lines[key]
        text = " ".join(g["words"])
        out.append((text, max(g["heights"]),
                    sum(g["confs"]) / max(1, len(g["confs"]))))
    return out, (crop_h or 0)


def normalize_title(text, crop_h=0):
    """Clean one OCR line into a TOC-grade title, or '' when not credible."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    s = _LEAD_NUM_RE.sub("", s).strip()
    # Drop standalone symbol tokens (diagram glyphs OCR'd beside the title).
    s = " ".join(t for t in s.split() if len(t) > 1 or t.isalnum())
    s = s.strip().rstrip(".!?").strip()
    if not s or len(s) > MAX_TITLE_CHARS:
        return ""
    alpha = sum(c.isalpha() for c in s)
    if alpha < MIN_ALPHA_CHARS:
        return ""
    if _CHROME_RE.search(s):
        return ""
    return s


def _norm_key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _band_candidates(frames, fps, min_persist, progress_cb, tesseract):
    """Run the per-frame OCR + run-tracking pipeline over one band's
    frames. Returns (candidates, ocr_frames, completed_runs,
    persisted_samples, dropped_build_states)."""
    ocr_frames = 0
    runs = {}   # norm_key -> {"title":, "first":, "last":, "count":}
    done = []   # completed runs, in completion order
    prev_sig = None
    prev_texts = []
    total = len(frames)


    def _close_run(key, run):
        # All runs are kept; _merge_runs combines fragments and the
        # min_persist bar applies to the merged result.
        done.append(run)
        if runs.get(key) is run:
            del runs[key]
    for i, fp in enumerate(frames):
        if progress_cb is not None:
            try:
                progress_cb(i + 1, total)
            except Exception:
                pass
        try:
            sig = frame_signature(fp)
        except Exception:
            continue
        if prev_sig is not None and _sig_dist(sig, prev_sig) <= FRAME_CHANGE_SAD:
            texts = prev_texts
        else:
            try:
                raw_lines, crop_h = ocr_tsv_lines(fp, tesseract)
            except Exception:
                raw_lines, crop_h = [], 0
            ocr_frames += 1
            max_h = MAX_WORD_HEIGHT_FRAC * (crop_h or 1)
            texts = []
            for text, height, conf in raw_lines:
                if height < MIN_WORD_HEIGHT or height > max_h:
                    continue
                if conf < MIN_MEAN_CONF:
                    continue
                norm = normalize_title(text, crop_h)
                if norm:
                    texts.append(norm)
            prev_texts = texts
        prev_sig = sig
        t_sec = round(i / float(fps or 1.0), 2)
        for norm in texts:
            key = _norm_key(norm)
            r = runs.get(key)
            if r is None or t_sec - r["last"] > (1.5 / float(fps or 1.0)):
                # New run (the old one, if any, just ended).
                if r is not None:
                    _close_run(key, r)
                runs[key] = {"title": norm, "first": t_sec, "last": t_sec,
                             "count": 1}
            else:
                r["last"] = t_sec
                r["count"] += 1
    for key, r in list(runs.items()):
        _close_run(key, r)
    merged_runs = _merge_runs(done)
    cands = [{"title": r["title"], "at": r["first"], "count": r["count"]}
             for r in merged_runs if r["count"] >= min_persist]
    cands.sort(key=lambda c: c["at"])
    # Drop word-by-word build states (dangling endings), keeping at least 2.
    full = [c for c in cands
            if (c["title"].split() or [""])[-1].lower() not in _DANGLING_ENDS]
    dropped_build_states = []
    if len(full) >= 2:
        dropped_build_states = [c["title"] for c in cands if c not in full]
        cands = full
    # Near-duplicate merge: same letters/digits ignoring punctuation/space
    # (e.g. "Inference.Barrier" vs "Inference Barrier") keeps first look.
    merged = []
    seen_keys = set()
    for c in cands:
        k = _norm_key(c["title"])
        if k in seen_keys:
            continue
        seen_keys.add(k)
        merged.append({"title": c["title"], "at": c["at"]})
    persisted = sum(r["count"] for r in merged_runs if r["count"] >= min_persist)
    return merged, ocr_frames, len(done), persisted, dropped_build_states


def extract_segment_titles(video_path, fps=SAMPLE_FPS, min_persist=3,
                           progress_cb=None, tesseract=None,
                           workdir=None, bands=None):
    """OCR the run artifact's title bands into [title, first_seen_sec].

    Mosaic places the persistent segment title low in the frame for some
    episodes and high for others, so every band in ``bands`` (default
    BANDS: bottom + top) is scanned and the band with the most persistent
    title-grade text wins (bottom wins ties). Returns {"titles": [...],
    "diag": {...}}; never raises for empty results (empty titles + diag
    reason instead).
    """
    tesseract = tesseract or find_tesseract()
    if not tesseract:
        return {"titles": [], "diag": {"ok": False,
                                      "reason": "tesseract-unavailable"}}
    if not os.path.isfile(video_path):
        return {"titles": [], "diag": {"ok": False,
                                      "reason": "run-file-missing"}}
    bands = list(bands) if bands else list(BANDS)
    tmp = workdir or tempfile.mkdtemp(prefix="toc_ocr_")
    best = None  # (n_cands, persisted, band_name, titles, diag)
    band_diags = {}
    for band_name, y0_frac, band_frac in bands:
        band_dir = os.path.join(tmp, "band_" + str(band_name))
        try:
            frames = sample_band_frames(video_path, band_dir, fps=fps,
                                        y0_frac=y0_frac, band_frac=band_frac,
                                        tag="f")
        except Exception as e:
            band_diags[str(band_name)] = {
                "error": "sampling-failed: %s" % str(e)[:160]}
            continue
        if not frames:
            band_diags[str(band_name)] = {"error": "no-frames-sampled"}
            continue
        titles, ocr_frames, completed, persisted, dropped = _band_candidates(
            frames, fps, min_persist, progress_cb, tesseract)
        band_diags[str(band_name)] = {
            "frames": len(frames), "ocr_frames": ocr_frames,
            "completed_runs": completed, "candidates": len(titles),
            "persisted": persisted, "dropped_build_states": dropped}
        score = (len(titles), persisted)
        if best is None or score > best[0]:
            best = (score, str(band_name), titles)
    if best is None:
        return {"titles": [], "diag": {"ok": False,
                                      "reason": "sampling-failed: all bands",
                                      "bands": band_diags}}
    titles = best[2]
    diag = {"ok": True, "band": best[1], "bands": band_diags,
            "frames": sum(b.get("frames", 0) for b in band_diags.values()
                          if isinstance(b, dict)),
            "ocr_frames": sum(b.get("ocr_frames", 0) for b in band_diags.values()
                              if isinstance(b, dict)),
            "candidates": len(titles)}
    return {"titles": titles, "diag": diag}


def _merge_runs(done, gap_sec=3.0, family_sec=5.0):
    """Combine run fragments split by OCR shimmer.

    Gap pass: same normalized text reappearing within ``gap_sec`` is one
    run (tolerates isolated empty/misread samples). Family pass: a later
    run whose title extends an earlier one word-by-word (or vice versa)
    within ``family_sec`` is the same segment building on screen; the
    survivor keeps the longest title and the earliest first-appearance.
    """
    items = sorted(done, key=lambda r: (r["first"], r["last"]))
    # Family pass first (different keys).
    fam = []
    for r in items:
        placed = False
        for s in fam:
            if r["first"] - s["last"] > family_sec:
                continue
            a, b = s["title"], r["title"]
            if (b.startswith(a + " ") or a.startswith(b + " ")):
                if len(b) > len(a):
                    s["title"] = b
                s["last"] = max(s["last"], r["last"])
                s["count"] = s["count"] + r["count"]
                placed = True
                break
        if not placed:
            fam.append(dict(r))
    # Gap pass (same title).
    fam.sort(key=lambda r: (r["title"], r["first"]))
    out = []
    for r in fam:
        if (out and out[-1]["title"] == r["title"]
                and r["first"] - out[-1]["last"] <= gap_sec):
            out[-1]["last"] = max(out[-1]["last"], r["last"])
            out[-1]["count"] = out[-1]["count"] + r["count"]
        else:
            out.append(dict(r))
    return out


def select_outline(cands, max_items=6):
    """Chronological items, max ``max_items``; when over, pick evenly across
    the full clip including first and last."""
    items = [{"title": str(c.get("title") or "").strip(),
              "at": float(c.get("at") or 0.0)}
             for c in (cands or []) if str(c.get("title") or "").strip()]
    items.sort(key=lambda c: c["at"])
    n = len(items)
    if n <= max_items:
        return items
    idx = sorted(set(round(i * (n - 1) / float(max_items - 1))
                     for i in range(max_items)))
    return [items[j] for j in idx]


def cache_entry_matches(cache, run_id, fingerprint):
    """True when a stored toc_ocr cache covers this exact run file."""
    if not isinstance(cache, dict):
        return False
    fp = fingerprint or {}
    return (str(cache.get("mosaic_run_id") or "") == str(run_id or "")
            and str(cache.get("video_sha1") or "") == str(fp.get("sha1") or "")
            and int(cache.get("video_size") or 0) == int(fp.get("size") or 0))


def make_cache_entry(run_id, fingerprint, selected, band=None):
    import datetime
    return {"mosaic_run_id": str(run_id or ""),
            "video_sha1": str((fingerprint or {}).get("sha1") or ""),
            "video_size": int((fingerprint or {}).get("size") or 0),
            "band": str(band or ""),
            "titles": [{"title": s["title"], "at": s["at"]} for s in selected],
            "extracted_at": datetime.datetime.now().isoformat(timespec="seconds")}
