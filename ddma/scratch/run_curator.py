import os
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DDMA_DIR = SCRIPT_DIR.parent
os.chdir(DDMA_DIR)

os.makedirs("clips", exist_ok=True)
os.makedirs("previews", exist_ok=True)


def _curator_code_sha():
    """Issue 288: the git sha this curator server was started from.

    A publish served by a stale server (code predating the manifest
    atomicity fixes) is indistinguishable in the commit shape from a
    current-code publish — this stamp in every publish response makes
    the serving code version visible for exactly that diagnosis.
    Best-effort: "unknown" when git is unavailable.
    """
    try:
        import subprocess as _sp
        r = _sp.run(["git", "rev-parse", "--short", "HEAD"],
                    cwd=str(DDMA_DIR.parent), capture_output=True,
                    text=True, timeout=15)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except Exception:
        pass
    return "unknown"


CURATOR_CODE_SHA = _curator_code_sha()

def smart_format_transcript_py(raw_text):
    if not raw_text:
        return ""
    text = raw_text.strip()
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\s+([,.:;?!])', r'\1', text)
    text = re.sub(r'([,.:;?!])(?=[^\s\d])', r'\1 ', text)
    text = re.sub(r'\bi\b', 'I', text)
    text = re.sub(r'\bi\'m\b', "I'm", text, flags=re.IGNORECASE)
    text = re.sub(r'\bi\'ve\b', "I've", text, flags=re.IGNORECASE)
    text = re.sub(r'\bi\'ll\b', "I'll", text, flags=re.IGNORECASE)
    text = re.sub(r'\bi\'d\b', "I'd", text, flags=re.IGNORECASE)
    if text:
        text = text[0].upper() + text[1:]
    text = re.sub(r'([.!?]\s+)([a-z])', lambda m: m.group(1) + m.group(2).upper(), text)
    
    sentence_regex = re.compile(r'[^.!?]+[.!?]+(?:\s+|$)')
    sentences = sentence_regex.findall(text)
    if not sentences:
        sentences = [text]
    
    paragraphs = []
    current_para = []
    for idx, s in enumerate(sentences):
        s_clean = s.strip()
        current_para.append(s_clean)
        is_transition = bool(re.match(r'^(However|Moreover|Furthermore|In addition|Therefore|Clinically|When|So|Now|And|In fact|Specifically|That said|Interestingly|If |By the time|This is )', s_clean, re.IGNORECASE))
        if len(current_para) >= 3 or (len(current_para) >= 2 and is_transition and idx > 0) or idx == len(sentences) - 1:
            paragraphs.append(' '.join(current_para))
            current_para = []
    if current_para:
        paragraphs.append(' '.join(current_para))
    return '\n\n'.join(paragraphs)

import http.server
import socketserver
import webbrowser
import threading
import time
import sys
import os
from pathlib import Path
import re
import json
import shutil
import shlex
import subprocess
import requests
from urllib.parse import urlparse, parse_qs

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

try:
    import google.generativeai as genai
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False

def configure_gemini(api_key=None):
    if not HAS_GENAI:
        return False
    creds_path = "gemini-creds.json"
    if os.path.exists(creds_path):
        try:
            from google.oauth2 import service_account
            creds = service_account.Credentials.from_service_account_file(creds_path)
            genai.configure(credentials=creds)
            print("[Gemini] Configured successfully using service account JSON credentials.")
            return True
        except Exception as e:
            print(f"[Gemini] Warning: Failed to load service account credentials: {e}")
            
    if api_key:
        genai.configure(api_key=api_key)
        return True
# RLock (not Lock): hub-shadow job reconciliation resolves the hub
# through safe_load_json, which takes this same lock -- a plain Lock
# would self-deadlock when load/save run under it (e.g.
# update_mosaic_job_state). Cross-thread exclusion is unchanged.
plan_file_lock = threading.RLock()

def safe_load_json(file_path, retries=10, delay=0.05):
    if not os.path.exists(file_path):
        return None
    for i in range(retries):
        try:
            with plan_file_lock:
                if os.path.exists(file_path):
                    with open(file_path, "r", encoding="utf-8") as f:
                        return json.load(f)
        except (PermissionError, json.JSONDecodeError, OSError):
            time.sleep(delay)
    try:
        with plan_file_lock:
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            return None
    except Exception as e:
        print(f"ERROR: safe_load_json: {file_path} unreadable after {retries} retries ({e}) -- raising.")
        raise RuntimeError(f"Unreadable JSON {file_path}: {e}") from e
    return None

def _ddma_python():
    """Return a Python executable capable of running ddma.py (requires typer).

    Issues 186/187: Delegates to shared ddma/venv_python.py so Cutroom, Beats,
    Manim, and Cockpit all use the same venv-aware interpreter resolution.
    """
    ddma_dir = str(Path(__file__).resolve().parent.parent)
    if ddma_dir not in sys.path:
        sys.path.insert(0, ddma_dir)
    try:
        from venv_python import resolve_python
        return resolve_python(("typer",), anchor=__file__)
    except Exception:
        return sys.executable


def load_settings():
    # Vault first; the local file is only a fallback when the vault is unreachable.
    # Env vars still win over everything (see below).
    vault_path = vault_settings_path()
    if os.path.exists(vault_path):
        try:
            s = safe_load_json(vault_path)
        except Exception as e:
            print(f"ERROR: vault settings.json at {vault_path} is corrupt ({e}) -- refusing to run on empty settings.")
            raise
        settings = s if isinstance(s, dict) else {}
    else:
        print(f"WARNING: vault settings.json not found at {vault_path} (dd_hub unreachable?) -- falling back to local settings.json.")
        try:
            s = safe_load_json("settings.json")
        except Exception as e:
            print(f"ERROR: local settings.json is corrupt ({e}) -- refusing to run on empty settings.")
            raise
        settings = s if isinstance(s, dict) else {}
    if os.environ.get("GEMINI_API_KEY"):
        settings["gemini_api_key"] = os.environ.get("GEMINI_API_KEY")
    if os.environ.get("MOSAIC_API_KEY"):
        settings["mosaic_api_key"] = os.environ.get("MOSAIC_API_KEY")
    return settings


def _hub_selection():
    """Saved workspace selection: (path, source).

    Source is "selection" (ingest/settings.json, the file the Workspace UI
    writes) or "legacy" (the CWD settings.json -- ddma/settings.json when
    launched with cwd=ddma). A saved path that does not exist on this
    machine is skipped. Returns (None, "") when nothing usable is saved.
    """
    try:
        _ingest_settings = os.path.abspath(os.path.join(str(DDMA_DIR), "..", "ingest", "settings.json"))
        si = safe_load_json(_ingest_settings)
        if isinstance(si, dict):
            cfgi = si.get("dd_hub_root")
            if cfgi and os.path.exists(cfgi):
                return (cfgi, "selection")
    except Exception:
        pass
    try:
        s = safe_load_json("settings.json")
        if isinstance(s, dict):
            cfg = s.get("dd_hub_root")
            if cfg and os.path.exists(cfg):
                return (cfg, "legacy")
    except Exception:
        pass
    return (None, "")


def _reconcile_hub_env(winner, source):
    """Repair the process env so spawned children (ddma.py workers, ffmpeg)
    inherit the resolved hub. Warns once per distinct stale value naming
    both paths; never edits shell rc files. Returns the ignored stale env
    value ("" when none).
    """
    ignored = ""
    try:
        env = (os.environ.get("DD_HUB_ROOT") or "").strip()
    except Exception:
        env = ""
    if not winner:
        return ""
    if env and env != winner:
        ignored = env
        try:
            if os.environ.get("_DD_HUB_STALE_WARNED_FOR") != env:
                print(f"WARNING: DD_HUB_ROOT env '{env}' differs from saved workspace "
                      f"{source} '{winner}' -- saved selection wins; process env repaired "
                      f"so child processes inherit the selection (no shell change made).",
                      flush=True)
                os.environ["_DD_HUB_STALE_WARNED_FOR"] = env
        except Exception:
            pass
    try:
        if os.environ.get("DD_HUB_ROOT") != winner:
            os.environ["DD_HUB_ROOT"] = winner
    except Exception:
        pass
    return ignored


def resolve_dd_hub_root():
    """Single shared resolution: saved workspace selection
    (ingest/settings.json) > legacy local settings.json dd_hub_root >
    DD_HUB_ROOT env seed -> candidates -> default with a LOUD warning.
    A differing env never silently wins (repaired in-process, loud warning).
    (Intentional duplicate of the resolver in ddma.py and ingest/server.py; keep the three in sync.)"""
    sel, source = _hub_selection()
    if sel:
        _reconcile_hub_env(sel, source)
        return sel
    e = os.environ.get("DD_HUB_ROOT")
    if e and os.path.exists(e):
        return e
    for cand in ["/workspace/dd_hub"]:
        try:
            if os.path.exists(cand):
                return cand
        except Exception:
            pass
    local_default = str(DDMA_DIR.parent / "dd_hub")
    print(f"WARNING: DD_HUB_ROOT is unset and no dd_hub directory exists at any known location -- defaulting to plain local folder {local_default} (set DD_HUB_ROOT to your workspace to override). Vault/plan reads may fail and hub syncs will be skipped until the folder exists.")
    return local_default


def vault_settings_path():
    return os.path.join(resolve_dd_hub_root(), "vault", "settings.json")

PORT = 8000

# Global tracker for background Mosaic runs
# Keys: (project_id, clip_num), Values: {"status": ..., "progress": ..., "error": ..., "run_id": ...}
mosaic_runs = {}
infographic_runs = {}


def _file_sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _probe_video_durations(path: str) -> tuple[float | None, float | None]:
    """Returns (container_duration, video_stream_duration) in seconds via ffprobe."""
    c_dur = None
    v_dur = None
    try:
        p1 = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=15
        )
        if p1.returncode == 0 and p1.stdout.strip():
            c_dur = float(p1.stdout.strip().splitlines()[0])
    except Exception:
        pass
    try:
        p2 = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True, timeout=15
        )
        if p2.returncode == 0 and p2.stdout.strip():
            val = p2.stdout.strip().splitlines()[0]
            if val != "N/A":
                v_dur = float(val)
    except Exception:
        pass
    return c_dur, v_dur


def _sample_gray_frames(path: str, w: int = 160, h: int = 284, fps: int = 2, max_frames: int = 20) -> list[bytes]:
    """Samples raw 8-bit grayscale frames from video using ffmpeg (no brightness threshold)."""
    cmd = [
        "ffmpeg", "-v", "error", "-i", path,
        "-vf", f"fps={fps},scale={w}:{h},format=gray",
        "-frames:v", str(max_frames),
        "-f", "rawvideo", "-pix_fmt", "gray", "-"
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=20)
    if res.returncode != 0 or not res.stdout:
        return []
    frame_size = w * h
    raw = res.stdout
    return [raw[i:i + frame_size] for i in range(0, len(raw) - frame_size + 1, frame_size)]


def verify_publish_clip_gate(resolved_file: str, local_master: str | None = None, draft_baseline: str | None = None) -> tuple[bool, str, dict]:
    """
    Spec G Phase 2 publish gate:
    1. Logs container vs video-stream duration diagnostic (warns on disagreement, never refuses on it).
    2. Verifies resolved_file agrees with local_master (size, duration, sha256) if both exist.
    3. Compares resolved_file structurally against draft_baseline (or spatial edge + temporal structure
       if no baseline file exists) — never using an absolute brightness threshold.
    """
    info = {"resolved_file": resolved_file}
    if not resolved_file or not os.path.exists(resolved_file):
        return False, f"Resolved file does not exist: {resolved_file}", info

    c_dur, v_dur = _probe_video_durations(resolved_file)
    info["container_duration"] = c_dur
    info["video_stream_duration"] = v_dur
    print(f"[publish-gate] {resolved_file}: container_dur={c_dur}s, video_stream_dur={v_dur}s")
    if c_dur is not None and v_dur is not None and abs(c_dur - v_dur) > 0.5:
        print(f"[publish-gate] WARNING: duration disagreement for {resolved_file}: container={c_dur:.3f}s vs video_stream={v_dur:.3f}s")
        info["duration_warning"] = f"container={c_dur:.3f}s vs video_stream={v_dur:.3f}s"

    res_hash = _file_sha256(resolved_file)
    res_size = os.path.getsize(resolved_file)
    info["sha256"] = res_hash
    info["size"] = res_size

    if local_master and os.path.exists(local_master) and os.path.abspath(resolved_file) != os.path.abspath(local_master):
        m_hash = _file_sha256(local_master)
        m_size = os.path.getsize(local_master)
        m_cdur, _ = _probe_video_durations(local_master)
        dur_diff = (c_dur is not None and m_cdur is not None and abs(c_dur - m_cdur) > 0.5)
        if res_hash != m_hash or res_size != m_size or dur_diff:
            msg = (
                f"Resolved file ({resolved_file}, size={res_size}, dur={c_dur}, sha256={res_hash[:12]}) "
                f"disagrees with verified local master ({local_master}, size={m_size}, dur={m_cdur}, sha256={m_hash[:12]}) — refusing to publish."
            )
            print(f"[publish-gate] MISMATCH: {msg}")
            return False, msg, info

    if draft_baseline and os.path.exists(draft_baseline):
        draft_hash = _file_sha256(draft_baseline)
        if res_hash == draft_hash:
            return False, "the file to publish matches the black-canvas draft — no infographic/render content detected", info
        f_res = _sample_gray_frames(resolved_file)
        f_drf = _sample_gray_frames(draft_baseline)
        if f_res and f_drf:
            diff_pixels = 0
            for fr, fd in zip(f_res, f_drf):
                for a, b in zip(fr, fd):
                    if abs(a - b) > 15:
                        diff_pixels += 1
            info["draft_diff_pixels"] = diff_pixels
            if diff_pixels == 0:
                return False, "the file to publish matches the black-canvas draft — no infographic/render content detected", info
    else:
        f_res = _sample_gray_frames(resolved_file)
        if f_res:
            w, h = 160, 284
            edge_pixels = 0
            temporal_diff = 0
            for idx, fr in enumerate(f_res):
                for y in range(0, h - 1, 2):
                    row = y * w
                    for x in range(0, w - 1, 2):
                        p = fr[row + x]
                        if abs(p - fr[row + x + 1]) > 15 or abs(p - fr[row + w + x]) > 15:
                            edge_pixels += 1
                if idx > 0:
                    prev = f_res[idx - 1]
                    for k in range(0, len(fr), 4):
                        if abs(fr[k] - prev[k]) > 15:
                            temporal_diff += 1
            info["edge_pixels"] = edge_pixels
            info["temporal_diff"] = temporal_diff
            if edge_pixels == 0 and temporal_diff == 0:
                return False, "the file to publish matches the black-canvas draft — no infographic/render content detected", info

    return True, "ok", info

def safe_save_json(file_path, data):
    with plan_file_lock:
        temp_path = f"{file_path}.tmp.{os.getpid()}.{threading.get_ident()}"
        os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
        os.replace(temp_path, file_path)


def _preserve_number_types(new_obj, old_obj):
    """Preserve int vs whole-number float representation from old_obj so JS JSON.stringify
    round-trips (0.0 -> 0) do not produce spurious diffs on unedited plan fields (O3)."""
    if isinstance(new_obj, dict) and isinstance(old_obj, dict):
        return {
            k: (_preserve_number_types(v, old_obj[k]) if k in old_obj else v)
            for k, v in new_obj.items()
        }
    if isinstance(new_obj, list) and isinstance(old_obj, list):
        return [
            _preserve_number_types(v, old_obj[i]) if i < len(old_obj) else v
            for i, v in enumerate(new_obj)
        ]
    if (
        isinstance(new_obj, (int, float))
        and not isinstance(new_obj, bool)
        and isinstance(old_obj, (int, float))
        and not isinstance(old_obj, bool)
        and new_obj == old_obj
    ):
        return old_obj
    return new_obj

def notify_failure(workflow, step, error):
    """Failure notification for the pipeline workflows (TRIGGER_CONTRACT.md section 4).

    Prints a timestamped NOTIFY line naming workflow/step/error to the server log
    AND appends it to dd_hub/logs/notifications.log (local logs/ fallback when the
    hub is unreachable). This is alongside -- never instead of -- the telemetry log.
    """
    import datetime as _dt2
    line = f"{_dt2.datetime.now().isoformat(timespec='seconds')} NOTIFY {workflow} step={step} error={error}"
    print(line, flush=True)
    try:
        hub = resolve_dd_hub_root()
        logdir = os.path.join(hub, "logs")
        os.makedirs(logdir, exist_ok=True)
        with open(os.path.join(logdir, "notifications.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        try:
            os.makedirs("logs", exist_ok=True)
            with open(os.path.join("logs", "notifications.log"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception as e2:
            print(f"WARNING: notify_failure could not persist notification: {e2}")
    return line

# ---- Phase 2: dd_hub as the PRIMARY plan store (local disk is a CACHE only) ----
PLAN_META_FILENAME = "plan.meta.json"

# episode -> hub plan_rev seen by the last load_plan() in this process.
# save_plan() refuses the write when the hub sidecar moved past this revision.
_plan_rev_cache = {}

def _episode_from_project_id(project_id):
    m = re.search(r"\d+", str(project_id))
    return m.group(0) if m else None

def _hub_plan_paths(ep):
    """(hub plan path, hub meta path), or (None, None) when dd_hub is unreachable."""
    if not ep:
        return (None, None)
    hub_root = resolve_dd_hub_root()
    try:
        if not os.path.exists(hub_root):
            return (None, None)
    except Exception:
        return (None, None)
    hub_plan = os.path.join(hub_root, "episodes", str(ep), "plan.json")
    hub_meta = os.path.join(hub_root, "episodes", str(ep), PLAN_META_FILENAME)
    return (hub_plan, hub_meta)

def _read_plan_meta(meta_path):
    try:
        if meta_path and os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                d = json.load(f)
                if isinstance(d, dict):
                    return d
    except Exception:
        pass
    return {}

def load_plan(project_id, writer="curator"):
    """Read the plan from dd_hub FIRST; the local copy is a CACHE only.

    Returns the clip list (possibly []). When dd_hub is unreachable the local
    cache is read with a VISIBLE warning -- never silently treated as current.
    """
    ep = _episode_from_project_id(project_id)
    local_plan = os.path.join("projects", project_id, "plan.json")
    hub_plan, hub_meta = _hub_plan_paths(ep)
    if hub_plan and os.path.exists(hub_plan):
        try:
            data = safe_load_json(hub_plan)
        except Exception as e:
            print(f"WARNING: hub plan at {hub_plan} raised {e} -- falling back to local cache (may be stale).")
            data = None
        if isinstance(data, list):
            meta = _read_plan_meta(hub_meta)
            try:
                _plan_rev_cache[str(ep)] = int(meta.get("plan_rev", 0))
            except Exception:
                _plan_rev_cache[str(ep)] = 0
            try:
                safe_save_json(local_plan, data)
            except Exception as ce:
                print(f"WARNING: could not refresh local plan cache {local_plan}: {ce}")
            return data
        print(f"WARNING: hub plan at {hub_plan} is unreadable -- falling back to local cache (may be stale).")
    else:
        print(f"WARNING: dd_hub plan not reachable for episode {ep} ({hub_plan}) -- reading LOCAL CACHE {local_plan} (may be stale).")
    try:
        data = safe_load_json(local_plan)
    except Exception as e:
        print(f"WARNING: local plan cache at {local_plan} unreadable ({e}) -- returning empty plan.")
        return []
    if isinstance(data, list):
        meta = _read_plan_meta(os.path.join("projects", project_id, PLAN_META_FILENAME))
        try:
            _plan_rev_cache[str(ep)] = int(meta.get("plan_rev", 0))
        except Exception:
            _plan_rev_cache[str(ep)] = 0
        return data
    return []

def get_clip_captions(project_id, clip_num):
    """Authoritative SAVED caption chunks for one clip (Issue 196).

    Reads the plan via load_plan (hub-first — the same source a Save
    writes), never browser state. Returns the full chunk list plus the
    count/coverage the dialog and its Save guard verify against. Raises
    LookupError for an unknown clip (refuse, never substitute).
    """
    plan = load_plan(project_id, writer="curator")
    clips = plan if isinstance(plan, list) else (plan.get("clips", [])
                                                 if isinstance(plan, dict)
                                                 else [])
    t_clip = next((c for c in (clips or [])
                   if str(c.get("num")) == str(clip_num)), None)
    if t_clip is None:
        raise LookupError(
            "clip %s not found in %s (refused, never substituted)"
            % (clip_num, project_id))
    raw = t_clip.get("caption_chunks") or []
    chunks = []
    for ch in raw:
        try:
            chunks.append({"start": float(ch.get("start", 0.0)),
                           "end": float(ch.get("end", 0.0)),
                           "text": str(ch.get("text", ""))})
        except Exception:
            continue
    ends = [c["end"] for c in chunks]
    starts = [c["start"] for c in chunks]
    try:
        clip_start = float(t_clip.get("source_start", starts[0] if starts
                                     else 0.0))
    except Exception:
        clip_start = 0.0
    try:
        clip_end = float(t_clip.get("source_end", ends[-1] if ends
                                   else clip_start))
    except Exception:
        clip_end = ends[-1] if ends else clip_start
    return {"clip_num": t_clip.get("num"), "caption_chunks": chunks,
            "count": len(chunks),
            "first_start": starts[0] if starts else 0.0,
            "last_end": ends[-1] if ends else 0.0,
            "clip_start": clip_start, "clip_end": clip_end}


def preview_clip_captions(project_id, clip_num):
    """Generated (UNSAVED) caption preview for one clip (Issue 198).

    Runs the same chunker/timing the compile step uses
    (generate_clip_captions over transcription.json-mapped words) on a
    COPY of the clip. Never writes the plan, never mutates saved state,
    never transcribes (no_transcribe=True). Raises LookupError for an
    unknown clip (refuse, never substitute). Returns {"preview": False,
    ...} when no caption words are available — the dialog then shows
    blank + disabled (mandatory fallback).
    """
    import copy
    plan = load_plan(project_id, writer="curator")
    clips = plan if isinstance(plan, list) else (plan.get("clips", [])
                                                 if isinstance(plan, dict)
                                                 else [])
    t_clip = next((c for c in (clips or [])
                   if str(c.get("num")) == str(clip_num)), None)
    if t_clip is None:
        raise LookupError(
            "clip %s not found in %s (refused, never substituted)"
            % (clip_num, project_id))
    if t_clip.get("caption_chunks"):
        return {"preview": False,
                "reason": "clip already has saved captions",
                "clip_num": t_clip.get("num"),
                "caption_chunks": [], "count": 0}
    clip = copy.deepcopy(t_clip)
    plan_data = plan if isinstance(plan, list) else []
    sorted_clips = sorted(plan_data, key=lambda x: x.get("num", 0))
    is_last = (sorted_clips[-1].get("num") == clip.get("num")) if sorted_clips else False
    body_dur = 0.0
    segs = clip.get("segments", [])
    if segs:
        for idx_s, s_obj in enumerate(segs):
            body_dur += float(s_obj.get("duration", 0.0))
            if idx_s < len(segs) - 1:
                body_dur -= float(s_obj.get("crossfade", 0.0))
    else:
        body_dur = max(0.0, float(clip.get("end", 0.0)) - float(clip.get("start", 0.0)))
    plan_path = os.path.join("projects", project_id, "plan.json")
    if not os.path.exists(plan_path):
        plan_path = "plan.json"
    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())
    import ddma as ddma_mod
    chunks = ddma_mod.generate_clip_captions(
        clip,
        plan_file=plan_path,
        audio_path=None,
        intro_offset=1.5,
        body_duration=body_dur,
        has_outro=(not is_last),
        force_whisper=False,
        force_realign=False,
        no_transcribe=True,
    ) or []
    out = []
    for ch in chunks:
        try:
            out.append({"start": float(ch.get("start", 0.0)),
                        "end": float(ch.get("end", 0.0)),
                        "text": str(ch.get("text", ""))})
        except Exception:
            continue
    if not out:
        return {"preview": False,
                "reason": "no caption words available (no transcription mapping) — captions are generated at compile",
                "clip_num": clip.get("num"),
                "caption_chunks": [], "count": 0}
    ends = [c["end"] for c in out]
    starts = [c["start"] for c in out]
    return {"preview": True, "clip_num": clip.get("num"),
            "caption_chunks": out, "count": len(out),
            "first_start": starts[0], "last_end": ends[-1],
            "note": "generated preview, not saved"}


def resolve_segment_end_for_preview(project_id, clip_num, start, end):
    """Shared precision bounds for the transcript preview (Issue 208).

    Whisper precision alignment (same authority as the mux-video cut and
    Draft paths); never triggers work. clip_num may be None/"" (then the
    clip is matched by its stored episode-time [start, end] range).
    Returns {"stored_start","stored_end","precision_start","precision_end",
    "resolved_end" (= precision_end, legacy key), "reports","warning",
    "delta_start","delta_end","confidence"}. Raises on unusable input
    (refuse, never substitute).
    """
    import whisper_precision as _wp
    try:
        start = float(start)
        end = float(end)
    except (TypeError, ValueError):
        raise Exception("start/end must be numbers")
    if not project_id:
        raise Exception("Missing id parameter")
    plan = load_plan(project_id) or []
    clip = {}
    if clip_num is not None and str(clip_num).strip() != "":
        clip = next((c for c in plan
                     if str(c.get("num")) == str(clip_num)), None) or {}
        if not clip:
            raise Exception("clip %s not found in %s" % (clip_num, project_id))
    else:
        # match the audio segment holding [start, end] anywhere in the
        # plan (episode-time ranges do not collide).
        for _c in plan:
            for _s in (_c.get("segments") or []):
                if str(_s.get("type") or "") != "audio":
                    continue
                try:
                    _ss = float(_s.get("start"))
                    _se = float(_s.get("end"))
                except (TypeError, ValueError):
                    continue
                if abs(_ss - start) < 0.05 and abs(_se - end) < 0.5:
                    clip = _c
                    break
            if clip:
                break
        if not clip:
            raise Exception("no plan segment matches %.2f-%.2f" % (start, end))
    # match the specific audio segment for its authoritative text
    seg = None
    for _s in (clip.get("segments") or []):
        if str(_s.get("type") or "") != "audio":
            continue
        try:
            _ss = float(_s.get("start"))
            _se = float(_s.get("end"))
        except (TypeError, ValueError):
            continue
        if abs(_ss - start) < 0.05 and abs(_se - end) < 0.5:
            seg = _s
            break
    text = ((seg or {}).get("text") or "").strip()
    # resolve against the canonical project audio (episode time base,
    # same as the segments). No work is triggered. Hub-first for hub-only episodes.
    _audio = None
    try:
        _pdir = os.path.join("projects", project_id)
        _info = {}
        _info_p = os.path.join(_pdir, "project_info.json")
        if os.path.exists(_info_p):
            with open(_info_p, "r", encoding="utf-8") as _pf:
                _info = json.load(_pf)
        else:
            _ep_n = str(project_id).replace("episode_", "")
            _info = _hub_project_info_readonly(_ep_n) or {}
        _audio = get_project_canonical_audio_path(_pdir, project_id, _info)
        if _audio and not os.path.exists(_audio):
            _audio = None
        if not _audio:
            _audio = _resolve_hub_audio_readonly(str(project_id).replace("episode_", ""))
    except Exception:
        _audio = None
    if not text:
        return {"stored_start": start, "stored_end": end,
                "precision_start": round(start, 3),
                "precision_end": round(end, 3), "resolved_end": round(end, 3),
                "reports": [], "warning": "no selected text: stored bounds kept",
                "delta_start": 0.0, "delta_end": 0.0, "confidence": 0.0}
    if not _audio:
        return {"stored_start": start, "stored_end": end,
                "precision_start": round(start, 3),
                "precision_end": round(end, 3), "resolved_end": round(end, 3),
                "reports": [], "warning": "no audio to align against: stored bounds kept",
                "delta_start": 0.0, "delta_end": 0.0, "confidence": 0.0}
    try:
        r = _wp.precision_bounds_for_segment(
            _audio, start, end, text,
            progress_key=("preview", str(project_id), str(clip.get("num"))))
    except LookupError as e:
        return {"stored_start": start, "stored_end": end,
                "precision_start": round(start, 3),
                "precision_end": round(end, 3), "resolved_end": round(end, 3),
                "reports": [], "warning": "ALIGNMENT FAILED (%s): stored bounds kept" % e,
                "delta_start": 0.0, "delta_end": 0.0, "confidence": 0.0}
    rep = ["preview: stored %.2f-%.2f -> whisper %.3f-%.3f (delta %+0.3f/%+0.3f) "
           "cut %.3f-%.3f [guard<%s|%s> conf=%s %s]%s" % (
               start, end, r["fresh_start"], r["fresh_end"],
               r["delta_start"], r["delta_end"], r["cut_start"], r["cut_end"],
               r["guard_before"], r["guard_after"], r["confidence"], r["how"],
               (" cached" if r.get("cached") else ""))]
    warn = "; ".join(r.get("warnings") or []) or None
    return {"stored_start": start, "stored_end": end,
            "precision_start": r["cut_start"], "precision_end": r["cut_end"],
            "resolved_end": r["cut_end"], "reports": rep, "warning": warn,
            "delta_start": r["delta_start"], "delta_end": r["delta_end"],
            "confidence": r["confidence"]}



def save_plan(project_id, plan_data, writer="curator", expected_rev=None):
    """Write the plan to dd_hub FIRST, then the local cache, then Active Master paths.

    A save that cannot reach dd_hub raises RuntimeError (fail loudly -- never
    silently writes locally only). A save whose hub sidecar revision moved past
    the loaded revision also raises (no silent last-writer-wins; reconcile by
    hand). Returns the new plan_rev.

    NOTE (accepted, Phase 2 decision): check-then-write over a network mount is
    NOT atomic. Fine at our concurrency (one user + agents); degrades to
    "usually refuses" under a true simultaneous save. No lock file by design.
    """
    import datetime as _dt
    ep = _episode_from_project_id(project_id)
    hub_plan, hub_meta = _hub_plan_paths(ep)
    if not hub_plan:
        raise RuntimeError(
            f"dd_hub UNREACHABLE -- refusing to save plan for {project_id} locally only. "
            "Set DD_HUB_ROOT or mount dd_hub and retry.")
    if expected_rev is None:
        expected_rev = _plan_rev_cache.get(str(ep))
    current_meta = _read_plan_meta(hub_meta)
    try:
        current_rev = int(current_meta.get("plan_rev", 0))
    except Exception:
        current_rev = 0
    if expected_rev is not None and int(expected_rev) != current_rev:
        raise RuntimeError(
            f"STALE plan write REFUSED for {project_id}: hub plan_rev is {current_rev}, "
            f"you loaded {expected_rev}. Reload the hub plan, re-apply your change, and save again. "
            "No silent last-writer-wins.")
    local_plan = os.path.join("projects", project_id, "plan.json")
    existing = safe_load_json(hub_plan) or safe_load_json(local_plan)
    if existing:
        plan_data = _preserve_number_types(plan_data, existing)
    new_rev = current_rev + 1
    stamp = _dt.datetime.now().astimezone().isoformat()
    os.makedirs(os.path.dirname(hub_plan), exist_ok=True)
    safe_save_json(hub_plan, plan_data)
    safe_save_json(hub_meta, {"plan_rev": new_rev, "last_writer": writer, "updated_at": stamp})
    _plan_rev_cache[str(ep)] = new_rev
    safe_save_json(local_plan, plan_data)
    safe_save_json(os.path.join("projects", project_id, PLAN_META_FILENAME),
                    {"plan_rev": new_rev, "last_writer": writer, "updated_at": stamp})
    safe_save_json("plan.json", plan_data)
    if ep:
        for docs_root in ["docs", os.path.join("..", "src", "ddma", "docs")]:
            docs_ep_plan = os.path.join(docs_root, "episodes", ep, "plan.json")
            if os.path.exists(os.path.dirname(docs_ep_plan)):
                try:
                    shutil.copy2(local_plan, docs_ep_plan)
                except Exception as e:
                    print(f"Error syncing {docs_ep_plan}: {e}")
    return new_rev

# ---- Phase 3: working assets read from dd_hub, local clips/ is a CACHE ----
def working_asset_hub_path(ep, filename):
    """PRIMARY location of a working asset on dd_hub, or None when unreachable."""
    hub_root = resolve_dd_hub_root()
    try:
        if not hub_root or not os.path.exists(hub_root):
            return None
    except Exception:
        return None
    return os.path.join(hub_root, "episodes", str(ep), filename)

def working_asset_local_path(filename):
    """Local CACHE location of a working asset (same filename, local clips/ dir)."""
    return os.path.join("clips", filename)

def read_working_asset(ep, filename, quiet=False):
    """Resolve the path to read: the hub PRIMARY copy when present, else the local cache.

    Prints a VISIBLE warning on every cache fallback unless quiet=True (existence
    probes on hot paths pass quiet=True to avoid log spam; content reads stay loud).
    """
    hub_p = working_asset_hub_path(ep, filename)
    if hub_p and os.path.exists(hub_p):
        return hub_p
    local_p = working_asset_local_path(filename)
    if not quiet:
        if hub_p is None:
            print(f"WARNING: dd_hub unreachable -- reading working asset from LOCAL CACHE clips/{filename} (may be stale).")
        else:
            print(f"WARNING: working asset {filename} not on hub -- reading LOCAL CACHE (may be stale).")
    return local_p

def ensure_local_cache(ep, filename):
    """Copy the hub PRIMARY copy down to the local cache when the cache is cold.

    Local-only consumers (ddma CLI subprocesses, ffmpeg) need the file in clips/;
    call this before invoking them. No-op when the cache is warm or hub is missing.
    """
    local_p = working_asset_local_path(filename)
    if os.path.exists(local_p):
        return local_p
    hub_p = working_asset_hub_path(ep, filename)
    if hub_p and os.path.exists(hub_p):
        try:
            os.makedirs(os.path.dirname(local_p) or ".", exist_ok=True)
            shutil.copy2(hub_p, local_p)
            print(f"[{ep}] Warmed local cache from hub: {filename}")
        except Exception as ce:
            print(f"WARNING: could not warm local cache for {filename}: {ce}")
    return local_p

def ensure_audio_slice_cache(ep, c_num):
    """Warm the clip's audio slice ({ep}-{num}-*.mp3) from the hub episode folder.

    There is exactly one audio slice per clip; when the hub has no match, do
    nothing here (the compile fails loudly as it does today -- never invent
    a filename). Same hub-primary/local-cache direction as ensure_local_cache.
    """
    hub_probe = working_asset_hub_path(ep, "x")
    hub_dir = os.path.dirname(hub_probe) if hub_probe else ""
    if not hub_dir or not os.path.isdir(hub_dir):
        return
    prefix = f"{ep}-{c_num}-"
    try:
        names = sorted(os.listdir(hub_dir))
    except Exception:
        return
    for name in names:
        if name.startswith(prefix) and name.lower().endswith(".mp3"):
            ensure_local_cache(ep, name)
            return

def get_mosaic_jobs_file(project_id):
    return os.path.join("projects", project_id, "mosaic_jobs.json")

def _curator_hub_writes_allowed():
    """Hub-first Phase 3: lazy hub_lease import (curator runs standalone)."""
    try:
        import hub_lease
        return hub_lease.writes_allowed()
    except Exception:
        pass
    try:
        import sys as _sys
        if str(DDMA_DIR) not in _sys.path:
            _sys.path.insert(0, str(DDMA_DIR))
        import hub_lease as _hl
        return _hl.writes_allowed()
    except Exception:
        return True


def _hub_mosaic_jobs_path(project_id):
    """Hub shadow of a project's mosaic_jobs.json (hub-first Phase 1)."""
    try:
        ep = str(project_id)
        if ep.startswith("episode_"):
            ep = ep[len("episode_"):]
        root = resolve_dd_hub_root()
        if not root:
            return None
        return os.path.join(str(root), "episodes", ep, "mosaic_jobs.json")
    except Exception:
        return None


def _mosaic_job_rank(job):
    """completed-wins rank: completed (3) > failed (2) > anything else (1)."""
    try:
        st = str((job or {}).get("status") or "")
    except Exception:
        return 0
    if st == "completed":
        return 3
    if st == "failed":
        return 2
    return 1


def _merge_jobs_completed_wins(base, incoming):
    """Merge two {clip: job} maps; completed wins, ties keep newer."""
    merged = dict(base or {})
    for k, job in (incoming or {}).items():
        try:
            prev = merged.get(k) or {}
            jr, pr = _mosaic_job_rank(job), _mosaic_job_rank(prev)
            if pr > jr:
                continue
            if pr == jr:
                try:
                    pt = float(prev.get("updated_at") or prev.get("finished_at") or 0)
                    jt = float((job or {}).get("updated_at") or (job or {}).get("finished_at") or 0)
                except Exception:
                    pt, jt = 0, 0
                if pt > jt:
                    continue
            merged[k] = job
        except Exception:
            continue
    return merged


def _read_hub_mosaic_jobs(project_id):
    """Read the hub shadow map {int(clip): job}; {} when absent/unreadable."""
    hub = {}
    try:
        hp = _hub_mosaic_jobs_path(project_id)
        if hp and os.path.exists(hp):
            with open(hp, "r", encoding="utf-8") as f:
                hdata = json.load(f) or {}
            for k, v in hdata.items():
                try:
                    hub[int(k)] = v
                except Exception:
                    continue
    except Exception as e:
        print(f"Warning reading hub mosaic_jobs for {project_id}: {e}")
    return hub


def load_mosaic_jobs(project_id):
    jobs_file = get_mosaic_jobs_file(project_id)
    local = {}
    if os.path.exists(jobs_file):
        try:
            with open(jobs_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                local = {int(k): v for k, v in data.items()}
        except Exception as e:
            print(f"Warning loading mosaic_jobs for {project_id}: {e}")
    # Hub-first Phase 1: reconcile the hub shadow completed-wins (read-only).
    # A hub 'completed' beats a stale local 'failed' (and vice versa).
    try:
        hub = _read_hub_mosaic_jobs(project_id)
        if hub:
            local = _merge_jobs_completed_wins(local, hub)
    except Exception as e:
        print(f"Warning reconciling hub mosaic_jobs for {project_id}: {e}")
    return local

def save_mosaic_jobs(project_id, jobs_dict):
    try:
        jobs_file = get_mosaic_jobs_file(project_id)
        os.makedirs(os.path.dirname(jobs_file), exist_ok=True)
        serializable = {str(k): v for k, v in jobs_dict.items()}
        with open(jobs_file, "w", encoding="utf-8") as f:
            json.dump(serializable, f, indent=2)
    except Exception as e:
        print(f"Warning saving mosaic_jobs for {project_id}: {e}")
        return
    # Hub-first Phase 1: shadow to hub episodes/<ep>/ completed-wins
    # (atomic tmp+rename; best-effort, never fails the local save).
    try:
        hp = _hub_mosaic_jobs_path(project_id)
        if not hp or not _curator_hub_writes_allowed():
            return
        try:
            clean = {int(k): v for k, v in (jobs_dict or {}).items()}
        except Exception:
            clean = {}
        merged = _merge_jobs_completed_wins(_read_hub_mosaic_jobs(project_id), clean)
        os.makedirs(os.path.dirname(hp), exist_ok=True)
        serializable = {str(k): v for k, v in merged.items()}
        tmp = hp + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(serializable, f, indent=2)
        os.replace(tmp, hp)
    except Exception as e:
        print(f"Warning shadowing mosaic_jobs for {project_id}: {e}")

def update_mosaic_job_state(project_id, clip_num, status, progress, error=None, run_id=None):
    # Serialize the read-modify-write: concurrent heal/pipeline threads must not
    # clobber each other's entries (Issue 86 found clip 13's completed entry lost
    # to two simultaneous saves). save_mosaic_jobs takes no lock itself, so no
    # re-entrancy hazard with plan_file_lock here.
    job_key = (project_id, int(clip_num))
    with plan_file_lock:
        existing = mosaic_runs.get(job_key, {})
        new_job = {
            "status": status,
            "progress": progress,
            "error": error,
            "run_id": run_id or existing.get("run_id"),
            "start_time": existing.get("start_time", time.time()),
            "last_update": time.time()
        }
        mosaic_runs[job_key] = new_job

        # Save to disk for persistence across server restarts
        proj_jobs = load_mosaic_jobs(project_id)
        proj_jobs[int(clip_num)] = new_job
        save_mosaic_jobs(project_id, proj_jobs)

def _clip_ground_truth_complete(ep_num, clip):
    """Published/completed ground truth (Issue 174 + Issue 222).

    A clip counts as Mosaic-complete ONLY when the user published it, or when
    its real Mosaic run artifact ({ep}-{num}-mosaic-{run_id}.mp4 or -original.mp4)
    exists in the hub or local cache. Generic {ep}-{num}.mp4 (which could be a
    Draft mux or stale file without a matching Mosaic run) NEVER counts as
    Mosaic completion. Read-only: never spawns work, never writes.
    """
    try:
        if not isinstance(clip, dict):
            return False
        if clip.get("published"):
            return True
        c_num = clip.get("num")
        if c_num is None:
            return False
        run_id = clip.get("mosaic_run_id")
        if run_id:
            v = read_working_asset(ep_num, f"{ep_num}-{c_num}-mosaic-{run_id}.mp4", quiet=True)
            if v and os.path.exists(v):
                return True
        o = read_working_asset(ep_num, f"{ep_num}-{c_num}-original.mp4", quiet=True)
        if o and os.path.exists(o):
            return True
    except Exception:
        return False
    return False

def _hub_mosaic_evidence_complete(ep_num, clip):
    """Narrow no-compile condition (Issue 174 + Issue 222): published, or the hub
    holds the clip's real Mosaic run artifact ({ep}-{num}-mosaic-{run_id}.mp4).
    Generic {ep}-{num}.mp4 NEVER counts without a real Mosaic run artifact.
    Read-only: never spawns work, never writes."""
    try:
        if not isinstance(clip, dict):
            return False
        if clip.get("published"):
            return True
        c_num = clip.get("num")
        if c_num is None:
            return False
        hub_probe = working_asset_hub_path(ep_num, "x")
        hub_dir = os.path.dirname(hub_probe) if hub_probe else ""
        if hub_dir and os.path.isdir(hub_dir):
            run_id = clip.get("mosaic_run_id")
            if run_id and os.path.exists(os.path.join(hub_dir, f"{ep_num}-{c_num}-mosaic-{run_id}.mp4")):
                return True
    except Exception:
        return False
    return False

def _mosaic_job_is_live_now(project_id, clip_num):
    """True when an in-memory job for this clip is active AND started inside the
    current session window (4h, matching the stale purge). A genuine current run
    (manual Mosaic/compile) must keep showing progress/failure even when an older
    completed render exists (Issue 174 fix #4)."""
    try:
        j = mosaic_runs.get((project_id, int(clip_num)), {})
        st = j.get("status")
        if st in (None, "", "completed", "failed"):
            return False
        return (time.time() - (j.get("start_time") or 0)) < 14400
    except Exception:
        return False

def _reconcile_mosaic_job_completed(project_id, clip_num, run_id=None):
    """Mark stale failed/processing records completed when ground truth
    supersedes them (Issue 174 fix #3). No-op when already completed."""
    try:
        key = (project_id, int(clip_num))
        cur = mosaic_runs.get(key, {})
        if cur.get("status") == "completed":
            return False
        if not cur and load_mosaic_jobs(project_id).get(int(clip_num), {}).get("status") == "completed":
            return False
        update_mosaic_job_state(project_id, clip_num, "completed", 100, run_id=run_id)
        return True
    except Exception:
        return False

def _effective_mosaic_clip_status(project_id, ep_num, clip_num, clip, job):
    """Ground-truth-first per-clip Mosaic status override (Issue 174).

    Published clips, and clips whose Mosaic source/master exists in hub or
    local cache, report completed -- stale failed/processing records are
    reconciled to completed, not obeyed. A genuinely live in-memory run keeps
    showing processing progress; a genuine failure with no superseding render
    keeps showing failed. Never spawns work (reconcile only writes records).
    """
    job = job or {}
    j_status = job.get("status")
    j_prog = job.get("progress", 0)
    j_prog = j_prog if isinstance(j_prog, (int, float)) else 0
    try:
        if _clip_ground_truth_complete(ep_num, clip) and not _mosaic_job_is_live_now(project_id, clip_num):
            if j_status and j_status != "completed":
                _reconcile_mosaic_job_completed(project_id, clip_num, (clip or {}).get("mosaic_run_id"))
            return {"mosaic_state": "completed", "mosaic_progress": 100, "mosaic_status": "completed"}
    except Exception:
        pass
    if j_status == "failed":
        return {"mosaic_state": "failed", "mosaic_progress": 0,
                "mosaic_status": "failed",
                "mosaic_error": job.get("error") or "Mosaic render failed"}
    if j_status and j_status != "completed":
        # Genuine current run (or stale record with no superseding render):
        # keep showing progress. File evidence stands on its own -- never clear
        # has_mosaic_file here (clearing it masked hub renders as violet).
        return {"mosaic_state": "processing", "mosaic_progress": j_prog,
                "mosaic_status": j_status}
    if j_status == "completed":
        return {"mosaic_state": "completed", "mosaic_progress": 100, "mosaic_status": "completed"}
    return {}

def _clip_has_beats_manim(project_id, ep_num, clip_num):
    """Beats Studio Manim availability by provenance (Issues 171).

    True only when a stored Beats design exists -- a storyboard file with
    scenes -- AND a rendered infographic/manim file sits in the local cache
    (the file Cutroom previews via /clips/). A library-only render (mp4 with
    no storyboard) never counts. Read-only; never spawns work, never writes.
    Returns the preview filename, or "" when unavailable (manim master
    preferred, infographic mp4 as fallback).
    """
    try:
        sb_path = os.path.join("projects", project_id, "storyboards", f"clip_{int(clip_num)}_storyboard.json")
        if not os.path.exists(sb_path):
            return ""
        try:
            with open(sb_path, "r", encoding="utf-8") as f:
                sb = json.load(f)
            scenes = sb.get("scenes") or sb.get("stages") or []
            if not isinstance(scenes, list) or len(scenes) == 0:
                return ""
        except Exception:
            return ""
        for name in (f"{ep_num}-{clip_num}-manim.mp4", f"{ep_num}-{clip_num}-infographic.mp4"):
            if os.path.exists(os.path.join("clips", name)):
                return name
    except Exception:
        return ""
    return ""

def download_mosaic_render(project_id, ep_num, clip_num, run_id, video_url):
    """Download an already-completed Mosaic render hub-first.

    Shared by run_mosaic_pipeline Step 5 and the heal re-download (Issue 86).
    Raises on failure. Never starts a run -- the caller must already hold a
    completed run's video_url (free, 0 API cost for a new run)."""
    mosaic_filename = f"{ep_num}-{clip_num}-mosaic-{run_id}.mp4"
    mosaic_hub_path = working_asset_hub_path(ep_num, mosaic_filename)
    if not mosaic_hub_path:
        raise Exception(f"dd_hub UNREACHABLE -- refusing Mosaic download for Clip {clip_num} (working assets never write locally-only). Set DD_HUB_ROOT or mount dd_hub and retry.")
    mosaic_version_path = working_asset_local_path(mosaic_filename)

    # Download rendered video with robust multi-attempt retry (protects against socket blips/IncompleteRead)
    download_success = False
    last_dl_err = None
    for attempt in range(1, 6):
        try:
            print(f"[{project_id}][Clip {clip_num}] Downloading rendered video from Mosaic S3 (attempt {attempt}/5)...")
            res_download = requests.get(video_url, stream=True, timeout=60)
            if res_download.status_code != 200:
                raise Exception(f"Failed to download rendered video from Mosaic: HTTP {res_download.status_code}")

            os.makedirs(os.path.dirname(mosaic_hub_path), exist_ok=True)
            mosaic_part_path = mosaic_hub_path + ".part"
            with open(mosaic_part_path, "wb") as f_out:
                for chunk in res_download.iter_content(chunk_size=65536):
                    if chunk:
                        f_out.write(chunk)

            if os.path.exists(mosaic_part_path) and os.path.getsize(mosaic_part_path) > 1024:
                # Hub FIRST (atomic rename, no partials on the primary store), then the local cache.
                os.replace(mosaic_part_path, mosaic_hub_path)
                os.makedirs(os.path.dirname(mosaic_version_path) or "clips", exist_ok=True)
                shutil.copy2(mosaic_hub_path, mosaic_version_path)
                download_success = True
                break
            else:
                raise Exception("Downloaded file is empty or corrupted.")
        except Exception as dl_ex:
            last_dl_err = dl_ex
            print(f"[{project_id}][Clip {clip_num}] Download attempt {attempt} failed: {dl_ex}. Retrying in 5s...")
            time.sleep(5)

    if not download_success:
        raise Exception(f"Failed to download rendered video after 5 attempts: {last_dl_err}")
    return mosaic_hub_path

def _clip_master_is_valid(master_clip_path):
    """A master is valid when the file exists, is non-trivial, and ffprobes
    to a real duration. Shared by the heal scan and its workers."""
    if not (os.path.exists(master_clip_path) and os.path.getsize(master_clip_path) > 1024):
        return False
    try:
        chk = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1", master_clip_path],
            capture_output=True, text=True, timeout=5
        )
        return chk.returncode == 0
    except Exception:
        return False

def _heal_compile_and_mark(pid, cn, rid):
    """Compile one clip's master and mark the Mosaic job completed/failed.
    Shared by heal Case 1 (after a re-download) and Case 2 workers."""
    try:
        plan_file = os.path.join("projects", pid, "plan.json")
        subprocess.run([_ddma_python(), "ddma.py", "compile-clip", "--num", str(cn), "--plan-file", plan_file], check=True)
        update_mosaic_job_state(pid, cn, "completed", 100, run_id=rid)
        print(f"[{pid}][Clip {cn}] Auto-healing compilation complete!")
    except Exception as h_err:
        print(f"[{pid}][Clip {cn}] Auto-healing compilation failed: {h_err}")
        update_mosaic_job_state(pid, cn, "failed", 0, error=str(h_err), run_id=rid)

def auto_recompile_clip(project_id, clip_num):
    try:
        ep_num_match = re.search(r'\d+', str(project_id))
        ep_num = ep_num_match.group(0) if ep_num_match else "244"
        master_clip_path = os.path.join("clips", f"{ep_num}-{clip_num}.mp4")
        orig_clip_path = os.path.join("clips", f"{ep_num}-{clip_num}-original.mp4")
        if os.path.exists(master_clip_path) or os.path.exists(orig_clip_path):
            import sys
            plan_path = os.path.join("projects", project_id, "plan.json")
            print(f"[{project_id}][Clip {clip_num}] Auto re-compiling clip after title/bridge update...")
            subprocess.run([
                _ddma_python(), "ddma.py", "compile-clip",
                "--num", str(clip_num),
                "--plan-file", plan_path
            ], check=True)
            print(f"[{project_id}][Clip {clip_num}] Auto re-compilation complete!")
    except Exception as e:
        print(f"[{project_id}][Clip {clip_num}] Warning: Auto compile-clip failed: {e}")

def heal_mosaic_project_state(project_id, plan_data=None):
    """
    Scans project state for interrupted or stalled Mosaic runs across server restarts
    or prompt settings changes. Self-heals zombie states:
    1. If the mosaic file is missing but the plan has a run_id: re-download the
       completed render from Mosaic's cloud using the run_id (free, 0 API cost;
       never starts a new run); if the master is missing/invalid, fall through
       to the Case 2 compile, else mark completed -- unless hub-backed ground
       truth holds (published, or hub master/source present), in which case a
       view never re-downloads or compiles: stale records are reconciled to
       completed instead. Other run states (running/failed/etc.) are left
       untouched.
    2. If mosaic file downloaded but master compilation incomplete/broken:
       auto-resumes compile-clip -- except hub-backed ground-truth clips,
       which reconcile instead of compiling. Unpublished local-only
       interrupted work still heals.
    3. If master compilation is already valid on disk: ensures mosaic_jobs.json reflects 100% completed.
    """
    ep_num_match = re.search(r'\d+', str(project_id))
    if not ep_num_match:
        return
    ep_num = ep_num_match.group(0)

    if plan_data is None:
        try:
            plan_data = load_plan(project_id) or []
        except Exception as le:
            print(f"WARNING: hub plan load failed in heal ({le}) -- healing with empty plan.")
            plan_data = []

    for clip in plan_data:
        if not isinstance(clip, dict) or "mosaic_run_id" not in clip:
            continue
        c_num = clip.get("num")
        if c_num is None:
            continue
        run_id = clip["mosaic_run_id"]
        versioned_mosaic_file = read_working_asset(ep_num, f"{ep_num}-{c_num}-mosaic-{run_id}.mp4", quiet=True)
        orig_file = read_working_asset(ep_num, f"{ep_num}-{c_num}-original.mp4", quiet=True)
        ensure_local_cache(ep_num, f"{ep_num}-{c_num}-mosaic-{run_id}.mp4")
        ensure_local_cache(ep_num, f"{ep_num}-{c_num}-original.mp4")
        ensure_audio_slice_cache(ep_num, c_num)
        master_clip_path = os.path.join("clips", f"{ep_num}-{c_num}.mp4")
        job_key = (project_id, int(c_num))

        has_mosaic_source = os.path.exists(versioned_mosaic_file) or os.path.exists(orig_file)

        master_is_valid = _clip_master_is_valid(master_clip_path)

        if not has_mosaic_source:
            # Case 1: Mosaic source file missing locally. Never START a new run:
            # a Mosaic run begins ONLY on the user's explicit trigger (the
            # manual Mosaic button / /export-to-mosaic). But when the plan already
            # holds a mosaic_run_id, the completed render can be fetched again
            # from Mosaic's cloud -- a download, free, 0 API cost for a new run.
            # Runs still in flight (running/starting) wait; failed runs and API
            # errors are left for the user to retry via the button.
            _heal_gt = _hub_mosaic_evidence_complete(ep_num, clip)
            if _heal_gt and not _mosaic_job_is_live_now(project_id, c_num):
                # Ground truth already complete (published, or hub master /
                # source present): a view must never re-download or compile.
                # Reconcile stale records to completed instead of obeying them.
                _reconcile_mosaic_job_completed(project_id, int(c_num), run_id)
            elif run_id:
                def _heal_redownload(pid=project_id, cn=c_num, rid=run_id, epn=ep_num):
                    if mosaic_runs.get((pid, int(cn)), {}).get("status") == "auto-downloading":
                        print(f"[{pid}][Clip {cn}] Heal re-download already in progress -- skipping duplicate.")
                        return
                    try:
                        settings = load_settings()
                        api_key = settings.get("mosaic_api_key")
                        if not api_key:
                            print(f"[{pid}][Clip {cn}] Heal re-download skipped: no mosaic_api_key configured (run_id {rid}).")
                            return
                        res_status = requests.get(f"https://api.mosaic.so/agent_run/{rid}",
                                                  headers={"Authorization": f"Bearer {api_key}"},
                                                  timeout=20)
                        if res_status.status_code != 200:
                            print(f"[{pid}][Clip {cn}] Heal re-download skipped: Mosaic API returned HTTP {res_status.status_code} for run_id {rid}. Leaving clip for manual retry.")
                            return
                        run_info = res_status.json() or {}
                        status = run_info.get("status")
                        if status == "completed":
                            outputs = run_info.get("outputs") or []
                            video_url = outputs[0].get("video_url") if outputs else None
                            if not video_url:
                                print(f"[{pid}][Clip {cn}] Heal re-download skipped: run {rid} is completed but has no video_url. Leaving clip for manual retry.")
                                return
                            print(f"[{pid}][Clip {cn}] Heal re-downloading completed render for run_id {rid}...")
                            update_mosaic_job_state(pid, cn, "auto-downloading", 90, run_id=rid)
                            download_mosaic_render(pid, epn, cn, rid, video_url)
                            print(f"[{pid}][Clip {cn}] Heal re-download complete.")
                            if _clip_master_is_valid(os.path.join("clips", f"{epn}-{cn}.mp4")):
                                update_mosaic_job_state(pid, cn, "completed", 100, run_id=rid)
                                print(f"[{pid}][Clip {cn}] Master already valid -- skipping recompile.")
                            else:
                                print(f"[{pid}][Clip {cn}] Master missing/invalid -- compiling master.")
                                _heal_compile_and_mark(pid, cn, rid)
                        elif status in ("running", "starting", "queued", "pending"):
                            print(f"[{pid}][Clip {cn}] Heal: run {rid} is '{status}' on Mosaic -- waiting, no download, no compile.")
                        else:
                            print(f"[{pid}][Clip {cn}] Heal re-download skipped: run {rid} status is '{status}'. Leaving clip for manual retry.")
                    except Exception as he:
                        print(f"[{pid}][Clip {cn}] Heal re-download failed for run {rid}: {he}. Leaving clip for manual retry.")
                t = threading.Thread(target=_heal_redownload, daemon=True)
                t.start()
            # No run_id: nothing to fetch -- leave the job state untouched.
        elif has_mosaic_source and not master_is_valid:
            # Case 2: mosaic file exists but master missing/invalid - likely compilation interrupted
            # Issue 174: never auto-compile on view for ground-truth-complete
            # clips (published, or hub master/source present). A view must never
            # compile -- heal compiles have overwritten hub primaries. Reconcile
            # stale records to completed instead. Local-only interrupted work
            # (unpublished, no hub evidence) still heals below.
            if _hub_mosaic_evidence_complete(ep_num, clip):
                # Hub-backed ground truth holds: never spawn a compile on view,
                # live run or not (a live manual run is already doing the work;
                # a stale record gets reconciled). Spawning here double-compiles.
                # Local-only evidence does not count: unpublished local-only
                # interrupted work still heals via the worker below.
                if not _mosaic_job_is_live_now(project_id, c_num):
                    _reconcile_mosaic_job_completed(project_id, int(c_num), run_id)
            # Check if there's already a compile in progress
            elif job_key not in mosaic_runs or mosaic_runs[job_key].get("status") not in ("compiling", "completed"):
                print(f"[{project_id}][Clip {c_num}] Auto-healing interrupted compilation for run_id {run_id}...")
                update_mosaic_job_state(project_id, c_num, "auto-compiling", 95, run_id=run_id)
                def _heal_worker(pid=project_id, cn=c_num, rid=run_id):
                    _heal_compile_and_mark(pid, cn, rid)
                t = threading.Thread(target=_heal_worker, daemon=True)
                t.start()
        elif has_mosaic_source and master_is_valid:
            # Case 3: Master clip already valid, ensure mosaic_jobs.json reflects 100% completed
            d_jobs = load_mosaic_jobs(project_id)
            cur_j = d_jobs.get(int(c_num))
            if cur_j and cur_j.get("status") != "completed":
                update_mosaic_job_state(project_id, c_num, "completed", 100, run_id=run_id)

# Background thread helper for executing the Mosaic API pipeline (upload, run, poll, download)
def run_mosaic_pipeline(project_id, clip_num, settings, prompt_content, segments, audio_path, run_id=None):
    job_key = (project_id, int(clip_num))
    update_mosaic_job_state(project_id, clip_num, "starting", 0, run_id=run_id)
    
    try:
        api_key = settings.get("mosaic_api_key")
        agent_id = settings.get("mosaic_agent_id")
        mogr_node_id = settings.get("mosaic_mogr_node_id")
        captions_node_id = settings.get("mosaic_captions_node_id")
        
        if not api_key or not agent_id:
            raise Exception("Mosaic API Key and Agent ID must be configured in System Settings first.")
        
        headers = {"Authorization": f"Bearer {api_key}"}
        base_url = "https://api.mosaic.so"
        
        # 1. Locate local file
        ep_num_match = re.search(r'\d+', project_id)
        if not ep_num_match:
            raise Exception(f"Could not resolve episode number from project ID '{project_id}'")
        ep_num = ep_num_match.group(0)
        
        # Issue 222: Dedicated clean Mosaic upload body slot (1080x1080 black canvas + audio),
        # completely separate from packaged vertical master {ep}-{num}.mp4 and Draft {ep}-{num}-draft.mp4.
        mux_body_filename = f"{ep_num}-{clip_num}-mux-body.mp4"
        file_path = os.path.join("clips", mux_body_filename)

        if not run_id:
            # Force recompilation of the clean black mux body on a fresh Mosaic run so any audio/excision changes are captured!
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except Exception as rm_err:
                    print(f"Warning: could not delete old mux body file: {rm_err}")
                    
            backup_path = os.path.join("clips", f"{ep_num}-{clip_num}-original.mp4")
            if os.path.exists(backup_path):
                try:
                    os.remove(backup_path)
                except Exception as rm_err:
                    print(f"Warning: could not delete old backup file: {rm_err}")

            import glob
            for old_audio in glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}*.mp3")):
                try:
                    os.remove(old_audio)
                except Exception:
                    pass

            for old_mosaic in glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}-mosaic-*.mp4")):
                # If this is a fresh run (run_id is not the one in the filename), clean it up
                if not run_id or run_id not in old_mosaic:
                    try:
                        os.remove(old_mosaic)
                    except Exception:
                        pass
                    
            # Step 1: Prepare fresh baseline body draft MP4 (audio + black canvas body, NO intro/outro cards)
            update_mosaic_job_state(project_id, clip_num, "muxing draft body", 5, run_id=run_id)
            print(f"[{project_id}][Clip {clip_num}] Muxing baseline body draft before Mosaic upload...")
            
            os.makedirs("clips", exist_ok=True)
            # Issue 218: Resolve canonical hub plan + continuous episode audio first (local projects/ is cache only)
            _ep_r, plan_file_path, _pinfo_r, canonical_audio = _resolve_canonical_plan_and_audio(project_id)
            if canonical_audio and os.path.exists(canonical_audio):
                audio_path = canonical_audio
                print(f"[{project_id}][Clip {clip_num}] Using canonical raw audio source: {audio_path}")
            elif not audio_path or not os.path.exists(audio_path):
                raise Exception(f"Canonical episode audio missing on hub and locally for {project_id}.")

            # Slice fresh audio clip for this specific clip. Issue 208:
            # the mux-video cut first runs Whisper precision alignment
            # (selected words = authority) -- surfaced on the Mosaic button
            # through the existing job-state progress channel.
            update_mosaic_job_state(project_id, clip_num, "precision-aligning word bounds", 5, run_id=run_id)
            print(f"[{project_id}][Clip {clip_num}] Precision-aligning mux-video speech bounds (Whisper)...")
            cut_cmd = [_ddma_python(), "ddma.py", "cut", "--audio", audio_path, "--plan-file", plan_file_path, "--out-dir", "clips", "--num", str(clip_num)]
            res_cut = subprocess.run(cut_cmd, capture_output=True, text=True, cwd=".")
            if res_cut.returncode != 0:
                raise Exception(f"Audio cut failed for Clip {clip_num}: {res_cut.stderr}")
            for _pl in (res_cut.stdout or "").splitlines():
                if "precision(mux)" in _pl or "precision: seg" in _pl:
                    print(f"[{project_id}][Clip {clip_num}] {_pl.strip()}")
                
            # Mux clean solid black canvas draft body video (exact audio duration, NO intro/outro cards/captions)
            mux_draft_cmd = [_ddma_python(), "ddma.py", "mux-clip", "--num", str(clip_num), "--plan-file", plan_file_path, "--out-dir", "clips", "--out-name", mux_body_filename]
            res_draft = subprocess.run(mux_draft_cmd, capture_output=True, text=True, cwd=".")
            if res_draft.returncode != 0 or not os.path.exists(file_path):
                raise Exception(f"Failed to prepare clean black-canvas mux body for Mosaic: {res_draft.stderr}")
            print(f"[{project_id}][Clip {clip_num}] Fresh clean mux body prepared for Mosaic upload: {file_path}")
            
            # Step 2: Upload S3
            update_mosaic_job_state(project_id, clip_num, "requesting upload URL", 10, run_id=run_id)
            print(f"[{project_id}][Clip {clip_num}] Requesting upload URL from Mosaic...")
            
            # Get upload details
            res = requests.post(f"{base_url}/uploads/video/get_upload_url", headers=headers)
            if res.status_code != 200:
                raise Exception(f"Mosaic get_upload_url failed: {res.text}")
            
            upload_data = res.json()
            upload_url = upload_data.get("upload_url")
            upload_fields = upload_data.get("upload_fields", {})
            video_id = upload_data.get("video_id")
            
            if not upload_url or not video_id:
                raise Exception("Failed to retrieve upload parameters from Mosaic.")
            
            # Post file to S3
            update_mosaic_job_state(project_id, clip_num, "uploading media", 30, run_id=run_id)
            print(f"[{project_id}][Clip {clip_num}] Uploading {file_path} to Mosaic S3 storage...")
            
            with open(file_path, "rb") as f:
                files = {
                    "file": (os.path.basename(file_path), f, "video/mp4")
                }
                res_s3 = requests.post(upload_url, data=upload_fields, files=files)
                
            if res_s3.status_code not in (200, 201, 204):
                raise Exception(f"S3 upload failed: Status code {res_s3.status_code}, response: {res_s3.text}")
            
            # Finalize upload
            update_mosaic_job_state(project_id, clip_num, "finalizing upload", 50, run_id=run_id)
            print(f"[{project_id}][Clip {clip_num}] Finalizing upload on Mosaic...")
            
            res_finalize = requests.post(
                f"{base_url}/uploads/video/finalize_upload",
                headers=headers,
                json={"video_id": video_id}
            )
            if res_finalize.status_code != 200:
                raise Exception(f"Mosaic finalize_upload failed: {res_finalize.text}")
            
            # Step 3: Trigger Agent Run
            update_mosaic_job_state(project_id, clip_num, "triggering run", 60, run_id=run_id)
            print(f"[{project_id}][Clip {clip_num}] Triggering Mosaic agent run...")
            
            update_params = {}
            if mogr_node_id:
                update_params[mogr_node_id] = {
                    "prompt": prompt_content,
                    "model_tier": "pro",
                    "style_video_url": "https://www.youtube.com/shorts/xybpfL1GnEQ",
                    "frequency_per_minute": "auto",
                    "reference_links": "",
                    "only_generate_full_screen_graphics": True
                }
            if captions_node_id and str(captions_node_id).strip():
                default_captions_config = {
                    "font1": "Montserrat",
                    "font2": "Besley",
                    "color_override": None,
                    "text_bg_enabled": False,
                    "text_bg_color": "#000000",
                    "text_bg_opacity": 0.6,
                    "text_bg_roundness": 6,
                    "animation_style": "fade",
                    "stroke_enabled": True,
                    "stroke_color": "#000000",
                    "stroke_width": 2,
                    "uniform_word_size": False,
                    "single_line": False,
                    "caption_position": "auto",
                    "shadow_enabled": False,
                    "shadow_blur": 10,
                    "shadow_color": "#000000",
                    "shadow_opacity": 0.5
                }
                update_params[captions_node_id] = settings.get("mosaic_captions_config") or default_captions_config
            
            run_body = {
                "video_ids": [video_id]
            }
            if update_params:
                run_body["update_params"] = update_params
            
            res_run = requests.post(
                f"{base_url}/agent/{agent_id}/run",
                headers=headers,
                json=run_body
            )
            if res_run.status_code != 200:
                raise Exception(f"Failed to start agent run on Mosaic: {res_run.text}")
            
            run_id = res_run.json().get("run_id")
            if not run_id:
                raise Exception("Failed to retrieve run ID from Mosaic execution response.")

            update_mosaic_job_state(project_id, clip_num, "triggering run", 60, run_id=run_id)

            # Persist mosaic_run_id to the hub plan immediately so interrupt/resumes are 100% recoverable
            try:
                persist_plan = load_plan(project_id)
                for c in persist_plan:
                    if int(c.get("num", -1)) == int(clip_num):
                        c["mosaic_run_id"] = run_id
                        break
                save_plan(project_id, persist_plan)
                print(f"[{project_id}][Clip {clip_num}] Immediately saved mosaic_run_id {run_id} to hub plan.json for interrupt/resume protection!")
            except RuntimeError as pe:
                print(f"[{project_id}][Clip {clip_num}] ERROR: hub plan save FAILED LOUDLY (no local-only write): {pe}")
            except Exception as pe:
                print(f"[{project_id}][Clip {clip_num}] Warning: Failed to save initial mosaic_run_id to plan.json: {pe}")

        # Resume / Start Step 4: Polling
        update_mosaic_job_state(project_id, clip_num, "running", 70, run_id=run_id)
        print(f"[{project_id}][Clip {clip_num}] Polling Mosaic run {run_id} status every 60 seconds (4 hours max)...")
        
        max_attempts = 240  # 4 hours max at 60-second intervals
        attempt = 0
        final_video_url = None
        
        while attempt < max_attempts:
            attempt += 1
            
            try:
                res_status = requests.get(f"{base_url}/agent_run/{run_id}", headers=headers)
                if res_status.status_code != 200:
                    print(f"[{project_id}][Clip {clip_num}] Error checking Mosaic run status: {res_status.text}")
                    time.sleep(60)
                    continue
                run_info = res_status.json()
            except Exception as poll_ex:
                print(f"[{project_id}][Clip {clip_num}] Warning: Connection glitch while polling Mosaic status: {poll_ex}. Retrying in 60 seconds...")
                time.sleep(60)
                continue
            
            status = run_info.get("status")
            
            print(f"[{project_id}][Clip {clip_num}] Polling Mosaic run status: {status}")
            
            if status == "completed":
                outputs = run_info.get("outputs", [])
                if outputs and outputs[0].get("video_url"):
                    final_video_url = outputs[0]["video_url"]
                    break
                else:
                    raise Exception("Mosaic run completed but no output video URL was returned.")
            elif status in ("failed", "cancelled"):
                err_msg = run_info.get("status_message") or "Unknown run error."
                node_errors = run_info.get("errors", [])
                if node_errors:
                    err_msg += f" Detailed errors: {json.dumps(node_errors)}"
                raise Exception(f"Mosaic run ended with status '{status}': {err_msg}")
            
            # Update progress incrementally while running
            new_prog = min(70 + int((attempt / max_attempts) * 25), 90)
            update_mosaic_job_state(project_id, clip_num, f"rendering ({status})", new_prog, run_id=run_id)
            time.sleep(60)
        
        if not final_video_url:
            raise Exception("Mosaic run timed out after 4 hours.")
            
        # Step 5: Download finished video (hub-first via the shared helper)
        update_mosaic_job_state(project_id, clip_num, "downloading output", 95, run_id=run_id)
        print(f"[{project_id}][Clip {clip_num}] Downloading rendered video from Mosaic S3...")

        mosaic_filename = f"{ep_num}-{clip_num}-mosaic-{run_id}.mp4"
        mosaic_hub_path = working_asset_hub_path(ep_num, mosaic_filename)
        if not mosaic_hub_path:
            raise Exception(f"dd_hub UNREACHABLE -- refusing Mosaic download for Clip {clip_num} (working assets never write locally-only). Set DD_HUB_ROOT or mount dd_hub and retry.")
        mosaic_version_path = working_asset_local_path(mosaic_filename)

        # Purge older Mosaic render files for this clip (e.g. clips/245-13-mosaic-*.mp4)
        import glob
        for f_cand in glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}-mosaic-*.mp4")):
            if f_cand != mosaic_version_path:
                try:
                    os.remove(f_cand)
                    print(f"[{project_id}][Clip {clip_num}] Purged older Mosaic render: {f_cand}")
                except Exception as p_err:
                    print(f"Warning: Could not purge older Mosaic render {f_cand}: {p_err}")
        for f_cand in glob.glob(os.path.join(os.path.dirname(mosaic_hub_path), f"{ep_num}-{clip_num}-mosaic-*.mp4")):
            if os.path.abspath(f_cand) != os.path.abspath(mosaic_hub_path):
                try:
                    os.remove(f_cand)
                    print(f"[{project_id}][Clip {clip_num}] Purged older hub Mosaic render: {f_cand}")
                except Exception as p_err:
                    print(f"Warning: Could not purge older hub Mosaic render {f_cand}: {p_err}")

        download_mosaic_render(project_id, ep_num, clip_num, run_id, final_video_url)

        # Persist mosaic_run_id into the hub plan AFTER successful download!
        try:
            dl_plan = load_plan(project_id)
            for c in dl_plan:
                if int(c.get("num", -1)) == int(clip_num):
                    c["mosaic_run_id"] = run_id
                    break
            save_plan(project_id, dl_plan)
            print(f"[{project_id}][Clip {clip_num}] Persisted mosaic_run_id {run_id} to hub plan.json after successful download!")
        except RuntimeError as pe:
            print(f"[{project_id}][Clip {clip_num}] ERROR: hub plan save FAILED LOUDLY (no local-only write): {pe}")
        except Exception as pe:
            print(f"[{project_id}][Clip {clip_num}] Warning: Failed to save mosaic_run_id to plan.json: {pe}")

        # Step 6: Automatically stitch Mosaic render into final Master Clip (Intro 2s + Mosaic Body + Outro 5s) & sync to docs/
        print(f"[{project_id}][Clip {clip_num}] Auto-compiling Master Mosaic video with Intro/Outro cards...")
        try:
            _ep_c, plan_file_path, _pi_c, _af_c = _resolve_canonical_plan_and_audio(project_id)
            comp_master_cmd = [_ddma_python(), "ddma.py", "compile-clip", "--num", str(clip_num), "--plan-file", plan_file_path]
            res_comp = subprocess.run(comp_master_cmd, capture_output=True, text=True, cwd=".")
            if res_comp.returncode == 0:
                print(f"[{project_id}][Clip {clip_num}] Successfully compiled and synced Master Mosaic clip!")
            else:
                print(f"[{project_id}][Clip {clip_num}] Warning auto-compiling master clip: {res_comp.stderr}")
        except Exception as comp_err:
            print(f"[{project_id}][Clip {clip_num}] Warning: Failed auto-compiling master clip: {comp_err}")

        update_mosaic_job_state(project_id, clip_num, "completed", 100, run_id=run_id)
        print(f"[{project_id}][Clip {clip_num}] Mosaic download completed successfully! Status set to completed.")
        
    except Exception as ex:
        import traceback
        tb_str = traceback.format_exc()
        print(f"Error in run_mosaic_pipeline for clip {clip_num}: {ex}\n{tb_str}")
        update_mosaic_job_state(project_id, clip_num, "failed", 0, error=str(ex), run_id=run_id)
        notify_failure("W3", "mosaic-run", f"{project_id} clip {clip_num}: {ex}")
        
        # CRITICAL SEV-1 GUARD: Only delete mosaic_run_id from plan.json if the cloud API explicitly
        # reported the run as permanently cancelled or failed. NEVER delete run_id on local network or disk blips!
        is_cloud_terminal_failure = run_id and any(term in str(ex).lower() for term in ["ended with status 'failed'", "ended with status 'cancelled'", "not found", "404"])
        if is_cloud_terminal_failure:
            try:
                cleanup_plan = load_plan(project_id)
                for c in cleanup_plan:
                    if int(c.get("num", -1)) == int(clip_num) and "mosaic_run_id" in c:
                        del c["mosaic_run_id"]
                        break
                save_plan(project_id, cleanup_plan)
                print(f"[{project_id}][Clip {clip_num}] Cleaned up terminal failed mosaic_run_id from hub plan.json")
            except RuntimeError as pe:
                print(f"[{project_id}][Clip {clip_num}] ERROR: hub plan save FAILED LOUDLY (no local-only write): {pe}")
            except Exception as pe:
                print(f"Warning: Failed to clean up mosaic_run_id from plan.json on error: {pe}")
        

def resolve_deepdive_publication_clips_dir(episode) -> Path:
    """
    Resolves the canonical deepDive publication clips directory:
      <deepDive_root>/src/ddma/docs/episodes/<episode>/clips
    Anchored on __file__ to guarantee reliable resolution across:
      1. deepDive unified workbench (<deepDive>/ddma/scratch/run_curator.py)
      2. Merged mdIngest repo (<mdIngest>/ddma/scratch/run_curator.py)
      3. Any arbitrary invocation directory.
    """
    script_path = Path(__file__).resolve()
    candidates = []
    for parent in script_path.parents:
        cand_direct = parent / "src" / "ddma" / "docs" / "episodes"
        if cand_direct.exists():
            candidates.append(cand_direct)
            break
    if candidates:
        chosen = candidates[0] / str(episode) / "clips"
        return chosen
    attempted = [str(p / "src/ddma/docs/episodes") for p in script_path.parents]
    raise FileNotFoundError(
        f"Could not resolve deepDive publication directory from {script_path}. Attempted candidates: {attempted}"
    )

def get_project_canonical_audio_path(project_dir: str, project_id: str = None, info: dict = None) -> str:
    """
    Resolves the canonical continuous raw audio source for an episode.
    Always prioritizes raw continuous .m4a input over .mp3 because .mp3 may be the
    assembled longform podcast master containing inserted music stings.
    """
    if not project_id:
        project_id = os.path.basename(project_dir)
    ep_num = project_id.replace("episode_", "")

    if info is None:
        info_path = os.path.join(project_dir, "project_info.json")
        if os.path.exists(info_path):
            try:
                with open(info_path, "r", encoding="utf-8") as f:
                    info = json.load(f)
            except Exception:
                info = {}
        else:
            info = {}

    # 1. First priority: Raw continuous .m4a in project directory matching transcript timeline
    for cand_name in [f"{ep_num}.m4a", f"episode_{ep_num}.m4a", "audio.m4a", f"{ep_num}.wav", f"episode_{ep_num}.wav"]:
        cand_path = os.path.join(project_dir, cand_name)
        if os.path.exists(cand_path):
            return cand_path

    # 2. Check info audio_filename if it exists
    f_name = info.get("audio_filename") or info.get("audio_file")
    if f_name:
        cand_path = os.path.join(project_dir, f_name)
        if os.path.exists(cand_path):
            stem = os.path.splitext(f_name)[0]
            for ext in [".m4a", ".wav"]:
                m4a_equiv = os.path.join(project_dir, f"{stem}{ext}")
                if os.path.exists(m4a_equiv):
                    return m4a_equiv
            return cand_path

    # 3. Fallback to any candidate audio file in project dir
    for ext in [".m4a", ".wav", ".mp3"]:
        for cand_name in [f"{ep_num}{ext}", f"episode_{ep_num}{ext}", f"audio{ext}"]:
            cand_path = os.path.join(project_dir, cand_name)
            if os.path.exists(cand_path):
                return cand_path

    # 4. Issue 218: Hub-first fallback for hub-only episodes (dd_hub/inputs/<ep>/ and dd_hub/episodes/<ep>/)
    try:
        hub_audio = _resolve_hub_audio_readonly(ep_num)
        if hub_audio and os.path.exists(hub_audio):
            return hub_audio
    except Exception:
        pass

    return None

def compile_segments_helper(segments, output_path, audio_source_path, chunks=None, texts=None, use_precision=True):
    """
    Compiles clip segments preview using exact sample-accurate timeline mixing:
    - Hook speech: 0 to h_dur
    - Mid Sting: 0.2s silence gap, dur_m, 2.0s fade out
    - Body speech: enters 1.0s into the 2.0s fading sting tail at 100% FULL volume (zero afade=in on human voice!)
    - Outro Sting: 0.2s silence gap after body speech, 2.0s fade out
    - Normalized to -16 LUFS

    Issue 220: Audio dialog defaults to Fast compile (use_precision=False,
    no acoustic resolver, no Whisper 2nd pass). Explicit Whisper precision or
    Draft compile passes use_precision=True.
    """
    if use_precision:
        try:
            import whisper_precision as _wp
            _adj, _rep, _wrn = _wp.apply_precision_to_segments(
                segments, audio_source_path, texts=texts,
                label="precision(draft)")
            for _r in _rep:
                print(_r)
            for _w in _wrn:
                print("WARNING %s" % _w)
            segments = [dict(s) for s in (segments or [])]
            for _si, _ad in enumerate(_adj):
                try:
                    _os = segments[_si].get("start")
                    _oe = segments[_si].get("end")
                    _ns = _ad.get("start", _os)
                    _ne = _ad.get("end", _oe)
                    segments[_si]["start"] = _ns
                    segments[_si]["end"] = _ne
                    if (None not in (_os, _oe, _ns, _ne)
                            and (abs(float(_ns) - float(_os)) > 1e-9
                                 or abs(float(_ne) - float(_oe)) > 1e-9)):
                        print("precision(draft): seg %d stored %s-%s -> render %.3f-%.3f"
                              % (_si, _os, _oe, float(_ns), float(_ne)))
                except (TypeError, ValueError):
                    continue
        except Exception as _e:
            print("WARNING precision(draft): engine failed (%s) - stored bounds kept" % _e)
    if not segments:
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi",
            "-i", "anullsrc=r=48000:cl=stereo:d=1.0",
            "-c:a", "libmp3lame", "-b:a", "128k",
            output_path
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return

    def get_music_path(m_name: str) -> str:
        m_clean = os.path.basename(m_name)
        for cand in [
            os.path.join("music", m_clean),
            os.path.join("ddma", "music", m_clean),
            os.path.join("..", "ddma", "music", m_clean),
            os.path.join("..", "music", m_clean),
            os.path.join("docs", "assets", "music", m_clean)
        ]:
            if os.path.exists(cand):
                return cand
        return os.path.join("music", m_clean)

    inputs = []
    filter_parts = []
    labels = []
    in_idx = 0
    t_cursor = 0.0

    for s_idx, seg in enumerate(segments):
        seg_type = seg.get("type")
        if seg_type == "audio":
            s_start = float(seg.get("start", 0.0))
            s_end = float(seg.get("end", 0.0))
            s_dur = max(0.1, s_end - s_start)

            if s_idx > 0 and segments[s_idx - 1].get("type") == "music":
                cf_dur = float(segments[s_idx - 1].get("crossfade", 1.0))
                t_speech = max(0.0, t_cursor - cf_dur)
                t_speech_ms = int(round(t_speech * 1000))
                inputs.extend(["-ss", f"{s_start:.3f}", "-t", f"{s_dur:.3f}", "-i", audio_source_path])
                filter_parts.append(
                    f"[{in_idx}:a]adelay={t_speech_ms}|{t_speech_ms}[sp{in_idx}];"
                )
                labels.append(f"[sp{in_idx}]")
                t_cursor = t_speech + s_dur
            else:
                t_speech = t_cursor
                t_speech_ms = int(round(t_speech * 1000))
                inputs.extend(["-ss", f"{s_start:.3f}", "-t", f"{s_dur:.3f}", "-i", audio_source_path])
                if t_speech_ms > 0:
                    filter_parts.append(f"[{in_idx}:a]adelay={t_speech_ms}|{t_speech_ms}[sp{in_idx}];")
                    labels.append(f"[sp{in_idx}]")
                else:
                    labels.append(f"[{in_idx}:a]")
                t_cursor = t_speech + s_dur
            in_idx += 1

        elif seg_type == "music":
            m_file = seg.get("music_file", "Howling (Sting) - Gunnar Olsen.mp3")
            m_path = get_music_path(m_file)
            dur_m = float(seg.get("duration", 5.5))
            fade_out = float(seg.get("fade_out", 2.0))
            fade_out_st = max(0.0, dur_m - fade_out)
            silence_front = float(seg.get("silence_before", seg.get("gap", 0.2)))

            t_sting = t_cursor + silence_front
            t_sting_ms = int(round(t_sting * 1000))

            if not os.path.exists(m_path) or m_file == "none":
                inputs.extend(["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={dur_m:.3f}"])
            else:
                inputs.extend(["-i", m_path])

            vol_m = float(seg.get("volume", 1.0))
            vol_flt = f",volume={vol_m:.3f}" if abs(vol_m - 1.0) > 1e-3 else ""
            filter_parts.append(
                f"[{in_idx}:a]atrim=0:{dur_m:.3f},afade=t=out:st={fade_out_st:.3f}:d={fade_out:.3f}{vol_flt},adelay={t_sting_ms}|{t_sting_ms}[m{in_idx}];"
            )
            labels.append(f"[m{in_idx}]")
            in_idx += 1
            t_cursor = t_sting + dur_m

    filter_parts.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11[out]"
    )

    cmd_mix = ["ffmpeg", "-y"] + inputs + [
        "-filter_complex", "".join(filter_parts),
        "-map", "[out]",
        "-c:a", "libmp3lame", "-b:a", "128k",
        output_path
    ]
    res_mix = subprocess.run(cmd_mix, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res_mix.returncode != 0:
        raise Exception(f"FFmpeg error compiling preview: {res_mix.stderr}")


def run_transcribe(project_id, audio_path, out_json_path, info_path):
    try:
        print(f"[{project_id}] Background Whisper transcription started on {audio_path}")
        python_exe = _ddma_python()
        cmd = [
            python_exe,
            "ddma.py",
            "transcribe",
            "--audio", audio_path,
            "--out", out_json_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode == 0:
            print(f"[{project_id}] Background Whisper transcription completed successfully.")
            
            # Extract episode number if available
            ep_num_match = re.search(r'\d+', project_id)
            if ep_num_match:
                ep_num = int(ep_num_match.group(0))
            else:
                existing_nums = [244]
                if os.path.exists("projects"):
                    for p in os.listdir("projects"):
                        m = re.search(r'\d+', p)
                        if m: existing_nums.append(int(m.group(0)))
                ep_num = max(existing_nums) + 1
            
            # Read project info
            info = {}
            if os.path.exists(info_path):
                with open(info_path, "r", encoding="utf-8") as f:
                    info = json.load(f)
            title = info.get("name", f"Episode {ep_num}")
            
            print(f"[{project_id}] Kicking off automated clip ingestion pipeline...")
            ingest_cmd = [
                python_exe,
                "ddma.py",
                "ingest-episode",
                "--audio", audio_path,
                "--episode", str(ep_num),
                "--title", title
            ]
            subprocess.run(ingest_cmd, check=True)
            print(f"[{project_id}] Background project creation pipeline completed successfully!")

            if os.path.exists(info_path):
                with open(info_path, "r", encoding="utf-8") as f:
                    info = json.load(f)
                info["status"] = "ready"
                info["audio_filename"] = info.get("audio_filename") or info.get("audio_file") or os.path.basename(audio_path)
                info["audio_file"] = info["audio_filename"]
                with open(info_path, "w", encoding="utf-8") as f:
                    json.dump(info, f, indent=4)
        else:
            raise Exception(res.stderr or "Whisper exited with non-zero code.")
    except Exception as e:
        print(f"[{project_id}] Background Whisper transcription error: {e}")
        # Update status to error
        try:
            if os.path.exists(info_path):
                with open(info_path, "r", encoding="utf-8") as f:
                    info = json.load(f)
                info["status"] = "error"
                info["error_message"] = str(e)
                with open(info_path, "w", encoding="utf-8") as f:
                    json.dump(info, f, indent=4)
        except Exception as e:
            print(f"ERROR: failed writing error status to {info_path}: {e}")


# Migration Helper for Legacy Root files
def migrate_legacy_files():
    # Clean up any leftover trash folders from previous sessions
    try:
        if os.path.exists("projects"):
            for folder in os.listdir("projects"):
                if folder.startswith(".trash_"):
                    trash_path = os.path.join("projects", folder)
                    try:
                        shutil.rmtree(trash_path)
                    except OSError as e:
                        print(f"WARNING: could not remove trash folder {trash_path}: {e}")
    except OSError as e:
        print(f"WARNING: migrate_legacy_files scan failed: {e}")

    # If legacy files exist in root and we don't have episode_244 project, migrate them automatically
    os.makedirs("projects", exist_ok=True)
    legacy_project_dir = os.path.join("projects", "episode_244")
    
    if not os.path.exists(legacy_project_dir):
        has_legacy = os.path.exists("transcription.json") and os.path.exists("plan.json") and os.path.exists("244.m4a")
        if has_legacy:
            print("Detected legacy root files for Episode 244. Auto-migrating to multi-project layout...")
            try:
                os.makedirs(legacy_project_dir, exist_ok=True)
                # Copy files into project folder
                shutil.copy2("transcription.json", os.path.join(legacy_project_dir, "transcription.json"))
                shutil.copy2("plan.json", os.path.join(legacy_project_dir, "plan.json"))
                shutil.copy2("244.m4a", os.path.join(legacy_project_dir, "audio.m4a"))
                
                # Write metadata
                info = {
                    "id": "episode_244",
                    "name": "Episode 244",
                    "audio_filename": "audio.m4a",
                    "status": "ready"
                }
                with open(os.path.join(legacy_project_dir, "project_info.json"), "w", encoding="utf-8") as f:
                    json.dump(info, f, indent=4)
                print("Episode 244 successfully migrated to projects/episode_244/")
            except Exception as e:
                print(f"Warning: Failed to migrate legacy files: {e}")

    # Auto-seed published episodes from docs/episodes/ for fresh git clones
    for ep in ["244", "245", "246"]:
        ep_dir = os.path.join("projects", f"episode_{ep}")
        docs_plan = os.path.join("docs", "episodes", ep, "plan.json")
        if not os.path.exists(ep_dir) and os.path.exists(docs_plan):
            print(f"[AUTO-SEED] Seeding starter project Episode {ep} from docs/episodes/{ep}/...")
            try:
                os.makedirs(ep_dir, exist_ok=True)
                shutil.copy2(docs_plan, os.path.join(ep_dir, "plan.json"))
                shutil.copy2(docs_plan, os.path.join(ep_dir, "plan_snapshot.json"))
                
                audio_name = f"{ep}.m4a"
                info = {
                    "id": f"episode_{ep}",
                    "name": f"Episode {ep}",
                    "title": f"Episode {ep}",
                    "audio_filename": audio_name,
                    "audio_file": audio_name,
                    "status": "ready"
                }
                with open(os.path.join(ep_dir, "project_info.json"), "w", encoding="utf-8") as f:
                    json.dump(info, f, indent=4)
                print(f"[AUTO-SEED] Starter project Episode {ep} successfully seeded!")
            except Exception as seed_err:
                print(f"Warning: Failed to auto-seed Episode {ep}: {seed_err}")


def get_mosaic_default_prompt():
    # Issue 184: Hub vault settings.json is authoritative (matching load_settings()
    # and /get-settings). Only fall back to local settings.json when the vault
    # file does not exist (hub unreachable); never let stale local ddma/settings.json
    # shadow the hub vault or the gold factory prompt.
    vault_path = vault_settings_path()
    if vault_path and os.path.exists(vault_path):
        try:
            v_data = safe_load_json(vault_path)
            if v_data and isinstance(v_data, dict):
                prompt = v_data.get("mosaic_default_prompt")
                if prompt and str(prompt).strip():
                    return prompt
        except Exception as ve:
            print(f"Warning: Failed to load vault settings.json for prompt: {ve}")
        return get_factory_mosaic_prompt()

    settings_path = "settings.json"
    if not os.path.exists(settings_path):
        alt_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "settings.json")
        if os.path.exists(alt_path):
            settings_path = alt_path
    if os.path.exists(settings_path):
        try:
            s_data = safe_load_json(settings_path)
            if s_data and isinstance(s_data, dict):
                prompt = s_data.get("mosaic_default_prompt")
                if prompt and str(prompt).strip():
                    return prompt
        except Exception as se:
            print(f"Warning: Failed to load settings.json for prompt: {se}")

    return get_factory_mosaic_prompt()


def get_factory_mosaic_prompt():
    """Shipped factory fallback for the Mosaic default prompt.

    Reads the tracked canonical copy (ddma/scratch/mosaic_factory_defaults.json,
    linked from GEMINI.md). Returns the stored settings value NEVER -- Reset
    uses this so it can recover even a poisoned stored prompt. If the backup
    file is missing, falls back to the hardcoded gold literal below (same text
    the backup file carries).
    """
    try:
        factory_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     "mosaic_factory_defaults.json")
        with open(factory_path, "r", encoding="utf-8") as ff:
            return json.load(ff)["mosaic_default_prompt"]
    except Exception:
        pass
    return (
        "MOTION DESIGN INSTRUCTIONS (YOUTUBE SHORTS - around 150 to 180 seconds long)\n"
        "\n"
        "- Cover the entire timeline of the video with Dan Koe-style motion graphics. Visual coverage must be active and persistent from 0:00 to the very last second with ZERO blank frames.\n"
        "\n"
        "- Maintain uniform graphic density across all segments.\n"
        "\n"
        "- Plan 10 to 12 continuous segments of roughly ~ 15 seconds each, perfectly mapped to the clip length. Each segment renders a dynamic diagrammatic graphic with changing visual steps and text reveals.\n"
        "\n"
        "- Assume background video is a blank black glossy screen (#000000). Keep persistent visuals (animations, conceptual geometry, or text) throughout. Segments must hand off to each other seamlessly like a relay race.\n"
        "\n"
        "- SEGMENT TITLES (required for the outline/TOC track): each segment must display exactly ONE persistent segment title of 3 to 5 words, same screen position and same style in every segment, visible for the whole segment. No competing titles, no extra text lines, no burned-in captions in the title zone. The title states the segment's single point (for example Frozen Weights or Market Selection).\n"
        "\n"
        "--------------------------------------------------\n"
        "PACING & ANIMATION RULES\n"
        "--------------------------------------------------\n"
        "- No static holds beyond 6 seconds. Introduce visual changes or step reveals every 2-4 seconds.\n"
        "- Use only basic transforms: opacity, position, scale. Keep animations single-property per element.\n"
        "- Prefer step-based reveals over continuous complex motion. Avoid preset/template animations.\n"
        "- No gaps in infographic coverage. Zero external asset dependencies."
    )


def build_mosaic_prompt_with_context(title, transcript=None, custom_instructions=None):
    mogr_base_rules = get_mosaic_default_prompt()
    prompt_content = (
        f"{mogr_base_rules}\n\n"
        "--------------------------------------------------\n"
        "DYNAMIC CLIP CONTEXT\n"
        "--------------------------------------------------\n"
        f"- Visual Theme / Topic: {title}"
    )
    if transcript:
        clean_transcript = transcript.strip()
        prompt_content += (
            f"\n- Audio Content Context (for visual inspiration and Dan Koe text reveals): {clean_transcript}"
        )
    if custom_instructions:
        prompt_content += f"\n- SPECIAL MOTION GRAPHICS INSTRUCTIONS: {custom_instructions}"
        
    return prompt_content


def get_gemini_default_prompt():
    return (
        "You are the Creative Remix Agent for Cutroom.\n"
        "Your task is to recast the segments, title, and bridge transition text of Clip {clip_num} in the plan.\n\n"
        "### Creative & Structural Rules:\n"
        "1. **Total Duration**: The total duration of the clip MUST be strictly under 2 minutes and 55 seconds (175 seconds).\n"
        "   Calculated as: `Total = Sum(segment_durations) - Sum(segment_crossfades)`.\n"
        "2. **Storyboard Structure**:\n"
        "   - Begin with a short welcome hook / high-power speech segment (10-20 seconds) from the transcript.\n"
        "   - Followed by a quick music sting (5.5 seconds long, 0.2s silence_before, 2.0s fade_out, 1.0s crossfade, 1.0 volume).\n"
        "   - Followed by the main audio segment (core deliberation + spoken outro teaser, entering at 100% full volume over the last 1.0s of the fading music sting).\n"
        "   - Followed by ending music (`deepDive-conclusion.mp3`, 5.5s, 0.2s silence_before, 2.0s fade_out, 0.0s crossfade, 1.0 volume).\n"
        "3. **Intro Card Title (STRICTLY MAX 3 WORDS for Clip 1+)**:\n"
        "   - For `Clip 0` (`num == 0`): Use the overarching Episode Title (e.g. \"What Exactly Is Reality?\"), rendered with `EPISODE <number>` and NO Part number.\n"
        "   - For `Clip 1+` (`num >= 1`): Title MUST be **STRICTLY MAXIMUM 3 WORDS** designed to capture attention — typically the scientific concept, scientist name, or core idea (e.g. \"8D Totality\", \"Sensory Split\", \"Division Algebras\", \"Quaternions\").\n"
        "4. **Outro Card Bridge Text (STRICTLY MAX 5 WORDS)**:\n"
        "   - Provide a single ultra-concise curiosity question/exclamation in \"bridge_text\" (a 1-element list of strings) that is **STRICTLY MAXIMUM 5 WORDS** (e.g. \"What is 8D Totality !\", \"Why Four Division Algebras ?\").\n"
        "   - NEVER write \"Coming up in Clip...\" or long story sentences because the hosts already speak that aloud in the audio!\n"
        "5. **Standalone Thought Integrity**: Every clip MUST stand on its own as a complete, coherent, and interesting statement.\n"
        "6. **Deep Dive Music Sting Restrictions**: Under NO circumstances use deepDive-strong in video clips (reserved strictly for the full podcast). Clip structure is always: Hook audio segment -> Mid music sting (alternating Bluesy Vibes and Howling) -> Body audio segment -> Outro music sting (deepDive-conclusion.mp3)."
    )


def get_gemini_episode_default_prompt():
    return (
        "You are the Executive Producer & AI Storyboard Curator for Cutroom.\n"
        "Your task is to analyze the full raw episode transcript and structure it into a sequence of high-engagement, standalone podcast/social video clips.\n\n"
        "### 🎬 EPISODE STORYBOARDING & CLIP DYNAMICS RULES:\n"
        "1. **0-Based Clip Numbering (`<ep>-0`, `<ep>-1`, ...)**:\n"
        "   - Number the Prologue / Cold Open clip (before hosts announce \"Clip 1\") as `\"num\": 0` (`<ep>-0`).\n"
        "   - Number all subsequent clips `\"num\": 1`, `\"num\": 2`, etc. (`<ep>-1`, `<ep>-2`, ...) so that clip numbers strictly mirror the spoken word (\"Clip 1\", \"Clip 2\", etc. in the transcript).\n"
        "2. **Strict Duration Limits**: Each clip MUST be between 60 seconds (1 minute) and 165 seconds (2 minutes 45 seconds). No clip may ever exceed 2 minutes 55 seconds (175 seconds).\n"
        "3. **Tripartite Spoken Flow & Music Stings**: Every clip is structured into: (1) Intro Title Card (1.5s), (2) Speech Punchline / Hook (10-20s audio segment), (3) Mid Music Sting (5.5s, alternating `Bluesy Vibes (Sting) - Doug Maxwell_Media Right Productions.mp3` and `Howling (Sting) - Gunnar Olsen.mp3`), (4) Core Deliberation + Spoken Outro Teaser Audio Segment, (5) Outro Music Sting (`deepDive-conclusion.mp3`, 5.5s), and (6) Outro Curiosity Question Card (5.0s).\n"
        "4. **Concise Intro Card Titles (MAX 3 WORDS for Clip 1+)**:\n"
        "   - For `Clip 0` (`num: 0`): Assign the overarching Episode Title (e.g. `\"What Exactly Is Reality?\"`), displayed with `EPISODE <number>` and NO Part number.\n"
        "   - For `Clip 1+` (`num >= 1`): Assign a title of **STRICTLY MAXIMUM 3 WORDS** designed to capture attention — typically the scientific concept, scientist name, or core idea (e.g. `\"8D Totality\"`, `\"Sensory Split\"`, `\"Division Algebras\"`, `\"Quaternions\"`). Drop leading articles like \"The\" if needed to stay ≤ 3 words.\n"
        "5. **Concise Outro Card Bridge Text (MAX 5 WORDS)**:\n"
        "   - Under `\"bridge_text\"` (a 1-element list of strings), provide an ultra-concise punchy question or exclamation of **STRICTLY MAXIMUM 5 WORDS** introducing the next clip's core concept (e.g. `[\"What is 8D Totality !\"]`, `[\"Why Four Division Algebras ?\"]`).\n"
        "   - NEVER write \"Coming up in the next clip...\" or multi-clause sentences because the hosts are already speaking that transition aloud!\n"
        "6. **Verbatim Word-Level Quote Anchors**: For each clip, output exact 3-7 word verbatim transcript quote fragments (`\"start_quote\"` and `\"end_quote\"`) matching the spoken transcript text so Cutroom snaps clip boundaries sample-accurately to Whisper word timestamps.\n\n"
        "### 📋 OUTPUT FORMAT (JSON ARRAY ONLY):\n"
        "Return ONLY a valid JSON array of clip objects with no markdown codeblock wrapping or extra conversational text:\n"
        "[\n"
        "  {\n"
        "    \"num\": 0,\n"
        "    \"title\": \"What Exactly Is Reality?\",\n"
        "    \"start_quote\": \"exact 3-7 words from start of prologue\",\n"
        "    \"end_quote\": \"exact 3-7 words from end of prologue\",\n"
        "    \"approx_start\": 0.0,\n"
        "    \"approx_end\": 135.0,\n"
        "    \"music\": \"Bluesy Vibes (Sting) - Doug Maxwell_Media Right Productions.mp3\",\n"
        "    \"music_volume\": 1.0,\n"
        "    \"bridge_text\": [\"What is 8D Totality !\"]\n"
        "  },\n"
        "  {\n"
        "    \"num\": 1,\n"
        "    \"title\": \"8D Totality\",\n"
        "    \"start_quote\": \"exact 3-7 words from start of clip 1\",\n"
        "    \"end_quote\": \"exact 3-7 words from end of clip 1\",\n"
        "    \"approx_start\": 135.0,\n"
        "    \"approx_end\": 275.0,\n"
        "    \"music\": \"Howling (Sting) - Gunnar Olsen.mp3\",\n"
        "    \"music_volume\": 1.0,\n"
        "    \"bridge_text\": [\"What Is Sensory Split ?\"]\n"
        "  }\n"
        "]"
    )




def build_gemini_prompt(project_id, clip_num, directive=None):
    plan_data = load_plan(project_id)
    if not plan_data:
        raise Exception(f"plan.json not found for project {project_id}.")
    
    target_clip = None
    preceding_locked_clips = []
    for c in plan_data:
        c_num = int(c.get("num", -1))
        if c_num == int(clip_num):
            target_clip = c
        elif c_num < int(clip_num) and c.get("locked"):
            preceding_locked_clips.append(c)
            
    # Limit context to the last 5 preceding locked clips and reverse their order
    # (so the penultimate/most recent clip appears first in the prompt)
    preceding_locked_clips = preceding_locked_clips[-5:]
    preceding_locked_clips.reverse()
    
    if not target_clip:
        raise Exception(f"Clip {clip_num} not found in project plan.")
    
    trans_path = os.path.join(project_dir, "transcription.json")
    if not os.path.exists(trans_path):
        raise Exception("transcription.json not found in project directory.")
    
    with open(trans_path, "r", encoding="utf-8") as f:
        trans_data = json.load(f)
    
    orig_start = None
    orig_end = None
    for seg in target_clip.get("segments", []):
        if seg.get("type") == "audio":
            s = float(seg.get("start", 0))
            e = float(seg.get("end", 0))
            if orig_start is None or s < orig_start:
                orig_start = s
            if orig_end is None or e > orig_end:
                orig_end = e
    
    if orig_start is None:
        orig_start = 0.0
        orig_end = 120.0
    
    neigh_start = max(0.0, orig_start - 10.0)
    neigh_end = orig_start + 600.0
    
    all_segments = trans_data.get("segments", [])
    neigh_lines = []
    for s in all_segments:
        s_start = float(s.get("start", 0))
        s_end = float(s.get("end", 0))
        if s_start >= neigh_start and s_end <= neigh_end:
            text = s.get("text", "").strip()
            neigh_lines.append(f"[{s_start:.2f} - {s_end:.2f}] {text}")
    neigh_text = "\n".join(neigh_lines)
    
    music_dir = "music"
    music_files = []
    if os.path.exists(music_dir):
        music_files = [f for f in os.listdir(music_dir) if f.lower().endswith(('.mp3', '.wav'))]
    
    base_instructions = get_gemini_default_prompt()
    if "{clip_num}" in base_instructions:
        base_instructions = base_instructions.replace("{clip_num}", str(clip_num))
        
    prompt = f"{base_instructions}\n"
    if directive:
        prompt += f"\n### IMPORTANT - USER REMIX DIRECTIVE (Follow this instruction strictly!):\n- {directive}\n\n"

    prompt += f"""### Preceding Locked Clips (Context):
{json.dumps(preceding_locked_clips, indent=2)}

### Transcript Segments in the Neighborhood:
# Formatted as: [start_time_seconds - end_time_seconds] Text
{neigh_text}

### Available Music Stings:
{json.dumps(music_files, indent=2)}

You MUST respond with a single JSON object for Clip {clip_num} matching the schema below. Do not include markdown code block formatting or explanations outside the JSON object:
{{
  "num": {clip_num},
  "title": "Recasted Clip Title",
  "bridge_text": [
    "Curiosity question?"
  ],
  "segments": [
    {{
      "type": "audio",
      "start": 0.0,
      "end": 45.5,
      "duration": 45.5,
      "text": "Exact text matching transcription segments"
    }},
    {{
      "type": "music",
      "music_file": "Bluesy Vibes (Sting) - Doug Maxwell_Media Right Productions.mp3",
      "duration": 4.5,
      "crossfade": 0.3,
      "volume": 1.0
    }}
  ],
  "locked": false
}}
"""
    return prompt



def get_storyboard_filepath(project_id: str, clip_num) -> str:
    project_dir = os.path.join("projects", project_id)
    storyboards_dir = os.path.join(project_dir, "storyboards")
    os.makedirs(storyboards_dir, exist_ok=True)
    return os.path.join(storyboards_dir, f"clip_{clip_num}_storyboard.json")


def generate_or_load_storyboard_data(project_id: str, clip_num, force_regen: bool = False, custom_directive: str = "") -> dict:
    filepath = get_storyboard_filepath(project_id, clip_num)
    
    if os.path.exists(filepath) and not force_regen and not custom_directive:
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("scenes") and len(data.get("scenes")) >= 2:
                    return data
        except Exception:
            pass

    plan_path = os.path.join("projects", project_id, "plan.json")
    plan_data = load_plan(project_id)
    if not plan_data and os.path.exists("plan.json"):
        print(f"WARNING: hub + cache plans empty for {project_id} -- reading root plan.json fallback (may be stale).")
        try:
            plan_data = safe_load_json("plan.json") or []
        except Exception as e:
            print(f"WARNING: root plan.json fallback unreadable ({e}) -- using empty plan.")
            plan_data = []
    t_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
    if not t_clip:
        raise Exception(f"Clip {clip_num} not found in plan {plan_path}")

    body_dur = float(t_clip.get("audio_duration") or t_clip.get("duration") or 120.0)
    existing_scenes = t_clip.get("infographic_scenes") or []
    
    if existing_scenes and not force_regen and not custom_directive:
        scenes = existing_scenes
    else:
        import manim_infographic_engine
        settings = load_settings()
        api_key = settings.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY")
        g_mod = genai if (HAS_GENAI and configure_gemini(api_key)) else None
        scenes = manim_infographic_engine.generate_pedagogical_storyboard(
            t_clip, body_duration=body_dur, intro_offset=1.5,
            custom_instructions=custom_directive, genai_mod=g_mod,
            force_regenerate=force_regen
        )
        t_clip["infographic_scenes"] = scenes
        save_plan(project_id, plan_data)

    storyboard_obj = {
        "_rule_engine": {
            "standard": "Feynman-Needham Pedagogical Standard",
            "canvas": "1080x1080 square Manim window, centered at y in [420, 1500] on 1080x1920 vertical canvas",
            "theme": "Pure Monochrome Shining White (#FFFFFF, #E2E8F0) on Black Glossy Background (#000000)",
            "pacing": "Minimum 2-4 visual changes per minute (~15-second pacing, 8-12 scenes for 120-180s clip)",
            "visual_philosophy": "Super-Dumb bold figurative storytelling. Zero small telemetry/data clutter.",
            "line_weights": "Bold 4px-14px lines with luminous glows. No super-thin lines.",
            "safe_zones": "Captions at y≈500..555. Top chrome y in [0, 450] strictly clear.",
            "archetypes_guide": {
                "balance_scale": "Fulcrum, economic equilibrium, burn vs revenue",
                "leaky_bucket": "Thermodynamic loss, inflow vs drainage",
                "funnel_filter": "Bottlenecks, selection, throughput compression",
                "flywheel_gear": "Compounding loops, rotational inertia, acceleration",
                "network_artery": "Interconnection, trade routes vs isolation fallacy",
                "foundation_stack": "Solid base vs fragile top layers",
                "robot_unplugged": "The physical robot fallacy (dead battery, missing plug)",
                "circuit_switch": "Logic gate, threshold barrier, state trigger",
                "pulse_resonance": "Frequency alignment, acoustic harmony, signal clarity",
            "teenager_basement": "Genius teenager coding in basement with happy tail-wagging dog"
            }
        },
        "clip_num": int(clip_num),
        "clip_title": t_clip.get("title", ""),
        "total_duration": round(body_dur, 2),
        "custom_directive": custom_directive,
        "scenes": scenes
    }

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(storyboard_obj, f, indent=2)

    return storyboard_obj


_H2_MANIM_JOBS = {}
_H2_MANIM_JOB_LOCK = threading.Lock()
_H2_MANIM_JOB_SEQ = [0]
_H2_RENDER_PROGRESS = {}


def _h2_prog(project_id, clip_num, pct, stage):
    """Render-pipeline telemetry: shared progress map + server-log line."""
    _H2_RENDER_PROGRESS[(str(project_id), str(clip_num))] = (pct, stage)
    print("[manim-job] %s clip %s: %d%% %s"
          % (project_id, clip_num, pct, stage), flush=True)


def _h2_manim_job_new(project_id, clip_num):
    with _H2_MANIM_JOB_LOCK:
        _H2_MANIM_JOB_SEQ[0] += 1
        job_id = "manim-%s-%s-%d" % (project_id, clip_num, _H2_MANIM_JOB_SEQ[0])
        _H2_MANIM_JOBS[job_id] = {"job_id": job_id, "project_id": str(project_id),
                                  "clip_num": str(clip_num), "state": "running",
                                  "progress": 0, "stage": "queued",
                                  "detail": None, "error": None}
        while len(_H2_MANIM_JOBS) > 100:
            _H2_MANIM_JOBS.pop(next(iter(_H2_MANIM_JOBS)))
    return job_id


def _h2_manim_job_set(job_id, **kw):
    with _H2_MANIM_JOB_LOCK:
        job = _H2_MANIM_JOBS.get(job_id)
        if job is not None:
            job.update(kw)


def _h2_manim_job_get(job_id):
    with _H2_MANIM_JOB_LOCK:
        job = _H2_MANIM_JOBS.get(job_id)
        return dict(job) if job else None


def _h2_manim_async_run(job_id, url, body):
    """Background thread for an accepted async design: replay the sync
    request against this same server (threaded server: no deadlock) and
    record the outcome on the job. Never raises out of the thread."""
    import urllib.error as _urlerr
    import urllib.request as _urlreq
    try:
        req = _urlreq.Request(url, data=body,
                              headers={"Content-Type": "application/json"},
                              method="POST")
        try:
            with _urlreq.urlopen(req, timeout=1800) as r:
                detail = json.loads(r.read().decode("utf-8"))
        except _urlerr.HTTPError as he:
            err_msg = str(he)
            try:
                raw_err = he.read().decode("utf-8", "replace")
                parsed_err = json.loads(raw_err)
                if isinstance(parsed_err, dict) and parsed_err.get("error"):
                    err_msg = str(parsed_err.get("error"))
                elif raw_err.strip():
                    err_msg = raw_err.strip()
            except Exception:
                pass
            raise RuntimeError(err_msg[:500])
        if isinstance(detail, dict) and detail.get("success") is False:
            raise RuntimeError(str(detail.get("error", "curator refused"))[:500])
        art_path = (detail or {}).get("artifact") if isinstance(detail, dict) else None
        if not art_path or not os.path.exists(art_path) or os.path.getsize(art_path) <= 0:
            raise RuntimeError(f"Manim render completed without producing a non-empty video file ({art_path or 'no artifact path'})")
        _h2_manim_job_set(job_id, state="done", progress=100,
                            stage="done", detail=detail, error=None)
    except Exception as e:
        _h2_manim_job_set(job_id, state="failed", error=str(e)[:500])




def _normalize_loopback_host(host_header: str) -> str:
    """Extract hostname from an HTTP Host header and normalize loopback
    addresses (127.0.0.1, ::1, [::1], empty) to 'localhost' (Issue 180).
    Non-loopback LAN/Docker/cloud hostnames are returned unchanged."""
    raw = (host_header or "").strip()
    if raw.startswith("["):
        end = raw.find("]")
        host = raw[1:end] if end != -1 else raw.strip("[]")
        is_ipv6 = True
    else:
        if raw.count(":") > 1:
            host = raw
            is_ipv6 = True
        else:
            host = raw.split(":", 1)[0]
            is_ipv6 = False
    low = host.strip().lower()
    if not low or low in ("127.0.0.1", "::1", "localhost"):
        return "localhost"
    return f"[{host}]" if is_ipv6 else host


def suggest_toc_keywords(project_id, clip_num):
    """Keyword-map TOC suggestion for the configurator box (Issue 204).

    Returns (result_dict, None) on success or (None, visible_error).
    No Mosaic run, no OCR, no Tesseract, no Gemini. Never triggers a run.
    """
    import toc_keywords as _kw
    import spec_h2_composite_assembler as _h2a
    try:
        plan = load_plan(project_id) or []
    except Exception as e:
        return None, "episode plan unreadable: %s" % str(e)[:200]
    clip = next((c for c in plan
                 if str(c.get("num")) == str(clip_num)), None) or {}
    if not clip:
        return None, ("clip %s not found in %s - open the clip in Cutroom "
                      "first." % (clip_num, project_id))
    ep_str = str(project_id).replace("episode_", "")
    hub_root = resolve_dd_hub_root()
    timed, _cap_src = _h2a.resolve_clip_timed_words(
        clip, ep=ep_str, ddma_dir=DDMA_DIR, dd_hub_root=hub_root)
    others = [_h2a.resolve_clip_text(c, ep=ep_str, ddma_dir=DDMA_DIR, dd_hub_root=hub_root)
              for c in plan if str(c.get("num")) != str(clip_num)]
    try:
        body = float(clip.get("audio_duration") or clip.get("duration") or 120.0)
    except (TypeError, ValueError):
        body = 120.0
    _where = "ep %s clip %s" % (
        str(project_id).replace("episode_", ""), clip_num)
    try:
        kw = _kw.extract_keyword_toc(timed, body, title=clip.get("title"),
                                     other_texts=others)
    except Exception as e:
        return None, ("TOC keywords %s: %s" % (_where, str(e)[:400]))
    return {"title": str(clip.get("title") or "Deep Dive"),
            "items": kw["items"], "times": kw["times"],
            "source": kw["source"]}, None


BEATS_BASE = os.environ.get("BEATS_BASE", "http://127.0.0.1:8001")


def _parallel_toc_enabled(target_clip):
    """Issue 292: parallel Manim defaults ON.

    Only an explicit ``parallel_toc: false`` plan flag opts out (the
    Cutroom toggle writes it). Absent/True/any other value = on.
    """
    try:
        return (target_clip or {}).get("parallel_toc", True) is not False
    except Exception:
        return True


def _normalize_parallel_id(project_id):
    """Issue 293: id variants (episode_253, 253, ' 253 ', 253.md) one form."""
    try:
        s = str(project_id or "").strip()
        s = s[:-3] if s.lower().endswith(".md") else s
        s = s.lstrip("_").strip()
        if s.lower().startswith("episode_"):
            s = s[len("episode_"):]
        return s.strip()
    except Exception:
        return ""


def _editing_audio_segments(target_clip):
    """Audio segments with parsed bounds (engine truth: start/end as-is)."""
    out = []
    for i, seg in enumerate(target_clip.get("segments") or []):
        if not isinstance(seg, dict):
            continue
        if (seg.get("type") or "audio") != "audio":
            continue
        try:
            s = float(seg.get("start"))
            e = float(seg.get("end"))
        except (TypeError, ValueError):
            continue
        if e > s:
            out.append((i, s, e))
    return out


def _editing_transcript_words(ep_num):
    """Episode transcript words (episode-based), or [] when unavailable."""
    cands = [os.path.join("projects", "episode_%s" % ep_num, "transcription.json"),
             os.path.join("docs", "episodes", str(ep_num), "transcription.json"),
             "transcription.json"]
    for p in cands:
        if p and os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                out = []
                for seg in data.get("segments", []):
                    for w in seg.get("words", []):
                        if isinstance(w, dict) and str(w.get("word") or "").strip():
                            try:
                                out.append({"word": str(w.get("word")).strip(),
                                            "start": float(w.get("start", 0)),
                                            "end": float(w.get("end", w.get("start", 0)))})
                            except (TypeError, ValueError):
                                continue
                if out:
                    return out
            except Exception:
                continue
    return []


def _editing_current_words(target_clip, ep_num=None):
    """Issue 294: words coherent with the CURRENT excision set.

    Derived from the episode transcript through the same
    _apply_excisions_to_words_by_segment mapping the compile path uses
    (ddma.extract_clip_words), so the served words are identical before and
    after compile — no vintage guessing. Falls back to the stored
    _caption_words when the transcript is unavailable. Pure; read-only;
    deterministic. Returns (words, vintage) with vintage one of
    "transcript" | "stored" | "none".
    """
    segs = target_clip.get("segments") or []
    exc = target_clip.get("excisions") or []
    if ep_num is not None:
        ep_words = _editing_transcript_words(ep_num)
        if ep_words:
            try:
                import ddma as _engine
                mapped = _engine._apply_excisions_to_words_by_segment(
                    segs, ep_words, exc)
                return ([{"word": w["word"], "start": w["start"], "end": w["end"]}
                         for w in mapped
                         if isinstance(w, dict) and w.get("word") is not None],
                        "transcript")
            except Exception:
                pass
    stored = []
    for w in (target_clip.get("_caption_words") or []):
        if not isinstance(w, dict) or w.get("word") is None:
            continue
        try:
            stored.append({"word": str(w.get("word")),
                           "start": float(w.get("start", 0)),
                           "end": float(w.get("end", w.get("start", 0)))})
        except (TypeError, ValueError):
            continue
    return (stored, "stored" if stored else "none")


def _editing_body_pieces(target_clip, exc_override=None):
    """Issue 294: body-timeline pieces for word-anchored editing.

    Mirrors the JS calculateClipAudioDuration cursor walk (audio pieces in
    plan order with current excisions subtracted; music stings advance the
    cursor and shift the following speech back by crossfade, exactly like
    the client). Returns (pieces, body_total) where pieces are
    (body_start, body_end, seg_index, ep_start, ep_end), body in seconds.
    Word times are body-relative (0 = first piece start). exc_override
    replaces the clip's excisions (used for pre-delete coordinates).
    """
    import draft_waveform as _dw
    segs = target_clip.get("segments") or []
    exc = target_clip.get("excisions") if exc_override is None else exc_override
    exc = exc or []
    pieces = []
    t_cursor = 0.0
    max_end = 0.0
    _all_cuts = _editing_merged_cuts(target_clip) if exc_override is None else []
    for idx, seg in enumerate(segs):
        if not isinstance(seg, dict):
            continue
        stype = seg.get("type") or "audio"
        if stype == "audio":
            try:
                s_start = float(seg.get("start"))
                s_end = float(seg.get("end"))
            except (TypeError, ValueError):
                try:
                    s_start = 0.0
                    s_end = s_start + float(seg.get("duration") or 0)
                except (TypeError, ValueError):
                    continue
            if not s_end > s_start:
                continue
            seg_exc = [x for x in exc
                       if isinstance(x, dict)
                       and str(x.get("seg_index")) == str(idx)]
            try:
                cuts = _dw.subtract_excisions_from_interval(
                    s_start, s_end, seg_exc)
            except Exception:
                cuts = [(s_start, s_end)]
            if idx > 0 and isinstance(segs[idx - 1], dict) \
                    and (segs[idx - 1].get("type") or "") == "music":
                try:
                    cf = float(segs[idx - 1].get("crossfade", 1.0))
                except (TypeError, ValueError):
                    cf = 1.0
                t_speech = max(0.0, t_cursor - max(0.0, cf))
            else:
                t_speech = t_cursor
            t = t_speech
            for p_a, p_b in cuts:
                d = max(0.0, p_b - p_a)
                pieces.append((round(t, 4), round(t + d, 4), idx,
                               round(p_a, 4), round(p_b, 4)))
                t += d
            # JS pill parity: 5ms interior anti-click crossfade per join.
            try:
                _s0 = float(seg.get("start"))
                _e0 = float(seg.get("end"))
                _inland = 0
                for (_ci, _ca, _cb) in _all_cuts:
                    if _ci == idx and _ca > _s0 + 0.01 and _cb < _e0 - 0.01:
                        _inland += 1
                t = max(t_speech, t - 0.005 * _inland)
            except (TypeError, ValueError):
                pass
            t_cursor = t
            max_end = max(max_end, t_cursor)
        elif stype == "music":
            try:
                dur_m = float(seg.get("duration", 5.5))
            except (TypeError, ValueError):
                dur_m = 5.5
            sil = seg.get("silence_before", seg.get("gap", 0.2))
            try:
                sil_before = max(0.0, float(sil))
            except (TypeError, ValueError):
                sil_before = 0.0
            t_cursor = t_cursor + sil_before + max(0.0, dur_m)
            max_end = max(max_end, t_cursor)
    return pieces, round(max_end, 4)


def _editing_merged_cuts(target_clip):
    """Per-segment merged excision cuts [(seg_index, a, b)] episode base."""
    exc = target_clip.get("excisions") or []
    by_seg = {}
    for x in exc:
        if not isinstance(x, dict):
            continue
        try:
            i = int(x.get("seg_index", -1))
            a = float(x.get("start_s", x.get("start", 0.0)))
            b = float(x.get("end_s", x.get("end", 0.0)))
        except (TypeError, ValueError):
            continue
        if b > a + 0.002:
            by_seg.setdefault(i, []).append((a, b))
    cuts = []
    for i in sorted(by_seg):
        merged = []
        for a, b in sorted(by_seg[i]):
            if merged and a <= merged[-1][1] + 0.002:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        cuts.extend((i, a, b) for a, b in merged)
    return cuts


def _editing_joins(target_clip):
    """Issue 294 Req 2: join list from current excisions.

    Each interior cut yields one 5ms-crossfade join:
    {body, before_ep, after_ep, seg_index, entry}. Edge trims yield none.
    Body positions come from the piece map (undeducted accumulation;
    ±5ms vs the deducted duration total — below word-timing precision).
    """
    pieces, _total = _editing_body_pieces(target_clip)
    seg_bounds = {}
    for i, s, e in _editing_audio_segments(target_clip):
        seg_bounds[i] = (s, e)
    joins = []
    for i, a, b in _editing_merged_cuts(target_clip):
        s0, e0 = seg_bounds.get(i, (None, None))
        if s0 is None:
            continue
        if a <= s0 + 0.01 or b >= e0 - 0.01:
            continue  # edge trim: no interior join
        body_at_a = None
        entry = ""
        for (bs, be, si, ps, pe) in pieces:
            if si == i and ps - 0.001 <= a <= pe + 0.001:
                body_at_a = bs + max(0.0, a - ps)
            if si == i and ps - 0.001 <= b <= pe + 0.001:
                for x in (target_clip.get("excisions") or []):
                    try:
                        if int(x.get("seg_index", -1)) == i \
                                and abs(float(x.get("start_s", x.get("start", 0))) - a) < 0.01 \
                                and abs(float(x.get("end_s", x.get("end", 0))) - b) < 0.01:
                            entry = str(x.get("entry") or "")
                            break
                    except (TypeError, ValueError):
                        continue
        if body_at_a is None:
            # Cut ate the piece start: join sits at the first surviving
            # piece boundary at/after b in this segment.
            for (bs, be, si, ps, pe) in pieces:
                if si == i and ps >= b - 0.001:
                    body_at_a = bs
                    break
        joins.append({"body": round(body_at_a, 3) if body_at_a is not None else None,
                      "before_ep": round(a, 3), "after_ep": round(b, 3),
                      "seg_index": i, "entry": entry})
    joins.sort(key=lambda j: (j["body"] if j["body"] is not None else 1e12,
                              j["before_ep"]))
    return joins


def _editing_ledger(target_clip):
    """Issue 294 Req 3: removed-parts ledger from plan excisions.

    Groups new-style records by entry id; legacy records without an entry
    id each form their own row. Item: {entry, text, seconds, start_body,
    end_body, start_ep, end_ep}. Text is the stored removed text (captured
    at delete time — excised words are gone from the word list afterwards,
    so they cannot be re-derived). Display body range is pre-delete
    coordinates: the join point (where the cut starts in the current body)
    plus the removed seconds.
    """
    joins = _editing_joins(target_clip)
    by_entry = {}
    order = []
    legacy_idx = 0
    for x in (target_clip.get("excisions") or []):
        if not isinstance(x, dict):
            continue
        e = str(x.get("entry") or "")
        if not e:
            legacy_idx += 1
            e = "legacy-%d" % legacy_idx
        if e not in by_entry:
            by_entry[e] = []
            order.append(e)
        by_entry[e].append(x)
    ledger = []
    for e in order:
        recs = by_entry[e]
        try:
            ep_a = min(float(r.get("start_s", r.get("start", 0))) for r in recs)
            ep_b = max(float(r.get("end_s", r.get("end", 0))) for r in recs)
        except (TypeError, ValueError):
            continue
        secs = round(sum(max(0.0, float(r.get("end_s", r.get("end", 0)))
                             - float(r.get("start_s", r.get("start", 0))))
                         for r in recs), 3)
        texts = [str(r.get("text") or "").strip() for r in recs
                 if str(r.get("text") or "").strip()]
        jb = None
        for j in joins:
            if j["entry"] == e or (e.startswith("legacy-") and
                    abs(j["before_ep"] - ep_a) < 0.02 and abs(j["after_ep"] - ep_b) < 0.02):
                jb = j["body"]
                break
        ledger.append({"entry": e, "text": " ".join(texts)[:300],
                       "seconds": secs,
                       "start_ep": round(ep_a, 3), "end_ep": round(ep_b, 3),
                       "start_body": jb,
                       "end_body": round(jb + secs, 3) if jb is not None else None})
    return ledger


def _editing_duration(target_clip, plan_clips):
    """Predicted clip duration incl intro + outro (mirrors the JS pill)."""
    _pieces, body = _editing_body_pieces(target_clip)
    if body <= 0:
        return 0.0
    try:
        intro = float(target_clip.get("intro_offset", 1.7) or 1.7)
    except (TypeError, ValueError):
        intro = 1.7
    try:
        nums = [int(c.get("num")) for c in (plan_clips or [])
                if isinstance(c, dict) and str(c.get("num")).lstrip("-").isdigit()]
        is_last = bool(nums) and int(target_clip.get("num")) == max(nums)
    except (TypeError, ValueError):
        is_last = False
    return round(max(0.0, body + intro + (0.0 if is_last else 4.0)), 2)


def _persist_parallel_design(project_id, clip_num, group, status):
    """Best-effort plan persist of the parallel-design state (reattachable).

    Load-fresh + save with retries; never raises (a persist failure must
    not touch the Mosaic run or the design post). Records an updated_at
    trace so the status endpoint can show hook history (Issue 293).
    """
    try:
        import datetime as _dt
        stamp = _dt.datetime.now().astimezone().isoformat(timespec="seconds")
    except Exception:
        stamp = ""
    try:
        for _ in range(3):
            try:
                plan = load_plan(project_id, writer="curator") or []
                tc = next((c for c in plan
                           if str(c.get("num")) == str(clip_num)), None)
                if tc is None:
                    return
                tc["parallel_design_group"] = group or ""
                tc["parallel_design_status"] = str(status or "")[:500]
                tc["parallel_design_updated_at"] = stamp
                save_plan(project_id, plan, writer="curator")
                return
            except Exception:
                continue
    except Exception:
        pass


def _maybe_parallel_toc_design(project_id, clip_num, target_clip, _post=None):
    """Issue 287 Req 1 / Issue 292 default-on: a Cutroom Mosaic trigger also
    starts Beats TOC work.

    On unless the clip explicitly opts out (plan flag ``parallel_toc:
    false`` from the Cutroom toggle). Skipped when a stored storyboard
    already exists — the user's design wins, never replaced by the auto
    cast. When on: fire-and-forget POST to Beats /api/beats/design_artifacts
    {ep, clip_num, kind toc} (10s timeout, best-effort, never raises) plus
    the deterministic transcript-only toc_preview computed in-process.
    The group id + status persist to the plan (reattachable after
    navigation or a Beats restart). Never starts, stops, or otherwise
    touches Mosaic runs. Returns a short status string for the trigger
    response.
    """
    if not _parallel_toc_enabled(target_clip):
        _persist_parallel_design(project_id, clip_num, "", "off (toggle)")
        return "off (toggle)"
    try:
        _sb = get_storyboard_filepath(project_id, clip_num)
        if _sb and os.path.exists(_sb):
            _persist_parallel_design(project_id, clip_num, "",
                                     "skipped (stored design present)")
            return "skipped (stored design present)"
    except Exception:
        pass
    try:
        preview, err = suggest_toc_keywords(project_id, clip_num)
    except Exception as e:
        _persist_parallel_design(project_id, clip_num, "",
                                 "preview-failed: %s" % e)
        return "preview-failed: %s" % e
    if err or not preview:
        _persist_parallel_design(project_id, clip_num, "",
                                 "preview-failed: %s" % (err or "no titles"))
        return "preview-failed: %s" % (err or "no titles")
    poster = _post or requests.post
    try:
        ep_num = str(project_id).replace("episode_", "")
        r = poster("%s/api/beats/design_artifacts" % BEATS_BASE,
                   json={"ep": ep_num, "clip_num": int(clip_num),
                         "kind": "toc"},
                   timeout=10)
        detail = {}
        try:
            if "application/json" in (r.headers.get("content-type", "")):
                detail = r.json() or {}
        except Exception:
            detail = {}
        gid = detail.get("group", "")
        status = "started group %s (%d titles: %s)" % (
            gid, len(preview.get("items", [])),
            ", ".join(preview.get("items", [])[:6]))
        _persist_parallel_design(project_id, clip_num, gid, status)
        return status
    except Exception as e:
        status = "design-post failed (Mosaic run unaffected): %s" % e
        _persist_parallel_design(project_id, clip_num, "", status)
        return status


def _resolve_hub_audio_readonly(ep_str, hub_root=None):
    """Issue 213: Locate canonical episode audio on dd_hub without copying/writing.
    Prefers continuous .m4a (GEMINI.md invariant) over .mp3/.wav."""
    if not ep_str:
        return None
    hr = hub_root if hub_root is not None else resolve_dd_hub_root()
    if not hr:
        return None
    cand_dirs = [
        os.path.join(hr, "inputs", str(ep_str)),
        os.path.join(hr, "agy_inputs", str(ep_str)),
        os.path.join(hr, "episodes", str(ep_str)),
    ]
    for d in cand_dirs:
        if not os.path.isdir(d):
            continue
        files = sorted(os.listdir(d))
        for ext in (".m4a", ".wav", ".mp3"):
            exact = f"{ep_str}{ext}"
            if exact in files:
                return os.path.join(d, exact)
            for fn in files:
                if fn.lower().endswith(ext) and not fn.startswith(f"{ep_str}-"):
                    return os.path.join(d, fn)
    return None


def _hub_project_info_readonly(ep_str, hub_root=None):
    """Issue 213: Synthesize a read-only Cutroom project descriptor for a hub episode."""
    hr = hub_root if hub_root is not None else resolve_dd_hub_root()
    pid = ep_str if str(ep_str).startswith("episode_") else f"episode_{ep_str}"
    audio_p = _resolve_hub_audio_readonly(ep_str, hub_root=hr)
    audio_fname = os.path.basename(audio_p) if audio_p else f"{ep_str}.m4a"
    return {
        "id": pid,
        "name": f"Episode {ep_str}",
        "title": f"Episode {ep_str}",
        "audio_filename": audio_fname,
        "audio_file": audio_fname,
        "status": "ready",
        "source": "hub",
    }


def discover_projects(projects_dir="projects", hub_root=None):
    """Issue 213: Hub-first read-only project discovery (parity with Beats list_workspace_episodes).

    Returns local projects merged with hub episodes/<ep>/plan.json entries, sorted
    ascending by numeric episode id then non-numeric id. Never writes, heals, or
    renders. Surfaces malformed hub plan.json visibly as status='error'.
    """
    by_id = {}
    if projects_dir and os.path.isdir(projects_dir):
        for folder in sorted(os.listdir(projects_dir)):
            info_path = os.path.join(projects_dir, folder, "project_info.json")
            if os.path.isfile(info_path):
                try:
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                    if isinstance(info, dict):
                        pid = str(info.get("id") or folder)
                        info.setdefault("id", pid)
                        by_id[pid] = info
                except Exception as e:
                    print(f"Error reading info for project {folder}: {e}")

    hr = hub_root if hub_root is not None else resolve_dd_hub_root()
    hub_eps_dir = os.path.join(hr, "episodes") if hr else None
    if hub_eps_dir and os.path.isdir(hub_eps_dir):
        for name in sorted(os.listdir(hub_eps_dir)):
            ep_dir = os.path.join(hub_eps_dir, name)
            plan_file = os.path.join(ep_dir, "plan.json")
            if not os.path.isfile(plan_file):
                continue
            ep_str = name[len("episode_"):] if name.startswith("episode_") else name
            pid = f"episode_{ep_str}"
            plan_err = None
            try:
                with open(plan_file, "r", encoding="utf-8-sig") as pf:
                    parsed = json.load(pf)
                if not isinstance(parsed, list):
                    plan_err = f"Malformed plan.json on hub for Episode {ep_str}: expected JSON list"
            except Exception as pe:
                plan_err = f"Malformed plan.json on hub for Episode {ep_str}: {pe}"

            if pid not in by_id:
                entry = _hub_project_info_readonly(ep_str, hub_root=hr)
                if plan_err:
                    entry["status"] = "error"
                    entry["error"] = plan_err
                by_id[pid] = entry
            elif plan_err:
                entry = dict(by_id[pid])
                entry["status"] = "error"
                entry["error"] = plan_err
                by_id[pid] = entry

    def _sort_key(item):
        pid = str(item.get("id") or "")
        tail = pid[len("episode_"):] if pid.startswith("episode_") else pid
        return (0, int(tail), pid) if tail.isdigit() else (1, 0, pid)

    return sorted(by_id.values(), key=_sort_key)


# ---------------------------------------------------------------------------
# Issue 209 — Async Draft Baseline compile + Waveform Fine-Tuner backend
# ---------------------------------------------------------------------------
_DRAFT_JOBS = {}
_DRAFT_JOBS_LOCK = threading.Lock()


def _resolve_canonical_plan_and_audio(project_id):
    """Hub-first read-only resolution of canonical plan.json and episode audio.

    Never writes/heals on view and never falls back to stale root plan.json.
    """
    ep_num = str(project_id).replace("episode_", "")
    hub_plan_p, _hub_meta_p = _hub_plan_paths(ep_num)
    local_plan_p = os.path.join("projects", project_id, "plan.json")
    if hub_plan_p and os.path.exists(hub_plan_p):
        plan_path = hub_plan_p
    elif os.path.exists(local_plan_p):
        plan_path = local_plan_p
    else:
        raise FileNotFoundError(f"Canonical plan.json not found on hub or locally for {project_id}.")

    info_path = os.path.join("projects", project_id, "project_info.json")
    p_info = {}
    if os.path.exists(info_path):
        try:
            with open(info_path, "r", encoding="utf-8") as f_info:
                p_info = json.load(f_info)
        except Exception:
            p_info = {}
    else:
        p_info = _hub_project_info_readonly(ep_num) or {}

    audio_file = get_project_canonical_audio_path(os.path.join("projects", project_id), project_id, p_info)
    if not audio_file or not os.path.exists(audio_file):
        audio_file = _resolve_hub_audio_readonly(ep_num)
    return ep_num, plan_path, p_info, audio_file


def _precision_cache_version():
    try:
        import whisper_precision as _wp
        return str(getattr(_wp, "CACHE_VERSION", "v1"))
    except Exception:
        return "v1"


def _draft_clip_sig(clip, ep_title=""):
    """Issue 224 + Issue 227: Hash ONLY the canonical INPUTS to Draft compile
    plus whisper_precision.CACHE_VERSION (so upgrading precision tail-polish
    automatically invalidates stale pre-upgrade -draft.mp4 caches instead of
    serving old audio or stalling /draft-waveform on a cold cache miss)."""
    import hashlib
    return hashlib.md5(json.dumps({
        "title": clip.get("title", ""),
        "ep_title": ep_title,
        "bridge_text": clip.get("bridge_text", ""),
        "segments": clip.get("segments", []),
        "excisions": clip.get("excisions", []),
        "text": clip.get("text", ""),
        "precision_version": _precision_cache_version(),
    }, sort_keys=True).encode("utf-8")).hexdigest()


def _precision_input_sig(clip):
    """Issue 224 + Issue 227: Shared Whisper 2nd-pass input signature across
    Audio dialog and Draft (includes whisper_precision.CACHE_VERSION)."""
    import hashlib
    return hashlib.md5(json.dumps({
        "segments": clip.get("segments", []),
        "excisions": clip.get("excisions", []),
        "precision_version": _precision_cache_version(),
    }, sort_keys=True).encode("utf-8")).hexdigest()


def _precision_sig_path(ep_num, clip_num):
    return os.path.join("clips", f"{ep_num}-{clip_num}.precision.sig")


def _read_precision_sig(ep_num, clip_num):
    p = _precision_sig_path(ep_num, clip_num)
    try:
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return f.read().strip()
    except Exception:
        pass
    return ""


def _write_precision_sig(ep_num, clip_num, sig):
    try:
        os.makedirs("clips", exist_ok=True)
        with open(_precision_sig_path(ep_num, clip_num), "w", encoding="utf-8") as f:
            f.write(str(sig or ""))
    except Exception:
        pass


def _draft_sig_path(ep_num, clip_num):
    return os.path.join("clips", f"{ep_num}-{clip_num}.draft.sig")


def _read_draft_sig(ep_num, clip_num):
    p = _draft_sig_path(ep_num, clip_num)
    try:
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return f.read().strip()
    except Exception:
        pass
    return ""


def _write_draft_sig(ep_num, clip_num, sig):
    try:
        os.makedirs("clips", exist_ok=True)
        with open(_draft_sig_path(ep_num, clip_num), "w", encoding="utf-8") as f:
            f.write(str(sig or ""))
    except Exception:
        pass


def _draft_job_snapshot(project_id, clip_num):
    """Issue 219: Single non-contradictory Draft status + fingerprint cache validity.

    Statuses: 'ready' (only when cache_valid), 'running' (with live %), 'failed', 'idle'.
    Never emits contradictory 'Stale Draft + Draft ready'.
    """
    key = (str(project_id), str(clip_num))
    ep_num = str(project_id).replace("episode_", "")
    out_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}-draft.mp4")
    has_file = os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 10000
    with _DRAFT_JOBS_LOCK:
        job = dict(_DRAFT_JOBS.get(key) or {})

    current_sig = ""
    try:
        _ep, plan_path, p_info, _af = _resolve_canonical_plan_and_audio(project_id)
        with open(plan_path, "r", encoding="utf-8") as pf:
            pdata = json.load(pf)
        clip = next((c for c in pdata if str(c.get("num")) == str(clip_num)), None)
        if clip:
            ep_title = p_info.get("title") or p_info.get("name") or ""
            current_sig = _draft_clip_sig(clip, ep_title)
    except Exception:
        pass

    stored_sig = job.get("compiled_sig") or _read_draft_sig(ep_num, clip_num)
    cache_valid = bool(has_file and current_sig and stored_sig and (stored_sig == current_sig))

    if job.get("status") == "running":
        job["cache_valid"] = False
        job["stale"] = False
        return job

    if job.get("status") == "failed":
        job["cache_valid"] = False
        job["stale"] = False
        return job

    if cache_valid:
        return {
            "status": "ready",
            "cache_valid": True,
            "stale": False,
            "progress": 100,
            "stage": "Ready",
            "video_url": f"/clips/{ep_num}-{clip_num}-draft.mp4?t={int(os.path.getmtime(out_mp4) * 1000)}",
            "error": "",
            "compiled_sig": stored_sig,
        }

    return {
        "status": "idle",
        "cache_valid": False,
        "stale": False,
        "progress": 0,
        "stage": "Compile needed" if has_file else "Not compiled yet",
        "video_url": "",
        "error": "",
        "compiled_sig": "",
    }


def _start_async_draft_compile(project_id, clip_num, force=False, skip_whisper=False):
    key = (str(project_id), str(clip_num))
    ep_num = str(project_id).replace("episode_", "")

    if not force:
        snap = _draft_job_snapshot(project_id, clip_num)
        if snap.get("status") == "ready" and snap.get("cache_valid"):
            return snap

    with _DRAFT_JOBS_LOCK:
        existing = _DRAFT_JOBS.get(key)
        if existing and existing.get("status") == "running":
            return dict(existing)
        state = {
            "status": "running",
            "cache_valid": False,
            "progress": 5,
            "stage": "Resolving canonical hub plan & audio...",
            "stage_label": "Init",
            "video_url": "",
            "error": "",
            "stale": False,
            "started_at": time.time(),
            "compiled_sig": "",
        }
        _DRAFT_JOBS[key] = state

    def _set(pct, stage, **extra):
        with _DRAFT_JOBS_LOCK:
            cur = _DRAFT_JOBS.get(key, {})
            cur["progress"] = pct
            cur["stage"] = stage
            cur.update(extra)
            _DRAFT_JOBS[key] = cur

    def _worker():
        try:
            _ep, plan_path, p_info, audio_file = _resolve_canonical_plan_and_audio(project_id)
            if not audio_file or not os.path.exists(audio_file):
                raise FileNotFoundError(f"Episode audio source missing on hub and locally for {project_id}.")
            with open(plan_path, "r", encoding="utf-8") as pf:
                pdata = json.load(pf)
            clip = next((c for c in pdata if str(c.get("num")) == str(clip_num)), None)
            if not clip:
                raise ValueError(f"Clip {clip_num} not found in canonical plan {plan_path}.")
            ep_title = p_info.get("title") or p_info.get("name") or ""
            sig = _draft_clip_sig(clip, ep_title)
            prec_sig = _precision_input_sig(clip)

            # Issue 224: Reuse Audio dialog's Whisper 2nd-pass precision result
            # whenever (segments, excisions) are unchanged!
            reused_precision = bool(prec_sig and _read_precision_sig(ep_num, clip_num) == prec_sig)
            if not skip_whisper and not reused_precision:
                _set(25, "Running Whisper precision alignment (2nd pass)...", stage_label="Whisper")
                try:
                    import draft_waveform as _dw
                    _dw.build_mux_timeline_and_waveforms(audio_file, clip, pad_s=2.5, num_bins=64, run_precision=True)
                    _write_precision_sig(ep_num, clip_num, prec_sig)
                except Exception as _pe:
                    print(f"[{project_id}][Clip {clip_num}] Draft precision prewarm note: {_pe}")
            elif reused_precision:
                _set(35, "Reusing cached Whisper precision bounds...", stage_label="Whisper ✓")

            _set(55, "Slicing repaired speech & music audio...", stage_label="Audio")
            # Issue 226: NEVER pass --skip-precision to ddma.py cut on Draft!
            # whisper_precision.apply_precision_to_segments() already hits its <50ms
            # per-segment disk cache (zero redundant Whisper run!) AND applies the
            # tail-polished precision cut bounds instead of reverting to raw stored bounds.
            cut_cmd = [_ddma_python(), "ddma.py", "cut", "--audio", audio_file, "--plan-file", plan_path, "--out-dir", "clips", "--num", str(clip_num)]
            res_cut = subprocess.run(cut_cmd, capture_output=True, text=True, cwd=".")
            if res_cut.returncode != 0:
                raise RuntimeError(f"Audio slicing failed: {(res_cut.stderr or res_cut.stdout).strip()[:400]}")

            _set(80, "Compiling Draft Baseline mux + captions...", stage_label="Mux+Cap")
            cmd = [_ddma_python(), "ddma.py", "compile-clip", "--num", str(clip_num), "--plan-file", plan_path, "--force-draft"]
            proc = subprocess.run(cmd, capture_output=True, text=True, cwd=".")
            if proc.returncode != 0:
                raise RuntimeError(f"Draft compile failed: {(proc.stderr or proc.stdout).strip()[:400]}")

            _set(95, "Verifying Draft artifact & transition waveform slot...", stage_label="Waveform")
            draft_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}-draft.mp4")
            if not os.path.exists(draft_mp4) or os.path.getsize(draft_mp4) <= 10000:
                raise RuntimeError(f"Compiled Draft video missing after compile-clip: {draft_mp4}")

            # Recompute signature from canonical plan after compile so cache_valid is guaranteed True on first open.
            # Issue 235: Also refresh _plan_rev_cache via load_plan() because the ddma.py child process
            # bumped hub plan_rev (e.g. 316 -> 317); keeping _plan_rev_cache stale caused subsequent
            # Lock/Save calls from Curator to fail with HTTP 500 STALE plan write REFUSED!
            try:
                _pdata_post = load_plan(project_id, writer="curator")
                if not _pdata_post:
                    with open(plan_path, "r", encoding="utf-8") as _pf_post:
                        _pdata_post = json.load(_pf_post)
                _clip_post = next((c for c in _pdata_post if str(c.get("num")) == str(clip_num)), None)
                if _clip_post:
                    sig = _draft_clip_sig(_clip_post, ep_title)
            except Exception:
                pass

            _write_draft_sig(ep_num, clip_num, sig)
            _set(
                100,
                "Ready",
                stage_label="Ready",
                status="ready",
                cache_valid=True,
                video_url=f"/clips/{ep_num}-{clip_num}-draft.mp4?t={int(time.time() * 1000)}",
                compiled_sig=sig,
                reused_precision=reused_precision,
                stale=False,
                error="",
            )
        except Exception as exc:
            _set(0, "Error", status="failed", cache_valid=False, error=str(exc))

    threading.Thread(target=_worker, daemon=True).start()
    return dict(state)


class RangeHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Expires', '0')
        super().end_headers()

    def compile_segments(self, segments, output_path, audio_source_path, chunks=None, texts=None, use_precision=True):
        compile_segments_helper(segments, output_path, audio_source_path, chunks, texts=texts, use_precision=use_precision)

    def do_POST(self):
        import re
        parsed_url = urlparse(self.path)
        params = parse_qs(parsed_url.query)
        
        if parsed_url.path == '/api/cockpit/launch':
            # Ensure the Workspace home (cockpit :8088) server answers, starting it
            # on this machine when it is down. Mirrors the /api/beats/launch
            # precedent. The browser host comes from the request Host header so the
            # returned URL stays on the host the user actually opened.
            try:
                host_hdr = _normalize_loopback_host(self.headers.get('Host') or '')
                cockpit_url = f"http://{host_hdr}:8088/"
                up = False
                try:
                    r = requests.get("http://127.0.0.1:8088/", timeout=2)
                    up = r.status_code < 500
                except Exception:
                    up = False
                if not up:
                    ingest_dir = DDMA_DIR.parent / "ingest"
                    cockpit_script = ingest_dir / "server.py"
                    if not cockpit_script.exists():
                        raise Exception("ingest/server.py not found next to ddma/.")
                    try:
                        prev = globals().get('cockpit_server_process')
                        if not (prev and prev.poll() is None):
                            globals()['cockpit_server_process'] = subprocess.Popen(
                                [sys.executable, str(cockpit_script)],
                                cwd=str(ingest_dir),
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
                    except Exception as pe:
                        raise Exception(f"Could not start the cockpit server: {pe}")
                    for _ in range(30):
                        time.sleep(0.5)
                        try:
                            r = requests.get("http://127.0.0.1:8088/", timeout=2)
                            if r.status_code < 500:
                                up = True
                                break
                        except Exception:
                            pass
                if not up:
                    raise Exception("still not responding after start.")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "cockpit_url": cockpit_url}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": "Workspace server is not running on :8088 " + str(e)}).encode('utf-8'))
                return

        if parsed_url.path == '/help-bot':
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                if not HAS_GENAI:
                    reply = "Help Error: The 'google-generativeai' library is not installed in the python environment. Run 'pip install google-generativeai' to enable the help panel."
                else:
                    api_key = os.environ.get("GEMINI_API_KEY")
                    if not api_key and os.path.exists("settings.json"):
                        try:
                            with open("settings.json", "r", encoding="utf-8") as sf:
                                s_data = json.load(sf)
                                api_key = s_data.get("gemini_api_key")
                        except Exception as se:
                            print(f"Warning: Failed to load settings.json: {se}")
                    
                    if not configure_gemini(api_key):
                        reply = "Help Error: Neither 'gemini-creds.json' credentials nor 'GEMINI_API_KEY' in settings are configured. Please set them up in Cutroom first!"
                    else:
                        
                        # Load request body
                        req_json = json.loads(post_data.decode('utf-8'))
                        user_message = req_json.get("message", "")
                        history = req_json.get("history", [])
                        
                        # Load context files (cache/read on the fly)
                        context = ""
                        for doc_file in ["README.md", "CREATIVE_PROCESS.md", os.path.join(".agents", "AGENTS.md"), "settings.json"]:
                            if os.path.exists(doc_file):
                                try:
                                    with open(doc_file, "r", encoding="utf-8") as df:
                                        context += f"\n\n=== FILE: {doc_file} ===\n" + df.read()
                                except Exception as fe:
                                    print(f"Warning: Failed to read {doc_file} for help bot: {fe}")
                        
                        system_instruction = (
                            "You are the Cutroom Help Assistant, an expert AI chatbot designed to assist users in understanding "
                            "and using Cutroom.\n\n"
                            "### IMPORTANT SYSTEM RULE:\n"
                            "- To change or customize default Mosaic prompts (Motion Design Instructions) or Gemini Remix instructions, "
                            "users DO NOT need to edit Python code files. They can simply click the ⚙️ Settings button in the bottom left "
                            "of the Curator UI and customize the prompts directly inside the textareas. These are saved in settings.json.\n\n"
                            "Your goal is to answer UI workflow, architectural, installation, Whisper, and creative curation questions "
                            "accurately and concisely using the documentation and settings structure provided below. Keep your responses "
                            "user-friendly and formatted in clean, concise markdown.\n\n"
                            f"=== DOCUMENTATION CONTEXT ===\n{context}"
                        )
                        
                        # Convert history format
                        contents = []
                        for h in history:
                            contents.append({
                                "role": "user" if h.get("role") == "user" else "model",
                                "parts": [h.get("text", "")]
                            })
                        contents.append({
                            "role": "user",
                            "parts": [user_message]
                        })
                        
                        # Generate content with fallback list of valid models
                        model_names = ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.0-flash", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-flash-latest"]
                        reply = None
                        last_err = None
                        for model_name in model_names:
                            try:
                                model = genai.GenerativeModel(
                                    model_name=model_name,
                                    system_instruction=system_instruction
                                )
                                response = model.generate_content(contents)
                                reply = response.text
                                break
                            except Exception as e:
                                print(f"Co-Pilot model {model_name} failed: {e}")
                                last_err = e
                        if not reply:
                            err_str = str(last_err)
                            if "429" in err_str or "quota" in err_str.lower():
                                reply = "⚠️ Gemini API Quota Exceeded (429). Please set your personal Gemini API Key in ⚙️ Settings -> Co-Pilot Integration, or wait a minute for your quota to reset."
                            else:
                                reply = f"Co-Pilot Error: Failed to generate content. Last error: {last_err}"
                        
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"reply": reply}).encode('utf-8'))
                return
            except Exception as e:
                print(f"Error in help chatbot: {e}")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"reply": f"Co-Pilot Error: {str(e)}"}).encode('utf-8'))
                return
                
        elif parsed_url.path == '/save-project-plan':
            project_id = params.get('id', [None])[0]
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                if not project_id:
                    raise Exception("Missing project id parameter.")
                
                project_dir = os.path.join("projects", project_id)
                if not os.path.exists(project_dir):
                    raise Exception(f"Project directory {project_id} not found.")
                
                # Load the old plan to compare metadata changes
                old_plan = []
                plan_file_path = os.path.join(project_dir, 'plan.json')
                # Capture the revision this server last saw BEFORE reloading: save_plan()
                # must compare against it, not the just-reloaded copy (which would make the
                # stale-write guard vacuous). Empty (e.g. after a restart) = no usable base,
                # so the guard is skipped for this save (fail-open, documented).
                save_expected_rev = _plan_rev_cache.get(str(_episode_from_project_id(project_id)))
                try:
                    old_plan = load_plan(project_id) or []
                except Exception as e:
                    print(f"Warning: Failed to load old plan for comparison: {e}")
                
                json_data = json.loads(post_data.decode('utf-8'))
                if isinstance(json_data, dict) and "clips" in json_data:
                    clips_array = json_data["clips"]
                elif isinstance(json_data, dict) and "plan" in json_data:
                    clips_array = json_data["plan"]
                else:
                    clips_array = json_data

                if old_plan:
                    clips_array = _preserve_number_types(clips_array, old_plan)

                # Save hub FIRST, then local cache, then Active Master paths (fail loudly on hub outage)
                save_plan(project_id, clips_array, expected_rev=save_expected_rev)
                    
                # Sync to docs/episodes/EP_NUM/plan.json and docs/episodes.json (plus ../src/ddma/docs/ mirror)
                ep_match = re.search(r'\d+', project_id)
                ep_str = ep_match.group(0) if ep_match else None
                if ep_str:
                    for docs_root in ["docs", os.path.join("..", "src", "ddma", "docs")]:
                        docs_ep_plan = os.path.join(docs_root, "episodes", ep_str, "plan.json")
                        if os.path.exists(os.path.dirname(docs_ep_plan)):
                            try:
                                shutil.copy2(plan_file_path, docs_ep_plan)
                            except Exception as e:
                                print(f"Error syncing {docs_ep_plan}: {e}")
                    
                    # (hub sync now happens hub-first inside save_plan(); see above)

                    if json_data and len(json_data) > 0 and json_data[0].get("title"):
                        c1_title = json_data[0]["title"]
                        for docs_root in ["docs", os.path.join("..", "src", "ddma", "docs")]:
                            ep_mf_path = os.path.join(docs_root, "episodes.json")
                            if os.path.exists(ep_mf_path):
                                try:
                                    with open(ep_mf_path, "r", encoding="utf-8") as mf:
                                        m_data = json.load(mf)
                                    for item in m_data:
                                        if str(item.get("id")) == ep_str or str(item.get("number")) == ep_str:
                                            item["title"] = c1_title
                                            item["fullTitle"] = f"Episode {ep_str}: {c1_title}"
                                    with open(ep_mf_path, "w", encoding="utf-8") as mf:
                                        json.dump(m_data, mf, indent=2)
                                except Exception as e:
                                    print(f"Error updating {ep_mf_path} title: {e}")
                    
                self.send_response(200)
                self.send_header('Content-type', 'text/plain')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(b"Success")
                return
            except Exception as e:
                print(f"Error saving plan for {project_id}: {e}")
                self.send_error(500, f"Error saving plan: {e}")
                return
                
        elif parsed_url.path == '/remix-clip':
            # [API-ONLY ENDPOINT] Recasts an individual clip with Gemini based on preceding locked clips
            project_id = params.get('id', [None])[0]
            clip_num = int(params.get('num', [-1])[0])
            
            directive = ""
            custom_prompt = ""
            try:
                content_length = int(self.headers.get('Content-Length', 0))
                if content_length > 0:
                    post_data = self.rfile.read(content_length)
                    body_json = json.loads(post_data.decode('utf-8'))
                    directive = body_json.get("directive", "").strip()
                    custom_prompt = body_json.get("prompt", "").strip()
            except Exception as body_ex:
                print(f"Warning: Failed to parse remix body: {body_ex}")
                
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                if clip_num < 0:
                    raise Exception("Invalid clip number.")
                
                # Check for Gemini API key (Env first, then settings.json)
                api_key = os.environ.get("GEMINI_API_KEY")
                if not api_key and os.path.exists("settings.json"):
                    try:
                        with open("settings.json", "r", encoding="utf-8") as sf:
                            s_data = json.load(sf)
                            api_key = s_data.get("gemini_api_key")
                    except Exception as se:
                        print(f"Warning: Failed to load settings.json: {se}")
                
                if not api_key and not os.path.exists("gemini-creds.json"):
                    raise Exception("GEMINI_API_KEY settings config is not set, and gemini-creds.json was not found.")
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                rmx_plan = load_plan(project_id)
                if not rmx_plan:
                    raise Exception(f"plan.json not found for project {project_id}.")
                target_clip_rmx = next((c for c in rmx_plan if int(c.get("num", -1)) == clip_num), None)
                if not target_clip_rmx:
                    raise Exception(f"Clip {clip_num} not found in plan.")
                if not target_clip_rmx.get("locked"):
                    self.send_response(403)
                    self.send_header("Content-type", "application/json")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": False, "error": f"Clip {clip_num} is unlocked. Lock clip before remixing."}).encode("utf-8"))
                    return
                
                if custom_prompt:
                    prompt = custom_prompt
                else:
                    prompt = build_gemini_prompt(project_id, clip_num, directive=directive)

                # Call Gemini with fallback chain of valid models
                configure_gemini(api_key)
                model_names = ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.0-flash", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-flash-latest"]
                response = None
                last_err = None
                
                for model_name in model_names:
                    try:
                        print(f"[{project_id}][Clip {clip_num}] Attempting remix with model {model_name}...")
                        model = genai.GenerativeModel(model_name)
                        response = model.generate_content(
                            prompt,
                            generation_config={"response_mime_type": "application/json"}
                        )
                        if response and response.text:
                            print(f"[{project_id}][Clip {clip_num}] Successful response from model {model_name}!")
                            break
                    except Exception as me:
                        print(f"[{project_id}][Clip {clip_num}] Model {model_name} failed: {me}")
                        last_err = me
                        err_str = str(me)
                        if "401" in err_str or "unauthenticated" in err_str.lower() or "invalid authentication" in err_str.lower() or "access_token_type_unsupported" in err_str.lower():
                            raise Exception(
                                "Gemini Authentication Failed (401): The configured Gemini API key is invalid or expired.\n\n"
                                "To fix this:\n"
                                "1. Obtain an active Gemini API key from Google AI Studio (https://aistudio.google.com/app/apikey).\n"
                                "2. In Cutroom, click '⚙️ Settings' (top right) -> '🤖 Gemini Co-Pilot Prompts' tab.\n"
                                "3. Paste your new API key into 'GEMINI API CREDENTIALS' and click 'Save Settings'."
                            )
                
                if not response or not response.text:
                    err_str = str(last_err)
                    if "429" in err_str or "quota" in err_str.lower():
                        raise Exception("Gemini API Quota Exceeded (429). Please set your personal Gemini API Key in ⚙️ Settings -> Co-Pilot Integration, or wait a minute for your quota to reset.")
                    if "401" in err_str or "unauthenticated" in err_str.lower() or "invalid authentication" in err_str.lower() or "access_token_type_unsupported" in err_str.lower():
                        raise Exception(
                            "Gemini Authentication Failed (401): The configured Gemini API key is invalid or expired.\n\n"
                            "To fix this:\n"
                            "1. Obtain an active Gemini API key from Google AI Studio (https://aistudio.google.com/app/apikey).\n"
                            "2. In Cutroom, click '⚙️ Settings' (top right) -> '🤖 Gemini Co-Pilot Prompts' tab.\n"
                            "3. Paste your new API key into 'GEMINI API CREDENTIALS' and click 'Save Settings'."
                        )
                    raise last_err or Exception("All Gemini models failed to generate content.")
                
                def clean_and_parse_json(text):
                    text = text.strip()
                    if text.startswith("```"):
                        lines = text.splitlines()
                        if lines[0].startswith("```"):
                            lines = lines[1:]
                        if lines and lines[-1].strip() == "```":
                            lines = lines[:-1]
                        text = "\n".join(lines).strip()
                    try:
                        return json.loads(text)
                    except json.JSONDecodeError:
                        pass
                    first_brace = text.find("{")
                    if first_brace != -1:
                        brace_count = 0
                        for i in range(first_brace, len(text)):
                            if text[i] == "{":
                                brace_count += 1
                            elif text[i] == "}":
                                brace_count -= 1
                                if brace_count == 0:
                                    candidate = text[first_brace:i+1]
                                    try:
                                        return json.loads(candidate)
                                    except json.JSONDecodeError:
                                        pass
                    temp = text
                    while temp.endswith("}"):
                        try:
                            return json.loads(temp)
                        except json.JSONDecodeError:
                            temp = temp[:-1].strip()
                    return json.loads(text)

                try:
                    recasted_clip = clean_and_parse_json(response.text)
                except Exception as je:
                    raise Exception(f"Failed to parse Gemini response as JSON: {je}\nResponse was:\n{response.text}")
                
                recasted_clip["locked"] = target_clip_rmx.get("locked", True)
                recasted_clip.pop("mosaic_run_id", None)

                # Derive start, end, duration from segments if missing
                audio_segs = [s for s in recasted_clip.get("segments", []) if s.get("type") == "audio" and "start" in s and "end" in s]
                if audio_segs:
                    if "start" not in recasted_clip or recasted_clip["start"] is None:
                        recasted_clip["start"] = audio_segs[0]["start"]
                    if "end" not in recasted_clip or recasted_clip["end"] is None:
                        recasted_clip["end"] = audio_segs[-1]["end"]
                    recasted_clip["duration"] = round(recasted_clip["end"] - recasted_clip["start"], 2)

                if recasted_clip.get("title"):
                    raw_title = recasted_clip["title"]
                    clean_title = re.sub(r'[:\\/*?<>|"]', ' - ', raw_title)
                    clean_title = re.sub(r'\s+-\s+-', ' -', clean_title)
                    recasted_clip["title"] = re.sub(r'\s+', ' ', clean_title).strip(" -")

                # Remove any obsolete cut audio and video files for this clip
                import glob
                for old_f in glob.glob(os.path.join("clips", f"*-{clip_num}*")):
                    try:
                        os.remove(old_f)
                    except Exception:
                        pass
                
                # Update plan_data
                remix_expected_rev = _plan_rev_cache.get(str(_episode_from_project_id(project_id)))
                plan_data = load_plan(project_id)
                    
                for idx, c in enumerate(plan_data):
                    if int(c.get("num", -1)) == clip_num:
                        plan_data[idx] = recasted_clip
                        break
                
                # Save hub FIRST, then local cache, then Active Master paths (fail loudly on hub outage)
                save_plan(project_id, plan_data, expected_rev=remix_expected_rev)
                    
                # Sync to docs/plan.json if it exists
                if os.path.exists("docs"):
                    try:
                        shutil.copy2('plan.json', os.path.join('docs', 'plan.json'))
                    except Exception as sync_err:
                        print(f"Error syncing to docs/plan.json: {sync_err}")
                
                # Auto re-compile title card intro & curiosity question outro for this clip if compiled/draft video exists
                auto_recompile_clip(project_id, clip_num)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "clip": recasted_clip}).encode('utf-8'))
                return
            except Exception as e:
                import traceback
                tb_str = traceback.format_exc()
                try:
                    print(f"Error in remixing clip {clip_num}: {e}\n{tb_str}")
                except Exception:
                    pass
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/remix-episode':
            # [API-ONLY ENDPOINT] Re-plans full episode with Gemini while preserving existing locked clip flags
            project_id = params.get('id', [None])[0]
            custom_prompt = ""
            try:
                content_length = int(self.headers.get('Content-Length', 0))
                if content_length > 0:
                    post_data = self.rfile.read(content_length)
                    body_json = json.loads(post_data.decode('utf-8'))
                    if not project_id:
                        project_id = body_json.get("project_id") or body_json.get("id")
                    custom_prompt = body_json.get("prompt", "").strip()
            except Exception as ex_body:
                print(f"Warning parsing /remix-episode body: {ex_body}")

            try:
                if not project_id:
                    raise Exception("Missing project id.")

                project_dir = os.path.join("projects", project_id)
                trans_path = os.path.join(project_dir, "transcription.json")
                if not os.path.exists(trans_path):
                    raise Exception(f"transcription.json not found for {project_id}.")

                with open(trans_path, "r", encoding="utf-8") as tf:
                    t_data = json.load(tf)

                words = []
                for seg in t_data.get("segments", []):
                    words.extend(seg.get("words", []))

                if not words:
                    raise Exception("Transcription words list is empty.")

                prompt_template = custom_prompt or get_gemini_episode_default_prompt()
                transcript_summary = "\n".join([f"[{s.get('start', 0):.1f}s - {s.get('end', 0):.1f}s] {s.get('text', '').strip()}" for s in t_data.get("segments", [])])
                full_prompt = f"{prompt_template}\n\nFULL EPISODE TRANSCRIPT:\n{transcript_summary}"

                # Gemini API setup (Env first, then settings.json)
                api_key = os.environ.get("GEMINI_API_KEY")
                if not api_key and os.path.exists("settings.json"):
                    try:
                        with open("settings.json", "r", encoding="utf-8") as sf:
                            s_data = json.load(sf)
                            api_key = s_data.get("gemini_api_key")
                    except Exception: pass
                if not api_key and not os.path.exists("gemini-creds.json"):
                    raise Exception("Gemini API key is not configured.")

                configure_gemini(api_key)
                model_names = ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.0-flash", "gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-flash-latest"]
                gemini_res_text = None
                for m_name in model_names:
                    try:
                        print(f"[{project_id}] Attempting Episode Remix with model {m_name}...")
                        g_model = genai.GenerativeModel(m_name)
                        response = g_model.generate_content(full_prompt)
                        if response and response.text:
                            gemini_res_text = response.text.strip()
                            break
                    except Exception as m_ex:
                        print(f"Model {m_name} failed: {m_ex}")

                if not gemini_res_text:
                    raise Exception("Failed to receive response from Gemini models.")

                # Extract JSON array from Gemini response
                import re
                json_match = re.search(r'\[\s*\{.*\}\s*\]', gemini_res_text, re.DOTALL)
                if not json_match:
                    raise Exception("Gemini response did not contain a valid JSON array of clips.")
                
                ai_clips_raw = json.loads(json_match.group(0))
                
                # Match quotes to Whisper word timestamps
                from ddma import snap_quote_to_words
                existing_locks = {}
                plan_path_existing = os.path.join(project_dir, "plan.json")
                if os.path.exists(plan_path_existing):
                    try:
                        with open(plan_path_existing, "r", encoding="utf-8") as old_pf:
                            for oc in json.load(old_pf):
                                if "num" in oc:
                                    existing_locks[int(oc["num"])] = bool(oc.get("locked", False))
                    except Exception:
                        pass

                new_plan = []
                for c_idx, raw_c in enumerate(ai_clips_raw):
                    c_num = raw_c.get("num", c_idx) if (ai_clips_raw and ai_clips_raw[0].get("num") == 0) else raw_c.get("num", c_idx + 1)
                    s_quote = raw_c.get("start_quote", "")
                    e_quote = raw_c.get("end_quote", "")
                    approx_start = float(raw_c.get("approx_start", c_idx * 115.0))
                    approx_end = float(raw_c.get("approx_end", approx_start + 115.0))
                    
                    s_time_found, _ = snap_quote_to_words(s_quote, words, search_start_sec=approx_start)
                    _, e_time_found = snap_quote_to_words(e_quote, words, search_start_sec=max(0.0, approx_end - 25.0))
                    
                    s_time = s_time_found if s_time_found is not None else round(approx_start, 3)
                    e_time = e_time_found if e_time_found is not None else round(approx_end, 3)
                    
                    # Safeguard clip duration between 60.0s and 165.0s
                    if e_time <= s_time + 50.0:
                        e_time = round(max(s_time + 90.0, approx_end), 3)
                    if e_time - s_time > 170.0:
                        e_time = round(s_time + 165.0, 3)
                        
                    music_file = raw_c.get("music", "deepDive-soft-ok.mp3" if c_num <= 2 else "deepDive-main.mp3")
                    raw_title = raw_c.get("title", f"Clip {c_num}")
                    clean_title = re.sub(r'[:\\/*?<>|"]', ' - ', raw_title)
                    clean_title = re.sub(r'\s+-\s+-', ' -', clean_title)
                    title = re.sub(r'\s+', ' ', clean_title).strip(" -")
                    
                    # Construct 4-Element Segment Flow: Punchline Hook -> Music Sting -> Main Audio -> Ending Music
                    hook_duration = 12.0
                    hook_end = min(round(s_time + hook_duration, 2), round(e_time - 10.0, 2))
                    
                    if hook_end > s_time + 3.0:
                        segments = [
                            {
                                "type": "audio",
                                "start": s_time,
                                "end": hook_end,
                                "duration": round(hook_end - s_time, 2),
                                "volume": 1.0,
                                "crossfade": 0.0,
                                "text": f"{title} (Punchline Hook)"
                            },
                            {
                                "type": "music",
                                "music_file": music_file,
                                "duration": 5.0,
                                "volume": 1.0,
                                "crossfade": 1.0
                            },
                            {
                                "type": "audio",
                                "start": hook_end,
                                "end": e_time,
                                "duration": round(e_time - hook_end, 2),
                                "volume": 1.0,
                                "crossfade": 0.0,
                                "text": title
                            },
                            {
                                "type": "music",
                                "music_file": music_file,
                                "duration": 5.0,
                                "volume": 1.0,
                                "crossfade": 1.0
                            }
                        ]
                    else:
                        segments = [
                            {
                                "type": "music",
                                "music_file": music_file,
                                "duration": 5.0,
                                "volume": 1.0,
                                "crossfade": 1.0
                            },
                            {
                                "type": "audio",
                                "start": s_time,
                                "end": e_time,
                                "duration": round(e_time - s_time, 2),
                                "volume": 1.0,
                                "crossfade": 0.0,
                                "text": title
                            },
                            {
                                "type": "music",
                                "music_file": music_file,
                                "duration": 5.0,
                                "volume": 1.0,
                                "crossfade": 1.0
                            }
                        ]
                        
                    new_plan.append({
                        "num": c_num,
                        "title": title,
                        "start": s_time,
                        "end": e_time,
                        "locked": existing_locks.get(c_num, False),
                        "music": music_file,
                        "music_volume": 1.0,
                        "bridge_text": raw_c.get("bridge_text", [f"What Is Part {c_num + 1} ?"]),
                        "segments": segments
                    })

                plan_path = os.path.join(project_dir, "plan.json")
                with open(plan_path, "w", encoding="utf-8") as pf:
                    json.dump(new_plan, pf, indent=4)

                # Sync regenerated plan to dd_hub vault and src/
                ep_match = re.search(r'\d+', project_id)
                ep_str = ep_match.group(0) if ep_match else None
                if ep_str:
                    hub_root = resolve_dd_hub_root()
                    if os.path.exists(hub_root):
                        hub_ep_plan = os.path.join(hub_root, "episodes", ep_str, "plan.json")
                        try:
                            os.makedirs(os.path.dirname(hub_ep_plan), exist_ok=True)
                            shutil.copy2(plan_path, hub_ep_plan)
                        except Exception:
                            pass
                    for docs_root in ["docs", os.path.join("..", "src", "ddma", "docs")]:
                        docs_ep_plan = os.path.join(docs_root, "episodes", ep_str, "plan.json")
                        try:
                            os.makedirs(os.path.dirname(docs_ep_plan), exist_ok=True)
                            shutil.copy2(plan_path, docs_ep_plan)
                        except Exception:
                            pass

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "plan": new_plan, "clip_count": len(new_plan)}).encode('utf-8'))
                return
            except Exception as ep_err:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(ep_err)}).encode('utf-8'))
                return
                
        elif parsed_url.path == '/save-project-snapshot':
            project_id = params.get('id', [None])[0]
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                snapshot_path = os.path.join(project_dir, "plan_snapshot.json")
                
                if os.path.exists(plan_path):
                    shutil.copy2(plan_path, snapshot_path)
                else:
                    with open(snapshot_path, "w", encoding="utf-8") as f:
                        json.dump([], f)
                        
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Error saving snapshot: {e}")
                return
                
        elif parsed_url.path == '/restore-project-snapshot':
            project_id = params.get('id', [None])[0]
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                snapshot_path = os.path.join(project_dir, "plan_snapshot.json")
                
                if not os.path.exists(snapshot_path):
                    raise Exception("No snapshot exists for this project.")
                    
                shutil.copy2(snapshot_path, plan_path)
                shutil.copy2(snapshot_path, "plan.json")
                if os.path.exists("docs"):
                    try:
                        shutil.copy2("plan.json", os.path.join("docs", "plan.json"))
                    except Exception as sync_err:
                        print(f"Error syncing snapshot to docs/plan.json: {sync_err}")
                
                # Load the restored plan
                with open(plan_path, "r", encoding="utf-8") as f:
                    restored_plan = json.load(f)
                    
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "plan": restored_plan}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Error restoring snapshot: {e}")
                return
                
        elif parsed_url.path == '/save-settings':
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            try:
                json_data = json.loads(post_data.decode('utf-8'))
                vault_path = vault_settings_path()
                settings_path = "settings.json"
                merged = {}
                for p in (settings_path, vault_path):
                    if os.path.exists(p):
                        try:
                            with open(p, "r", encoding="utf-8") as rf:
                                merged.update(json.load(rf))
                        except Exception:
                            pass
                merged.update(json_data or {})
                with open(settings_path, "w", encoding="utf-8") as f:
                    json.dump(merged, f, indent=4)
                hub_root = os.path.dirname(os.path.dirname(vault_path))
                if hub_root and os.path.isdir(hub_root):
                    os.makedirs(os.path.dirname(vault_path), exist_ok=True)
                    with open(vault_path, "w", encoding="utf-8") as vf:
                        json.dump(merged, vf, indent=4)
                    
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Error saving settings: {e}")
                return
                
        elif parsed_url.path == '/upload-project-audio':
            try:
                project_name = params.get('name', [None])[0]
                original_filename = params.get('filename', ['audio.mp3'])[0]
                
                if not project_name:
                    raise Exception("Missing project name.")
                
                content_length = int(self.headers.get('Content-Length', 0))
                if content_length <= 0:
                    raise Exception("Empty file payload.")
                    
                file_bytes = self.rfile.read(content_length)
                
                # Resolve episode number and uniform project_id (episode_N)
                ep_match = re.search(r'\d+', project_name)
                if ep_match:
                    ep_num = int(ep_match.group(0))
                else:
                    existing_nums = [244]
                    if os.path.exists("projects"):
                        for p in os.listdir("projects"):
                            m = re.search(r'\d+', p)
                            if m: existing_nums.append(int(m.group(0)))
                    ep_num = max(existing_nums) + 1
                
                project_id = f"episode_{ep_num}"
                project_dir = os.path.join("projects", project_id)
                if os.path.exists(project_dir):
                    # Clean up old directory if status was not ready
                    shutil.rmtree(project_dir, ignore_errors=True)
                
                os.makedirs(project_dir, exist_ok=True)
                
                # Save binary audio file
                ext = os.path.splitext(original_filename)[1] or ".m4a"
                dest_audio_name = f"{ep_num}{ext}"
                dest_audio_path = os.path.join(project_dir, dest_audio_name)
                
                with open(dest_audio_path, "wb") as f:
                    f.write(file_bytes)
                    
                info_path = os.path.join(project_dir, "project_info.json")
                info = {
                    "id": project_id,
                    "name": project_name if "Episode" in project_name else f"Episode {ep_num}",
                    "title": project_name,
                    "audio_filename": dest_audio_name,
                    "audio_file": dest_audio_name,
                    "status": "ingesting"
                }
                with open(info_path, "w", encoding="utf-8") as f:
                    json.dump(info, f, indent=4)
                    
                out_json_path = os.path.join(project_dir, "transcription.json")
                t = threading.Thread(target=run_transcribe, args=(project_id, dest_audio_path, out_json_path, info_path), daemon=True)
                t.start()
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "project_id": project_id}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Upload project audio error: {e}")
                return

        elif parsed_url.path == '/create-project':
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                json_data = json.loads(post_data.decode('utf-8'))
                project_name = json_data.get("name", "").strip()
                audio_source = json_data.get("audio_source", "").strip()
                
                if not project_name or not audio_source:
                    raise Exception("Project name and audio source are required.")
                
                # Resolve episode number and uniform project_id (episode_N)
                ep_match = re.search(r'\d+', project_name)
                if ep_match:
                    ep_num = int(ep_match.group(0))
                else:
                    existing_nums = [244]
                    if os.path.exists("projects"):
                        for p in os.listdir("projects"):
                            m = re.search(r'\d+', p)
                            if m: existing_nums.append(int(m.group(0)))
                    ep_num = max(existing_nums) + 1
                
                project_id = f"episode_{ep_num}"
                project_dir = os.path.join("projects", project_id)
                if os.path.exists(project_dir):
                    shutil.rmtree(project_dir, ignore_errors=True)
                
                os.makedirs(project_dir, exist_ok=True)
                
                # Check if audio file exists in root
                if not os.path.exists(audio_source):
                    raise Exception(f"Source audio file {audio_source} not found.")
                
                # Copy audio to project directory
                ext = os.path.splitext(audio_source)[1]
                dest_audio_name = f"audio{ext}"
                dest_audio_path = os.path.join(project_dir, dest_audio_name)
                
                shutil.copy2(audio_source, dest_audio_path)
                
                # Create project info
                info_path = os.path.join(project_dir, "project_info.json")
                info = {
                    "id": project_id,
                    "name": project_name,
                    "audio_filename": dest_audio_name,
                    "status": "transcribing"
                }
                with open(info_path, "w", encoding="utf-8") as f:
                    json.dump(info, f, indent=4)
                
                # Create empty plan.json
                with open(os.path.join(project_dir, "plan.json"), "w", encoding="utf-8") as f:
                    json.dump([], f, indent=4)
                
                # Register new episode in docs/episodes.json manifest (and ../src/ddma/docs/episodes.json mirror)
                try:
                    for docs_root in ["docs", os.path.join("..", "src", "ddma", "docs")]:
                        ep_manifest_path = os.path.join(docs_root, "episodes.json")
                        if os.path.exists(ep_manifest_path):
                            with open(ep_manifest_path, "r", encoding="utf-8") as mf:
                                mdata = json.load(mf)
                            
                            title_val = json_data.get("title", project_name)
                            new_entry = {
                                "id": str(ep_num),
                                "number": int(ep_num) if str(ep_num).isdigit() else ep_num,
                                "title": title_val,
                                "fullTitle": f"Episode {ep_num}: {title_val}",
                                "planPath": f"episodes/{ep_num}/plan.json",
                                "clipsDir": f"episodes/{ep_num}/clips",
                                "links": {},
                                "isDefault": False
                            }
                            
                            mdata = [item for item in mdata if str(item.get("id")) != str(ep_num) and str(item.get("number")) != str(ep_num)]
                            mdata.append(new_entry)
                            mdata.sort(key=lambda m: int(m.get("number") or (int(m["id"]) if str(m.get("id", "")).isdigit() else 0)))
                            for m in mdata:
                                m["isDefault"] = False
                            if mdata:
                                mdata[-1]["isDefault"] = True
                            
                            with open(ep_manifest_path, "w", encoding="utf-8") as mf:
                                json.dump(mdata, mf, indent=2)
                except Exception as me:
                    print(f"Warning updating episodes.json manifest during create: {me}")

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "project_id": project_id}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return

        elif parsed_url.path == '/delete-project':
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length) if content_length > 0 else b""
            json_data = {}
            if post_data:
                try:
                    json_data = json.loads(post_data.decode('utf-8'))
                except Exception:
                    pass
            
            project_id = params.get('id', [None])[0] or json_data.get('id') or json_data.get('project_id')
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                # 1. Resolve numeric episode ID (e.g. "episode_245" -> "245")
                ep_num_match = re.search(r'\d+', str(project_id))
                ep_num = ep_num_match.group(0) if ep_num_match else None
                
                print(f"[{project_id}] Starting isolated project deletion policy (ep_num={ep_num})...")

                # 2. Delete projects/<id> directory tree
                project_dir = os.path.join("projects", project_id)
                if os.path.exists(project_dir):
                    info_path = os.path.join(project_dir, "project_info.json")
                    if os.path.exists(info_path):
                        try:
                            os.remove(info_path)
                        except Exception:
                            pass
                    try:
                        shutil.rmtree(project_dir)
                    except Exception as rmtree_err:
                        print(f"shutil.rmtree failed on {project_dir}: {rmtree_err}. Cleaning files individually...")
                        for root, dirs, files in os.walk(project_dir, topdown=False):
                            for name in files:
                                try:
                                    os.remove(os.path.join(root, name))
                                except Exception:
                                    pass
                        try:
                            trash_dir = os.path.join("projects", f".trash_{project_id}_{int(time.time())}")
                            os.rename(project_dir, trash_dir)
                        except Exception:
                            pass

                if ep_num:
                    # 3. Clean clips matching pattern "ep_num-*" from clips/
                    clips_dir = "clips"
                    if os.path.exists(clips_dir):
                        for fname in os.listdir(clips_dir):
                            if fname.startswith(f"{ep_num}-"):
                                try:
                                    os.remove(os.path.join(clips_dir, fname))
                                except Exception as e:
                                    print(f"Warning deleting clip {fname}: {e}")

                    # 5. Clean previews matching preview_project_id_* or preview_episode_ep_num_*
                    previews_dir = "previews"
                    if os.path.exists(previews_dir):
                        for pfname in os.listdir(previews_dir):
                            if pfname.startswith(f"preview_{project_id}_") or pfname.startswith(f"preview_episode_{ep_num}_"):
                                try:
                                    os.remove(os.path.join(previews_dir, pfname))
                                except Exception:
                                    pass

                    # 6. Clean web docs assets: docs/episodes/ep_num/
                    docs_ep_dir = os.path.join("docs", "episodes", ep_num)
                    if os.path.exists(docs_ep_dir):
                        try:
                            shutil.rmtree(docs_ep_dir)
                        except Exception as e:
                            print(f"Warning deleting docs episode folder {docs_ep_dir}: {e}")

                    # 7. Update docs/episodes.json manifest (and ../src/ddma/docs/episodes.json mirror)
                    for docs_root in ["docs", os.path.join("..", "src", "ddma", "docs")]:
                        ep_manifest_path = os.path.join(docs_root, "episodes.json")
                        if os.path.exists(ep_manifest_path):
                            try:
                                with open(ep_manifest_path, "r", encoding="utf-8") as mf:
                                    manifest = json.load(mf)
                                
                                # Filter out deleted episode
                                updated_manifest = [m for m in manifest if str(m.get("id")) != ep_num and str(m.get("number")) != ep_num]
                                
                                # Ensure at least one default episode remains (the latest) if manifest is not empty
                                if updated_manifest:
                                    updated_manifest.sort(key=lambda m: int(m.get("number") or (int(m["id"]) if str(m.get("id", "")).isdigit() else 0)))
                                    has_default = any(m.get("isDefault") for m in updated_manifest)
                                    if not has_default:
                                        updated_manifest[-1]["isDefault"] = True
                                
                                with open(ep_manifest_path, "w", encoding="utf-8") as mf:
                                    json.dump(updated_manifest, mf, indent=2)
                            except Exception as me:
                                print(f"Warning updating {ep_manifest_path} manifest during delete: {me}")

                print(f"[{project_id}] Isolated project deletion complete.")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Error deleting project: {e}")
                return

        elif parsed_url.path == '/update-episode-title':
            project_id = params.get('id', [None])[0]
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                json_data = json.loads(post_data.decode('utf-8'))
                new_title = json_data.get("title", "").strip()
                if not new_title:
                    raise Exception("New episode title is required.")
                
                project_dir = os.path.join("projects", project_id)
                info_path = os.path.join(project_dir, "project_info.json")
                if os.path.exists(info_path):
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                    info["title"] = new_title
                    with open(info_path, "w", encoding="utf-8") as f:
                        json.dump(info, f, indent=4)
                
                # Auto-recompile Clip 1 intro card in background
                def run_recompile_clip1(proj_id, p_dir):
                    try:
                        p_file = os.path.join(p_dir, "plan.json")
                        cmd = [_ddma_python(), "ddma.py", "compile-clip", "--num", "1", "--plan-file", p_file]
                        print(f"[Update-Title][{proj_id}] Recompiling Clip 1 with new episode title: '{new_title}'")
                        subprocess.run(cmd, capture_output=True, text=True, cwd=".")
                    except Exception as ex:
                        print(f"Error recompiling clip 1: {ex}")
                
                threading.Thread(target=run_recompile_clip1, args=(project_id, project_dir), daemon=True).start()
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "title": new_title}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Error updating episode title: {e}")
                return

        elif parsed_url.path == '/rename-project':
            project_id = params.get('id', [None])[0]
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                json_data = json.loads(post_data.decode('utf-8'))
                new_name = json_data.get("name", "").strip()
                if not new_name:
                    raise Exception("New name is required.")
                
                # Derive new project ID
                new_id = re.sub(r'[^a-zA-Z0-9_-]', '_', new_name.lower().replace(" ", "_"))
                
                src_dir = os.path.join("projects", project_id)
                dst_dir = os.path.join("projects", new_id)
                
                if new_id != project_id:
                    if os.path.exists(dst_dir):
                        raise Exception(f"A project directory named '{new_id}' already exists. Please delete it first.")
                    
                    # Rename project directory
                    os.rename(src_dir, dst_dir)
                    project_dir = dst_dir
                else:
                    project_dir = src_dir
                
                # Update metadata id and name
                info_path = os.path.join(project_dir, "project_info.json")
                if os.path.exists(info_path):
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                    info["id"] = new_id
                    info["name"] = new_name
                    with open(info_path, "w", encoding="utf-8") as f:
                        json.dump(info, f, indent=4)
                
                # Rename matching clip files inside clips/ folder
                if new_id != project_id:
                    old_ep_match = re.search(r'\d+', project_id)
                    new_ep_match = re.search(r'\d+', new_id)
                    if old_ep_match and new_ep_match:
                        old_ep = old_ep_match.group(0)
                        new_ep = new_ep_match.group(0)
                        if old_ep != new_ep:
                            clips_dir = "clips"
                            if os.path.exists(clips_dir):
                                for file in os.listdir(clips_dir):
                                    if file.startswith(f"{old_ep}-"):
                                        old_file_path = os.path.join(clips_dir, file)
                                        # Construct new filename replacing the episode number prefix
                                        new_filename = f"{new_ep}-{file[len(old_ep)+1:]}"
                                        new_file_path = os.path.join(clips_dir, new_filename)
                                        
                                        try:
                                            # Overwrite target if it exists, as requested
                                            if os.path.exists(new_file_path):
                                                os.remove(new_file_path)
                                            os.rename(old_file_path, new_file_path)
                                        except Exception as file_err:
                                            print(f"Error renaming clip file {file} to {new_filename}: {file_err}")
                
                response_data = {
                    "success": True,
                    "new_id": new_id
                }
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(response_data).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'text/plain')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(str(e).encode('utf-8'))
                return

        elif parsed_url.path == '/duplicate-project':
            project_id = params.get('id', [None])[0]
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                json_data = json.loads(post_data.decode('utf-8'))
                new_name = json_data.get("name", "").strip()
                if not new_name:
                    raise Exception("New project name is required.")
                
                new_id = re.sub(r'[^a-zA-Z0-9_-]', '_', new_name.lower().replace(" ", "_"))
                src_dir = os.path.join("projects", project_id)
                dst_dir = os.path.join("projects", new_id)
                
                if os.path.exists(dst_dir):
                    raise Exception("Project with this name/id already exists.")
                
                shutil.copytree(src_dir, dst_dir)
                
                # Update project_info.json in the copy
                info_path = os.path.join(dst_dir, "project_info.json")
                if os.path.exists(info_path):
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                    info["id"] = new_id
                    info["name"] = new_name
                    with open(info_path, "w", encoding="utf-8") as f:
                        json.dump(info, f, indent=4)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "project_id": new_id}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Error duplicating project: {e}")
                return

        elif parsed_url.path == '/compile-project-preview':
            project_id = params.get('id', [None])[0]
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                project_dir = os.path.join("projects", project_id)
                info_path = os.path.join(project_dir, "project_info.json")
                ep_match = re.search(r"\d+", project_id)
                ep_str = ep_match.group(0) if ep_match else None
                if os.path.isfile(info_path):
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                elif ep_str:
                    info = _hub_project_info_readonly(ep_str)
                else:
                    raise Exception(f"Project info for {project_id} not found.")

                audio_path = get_project_canonical_audio_path(project_dir, project_id, info) if os.path.isdir(project_dir) else None
                if (not audio_path or not os.path.exists(audio_path)) and ep_str:
                    audio_path = _resolve_hub_audio_readonly(ep_str)
                if not audio_path or not os.path.exists(audio_path):
                    raise Exception(f"Audio file for project {project_id} not found.")
                
                json_data = json.loads(post_data.decode('utf-8'))
                segments = json_data.get("segments", [])
                clip_idx = json_data.get("clip_idx", 0)
                
                os.makedirs("previews", exist_ok=True)
                output_path = f"previews/preview_{project_id}_{clip_idx}.mp3"

                # Issue 208: authoritative selected text per posted segment.
                # Posted segments mirror the plan; fill any missing text from
                # the plan clip's segments matched by type+start+end so the
                # precision path always aligns against selected words.
                _texts = {}
                try:
                    _plan = load_plan(project_id) or []
                    _clip = next((c for c in _plan
                                  if str(c.get("num")) == str(clip_idx)), None) or {}
                    for _pi, _ps in enumerate(_clip.get("segments") or []):
                        _pt = (_ps.get("text") or "").strip()
                        if not _pt or str(_ps.get("type") or "") != "audio":
                            continue
                        try:
                            _pss, _pse = float(_ps.get("start")), float(_ps.get("end"))
                        except (TypeError, ValueError):
                            continue
                        for _si, _s in enumerate(segments or []):
                            if str(_s.get("type") or "") != "audio":
                                continue
                            if (_s.get("text") or "").strip():
                                continue
                            try:
                                _ss = float(_s.get("start"))
                                _se = float(_s.get("end"))
                            except (TypeError, ValueError):
                                continue
                            if abs(_ss - _pss) < 0.05 and abs(_se - _pse) < 0.5:
                                _texts[_si] = _pt
                                break
                except Exception as _ce:
                    print("WARNING precision(draft): text map failed (%s)" % _ce)

                # Issue 220: Audio dialog defaults to Fast compile (no Whisper 2nd pass,
                # no acoustic resolver). Explicit ?precision=true or {"precision": true}
                # runs Whisper second-pass alignment.
                req_precision = params.get('precision', ['false'])[0].lower() in ('true', '1') or bool(json_data.get('precision', False))
                self.compile_segments(segments, output_path, audio_path, None, _texts, use_precision=req_precision)
                _compile_mode = "whisper_precision" if req_precision else "fast"
                _prec_note = (
                    "Whisper precision applied" if req_precision else "Fast preview (stored bounds, no Whisper 2nd pass)"
                )
                # Issue 224: Record precision signature in local derived cache so Draft
                # can reuse this Whisper 2nd pass without rerunning it when unchanged.
                if req_precision:
                    try:
                        _ep_a = str(project_id).replace("episode_", "")
                        _clip_num_a = json_data.get("clip_num")
                        if _clip_num_a is None and clip_idx is not None:
                            _plan_a = load_plan_readonly(project_id)
                            if isinstance(_plan_a, list) and 0 <= int(clip_idx) < len(_plan_a):
                                _clip_num_a = _plan_a[int(clip_idx)].get("num")
                                _write_precision_sig(_ep_a, _clip_num_a, _precision_input_sig(_plan_a[int(clip_idx)]))
                        elif _clip_num_a is not None:
                            _write_precision_sig(_ep_a, _clip_num_a, _precision_input_sig({"segments": segments, "excisions": json_data.get("excisions") or []}))
                    except Exception:
                        pass
                
                response_data = {
                    "preview_url": f"previews/preview_{project_id}_{clip_idx}.mp3?t={int(time.time() * 1000)}",
                    "compile_mode": _compile_mode,
                    "precision": _prec_note,
                }
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(response_data).encode('utf-8'))
                return
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.send_error(500, f"Compilation error: {e}")
                return

        elif parsed_url.path == '/resolved-segment-end':
            # Issue 208: shared precision bounds for the transcript preview
            # (start + stop). Same Whisper authority as cut/Draft; never
            # triggers work.
            # Also served as GET (the preview page fetches with GET).
            # Query: ?id=episode_252&clip=2&start=392.6&end=470.46
            try:
                query = parse_qs(parsed_url.query)
                out = resolve_segment_end_for_preview(
                    query.get('id', [None])[0],
                    query.get('clip', [None])[0],
                    query.get('start', [None])[0],
                    query.get('end', [None])[0])
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, **out,
                }).encode('utf-8'))
                return
            except Exception as e:
                try:
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "success": False, "error": str(e)[:300],
                    }).encode('utf-8'))
                except Exception:
                    pass
                return
        elif parsed_url.path == '/get-clip-intro':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                clip_num = int(clip_num)
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                if not os.path.exists(plan_path):
                    raise Exception("plan.json not found.")
                
                with open(plan_path, "r", encoding="utf-8") as f:
                    plan_data = json.load(f)
                
                clip = None
                for c in plan_data:
                    if c["num"] == clip_num:
                        clip = c
                        break
                if not clip:
                    raise Exception(f"Clip {clip_num} not found in plan.")
                
                title = clip.get("title", "")
                
                import re
                ep_num_match = re.search(r'\d+', project_id)
                ep_num = ep_num_match.group(0) if ep_num_match else project_id
                
                from PIL import Image, ImageDraw, ImageFont
                # Pure Glossy Black (#000000) canvas per Monochrome Noir standard — zero blurred background frame bleed
                width, height = 740, 740
                img = Image.new("RGBA", (width, height), (0, 0, 0, 255))
                draw = ImageDraw.Draw(img)
                
                def find_system_fonts():
                    candidates = [
                        (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\segoeui.ttf"),
                        (r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf"),
                    ]
                    for bold, reg in candidates:
                        if os.path.exists(bold) and os.path.exists(reg):
                            return bold, reg
                    return None, None
                
                font_bold, font_reg = find_system_fonts()
                if font_bold and font_reg:
                    font_title = ImageFont.truetype(font_bold, 44)
                    font_sub = ImageFont.truetype(font_reg, 24)
                else:
                    font_title = ImageFont.load_default()
                    font_sub = ImageFont.load_default()
                
                box_width = int(width * 0.85)
                box_height = 280
                x0 = (width - box_width) // 2
                y0 = height // 2 - 160
                x1 = x0 + box_width
                y1 = y0 + box_height
                
                # Clip 0 (Show Prologue / Ep Intro) has NO Part number; Clip 1+ shows EPISODE <num> • PART <num>
                sub_text = f"EPISODE {ep_num}" if clip_num == 0 else f"EPISODE {ep_num} • PART {clip_num}"
                title_text = title if title else (f"Episode {ep_num}" if clip_num == 0 else f"Part {clip_num}")
                
                bbox_sub = draw.textbbox((0, 0), sub_text, font=font_sub)
                w_sub = bbox_sub[2] - bbox_sub[0]
                draw.text(((width - w_sub) // 2, y0 + 35), sub_text, font=font_sub, fill=(180, 180, 180, 255))
                
                def split_title(text):
                    if "\n" in text:
                        return [line.strip() for line in text.split("\n")]
                    if " : " in text:
                        return [p.strip() for p in text.split(" : ", 1)]
                    words = text.split()
                    if len(words) <= 3:
                        return [text]
                    best_diff = float('inf')
                    best_idx = 1
                    for i in range(1, len(words)):
                        part1 = " ".join(words[:i])
                        part2 = " ".join(words[i:])
                        diff = abs(len(part1) - len(part2))
                        if diff < best_diff:
                            best_diff = diff
                            best_idx = i
                    return [" ".join(words[:best_idx]), " ".join(words[best_idx:])]
                
                title_lines = split_title(title_text)
                
                line_spacing = 12
                line_heights = []
                total_title_h = 0
                for line in title_lines:
                    bbox_l = draw.textbbox((0, 0), line, font=font_title)
                    h_l = bbox_l[3] - bbox_l[1]
                    line_heights.append(h_l)
                    total_title_h += h_l
                total_title_h += line_spacing * (len(title_lines) - 1)
                
                box_content_h = y1 - y0 - 120
                start_y = y0 + 80 + (box_content_h - total_title_h) // 2
                if start_y < y0 + 80:
                    start_y = y0 + 80
                
                curr_y = start_y
                for idx, line in enumerate(title_lines):
                    bbox_line = draw.textbbox((0, 0), line, font=font_title)
                    w_line = bbox_line[2] - bbox_line[0]
                    draw.text(((width - w_line) // 2, curr_y), line, font=font_title, fill=(255, 255, 255, 255))
                    curr_y += line_heights[idx] + line_spacing
                
                line_y = y1 - 35
                line_w = 120
                draw.line([((width - line_w) // 2, line_y), ((width - line_w) // 2 + line_w, line_y)], fill=(80, 80, 80, 255), width=2)
                
                final_img = img.convert("RGB")
                temp_png = f"temp_intro_preview_{project_id}_{clip_num}.png"
                final_img.save(temp_png)
                
                os.makedirs("previews", exist_ok=True)
                out_path = f"previews/intro_{project_id}_{clip_num}.mp4"
                
                music_file = None
                fallback_music = [
                    "title-card-music.mp3",
                    os.path.join("music", "deepDive-soft-ok.mp3"),
                    os.path.join("music", "deepDive-main.mp3"),
                    os.path.join("music", "deepDive-strong.mp3")
                ]
                for cand in fallback_music:
                    if os.path.exists(cand):
                        music_file = cand
                        break
                cmd_ffmpeg = [
                    "ffmpeg", "-y",
                    "-loop", "1",
                    "-r", "30",
                    "-i", temp_png,
                    "-i", music_file,
                    "-filter_complex", "[1:a]afade=t=out:st=1.3:d=0.2[a]",
                    "-map", "0:v",
                    "-map", "[a]",
                    "-c:v", "libx264",
                    "-tune", "stillimage",
                    "-c:a", "aac",
                    "-b:a", "192k",
                    "-ar", "48000",
                    "-ac", "2",
                    "-pix_fmt", "yuv420p",
                    "-t", "1.5",
                    out_path
                ]
                res_ffmpeg = subprocess.run(cmd_ffmpeg, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                
                if os.path.exists(temp_png):
                    try:
                        os.remove(temp_png)
                    except OSError as e:
                        print(f"WARNING: could not remove temp file {temp_png}: {e}")
                        
                if res_ffmpeg.returncode != 0:
                    raise Exception(f"FFmpeg render failed: {res_ffmpeg.stderr.decode('utf-8')}")
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "preview_url": f"/previews/intro_{project_id}_{clip_num}.mp4?t={int(time.time() * 1000)}"
                }).encode('utf-8'))
                return
                
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/get-clip-outro':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                clip_num = int(clip_num)
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                if not os.path.exists(plan_path):
                    plan_path = "plan.json"
                if not os.path.exists(plan_path):
                    raise Exception("plan.json not found.")
                
                with open(plan_path, "r", encoding="utf-8") as f:
                    plan_data = json.load(f)
                
                clip = None
                for c in plan_data:
                    if c["num"] == clip_num:
                        clip = c
                        break
                if not clip:
                    raise Exception(f"Clip {clip_num} not found in plan.")
                
                sorted_clips = sorted(plan_data, key=lambda x: x["num"])
                is_last_clip = (sorted_clips[-1]["num"] == clip_num)
                
                if is_last_clip:
                    self.send_response(400)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "success": False, 
                        "error": "This is the last clip of the episode, so it does not have an outro transition card."
                    }).encode('utf-8'))
                    return
                
                bridge_text_input = clip.get("bridge_text", "")
                if isinstance(bridge_text_input, list):
                    bridge_text = " ".join(bridge_text_input)
                else:
                    bridge_text = str(bridge_text_input).strip()
                
                if not bridge_text:
                    bridge_text = "Next question is coming up..."
                
                os.makedirs("previews", exist_ok=True)
                temp_compiled_audio = f"previews/temp_compiled_audio_{project_id}_{clip_num}.mp3"
                
                info_path = os.path.join(project_dir, "project_info.json")
                with open(info_path, "r", encoding="utf-8") as inf_f:
                    info_data = json.load(inf_f)
                full_audio_path = os.path.join(project_dir, info_data["audio_filename"])
                
                segments = clip.get("segments")
                if not segments or not isinstance(segments, list):
                    segments = []
                    if clip.get("music"):
                        segments.append({
                            "type": "music",
                            "music_file": clip.get("music"),
                            "duration": 5.0,
                            "volume": clip.get("music_volume", 1.0),
                            "crossfade": 1.0
                        })
                    segments.append({
                        "type": "audio",
                        "start": clip.get("start", 0.0),
                        "end": clip.get("end", 0.0),
                        "duration": clip.get("end", 0.0) - clip.get("start", 0.0),
                        "volume": 1.0,
                        "crossfade": 0.0,
                        "text": clip.get("title", "")
                    })
                
                self.compile_segments(segments, temp_compiled_audio, full_audio_path)
                audio_source = temp_compiled_audio
                
                duration = 5.0
                try:
                    dur_cmd = [
                        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", audio_source
                    ]
                    dur_res = subprocess.run(dur_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    if dur_res.returncode == 0:
                        duration = float(dur_res.stdout.strip())
                except Exception as e:
                    print(f"WARNING: ffprobe duration probe failed ({e}) -- using default duration {duration}.")
                
                start_time = max(0.0, duration - 5.0)
                
                from PIL import Image, ImageDraw, ImageFont
                v_width, v_height = 740, 740
                
                img_outro = Image.new("RGB", (v_width, v_height), color=(0, 0, 0))
                draw_outro = ImageDraw.Draw(img_outro)
                
                font_path = "C:\\Windows\\Fonts\\segoeuib.ttf"
                if os.path.exists(font_path):
                    font = ImageFont.truetype(font_path, 34)
                else:
                    font = ImageFont.load_default()
                
                def wrap_text_outro(text, font_obj, max_w):
                    lines = []
                    for paragraph in text.split("\n"):
                        words = paragraph.split()
                        if not words:
                            lines.append("")
                            continue
                        curr = []
                        for word in words:
                            test_line = " ".join(curr + [word])
                            bbox = draw_outro.textbbox((0, 0), test_line, font=font_obj)
                            w = bbox[2] - bbox[0]
                            if w <= max_w:
                                curr.append(word)
                            else:
                                if curr:
                                    lines.append(" ".join(curr))
                                curr = [word]
                        if curr:
                            lines.append(" ".join(curr))
                    return lines
                
                lines = wrap_text_outro(bridge_text, font, v_width - 160)
                
                line_spacing = 18
                line_heights = []
                total_h = 0
                for line in lines:
                    bbox = draw_outro.textbbox((0, 0), line, font=font)
                    h = bbox[3] - bbox[1]
                    line_heights.append(h)
                    total_h += h
                total_h += line_spacing * (len(lines) - 1)
                
                curr_y = (v_height - total_h) // 2
                for idx, line in enumerate(lines):
                    bbox = draw_outro.textbbox((0, 0), line, font=font)
                    w = bbox[2] - bbox[0]
                    draw_outro.text(((v_width - w) // 2, curr_y), line, font=font, fill=(255, 255, 255))
                    curr_y += line_heights[idx] + line_spacing
                
                temp_png_outro = f"temp_outro_preview_{project_id}_{clip_num}.png"
                img_outro.save(temp_png_outro)
                
                os.makedirs("previews", exist_ok=True)
                out_path = f"previews/outro_{project_id}_{clip_num}.mp4"
                
                cmd_ffmpeg_outro = [
                    "ffmpeg", "-y",
                    "-loop", "1",
                    "-r", "30",
                    "-i", temp_png_outro,
                    "-ss", f"{start_time:.6f}",
                    "-i", audio_source,
                    "-map", "0:v",
                    "-map", "1:a",
                    "-c:v", "libx264",
                    "-pix_fmt", "yuv420p",
                    "-af", "afade=t=out:st=0:d=5.0",
                    "-c:a", "aac",
                    "-ar", "48000",
                    "-ac", "2",
                    "-t", "5.0",
                    out_path
                ]
                res_ffmpeg = subprocess.run(cmd_ffmpeg_outro, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                
                if os.path.exists(temp_png_outro):
                    try:
                        os.remove(temp_png_outro)
                    except OSError as e:
                        print(f"WARNING: could not remove temp file {temp_png_outro}: {e}")
                
                temp_audio_gen = f"previews/temp_compiled_audio_{project_id}_{clip_num}.mp3"
                if os.path.exists(temp_audio_gen):
                    try:
                        os.remove(temp_audio_gen)
                    except OSError as e:
                        print(f"WARNING: could not remove temp file {temp_audio_gen}: {e}")
                
                if res_ffmpeg.returncode != 0:
                    raise Exception(f"FFmpeg render failed: {res_ffmpeg.stderr.decode('utf-8')}")
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "preview_url": f"/previews/outro_{project_id}_{clip_num}.mp4?t={int(time.time() * 1000)}"
                }).encode('utf-8'))
                return
                
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/review-episode-bridges':
            project_id = params.get('id', [None])[0]
            content_length = int(self.headers.get('Content-Length', 0))
            custom_prompt = None
            if content_length > 0:
                try:
                    post_data = json.loads(self.rfile.read(content_length).decode('utf-8'))
                    custom_prompt = post_data.get('custom_prompt')
                except Exception:
                    pass

            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                if not os.path.exists(plan_path):
                    raise Exception("plan.json not found.")
                
                sys.path.insert(0, ".")
                from scratch.review_episode_bridges import review_episode_bridges
                success = review_episode_bridges(plan_path, custom_prompt=custom_prompt)
                if not success:
                    raise Exception("Gemini episode bridge review failed.")
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "message": "Episode bridge cards successfully reviewed and updated by AI!"}).encode('utf-8'))
                return
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/export-project-clip':
            project_id = params.get('id', [None])[0]
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                project_dir = os.path.join("projects", project_id)
                info_path = os.path.join(project_dir, "project_info.json")
                with open(info_path, "r", encoding="utf-8") as f:
                    info = json.load(f)
                
                audio_path = os.path.join(project_dir, info["audio_filename"])
                
                json_data = json.loads(post_data.decode('utf-8'))
                segments = json_data.get("segments", [])
                clip_num = json_data.get("clip_num", 0)
                title = json_data.get("title", f"Clip-{clip_num}")
                export_format = json_data.get("export_format", "audio")
                resolution = json_data.get("resolution", "1080x1080")
                bg_color = json_data.get("bg_color", "black")
                
                # Verify clip is locked before exporting
                plan_path = os.path.join(project_dir, "plan.json")
                target_clip = None
                if os.path.exists(plan_path):
                    with open(plan_path, "r", encoding="utf-8") as f:
                        plan = json.load(f)
                    for clip in plan:
                        if int(clip.get("num", -1)) == int(clip_num):
                            target_clip = clip
                            break

                is_clip_locked = target_clip.get("locked") if target_clip else json_data.get("locked", False)
                if not is_clip_locked:
                    self.send_response(403)
                    self.send_header("Content-type", "application/json")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": False, "error": f"Clip {clip_num} is unlocked. Lock clip before exporting."}).encode("utf-8"))
                    return
                
                os.makedirs("clips", exist_ok=True)
                
                # Clean title for filename
                clean_title = "".join(c if c.isalnum() or c in "._-" else "_" for c in title)
                
                # Extract prefix from project ID or default
                prefix = project_id.split("_")[-1] if "_" in project_id else project_id
                if not prefix.isdigit():
                    prefix = project_id
                    
                ext = ".mp4" if export_format == "video" else ".mp3"
                output_filename = f"{prefix}-{clip_num}-{clean_title}{ext}"
                output_path = os.path.join("clips", output_filename)
                
                if export_format == "video":
                    temp_audio = f"temp_export_audio_{project_id}_{clip_num}.mp3"
                    try:
                        # 1. Compile audio segments first to temp_audio
                        self.compile_segments(segments, temp_audio, audio_path)
                        
                        # 2. Mux temp_audio with solid color canvas
                        ffmpeg_color = bg_color.replace('#', '0x')
                        cmd = [
                            "ffmpeg", "-y",
                            "-f", "lavfi",
                            "-i", f"color=c={ffmpeg_color}:s={resolution}:r=25",
                            "-i", temp_audio,
                            "-c:v", "libx264",
                            "-tune", "stillimage",
                            "-c:a", "aac",
                            "-b:a", "192k",
                            "-pix_fmt", "yuv420p",
                            "-shortest",
                            output_path
                        ]
                        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        if res.returncode != 0:
                            raise Exception(f"FFmpeg video muxing failed: {res.stderr.decode('utf-8')}")
                    finally:
                        if os.path.exists(temp_audio):
                            try:
                                os.remove(temp_audio)
                            except OSError as e:
                                print(f"WARNING: could not remove temp file {temp_audio}: {e}")
                else:
                    # Compile segments directly to the production clips folder as mp3
                    self.compile_segments(segments, output_path, audio_path)
                
                response_data = {
                    "success": True,
                    "filename": f"clips/{output_filename}"
                }
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(response_data).encode('utf-8'))
                return
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.send_error(500, f"Export clip error: {e}")
                return
                
        elif parsed_url.path == '/upload-music':
            # Raw binary upload handler for globally shared music stings
            filename = self.headers.get('X-Filename')
            if not filename:
                self.send_error(400, "Missing X-Filename header.")
                return
            
            # Sanitize filename
            filename = re.sub(r'[^a-zA-Z0-9_\-\.\s\(\)]', '_', filename)
            music_dir = "music"
            os.makedirs(music_dir, exist_ok=True)
            dest_path = os.path.join(music_dir, filename)
            
            content_length = int(self.headers.get('Content-Length', 0))
            try:
                print(f"Uploading new global sting: {filename} ({content_length} bytes)")
                with open(dest_path, 'wb') as f:
                    remaining = content_length
                    chunk_size = 64 * 1024
                    while remaining > 0:
                        chunk = self.rfile.read(min(chunk_size, remaining))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "filename": filename}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return
                
        elif parsed_url.path == '/delete-music':
            filename = params.get('file', [None])[0]
            if not filename:
                self.send_error(400, "Missing file parameter.")
                return
            
            filename = os.path.basename(filename) # Sanitize
            file_path = os.path.join("music", filename)
            
            try:
                if os.path.exists(file_path):
                    print(f"Deleting global sting: {filename}")
                    os.remove(file_path)
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": True}).encode('utf-8'))
                    return
                else:
                    self.send_error(404, "File not found.")
                    return
            except Exception as e:
                self.send_error(500, str(e))
                return

        
        elif parsed_url.path == '/polish-clip-text':
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = {}
            if content_length > 0:
                body = self.rfile.read(content_length).decode('utf-8')
                try:
                    post_data = json.loads(body)
                except Exception:
                    pass
            
            raw_text = post_data.get('text', '').strip()
            title = post_data.get('title', '')
            
            if not raw_text:
                self.send_response(400)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": "No text provided"}).encode('utf-8'))
                return
            
            polished_text = None
            _polish_settings = load_settings()
            api_key = _polish_settings.get("gemini_api_key")
            if configure_gemini(api_key):
                try:
                    prompt = (
                        "You are an expert editorial copywriter for a high-end science and philosophy podcast.\n"
                        "Review the following spoken transcript for a short video clip. Fix all phonetic spelling mistakes, "
                        "transcription errors (e.g. Sanskrit breathwork terms like Pranayama, Kumbhaka, Rechaka, Anulom-Vilom, or medical pulmonology terms like atelectrauma, exhale, etc.), "
                        "capitalize first letters of sentences and the first word, fix punctuation, and format the text into clean, readable paragraphs for social media captions (Instagram, LinkedIn, X/Twitter).\n"
                        "DO NOT add conversational filler or alter the speaker's original meaning. Return ONLY the polished, formatted text.\n\n"
                        f"Clip Title: {title}\n"
                        f"Spoken Transcript:\n{raw_text}"
                    )
                    model = None
                    for m_name in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-flash-latest"]:
                        try:
                            model = genai.GenerativeModel(m_name)
                            break
                        except Exception:
                            continue
                    if model:
                        response = model.generate_content(prompt)
                        if response and response.text:
                            polished_text = response.text.strip()
                except Exception as ge:
                    print(f"[AI Polish] Gemini error: {ge}")
            
            if not polished_text:
                polished_text = smart_format_transcript_py(raw_text)
            
            self.send_response(200)
            self.send_header('Content-type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps({"success": True, "polished_text": polished_text}).encode('utf-8'))
            return

        
        elif parsed_url.path == '/open-in-external-editor':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                if not os.path.exists(plan_path):
                    raise Exception(f"plan.json for project {project_id} not found.")
                
                with open(plan_path, "r", encoding="utf-8") as f:
                    plan = json.load(f)
                
                target_clip = None
                for clip in plan:
                    if int(clip.get("num", -1)) == int(clip_num):
                        target_clip = clip
                        break
                
                if not target_clip:
                    raise Exception(f"Clip {clip_num} not found in plan.")
                
                # Get current text
                if target_clip.get("text") and target_clip.get("text").strip():
                    text_content = target_clip.get("text").strip()
                else:
                    speech_texts = []
                    for seg in target_clip.get("segments", []):
                        if seg.get("type") == "audio" and seg.get("text"):
                            speech_texts.append(seg.get("text").strip())
                    text_content = " ".join(speech_texts)
                
                # Write to temporary file in project directory
                temp_filename = f"clip_{clip_num}_transcript.txt"
                temp_filepath = os.path.abspath(os.path.join(project_dir, temp_filename))
                
                with open(temp_filepath, "w", encoding="utf-8") as tf:
                    tf.write(text_content)
                
                # Determine editor command (vault-first via load_settings)
                settings = load_settings()
                
                editor_cmd = settings.get("external_editor") or os.environ.get("VISUAL") or os.environ.get("EDITOR") or "notepad"
                
                try:
                    cmd_args = shlex.split(editor_cmd, posix=(os.name != 'nt'))
                except Exception:
                    cmd_args = [editor_cmd]
                
                # Resolve gvim/vim path directly if needed
                if shutil.which(cmd_args[0]) is None:
                    local_gvim = os.path.expandvars(r'%LOCALAPPDATA%\Programs\Vim\gvim.exe')
                    local_vim = os.path.expandvars(r'%LOCALAPPDATA%\Programs\Vim\vim.exe')
                    if 'gvim' in cmd_args[0].lower() and os.path.exists(local_gvim):
                        cmd_args[0] = local_gvim
                    elif 'vim' in cmd_args[0].lower() and os.path.exists(local_vim):
                        cmd_args[0] = local_vim

                # Filter out -f or --nofork to allow proper GUI detachment
                cmd_args = [arg for arg in cmd_args if arg not in ('-f', '--nofork')]
                cmd_args.append(temp_filepath)
                print(f"[{project_id}][Clip {clip_num}] Launching external editor (non-blocking): {cmd_args}")
                
                # Execute external editor asynchronously so browser is never stuck
                try:
                    if os.name == 'nt':
                        # Use PowerShell Start-Process so it attaches to the interactive user desktop
                        editor_exe = cmd_args[0]
                        remaining_args = " ".join([f'\"{a}\"' for a in cmd_args[1:]])
                        ps_cmd = f"Start-Process -FilePath '{editor_exe}' -ArgumentList '{remaining_args}'"
                        subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd])
                    else:
                        subprocess.Popen(cmd_args)
                except Exception as sub_e:
                    print(f"Specified editor {editor_cmd} failed ({sub_e}), falling back to notepad.exe")
                    if os.name == 'nt':
                        subprocess.Popen(["cmd.exe", "/c", "start", "", "notepad.exe", temp_filepath], shell=True)
                    else:
                        subprocess.Popen(["notepad", temp_filepath])
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, 
                    "filepath": temp_filepath,
                    "filename": temp_filename,
                    "message": f"Opened {temp_filename} in external editor. Save with :w and click Sync Disk (or switch back to tab)."
                }).encode('utf-8'))
                return
                    
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/sync-clip-file':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                project_dir = os.path.join("projects", project_id)
                temp_filename = f"clip_{clip_num}_transcript.txt"
                temp_filepath = os.path.join(project_dir, temp_filename)
                plan_path = os.path.join(project_dir, "plan.json")
                
                if not os.path.exists(temp_filepath):
                    raise Exception(f"File {temp_filename} not found on disk. Open in external editor first.")
                
                with open(temp_filepath, "r", encoding="utf-8") as tf:
                    updated_text = tf.read().strip()
                
                with open(plan_path, "r", encoding="utf-8") as f:
                    plan = json.load(f)
                
                for clip in plan:
                    if int(clip.get("num", -1)) == int(clip_num):
                        clip["text"] = updated_text
                        break
                
                with open(plan_path, "w", encoding="utf-8") as f:
                    json.dump(plan, f, indent=4, ensure_ascii=False)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "text": updated_text}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/export-to-mosaic':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            dry_run = params.get('dry_run', ['false'])[0].lower() in ('true', '1')
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                
                content_length = int(self.headers.get('Content-Length', 0))
                custom_instructions = ""
                custom_prompt = ""
                if content_length > 0:
                    body = self.rfile.read(content_length).decode('utf-8')
                    try:
                        post_data = json.loads(body)
                        custom_instructions = post_data.get('directive', '').strip()
                        custom_prompt = post_data.get('prompt', '').strip()
                        if post_data.get('dry_run') is True:
                            dry_run = True
                    except Exception:
                        pass
                
                # Issue 185: Hub vault settings.json is authoritative (with env overrides
                # and local fallback only when vault is unreachable). Never let stale local
                # ddma/settings.json shadow vault Mosaic credentials on /export-to-mosaic.
                settings = load_settings()
                
                api_key = settings.get("mosaic_api_key")
                agent_id = settings.get("mosaic_agent_id")
                if not api_key or not agent_id:
                    raise Exception("Mosaic API Key and Agent ID must be configured in System Settings first.")
                
                # Issue 218: Resolve canonical hub plan + hub project_info + hub audio FIRST.
                # Local projects/<project_id>/project_info.json is derived cache only, never required.
                project_dir = os.path.join("projects", project_id)
                _ep_num_m, plan_path, info, audio_path = _resolve_canonical_plan_and_audio(project_id)
                if not audio_path or not os.path.exists(audio_path):
                    raise Exception(f"Canonical episode audio for {project_id} not found on hub or locally.")

                # Hub-first plan read (100% read-only on dry_run so no local projects/ cache is created).
                if dry_run:
                    with open(plan_path, "r", encoding="utf-8") as _dpf:
                        plan = json.load(_dpf)
                else:
                    plan = load_plan(project_id, writer="curator")
                if not isinstance(plan, list) or len(plan) == 0:
                    raise Exception(f"plan for project {project_id} is empty or unreadable from dd_hub.")

                # Find matching clip
                target_clip = None
                for clip in plan:
                    if int(clip.get("num", -1)) == int(clip_num):
                        target_clip = clip
                        break
                
                if not target_clip:
                    raise Exception(f"Clip number {clip_num} not found in plan.")

                is_locked = bool(target_clip.get("locked"))
                if not is_locked and not dry_run:
                    self.send_response(403)
                    self.send_header("Content-type", "application/json")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": False, "error": f"Clip {clip_num} is unlocked. Lock clip before exporting to Mosaic."}).encode("utf-8"))
                    return
                
                # Concatenate segment texts to get complete script
                raw_segment_texts = []
                for seg in target_clip.get("segments", []):
                    if seg.get("type") == "audio" and seg.get("text"):
                        raw_segment_texts.append(seg.get("text").strip())
                raw_transcript = " ".join(raw_segment_texts)

                if target_clip.get("text") and target_clip.get("text").strip():
                    saved_text = target_clip.get("text").strip()
                    raw_words = len(raw_transcript.split())
                    saved_words = len(saved_text.split())
                    if raw_words > 0 and abs(saved_words - raw_words) / max(raw_words, saved_words) > 0.15:
                        transcript = raw_transcript
                    else:
                        transcript = saved_text
                else:
                    transcript = raw_transcript
                
                # Generate custom prompt with user's baseline guidelines
                title = target_clip.get("title", f"Clip {clip_num}")
                if custom_prompt:
                    prompt_content = custom_prompt
                else:
                    prompt_content = build_mosaic_prompt_with_context(
                        title=title,
                        transcript=transcript,
                        custom_instructions=custom_instructions
                    )

                # Issue 218: Read-only dry-run preflight proof — zero paid Mosaic API calls, zero writes!
                if dry_run:
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "success": True,
                        "dry_run": True,
                        "paid_call_made": False,
                        "preflight_ok": True,
                        "ready_for_confirmation": True,
                        "project_id": project_id,
                        "clip_num": int(clip_num),
                        "title": title,
                        "locked": is_locked,
                        "plan_path": plan_path,
                        "audio_path": audio_path,
                        "credentials_configured": True,
                        "prompt_length": len(prompt_content),
                        "transcript_words": len(transcript.split()),
                        "segments_count": len(target_clip.get("segments", [])),
                        "excisions_count": len(target_clip.get("excisions") or []),
                        "mosaic_run_id": target_clip.get("mosaic_run_id") or "",
                        "input_kind": "clean_segments_plus_excisions",
                        "upload_body_slot": f"clips/{_ep_num_m}-{int(clip_num)}-mux-body.mp4",
                        "never_uses_packaged_master": True,
                    }).encode('utf-8'))
                    return
                
                # Check if already running
                job_key = (project_id, int(clip_num))
                if job_key in mosaic_runs and mosaic_runs[job_key].get("status") in ("starting", "requesting upload URL", "uploading media", "finalizing upload", "triggering run", "running", "downloading output"):
                    raise Exception("An export is already in progress for this clip.")
                
                # Check for existing run ID in plan.json (cache/resume support)
                force_param = params.get('force', ['false'])[0].lower() == 'true'
                existing_run_id = target_clip.get("mosaic_run_id")
                
                if existing_run_id and not force_param:
                    base_url = "https://api.mosaic.so"
                    headers = {"Authorization": f"Bearer {api_key}"}
                    try:
                        res_status = requests.get(f"{base_url}/agent_run/{existing_run_id}", headers=headers)
                        if res_status.status_code == 200:
                            run_info = res_status.json()
                            status = run_info.get("status")
                            print(f"[{project_id}][Clip {clip_num}] Found existing run {existing_run_id} on Mosaic. API Status: {status}")
                            
                            if status == "completed":
                                # Resume completed run to download video
                                segments = target_clip.get("segments", [])
                                t = threading.Thread(
                                    target=run_mosaic_pipeline,
                                    args=(project_id, int(clip_num), settings, prompt_content, segments, audio_path, existing_run_id),
                                    daemon=True
                                )
                                t.start()
                                
                                self.send_response(200)
                                self.send_header('Content-type', 'application/json')
                                self.send_header('Access-Control-Allow-Origin', '*')
                                self.end_headers()
                                self.wfile.write(json.dumps({
                                    "success": True,
                                    "job_id": f"{project_id}_{clip_num}",
                                    "status_url": f"/get-mosaic-status?id={project_id}&num={clip_num}",
                                    "message": "Resuming completed run to download video."
                                }).encode('utf-8'))
                                return
                            elif status in ("running", "starting"):
                                # Resume active run polling
                                segments = target_clip.get("segments", [])
                                t = threading.Thread(
                                    target=run_mosaic_pipeline,
                                    args=(project_id, int(clip_num), settings, prompt_content, segments, audio_path, existing_run_id),
                                    daemon=True
                                )
                                t.start()
                                
                                self.send_response(200)
                                self.send_header('Content-type', 'application/json')
                                self.send_header('Access-Control-Allow-Origin', '*')
                                self.end_headers()
                                self.wfile.write(json.dumps({
                                    "success": True,
                                    "job_id": f"{project_id}_{clip_num}",
                                    "status_url": f"/get-mosaic-status?id={project_id}&num={clip_num}",
                                    "message": "Resuming active run polling."
                                }).encode('utf-8'))
                                return
                            else:
                                print(f"[{project_id}][Clip {clip_num}] Existing run {existing_run_id} has failed or cancelled. Clearing to start fresh.")
                        else:
                            print(f"[{project_id}][Clip {clip_num}] Existing run {existing_run_id} not found on Mosaic API. Clearing to start fresh.")
                    except Exception as poll_ex:
                        print(f"[{project_id}][Clip {clip_num}] Warning: Failed to query existing run status: {poll_ex}")
                
                # If force rerun, or if the existing run has failed/is missing, clear it in hub plan.json
                if existing_run_id:
                    try:
                        for c in plan:
                            if int(c.get("num", -1)) == int(clip_num):
                                if "mosaic_run_id" in c:
                                    del c["mosaic_run_id"]
                                break
                        save_plan(project_id, plan, writer="curator")
                        print(f"[{project_id}][Clip {clip_num}] Cleared previous mosaic_run_id from hub plan.json")
                    except Exception as clear_ex:
                        print(f"Warning: Failed to clear mosaic_run_id: {clear_ex}")

                # Segments and canonical hub audio source path for automatic draft video generation
                segments = target_clip.get("segments", [])

                # Kick off new thread
                t = threading.Thread(
                    target=run_mosaic_pipeline,
                    args=(project_id, int(clip_num), settings, prompt_content, segments, audio_path),
                    daemon=True
                )
                t.start()

                # Issue 287 Req 1: opt-in parallel Beats TOC design for the
                # same clip (plan flag parallel_toc, off by default). When
                # off the Mosaic run proceeds exactly as before. Best-effort,
                # never raises, never touches the Mosaic run.
                try:
                    _parallel = _maybe_parallel_toc_design(
                        project_id, clip_num, target_clip)
                except Exception as _pe:
                    _parallel = "hook-error (Mosaic run unaffected): %s" % _pe

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "job_id": f"{project_id}_{clip_num}",
                    "status_url": f"/get-mosaic-status?id={project_id}&num={clip_num}",
                    "message": "Mosaic run started.",
                    "parallel_toc": _parallel
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                notify_failure("W3", "export-to-mosaic", f"{project_id} clip {clip_num}: {e}")
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/set-active-master':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            req_source = params.get('source', ['mosaic'])[0].lower()
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                
                source = "manim" if req_source in ("infographic", "manim") else "mosaic"
                ep_num = project_id.replace('episode_', '')
                plan_path = os.path.join("projects", project_id, "plan.json")
                if not os.path.exists(plan_path):
                    plan_path = "plan.json"

                with open(plan_path, "r", encoding="utf-8") as f:
                    plan_data = json.load(f)
                
                t_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if not t_clip:
                    raise Exception(f"Clip {clip_num} not found in plan.")

                t_clip["visual_source"] = source
                with open(plan_path, "w", encoding="utf-8") as f:
                    json.dump(plan_data, f, indent=4)

                docs_plan = os.path.join("docs", "episodes", ep_num, "plan.json")
                if os.path.exists(docs_plan):
                    try:
                        with open(docs_plan, "w", encoding="utf-8") as f:
                            json.dump(plan_data, f, indent=4)
                    except Exception as ex_sync:
                        print(f"Warning: Failed to sync updated plan to docs_plan {docs_plan}: {ex_sync}")

                # Resolve variant source file
                variant_candidates = [
                    os.path.join("clips", f"{ep_num}-{clip_num}-{source}.mp4"),
                ]
                if source == "manim":
                    variant_candidates.append(os.path.join("clips", f"{ep_num}-{clip_num}-infographic.mp4"))
                elif source == "mosaic":
                    m_run_id = t_clip.get("mosaic_run_id")
                    if m_run_id:
                        ensure_local_cache(ep_num, f"{ep_num}-{clip_num}-mosaic-{m_run_id}.mp4")
                        variant_candidates.append(read_working_asset(ep_num, f"{ep_num}-{clip_num}-mosaic-{m_run_id}.mp4"))
                    ensure_local_cache(ep_num, f"{ep_num}-{clip_num}-original.mp4")
                    ensure_audio_slice_cache(ep_num, clip_num)
                    variant_candidates.append(read_working_asset(ep_num, f"{ep_num}-{clip_num}-original.mp4"))

                chosen_variant = None
                for cand in variant_candidates:
                    if os.path.exists(cand) and os.path.getsize(cand) > 10000:
                        chosen_variant = cand
                        break

                synced_deepdive = False
                if chosen_variant:
                    target_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}.mp4")
                    shutil.copy2(chosen_variant, target_mp4)
                    
                    try:
                        deepdive_clips_dir = resolve_deepdive_publication_clips_dir(ep_num)
                        print(f"[{project_id}][Clip {clip_num}] Resolved deepDive publication root: {deepdive_clips_dir}")
                        deepdive_clips_dir.mkdir(parents=True, exist_ok=True)
                        dest_deepdive = os.path.join(str(deepdive_clips_dir), f"{ep_num}-{clip_num}.mp4")
                        shutil.copy2(target_mp4, dest_deepdive)
                        synced_deepdive = True
                        print(f"[{project_id}][Clip {clip_num}] Promoted {source} to ACTIVE MASTER -> synced to deepDive: {dest_deepdive}")
                    except Exception as sync_e:
                        print(f"[{project_id}][Clip {clip_num}] ERROR: Failed to sync promoted active master to deepDive: {sync_e}")
                        raise Exception(f"Failed to stage active master in deepDive publication repo: {sync_e}")
                else:
                    # If variant file doesn't exist yet, trigger compile-clip with this source
                    print(f"[{project_id}][Clip {clip_num}] Compiling fresh {source} as active master...")
                    subprocess.run([_ddma_python(), "ddma.py", "compile-clip", "--num", str(clip_num), "--plan-file", plan_path, "--source", source], check=True)
                    try:
                        deepdive_clips_dir = resolve_deepdive_publication_clips_dir(ep_num)
                        dest_deepdive = os.path.join(str(deepdive_clips_dir), f"{ep_num}-{clip_num}.mp4")
                        if not os.path.exists(dest_deepdive):
                            raise Exception(f"compile-clip succeeded but active master was not staged to {dest_deepdive}")
                        synced_deepdive = True
                    except Exception as verify_e:
                        print(f"[{project_id}][Clip {clip_num}] ERROR: Verification failed after compile-clip: {verify_e}")
                        raise Exception(f"Failed to verify staged active master: {verify_e}")

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "active_master": source,
                    "synced_deepdive": synced_deepdive,
                    "message": f"Active master switched to {source}."
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/compile-clip':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            is_draft = params.get('draft', ['false'])[0].lower() in ('true', '1')
            req_source = params.get('source', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                
                ep_num = project_id.replace('episode_', '')
                # Issue 209 Part A: hub-first canonical plan + episode audio resolution (no silent root plan.json fallback)
                hub_plan_p, _hub_meta_p = _hub_plan_paths(ep_num)
                local_plan_p = os.path.join("projects", project_id, "plan.json")
                if hub_plan_p and os.path.exists(hub_plan_p):
                    plan_path = hub_plan_p
                elif os.path.exists(local_plan_p):
                    plan_path = local_plan_p
                else:
                    raise Exception(f"Canonical plan.json not found on hub or locally for {project_id}.")

                info_path = os.path.join("projects", project_id, "project_info.json")
                p_info = {}
                ep_title = "Life, Death and the Lysosome"
                if os.path.exists(info_path):
                    with open(info_path, "r", encoding="utf-8") as f_info:
                        p_info = json.load(f_info)
                else:
                    p_info = _hub_project_info_readonly(ep_num) or {}
                if p_info.get("title"):
                    ep_title = p_info["title"]
                elif p_info.get("name"):
                    ep_title = p_info["name"]
                audio_file = get_project_canonical_audio_path(os.path.join("projects", project_id), project_id, p_info)
                if not audio_file or not os.path.exists(audio_file):
                    audio_file = _resolve_hub_audio_readonly(ep_num)

                # Smart signature check to avoid redundant audio slicing or video re-encoding
                import hashlib, glob
                need_audio_cut = True
                try:
                    with open(plan_path, "r", encoding="utf-8") as pf_chk:
                        p_data_chk = json.load(pf_chk)
                    t_clip = next((c for c in p_data_chk if str(c.get("num")) == str(clip_num)), None)
                    if t_clip:
                        if not is_draft and not t_clip.get("locked"):
                            self.send_response(403)
                            self.send_header("Content-type", "application/json")
                            self.send_header("Access-Control-Allow-Origin", "*")
                            self.end_headers()
                            self.wfile.write(json.dumps({"success": False, "error": f"Clip {clip_num} is unlocked. Lock clip before compiling."}).encode("utf-8"))
                            return
                        curr_audio_sig = hashlib.md5((json.dumps({
                            "segments": t_clip.get("segments", []),
                            "excisions": t_clip.get("excisions", []),
                        }, sort_keys=True) + str(audio_file)).encode("utf-8")).hexdigest()
                        curr_compile_sig = hashlib.md5(json.dumps({
                            "title": t_clip.get("title", ""),
                            "ep_title": ep_title,
                            "bridge_text": t_clip.get("bridge_text", ""),
                            "mosaic_run_id": t_clip.get("mosaic_run_id"),
                            "visual_source": t_clip.get("visual_source", ""),
                            "infographic_scenes": t_clip.get("infographic_scenes", []),
                            "segments": t_clip.get("segments", []),
                            "excisions": t_clip.get("excisions", []),
                            "force_draft": is_draft,
                            "text": t_clip.get("text", ""),
                            "caption_chunks": t_clip.get("caption_chunks", []),
                            "vertical_format": "1080x1920_ass_v1"
                        }, sort_keys=True).encode("utf-8")).hexdigest()
                        out_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}-draft.mp4" if is_draft else f"{ep_num}-{clip_num}.mp4")
                        if os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 10000 and t_clip.get("_compiled_sig") == curr_compile_sig:
                            print(f"[{project_id}][Clip {clip_num}] Fast-Hit: Master video {out_mp4} is already up-to-date! Returning immediately.")
                            self.send_response(200)
                            self.send_header('Content-type', 'application/json')
                            self.send_header('Access-Control-Allow-Origin', '*')
                            self.end_headers()
                            self.wfile.write(json.dumps({"success": True, "cached": True, "message": "Master video is already compiled and up to date."}).encode('utf-8'))
                            return
                        existing_mp3s = glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}-*.mp3")) + glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}.mp3"))
                        if existing_mp3s and t_clip.get("_audio_sig") == curr_audio_sig:
                            need_audio_cut = False
                            print(f"[{project_id}][Clip {clip_num}] Fast-Hit: Audio segments unchanged, skipping ddma.py cut.")
                except Exception as sig_err:
                    print(f"[{project_id}][Clip {clip_num}] Warning checking cache signatures: {sig_err}")

                # 1. Re-slice fresh audio from canonical plan.json for this clip only if segments changed or MP3 missing
                if need_audio_cut:
                    if not audio_file or not os.path.exists(audio_file):
                        raise Exception(f"Episode audio source missing on hub and locally for {project_id} (cannot cut clip {clip_num}).")
                    cut_cmd = [_ddma_python(), "ddma.py", "cut", "--audio", audio_file, "--plan-file", plan_path, "--out-dir", "clips", "--num", str(clip_num)]
                    print(f"[{project_id}][Clip {clip_num}] Re-slicing fresh audio for Clip {clip_num}: {' '.join(cut_cmd)}")
                    res_cut = subprocess.run(cut_cmd, capture_output=True, text=True, cwd=".")
                    if res_cut.returncode != 0:
                        raise Exception(f"Audio slicing failed for {project_id} clip {clip_num}: {res_cut.stderr or res_cut.stdout}")

                # 2. Synchronously compile intro card, equalized master body, and outro curiosity card
                cmd = [_ddma_python(), "ddma.py", "compile-clip", "--num", str(clip_num), "--plan-file", plan_path]
                if req_source:
                    src_flag = "manim" if req_source in ("infographic", "manim") else "mosaic"
                    cmd.extend(["--source", src_flag])
                if is_draft:
                    cmd.append("--force-draft")
                print(f"[{project_id}][Clip {clip_num}] Starting synchronous compilation: {' '.join(cmd)}")
                proc = subprocess.run(cmd, capture_output=True, text=True, cwd=".")
                if proc.returncode != 0:
                    raise Exception(f"Compile-clip failed with return code {proc.returncode}: {proc.stderr}")
                print(f"[{project_id}][Clip {clip_num}] Synchronous compilation completed successfully!")
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "message": "Compilation completed successfully."}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                notify_failure("W3", "compile-clip", f"{project_id} clip {clip_num}: {e}")
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/draft-start':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            force = params.get('force', ['false'])[0].lower() in ('true', '1')
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise ValueError("Missing project id or clip number.")
                st = _start_async_draft_compile(project_id, clip_num, force=force)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(st).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/draft-snap':
            project_id = params.get('id', [None])[0]
            try:
                content_length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
                mode = str(body.get('mode') or 'zero').lower()
                target_s = float(body.get('target_s', 0.0))
                lo_s = float(body.get('lo_s', target_s))
                hi_s = float(body.get('hi_s', target_s))
                _ep, _plan_p, _pinfo, audio_file = _resolve_canonical_plan_and_audio(project_id)
                if not audio_file or not os.path.exists(audio_file):
                    raise FileNotFoundError(f"Episode audio missing for {project_id}")
                import draft_waveform as _dw
                if mode == 'silence':
                    res = _dw.snap_silence_in_gap(audio_file, target_s, lo_s, hi_s)
                else:
                    res = _dw.snap_zero_crossing_in_gap(audio_file, target_s, lo_s, hi_s)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(res).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/draft-transition-preview':
            # Issue 220: Read-only 6s assembled transition scrub space (repaired peaks JSON or MP3 stream)
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None:
                    raise ValueError("Missing project id or clip number.")
                content_length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
                clip_t = float(body.get('clip_t', 0.0))
                half_win = float(body.get('half_window_s', 3.0))
                full_clip = bool(body.get('full_clip', False))
                excisions_raw = body.get('excisions') or []
                fmt = str(body.get('format') or 'json').lower()
                sel_start = body.get('sel_start')
                sel_end = body.get('sel_end')

                ep_num = str(project_id).replace('episode_', '')
                # Issue 224 Addendum: Resolve canonical Draft slot (-draft.mp4) FIRST
                # (Issue 222 separated Draft preview from packaged master {ep}-{num}.mp4).
                draft_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}-draft.mp4")
                legacy_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}.mp4")
                clip_mp4 = draft_mp4 if (os.path.exists(draft_mp4) and os.path.getsize(draft_mp4) > 10000) else legacy_mp4
                if not os.path.exists(clip_mp4) or os.path.getsize(clip_mp4) <= 10000:
                    raise FileNotFoundError(f"Compiled Draft video not found for {project_id} clip {clip_num} (expected {draft_mp4}).")

                exc_norm = []
                for ex in excisions_raw:
                    try:
                        exc_norm.append({
                            "start_s": float(ex.get("clip_start", ex.get("start_s", 0.0))),
                            "end_s": float(ex.get("clip_end", ex.get("end_s", 0.0))),
                        })
                    except (TypeError, ValueError):
                        continue

                import draft_waveform as _dw
                res = _dw.build_assembled_transition_preview(
                    clip_mp4,
                    clip_t=clip_t,
                    half_window_s=half_win,
                    excisions_clip=exc_norm,
                    num_bins=(1200 if full_clip else 480),
                    sel_start_rel=float(sel_start) if sel_start is not None else None,
                    sel_end_rel=float(sel_end) if sel_end is not None else None,
                    want_mp3=(fmt == 'mp3'),
                    full_clip=full_clip,
                )
                if fmt == 'mp3':
                    mp3 = res.get("mp3_bytes") or b""
                    self.send_response(200)
                    self.send_header("Content-type", "audio/mpeg")
                    self.send_header("Content-Length", str(len(mp3)))
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(mp3)
                else:
                    self.send_response(200)
                    self.send_header("Content-type", "application/json")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(json.dumps(res).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
            return

        elif parsed_url.path == '/clip-lock':
            # Issue 235: Canonical atomic hub-first lock toggle for a single clip.
            # Reads the latest hub plan (so subprocess ddma.py plan_rev bumps never
            # cause stale-write 500s or clobber excisions/captions), updates ONLY
            # target_clip['locked'], and writes hub-first via save_plan().
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise ValueError("Missing project id or clip number.")
                content_length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
                desired_locked = bool(body.get('locked'))
                plan_data = load_plan(project_id, writer="curator")
                if not isinstance(plan_data, list) or not plan_data:
                    raise ValueError(f"Canonical plan for {project_id} is empty or missing.")
                target_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")
                target_clip["locked"] = desired_locked
                new_rev = save_plan(project_id, plan_data, writer="curator")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "project_id": project_id,
                    "num": target_clip.get("num"),
                    "locked": desired_locked,
                    "plan_rev": new_rev,
                }).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/clip-parallel-manim':
            # Issue 292: Cutroom toggle for default-on parallel Manim.
            # Same atomic hub-first flag write as /clip-lock: updates ONLY
            # target_clip['parallel_toc']. Absent flag = on; explicit False
            # = off. Never touches Mosaic runs, renders, or anything else.
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise ValueError("Missing project id or clip number.")
                content_length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
                desired = body.get("parallel", True)
                desired_on = desired is not False
                plan_data = load_plan(project_id, writer="curator")
                if not isinstance(plan_data, list) or not plan_data:
                    raise ValueError(f"Canonical plan for {project_id} is empty or missing.")
                target_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")
                target_clip["parallel_toc"] = desired_on
                new_rev = save_plan(project_id, plan_data, writer="curator")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "project_id": project_id,
                    "num": target_clip.get("num"),
                    "parallel_toc": desired_on,
                    "plan_rev": new_rev,
                }).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/parallel-design-status':
            # Issue 292: reattachable parallel-Manim/design status for one clip.
            # Issue 293: hardened — id/num normalized (locked clips always
            # resolve, never 404 on format variants); hook trace included;
            # plan-load failure reports plan-unavailable (200) instead of
            # erroring. Reads the plan-stored group id, asks Beats for the
            # live group state (5s timeout, best-effort), and falls back to
            # artifact checks when the group is unknown (Beats restarted).
            # Never touches Mosaic runs; a Beats outage is reported, never
            # fatal.
            raw_id = params.get('id', [None])[0]
            raw_num = params.get('num', [None])[0]
            project_id = "episode_%s" % _normalize_parallel_id(raw_id)
            clip_num = str(raw_num).strip() if raw_num is not None else ""
            try:
                if not _normalize_parallel_id(raw_id) or not clip_num:
                    raise ValueError("Missing project id or clip number.")
                try:
                    plan_data = load_plan(project_id, writer="curator") or []
                except Exception as pe:
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps(
                        {"success": True, "project_id": project_id,
                         "num": raw_num, "state": "plan-unavailable",
                         "error": "plan unavailable: %s" % str(pe)[:200]}).encode('utf-8'))
                    return
                target_clip = next((c for c in plan_data if str(c.get("num")) == clip_num), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")
                gid = str(target_clip.get("parallel_design_group") or "")
                memo = str(target_clip.get("parallel_design_status") or "")
                updated = str(target_clip.get("parallel_design_updated_at") or "")
                enabled = _parallel_toc_enabled(target_clip)
                out = {"success": True, "project_id": project_id,
                       "num": target_clip.get("num"),
                       "parallel_toc": enabled, "group": gid, "memo": memo,
                       "hook_fired": bool(gid or memo),
                       "updated_at": updated,
                       "state": "unknown", "progress": None, "error": ""}
                live = None
                if gid:
                    try:
                        r = requests.get(
                            "%s/api/beats/design_status" % BEATS_BASE,
                            params={"group": gid}, timeout=5)
                        if r.ok:
                            live = r.json()
                    except Exception as be:
                        live = {"_unreachable": str(be)[:200]}
                if isinstance(live, dict) and live.get("success"):
                    jobs = live.get("jobs") or []
                    exc = live.get("exceptions") or []
                    if any(str(j.get("status")) == "failed" for j in jobs) or exc:
                        out["state"] = "failed"
                        errs = ["Part %s: %s" % (j.get("clip"), j.get("error") or "failed")
                                for j in exc or jobs if str(j.get("status")) == "failed"]
                        out["error"] = "; ".join(errs)[:500]
                    elif live.get("finished"):
                        out["state"] = "done"
                    else:
                        out["state"] = "running"
                        try:
                            progs = [int(j.get("progress") or 0) for j in jobs]
                            out["progress"] = max(progs) if progs else 0
                        except Exception:
                            out["progress"] = None
                    stages = [str(j.get("stage") or "") for j in jobs
                              if str(j.get("status")) not in ("done", "failed")]
                    out["stage"] = "; ".join([s for s in stages if s][:3])
                elif gid:
                    # Group unknown on Beats (restart) — derive from artifacts.
                    _ep = str(project_id).replace("episode_", "")
                    _man = [os.path.join("clips", "%s-%s-infographic.mp4" % (_ep, clip_num)),
                            os.path.join("clips", "%s-%s-manim.mp4" % (_ep, clip_num))]
                    try:
                        _sb = get_storyboard_filepath(project_id, clip_num)
                    except Exception:
                        _sb = ""
                    if any(os.path.isfile(p) and os.path.getsize(p) > 0 for p in _man):
                        out["state"] = "done"
                        out["stage"] = "artifact present (Beats restarted)"
                    elif _sb and os.path.exists(_sb):
                        out["state"] = "designed"
                        out["stage"] = "storyboard present (Beats restarted)"
                    elif live is not None and isinstance(live, dict) and live.get("_unreachable"):
                        out["state"] = "beats-unreachable"
                        out["error"] = live.get("_unreachable", "")
                    else:
                        out["state"] = "unknown"
                        out["error"] = memo
                else:
                    out["state"] = "off" if not enabled else "idle"
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(out).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/clip-words':
            # Issue 294 Req 1 substrate: word list for the Cutroom Editing
            # modal. Words are body-relative (0 = first audio piece start).
            # Coherent in both states: if the stored words still contain
            # already-excised spans (delete accepted, compile pending), the
            # excised words are filtered and followers shifted; if the words
            # are already post-delete, they are served as-is. Read-only:
            # never writes, never compiles, never touches Mosaic.
            try:
                raw_id = params.get('id', [None])[0]
                raw_num = params.get('num', [None])[0]
                project_id = "episode_%s" % _normalize_parallel_id(raw_id)
                clip_num = str(raw_num).strip() if raw_num is not None else ""
                if not _normalize_parallel_id(raw_id) or not clip_num:
                    raise ValueError("Missing project id or clip number.")
                plan_data = load_plan(project_id, writer="curator") or []
                target_clip = next((c for c in plan_data if str(c.get("num")) == clip_num), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")
                words, vintage = _editing_current_words(
                    target_clip, str(project_id).replace("episode_", ""))
                _pieces, _body = _editing_body_pieces(target_clip)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, "project_id": project_id,
                    "num": target_clip.get("num"),
                    "words": [{"word": w.get("word"), "start": w.get("start"),
                               "end": w.get("end")} for w in words],
                    "count": len(words),
                    "vintage": vintage,
                    "body_duration": _body,
                }).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/clip-joins':
            # Issue 294 Reqs 2+3 substrate: joins + removed-word ledger +
            # predicted duration for the Editing modal. Read-only.
            try:
                raw_id = params.get('id', [None])[0]
                raw_num = params.get('num', [None])[0]
                project_id = "episode_%s" % _normalize_parallel_id(raw_id)
                clip_num = str(raw_num).strip() if raw_num is not None else ""
                if not _normalize_parallel_id(raw_id) or not clip_num:
                    raise ValueError("Missing project id or clip number.")
                plan_data = load_plan(project_id, writer="curator") or []
                target_clip = next((c for c in plan_data if str(c.get("num")) == clip_num), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, "project_id": project_id,
                    "num": target_clip.get("num"),
                    "joins": _editing_joins(target_clip),
                    "ledger": _editing_ledger(target_clip),
                    "duration": _editing_duration(target_clip, plan_data),
                    "excisions_count": len(target_clip.get("excisions") or []),
                }).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/clip-join-audio':
            # Issue 294 Req 2: audition one join. Fresh slices from the
            # canonical source audio (never a stale compiled preview):
            # [before_ep-3, before_ep] + [after_ep, after_ep+3] with a 5ms
            # crossfade at the cut. Read-only: no plan write, no compile.
            try:
                raw_id = params.get('id', [None])[0]
                raw_num = params.get('num', [None])[0]
                raw_join = params.get('join', [None])[0]
                project_id = "episode_%s" % _normalize_parallel_id(raw_id)
                clip_num = str(raw_num).strip() if raw_num is not None else ""
                if not _normalize_parallel_id(raw_id) or not clip_num:
                    raise ValueError("Missing project id or clip number.")
                plan_data = load_plan(project_id, writer="curator") or []
                target_clip = next((c for c in plan_data if str(c.get("num")) == clip_num), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")
                try:
                    join_idx = int(str(raw_join))
                except (TypeError, ValueError):
                    raise ValueError("Missing join index.")
                joins = _editing_joins(target_clip)
                if join_idx < 0 or join_idx >= len(joins):
                    raise ValueError(f"Unknown join {raw_join} (clip has {len(joins)} joins).")
                _j = joins[join_idx]
                _ep, _plan_path, _pinfo, audio_file = _resolve_canonical_plan_and_audio(project_id)
                if not audio_file or not os.path.exists(audio_file):
                    raise ValueError(f"Canonical audio not found for {project_id}.")
                try:
                    _pb = subprocess.run(
                        ["ffprobe", "-v", "error", "-show_entries",
                         "format=duration", "-of",
                         "default=noprint_wrappers=1:nokey=1", audio_file],
                        capture_output=True, text=True, timeout=30)
                    _alen = float((_pb.stdout or "").strip())
                except Exception:
                    _alen = -1.0
                _pre0 = max(0.0, float(_j["before_ep"]) - 3.0)
                _post0 = max(0.0, float(_j["after_ep"]))
                if _alen > 0:
                    _pre0 = min(_pre0, max(0.0, _alen - 0.1))
                    _post0 = min(_post0, max(0.0, _alen - 0.1))
                _proc = subprocess.run(
                    ["ffmpeg", "-y", "-v", "error",
                     "-ss", str(round(_pre0, 3)), "-t", "6", "-i", audio_file,
                     "-ss", str(round(_post0, 3)), "-t", "6", "-i", audio_file,
                     "-filter_complex",
                     "[0:a][1:a]acrossfade=d=0.005:c1=tri:c2=tri[a]",
                     "-map", "[a]", "-ac", "1", "-ar", "44100",
                     "-b:a", "128k", "-f", "mp3", "pipe:1"],
                    capture_output=True, timeout=120)
                _mp3 = _proc.stdout or b""
                if _proc.returncode != 0 or len(_mp3) < 1000:
                    raise ValueError("Join audition render failed: %s" % ((_proc.stderr or b"")[-300:].decode("utf-8", "replace") if isinstance(_proc.stderr, bytes) else str(_proc.stderr or "")[-300:]))
                self.send_response(200)
                self.send_header('Content-type', 'audio/mpeg')
                self.send_header('Content-Length', str(len(_mp3)))
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(_mp3)
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/clip-excise':
            # Issue 294 Req 1: delete interior word/phrase selections.
            # Issue 296: pre-lock gate — refuses locked clips (unlock to
            # edit; editing invalidates the downstream Mosaic run).
            # Body {id, num, ranges: [{start, end}]} in body seconds.
            # One entry id per range (per-cut Undo). Interior cuts join with
            # a 5ms crossfade; edge trims are recorded without a join;
            # music-only selections and whole-segment-emptying deletes are
            # refused with a reason. Persists episode-based
            # excision records (with removed text + entry id), pops the same
            # downstream sigs /draft-accept pops, and starts the same async
            # draft compile (skip_whisper) so words/timings rebuild.
            try:
                content_length = int(self.headers.get('Content-Length', 0))
                _body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
                raw_id = params.get('id', [None])[0] or _body.get('id')
                raw_num = params.get('num', [None])[0] or _body.get('num')
                project_id = "episode_%s" % _normalize_parallel_id(raw_id)
                clip_num = str(raw_num).strip() if raw_num is not None else ""
                if not _normalize_parallel_id(raw_id) or not clip_num:
                    raise ValueError("Missing project id or clip number.")
                _ranges = _body.get('ranges')
                if _ranges is None and _body.get('start') is not None:
                    _ranges = [{"start": _body.get('start'), "end": _body.get('end')}]
                if not isinstance(_ranges, list) or not _ranges:
                    raise ValueError("Missing ranges [{start, end}] in body seconds.")
                plan_data = load_plan(project_id, writer="curator") or []
                target_clip = next((c for c in plan_data if str(c.get("num")) == clip_num), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")

                def _refuse(reason, msg):
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps(
                        {"success": False, "reason": reason,
                         "error": msg}).encode('utf-8'))

                if target_clip.get("locked"):
                    self.send_response(403)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps(
                        {"success": False, "reason": "locked",
                         "error": f"Clip {clip_num} is locked. Unlock clip to edit — editing invalidates the Mosaic run and draft."}).encode('utf-8'))
                    return
                pieces, body_total = _editing_body_pieces(target_clip)
                if body_total <= 0:
                    _refuse("no-audio", "Clip has no speech audio to edit.")
                    return
                words_now, _vintage = _editing_current_words(
                    target_clip, str(project_id).replace("episode_", ""))
                seg_bounds = {}
                for _i, _s, _e in _editing_audio_segments(target_clip):
                    seg_bounds[_i] = (_s, _e)
                _existing = {(int(x.get("seg_index", -1)),
                              round(float(x.get("start_s", x.get("start", 0))), 3),
                              round(float(x.get("end_s", x.get("end", 0))), 3))
                             for x in (target_clip.get("excisions") or [])
                             if isinstance(x, dict)}
                _max_x = 0
                for x in (target_clip.get("excisions") or []):
                    if not isinstance(x, dict):
                        continue
                    _m = re.match(r"^x(\d+)$", str(x.get("entry") or ""))
                    if _m:
                        _max_x = max(_max_x, int(_m.group(1)))
                _new_records = []
                _entries = []
                for _r in _ranges:
                    try:
                        _s = float(_r.get("start"))
                        _e = float(_r.get("end"))
                    except (TypeError, ValueError):
                        _refuse("bad-range", "Each range needs numeric start/end: %r." % (_r,))
                        return
                    if not (0 <= _s < _e <= body_total + 0.01):
                        _refuse("range-out-of-bounds",
                                "Range [%.3f, %.3f] is outside the %.2fs body." % (_s, _e, body_total))
                        return
                    _e = min(_e, body_total)
                    _overlaps = []
                    for (bs, be, si, ps, pe) in pieces:
                        _o0, _o1 = max(_s, bs), min(_e, be)
                        if _o1 > _o0 + 0.002:
                            _overlaps.append((si,
                                              round(ps + (_o0 - bs), 3),
                                              round(ps + (_o1 - bs), 3)))
                    if not _overlaps:
                        _refuse("music-only",
                                "Range [%.3f, %.3f] covers no speech audio (music sting)." % (_s, _e))
                        return
                    # Whole-segment-emptying guard (per touched segment).
                    _by_seg = {}
                    for si, ra, rb in _overlaps:
                        _by_seg.setdefault(si, []).append((ra, rb))
                    for si, _rr in _by_seg.items():
                        _s0, _e0 = seg_bounds.get(si, (None, None))
                        if _s0 is None:
                            continue
                        _cov = []
                        for _ci, _ca, _cb in _editing_merged_cuts(target_clip):
                            if _ci == si:
                                _cov.append((_ca, _cb))
                        _cov.extend(_rr)
                        _cov.sort()
                        _covered = 0.0
                        _cur0 = _cur1 = None
                        for _ca, _cb in _cov:
                            if _cur0 is None:
                                _cur0, _cur1 = _ca, _cb
                            elif _ca <= _cur1 + 0.01:
                                _cur1 = max(_cur1, _cb)
                            else:
                                _covered += _cur1 - _cur0
                                _cur0, _cur1 = _ca, _cb
                        if _cur0 is not None:
                            _covered += _cur1 - _cur0
                        if _covered >= (_e0 - _s0) - 0.01:
                            _refuse("would-empty-segment",
                                    "Range [%.3f, %.3f] would empty speech segment %d — split/trim the segment instead." % (_s, _e, si))
                            return
                    _max_x += 1
                    _entry = "x%d" % _max_x
                    _entries.append(_entry)
                    _txt = " ".join(
                        str(w.get("word") or "").strip() for w in words_now
                        if (float(w.get("start", -1)) + float(w.get("end", w.get("start", -1)))) / 2 >= _s - 0.001
                        and (float(w.get("start", -1)) + float(w.get("end", w.get("start", -1)))) / 2 <= _e + 0.001
                    ).strip()[:300]
                    for si, ra, rb in _overlaps:
                        if (si, ra, rb) in _existing:
                            continue  # idempotent: already excised
                        _new_records.append({
                            "seg_index": si, "start_s": ra, "end_s": rb,
                            "duration_s": round(rb - ra, 3),
                            "entry": _entry, "text": _txt,
                            "selected_body": [round(_s, 3), round(_e, 3)],
                            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        })
                        _existing.add((si, ra, rb))
                if not _new_records:
                    _refuse("already-excised", "Selection is already fully excised.")
                    return
                _exc = list(target_clip.get("excisions") or [])
                _exc.extend(_new_records)
                target_clip["excisions"] = _exc
                # Same downstream invalidation /draft-accept applies.
                target_clip.pop("mosaic_run_id", None)
                target_clip.pop("rendered_duration", None)
                target_clip.pop("audio_duration", None)
                target_clip.pop("_caption_sig", None)
                target_clip.pop("_caption_words_sig", None)
                target_clip.pop("_caption_words", None)
                target_clip.pop("caption_chunks", None)
                try:
                    mosaic_runs.pop((project_id, int(clip_num)), None)
                    _mj = load_mosaic_jobs(project_id)
                    if int(clip_num) in _mj:
                        del _mj[int(clip_num)]
                        save_mosaic_jobs(project_id, _mj)
                except Exception:
                    pass
                target_clip.pop("_compiled_sig", None)
                target_clip.pop("_audio_sig", None)
                save_plan(project_id, plan_data, writer="curator")
                job = _start_async_draft_compile(project_id, clip_num, force=True, skip_whisper=True)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, "project_id": project_id,
                    "num": target_clip.get("num"), "entries": _entries,
                    "removed_s": round(sum(r["duration_s"] for r in _new_records), 3),
                    "excisions": target_clip.get("excisions") or [],
                    "ledger": _editing_ledger(target_clip),
                    "joins": _editing_joins(target_clip),
                    "duration": _editing_duration(target_clip, plan_data),
                    "job": job,
                }).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/clip-unexcise':
            # Issue 294 Req 3: per-cut Undo. Body {id, num, entry}.
            # Removes every record of that entry, invalidates downstream
            # like /clip-excise, and recompiles. Unknown entry = refusal.
            try:
                content_length = int(self.headers.get('Content-Length', 0))
                _body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
                raw_id = params.get('id', [None])[0] or _body.get('id')
                raw_num = params.get('num', [None])[0] or _body.get('num')
                _entry = str(params.get('entry', [None])[0] or _body.get('entry') or "")
                project_id = "episode_%s" % _normalize_parallel_id(raw_id)
                clip_num = str(raw_num).strip() if raw_num is not None else ""
                if not _normalize_parallel_id(raw_id) or not clip_num:
                    raise ValueError("Missing project id or clip number.")
                if not _entry:
                    raise ValueError("Missing entry.")
                plan_data = load_plan(project_id, writer="curator") or []
                target_clip = next((c for c in plan_data if str(c.get("num")) == clip_num), None)
                if target_clip is None:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")
                if target_clip.get("locked"):
                    self.send_response(403)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps(
                        {"success": False, "reason": "locked",
                         "error": f"Clip {clip_num} is locked. Unlock clip to edit — editing invalidates the Mosaic run and draft."}).encode('utf-8'))
                    return
                _before = list(target_clip.get("excisions") or [])
                _after = [x for x in _before
                          if not (isinstance(x, dict) and str(x.get("entry") or "") == _entry)]
                if len(_after) == len(_before):
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps(
                        {"success": False, "reason": "unknown-entry",
                         "error": f"Entry {_entry} not found on clip {clip_num}."}).encode('utf-8'))
                    return
                target_clip["excisions"] = _after
                target_clip.pop("mosaic_run_id", None)
                target_clip.pop("rendered_duration", None)
                target_clip.pop("audio_duration", None)
                target_clip.pop("_caption_sig", None)
                target_clip.pop("_caption_words_sig", None)
                target_clip.pop("_caption_words", None)
                target_clip.pop("caption_chunks", None)
                try:
                    mosaic_runs.pop((project_id, int(clip_num)), None)
                    _mj = load_mosaic_jobs(project_id)
                    if int(clip_num) in _mj:
                        del _mj[int(clip_num)]
                        save_mosaic_jobs(project_id, _mj)
                except Exception:
                    pass
                target_clip.pop("_compiled_sig", None)
                target_clip.pop("_audio_sig", None)
                save_plan(project_id, plan_data, writer="curator")
                job = _start_async_draft_compile(project_id, clip_num, force=True, skip_whisper=True)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, "project_id": project_id,
                    "num": target_clip.get("num"), "entry": _entry,
                    "excisions": target_clip.get("excisions") or [],
                    "ledger": _editing_ledger(target_clip),
                    "joins": _editing_joins(target_clip),
                    "duration": _editing_duration(target_clip, plan_data),
                    "job": job,
                }).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/draft-accept':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise ValueError("Missing project id or clip number.")
                content_length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
                updates = body.get('updates') or []
                excisions_in = body.get('excisions') or []
                rebuild = bool(body.get('rebuild', True))

                _ep, plan_path, _pinfo, audio_file = _resolve_canonical_plan_and_audio(project_id)
                plan_data = load_plan(project_id, writer="curator")
                target_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if not target_clip:
                    raise ValueError(f"Clip {clip_num} not found in plan for {project_id}.")

                import draft_waveform as _dw
                segs = target_clip.get("segments") or []

                # Issue 220: Persist non-destructive excisions to canonical hub plan.json
                persisted_exc = list(target_clip.get("excisions") or [])
                accept_warnings = []
                accept_selected_s = 0.0
                accept_persisted_s = 0.0
                if excisions_in:
                    # Issue 265: same effective bounds the mux uses
                    # (precision, disk-cached — fast when unchanged) and the
                    # real intro offset, so the persisted excision removes
                    # what the user heard. Nothing maps silently.
                    # Issue 279: transcript words bound the tail walk (tail
                    # bleed); missing transcript keeps pre-279 behavior.
                    _ep_acc_279 = str(project_id).replace("episode_", "")
                    try:
                        _hub_acc_279 = resolve_dd_hub_root()
                    except Exception:
                        _hub_acc_279 = None
                    try:
                        _fw_acc_279, _ = _dw.load_episode_transcript_words(
                            _ep_acc_279, ddma_dir=str(DDMA_DIR), dd_hub_root=_hub_acc_279)
                    except Exception:
                        _fw_acc_279 = []
                    wf_map = _dw.build_mux_timeline_and_waveforms(
                        audio_file, target_clip, pad_s=0.5, num_bins=16, run_precision=True,
                        following_words=_fw_acc_279 or None,
                    )
                    out_segs = wf_map.get("segments") or []
                    intro_d = float(wf_map.get("intro_duration") or 1.7)
                    # Issue 280: tail-region mapping for excision — voiced
                    # audio past the last captioned word converts to an end
                    # trim instead of erroring "maps to no speech audio".
                    _tail_map_acc = None
                    try:
                        _chunks_acc = target_clip.get("caption_chunks") or []
                        _flat_acc = []
                        for _ch in _chunks_acc:
                            for _w in (_ch.get("words") if isinstance(_ch, dict) else []) or []:
                                if isinstance(_w, dict) and str(_w.get("word") or "").strip():
                                    _flat_acc.append(_w)
                        _aud_acc = [s for s in out_segs
                                    if isinstance(s, dict) and s.get("type") == "audio"]
                        if _aud_acc and _flat_acc and _fw_acc_279:
                            _last_acc = _aud_acc[-1]
                            _si_acc = _last_acc.get("seg_index")
                            _plan_last_acc = None
                            try:
                                _plan_last_acc = segs[int(_si_acc)] if _si_acc is not None else None
                            except Exception:
                                _plan_last_acc = None
                            if not isinstance(_plan_last_acc, dict):
                                _plan_last_acc = {"start": _last_acc.get("stored_start"),
                                                  "end": _last_acc.get("stored_end"),
                                                  "seg_index": _si_acc}
                            _gw_acc = ""
                            try:
                                _gw_acc = str((_last_acc.get("precision") or {}).get("guard_after") or "")
                            except Exception:
                                _gw_acc = ""
                            _tail_map_acc = _dw.build_tail_map(
                                _flat_acc, _fw_acc_279, _plan_last_acc, guard_word=_gw_acc)
                    except Exception:
                        _tail_map_acc = None
                    for ex in excisions_in:
                        if ex.get("seg_index") is not None and ex.get("start_s") is not None and ex.get("end_s") is not None:
                            _dur = round(float(ex["end_s"]) - float(ex["start_s"]), 3)
                            accept_selected_s += _dur
                            accept_persisted_s += _dur
                            persisted_exc.append({
                                "seg_index": int(ex["seg_index"]),
                                "start_s": round(float(ex["start_s"]), 3),
                                "end_s": round(float(ex["end_s"]), 3),
                                "duration_s": _dur,
                                "transition_id": str(ex.get("transition_id") or ""),
                                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            })
                        elif ex.get("clip_start") is not None and ex.get("clip_end") is not None:
                            res = _dw.apply_clip_excision(
                                float(ex["clip_start"]), float(ex["clip_end"]), out_segs, intro_duration_s=intro_d,
                                tail_map=_tail_map_acc,
                            )
                            accept_selected_s += res["selected_s"]
                            accept_persisted_s += res["mapped_s"]
                            if res["refused"]:
                                accept_warnings.append(res["warning"])
                                continue
                            if res["warning"]:
                                accept_warnings.append(res["warning"])
                            for m in res["mapped"]:
                                m["transition_id"] = str(ex.get("transition_id") or "")
                                m["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                                m["selected_s"] = res["selected_s"]
                                if res["warning"]:
                                    m["note"] = res["warning"]
                                persisted_exc.append(m)
                    target_clip["excisions"] = persisted_exc

                prov_entries = []
                for upd in updates:
                    si = int(upd["seg_index"])
                    if si < 0 or si >= len(segs) or str(segs[si].get("type") or "") != "audio":
                        continue
                    new_start = round(float(upd["start"]), 3)
                    new_end = round(float(upd["end"]), 3)
                    if new_end <= new_start + 0.05:
                        continue
                    segs[si]["start"] = new_start
                    segs[si]["end"] = new_end
                    segs[si]["duration"] = round(new_end - new_start, 3)
                    prov_entries.append({
                        "seg_index": si,
                        "start": new_start,
                        "end": new_end,
                        "snap_note": str(upd.get("snap_note") or ""),
                    })

                total_removed = round(sum(float(e.get("duration_s") or 0.0) for e in persisted_exc), 3)
                target_clip["_precision_provenance"] = {
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "engine": "faster-whisper/large-v3-turbo+transition-excision",
                    "compile_mode": "whisper_precision",
                    "excisions_count": len(persisted_exc),
                    "total_removed_s": total_removed,
                    "segments": prov_entries,
                }
                # Issue 222: Draft excision/edit invalidates downstream Mosaic run + stale
                # captions/signatures once so Mosaic never shows green for stale audio and
                # captions rebuild cleanly with excised words removed and timings shifted.
                if excisions_in or prov_entries:
                    target_clip.pop("mosaic_run_id", None)
                    target_clip.pop("rendered_duration", None)
                    target_clip.pop("audio_duration", None)
                    target_clip.pop("_caption_sig", None)
                    target_clip.pop("_caption_words_sig", None)
                    target_clip.pop("_caption_words", None)
                    target_clip.pop("caption_chunks", None)
                    try:
                        mosaic_runs.pop((project_id, int(clip_num)), None)
                        _mj = load_mosaic_jobs(project_id)
                        if int(clip_num) in _mj:
                            del _mj[int(clip_num)]
                            save_mosaic_jobs(project_id, _mj)
                    except Exception:
                        pass
                target_clip.pop("_compiled_sig", None)
                target_clip.pop("_audio_sig", None)
                save_plan(project_id, plan_data, writer="curator")

                # Issue 220: Accept rebuilds mux/captions WITHOUT silently re-running Whisper!
                job = _start_async_draft_compile(project_id, clip_num, force=True, skip_whisper=True) if rebuild else _draft_job_snapshot(project_id, clip_num)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "rebuilding": rebuild,
                    "excisions_count": len(persisted_exc),
                    "total_removed_s": total_removed,
                    # Issue 265: selected vs persisted + warnings are
                    # persistent (re-fetchable) and copyable — never toast-only.
                    "selected_s": round(accept_selected_s if excisions_in else total_removed, 3),
                    "persisted_s": round(accept_persisted_s if excisions_in else total_removed, 3),
                    "warnings": (accept_warnings if excisions_in else []),
                    "job": job,
                    "provenance": target_clip["_precision_provenance"],
                }).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/publish-clip':
            # Issue 80: per-clip Publish. Locked-gated, scoped git add/commit/push.
            # The lock is the human's sign-off -- never auto-lock here.
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")

                # (a) Verify the clip is locked -- hub plan is primary (load_plan is hub-first).
                plan_data = load_plan(project_id, writer="curator")
                target_clip = None
                for c in plan_data:
                    if int(c.get("num", -1)) == int(clip_num):
                        target_clip = c
                        break
                if target_clip is None:
                    raise Exception(f"Clip {clip_num} not found in plan for {project_id}.")
                if not target_clip.get("locked"):
                    self.send_response(403)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": False, "error": f"Clip {clip_num} is unlocked. Lock clip before publishing."}).encode("utf-8"))
                    return

                ep_num = str(project_id.replace('episode_', '')).replace('.md', '').lstrip('_')
                master_name = f"{ep_num}-{clip_num}.mp4"

                # (b) Ensure the finished canonical master exists: prefer verified local master, else hub primary, else compile.
                os.makedirs("clips", exist_ok=True)
                local_master = os.path.join("clips", master_name)
                hub_master = working_asset_hub_path(ep_num, master_name)
                resolved_file = None
                if os.path.exists(local_master) and os.path.getsize(local_master) > 10000:
                    resolved_file = local_master
                    if hub_master and os.path.exists(hub_master) and os.path.getsize(hub_master) > 10000:
                        if _file_sha256(local_master) != _file_sha256(hub_master):
                            gate_ok, gate_err, gate_info = verify_publish_clip_gate(hub_master, local_master=local_master)
                            if not gate_ok:
                                self.send_response(400)
                                self.send_header('Content-type', 'application/json')
                                self.send_header('Access-Control-Allow-Origin', '*')
                                self.end_headers()
                                self.wfile.write(json.dumps({"success": False, "error": gate_err, "gate": gate_info}).encode("utf-8"))
                                return
                elif hub_master and os.path.exists(hub_master) and os.path.getsize(hub_master) > 10000:
                    print(f"[{project_id}][Clip {clip_num}] Recovering finished master from hub primary store.")
                    resolved_file = hub_master
                else:
                    print(f"[{project_id}][Clip {clip_num}] No finished master -- compiling via ddma.py cut + compile-clip.")
                    local_plan_path = os.path.join("projects", project_id, "plan.json")
                    info_path = os.path.join("projects", project_id, "project_info.json")
                    p_info = {}
                    if os.path.exists(info_path):
                        with open(info_path, "r", encoding="utf-8") as f_info:
                            p_info = json.load(f_info)
                    audio_file = get_project_canonical_audio_path(os.path.join("projects", project_id), project_id, p_info)
                    if audio_file and os.path.exists(audio_file):
                        cut_cmd = [_ddma_python(), "ddma.py", "cut", "--audio", audio_file, "--plan-file", local_plan_path, "--out-dir", "clips", "--num", str(clip_num)]
                        subprocess.run(cut_cmd, capture_output=True, text=True, cwd=".")
                    cmd = [_ddma_python(), "ddma.py", "compile-clip", "--num", str(clip_num), "--plan-file", local_plan_path]
                    src = (target_clip.get("visual_source") or "mosaic").lower()
                    cmd.extend(["--source", "manim" if src in ("infographic", "manim") else "mosaic"])
                    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=".")
                    if proc.returncode != 0:
                        raise Exception(f"Compile-clip failed with return code {proc.returncode}: {proc.stderr[-500:] if proc.stderr else ''}")
                    resolved_file = local_master

                if not (resolved_file and os.path.exists(resolved_file) and os.path.getsize(resolved_file) > 10000):
                    raise Exception(f"Finished master {master_name} is not available (local, hub, and compile all missed).")

                draft_baseline = os.path.join("clips", f"{ep_num}-{clip_num}-draft.mp4")
                gate_ok, gate_err, gate_info = verify_publish_clip_gate(
                    resolved_file,
                    local_master=local_master if os.path.exists(local_master) else None,
                    draft_baseline=draft_baseline if os.path.exists(draft_baseline) else None,
                )
                if not gate_ok:
                    self.send_response(400)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": False, "error": gate_err, "gate": gate_info}).encode("utf-8"))
                    return

                if os.path.abspath(resolved_file) != os.path.abspath(local_master):
                    shutil.copy2(resolved_file, local_master)

                # (c) Resolve the deepDive repo root from git itself (not directory layout):
                # the published master lives in deepDive's src/, and the git commands
                # below must run inside the deepDive git repo.
                try:
                    _rp = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                                         capture_output=True, text=True, cwd=str(DDMA_DIR))
                    repo_root = _rp.stdout.strip() if _rp.returncode == 0 else ""
                except Exception:
                    repo_root = ""
                if not repo_root or not os.path.isdir(os.path.join(repo_root, "src", "ddma", "docs", "episodes")):
                    raise Exception(
                        f"Curator must run from inside the deepDive git repo to publish "
                        f"(resolved repo root from {DDMA_DIR}: {repo_root or 'not a git repo'}).")
                dest_dir = os.path.join(repo_root, "src", "ddma", "docs", "episodes", ep_num, "clips")
                os.makedirs(dest_dir, exist_ok=True)
                dest_clip = os.path.join(dest_dir, master_name)
                shutil.copy2(local_master, dest_clip)

                # (d) Regenerate the episodes manifest (both copies) so availableClips includes the new clip.
                try:
                    ingest_dir = os.path.join(repo_root, "ingest")
                    if ingest_dir not in sys.path:
                        sys.path.insert(0, ingest_dir)
                    import server as _ingest_server
                    _ingest_server.regenerate_episodes_manifest()
                except Exception as me:
                    print(f"[{project_id}][Clip {clip_num}] Manifest regen via ingest failed ({me}) -- surgical fallback.")
                    for mpath in [os.path.join(repo_root, "ddma", "docs", "episodes.json"),
                                  os.path.join(repo_root, "src", "ddma", "docs", "episodes.json")]:
                        try:
                            mdata = []
                            if os.path.exists(mpath):
                                with open(mpath, "r", encoding="utf-8") as mf:
                                    mdata = json.load(mf)
                            if not isinstance(mdata, list):
                                mdata = []
                            entry = next((e for e in mdata if isinstance(e, dict) and str(e.get("id") or e.get("number")) == str(ep_num)), None)
                            if entry is None:
                                entry = {"id": str(ep_num), "number": int(ep_num) if str(ep_num).isdigit() else ep_num,
                                         "title": f"Episode {ep_num}", "planPath": f"episodes/{ep_num}/plan.json",
                                         "clipsDir": f"episodes/{ep_num}/clips", "isDefault": False}
                                mdata.append(entry)
                            avail = entry.get("availableClips") or []
                            if int(clip_num) not in [int(x) for x in avail]:
                                avail.append(int(clip_num))
                            entry["availableClips"] = sorted(avail)
                            os.makedirs(os.path.dirname(mpath), exist_ok=True)
                            with open(mpath, "w", encoding="utf-8") as mf:
                                json.dump(mdata, mf, indent=2)
                        except Exception as fe:
                            print(f"[{project_id}][Clip {clip_num}] Manifest fallback failed for {mpath}: {fe}")

                # (d2) Write the distribution fields into the plan BEFORE the scoped commit:
                # the rendered duration (probed from the staged canonical master) plus the
                # published flag + URL. Hub-first via save_plan (mirrors to the docs/ and
                # src/ published plan copies), so the commit below picks up the copy too.
                clip_url = (f"https://github.com/ashutoshmjain/deepDive/blob/master/src/ddma/docs/episodes/"
                            f"{ep_num}/clips/{master_name}")
                try:
                    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                            "format=duration", "-of", "default=noprint_wrappers=1:nokey=1",
                                            local_master],
                                           capture_output=True, text=True, timeout=30)
                    rendered_dur = round(float(probe.stdout.strip()), 2)
                except Exception as pe:
                    raise Exception(f"Could not probe rendered duration of {master_name}: {pe}")
                target_clip["rendered_duration"] = rendered_dur
                target_clip["published"] = True
                target_clip["published_url"] = clip_url
                save_plan(project_id, plan_data, writer="curator")

                # (d3) Carousel sync (Issue 263/264, player-aware): rebuild
                # the episode page's left-list player in place from the
                # website set plus this clip (add-only, idempotent, never
                # bootstraps an old carousel). The .md change rides the
                # scoped publish commit below. Non-fatal: a refusal is
                # reported in the publish response, never breaks the
                # publish. NOTE: this import is served from sys.modules --
                # restart the curator after pulling sync changes, or a
                # stale process keeps serving the old sync path.
                carousel_sync_status = 'not run'
                try:
                    import carousel_sync as _carousel_sync
                    carousel_sync_status, _cs_detail = \
                        _carousel_sync.sync_carousel_card(
                            repo_root, ep_num, clip_num)
                    print(f"[{project_id}][Clip {clip_num}] Carousel sync: "
                          f"{carousel_sync_status} ({_cs_detail})")
                except Exception as ce:
                    carousel_sync_status = 'not added (%s)' % ce
                    print(f"[{project_id}][Clip {clip_num}] Carousel sync "
                          f"failed: {ce}")

                # (e) Scoped git add + commit + push (cwd = repo root). ONLY the clip,
                # the published plan copy, both manifests, and the episode page
                # (the carousel card; git add is a no-op when the card was
                # already present).
                # NOTE: forward slashes -- a backslash pathspec can silently match nothing on Git for Windows.
                # Idempotent: if everything already matches HEAD (re-publish), report success without committing.
                rel_clip = "src/ddma/docs/episodes/%s/clips/%s" % (ep_num, master_name)
                rel_plancopy = "src/ddma/docs/episodes/%s/plan.json" % ep_num
                rel_manifests = ["ddma/docs/episodes.json",
                                 "src/ddma/docs/episodes.json"]
                rel_page = "src/%s.md" % ep_num
                # Issue 283: the player.json manifest rides every publish
                # (written by sync_carousel_card above; git add is a no-op
                # when the publish changed nothing).
                rel_playermanifest = "src/ddma/docs/episodes/%s/player.json" % ep_num
                rel_scope = [rel_clip, rel_plancopy] + rel_manifests + [rel_page, rel_playermanifest]
                already = False
                try:
                    subprocess.run(["git", "add"] + rel_scope, cwd=repo_root, check=True,
                                   capture_output=True, text=True)
                    staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=repo_root,
                                            capture_output=True, text=True)
                    if not staged.stdout.strip():
                        clean = subprocess.run(["git", "diff", "--quiet", "HEAD", "--"] + rel_scope,
                                               cwd=repo_root, capture_output=True)
                        if clean.returncode == 0:
                            # Remote-aware idempotency (Issue 91): files matching
                            # the LOCAL head is not enough -- the publish commit
                            # may sit unpushed after a failed push. Only report
                            # "already published" when the remote already has HEAD.
                            subprocess.run(["git", "fetch", "origin", "master", "--quiet"],
                                           cwd=repo_root, check=True,
                                           capture_output=True, text=True)
                            ahead = subprocess.run(["git", "rev-list", "--count", "origin/master..HEAD"],
                                                   cwd=repo_root, check=True,
                                                   capture_output=True, text=True)
                            if ahead.stdout.strip() == "0":
                                already = True
                            else:
                                # Unpushed publish commit(s): push now, succeed
                                # only if the push succeeds (same loud failure
                                # as the fresh path via CalledProcessError).
                                subprocess.run(["git", "push"], cwd=repo_root, check=True,
                                               capture_output=True, text=True)
                        else:
                            raise Exception("git add staged nothing though working files differ from HEAD -- refusing to call it published.")
                    if not already:
                        subprocess.run(["git", "commit", "-m", f"publish: clip {ep_num}-{clip_num} via ddma curator"],
                                       cwd=repo_root, check=True, capture_output=True, text=True)
                        subprocess.run(["git", "push"], cwd=repo_root, check=True, capture_output=True, text=True)
                except subprocess.CalledProcessError as ge:
                    raise Exception(f"Git publish failed: {(ge.stderr or ge.stdout or ge)[:500]}")

                # (f) Success with the GitHub URL of the published clip.
                # (Distribution fields were written + mirrored in (d2) above, fresh and
                # already-published paths alike.)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "url": clip_url, "clip": master_name, "already_published": already, "persisted": True, "carousel": carousel_sync_status}).encode('utf-8'))
                return
            except Exception as e:
                print(f"[publish-clip] {project_id} clip {clip_num}: {e}")
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/publish-vertical':
            # Issue 270: Publish vertical 1080x1920 composite. Cutroom Publish
            # semantics scoped to the vertical file: locked-gated, hub-first
            # resolve, copy into the repo website tree, scoped git
            # add/commit/push ON CLICK ONLY (never auto, never re-render).
            # No draft gate (no vertical baseline exists). Issue 283: the
            # player.json manifest is rewritten and the episode page player
            # block rebuilt in place (vertical-first pickup) — all riding
            # the SAME publish commit (atomic, no manual src edit). The
            # plan records vertical_published + vertical_published_url.
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                plan_data = load_plan(project_id, writer="curator")
                target_clip = None
                for c in plan_data:
                    if int(c.get("num", -1)) == int(clip_num):
                        target_clip = c
                        break
                if target_clip is None:
                    raise Exception(f"Clip {clip_num} not found in plan for {project_id}.")
                if not target_clip.get("locked"):
                    self.send_response(403)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": False, "error": f"Clip {clip_num} is unlocked. Lock clip before publishing vertical."}).encode("utf-8"))
                    return
                ep_num = str(project_id.replace('episode_', '')).replace('.md', '').lstrip('_')
                vert_name = f"{ep_num}-{clip_num}-vertical.mp4"
                os.makedirs("clips", exist_ok=True)
                local_vert = os.path.join("clips", vert_name)
                hub_vert = working_asset_hub_path(ep_num, vert_name)
                resolved_file = None
                if hub_vert and os.path.exists(hub_vert) and os.path.getsize(hub_vert) > 10000:
                    resolved_file = hub_vert
                elif os.path.exists(local_vert) and os.path.getsize(local_vert) > 10000:
                    resolved_file = local_vert
                if not resolved_file:
                    raise Exception(f"Vertical {vert_name} is not available (hub primary and local cache both missed). Render it with Render Both first -- publish never renders.")
                try:
                    _rp = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                                         capture_output=True, text=True, cwd=str(DDMA_DIR))
                    repo_root = _rp.stdout.strip() if _rp.returncode == 0 else ""
                except Exception:
                    repo_root = ""
                if not repo_root or not os.path.isdir(os.path.join(repo_root, "src", "ddma", "docs", "episodes")):
                    raise Exception(
                        f"Curator must run from inside the deepDive git repo to publish vertical "
                        f"(resolved repo root from {DDMA_DIR}: {repo_root or 'not a git repo'}).")
                dest_dir = os.path.join(repo_root, "src", "ddma", "docs", "episodes", ep_num, "clips")
                os.makedirs(dest_dir, exist_ok=True)
                dest_vert = os.path.join(dest_dir, vert_name)
                shutil.copy2(resolved_file, dest_vert)
                try:
                    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                            "format=duration", "-of", "default=noprint_wrappers=1:nokey=1",
                                            dest_vert],
                                           capture_output=True, text=True, timeout=30)
                    vertical_dur = round(float(probe.stdout.strip()), 2)
                except Exception as pe:
                    raise Exception(f"Could not probe duration of published {vert_name}: {pe}")
                clip_url = (f"https://github.com/ashutoshmjain/deepDive/blob/master/src/ddma/docs/episodes/"
                            f"{ep_num}/clips/{vert_name}")
                target_clip["vertical_published"] = True
                target_clip["vertical_published_url"] = clip_url
                target_clip["vertical_published_duration"] = vertical_dur
                save_plan(project_id, plan_data, writer="curator")
                # Issue 287: stage the vertical file BEFORE the manifest is
                # computed — the website set is git-tracked, so computing
                # the manifest first ships a horizontal manifest next to a
                # vertical file (the 253-6 shape). Staging is not committing.
                try:
                    subprocess.run(["git", "add", "--", os.path.join(
                        "src", "ddma", "docs", "episodes", ep_num, "clips",
                        vert_name)], cwd=repo_root, check=True,
                        capture_output=True, text=True)
                except Exception as _ae:
                    raise Exception(f"could not stage published {vert_name}: {_ae}")
                # Issue 283: rewrite the player manifest and rebuild the
                # episode page player block (vertical-first pickup) BEFORE
                # the scoped commit so all ride atomically. Issue 287: a
                # sync refusal is FATAL — committing a refused page ships
                # the lie the guard exists to prevent.
                sync_detail = 'manifest+page unchanged'
                try:
                    import carousel_sync as _csync
                    _mchanged, _mpath, _mfest = _csync.write_player_manifest(
                        repo_root, ep_num)
                    _sync_res = _csync.sync_episode_carousel(repo_root, ep_num)
                    if not _sync_res.get("success", True):
                        raise Exception("page sync refused: %s" % (
                            _sync_res.get("error", "unknown")))
                    sync_detail = ('manifest %s, page %s' % (
                        'updated' if _mchanged else 'unchanged',
                        'rebuilt' if _sync_res.get('changed') else 'unchanged'))
                    print(f"[publish-vertical] {project_id} clip {clip_num}: {sync_detail}")
                except Exception as ce:
                    raise Exception("manifest/page sync refused: %s" % ce)
                # Issue 287: never commit a lie — a tracked + flagged
                # vertical missing from the fresh manifest refuses the
                # publish instead of shipping horizontal next to vertical.
                try:
                    import carousel_sync as _csync2
                    _downgraded = _csync2.assert_no_tracked_vertical_downgrade(
                        repo_root, ep_num)
                except Exception:
                    _downgraded = []
                if _downgraded:
                    raise Exception(
                        f"manifest downgrade refused: tracked+published vertical "
                        f"clip(s) {_downgraded} missing from player.json — "
                        f"not calling clip {clip_num} published")
                rel_vert = "src/ddma/docs/episodes/%s/clips/%s" % (ep_num, vert_name)
                rel_plancopy = "src/ddma/docs/episodes/%s/plan.json" % ep_num
                rel_manifest = "src/ddma/docs/episodes/%s/player.json" % ep_num
                rel_page = "src/%s.md" % ep_num
                rel_scope = [rel_vert, rel_plancopy, rel_manifest, rel_page]
                already = False
                try:
                    subprocess.run(["git", "add"] + rel_scope, cwd=repo_root, check=True,
                                   capture_output=True, text=True)
                    staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=repo_root,
                                            capture_output=True, text=True)
                    if not staged.stdout.strip():
                        clean = subprocess.run(["git", "diff", "--quiet", "HEAD", "--"] + rel_scope,
                                               cwd=repo_root, capture_output=True)
                        if clean.returncode == 0:
                            subprocess.run(["git", "fetch", "origin", "master", "--quiet"],
                                           cwd=repo_root, check=True,
                                           capture_output=True, text=True)
                            ahead = subprocess.run(["git", "rev-list", "--count", "origin/master..HEAD"],
                                                   cwd=repo_root, check=True,
                                                   capture_output=True, text=True)
                            if ahead.stdout.strip() == "0":
                                already = True
                            else:
                                subprocess.run(["git", "push"], cwd=repo_root, check=True,
                                               capture_output=True, text=True)
                        else:
                            raise Exception("git add staged nothing though working files differ from HEAD -- refusing to call it published.")
                    if not already:
                        subprocess.run(["git", "commit", "-m", f"publish: vertical {ep_num}-{clip_num} via ddma curator"],
                                       cwd=repo_root, check=True, capture_output=True, text=True)
                        subprocess.run(["git", "push"], cwd=repo_root, check=True, capture_output=True, text=True)
                    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root,
                                          capture_output=True, text=True, check=True)
                    commit_sha = head.stdout.strip()
                except subprocess.CalledProcessError as ge:
                    raise Exception(f"Git publish failed: {(ge.stderr or ge.stdout or ge)[:500]}")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "url": clip_url, "clip": vert_name, "commit": commit_sha, "already_published": already, "persisted": True, "sync": sync_detail, "curator_sha": CURATOR_CODE_SHA}).encode('utf-8'))
                return
            except Exception as e:
                print(f"[publish-vertical] {project_id} clip {clip_num}: {e}")
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/open-storyboard-in-editor':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                filepath = get_storyboard_filepath(project_id, clip_num)
                if not os.path.exists(filepath):
                    generate_or_load_storyboard_data(project_id, clip_num)
                
                settings = load_settings()
                editor_cmd = settings.get("external_editor") or os.environ.get("VISUAL") or os.environ.get("EDITOR") or "gvim"
                try:
                    cmd_args = shlex.split(editor_cmd, posix=(os.name != 'nt'))
                except Exception:
                    cmd_args = [editor_cmd]
                
                if shutil.which(cmd_args[0]) is None:
                    local_gvim = os.path.expandvars(r'%LOCALAPPDATA%\Programs\Vim\gvim.exe')
                    local_vim = os.path.expandvars(r'%LOCALAPPDATA%\Programs\Vim\vim.exe')
                    if 'gvim' in cmd_args[0].lower() and os.path.exists(local_gvim):
                        cmd_args[0] = local_gvim
                    elif 'vim' in cmd_args[0].lower() and os.path.exists(local_vim):
                        cmd_args[0] = local_vim

                cmd_args = [arg for arg in cmd_args if arg not in ('-f', '--nofork')]
                cmd_args.append(filepath)
                print(f"[{project_id}][Clip {clip_num}] Launching external editor on storyboard: {cmd_args}")
                
                if os.name == 'nt':
                    editor_exe = cmd_args[0]
                    remaining_args = " ".join([f'"{a}"' for a in cmd_args[1:]])
                    ps_cmd = f"Start-Process -FilePath '{editor_exe}' -ArgumentList '{remaining_args}'"
                    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd])
                else:
                    subprocess.Popen(cmd_args)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "filepath": filepath,
                    "filename": os.path.basename(filepath),
                    "editor": editor_cmd,
                    "message": f"Opened {os.path.basename(filepath)} in {editor_cmd}."
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/sync-storyboard':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                filepath = get_storyboard_filepath(project_id, clip_num)
                if not os.path.exists(filepath):
                    raise Exception(f"Storyboard file {filepath} not found on disk.")
                
                with open(filepath, "r", encoding="utf-8") as f:
                    sb = json.load(f)
                
                scenes = sb.get("scenes") or []
                if not scenes:
                    raise Exception("No scenes found in storyboard file.")
                
                plan_path = os.path.join("projects", project_id, "plan.json")
                if not os.path.exists(plan_path):
                    plan_path = "plan.json"
                with open(plan_path, "r", encoding="utf-8") as pf:
                    plan_data = json.load(pf)
                t_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if t_clip:
                    t_clip["infographic_scenes"] = scenes
                    with open(plan_path, "w", encoding="utf-8") as pf_w:
                        json.dump(plan_data, pf_w, indent=4)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "storyboard": sb,
                    "scene_count": len(scenes)
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/save-storyboard':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                content_len = int(self.headers.get('Content-Length', 0))
                raw_body = self.rfile.read(content_len).decode('utf-8')
                sb_data = json.loads(raw_body)
                
                filepath = get_storyboard_filepath(project_id, clip_num)
                with open(filepath, "w", encoding="utf-8") as f:
                    json.dump(sb_data, f, indent=2)
                
                scenes = sb_data.get("scenes") or []
                plan_path = os.path.join("projects", project_id, "plan.json")
                if not os.path.exists(plan_path):
                    plan_path = "plan.json"
                with open(plan_path, "r", encoding="utf-8") as pf:
                    plan_data = json.load(pf)
                t_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if t_clip and scenes:
                    t_clip["infographic_scenes"] = scenes
                    with open(plan_path, "w", encoding="utf-8") as pf_w:
                        json.dump(plan_data, pf_w, indent=4)

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/render-local-infographic':
            # Issues 171: the Cutroom library-Manim path is REMOVED. Creating
            # Manim happens in Beats Studio; Cutroom only previews existing
            # Beats renders read-only. Refuse loudly so any accidental caller
            # fails fast instead of overwriting a Beats design with a library
            # stitch into the shared infographic filename.
            try:
                self.send_response(410)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": False,
                    "error": "Gone: Cutroom library Manim render removed (Issues 171). Create Manim in Beats Studio; Cutroom only previews existing Beats renders.",
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return

        elif parsed_url.path == '/update-archetype-beat':
            # Issues 171: retired beat-finesse endpoint. Its recompile_short
            # branch library-stitched into the shared infographic filename --
            # the same black-hole overwrite removed above -- and nothing calls
            # this route anymore. Refuse loudly instead of deleting the shared
            # archetype library code (still importable for non-HTTP use).
            try:
                self.send_response(410)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": False,
                    "error": "Gone: per-beat archetype endpoint retired (Issues 171). Create Manim in Beats Studio; Cutroom only previews existing Beats renders.",
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return

        elif parsed_url.path == '/generate-clip-captions':
            try:
                query = parse_qs(parsed_url.query)
                project_id = query.get('id', [None])[0]
                clip_num = query.get('num', [None])[0]
                force_whisper = query.get('whisper', ['false'])[0].lower() == 'true'

                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing id or num parameter")

                content_len = int(self.headers.get('Content-Length', 0))
                req_body = {}
                if content_len > 0:
                    raw_body = self.rfile.read(content_len).decode('utf-8')
                    try:
                        req_body = json.loads(raw_body)
                    except Exception:
                        pass

                plan_path = os.path.join("projects", project_id, "plan.json")
                if not os.path.exists(plan_path):
                    plan_path = "plan.json"

                with open(plan_path, "r", encoding="utf-8") as pf:
                    plan_data = json.load(pf)

                t_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if not t_clip:
                    raise Exception(f"Clip {clip_num} not found in {plan_path}")

                if "text" in req_body and req_body["text"] is not None:
                    t_clip["text"] = req_body["text"]

                ep_num = project_id.replace('episode_', '')
                import glob
                if os.getcwd() not in sys.path:
                    sys.path.insert(0, os.getcwd())
                import ddma as ddma_mod

                # Ensure rendered clip MP3 exists if force_whisper is requested
                mp3_matches = glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}-*.mp3")) + glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}.mp3"))
                if force_whisper and not mp3_matches:
                    info_path = os.path.join("projects", project_id, "project_info.json")
                    audio_file = None
                    if os.path.exists(info_path):
                        with open(info_path, "r", encoding="utf-8") as f_info:
                            p_info = json.load(f_info)
                            audio_file = p_info.get("audio_file") or p_info.get("audio_filename")
                    if audio_file and not os.path.exists(audio_file):
                        audio_file = os.path.join("projects", project_id, audio_file)
                    if not audio_file or not os.path.exists(audio_file):
                        for candidate_ext in [f"{ep_num}.m4a", f"{ep_num}.mp3", f"episode_{ep_num}.m4a", f"episode_{ep_num}.mp3"]:
                            candidate_path = os.path.join("projects", project_id, candidate_ext)
                            if os.path.exists(candidate_path):
                                audio_file = candidate_path
                                break
                    if audio_file and os.path.exists(audio_file):
                        subprocess.run([_ddma_python(), "ddma.py", "cut", "--audio", audio_file, "--plan-file", plan_path, "--out-dir", "clips", "--num", str(clip_num)], capture_output=True, text=True)
                        mp3_matches = glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}-*.mp3")) + glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}.mp3"))

                audio_path_for_caps = mp3_matches[0] if mp3_matches else None

                # Compute body duration from segments
                body_dur = 0.0
                segs = t_clip.get("segments", [])
                if segs:
                    for idx_s, s_obj in enumerate(segs):
                        body_dur += float(s_obj.get("duration", 0.0))
                        if idx_s < len(segs) - 1:
                            body_dur -= float(s_obj.get("crossfade", 0.0))
                else:
                    body_dur = max(0.0, float(t_clip.get("end", 0.0)) - float(t_clip.get("start", 0.0)))

                sorted_clips = sorted(plan_data, key=lambda x: x.get("num", 0))
                is_last = (sorted_clips[-1].get("num") == t_clip.get("num")) if sorted_clips else False

                chunks = ddma_mod.generate_clip_captions(
                    t_clip,
                    plan_file=plan_path,
                    audio_path=audio_path_for_caps,
                    intro_offset=1.5,
                    body_duration=body_dur,
                    has_outro=(not is_last),
                    force_whisper=force_whisper,
                    force_realign=True
                )

                with open(plan_path, "w", encoding="utf-8") as pf_w:
                    json.dump(plan_data, pf_w, indent=4)

                docs_plan_path = os.path.join("docs", "episodes", ep_num, "plan.json")
                if os.path.exists(docs_plan_path):
                    try:
                        with open(docs_plan_path, "w", encoding="utf-8") as dpf_w:
                            json.dump(plan_data, dpf_w, indent=4)
                    except Exception:
                        pass

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "caption_chunks": chunks,
                    "count": len(chunks)
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/generate-manim-infographic':
            # Beats target for H2 design groups and /api/beats/manim_retrigger.
            # Manual Manim path only: storyboard via
            # generate_or_load_storyboard_data, then the existing Manim render
            # step (manim_infographic_engine.render_manim_infographic_mp4),
            # then the existing compile path (`ddma.py compile-clip --source
            # manim`). Serves any episode_* project. Never touches Mosaic, never
            # substitutes another file when the render produces nothing.
            try:
                query = parse_qs(parsed_url.query)
                project_id = query.get('id', [None])[0]
                clip_num = query.get('num', [None])[0]
                force_regen = query.get('force', ['false'])[0].lower() in ('true', '1')
                wants_async = query.get('async', ['false'])[0].lower() in ('true', '1')

                content_len = int(self.headers.get('Content-Length', 0))
                req_body = {}
                if content_len > 0:
                    try:
                        req_body = json.loads(self.rfile.read(content_len).decode('utf-8'))
                    except Exception:
                        req_body = {}
                if not isinstance(req_body, dict):
                    req_body = {}

                # Beats design-group body shape: {"ep": <num>, "clip_num": N}.
                if (not project_id) and req_body.get("ep") is not None:
                    project_id = f"episode_{req_body.get('ep')}"
                if (clip_num is None or str(clip_num).strip() == "") and req_body.get("clip_num") is not None:
                    clip_num = req_body.get("clip_num")
                if req_body.get("force_regen") is True:
                    force_regen = True

                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing id or num parameter")
                if not re.match(r"^episode_\d+$", str(project_id)):
                    self.send_response(400)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": False, "error": f"Refusing: unknown project id (got {project_id})"}).encode('utf-8'))
                    return

                if os.getcwd() not in sys.path:
                    sys.path.insert(0, os.getcwd())
                import glob as _glob
                import manim_infographic_engine as _manim_engine

                custom_directive = str(req_body.get("directive") or req_body.get("instructions") or req_body.get("custom_directive") or "").strip()
                req_kind = req_body.get("kind")
                req_eq_ref = req_body.get("equation_ref")
                req_diagram = req_body.get("diagram")
                req_diagram_text = req_body.get("diagram_text")
                req_anchor_label = req_body.get("anchor_label")
                req_anchor_hook = req_body.get("anchor_hook")
                req_link_platform = req_body.get("link_platform")
                req_prompt_override = req_body.get("prompt_override")
                req_toc_items = req_body.get("toc_items")
                req_toc_title = req_body.get("toc_title")
                is_rerender = bool(req_body.get("rerender")) or (
                    not force_regen and any(
                        req_body.get(k) is not None and str(req_body.get(k)).strip() != ""
                        for k in ("kind", "equation_ref", "diagram", "diagram_text", "anchor_label", "anchor_hook", "link_platform", "prompt_override", "toc_items", "toc_title")
                    )
                )

                fresh_design = None
                fresh_reports = []
                rev1 = None
                _h2_ep_num = str(project_id).replace('episode_', '')
                _req_directive_raw = req_body.get("directive")
                _eff_rerender_directive = (
                    _req_directive_raw
                    if (_req_directive_raw is not None and (str(_req_directive_raw).strip() != "" or bool(req_body.get("clear_directive"))))
                    else None
                )
                if force_regen:
                    import manim_fresh_design as _fresh
                    import spec_h2_composite_assembler as _h2a
                    _plan_pre = load_plan(project_id) or []
                    _pre_clip = next((c for c in _plan_pre if str(c.get("num")) == str(clip_num)), None) or {}
                    _hub_root_pre = resolve_dd_hub_root()
                    _plan_text = _h2a.resolve_clip_text(
                        _pre_clip, ep=_h2_ep_num, ddma_dir=DDMA_DIR, dd_hub_root=_hub_root_pre)
                    _transcript = str(req_body.get('transcript') or _plan_text or _pre_clip.get('text') or '').strip()
                    _title = str(req_body.get('title') or _pre_clip.get('title') or 'Deep Dive').strip()
                    if not _transcript:
                        raise Exception('No transcript for fresh design (caption data required; never a silent fallback)')
                    _catalog = _fresh.fetch_episode_equations(_h2_ep_num)
                    if not _catalog:
                        raise Exception(f'Episode-page equation catalog empty (deepdive.shutri.com/{_h2_ep_num}.html unreachable?)')
                    _sb_dir = os.path.join("projects", project_id, "storyboards")
                    _prior = {}
                    try:
                        for _fn in os.listdir(_sb_dir):
                            if not (_fn.startswith('clip_') and _fn.endswith('_storyboard.json')):
                                continue
                            try:
                                _n = _fn[len('clip_'): -len('_storyboard.json')]
                                if str(_n) == str(clip_num):
                                    continue
                                with open(os.path.join(_sb_dir, _fn), 'r', encoding='utf-8') as _fh:
                                    _d = json.load(_fh).get('design') or {}
                                if _d.get('equation_norm'):
                                    _prior[str(_n)] = _d['equation_norm']
                            except Exception:
                                pass
                    except Exception:
                        pass
                    _settings = load_settings()
                    _api_key = _settings.get('gemini_api_key') or os.environ.get('GEMINI_API_KEY')
                    _g_mod = genai if (HAS_GENAI and configure_gemini(_api_key)) else None
                    _design_dur = float(_pre_clip.get("audio_duration") or _pre_clip.get("duration") or 120.0)
                    _links_map = _fresh.fetch_episode_dissemination_links(_h2_ep_num, hub_root=resolve_dd_hub_root())
                    _want_toc = (str(req_kind or "").strip().lower() == "toc") or _fresh._directive_forces_toc(custom_directive)
                    _timed_words = (_h2a.resolve_clip_timed_words(
                                        _pre_clip, ep=_h2_ep_num, ddma_dir=DDMA_DIR, dd_hub_root=_hub_root_pre)[0]
                                    if _want_toc else [])
                    _siblings = [_h2a.resolve_clip_text(oc, ep=_h2_ep_num, ddma_dir=DDMA_DIR, dd_hub_root=_hub_root_pre)
                                 for oc in _plan_pre
                                 if str(oc.get("num")) != str(clip_num)] if _want_toc else []
                    _art, fresh_reports = _fresh.design_clip_artifact(
                        _transcript, _title, _design_dur, _catalog,
                        genai_mod=_g_mod, prior_equations=_prior,
                        clip_num=clip_num,
                        directive=custom_directive or None,
                        kind=req_kind, equation_ref=req_eq_ref,
                        diagram=req_diagram, diagram_text=req_diagram_text,
                        anchor_label=req_anchor_label,
                        anchor_hook=req_anchor_hook,
                        prompt_override=req_prompt_override,
                        link_platform=req_link_platform,
                        links_map=_links_map,
                        ep_num=_h2_ep_num,
                        toc_items=req_toc_items,
                        toc_title=req_toc_title,
                        toc_times=None,
                        timed_words=_timed_words or None,
                        other_texts=_siblings or None)
                    fresh_design = _art['design']
                    _tex_norm = (fresh_design or {}).get("equation_norm")
                    if _tex_norm:
                        _tex_idx = _fresh.match_tex_for_norm(_tex_norm)
                        if _tex_idx is not None:
                            fresh_design["equation_tex"] = _fresh.EPISODE_TEX_SOURCES[_tex_idx]
                        else:
                            _eq_ref_idx = (fresh_design or {}).get("equation_ref")
                            _cat_entry = (_catalog[_eq_ref_idx]
                                          if (_eq_ref_idx is not None and 0 <= int(_eq_ref_idx) < len(_catalog))
                                          else next((c for c in _catalog if c.get("norm") == _tex_norm), None))
                            _resolved_tex = _fresh.resolve_catalog_tex(_cat_entry, idx=_eq_ref_idx, ep_num=_h2_ep_num)
                            if _resolved_tex:
                                fresh_design["equation_tex"] = _resolved_tex
                    _stages = _art['stages']
                    for _st in _stages:
                        _st.setdefault('labels', [_title.upper()[:24]])
                        _st.setdefault('archetype', 'fresh-' + str(_st.get('kind', 'title')))
                    storyboard = {
                        '_rule_engine': {
                            'standard': 'H2 fresh-cast: title plus one artifact, stages at sentence boundaries',
                            'theme': 'Pure Monochrome Shining White on Black',
                            'no_archetypes': True,
                        },
                        'clip_num': int(clip_num),
                        'clip_title': _title,
                        'total_duration': 0.0,
                        'design': fresh_design,
                        'scenes': _stages,
                        'stages': _stages,
                    }
                    _plan_path0 = os.path.join("projects", project_id, "plan.json")
                    _plan0 = load_plan(project_id) or []
                    _tc0 = next((c for c in _plan0 if str(c.get("num")) == str(clip_num)), None)
                    if _tc0 is None:
                        raise Exception('Clip ' + str(clip_num) + ' not found in ' + _plan_path0)
                    _tc0['infographic_scenes'] = _stages
                    rev1 = save_plan(project_id, _plan0)
                    with open(get_storyboard_filepath(project_id, clip_num), "w", encoding="utf-8") as _fh0:
                        json.dump(storyboard, _fh0, indent=2)
                elif is_rerender:
                    import manim_fresh_design as _fresh
                    _sb_file = get_storyboard_filepath(project_id, clip_num)
                    if not os.path.exists(_sb_file):
                        raise Exception(f"No stored design for clip {clip_num} (select a Manim kind in Beats Studio first)")
                    with open(_sb_file, "r", encoding="utf-8") as _fhr:
                        storyboard = json.load(_fhr)
                    import spec_h2_composite_assembler as _h2a2
                    _plan_pre = load_plan(project_id) or []
                    _pre_clip = next((c for c in _plan_pre if str(c.get("num")) == str(clip_num)), None) or {}
                    _hub_root_re = resolve_dd_hub_root()
                    _plan_text = _h2a2.resolve_clip_text(
                        _pre_clip, ep=_h2_ep_num, ddma_dir=DDMA_DIR, dd_hub_root=_hub_root_re)
                    _transcript = str(req_body.get('transcript') or _plan_text or _pre_clip.get('text') or '').strip()
                    _title = str(req_body.get('title') or storyboard.get('clip_title') or _pre_clip.get('title') or 'Deep Dive').strip()
                    _catalog = _fresh.fetch_episode_equations(_h2_ep_num)
                    _sb_dir = os.path.join("projects", project_id, "storyboards")
                    _prior = {}
                    try:
                        for _fn in os.listdir(_sb_dir):
                            if not (_fn.startswith('clip_') and _fn.endswith('_storyboard.json')):
                                continue
                            try:
                                _n = _fn[len('clip_'): -len('_storyboard.json')]
                                if str(_n) == str(clip_num):
                                    continue
                                with open(os.path.join(_sb_dir, _fn), 'r', encoding='utf-8') as _fh:
                                    _d = json.load(_fh).get('design') or {}
                                if _d.get('equation_norm'):
                                    _prior[str(_n)] = _d['equation_norm']
                            except Exception:
                                pass
                    except Exception:
                        pass
                    _design_dur = float(storyboard.get("total_duration") or _pre_clip.get("audio_duration") or _pre_clip.get("duration") or 120.0)
                    _links_map = _fresh.fetch_episode_dissemination_links(_h2_ep_num, hub_root=resolve_dd_hub_root())
                    _timed_words2, _ = _h2a2.resolve_clip_timed_words(
                        _pre_clip, ep=_h2_ep_num, ddma_dir=DDMA_DIR, dd_hub_root=_hub_root_re)
                    _siblings2 = [_h2a2.resolve_clip_text(oc, ep=_h2_ep_num, ddma_dir=DDMA_DIR, dd_hub_root=_hub_root_re)
                                  for oc in _plan_pre
                                  if str(oc.get("num")) != str(clip_num)]
                    storyboard, _changed = _fresh.apply_configurator_overrides_to_storyboard(
                        storyboard, _transcript, _title, _design_dur, _catalog,
                        prior_equations=_prior, clip_num=clip_num,
                        kind=req_kind, equation_ref=req_eq_ref,
                        diagram=req_diagram, diagram_text=req_diagram_text,
                        anchor_label=req_anchor_label,
                        anchor_hook=req_anchor_hook,
                        directive=_eff_rerender_directive,
                        prompt_override=req_prompt_override,
                        ep_num=_h2_ep_num,
                        link_platform=req_link_platform,
                        toc_items=req_toc_items,
                        toc_title=req_toc_title,
                        toc_times=None,
                        timed_words=_timed_words2 or None,
                        other_texts=_siblings2 or None)
                    if _changed:
                        _plan0 = load_plan(project_id) or []
                        _tc0 = next((c for c in _plan0 if str(c.get("num")) == str(clip_num)), None)
                        if _tc0 is not None:
                            _tc0['infographic_scenes'] = storyboard.get('stages') or storyboard.get('scenes') or []
                            rev1 = save_plan(project_id, _plan0)
                        with open(_sb_file, "w", encoding="utf-8") as _fh0:
                            json.dump(storyboard, _fh0, indent=2)
                    fresh_design = storyboard.get("design")
                    fresh_reports = (fresh_design or {}).get("reports") or []
                else:
                    storyboard = generate_or_load_storyboard_data(
                        project_id, clip_num,
                        force_regen=force_regen,
                        custom_directive=custom_directive,
                    )
                if (fresh_design is not None or is_rerender) and wants_async:
                    scenes_a = (storyboard.get("scenes") or storyboard.get("stages") or [])
                    if not scenes_a:
                        raise Exception("Zero scenes produced (storyboard returned 0 scenes)")
                    plan_path_a = os.path.join("projects", project_id, "plan.json")
                    if not os.path.exists(plan_path_a):
                        raise Exception(f"Project plan missing at {plan_path_a} (root plan.json is never used here)")
                    with open(plan_path_a, "r", encoding="utf-8") as pf_a:
                        plan_data_a = json.load(pf_a)
                    t_clip_a = next((c for c in plan_data_a if str(c.get("num")) == str(clip_num)), None)
                    if not t_clip_a:
                        raise Exception(f"Clip {clip_num} not found in {plan_path_a}")
                    job_id = _h2_manim_job_new(project_id, clip_num)
                    _h2_prog(project_id, clip_num, 15, "designed")
                    host = self.headers.get("Host", "127.0.0.1:8000")
                    sync_url = f"http://{host}/generate-manim-infographic?id={project_id}&num={clip_num}"
                    sync_body_dict = {"ep": _h2_ep_num, "clip_num": clip_num, "force_regen": False}
                    sync_body = json.dumps(sync_body_dict).encode("utf-8")
                    th = threading.Thread(target=_h2_manim_async_run, args=(job_id, sync_url, sync_body), daemon=True)
                    th.start()
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "success": True, "accepted": True, "job_id": job_id,
                        "clip_num": int(clip_num), "project_id": project_id,
                        "design": fresh_design if fresh_design is not None else storyboard.get("design"),
                        "reports": fresh_reports,
                    }).encode('utf-8'))
                    return
                scenes = (req_body.get('scenes') or storyboard.get('scenes') or storyboard.get('stages') or [])
                if not scenes:
                    raise Exception('Zero scenes produced (storyboard returned 0 scenes)')

                plan_path = os.path.join("projects", project_id, "plan.json")
                if not os.path.exists(plan_path):
                    raise Exception(f"Project plan missing at {plan_path} (root plan.json is never used here)")
                with open(plan_path, "r", encoding="utf-8") as pf:
                    plan_data = json.load(pf)
                t_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)
                if not t_clip:
                    raise Exception(f"Clip {clip_num} not found in {plan_path}")

                ep_num = project_id.replace('episode_', '')
                mp3_matches = _glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}-*.mp3")) + _glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}.mp3"))
                if not mp3_matches:
                    info_path = os.path.join("projects", project_id, "project_info.json")
                    p_info = {}
                    if os.path.exists(info_path):
                        with open(info_path, "r", encoding="utf-8") as f_info:
                            p_info = json.load(f_info)
                    audio_file = get_project_canonical_audio_path(os.path.join("projects", project_id), project_id, p_info)
                    if not audio_file or not os.path.exists(audio_file):
                        raise Exception(f"Could not locate or slice clip MP3 for Clip {clip_num}")
                    subprocess.run([_ddma_python(), "ddma.py", "cut", "--audio", audio_file, "--plan-file", plan_path, "--out-dir", "clips", "--num", str(clip_num)], capture_output=True, text=True, cwd=".")
                    mp3_matches = _glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}-*.mp3")) + _glob.glob(os.path.join("clips", f"{ep_num}-{clip_num}.mp3"))
                    if not mp3_matches:
                        raise Exception(f"Could not locate or slice clip MP3 for Clip {clip_num}")
                mp3_matches.sort(key=os.path.getmtime, reverse=True)
                clip_mp3 = mp3_matches[0]
                _h2_prog(project_id, clip_num, 18, "audio")

                body_dur = 0.0
                try:
                    p_dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", clip_mp3], capture_output=True, text=True)
                    if p_dur.returncode == 0 and p_dur.stdout.strip():
                        body_dur = float(p_dur.stdout.strip())
                except Exception:
                    pass
                if body_dur <= 0:
                    body_dur = float(t_clip.get("audio_duration") or t_clip.get("duration") or 120.0)
                if (fresh_design is not None or storyboard.get("design") is not None) and body_dur > 0:
                    if fresh_design is None:
                        fresh_design = storyboard.get("design")
                        fresh_reports = (fresh_design or {}).get("reports") or []
                    _old_total = float(storyboard.get("total_duration") or body_dur)
                    if abs(_old_total - body_dur) > 0.01:
                        _f = body_dur / _old_total if _old_total > 0 else 1.0
                        for _st in scenes:
                            _st["start"] = round(float(_st.get("start", 0.0)) * _f, 2)
                            _st["end"] = round(float(_st.get("end", 0.0)) * _f, 2)
                        scenes[-1]["end"] = round(body_dur, 2)
                        storyboard["total_duration"] = round(body_dur, 2)
                        storyboard["scenes"] = scenes
                        storyboard["stages"] = scenes
                        with open(get_storyboard_filepath(project_id, clip_num), "w", encoding="utf-8") as _fh1:
                            json.dump(storyboard, _fh1, indent=2)
                        t_clip["infographic_scenes"] = scenes
                    else:
                        storyboard["total_duration"] = round(body_dur, 2)
                        with open(get_storyboard_filepath(project_id, clip_num), "w", encoding="utf-8") as _fh1:
                            json.dump(storyboard, _fh1, indent=2)
                _h2_prog(project_id, clip_num, 20, "timing")

                infographic_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}-infographic.mp4")
                import tempfile as _tf
                import manim_fresh_design as _fresh_tex
                tex_tmp = _tf.mkdtemp(prefix="texrows_%s_%s_" % (ep_num, clip_num))
                try:
                    _tex_design = storyboard.get("design") or {}
                    _tex_design["stage_text"] = False
                    storyboard["design"] = _tex_design
                    _board_arch = str(_tex_design.get("kind") or "anchor").upper()
                    if _board_arch not in ("ANCHOR", "FORMULA", "DIAGRAM", "LINKS", "TOC"):
                        _board_arch = "ANCHOR"
                    _board_title = str(storyboard.get("clip_title") or t_clip.get("title") or "Deep Dive")
                    for _st in scenes:
                        _st["_render_archetype"] = _board_arch
                        _st["_render_title"] = _board_title
                        _st["_render_ep"] = str(ep_num)
                        if str(_st.get("kind")).lower() != "formula":
                            continue
                        _tex = _tex_design.get("equation_tex")
                        if not _tex:
                            _eq_ref_fallback = _tex_design.get("equation_ref")
                            _eq_norm_fallback = _tex_design.get("equation_norm")
                            _cat_fallback = []
                            try:
                                _cat_fallback = _fresh_tex.fetch_episode_equations(ep_num)
                            except Exception:
                                _cat_fallback = []
                            if _eq_ref_fallback is None and _eq_norm_fallback:
                                for _ci, _ce in enumerate(_cat_fallback):
                                    if _ce.get("norm") == _eq_norm_fallback:
                                        _eq_ref_fallback = _ci
                                        break
                            _cat_entry_fb = (
                                _cat_fallback[int(_eq_ref_fallback)]
                                if (_eq_ref_fallback is not None and 0 <= int(_eq_ref_fallback) < len(_cat_fallback))
                                else {"norm": _eq_norm_fallback or ""}
                            )
                            _tex = _fresh_tex.resolve_catalog_tex(_cat_entry_fb, idx=_eq_ref_fallback, ep_num=ep_num)
                            if _tex:
                                _tex_design["equation_tex"] = _tex
                        if not _tex:
                            raise RuntimeError("REFUSAL: clip %s formula stage has no equation_tex; will not render as math" % (clip_num,))
                        _st["_render_svg_rows"] = _fresh_tex.render_tex_rows_svg(_tex, tex_tmp, "clip%s" % (clip_num,))
                    _h2_prog(project_id, clip_num, 22, "tex")
                    _n_sc = len(scenes)
                    def _on_scene(_i, _n, _pid=project_id, _cn=clip_num, _t=_n_sc):
                        _h2_prog(_pid, _cn, 25 + int(50 * _i / max(1, _t)), "render scene %d/%d" % (_i, _t))
                    _h2_prog(project_id, clip_num, 25, "render scene 1/%d" % _n_sc)
                    _t_render = time.time()
                    _manim_engine.render_manim_infographic_mp4(scenes, clip_mp3, infographic_mp4, duration=body_dur, on_scene=_on_scene)
                finally:
                    for _st in scenes:
                        _st.pop("_render_archetype", None)
                        _st.pop("_render_title", None)
                        _st.pop("_render_ep", None)
                        _st.pop("_render_svg_rows", None)
                    shutil.rmtree(tex_tmp, ignore_errors=True)
                print("[manim-job] %s clip %s: render phase %.1fs" % (project_id, clip_num, time.time() - _t_render), flush=True)

                if not os.path.exists(infographic_mp4) or os.path.getsize(infographic_mp4) <= 0:
                    raise Exception(f"Manim render produced no video at {infographic_mp4}")
                _h2_prog(project_id, clip_num, 80, "stitched")

                t_clip["audio_duration"] = round(body_dur, 2)
                t_clip["infographic_ready"] = True
                _h2_prog(project_id, clip_num, 88, "save")
                save_plan(project_id, plan_data, expected_rev=rev1)

                cmd_comp = [_ddma_python(), "ddma.py", "compile-clip", "--num", str(clip_num), "--plan-file", plan_path, "--source", "manim"]
                _h2_prog(project_id, clip_num, 90, "compile")
                _t_comp = time.time()
                try:
                    proc = subprocess.run(cmd_comp, capture_output=True, text=True, cwd=".", timeout=1200)
                except subprocess.TimeoutExpired:
                    raise Exception("compile-clip stalled (>1200s): fail-fast")
                print("[manim-job] %s clip %s: compile phase %.1fs" % (project_id, clip_num, time.time() - _t_comp), flush=True)
                if proc.returncode != 0:
                    raise Exception(f"compile-clip --source manim failed: {proc.stderr}")

                final_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}-manim.mp4")
                if not os.path.exists(final_mp4) or os.path.getsize(final_mp4) <= 0:
                    raise Exception(f"Compiled manim master missing at {final_mp4}")
                _h2_prog(project_id, clip_num, 100, "done")

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "video_url": f"/clips/{ep_num}-{clip_num}-manim.mp4",
                    "artifact": final_mp4,
                    "clip_num": int(clip_num),
                    "project_id": project_id,
                    "scenes_count": len(scenes),
                    "fresh": fresh_design is not None,
                    "design": fresh_design,
                    "reports": fresh_reports,
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        self.send_error(404, "Not Found")

    def _resolve_project_audio_path(self, project_id):
        if not project_id:
            return None
        project_dir = os.path.join("projects", project_id)
        info_path = os.path.join(project_dir, "project_info.json")
        info = {}
        if os.path.exists(info_path):
            with open(info_path, "r", encoding="utf-8") as f:
                info = json.load(f)
        audio_file_name = info.get("audio_filename") or info.get("audio_file")
        audio_path = os.path.join(project_dir, audio_file_name) if (audio_file_name and os.path.isdir(project_dir)) else None
        if not audio_path or not os.path.exists(audio_path):
            ep_num = project_id.replace("episode_", "")
            for ext in [".m4a", ".mp3", ".wav"]:
                cand = os.path.join(project_dir, f"{ep_num}{ext}")
                if os.path.exists(cand):
                    audio_path = cand
                    break
            if not audio_path or not os.path.exists(audio_path):
                audio_path = _resolve_hub_audio_readonly(ep_num)
        if audio_path and os.path.exists(audio_path):
            return os.path.abspath(audio_path)
        return None

    def do_HEAD(self):
        parsed_url = urlparse(self.path)
        params = parse_qs(parsed_url.query)
        if parsed_url.path == '/get-project-audio':
            project_id = params.get('id', [None])[0]
            try:
                abs_audio = self._resolve_project_audio_path(project_id)
                if not abs_audio:
                    self.send_error(404, f"Audio file for project {project_id} not found.")
                    return
                file_size = os.path.getsize(abs_audio)
                ext_low = os.path.splitext(abs_audio)[1].lower()
                ctype = {".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".wav": "audio/wav"}.get(ext_low, "application/octet-stream")
                self.send_response(200)
                self.send_header("Content-type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(file_size))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
            except Exception as e:
                self.send_error(500, str(e))
            return
        return super().do_HEAD()

    def do_GET(self):
        parsed_url = urlparse(self.path)
        params = parse_qs(parsed_url.query)
        
        if parsed_url.path in ('/', ''):
            self.path = '/curator.html'
            return super().do_GET()

        if parsed_url.path == '/list-projects':
            projects_list = discover_projects(projects_dir="projects")

            self.send_response(200)
            self.send_header('Content-type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps(projects_list).encode('utf-8'))
            return

        elif parsed_url.path == '/api/header_status':
            # Issue 291 Slice A: shared header strip, one derivation.
            ep = (params.get('ep', [None])[0] or '').replace('.md', '').lstrip('_')
            try:
                import sys as _sys
                _dd = str(DDMA_DIR)
                if _dd not in _sys.path:
                    _sys.path.insert(0, _dd)
                import header_status as _hs
                try:
                    _hub = resolve_dd_hub_root()
                except Exception:
                    _hub = None
                st = _hs.episode_header_status(
                    DDMA_DIR.parent, ep,
                    hub_root=str(_hub) if _hub else None)
                body, code = json.dumps(st), 200
            except Exception as e:
                body, code = json.dumps({"ok": False, "episode": ep,
                                         "error": str(e)}), 500
            self.send_response(code)
            self.send_header('Content-type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(body.encode('utf-8'))
            return

        elif parsed_url.path == '/draft-status':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None:
                    raise ValueError("Missing project id or clip number.")
                snap = _draft_job_snapshot(project_id, clip_num)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(snap).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/draft-waveform':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            # Issue 227: Viewing / opening a ready Draft dialog MUST be read-only & fast
            # (never synchronously run Whisper on the HTTP request thread by default!).
            run_prec = params.get('precision', ['false'])[0].lower() in ('true', '1')
            try:
                if not project_id or clip_num is None:
                    raise ValueError("Missing project id or clip number.")
                _ep, plan_path, _pinfo, audio_file = _resolve_canonical_plan_and_audio(project_id)
                if not audio_file or not os.path.exists(audio_file):
                    raise FileNotFoundError(f"Episode audio source missing on hub and locally for {project_id}.")
                with open(plan_path, "r", encoding="utf-8") as pf:
                    pdata = json.load(pf)
                clip = next((c for c in pdata if str(c.get("num")) == str(clip_num)), None)
                if not clip:
                    raise ValueError(f"Clip {clip_num} not found in canonical plan.")
                import draft_waveform as _dw
                # Issue 279: episode transcript words for the transcript-guard
                # clamp (tail bleed) and the tail-context preview extension.
                # A missing/unreadable transcript keeps pre-279 behavior —
                # never a substituted source, never a failure.
                _ep_num_279 = str(project_id).replace("episode_", "")
                try:
                    _hub_root_279 = resolve_dd_hub_root()
                except Exception:
                    _hub_root_279 = None
                try:
                    _transcript_words_279, _transcript_src_279 = _dw.load_episode_transcript_words(
                        _ep_num_279, ddma_dir=str(DDMA_DIR), dd_hub_root=_hub_root_279)
                except Exception:
                    _transcript_words_279, _transcript_src_279 = [], "loader error"
                payload = _dw.build_mux_timeline_and_waveforms(
                    audio_file, clip, pad_s=2.5, num_bins=480, run_precision=run_prec,
                    following_words=_transcript_words_279 or None,
                )
                payload["transcript_source"] = _transcript_src_279
                # Issue 265: precision guard summary (per-segment cut vs
                # stored + warnings) rides the payload — persistent
                # (re-fetchable on dialog open) and copyable, never log-only.
                if "precision_guard" not in payload:
                    payload["precision_guard"] = []
                payload["job"] = _draft_job_snapshot(project_id, clip_num)
                # Issue 225: Flat sorted word list in Clip coordinates [0..rendered_duration]
                # for live Selection panel word readout (full & partial word marking).
                _cap_words = []
                for _ch in (clip.get("caption_chunks") or []):
                    for _w in (_ch.get("words") or []):
                        if _w.get("word") is not None and _w.get("start") is not None:
                            _cap_words.append({
                                "word": str(_w["word"]).strip(),
                                "start": round(float(_w["start"]), 3),
                                "end": round(float(_w.get("end", _w["start"])), 3),
                            })
                if not _cap_words and clip.get("_caption_words"):
                    _ioff = float(clip.get("intro_offset", 1.7) or 1.7)
                    for _w in clip["_caption_words"]:
                        if _w.get("word") is not None and _w.get("start") is not None:
                            _cap_words.append({
                                "word": str(_w["word"]).strip(),
                                "start": round(float(_w["start"]) + _ioff, 3),
                                "end": round(float(_w.get("end", _w["start"])) + _ioff, 3),
                            })
                # Issue 279: tail-context preview words — episode transcript
                # words after the last captioned word ("realities." -> "clip",
                # "4", ...), mapped to clip coordinates with the full trace.
                # Without them a tail selection over voiced audio reports
                # "no words - sound only". Never raises; unavailable pieces
                # keep the pre-279 caption_words exactly.
                _tail_words_279, _tail_trace_279 = [], {"available": False, "reason": "not attempted"}
                try:
                    _audio_segs_279 = [s for s in (payload.get("segments") or [])
                                       if isinstance(s, dict) and s.get("type") == "audio"]
                    if _audio_segs_279 and _cap_words and _transcript_words_279:
                        _last_seg_279 = _audio_segs_279[-1]
                        _guard_w_279 = ""
                        try:
                            _guard_w_279 = str((_last_seg_279.get("precision") or {}).get("guard_after") or "")
                        except Exception:
                            _guard_w_279 = ""
                        _tail_words_279, _tail_trace_279 = _dw.build_tail_context_words(
                            _cap_words, _transcript_words_279,
                            _last_seg_279.get("stored_start"), _last_seg_279.get("stored_end"),
                            guard_word=_guard_w_279)
                except Exception as _e279:
                    _tail_words_279, _tail_trace_279 = [], {
                        "available": False, "reason": "tail build failed: %s" % str(_e279)[:120]}
                _tail_trace_279["transcript_source"] = _transcript_src_279
                payload["caption_words"] = _cap_words + _tail_words_279
                payload["tail_context"] = _tail_trace_279
                # Issue 280 Req 1: root-cause trace — segment end vs
                # precision end vs sting/outro assembly, why audio past the
                # last selected word is in the tail. Read-only diagnosis.
                try:
                    _spill_279 = _dw.build_spill_trace(
                        payload.get("segments"), payload.get("transitions"),
                        _tail_words_279, _tail_trace_279)
                except Exception as _e_sp:
                    _spill_279 = {"available": False,
                                  "reason": "spill trace failed: %s" % str(_e_sp)[:120]}
                payload["spill_trace"] = _spill_279
                _persisted_exc = list(clip.get("excisions") or [])
                payload["persisted_excisions"] = _persisted_exc
                payload["persisted_removed_s"] = round(
                    sum(float(e.get("duration_s") or 0.0) for e in _persisted_exc if isinstance(e, dict)),
                    3,
                )
                payload["rendered_duration"] = clip.get("rendered_duration")
                payload["audio_duration"] = clip.get("audio_duration")
                payload["compiled_sig"] = clip.get("_compiled_sig")
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode('utf-8'))
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/draft-segment-audio':
            project_id = params.get('id', [None])[0]
            try:
                start_s = max(0.0, float(params.get('start', ['0'])[0]))
                end_s = max(start_s + 0.05, float(params.get('end', [str(start_s + 1.0)])[0]))
                dur_s = min(180.0, end_s - start_s)
                _ep, _plan_p, _pinfo, audio_file = _resolve_canonical_plan_and_audio(project_id)
                if not audio_file or not os.path.exists(audio_file):
                    self.send_error(404, f"Audio missing for {project_id}")
                    return
                res = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error",
                     "-ss", f"{start_s:.4f}", "-t", f"{dur_s:.4f}", "-i", audio_file,
                     "-c:a", "libmp3lame", "-q:a", "4", "-f", "mp3", "pipe:1"],
                    capture_output=True, check=True
                )
                self.send_response(200)
                self.send_header("Content-type", "audio/mpeg")
                self.send_header("Content-Length", str(len(res.stdout)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(res.stdout)
            except Exception as e:
                self.send_error(500, str(e))
            return

        elif parsed_url.path == '/generate-manim-status':
            job_id = params.get('job', [None])[0]
            try:
                job = _h2_manim_job_get(job_id)
                if not job:
                    raise Exception(f"unknown manim job {job_id}")
                live = _H2_RENDER_PROGRESS.get((str(job["project_id"]), str(job["clip_num"])))
                if live and job.get("state") == "running" and live[0] > int(job.get("progress") or 0):
                    job = dict(job, progress=live[0], stage=live[1])
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, **job}).encode('utf-8'))
            except Exception as e:
                self.send_response(404)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
            return

        elif parsed_url.path == '/suggest-toc-keywords':
            # Issue 204: keyword-map TOC suggestion from the clip transcript.
            # No Mosaic run, no OCR, no Tesseract. NO render, no design, no runs.
            # Serves any episode_* project. Query: ?id=episode_252&num=1.
            try:
                import re  # do_GET lazily rebinds re below; bind it here too.
                query = parse_qs(parsed_url.query)
                project_id = query.get('id', [None])[0]
                clip_num = query.get('num', [None])[0]
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing id or num parameter")
                if not re.match(r"^episode_\d+$", str(project_id)):
                    raise Exception("Refusing: unknown project id (got %s)" % project_id)
                sug, err = suggest_toc_keywords(project_id, clip_num)
                if err:
                    raise Exception(err)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, "project_id": project_id,
                    "clip_num": int(clip_num),
                    "title": sug.get("title"),
                    "items": sug.get("items"), "times": sug.get("times"),
                    "source": sug.get("source"),
                }).encode('utf-8'))
                return
            except Exception as e:
                try:
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "success": False, "error": str(e)[:500],
                    }).encode('utf-8'))
                except Exception:
                    pass
                return


        elif parsed_url.path == '/resolved-segment-end':
            # Issue 208: shared precision bounds for the transcript preview
            # (GET form; the page fetches with GET). Same Whisper authority
            # as cut/Draft; never triggers work.
            # Query: ?id=episode_252&clip=2&start=392.6&end=470.46
            try:
                out = resolve_segment_end_for_preview(
                    params.get('id', [None])[0],
                    params.get('clip', [None])[0],
                    params.get('start', [None])[0],
                    params.get('end', [None])[0])
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True, **out,
                }).encode('utf-8'))
            except Exception as e:
                try:
                    self.send_response(200)
                    self.send_header('Content-type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "success": False, "error": str(e)[:300],
                    }).encode('utf-8'))
                except Exception:
                    pass
            return

        elif parsed_url.path == '/get-clip-captions':
            # Issue 196: authoritative saved chunks for the captions dialog.
            # The modal must render THESE, never blind browser state (a
            # stale/truncated view must never be saved over full captions).
            try:
                query = parse_qs(parsed_url.query)
                project_id = query.get('id', [None])[0]
                clip_num = query.get('num', [query.get('clip', [None])[0]])[0]
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing id or num parameter")
                data = get_clip_captions(project_id, clip_num)
                data["success"] = True
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(data).encode('utf-8'))
                return
            except LookupError as e:
                self.send_response(404)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/get-clip-captions-preview':
            # Issue 198: generated UNSAVED preview for zero-authority
            # clips. Never writes the plan, never transcribes.
            try:
                query = parse_qs(parsed_url.query)
                project_id = query.get('id', [None])[0]
                clip_num = query.get('num', [query.get('clip', [None])[0]])[0]
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing id or num parameter")
                data = preview_clip_captions(project_id, clip_num)
                data["success"] = True
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(data).encode('utf-8'))
                return
            except LookupError as e:
                self.send_response(404)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/get-project-audio':
            project_id = params.get('id', [None])[0]
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                project_dir = os.path.join("projects", project_id)
                info_path = os.path.join(project_dir, "project_info.json")
                info = {}
                if os.path.exists(info_path):
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                audio_file_name = info.get("audio_filename") or info.get("audio_file")
                audio_path = os.path.join(project_dir, audio_file_name) if (audio_file_name and os.path.isdir(project_dir)) else None
                if not audio_path or not os.path.exists(audio_path):
                    ep_num = project_id.replace("episode_", "")
                    for ext in [".m4a", ".mp3", ".wav"]:
                        cand = os.path.join(project_dir, f"{ep_num}{ext}")
                        if os.path.exists(cand):
                            audio_path = cand
                            break
                    # Issue 213: read-only fallback to dd_hub audio (never copies/writes on view)
                    if not audio_path or not os.path.exists(audio_path):
                        audio_path = _resolve_hub_audio_readonly(ep_num)
                if not audio_path or not os.path.exists(audio_path):
                    self.send_error(404, f"Audio file for project {project_id} not found.")
                    return

                # If audio lives inside CWD, use static handler; if it lives on dd_hub
                # (outside CWD), stream directly with HTTP 206 Range support (read-only).
                abs_audio = os.path.abspath(audio_path)
                abs_cwd = os.path.abspath(".")
                if abs_audio.startswith(abs_cwd + os.sep):
                    rel_audio = os.path.relpath(abs_audio, abs_cwd).replace("\\", "/")
                    self.path = "/" + rel_audio
                    return super().do_GET()

                file_size = os.path.getsize(abs_audio)
                ext_low = os.path.splitext(abs_audio)[1].lower()
                ctype = {".m4a": "audio/mp4", ".mp3": "audio/mpeg", ".wav": "audio/wav"}.get(ext_low, "application/octet-stream")
                range_hdr = self.headers.get("Range")
                start, end = 0, file_size - 1
                status = 200
                if range_hdr and range_hdr.startswith("bytes="):
                    try:
                        rspec = range_hdr[len("bytes="):].split(",")[0].strip()
                        r_s, r_e = rspec.split("-", 1)
                        if r_s:
                            start = int(r_s)
                        if r_e:
                            end = min(int(r_e), file_size - 1)
                        if start <= end < file_size:
                            status = 206
                    except Exception:
                        start, end, status = 0, file_size - 1, 200
                length = max(0, end - start + 1)
                self.send_response(status)
                self.send_header("Content-type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.send_header("Content-Length", str(length))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                with open(abs_audio, "rb") as af:
                    af.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = af.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                return
            except Exception as e:
                self.send_error(500, f"Error getting project audio: {e}")
                return

        elif parsed_url.path == '/list-workspace-audio':
            # Named hub target: deepdive-workspace. Lists input audio under
            # the hub (dd_hub/inputs/**) -- never the app root, never Downloads.
            try:
                hub_root = resolve_dd_hub_root()
                inputs_dir = os.path.join(str(hub_root), "inputs")
                files = []
                if os.path.isdir(inputs_dir):
                    for dirpath, _d, fns in os.walk(inputs_dir):
                        for fn in sorted(fns):
                            if fn.lower().endswith((".mp3", ".wav", ".m4a", ".aac", ".flac")):
                                files.append(os.path.join(dirpath, fn))
                files.sort()
                payload = {"target": "mdingest-workspace",
                           "root": str(hub_root), "files": files}
            except Exception as e:
                self.send_error(500, f"mdingest-workspace unreachable: {e}")
                return
            self.send_response(200)
            self.send_header('Content-type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode('utf-8'))
            return
            
        elif parsed_url.path == '/get-mosaic-prompt':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                if not os.path.exists(plan_path):
                    raise Exception(f"plan.json for project {project_id} not found.")
                
                try:
                    plan = safe_load_json(plan_path)
                except Exception as e:
                    raise Exception(f"plan.json for project {project_id} unreadable: {e}")
                
                target_clip = None
                for clip in plan:
                    if int(clip.get("num", -1)) == int(clip_num):
                        target_clip = clip
                        break
                
                if not target_clip:
                    raise Exception(f"Clip number {clip_num} not found in plan.")
                
                raw_segment_texts = []
                for seg in target_clip.get("segments", []):
                    if seg.get("type") == "audio" and seg.get("text"):
                        raw_segment_texts.append(seg.get("text").strip())
                raw_transcript = " ".join(raw_segment_texts)

                if target_clip.get("text") and target_clip.get("text").strip():
                    saved_text = target_clip.get("text").strip()
                    raw_words = len(raw_transcript.split())
                    saved_words = len(saved_text.split())
                    if raw_words > 0 and abs(saved_words - raw_words) / max(raw_words, saved_words) > 0.15:
                        transcript = raw_transcript
                    else:
                        transcript = saved_text
                else:
                    transcript = raw_transcript
                
                title = target_clip.get("title", f"Clip {clip_num}")
                prompt_content = build_mosaic_prompt_with_context(
                    title=title,
                    transcript=transcript
                )
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "prompt": prompt_content}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/get-bridge-review-prompt':
            project_id = params.get('id', [None])[0]
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                project_dir = os.path.join("projects", project_id)
                plan_path = os.path.join(project_dir, "plan.json")
                if not os.path.exists(plan_path):
                    raise Exception("plan.json not found.")
                
                sys.path.insert(0, ".")
                from scratch.review_episode_bridges import build_bridge_review_prompt
                prompt_content = build_bridge_review_prompt(plan_path)
                if not prompt_content:
                    raise Exception("Could not build episode bridge review prompt.")
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "prompt": prompt_content}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return
            
        elif parsed_url.path == '/get-gemini-prompt':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                
                prompt_content = build_gemini_prompt(project_id, int(clip_num))
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "prompt": prompt_content}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/get-episode-gemini-prompt':
            project_id = params.get('id', [None])[0]
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                prompt_template = get_gemini_episode_default_prompt()
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "prompt": prompt_template}).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode('utf-8'))
                return
            
        elif parsed_url.path == '/get-project':
            project_id = params.get('id', [None])[0]
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                
                project_dir = os.path.join("projects", project_id)
                info_path = os.path.join(project_dir, "project_info.json")
                plan_path = os.path.join(project_dir, "plan.json")
                trans_path = os.path.join(project_dir, "transcription.json")

                import re
                ep_match = re.search(r"\d+", project_id)
                ep_str = ep_match.group(0) if ep_match else None
                hub_root = resolve_dd_hub_root()
                hub_ep_dir = os.path.join(hub_root, "episodes", ep_str) if (hub_root and ep_str) else None
                hub_plan = os.path.join(hub_ep_dir, "plan.json") if hub_ep_dir else None
                hub_trans = os.path.join(hub_ep_dir, "transcription.json") if hub_ep_dir else None

                has_local_dir = os.path.isdir(project_dir)
                has_hub_dir = bool(hub_ep_dir and os.path.isdir(hub_ep_dir))
                if not has_local_dir and not has_hub_dir:
                    raise Exception(f"Project '{project_id}' not found in local projects or dd_hub.")

                if has_local_dir and os.path.isfile(info_path):
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                elif ep_str and has_hub_dir:
                    info = _hub_project_info_readonly(ep_str, hub_root=hub_root)
                else:
                    raise Exception(f"project_info.json not found for '{project_id}'.")

                # Issue 213: Hub-first read-only plan load (never writes/heals on view).
                plan_src = None
                if hub_plan and os.path.isfile(hub_plan):
                    plan_src = hub_plan
                elif os.path.isfile(plan_path):
                    plan_src = plan_path
                elif ep_str:
                    for cand in (
                        os.path.join("..", "src", "ddma", "docs", "episodes", ep_str, "plan.json"),
                        os.path.join("docs", "episodes", ep_str, "plan.json"),
                    ):
                        if os.path.isfile(cand):
                            plan_src = cand
                            break

                if not plan_src:
                    raise Exception(f"plan.json missing for '{project_id}' (checked hub and local projects).")

                try:
                    with open(plan_src, "r", encoding="utf-8-sig") as f:
                        plan_data = json.load(f)
                    if not isinstance(plan_data, list):
                        raise ValueError("plan.json must be a JSON list")
                except Exception as pe:
                    raise Exception(f"Malformed plan.json for '{project_id}' ({plan_src}): {pe}")

                trans_data = None
                trans_src = hub_trans if (hub_trans and os.path.isfile(hub_trans)) else (trans_path if os.path.isfile(trans_path) else None)
                if trans_src:
                    try:
                        with open(trans_src, "r", encoding="utf-8") as f:
                            trans_data = json.load(f)
                    except Exception as te:
                        print(f"[{project_id}] Warning reading transcription.json ({trans_src}): {te}")

                has_snapshot = has_local_dir and os.path.exists(os.path.join(project_dir, "plan_snapshot.json"))
                
                # Scan for compiled videos matching this project (e.g. episode 244 -> "244-*.mp4")
                compiled_videos_dict = {}
                ep_num_match = re.search(r'\d+', project_id)

                # Hub-first Phase 0 / Issue 213: viewing is read-only; never heal/write on hub-only view.
                if has_local_dir:
                    heal_mosaic_project_state(project_id, plan_data)
                if ep_num_match:
                    ep_num = ep_num_match.group(0)
                    clips_dir = "clips"
                    if os.path.exists(clips_dir):
                        # Sort files so that named files (e.g., 244-1-Title.mp4) are processed first,
                        # and direct standard files (e.g., 244-1.mp4) are processed last, overwriting/prioritizing them.
                        for file in sorted(os.listdir(clips_dir)):
                            if file.startswith(f"{ep_num}-") and file.endswith(".mp4") and not file.endswith("-original.mp4") and not file.endswith("-infographic.mp4") and "-mosaic-" not in file:
                                try:
                                    parts = file.split("-")
                                    if len(parts) >= 2:
                                        clip_num_str = parts[1]
                                        if "." in clip_num_str:
                                            clip_num_str = clip_num_str.split(".")[0]
                                        clip_num = int(clip_num_str)
                                        
                                        # Prioritize the direct standard filename (e.g. 244-2.mp4) over named templates (e.g. 244-2-Title.mp4)
                                        is_direct = (len(parts) == 2 or (len(parts) == 3 and parts[2] == ""))
                                        if is_direct or clip_num not in compiled_videos_dict:
                                            compiled_videos_dict[clip_num] = {
                                                "num": clip_num,
                                                "filename": file,
                                                "url": f"/clips/{file}"
                                            }
                                except Exception:
                                    pass
                compiled_videos = list(compiled_videos_dict.values())
                
                # Scan for status indicators for all clip numbers
                clip_statuses = {}
                if ep_num_match and os.path.exists(clips_dir):
                    ep_num = ep_num_match.group(0)
                    for file in os.listdir(clips_dir):
                        if file.startswith(f"{ep_num}-"):
                            try:
                                parts = file.split("-")
                                if len(parts) >= 2:
                                    clip_num_str = parts[1]
                                    if "." in clip_num_str:
                                        clip_num_str = clip_num_str.split(".")[0]
                                    clip_num = int(clip_num_str)
                                    
                                    if clip_num not in clip_statuses:
                                        clip_statuses[clip_num] = {"has_audio": False, "video_state": "none", "has_mosaic_file": False, "has_infographic_file": False}
                                    
                                    if file.endswith(".mp3"):
                                        clip_statuses[clip_num]["has_audio"] = True
                                    elif file.endswith("-infographic.mp4") or file.endswith("-manim.mp4"):
                                        clip_statuses[clip_num]["video_state"] = "compiled"
                                        clip_statuses[clip_num]["has_infographic_file"] = True
                                    elif file.endswith("-original.mp4") or "-mosaic-" in file:
                                        clip_statuses[clip_num]["video_state"] = "compiled"
                                        clip_statuses[clip_num]["has_mosaic_file"] = True
                                    elif file.endswith("-draft.mp4"):
                                        if clip_statuses[clip_num].get("video_state") != "compiled":
                                            clip_statuses[clip_num]["video_state"] = "draft"
                                    elif file.endswith(".mp4") and not file.endswith("-mux-body.mp4") and not file.endswith("-mosaic.mp4"):
                                        if clip_statuses[clip_num].get("video_state") != "compiled":
                                            clip_statuses[clip_num]["video_state"] = "draft"
                            except Exception:
                                pass
                                
                    if isinstance(plan_data, list):
                        for c in plan_data:
                            c_num = c.get("num")
                            if c_num is not None and c.get("mosaic_run_id"):
                                m_run_id = c.get("mosaic_run_id")
                                v_file = read_working_asset(ep_num, f"{ep_num}-{c_num}-mosaic-{m_run_id}.mp4", quiet=True)
                                orig_file = read_working_asset(ep_num, f"{ep_num}-{c_num}-original.mp4", quiet=True)
                                if (v_file and os.path.exists(v_file)) or (orig_file and os.path.exists(orig_file)):
                                    if c_num not in clip_statuses:
                                        clip_statuses[c_num] = {"has_audio": False, "video_state": "compiled", "has_mosaic_file": True}
                                    else:
                                        clip_statuses[c_num]["video_state"] = "compiled"
                                        clip_statuses[c_num]["has_mosaic_file"] = True

                        # Issues 171: Beats Studio Manim availability by provenance
                        # (stored Beats design + rendered file), not by any
                        # infographic file alone. Library-only renders do not count.
                        for _bc in plan_data:
                            try:
                                _bn = _bc.get("num")
                                if _bn is None:
                                    continue
                                _bn = int(_bn)
                                _bfile = _clip_has_beats_manim(project_id, ep_num, _bn)
                                if _bn not in clip_statuses:
                                    clip_statuses[_bn] = {"has_audio": False, "video_state": "none", "has_mosaic_file": False}
                                clip_statuses[_bn]["has_beats_manim"] = bool(_bfile)
                                clip_statuses[_bn]["beats_manim_file"] = _bfile
                            except Exception:
                                continue

                    # Purge stale/auto_compile jobs from mosaic_runs (4 hours / 14400s max)
                    now = time.time()
                    stale_keys = [
                        k for k, v in list(mosaic_runs.items()) 
                        if v.get("run_id") == "auto_compile" or not v.get("start_time") or (now - v.get("start_time", 0) > 14400)
                    ]
                    for k in stale_keys:
                        del mosaic_runs[k]

                    # Scan active background jobs in mosaic_runs & disk jobs to override status to 'processing' or 'failed'
                    # Issue 174: plan lookup for ground-truth-first status
                    # (published / hub-or-local render wins over stale records).
                    _plan_by_num = {}
                    try:
                        for _pc in (plan_data if isinstance(plan_data, list) else []):
                            if isinstance(_pc, dict) and _pc.get("num") is not None:
                                _plan_by_num[int(_pc.get("num"))] = _pc
                    except Exception:
                        _plan_by_num = {}
                    disk_jobs = load_mosaic_jobs(project_id)
                    for job_key, job in list(mosaic_runs.items()):
                        if job_key[0] == project_id:
                            disk_jobs[int(job_key[1])] = job

                    for c_num_raw, job in disk_jobs.items():
                        c_num_int = int(c_num_raw)
                        if c_num_int not in clip_statuses:
                            clip_statuses[c_num_int] = {"has_audio": False, "video_state": "none", "has_mosaic_file": False}

                        # Issue 174: published/completed ground truth wins over
                        # stale failed/processing records; genuine current runs
                        # still show. Never clears has_mosaic_file (file evidence
                        # stands on its own).
                        clip_statuses[c_num_int].update(
                            _effective_mosaic_clip_status(
                                project_id, ep_num, c_num_int,
                                _plan_by_num.get(c_num_int), job))

                    for job_key, job in list(infographic_runs.items()):
                        if job_key[0] == project_id:
                            c_num_int = int(job_key[1])
                            if c_num_int not in clip_statuses:
                                clip_statuses[c_num_int] = {"has_audio": False, "video_state": "none", "has_mosaic_file": False}
                            clip_statuses[c_num_int]["infographic_state"] = job.get("status", "idle")
                            clip_statuses[c_num_int]["infographic_progress"] = job.get("progress", 0)
                            clip_statuses[c_num_int]["infographic_message"] = job.get("message", "")
                            clip_statuses[c_num_int]["infographic_error"] = job.get("error", "")
                            clip_statuses[c_num_int]["infographic_stitched"] = job.get("stitched_count", 0)
                            clip_statuses[c_num_int]["infographic_designed"] = job.get("designed_count", 0)
                                
                ingestion_progress = None
                progress_file = os.path.join(project_dir, "ingestion_progress.json")
                if os.path.exists(progress_file):
                    try:
                        with open(progress_file, "r", encoding="utf-8") as pf:
                            ingestion_progress = json.load(pf)
                    except Exception:
                        pass

                payload = {
                    "info": info,
                    "plan": plan_data,
                    "transcription": trans_data,
                    "has_snapshot": has_snapshot,
                    "compiled_videos": compiled_videos,
                    "clip_statuses": clip_statuses,
                    "ingestion_progress": ingestion_progress
                }
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return

        elif parsed_url.path == '/get-ingestion-progress':
            project_id = params.get('id', [None])[0]
            try:
                if not project_id:
                    raise Exception("Missing project id.")
                project_dir = os.path.join("projects", project_id)
                progress_file = os.path.join(project_dir, "ingestion_progress.json")
                data = {"status": "none", "percent": 0}
                if os.path.exists(progress_file):
                    with open(progress_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(data).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return
                
        elif parsed_url.path == '/list-music':
            music_dir = "music"
            files = []
            if os.path.exists(music_dir):
                files = sorted([f for f in os.listdir(music_dir) if f.lower().endswith((".mp3", ".wav", ".m4a"))])
            
            self.send_response(200)
            self.send_header('Content-type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps(files).encode('utf-8'))
            return
            
        elif parsed_url.path == '/get-clip-archetypes':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                if os.getcwd() not in sys.path:
                    sys.path.insert(0, os.getcwd())
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)

                plan_path = os.path.join("projects", project_id, "plan.json")
                if not os.path.exists(plan_path):
                    plan_path = "plan.json"
                t_clip = None
                if os.path.exists(plan_path):
                    with open(plan_path, "r", encoding="utf-8") as pf:
                        plan_data = json.load(pf)
                    t_clip = next((c for c in plan_data if str(c.get("num")) == str(clip_num)), None)

                body_dur = float(t_clip.get("audio_duration") or t_clip.get("duration") or 120.0) if t_clip else 120.0
                meta_obj = archetype_studio.ensure_clip_meta(int(clip_num), plan_clip=t_clip, body_duration=body_dur)

                ep_num = project_id.replace('episode_', '')
                short_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}-manim.mp4")
                if not os.path.exists(short_mp4):
                    short_mp4 = os.path.join("clips", f"{ep_num}-{clip_num}.mp4")
                video_url = f"/clips/{os.path.basename(short_mp4)}" if os.path.exists(short_mp4) else None

                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "meta": meta_obj,
                    "has_compiled_short": os.path.exists(short_mp4),
                    "video_url": video_url
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/get-storyboard':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            force_regen = params.get('force', ['false'])[0].lower() in ('true', '1')
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                sb = generate_or_load_storyboard_data(project_id, clip_num, force_regen=force_regen)
                filepath = get_storyboard_filepath(project_id, clip_num)
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "storyboard": sb,
                    "filepath": filepath,
                    "filename": os.path.basename(filepath)
                }).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return

        elif parsed_url.path == '/get-settings':
            try:
                settings_data = {}
                vault_path = vault_settings_path()
                settings_path = "settings.json"
                if os.path.exists(vault_path):
                    with open(vault_path, "r", encoding="utf-8") as f:
                        settings_data = json.load(f)
                elif os.path.exists(settings_path):
                    with open(settings_path, "r", encoding="utf-8") as f:
                        settings_data = json.load(f)
                else:
                    settings_data = {
                        "theme": "midnight",
                        "export_format": "audio",
                        "resolution": "1080x1080",
                        "bg_color": "black"
                    }
                def_mosaic = get_mosaic_default_prompt()
                settings_data["default_mosaic_prompt"] = def_mosaic
                # Shipped factory fallback -- Reset uses this, never the stored value.
                settings_data["factory_mosaic_prompt"] = get_factory_mosaic_prompt()
                if not settings_data.get("mosaic_default_prompt"):
                    settings_data["mosaic_default_prompt"] = def_mosaic
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(settings_data).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return
                
        elif parsed_url.path == '/get-infographic-status':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                job = infographic_runs.get((project_id, int(clip_num)), {"status": "idle", "progress": 0, "message": ""})
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(job).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, str(e))
                return

        elif parsed_url.path == '/get-mosaic-status':
            project_id = params.get('id', [None])[0]
            clip_num = params.get('num', [None])[0]
            try:
                if not project_id or clip_num is None or str(clip_num).strip() == "":
                    raise Exception("Missing project id or clip number.")
                
                job_key = (project_id, int(clip_num))
                job = mosaic_runs.get(job_key)
                
                if not job:
                    # Self-healing check: check if a run was already registered in plan.json
                    project_dir = os.path.join("projects", project_id)
                    plan_path = os.path.join(project_dir, "plan.json")
                    mosaic_run_id = None
                    target_clip = None
                    if os.path.exists(plan_path):
                        try:
                            with open(plan_path, "r", encoding="utf-8") as f:
                                plan = json.load(f)
                            for c in plan:
                                if int(c.get("num", -1)) == int(clip_num):
                                    mosaic_run_id = c.get("mosaic_run_id")
                                    target_clip = c
                                    break
                        except Exception as pe:
                            print(f"Warning: Failed to parse plan.json for run recovery: {pe}")
                    
                    if mosaic_run_id:
                        # Pure read: report stored state, never start a pipeline.
                        # A Mosaic run starts ONLY via the manual Mosaic button
                        # (/export-to-mosaic). Resumability is preserved: the
                        # stored run_id is returned so the UI can offer resume.
                        stored = None
                        try:
                            stored = (load_mosaic_jobs(project_id) or {}).get(int(clip_num))
                        except Exception:
                            stored = None
                        if stored:
                            job = {"status": stored.get("status", "idle"), "progress": stored.get("progress", 0), "error": stored.get("error"), "run_id": mosaic_run_id}
                        else:
                            job = {"status": "idle", "progress": 0, "error": None, "run_id": mosaic_run_id}
                    else:
                        job = {"status": "idle", "progress": 0, "error": None}
                
                self.send_response(200)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(job).encode('utf-8'))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
                return
                
        elif parsed_url.path == '/project-audio':
            project_id = params.get('id', [None])[0]
            audio_file = None
            if project_id:
                project_dir = os.path.join("projects", project_id)
                if os.path.exists(project_dir):
                    for f in os.listdir(project_dir):
                        if f.startswith("audio."):
                            audio_file = os.path.join(project_dir, f)
                            break
            
            if audio_file and os.path.exists(audio_file):
                self.path = "/" + audio_file.replace("\\", "/")
                return super().do_GET()
            else:
                self.send_error(404, "Audio file not found for project.")
                return

        return super().do_GET()

    def end_headers(self):
        if self.path.endswith('.html') or self.path.endswith('.js') or 'curator' in self.path:
            self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def translate_path(self, path):
        translated = super().translate_path(path)
        clean_path = path.split('?')[0]
        if not os.path.exists(translated):
            if clean_path.startswith("/docs/"):
                src_docs_target = os.path.abspath(os.path.join(os.getcwd(), "..", "src", "ddma", clean_path.lstrip("/")))
                if os.path.exists(src_docs_target):
                    return src_docs_target
            elif clean_path.startswith("/episodes/"):
                src_docs_target = os.path.abspath(os.path.join(os.getcwd(), "..", "src", "ddma", "docs", clean_path.lstrip("/")))
                if os.path.exists(src_docs_target):
                    return src_docs_target
        if not os.path.exists(translated) and clean_path.startswith("/media/"):
            parent_media = os.path.abspath(os.path.join(os.getcwd(), "..", clean_path.lstrip("/")))
            if os.path.exists(parent_media):
                return parent_media
        if not os.path.exists(translated) and "/clips/" in clean_path:
            # Fallback 1: Strip 'episode_' prefix (e.g. /clips/episode_245-1.mp4 -> /clips/245-1.mp4)
            if "/clips/episode_" in clean_path:
                alt_clean = clean_path.replace("/clips/episode_", "/clips/")
                alt_trans = super().translate_path(alt_clean)
                if os.path.exists(alt_trans):
                    return alt_trans
            # Fallback 2: Check for any matching file in clips directory (e.g. 245-1-Title.mp4)
            clips_dir = "clips"
            if os.path.exists(clips_dir):
                base_name = os.path.basename(clean_path)
                import re
                ep_match = re.search(r'(\d+)-(\d+)', base_name)
                if ep_match:
                    ep_n = ep_match.group(1)
                    c_n = ep_match.group(2)
                    for f in os.listdir(clips_dir):
                        if f.startswith(f"{ep_n}-{c_n}.") or f.startswith(f"{ep_n}-{c_n}-"):
                            if f.endswith(".mp4") and not f.endswith("-original.mp4"):
                                return os.path.join(os.getcwd(), clips_dir, f)
        return translated

    def send_head(self):
        path = self.translate_path(self.path)
        if not os.path.exists(path) or os.path.isdir(path):
            return super().send_head()
            
        ctype = self.guess_type(path)
        try:
            f = open(path, 'rb')
        except OSError:
            self.send_error(404, "File not found")
            return None
            
        range_header = self.headers.get('Range')
        if not range_header:
            return super().send_head()
            
        match = re.match(r'bytes=(\d+)-(\d*)', range_header)
        if not match:
            self.send_error(400, "Bad Request (invalid range)")
            f.close()
            return None
            
        size = os.path.getsize(path)
        start = int(match.group(1))
        end = match.group(2)
        end = int(end) if end else size - 1
        
        if start >= size or end >= size or start > end:
            self.send_error(416, "Requested Range Not Satisfiable")
            self.send_header('Content-Range', f'bytes */{size}')
            self.end_headers()
            f.close()
            return None
            
        self.send_response(206)
        self.send_header('Content-type', ctype)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('Last-Modified', self.date_time_string(os.path.getmtime(path)))
        self.end_headers()
        
        f.seek(start)
        return f

    def copyfile(self, source, outputfile):
        range_header = self.headers.get('Range')
        if not range_header or self.path.endswith('.html') or self.path.endswith('.json'):
            super().copyfile(source, outputfile)
            return

        match = re.match(r'bytes=(\d+)-(\d*)', range_header)
        if not match:
            super().copyfile(source, outputfile)
            return

        clean_path = self.path.split('?')[0]
        size = os.path.getsize(self.translate_path(clean_path))
        start = int(match.group(1))
        end = match.group(2)
        end = int(end) if end else size - 1

        length = end - start + 1
        buffer_size = 256 * 1024
        while length > 0:
            chunk = source.read(min(buffer_size, length))
            if not chunk:
                break
            try:
                outputfile.write(chunk)
            except (ConnectionResetError, BrokenPipeError):
                break
            length -= len(chunk)

    def log_message(self, format, *args):
        pass

def start_server():
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    host = os.environ.get("CURATOR_HOST", "127.0.0.1")
    try:
        with socketserver.ThreadingTCPServer((host, PORT), RangeHTTPRequestHandler) as httpd:
            print(f"Server started on http://{host}:{PORT}")
            httpd.serve_forever()
    except Exception as e:
        print(f"Server error: {e}")

def main():
    try:
        import hub_lease as _hub_lease_main
    except Exception:
        try:
            import sys as _sys_main
            if str(DDMA_DIR) not in _sys_main.path:
                _sys_main.path.insert(0, str(DDMA_DIR))
            import hub_lease as _hub_lease_main
        except Exception:
            _hub_lease_main = None
    try:
        if _hub_lease_main is not None:
            _hub_lease_main.start_monitor(resolve_dd_hub_root(), "cutroom")
    except Exception as _le:
        print(f"lease monitor not started: {_le}", flush=True)
    print("==================================================")
    print("      Cutroom Clip Curator Launcher v2.0 (Multi-Proj)")
    print("==================================================")
    try:
        _sel, _src = _hub_selection()
        if _sel:
            _reconcile_hub_env(_sel, _src)
            print(f"  Hub: {_sel} ({_src})", flush=True)
    except Exception:
        pass
    
    # Run legacy data migration to avoid losing 244 progress
    migrate_legacy_files()
    
    t = threading.Thread(target=start_server, daemon=True)
    t.start()
    
    time.sleep(0.5)
    
    host = os.environ.get("CURATOR_HOST", "127.0.0.1")
    url = f"http://{host}:{PORT}/curator.html"
    print(f"Opening browser at: {url}")
    
    if not os.environ.get("HEADLESS"):
        webbrowser.open(url)
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nShutting down curator server. Goodbye!")
        sys.exit(0)

if __name__ == "__main__":
    main()
