"""Beats Studio — the longform video workflow as its own app (Phase 5, Item 2).

Separate server process (port 8001) living in ddma/, alongside the engine it
wraps (archetype_studio, render_longform_parallel). Linked from the landing
page; the Beat Studio UI moved here OUT of the cockpit podcast tab.

Hub-first: plan + assets resolve via DD_HUB_ROOT (env DD_HUB_ROOT wins, then
ddma/settings.json dd_hub_root, then ingest/settings.json dd_hub_root -- the
file the Workspace UI actually writes -- else None with a LOUD warning).
Outputs (patched masters) land where the engine writes them; the longform
master resolves from dd_hub/video/ first.

NOTE — intentional duplicate: the DD_HUB_ROOT resolver below mirrors the one
in scratch/run_curator.py and ingest/server.py on purpose (each server file
stays standalone; same convention as the canonical-audio resolver copy).

Mosaic HARD RULE: this app never starts a Mosaic run on its own. The only
Mosaic trigger here is the explicit double-confirmed Retrigger button, which
forwards to the curator's manual /export-to-mosaic endpoint (the same manual
path as the curator's Mosaic button). No auto-resume, no restore branch.
"""
import http.server
import json
import os
import shutil
import socket
import threading
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

DDMA_DIR = Path(__file__).resolve().parent
if str(DDMA_DIR) not in sys.path:
    sys.path.insert(0, str(DDMA_DIR))
import hub_lease  # hub-first Phase 3 writer lease (soft: warn + read-only)

PORT = 8001
CURATOR_BASE = "http://127.0.0.1:8000"


def _hub_selection():
    """Saved workspace selection: (path, source).

    Source is "selection" (ingest/settings.json, the file the Workspace UI
    writes) or "legacy" (ddma/settings.json, backward compat). A saved path
    that does not exist on this machine is skipped. Returns (None, "")
    when nothing usable is saved.
    """
    for sp, src_name in ((DDMA_DIR.parent / "ingest" / "settings.json", "selection"),
                         (DDMA_DIR / "settings.json", "legacy")):
        try:
            if sp.exists():
                dd = json.loads(sp.read_text(encoding="utf-8")).get("dd_hub_root", "")
                if dd and Path(dd).exists():
                    return (str(dd), src_name)
        except Exception:
            pass
    return (None, "")


def _reconcile_hub_env(winner, source):
    """Repair the process env so spawned children inherit the resolved hub.

    When a saved selection wins over a differing DD_HUB_ROOT env value, the
    env is replaced in-process and a clear warning naming both paths is
    logged once per distinct stale value. Returns the ignored stale env
    value ("" when none). Never edits shell rc files.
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


def _hub_provenance():
    """Effective hub + how it won. Pure computation, no env mutation."""
    sel, source = _hub_selection()
    if sel:
        env = (os.environ.get("DD_HUB_ROOT") or "").strip()
        marker = (os.environ.get("_DD_HUB_STALE_WARNED_FOR") or "").strip()
        if env and env != sel:
            ignored = env
        elif marker and marker != sel:
            ignored = marker
        else:
            ignored = ""
        return {"hub_root": sel, "hub_source": source, "hub_ignored_stale_env": ignored}
    env = (os.environ.get("DD_HUB_ROOT") or "").strip()
    if env and Path(env).exists():
        return {"hub_root": str(Path(env)), "hub_source": "env-seed", "hub_ignored_stale_env": ""}
    return {"hub_root": "", "hub_source": "unconfigured", "hub_ignored_stale_env": ""}


def resolve_dd_hub_root():
    """One rule everywhere: saved workspace selection (ingest/settings.json)
    > legacy local save (ddma/settings.json) > DD_HUB_ROOT env seed >
    None + LOUD warning. Returns a pathlib.Path or None.

    A differing env never silently wins: it is repaired in-process (with a
    loud warning) so child processes inherit the selection. No OS-specific
    fallback: callers treat a None hub as missing and say so plainly
    (Workspace UI door), never pretending another OS's path exists."""
    sel, source = _hub_selection()
    if sel:
        _reconcile_hub_env(sel, source)
        return Path(sel)
    env = os.environ.get("DD_HUB_ROOT", "").strip()
    if env and Path(env).exists():
        return Path(env)
    print("WARNING: DD_HUB_ROOT unresolved -- no hub configured (no DD_HUB_ROOT "
          "env, no dd_hub_root in ddma/settings.json or ingest/settings.json). "
          "Hub-backed Beats features will report missing until the workspace is "
          "pointed at a dd_hub folder in the Workspace UI and the servers restart.",
          flush=True)
    return None


DD_HUB_ROOT = resolve_dd_hub_root()


def _hub_configured():
    """True when a hub root resolved AND still exists (re-checked per call,
    not just at import, so a hub deleted mid-session degrades plainly)."""
    try:
        return DD_HUB_ROOT is not None and DD_HUB_ROOT.exists()
    except Exception:
        return False


def _hub_path(*parts):
    """Join parts onto the hub root; None when no hub is configured.

    Callers treat None as missing (skip the candidate, refuse the job) --
    never a fabricated path."""
    if not _hub_configured():
        return None
    p = DD_HUB_ROOT
    for part in parts:
        p = p / part
    return p


HUB_NOT_CONFIGURED_MSG = (
    "dd_hub is not configured on this machine (no DD_HUB_ROOT env and no "
    "dd_hub_root in ddma/settings.json or ingest/settings.json). Point the "
    "workspace at the dd_hub folder in the Workspace UI (bottom of the left "
    "pane), then restart the servers.")


def _refuse_no_hub(handler):
    """Send the plain hub-not-configured refusal; returns True (was refused)."""
    handler.send_json({"success": False, "error": HUB_NOT_CONFIGURED_MSG},
                      status=409)
    return True


# ---------- Spec H2 sections 3+4: composite wiring (any episode) ----------
# Design-artifacts fan-out, composite timeline, and retrigger scope live
# here. The push endpoint and gate (Spec H sections 8/9) are UNCHANGED.
# Guardrails: H2_EPISODE is the default when no episode is given; never
# starts a Mosaic run — no mosaic_retry call exists anywhere in this
# block; never writes plan.json (read-only) or docs/plan.json.
H2_EPISODE = "249"
H2_DESIGN_GROUPS = {}
H2_DESIGN_LOCK = threading.Lock()
H2_DESIGN_SEQ = [0]
# Spec H2 XXX (Issue 268): Render Both job groups (horizontal + vertical
# per-clip renders, async with per-format progress + failure isolation).
H2_RENDER_GROUPS = {}
H2_RENDER_LOCK = threading.Lock()
H2_RENDER_SEQ = [0]
H2_RENDER_FORMATS = ("horizontal", "vertical")
H2_ASSEMBLE_JOBS = {}
H2_ASSEMBLE_LOCK = threading.Lock()
H2_ASSEMBLE_SEQ = [0]
H2_CLIP_MERGE_LOCK = threading.Lock()
H2_CLIP_MERGE_ACTIVE = set()
H2_SHADOW_LOCK = threading.Lock()
H2_HIDE_LOCK = threading.Lock()
H2_STRIP_LOCK = threading.Lock()
H2_CLIP_MERGE_OUTCOMES = {}  # (str(ep), int(clip_num)) -> dict


def _h2_record_merge_outcome(ep, clip_num, **kw):
    key = (str(ep), int(clip_num))
    with H2_CLIP_MERGE_LOCK:
        cur = dict(H2_CLIP_MERGE_OUTCOMES.get(key) or {})
        cur.update(kw)
        cur["updated_at"] = time.time()
        H2_CLIP_MERGE_OUTCOMES[key] = cur
    # Hub-first Phase 1: shadow terminal outcomes only (merged/failed/
    # waiting_for_mosaic). Progress ticks stay in-memory, never hit the hub.
    # Issue 268: vertical terminals shadow too (same record, additive keys).
    try:
        term = str(kw.get("status") or kw.get("merge_state") or "")
        vterm = str(kw.get("vertical_status") or "")
        if term in ("merged", "failed", "waiting_for_mosaic") or vterm in (
                "vertical_done", "vertical_failed", "vertical_waiting"):
            _h2_shadow_merge_outcome(ep, int(clip_num), cur)
    except Exception:
        pass


def _h2_file_bytes(path):
    """File size in bytes, or None when the path is missing/unreadable."""
    try:
        if path and os.path.exists(path):
            return int(os.path.getsize(path))
    except Exception:
        pass
    return None


def _h2_get_merge_outcome(ep, clip_num):
    key = (str(ep), int(clip_num))
    with H2_CLIP_MERGE_LOCK:
        cur = dict(H2_CLIP_MERGE_OUTCOMES.get(key) or {})
    if cur:
        return cur
    # Hub-first Phase 1: a cold process reuses the hub shadow (read-only).
    try:
        p = _h2_merge_shadow_path(ep)
        if p:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            rec = (data or {}).get(str(int(clip_num))) or {}
            if isinstance(rec, dict) and rec:
                return dict(rec)
    except Exception:
        pass
    return {}


def _h2_merge_outcome_rank(outcome):
    """completed-wins rank: merged (3) > failed (2) > anything else (1)."""
    try:
        st = str((outcome or {}).get("status")
                 or (outcome or {}).get("merge_state") or "")
    except Exception:
        return 0
    if st == "merged":
        h = 3
    elif st == "failed":
        h = 2
    else:
        h = 1
    # Issue 268: vertical terminals rank alongside the horizontal state so
    # one format's result neither masks nor is masked by the other format.
    try:
        vst = str((outcome or {}).get("vertical_status") or "")
    except Exception:
        vst = ""
    v = {"vertical_done": 3, "vertical_failed": 2}.get(vst, 0)
    return max(h, v)


def _h2_merge_shadow_path(ep):
    """Hub shadow file for per-clip merge outcomes; None when no hub."""
    try:
        root = resolve_dd_hub_root()
    except Exception:
        return None
    if not root:
        return None
    try:
        return str(Path(root) / "episodes" / str(ep)
                   / "beats_merge_outcomes.json")
    except Exception:
        return None


def _h2_shadow_merge_outcome(ep, c_num, outcome):
    """Shadow one terminal merge outcome to the hub (hub-first Phase 1).

    Completed-wins: a stored 'merged' record is never overwritten by a
    lesser state; ties keep the newer updated_at. Best-effort, never raises.

    Issue 255: the read-modify-write runs under H2_SHADOW_LOCK so two
    parallel per-clip merges (different clips, one hub shadow file) cannot
    clobber each other's entries.
    """
    # Hub-first Phase 3: read-only processes skip hub shadows (local wins).
    try:
        if not hub_lease.writes_allowed():
            return
    except Exception:
        pass
    try:
        with H2_SHADOW_LOCK:
            p = _h2_merge_shadow_path(ep)
            if not p:
                return
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
            key = str(int(c_num))
            prev = data.get(key) or {}
            ro, rp = _h2_merge_outcome_rank(outcome), _h2_merge_outcome_rank(prev)
            if rp > ro:
                return
            try:
                if rp == ro and float(prev.get("updated_at") or 0) > float(
                        outcome.get("updated_at") or 0):
                    return
            except Exception:
                pass
            data[key] = dict(outcome)
            hub_dir = os.path.dirname(p)
            try:
                os.makedirs(hub_dir, exist_ok=True)
            except Exception:
                pass
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, p)
    except Exception:
        pass


def _h2_refused(ep):
    """H2 wiring serves any episode (generalized from 249-only).

    Kept as a hook so call sites stay structured; always accepts.
    Missing plans/assets are refused downstream per episode.
    """
    return None


def _h2_clip_has_active_design(ep, clip_num):
    """Issue 255: per-clip design isolation.

    Returns the group id of an unfinished design group already working on
    (ep, clip_num) with a queued/running job, else None. Same-clip designs
    serialize (explicit busy state); different clips run in parallel.
    """
    try:
        c_num = int(clip_num)
    except (TypeError, ValueError):
        return None
    with H2_DESIGN_LOCK:
        for _gid, _grp in H2_DESIGN_GROUPS.items():
            try:
                if str(_grp.get("ep")) != str(ep) or _grp.get("finished"):
                    continue
                for _j in _grp.get("jobs", []):
                    if int(_j.get("clip", -1)) == c_num and str(
                            _j.get("status")) in ("queued", "running"):
                        return _gid
            except Exception:
                continue
    return None


def _h2_load_episode_plan_clips(ep):
    """Read-only load of the SELECTED episode's plan (never written by H2 wiring).

    Hub-first authority (Issue 179 P11): reads dd_hub/episodes/<ep>/plan.json
    first when present, falling back to local projects/episode_<ep>/plan.json
    (never the shared root plan copy, which flips to whichever episode Cutroom
    last loaded).
    """
    hub_plan = _hub_path("episodes", str(ep), "plan.json")
    local_plan = DDMA_DIR / "projects" / ("episode_" + str(ep)) / "plan.json"
    plan_path = hub_plan if (hub_plan is not None and hub_plan.exists()) else local_plan
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    return plan if isinstance(plan, list) else plan.get("clips", [])


def _h2_clip_transcript(clip):
    """The Cutroom clip's transcript: audio as cut (segment texts)."""
    parts = []
    for s in clip.get("segments") or []:
        t = str(s.get("text") or "").strip()
        if t:
            parts.append(t)
    return " ".join(parts)


def _h2_probe_duration(path):
    try:
        if shutil.which("ffprobe") is None:
            return None
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=15)
        if p.returncode == 0 and p.stdout.strip():
            return float(p.stdout.strip())
    except Exception:
        pass
    return None


def _h2_composite_master(ep):
    """The assembled master that feeds the push endpoint and gate (H ss8/9).

    Same resolution as the push path: hub-first master, then the episode
    longform slot. Returns a Path or None — never a fabricated duration."""
    m = find_master_video(ep)
    if m:
        return m
    if _hub_configured():
        try:
            import spec_h_composite_longform as spec_h
            dest = spec_h.longform_destination(DD_HUB_ROOT, ep)
            if dest.exists():
                return dest
        except Exception:
            pass
    return None


def _h2_verify_manim_video_landed(ep, clip_num):
    """Verify a non-empty Manim video file exists at one of the four checked paths.

    Returns the resolved Path when present and non-empty (> 0 bytes); raises
    RuntimeError otherwise so a render job never reports 'done' when no video
    was produced.
    """
    candidates = [
        p for p in (
            DDMA_DIR / "clips" / f"{ep}-{clip_num}-infographic.mp4",
            DDMA_DIR / "clips" / f"{ep}-{clip_num}-manim.mp4",
            _hub_path("episodes", str(ep), f"{ep}-{clip_num}-infographic.mp4"),
            _hub_path("episodes", str(ep), f"{ep}-{clip_num}-manim.mp4"),
        ) if p is not None
    ]
    existing = []
    for p in candidates:
        try:
            if p.exists() and p.stat().st_size > 0:
                existing.append(p)
        except Exception:
            pass
    if not existing:
        raise RuntimeError(
            f"Manim render produced no video file for ep {ep} clip {clip_num} "
            f"at any checked path ({', '.join(str(c) for c in candidates)})"
        )
    existing.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return existing[0]


def _h2_merge_clip_after_manim(ep, clip_num, job=None):
    """Run the per-clip Manim + Mosaic 1920x1080 composite merge after Manim lands
    (or when a Mosaic run lands for a clip that already has Manim).

    Updates `job` progress (80% -> 100%) and stage ('merging' -> 'merged' /
    'waiting for Mosaic run') when `job` is passed, and records the outcome in
    H2_CLIP_MERGE_OUTCOMES so GET /api/beats/storyboard can reattach to it if
    the user navigated away.
    """
    import spec_h2_composite_assembler as _h2a
    ep = str(ep)
    c_num = int(clip_num)
    key = (ep, c_num)
    with H2_CLIP_MERGE_LOCK:
        H2_CLIP_MERGE_ACTIVE.add(key)
    try:
        clips = _h2_load_episode_plan_clips(ep)
        t_clip = next((c for c in clips if int(c.get("num", -1)) == c_num), None)
        if t_clip is None:
            raise RuntimeError(f"clip {c_num} not found in episode_{ep} plan")

        def _on_merge_prog(pct_merge, stg_label):
            overall_pct = min(99, 80 + int(0.20 * float(pct_merge)))
            if job is not None:
                with H2_DESIGN_LOCK:
                    job["progress"] = overall_pct
                    job["stage"] = f"merging ({stg_label})" if stg_label != "merged" else "merged"
            _h2_record_merge_outcome(
                ep, c_num,
                merge_state="merging",
                progress=overall_pct,
                stage=f"merging ({stg_label})",
                error="",
            )

        if job is not None:
            with H2_DESIGN_LOCK:
                job["progress"] = 80
                job["stage"] = "merging"
        _h2_record_merge_outcome(
            ep, c_num,
            merge_state="merging",
            progress=80,
            stage="merging",
            error="",
        )

        merge_res = _h2a.merge_clip_segment(
            ep, t_clip, len(clips), DDMA_DIR, DD_HUB_ROOT,
            on_progress=_on_merge_prog,
        )
        m_status = merge_res.get("status")
        if m_status == "waiting_for_mosaic":
            if job is not None:
                with H2_DESIGN_LOCK:
                    job["progress"] = 100
                    job["stage"] = "waiting for Mosaic run"
                    job["merge_state"] = "waiting_for_mosaic"
            _h2_record_merge_outcome(
                ep, c_num,
                merge_state="waiting_for_mosaic",
                progress=100,
                stage="waiting for Mosaic run",
                reason=merge_res.get("reason", "waiting for Mosaic run"),
                segment_path=None,
                segment_duration=None,
                error="",
            )
        else:
            if job is not None:
                with H2_DESIGN_LOCK:
                    job["progress"] = 100
                    job["stage"] = "merged"
                    job["merge_state"] = "merged"
                    job["segment_path"] = merge_res.get("segment_path")
                    job["segment_duration"] = merge_res.get("duration")
            _h2_record_merge_outcome(
                ep, c_num,
                merge_state="merged",
                progress=100,
                stage="merged",
                reason="segment ready",
                segment_path=merge_res.get("segment_path"),
                segment_duration=merge_res.get("duration"),
                segment_bytes=_h2_file_bytes(merge_res.get("segment_path")),
                error="",
            )
        return merge_res
    except Exception as me:
        try:
            _rd = _h2a.inspect_clip_merge_readiness(ep, t_clip if "t_clip" in locals() and t_clip else {"num": c_num}, DDMA_DIR, DD_HUB_ROOT)
        except Exception:
            _rd = {}
        _h2_record_merge_outcome(
            ep, c_num,
            status="failed",
            merge_state="failed",
            progress=100,
            stage="merge failed",
            error=str(me)[:500],
            manim_mtime=_rd.get("manim_mtime"),
            run_mtime=_rd.get("run_mtime"),
            inputs_fp=_rd.get("inputs_fp"),
        )
        raise
    finally:
        with H2_CLIP_MERGE_LOCK:
            H2_CLIP_MERGE_ACTIVE.discard(key)


def _h2_merge_clip_vertical_after_design(ep, clip_num, job=None):
    """Run the per-clip 1080x1920 vertical composite (Issue 268).

    Mirrors _h2_merge_clip_after_manim: updates `job` progress/stage when
    passed, and records vertical_* outcome keys in H2_CLIP_MERGE_OUTCOMES
    (additive — horizontal merge_state untouched) so the panel and the hub
    shadow see both formats. Raises VerticalUnsupported for non-TOC
    designs (reported, never a substitution).
    """
    import spec_h2_composite_assembler as _h2a
    ep = str(ep)
    c_num = int(clip_num)
    try:
        clips = _h2_load_episode_plan_clips(ep)
        t_clip = next((c for c in clips if int(c.get("num", -1)) == c_num), None)
        if t_clip is None:
            raise RuntimeError(f"clip {c_num} not found in episode_{ep} plan")

        def _on_vert_prog(pct_vert, stg_label):
            if job is not None:
                with H2_RENDER_LOCK:
                    job["progress"] = int(pct_vert)
                    job["stage"] = str(stg_label)
            _h2_record_merge_outcome(
                ep, c_num,
                vertical_status="vertical_rendering",
                vertical_progress=int(pct_vert),
                vertical_error="",
            )

        if job is not None:
            with H2_RENDER_LOCK:
                job["progress"] = 5
                job["stage"] = "vertical inputs"
        vert_res = _h2a.merge_clip_vertical(
            ep, t_clip, len(clips), DDMA_DIR, DD_HUB_ROOT,
            on_progress=_on_vert_prog,
        )
        v_status = vert_res.get("status")
        if v_status == "waiting_for_mosaic":
            if job is not None:
                with H2_RENDER_LOCK:
                    job["progress"] = 100
                    job["stage"] = "waiting for Mosaic run"
            _h2_record_merge_outcome(
                ep, c_num,
                vertical_status="vertical_waiting",
                vertical_progress=100,
                vertical_path=None,
                vertical_message=vert_res.get("message", "waiting for Mosaic run"),
                vertical_error="",
            )
        else:
            if job is not None:
                with H2_RENDER_LOCK:
                    job["progress"] = 100
                    job["stage"] = "vertical done"
            _h2_record_merge_outcome(
                ep, c_num,
                vertical_status="vertical_done",
                vertical_progress=100,
                vertical_path=vert_res.get("vertical_path"),
                vertical_duration=vert_res.get("duration"),
                vertical_bytes=_h2_file_bytes(vert_res.get("vertical_path")),
                vertical_toc_rendered=bool(vert_res.get("toc_rendered")),
                vertical_geometry_note=str(vert_res.get("geometry_note") or ""),
                vertical_message=vert_res.get("message", "vertical ready"),
                vertical_error="",
            )
        return vert_res
    except Exception as me:
        _h2_record_merge_outcome(
            ep, c_num,
            vertical_status="vertical_failed",
            vertical_progress=100,
            vertical_path=None,
            vertical_message="",
            vertical_error=str(me)[:500],
        )
        raise


def _h2_run_render_both(group_id):
    """Background Render Both worker (Issue 268; parallel since 271).

    Runs the requested formats on one thread each (horizontal: seconds;
    vertical: minutes when the TOC must render), with per-format progress
    on its own job dict. Each format is isolated: one format's exception
    fails only its job; the other still completes and its message names
    its own file.
    """
    import spec_h2_composite_assembler as _h2a
    with H2_RENDER_LOCK:
        grp = H2_RENDER_GROUPS.get(group_id)
        if not grp:
            return
        ep, c_num = str(grp["ep"]), int(grp["clip"])
        jobs = grp["jobs"]
    try:
        clips = _h2_load_episode_plan_clips(ep)
        t_clip = next((c for c in clips if int(c.get("num", -1)) == c_num), None)
        if t_clip is None:
            raise RuntimeError(f"clip {c_num} not found in episode_{ep} plan")
    except Exception as e:
        with H2_RENDER_LOCK:
            for j in jobs:
                j["status"] = "failed"
                j["error"] = str(e)[:500]
            grp["finished"] = True
        return
    # Issue 271: one thread per format (parallel; per-format progress via
    # its own job dict). Each format is isolated: one format's exception
    # fails only its job; the other still completes.
    def _run_one_format(fmt, j):
        try:
            if fmt == "horizontal":
                with H2_RENDER_LOCK:
                    j["status"] = "running"
                    j["stage"] = "merging"
                m_info = _h2_merge_clip_after_manim(ep, c_num, job=None)
                with H2_RENDER_LOCK:
                    j["status"] = "done"
                    j["progress"] = 100
                    j["stage"] = str(m_info.get("status") or "merged")
                    j["path"] = m_info.get("segment_path")
                    j["duration"] = m_info.get("duration")
                    j["bytes"] = _h2_file_bytes(m_info.get("segment_path"))
                    j["message"] = (
                        "horizontal ready at %s" % m_info.get("segment_path"))
            elif fmt == "vertical":
                with H2_RENDER_LOCK:
                    j["status"] = "running"
                    j["stage"] = "vertical inputs"
                # Shared helper: progress via job, waiting/done/failed
                # outcomes recorded (additive keys); VerticalUnsupported
                # raises here and fails only this job (failure isolation).
                v_info = _h2_merge_clip_vertical_after_design(
                    ep, c_num, job=j)
                with H2_RENDER_LOCK:
                    j["status"] = "done"
                    j["progress"] = 100
                    j["stage"] = str(v_info.get("status") or "vertical done")
                    j["path"] = v_info.get("vertical_path")
                    j["duration"] = v_info.get("duration")
                    j["bytes"] = _h2_file_bytes(v_info.get("vertical_path"))
                    j["message"] = str(
                        v_info.get("message") or "vertical ready")
                    # Issue 276: cached vs re-rendered geometry state rides
                    # the job so the copyable message can name it.
                    j["note"] = str(v_info.get("geometry_note") or "")
            else:
                raise RuntimeError(f"unknown render format {fmt!r}")
        except Exception as exc:
            with H2_RENDER_LOCK:
                j["status"] = "failed"
                j["progress"] = 100
                j["error"] = ("%s failed: %s" % (fmt, str(exc)[:460]))
    threads = []
    for j in jobs:
        fmt = str(j.get("format") or "")
        t = threading.Thread(target=_run_one_format, args=(fmt, j),
                             daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()
    with H2_RENDER_LOCK:
        grp["finished"] = True


def _h2_should_auto_merge(last_outcome, readiness):
    """Background auto-merge trigger (hub-first Phase 0 + Spec H2 XXVII A5).

    A plain view never re-merges unchanged inputs. Aside from an explicit
    trigger (?auto_merge=1, "Merge now", design/retrigger flows), a spawn
    happens only when the mergeable inputs are NEW: no prior outcome, a
    pre-run waiting outcome with a run present now (the Mosaic run landed
    in Cutroom after Manim was designed, A5), or a failure whose inputs
    have since changed. A failure on the SAME inputs never re-spawns from
    a view (explicit retrigger only).
    """
    try:
        rd = readiness or {}
        if rd.get("merge_state") != "needs_merge":
            return False
        if not (rd.get("has_run_file") and rd.get("has_manim")):
            return False
        last = last_outcome or {}
        last_state = str(last.get("status") or last.get("merge_state") or "")
        if last_state == "merged":
            return False
        if last_state == "failed":
            cur_fp = rd.get("inputs_fp") or {}
            last_fp = last.get("inputs_fp") or {}
            return bool(cur_fp) and cur_fp != last_fp
        return True
    except Exception:
        return False


def _h2_spawn_auto_merge_if_needed(ep, clip_num):
    """Spawn a background per-clip merge when a clip has BOTH Manim and a Mosaic run
    file (e.g. the Mosaic run landed in Cutroom after Manim was designed, A5)
    and no merge is currently active for that clip."""
    ep = str(ep)
    c_num = int(clip_num)
    key = (ep, c_num)
    with H2_CLIP_MERGE_LOCK:
        if key in H2_CLIP_MERGE_ACTIVE:
            return None
    with H2_DESIGN_LOCK:
        H2_DESIGN_SEQ[0] += 1
        group_id = f"h2-{ep}-{H2_DESIGN_SEQ[0]}"
        job = {
            "clip": c_num,
            "status": "running",
            "progress": 80,
            "stage": "merging",
            "merge_only": True,
        }
        H2_DESIGN_GROUPS[group_id] = {
            "ep": ep,
            "finished": False,
            "jobs": [job],
        }

    def _bg_merge():
        try:
            res = _h2_merge_clip_after_manim(ep, c_num, job=job)
            with H2_DESIGN_LOCK:
                job["status"] = "done"
                job["detail"] = {"merge": res}
        except Exception as e:
            with H2_DESIGN_LOCK:
                job["status"] = "failed"
                job["error"] = str(e)[:500]
        finally:
            with H2_DESIGN_LOCK:
                H2_DESIGN_GROUPS[group_id]["finished"] = True

    threading.Thread(target=_bg_merge, daemon=True).start()
    return group_id


def _h2_run_assemble_job(job_id):
    """Background worker for Assemble Master (Spec H2 XXVII Part B).

    Stitches the already-merged per-clip segments in clip order into the
    episode's longform master slot with live percentage completion."""
    import spec_h2_composite_assembler as _h2a
    with H2_ASSEMBLE_LOCK:
        job = H2_ASSEMBLE_JOBS.get(job_id)
    if not job:
        return
    ep = str(job["ep"])
    try:
        with H2_ASSEMBLE_LOCK:
            job["status"] = "running"
            job["progress"] = 5
            job["stage"] = "loading episode plan"
        clips = _h2_load_episode_plan_clips(ep)

        def _on_prog(pct, stg):
            with H2_ASSEMBLE_LOCK:
                job["progress"] = int(pct)
                job["stage"] = str(stg)

        res = _h2a.assemble_episode_master_from_segments(
            ep, clips, DDMA_DIR, DD_HUB_ROOT, on_progress=_on_prog)
        try:
            import archetype_studio
            archetype_studio._LF_INTERVALS_CACHE.clear()
        except Exception:
            pass
        with H2_ASSEMBLE_LOCK:
            job["status"] = "done"
            job["progress"] = 100
            job["stage"] = "master ready"
            job["detail"] = res
    except Exception as e:
        with H2_ASSEMBLE_LOCK:
            job["status"] = "failed"
            job["stage"] = "refused" if getattr(e, "missing_clips", None) else "failed"
            job["error"] = str(e)[:800]
            job["missing_clips"] = getattr(e, "missing_clips", None) or []
    finally:
        with H2_ASSEMBLE_LOCK:
            job["finished"] = True


def _curator_error_detail(http_err):
    """Pull the curator's reason out of an HTTPError body.

    The curator returns structured JSON {"success": False, "error": ...}
    even on HTTP 500; without this the worker can only report the bare
    status ("HTTP Error 500") and the real reason is lost (Issue 203).
    """
    try:
        body = http_err.read().decode("utf-8", "replace")
    except Exception:
        return None
    try:
        detail = json.loads(body).get("error")
        if detail:
            return str(detail)[:450]
    except Exception:
        pass
    body = (body or "").strip()
    return body[:450] if body else None


def _h2_run_design_group(group_id):
    """Background worker for per-clip Manim design/render + automatic Manim+Mosaic merge.

    Forwards the clip to the curator's manual Manim path, verifies the Manim
    video landed, and immediately runs the per-clip 1920x1080 composite merge
    (Part A) in the same background job so the initiating button shows percentage
    completion through both Manim render (0-80%) and composite merge (80-100%).
    Never touches Mosaic."""
    import spec_h_composite_longform as spec_h
    grp = H2_DESIGN_GROUPS.get(group_id)
    if not grp:
        return
    try:
        _clips = _h2_load_episode_plan_clips(grp.get("ep", H2_EPISODE))
    except Exception:
        _clips = []
    _by_num = {}
    for _c in _clips:
        try:
            _by_num[int(_c.get("num"))] = _c
        except Exception:
            pass
    for job in grp["jobs"]:
        with H2_DESIGN_LOCK:
            if grp.get("cancelled"):
                break
            job["status"] = "running"
        try:
            cap = spec_h.validate_clip_captions(
                job["clip"], job.get("body_words") or [], False)
            if not cap["ok"]:
                raise RuntimeError(
                    f"{cap['exception']}. Recovery: open Cutroom → Captions for "
                    f"clip {job['clip']} to save word timings, or verify "
                    f"dd_hub/episodes/{grp.get('ep')}/transcription.json covers "
                    f"this clip's segments."
                )
            _job_toc = job.get("toc_items")
            if isinstance(_job_toc, str):
                _job_toc = _job_toc.splitlines()
            if (str(job.get("kind") or "").strip().lower() == "toc"
                    and not [t for t in (_job_toc or []) if str(t or "").strip()]):
                # Issue 204: TOC design derives the keyword map from the
                # clip transcript inside the curator call below; name the
                # phase on the button now.
                with H2_DESIGN_LOCK:
                    job["stage"] = "extracting keywords"
            _pc = _by_num.get(int(job["clip"]), {})
            _req_payload = {
                "ep": grp["ep"], "clip_num": job["clip"],
                "force_regen": bool(job.get("force_regen", True)),
                "transcript": _h2_clip_transcript(_pc) or "",
                "title": str(_pc.get("title") or ""),
            }
            if job.get("directive") is not None and (str(job.get("directive")).strip() != "" or not job.get("episode_scope")):
                _req_payload["directive"] = str(job.get("directive") or "")
                if not job.get("episode_scope") and str(job.get("directive") or "").strip() == "":
                    _req_payload["clear_directive"] = True
            for _sk in ("kind", "equation_ref", "diagram", "diagram_text",
                        "anchor_label", "anchor_hook", "link_platform", "prompt_override", "rerender", "toc_items","toc_title"):
                if _sk in job and job.get(_sk) is not None and (_sk == "diagram_text" or str(job.get(_sk)) != ""):
                    _req_payload[_sk] = job[_sk]
            body = json.dumps(_req_payload).encode("utf-8")
            req = urllib.request.Request(
                f"{CURATOR_BASE}/generate-manim-infographic"
                f"?id=episode_{grp['ep']}&num={job['clip']}&async=1",
                data=body, headers={"Content-Type": "application/json"},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    accept = json.loads(r.read().decode("utf-8"))
            except Exception as _he:
                # Issue 203: forward the curator's structured reason
                # instead of a bare "HTTP Error 500".
                if hasattr(_he, "read") and hasattr(_he, "code"):
                    _detail = _curator_error_detail(_he)
                    if _detail:
                        raise RuntimeError(_detail)
                raise
            if not isinstance(accept, dict) or not accept.get("accepted"):
                raise RuntimeError(
                    str((accept or {}).get("error", "curator refused async"))[:500])
            with H2_DESIGN_LOCK:
                job["progress"] = 12
                job["stage"] = "designed"
                if isinstance(accept.get("design"), dict):
                    job["detail"] = {"design": accept.get("design"),
                                     "reports": accept.get("reports", [])}
            job_id = accept.get("job_id")
            import time as _ptime
            deadline = _ptime.time() + 45 * 60
            final = None
            while _ptime.time() < deadline:
                with H2_DESIGN_LOCK:
                    if grp.get("cancelled"):
                        raise RuntimeError("design group cancelled")
                _ptime.sleep(1.5)
                sreq = urllib.request.Request(
                    f"{CURATOR_BASE}/generate-manim-status?job={job_id}",
                    method="GET")
                try:
                    with urllib.request.urlopen(sreq, timeout=30) as sr:
                        st = json.loads(sr.read().decode("utf-8"))
                except Exception:
                    continue
                if not isinstance(st, dict) or st.get("success") is False:
                    continue
                with H2_DESIGN_LOCK:
                    try:
                        raw_p = int(st.get("progress", job.get("progress", 0)) or 0)
                        job["progress"] = min(78, max(12, int(raw_p * 0.78)))
                    except Exception:
                        pass
                    job["stage"] = str(st.get("stage", job.get("stage", "")))
                if st.get("state") == "done":
                    final = st.get("detail") or {}
                    break
                if st.get("state") == "failed":
                    raise RuntimeError(str(st.get("error", "curator job failed"))[:500])
            else:
                raise RuntimeError("curator job stalled (>45min): abandoned")
            if final is None:
                raise RuntimeError("curator job ended without detail")
            if isinstance(final, dict) and final.get("success") is False:
                raise RuntimeError(str(final.get("error", "curator refused"))[:500])
            _h2_verify_manim_video_landed(grp["ep"], job["clip"])
            # Part A (Spec H2 XXVII): Manim is ready -> automatically transition to "merging"
            merge_info = _h2_merge_clip_after_manim(grp["ep"], job["clip"], job=job)
            if isinstance(final, dict):
                final = dict(final)
                final["merge"] = merge_info
            with H2_DESIGN_LOCK:
                job["status"] = "done"
                job["detail"] = final
        except Exception as e:
            with H2_DESIGN_LOCK:
                job["status"] = "failed"
                job["error"] = str(e)[:500]
    with H2_DESIGN_LOCK:
        grp["finished"] = True




def _h2_design_stale_report(grp):
    """Master-stale report for a finished design group (read-only).

    The master is NEVER re-assembled here: design completion only reports
    that the master is stale and a manual re-assemble (Patch / re-assemble
    path) plus re-gate is needed before any push. The push stays manual.
    """
    out = {"design_reports": [], "changed_clips": [], "master_stale": False,
           "reassemble_note": ""}
    try:
        if not grp or not grp.get("finished"):
            return out
        ep = str(grp.get("ep", H2_EPISODE))
        master = _h2_composite_master(ep)
        master_mtime = None
        if master is not None:
            try:
                master_mtime = master.stat().st_mtime
            except Exception:
                master_mtime = None
        for job in grp.get("jobs", []):
            det = job.get("detail") or {}
            for rep in det.get("reports") or (det.get("design") or {}).get("reports") or []:
                out["design_reports"].append({"clip": job.get("clip"), "report": rep})
            if job.get("status") != "done":
                continue
            _seg_art = DDMA_DIR / "clips" / f"{ep}-{job.get('clip')}-segment.mp4"
            _local_art = DDMA_DIR / "clips" / ((str(ep) + "-") + (str(job.get("clip")) + "-manim.mp4"))
            try:
                _seg_ok = _seg_art.exists() and _seg_art.stat().st_size > 0
            except Exception:
                _seg_ok = False
            try:
                _local_ok = _local_art.exists()
            except Exception:
                _local_ok = False
            art = _seg_art if _seg_ok else (_local_art if _local_ok else find_clip_media(ep, job.get("clip")))
            try:
                art_mtime = art.stat().st_mtime if art is not None else None
            except Exception:
                art_mtime = None
            if art_mtime is not None and (master_mtime is None or art_mtime > master_mtime):
                out["changed_clips"].append(job.get("clip"))
        if out["changed_clips"] or (grp.get("jobs") and all(
                j.get("status") == "done" for j in grp.get("jobs", [])) and master_mtime is None):
            out["master_stale"] = True
            out["reassemble_note"] = ("Master is stale: clips " + ",".join(
                str(c) for c in out["changed_clips"]) + " have fresh Manim / merged segments. Re-assemble manually "
                "(Assemble Master / Patch path), re-gate, then push manually. Nothing was auto-assembled or pushed.")
    except Exception:
        pass
    return out


def _h2_patch_clip(ep, clip_num):
    """Manual-trigger H2 segment re-stitch for one clip of episode <ep>.

    Rebuilds ONLY that clip composite segment into the canonical per-clip
    segment path (fresh Manim infographic + Mosaic run + strip + karaoke,
    per Spec H2 XXVII Part A) and splices it into the <ep> master behind a
    duration gate. No auto-assemble: runs only on the manual Patch trigger.
    Returns (ok, message_or_error). Missing inputs are a reported refusal,
    never a substitution (never another episode's files).
    """
    try:
        n = int(clip_num)
    except (TypeError, ValueError):
        return False, "bad clip_num"
    try:
        import spec_h2_composite_assembler as _h2a
        ep = str(ep)
        clips = _h2_load_episode_plan_clips(ep)
        t_clip = next((c for c in clips if str(c.get("num")) == str(n)), None)
        if t_clip is None:
            return False, "clip " + str(n) + " not in episode_" + ep + " plan (refused, never substituted)"
        try:
            _pre_patch = _h2a.inspect_clip_merge_readiness(
                ep, t_clip, DDMA_DIR, DD_HUB_ROOT)
            _old_seg = _pre_patch.get("segment_duration")
            _old_seg_dur = float(_old_seg) if _old_seg else None
        except Exception:
            _old_seg_dur = None
        merge_res = _h2a.merge_clip_segment(
            ep=ep,
            clip=t_clip,
            total_clips=len(clips),
            ddma_dir=DDMA_DIR,
            dd_hub_root=DD_HUB_ROOT,
            require_mosaic_run=True,
        )
        seg = Path(merge_res["segment_path"])
        dur = float(merge_res["duration"])
        _h2_record_merge_outcome(
            ep, n,
            status="merged",
            merge_state="merged",
            progress=100,
            stage="merged",
            segment_path=str(seg),
            segment_duration=dur,
            error="",
        )
        # Issues 190-191: splice-free Patch. The patched clip's freshly
        # merged segment replaces that clip in the ordered per-clip segment
        # list; the master is rebuilt with the same stream-copy concat
        # Assemble Master uses -- no head/tail re-encode (a Part 0 patch
        # used to re-encode nearly the whole movie). ALL plan clips are
        # included (hidden or not): Patch preserves the master, it never
        # drops content the way Assemble's hide-skip does.
        master = _h2_composite_master(ep)
        if master is None or not master.exists():
            return False, ep + " master missing (refused)"
        m_dur = _h2_probe_duration(master)
        parts = []
        missing = []
        for c in clips:
            cn = int(c.get("num", -1))
            if cn == n:
                parts.append(str(seg))
                continue
            info = _h2a.inspect_clip_merge_readiness(
                ep, c, DDMA_DIR, DD_HUB_ROOT)
            sp = info.get("segment_path")
            try:
                ok_sp = bool(info.get("has_segment") and sp
                             and Path(str(sp)).exists())
            except Exception:
                ok_sp = False
            if not ok_sp:
                missing.append(cn)
            else:
                parts.append(str(sp))
        if missing:
            return False, ("patch refused: Part %s merged, but %s ha%s no "
                           "merged segment -- merge first (%s)") % (
                n,
                ", ".join("Part %d" % m for m in sorted(missing)),
                "s" if len(missing) == 1 else "ve",
                "; ".join("Part %d" % m for m in sorted(missing)))
        work = DDMA_DIR / "scratch" / (ep + "-patch")
        work.mkdir(parents=True, exist_ok=True)
        lst = work / ("splice_" + str(n) + ".txt")
        norm_parts = [str(Path(p).resolve()).replace("\\", "/") for p in parts]
        _h2a.write_concat_list(norm_parts, str(lst))
        # Issue 191: the new master is written to a temp file IN THE
        # DESTINATION directory (same drive as the master), verified, then
        # atomically replaced within that directory. os.replace across
        # C:->G: raises WinError 17 on Windows, so the old path (concat to
        # local scratch + replace onto the hub master) is gone.
        dest_dir = master.parent
        tmp_new = dest_dir / (master.name + ".part.mp4")
        try:
            if tmp_new.exists():
                tmp_new.unlink()
        except OSError:
            pass
        rc = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(tmp_new)], capture_output=True, text=True, cwd=str(work))
        if rc.returncode != 0 or not tmp_new.exists() or tmp_new.stat().st_size <= 0:
            try:
                if tmp_new.exists():
                    tmp_new.unlink()
            except OSError:
                pass
            return False, "concat failed: " + (rc.stderr or rc.stdout)[-500:]
        new_dur = _h2_probe_duration(tmp_new)
        # Issue 195: the rebuilt master may INTENTIONALLY differ (a
        # stripped sting shortens it). Expect old master - old segment +
        # new segment; only refuse a deviation from THAT. Falls back to
        # the legacy same-duration gate when the old segment is unknown.
        try:
            _exp_new = _h2a.patch_expected_master_duration(
                m_dur, _old_seg_dur, dur)
            _gate_ok = (new_dur is not None and _exp_new is not None
                        and abs(float(new_dur) - float(_exp_new)) <= 0.10)
            if _exp_new is None:
                _gate_ok = (new_dur is not None and m_dur is not None
                            and abs(float(new_dur) - float(m_dur)) <= 0.10)
        except Exception:
            _gate_ok, _exp_new = False, None
        if not _gate_ok:
            try:
                tmp_new.unlink()
            except OSError:
                pass
            if _exp_new is not None:
                return False, ("duration gate failed (master %.3f, rebuilt %.3f, "
                                "expected %.3f after Part %d %.2fs -> %.2fs; refused)"
                                % (m_dur or -1, new_dur or -1, _exp_new, n,
                                   _old_seg_dur or -1, dur or -1))
            return False, "duration gate failed (master %.3f, rebuilt %.3f; refused)" % (m_dur or -1, new_dur or -1)
        try:
            os.replace(str(tmp_new), str(master))
        except Exception as e:
            try:
                if tmp_new.exists():
                    tmp_new.unlink()
            except OSError:
                pass
            return False, "patch finalize failed (old master intact): " + str(e)[:200]
        return True, "Part " + str(n) + " patched into ep " + ep + " master."
    except Exception as e:
        return False, "patch failed: " + str(e)[:300]
def rewrite_beat_urls(ch_data):
    """Point per-beat preview URLs at this server (engine emits cockpit paths)."""
    try:
        for b in ch_data.get("beats", []):
            u = b.get("beat_video_url", "")
            if "/api/podcast/beat_video" in u:
                b["beat_video_url"] = u.replace("/api/podcast/beat_video",
                                                "/api/beats/beat_video")
    except Exception:
        pass
    return ch_data


def find_master_video(clean_id):
    """Locate the longform master MP4, hub-first. Returns Path or None."""
    candidates = [
        p for p in (
            _hub_path("video", f"podcast_{clean_id}.mp4"),
            DDMA_DIR / "clips" / f"{clean_id}-longform-master.mp4",
        ) if p is not None
    ]
    for c in candidates:
        try:
            if c.exists():
                return c
        except Exception:
            pass
    return None


def find_clip_media(clean_id, clip_num):
    """Locate clip-level MP4 or audio segment for middle-pane Clip playback (D3 / Spec H2 XXVII A4).

    Prefers the merged 1920x1080 composite segment ({ep}-{c}-segment.mp4) when
    present so 'Play Clip' in the top player serves the merged composite
    (Manim left, Mosaic right, strip, no footer) as soon as the per-clip merge
    finishes.

    Issue 179 (hub-first segment provenance):
    - Prefer a sidecar-verified hub segment authored from `-infographic.mp4`
      over a stale, sidecar-less, or vertical-fallback local cache segment
      (never pick by mtime alone).
    - On a cold clone (no local `-infographic.mp4`, hub `manims/{ep}-{c}.mp4`
      present), do not serve an unverified sidecar-less local segment; serve
      the hub Manim read-only until an explicit merge builds a verified segment.
    - When no composite segment exists, include hub `manims/{ep}-{c}.mp4`
      before Mosaic-only shorts so Beats always shows the Manim render
      read-only when it exists (Issue 175).
    """
    c = int(clip_num)
    local_seg = DDMA_DIR / "clips" / f"{clean_id}-{c}-segment.mp4"
    hub_seg = _hub_path("episodes", clean_id, f"{clean_id}-{c}-segment.mp4")

    def _exists_nonempty(p):
        try:
            return bool(p is not None and p.exists() and p.stat().st_size > 0)
        except Exception:
            return False

    def _valid_sidecar(seg_p, sc_p):
        if not (_exists_nonempty(seg_p) and sc_p is not None and sc_p.exists()):
            return None
        try:
            data = json.loads(sc_p.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            if seg_p.stat().st_size != int(data.get("segment_size", -1)):
                return None
            return data
        except Exception:
            return None

    local_exists = _exists_nonempty(local_seg)
    hub_exists = _exists_nonempty(hub_seg)
    local_sc = _valid_sidecar(local_seg, DDMA_DIR / "clips" / f"{clean_id}-{c}-segment.json") if local_exists else None
    hub_sc = _valid_sidecar(hub_seg, _hub_path("episodes", clean_id, f"{clean_id}-{c}-segment.json")) if hub_exists else None

    try:
        import spec_h2_composite_assembler as _h2a
    except Exception:
        _h2a = None

    hub_manim_slot = _hub_path("manims", f"{clean_id}-{c}.mp4")
    if _h2a is not None:
        if local_sc is not None and _h2a._is_stale_vertical_sidecar(local_sc, hub_manim_slot if _exists_nonempty(hub_manim_slot) else None):
            local_sc = None
        if hub_sc is not None and _h2a._is_stale_vertical_sidecar(hub_sc, hub_manim_slot if _exists_nonempty(hub_manim_slot) else None):
            hub_sc = None

    local_infographic_sc = bool(local_sc and str((local_sc.get("inputs") or {}).get("manim_name") or "").endswith("-infographic.mp4"))
    hub_infographic_sc = bool(hub_sc and str((hub_sc.get("inputs") or {}).get("manim_name") or "").endswith("-infographic.mp4"))

    if hub_infographic_sc and not local_infographic_sc:
        return hub_seg
    if local_sc is not None:
        return local_seg
    if hub_sc is not None:
        return hub_seg
    if hub_exists:
        # Legacy sidecar-less hub segment: serve only if composite geometry is
        # verified intact (1920x1080 + black lower frame + clean gutter),
        # never serving a displaced vertical-overlay segment.
        if _h2a is not None:
            ok_geom, _ = _h2a._verify_composite_segment_geometry(hub_seg)
            if ok_geom:
                return hub_seg
        else:
            return hub_seg
    if local_exists:
        local_info = DDMA_DIR / "clips" / f"{clean_id}-{c}-infographic.mp4"
        if not _exists_nonempty(local_info) and _exists_nonempty(hub_manim_slot):
            # Sidecar-less local segment on a cold clone: fall through to hub Manim
            # rather than serving an unverified/potentially displaced local cache file.
            pass
        else:
            return local_seg

    candidates = [
        p for p in (
            _hub_path("episodes", clean_id, f"{clean_id}-{c}-manim.mp4"),
            _hub_path("episodes", clean_id, f"{clean_id}-{c}-infographic.mp4"),
            _hub_path("manims", f"{clean_id}-{c}.mp4"),
            _hub_path("episodes", clean_id, f"{clean_id}-{c}-mosaic.mp4"),
            _hub_path("episodes", clean_id, f"{clean_id}-{c}.mp4"),
            DDMA_DIR / "clips" / f"{clean_id}-{c}-manim.mp4",
            DDMA_DIR / "clips" / f"{clean_id}-{c}-infographic.mp4",
            DDMA_DIR / "clips" / f"{clean_id}-{c}-mosaic.mp4",
            DDMA_DIR / "clips" / f"{clean_id}-{c}.mp4",
            _hub_path("episodes", clean_id, f"clip_{c}.mp3"),
            DDMA_DIR / "clips" / f"clip_{c}.mp3",
        ) if p is not None
    ]
    for p in candidates:
        if _exists_nonempty(p):
            return p
    return None


def find_manim_clip_media(clean_id, clip_num):
    """Manim-only lookup for the Manim panel video player.

    Resolves ONLY *-manim.mp4 and *-infographic.mp4 and NEVER falls back
    to Mosaic or plain compiled shorts. Prefers the freshest local render
    in DDMA_DIR/clips (picking the newest mtime when both -manim.mp4 and
    -infographic.mp4 exist, with -manim.mp4 breaking ties), then falls
    back to DD_HUB_ROOT/episodes/{ep}/, then to the hub manims/ slot
    (hub manims/{ep}-{c}.mp4 holds the same -manim.mp4 bytes the compile
    syncs there). Read-only: never triggers a render.
    """
    c = int(clip_num)
    for group in (
        (
            DDMA_DIR / "clips" / f"{clean_id}-{c}-manim.mp4",
            DDMA_DIR / "clips" / f"{clean_id}-{c}-infographic.mp4",
        ),
        tuple(
            p for p in (
                _hub_path("episodes", clean_id, f"{clean_id}-{c}-manim.mp4"),
                _hub_path("episodes", clean_id, f"{clean_id}-{c}-infographic.mp4"),
            ) if p is not None
        ),
        tuple(
            p for p in (
                _hub_path("manims", f"{clean_id}-{c}.mp4"),
            ) if p is not None
        ),
    ):
        existing = []
        for idx, p in enumerate(group):
            try:
                if p.exists() and p.stat().st_size > 0:
                    existing.append((round(p.stat().st_mtime, 3), -idx, p))
            except Exception:
                pass
        if existing:
            existing.sort(key=lambda item: (item[0], item[1]), reverse=True)
            return existing[0][2]
    return None


def clean_ep(raw, default="248"):
    return str(raw or default).replace(".md", "").lstrip("_") or default


class BeatsHandler(http.server.BaseHTTPRequestHandler):
    server_version = "BeatsStudio/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write(f"[beats] {self.address_string()} {fmt % args}\n")

    def send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def serve_file(self, path, mime="text/html"):
        try:
            data = Path(path).read_bytes()
        except Exception:
            self.send_error(404, "Not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def serve_media_file(self, file_path: Path):
        """Streams media files with HTTP Range support (ported from ingest server)."""
        try:
            file_size = file_path.stat().st_size
            ext = file_path.suffix.lower()
            mime_type = ("video/mp4" if ext == ".mp4" else "audio/mpeg" if ext == ".mp3"
                         else "application/octet-stream")
            range_header = self.headers.get("Range")
            if range_header and range_header.startswith("bytes="):
                bytes_range = range_header[6:].split("-")
                start = int(bytes_range[0]) if bytes_range[0] else 0
                end = int(bytes_range[1]) if len(bytes_range) > 1 and bytes_range[1] else file_size - 1
                end = min(end, file_size - 1)
                length = end - start + 1
                self.send_response(206)
                self.send_header("Content-Type", mime_type)
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                with open(file_path, "rb") as f:
                    f.seek(start)
                    self.wfile.write(f.read(length))
            else:
                self.send_response(200)
                self.send_header("Content-Type", mime_type)
                self.send_header("Content-Length", str(file_size))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                with open(file_path, "rb") as f:
                    while True:
                        chunk = f.read(1024 * 256)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self.send_error(500, str(e))

    # ---------- GET ----------
    STATIC_WHITELIST = {
        "/workspace-link.js": ("workspace-link.js", "application/javascript"),
        "/shared-settings.js": ("shared-settings.js", "application/javascript"),
    }

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        params = urllib.parse.parse_qs(url.query)

        if path in ("/", "/beats.html"):
            self.serve_file(DDMA_DIR / "beats.html")
            return

        if path in self.STATIC_WHITELIST:
            fname, mime = self.STATIC_WHITELIST[path]
            self.serve_file(DDMA_DIR / fname, mime=mime)
            return

        if path == "/api/settings":
            hub_root = DD_HUB_ROOT if _hub_configured() else None
            vault_file = (hub_root / "vault" / "settings.json"
                          if hub_root is not None else None)
            local_file = DDMA_DIR / "settings.json"
            settings_data = {}
            for p in (local_file, vault_file):
                if p is not None and p.exists():
                    try:
                        settings_data.update(json.loads(p.read_text(encoding="utf-8")))
                    except Exception:
                        pass
            self.send_json(settings_data)
            return

        if path == "/api/beats/episodes":
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                self.send_json({"episodes": archetype_studio.list_workspace_episodes()})
            except Exception as e:
                self.send_json({"episodes": [], "error": str(e)}, status=500)
            return

        if path == "/api/beats/header_status":
            # Issue 291 Slice A: shared header strip, one derivation.
            ep = clean_ep(params.get("ep", ["248"])[0])
            try:
                import header_status as _hs
                st = _hs.episode_header_status(
                    DDMA_DIR.parent, ep,
                    hub_root=str(DD_HUB_ROOT) if _hub_configured() else None)
                self.send_json(st)
            except Exception as e:
                self.send_json({"ok": False, "episode": ep,
                                "error": str(e)}, status=500)
            return

        if path == "/api/beats/index":
            ep = clean_ep(params.get("ep", ["248"])[0])
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                idx = archetype_studio.get_longform_timeline_index(ep)
                master = find_master_video(ep)
                idx["has_video"] = bool(master)
                idx["video_url"] = f"/api/beats/video?ep={ep}" if master else ""
                idx["hub_configured"] = _hub_configured()
                idx["hub_root"] = str(DD_HUB_ROOT) if _hub_configured() else ""
                try:
                    idx.update(_hub_provenance())
                except Exception:
                    pass
                self.send_json(idx)
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)
            return

        if path == "/api/beats/video":
            ep = clean_ep(params.get("ep", ["248"])[0])
            master = find_master_video(ep)
            if master:
                self.serve_media_file(master)
            else:
                self.send_error(404, f"Longform master MP4 not found for episode {ep}")
            return

        if path == "/api/beats/vertical_video":
            # Issue 269: serve the per-clip 1080x1920 vertical composite
            # (hub-first, never a substitute: 404 names the missing file).
            import spec_h2_composite_assembler as _h2a_vv
            ep = clean_ep(params.get("ep", ["248"])[0])
            try:
                clip_num = int(params.get("clip_num", ["1"])[0])
            except ValueError:
                self.send_error(400, "bad clip_num")
                return
            vert = _h2a_vv.resolve_existing_clip_vertical_path(
                DDMA_DIR, ep, clip_num, DD_HUB_ROOT)
            if vert:
                self.serve_media_file(vert)
            else:
                self.send_error(404, f"Vertical composite not found for episode {ep} clip {clip_num} (run Design + Render + Merge first)")
            return

        if path == "/api/beats/clip_media":
            ep = clean_ep(params.get("ep", ["248"])[0])
            try:
                clip_num = int(params.get("clip_num", ["1"])[0])
            except ValueError:
                self.send_error(400, "bad clip_num")
                return
            source = str(params.get("source", [""])[0] or "").strip().lower()
            clip_p = (find_manim_clip_media(ep, clip_num)
                      if source == "manim" else find_clip_media(ep, clip_num))
            if clip_p:
                self.serve_media_file(clip_p)
            else:
                self.send_error(404, f"Clip media not found for ep {ep} clip {clip_num}")
            return

        if path == "/api/beats/personal/list":
            q = params.get("q", [""])[0]
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                self.send_json({"beats": archetype_studio.list_personal_beats(q)})
            except Exception as e:
                self.send_json({"beats": [], "error": str(e)}, status=500)
            return

        if path == "/api/beats/beats":
            ep = clean_ep(params.get("ep", ["248"])[0])
            try:
                clip_num = int(params.get("clip_num", ["1"])[0])
            except ValueError:
                self.send_json({"error": "bad clip_num"}, status=400)
                return
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                self.send_json(rewrite_beat_urls(
                    archetype_studio.get_longform_chapter_beats(ep, clip_num)))
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)
            return

        if path == "/api/beats/design_prompt":
            # Read-only configurator helper: returns the episode equation
            # catalog (with TeX), the deterministic default choice (no design
            # call, no render), the stored design if a storyboard exists, and
            # the composed effective prompt.
            ep = clean_ep(params.get("ep", [""])[0] or H2_EPISODE)
            try:
                clip_num = int(params.get("clip_num", ["1"])[0])
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"},
                               status=400)
                return
            try:
                import manim_fresh_design as _fresh
                clips = _h2_load_episode_plan_clips(ep)
                clip = next((c for c in clips if int(c.get("num")) == clip_num), {}) or {}
                transcript = _h2_clip_transcript(clip)
                if not transcript:
                    import spec_h2_composite_assembler as _h2a_dp
                    transcript = _h2a_dp.resolve_clip_text(
                        clip, ep=ep, ddma_dir=DDMA_DIR, dd_hub_root=DD_HUB_ROOT)
                title = str(clip.get("title") or f"Part {clip_num}").strip()
                body_dur = float(clip.get("audio_duration") or clip.get("duration") or 120.0)
                hook = _fresh.hook_sentence(transcript)
                try:
                    catalog = _fresh.fetch_episode_equations(ep)
                except Exception:
                    catalog = []
                sb_dir = DDMA_DIR / "projects" / ("episode_" + str(ep)) / "storyboards"
                prior = {}
                if sb_dir.exists():
                    for fn in sb_dir.iterdir():
                        if not (fn.name.startswith("clip_") and fn.name.endswith("_storyboard.json")):
                            continue
                        try:
                            n = fn.name[len("clip_"):-len("_storyboard.json")]
                            if str(n) == str(clip_num):
                                continue
                            d = json.loads(fn.read_text(encoding="utf-8")).get("design") or {}
                            if d.get("equation_norm"):
                                prior[str(n)] = d["equation_norm"]
                        except Exception:
                            pass
                sb_path = sb_dir / f"clip_{clip_num}_storyboard.json"
                has_storyboard = sb_path.exists()
                stored_design = None
                if has_storyboard:
                    try:
                        stored_design = json.loads(sb_path.read_text(encoding="utf-8")).get("design") or {}
                    except Exception:
                        stored_design = None
                det_choice = _fresh._deterministic_choice(
                    transcript, title, hook, catalog, prior, directive=None)
                det_kind = "formula" if det_choice.get("kind") == "equation" else str(det_choice.get("kind") or "anchor")
                det_eq_ref = det_choice.get("equation_ref") if det_kind == "formula" else (0 if catalog else None)
                det_label = det_choice.get("anchor_label") or _fresh._normalize_anchor_label(None, title)
                det_diag_text = _fresh.default_diagram_stage_text(transcript, title)
                try:
                    links_map = _fresh.fetch_episode_dissemination_links(ep, hub_root=str(DD_HUB_ROOT))
                except Exception:
                    links_map = {"web": f"https://deepdive.shutri.com/{ep}.html", "spotify": "", "apple_podcasts": "", "fountain": "", "youtube_music": "", "has_podcast_urls": False}
                det_link_platform = "spotify" if links_map.get("spotify") else "web"

                # Resolve active defaults from stored_design if present, else deterministic pick
                if stored_design:
                    cur_kind = str(stored_design.get("kind") or det_kind).lower()
                    if cur_kind not in ("formula", "anchor", "diagram", "links", "toc"):
                        cur_kind = det_kind
                    cur_toc_items = list(stored_design.get("toc_items") or [])
                    cur_toc_title = str(stored_design.get("toc_title") or "").strip()
                    cur_eq_ref = stored_design.get("equation_ref")
                    if cur_eq_ref is None and stored_design.get("equation_norm"):
                        for idx, c in enumerate(catalog):
                            if c.get("norm") == stored_design.get("equation_norm"):
                                cur_eq_ref = idx
                                break
                    if cur_eq_ref is None and catalog:
                        cur_eq_ref = 0
                    cur_diag = str(stored_design.get("diagram") or "numberline").lower()
                    if cur_diag not in _fresh.DIAGRAM_KINDS:
                        cur_diag = "numberline"
                    cur_diag_text = str(stored_design.get("diagram_text") or "").strip() or det_diag_text
                    anc = stored_design.get("anchor") or {}
                    cur_label = anc.get("label") or det_label
                    cur_hook = anc.get("hook") or hook
                    cur_link_platform = str(stored_design.get("link_platform") or det_link_platform).lower()
                    if cur_link_platform not in _fresh.LINK_PLATFORMS:
                        cur_link_platform = det_link_platform
                    cur_dir = str(stored_design.get("directive") or "")
                    cur_po = str(stored_design.get("prompt_override") or "")
                else:
                    cur_kind = det_kind
                    cur_eq_ref = det_eq_ref
                    cur_diag = "numberline"
                    cur_diag_text = det_diag_text
                    cur_label = det_label
                    cur_hook = hook
                    cur_link_platform = det_link_platform
                    cur_dir = ""
                    cur_po = ""
                    cur_toc_items = []
                    cur_toc_title = ""

                # Allow query overrides when the client asks to re-compose for current UI state
                q_kind = params.get("kind", [None])[0]
                q_eq = params.get("equation_ref", [None])[0]
                q_diag = params.get("diagram", [None])[0]
                q_diag_text = params.get("diagram_text", [None])[0]
                q_lab = params.get("anchor_label", [None])[0]
                q_hook = params.get("anchor_hook", [None])[0]
                q_link_platform = params.get("link_platform", [None])[0]
                q_dir = params.get("directive", [None])[0]
                eff_kind = str(q_kind).strip().lower() if q_kind else cur_kind
                eff_eq = q_eq if (q_eq is not None and str(q_eq) != "") else cur_eq_ref
                eff_diag = str(q_diag).strip().lower() if q_diag else cur_diag
                if eff_diag not in _fresh.DIAGRAM_KINDS:
                    eff_diag = (cur_diag if cur_diag in _fresh.DIAGRAM_KINDS
                                else "groundzero")
                eff_diag_text = str(q_diag_text).strip() if q_diag_text is not None else (
                    str((stored_design or {}).get("diagram_text") or "").strip())
                eff_lab = str(q_lab).strip() if q_lab is not None else cur_label
                eff_hook = str(q_hook).strip() if q_hook is not None else cur_hook
                eff_link_platform = str(q_link_platform).strip().lower() if q_link_platform else cur_link_platform
                eff_dir = str(q_dir).strip() if q_dir is not None else cur_dir
                eff_toc_items = list(cur_toc_items or [])
                eff_toc_title = str(cur_toc_title or "").strip()
                suggested_toc = None
                if str((params.get('toc_suggest', [''])[0] or '')).strip() == '1':
                    # Issue 204: TOC suggestions are the transcript keyword
                    # map (curator derives them from caption word timings).
                    # Never from transcript fragments, never from OCR.
                    _sug_items, _sug_err = [], None
                    try:
                        _kw_req = urllib.request.Request(
                            "%s/suggest-toc-keywords?id=episode_%s&num=%s"
                            % (CURATOR_BASE, ep, clip_num), method="GET")
                        try:
                            with urllib.request.urlopen(_kw_req, timeout=180) as _or:
                                _ocr_res = json.loads(_or.read().decode("utf-8"))
                        except Exception as _he2:
                            # Issue 203: keep the curator's reason for the box hint.
                            if hasattr(_he2, "read") and hasattr(_he2, "code"):
                                _detail2 = _curator_error_detail(_he2)
                                if _detail2:
                                    _ocr_res = {"success": False, "error": _detail2}
                                else:
                                    raise
                            else:
                                raise
                        if isinstance(_ocr_res, dict) and _ocr_res.get("success"):
                            _sug_items = [str(_t or "")
                                          for _t in (_ocr_res.get("items") or [])]
                            _sug_items = [t for t in _sug_items if t.strip()]
                        else:
                            _sug_err = str((_ocr_res or {}).get("error", "extraction refused"))[:300]
                    except Exception as _e:
                        _sug_err = str(_e)[:300]
                    suggested_toc = {'title': title, 'items': list(_sug_items or [])}
                    if _sug_err and not _sug_items:
                        suggested_toc['error'] = _sug_err

                composed = _fresh.compose_design_prompt(
                    transcript, title, body_dur, catalog,
                    prior_equations=prior, hook=eff_hook or hook,
                    directive=eff_dir or None, kind=eff_kind,
                    equation_ref=eff_eq, diagram=eff_diag,
                    diagram_text=eff_diag_text or None,
                    anchor_label=eff_lab, anchor_hook=eff_hook,
                    link_platform=eff_link_platform,
                    toc_items=eff_toc_items,
                    toc_title=eff_toc_title or None,
                    link_url=links_map.get(eff_link_platform) or links_map.get("web"),
                    ep_num=ep)
                try:
                    _manim_found = find_manim_clip_media(ep, clip_num)
                except Exception:
                    _manim_found = None
                self.send_json({
                    "success": True, "ep": ep, "clip_num": clip_num,
                    "title": title, "transcript": transcript,
                    "body_duration": body_dur, "hook": hook,
                    "default_diagram_text": det_diag_text,
                    "catalog": catalog, "prior_equations": prior,
                    "links": links_map,
                    "has_storyboard": has_storyboard,
                    "stored_design": stored_design,
                    "has_manim_artifact": bool(_manim_found),
                    "manim_artifact_name": (_manim_found.name if _manim_found else ""),
                    "defaults": {
                        "kind": cur_kind,
                        "equation_ref": cur_eq_ref,
                        "diagram": cur_diag,
                        "diagram_text": cur_diag_text,
                        "anchor_label": cur_label,
                        "anchor_hook": cur_hook,
                        "link_platform": cur_link_platform,
                        "directive": cur_dir,
                        "prompt_override": cur_po,
                        "toc_items": cur_toc_items,
                        "toc_title": cur_toc_title,
                    },
                    "composed_prompt": composed,
                    "suggested_toc": suggested_toc,
                })
            except Exception as e:
                self.send_json({"success": False, "error": str(e)}, status=500)
            return

        if path == "/api/beats/storyboard":
            # Read-only: H2 clip storyboard for the Manim panel (design
            # source of truth: title / equation-or-anchor / scenes).
            # No runs, no writes, no substitutions. Serves any episode.
            ep = clean_ep(params.get("ep", [""])[0] or H2_EPISODE)
            try:
                clip_num = int(params.get("clip_num", ["1"])[0])
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"},
                               status=400)
                return
            sb_path = (DDMA_DIR / "projects" / ("episode_" + str(ep)) / "storyboards"
                       / f"clip_{clip_num}_storyboard.json")
            try:
                storyboard = json.loads(sb_path.read_text(encoding="utf-8"))
                has_storyboard = True
            except FileNotFoundError:
                # No local design -- but a hub Manim render may still exist
                # (Cutroom-synced manims/ slot). Report, don't 404: the panel
                # shows the existing render with design-unavailable stated.
                storyboard = None
                has_storyboard = False
            except Exception as e:
                self.send_json({"success": False, "error": str(e)}, status=500)
                return
            # Patch-gate inputs (read-only file times for the stored-state
            # gate: designed-but-unpatched <=> artifact newer than master).
            art_mtime = None
            master_mtime = None
            segment_mtime = None
            merge_status = None
            active_design_group = None
            try:
                _mtimes = []
                _art_cands = (
                    DDMA_DIR / "clips" / f"{ep}-{clip_num}-infographic.mp4",
                    DDMA_DIR / "clips" / f"{ep}-{clip_num}-manim.mp4",
                    _hub_path("episodes", str(ep), f"{ep}-{clip_num}-infographic.mp4"),
                    _hub_path("episodes", str(ep), f"{ep}-{clip_num}-manim.mp4"),
                    _hub_path("manims", f"{ep}-{clip_num}.mp4"),
                )
                for _art in tuple(p for p in _art_cands if p is not None):
                    if _art.exists() and _art.stat().st_size > 0:
                        _mtimes.append(_art.stat().st_mtime)
                if _mtimes:
                    art_mtime = max(_mtimes)
                _master = _h2_composite_master(ep)
                if _master is not None and _master.exists():
                    master_mtime = _master.stat().st_mtime
                import spec_h2_composite_assembler as _h2a
                _clips = _h2_load_episode_plan_clips(ep)
                _t_clip = next((c for c in _clips if int(c.get("num", -1)) == int(clip_num)), {}) or {"num": clip_num}
                readiness = _h2a.inspect_clip_merge_readiness(ep, _t_clip, DDMA_DIR, DD_HUB_ROOT)
                segment_mtime = readiness.get("segment_mtime")
                with H2_DESIGN_LOCK:
                    for _gid, _grp in reversed(list(H2_DESIGN_GROUPS.items())):
                        if str(_grp.get("ep")) == str(ep) and not _grp.get("finished"):
                            if any(int(_j.get("clip", -1)) == int(clip_num)
                                   and _j.get("status") not in ("done", "failed")
                                   for _j in _grp.get("jobs", [])):
                                active_design_group = _gid
                                break
                _last_outcome = _h2_get_merge_outcome(ep, clip_num)
                with H2_CLIP_MERGE_LOCK:
                    _is_merging = (str(ep), int(clip_num)) in H2_CLIP_MERGE_ACTIVE
                _m_state = readiness.get("merge_state", "unknown")
                _m_reason = readiness.get("reason", "")
                _m_err = None
                if active_design_group or _is_merging:
                    _m_state = "merging"
                    _m_reason = "merging composite segment"
                elif _m_state == "needs_merge":
                    # Hub-first Phase 0: viewing is read-only. A view never
                    # re-merges unchanged inputs; merges happen through
                    # explicit action ("Merge now" / design / retrigger
                    # flows, ?auto_merge=1) or the A5 background trigger
                    # (run landed after Manim, new inputs -- never a
                    # same-inputs retry). The same-input guard below
                    # compares content fingerprints, never mtimes.
                    _same_failed = (
                        isinstance(_last_outcome, dict)
                        and _last_outcome.get("status") == "failed"
                        and (
                            (
                                _last_outcome.get("inputs_fp")
                                and _last_outcome.get("inputs_fp") == readiness.get("inputs_fp")
                            )
                            or (
                                not _last_outcome.get("inputs_fp")
                                and not readiness.get("inputs_fp")
                                and _last_outcome.get("manim_mtime") == readiness.get("manim_mtime")
                                and _last_outcome.get("run_mtime") == readiness.get("run_mtime")
                            )
                        )
                    )
                    if _same_failed:
                        _m_state = "failed"
                        _m_err = str(_last_outcome.get("error") or "merge failed")
                        _m_reason = f"merge failed: {_m_err}"
                    elif str(params.get("auto_merge", [""])[0]) == "0":
                        pass
                    elif (str(params.get("auto_merge", ["0"])[0]) == "1"
                            or _h2_should_auto_merge(_last_outcome,
                                                     readiness)):
                        _spawned = _h2_spawn_auto_merge_if_needed(ep, clip_num)
                        if _spawned:
                            active_design_group = _spawned
                            _m_state = "merging"
                            _m_reason = "merging composite segment"
                elif isinstance(_last_outcome, dict) and _last_outcome.get("status") == "failed" and not readiness.get("has_segment"):
                    _m_err = str(_last_outcome.get("error") or "")
                merge_status = {
                    "state": _m_state,
                    "provenance": readiness.get("provenance", ""),
                    "reason": _m_reason,
                    "ready": bool(readiness.get("ready")),
                    "has_segment": bool(readiness.get("has_segment")),
                    "segment_path": readiness.get("segment_path"),
                    "segment_mtime": segment_mtime,
                    "segment_duration": readiness.get("segment_duration"),
                    "segment_bytes": _h2_file_bytes(readiness.get("segment_path")),
                "hidden": _h2a.clip_hidden_from_longform(_t_clip),
                    "sting_strip": readiness.get("sting_strip"),
                    "has_manim": bool(readiness.get("has_manim")),
                    "has_mosaic_run": bool(readiness.get("has_mosaic_run")),
                    "run_id": readiness.get("run_id"),
                    "error": _m_err,
                    "active_group": active_design_group,
                    "vertical_status": (_last_outcome or {}).get("vertical_status"),
                    "vertical_path": (_last_outcome or {}).get("vertical_path"),
                    "vertical_duration": (_last_outcome or {}).get("vertical_duration"),
                    "vertical_bytes": _h2_file_bytes((_last_outcome or {}).get("vertical_path")),
                    "vertical_message": (_last_outcome or {}).get("vertical_message"),
                    "vertical_error": (_last_outcome or {}).get("vertical_error"),
                    "vertical_toc_rendered": (_last_outcome or {}).get("vertical_toc_rendered"),
                }
            except Exception:
                pass
            self.send_json({"success": True, "ep": ep, "clip_num": clip_num,
                            "storyboard": storyboard,
                            "has_storyboard": has_storyboard,
                            "manim_artifact_mtime": art_mtime,
                            "segment_mtime": segment_mtime,
                            "master_mtime": master_mtime,
                            "active_design_group": active_design_group,
                            "merge_status": merge_status})
            return

        if path == "/api/beats/beat_video":
            ep = clean_ep(params.get("ep", ["248"])[0])
            try:
                clip_num = int(params.get("clip_num", ["1"])[0])
            except ValueError:
                self.send_error(400, "bad clip_num")
                return
            cls_name = params.get("class_name", [""])[0].strip().replace("/", "")
            import importlib
            import archetype_studio
            importlib.reload(archetype_studio)
            media_root = Path(archetype_studio._resolve_beat_mp4_path(clip_num, cls_name, ep_num=ep))
            if media_root.exists():
                self.serve_media_file(media_root)
            else:
                self.send_error(404, f"Beat preview not found: {cls_name}")
            return

        if path == "/api/beats/spec_h":
            # Spec H status snapshot: fixed frame, workflow, platform quirks.
            try:
                import spec_h_composite_longform as spec_h
                self.send_json({"spec": spec_h.SPEC_ID,
                                "frame": spec_h.composite_frame_spec(),
                                "workflow": spec_h.WORKFLOW,
                                "platform_quirks": spec_h.PLATFORM_QUIRKS,
                                "oracle": {"size": spec_h.ORACLE_SIZE,
                                           "duration_s": spec_h.ORACLE_DURATION_S}})
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)
            return

        if path == "/api/beats/composite_timeline":
            # Spec H2 s4: the longform preview timeline comes from the
            # composite master itself — probed, never the hardcoded 54:14.
            ep = clean_ep(params.get("ep", [""])[0] or H2_EPISODE)
            if _h2_refused(ep):
                self.send_json({"success": False, "ep": ep,
                                "error": _h2_refused(ep)["error"]}, status=400)
                return
            master = _h2_composite_master(ep)
            if not master:
                self.send_json({"success": True, "ep": ep, "has_video": False,
                                "video_url": "", "total_duration": None,
                                "fallback_used": False,
                                "note": "No composite master yet — assemble first "
                                        "(never the old hardcoded 54:14 index).",
                                "chapters": []})
                return
            total = _h2_probe_duration(master)
            try:
                clips = _h2_load_episode_plan_clips(ep)
            except Exception as e:
                self.send_json({"success": False,
                                "error": f"plan unreadable: {e}"}, status=500)
                return
            import spec_h2_composite_assembler as spec_h2
            chapters, cursor = [], 0.0
            for c in clips:
                dur, src = spec_h2.clip_longform_duration_explained(
                    c, ep, DDMA_DIR, DD_HUB_ROOT)
                chapters.append({"clip_num": c.get("num"),
                                 "title": c.get("title", f"Part {c.get('num')}"),
                                 "start": round(cursor, 3),
                                 "end": round(cursor + dur, 3),
                                 "duration": round(dur, 3),
                                 "source": src})
                cursor += dur
            self.send_json({"success": True, "ep": ep, "has_video": True,
                            "video_url": f"/api/beats/video?ep={ep}",
                            "total_duration": total,
                            "master": str(master),
                            "fallback_used": False,
                            "chapters": chapters})
            return

        if path == "/api/beats/design_status":
            # Spec H2 s3 / XXVII: per-clip progress; supports ?group=<id> or ?ep=<ep> (for reattachment).
            group_id = params.get("group", [""])[0]
            q_ep = clean_ep(params.get("ep", [""])[0] or H2_EPISODE) if "ep" in params else ""
            with H2_DESIGN_LOCK:
                if not group_id and q_ep:
                    for _gid, _g in reversed(list(H2_DESIGN_GROUPS.items())):
                        if str(_g.get("ep")) == str(q_ep) and not _g.get("finished"):
                            group_id = _gid
                            break
                grp = H2_DESIGN_GROUPS.get(group_id) if group_id else None
                def _job_snap(j):
                    out = {k: j[k] for k in ("clip", "status", "error",
                                            "progress", "stage",
                                            "merge_state", "segment_duration",
                                            "segment_path")
                           if k in j}
                    out["directive"] = str(j.get("directive") or "")
                    try:
                        _det = j.get("detail") or {}
                        _des = _det.get("design") or {}
                        out["directive_report"] = str(
                            _des.get("directive_report") or "")
                    except Exception:
                        out["directive_report"] = ""
                    return out
                snap = ({"ep": grp["ep"], "finished": grp["finished"],
                         "jobs": [_job_snap(j) for j in grp["jobs"]]}
                        if grp else None)
            if not snap:
                if q_ep and not params.get("group", [""])[0]:
                    self.send_json({"success": True, "active": False,
                                    "group": None, "ep": q_ep,
                                    "finished": True, "jobs": [],
                                    "exceptions": []})
                    return
                self.send_json({"success": False,
                                "error": "unknown design group"}, status=404)
                return
            stale_info = _h2_design_stale_report(grp)
            self.send_json({"success": True, "active": not bool(snap["finished"]),
                            "group": group_id, **snap,
                            "exceptions": [x for x in snap["jobs"]
                                           if x["status"] == "failed"],
                            "design_reports": stale_info["design_reports"],
                            "changed_clips": stale_info["changed_clips"],
                            "master_stale": stale_info["master_stale"],
                            "reassemble_note": stale_info["reassemble_note"]})
            return

        if path == "/api/beats/render_both_status":
            # Spec H2 XXX (Issue 268) + Issue 269: poll a Render Both group
            # (?group= or ?ep= for the latest unfinished + ?clip_num=).
            # Reattachable: the message names both output files; failures
            # name format. Lives in do_GET (Issue 269: it was unreachable
            # in do_POST).
            group_id = params.get("group", [""])[0]
            q_ep = clean_ep(params.get("ep", [""])[0] or H2_EPISODE) if "ep" in params else ""
            try:
                q_clip = int(params.get("clip_num", ["-1"])[0])
            except ValueError:
                q_clip = -1
            with H2_RENDER_LOCK:
                if not group_id and q_ep:
                    for _gid, _g in reversed(list(H2_RENDER_GROUPS.items())):
                        if str(_g.get("ep")) != str(q_ep):
                            continue
                        if q_clip >= 0 and int(_g.get("clip", -1)) != q_clip:
                            continue
                        if not _g.get("finished"):
                            group_id = _gid
                            break
                grp = H2_RENDER_GROUPS.get(group_id) if group_id else None
                snap = ({"ep": grp["ep"], "clip": grp["clip"],
                         "finished": grp["finished"],
                         "jobs": [dict(j) for j in grp["jobs"]]}
                        if grp else None)
            if not snap:
                if q_ep and not params.get("group", [""])[0]:
                    self.send_json({"success": True, "active": False,
                                    "group": None, "finished": True, "jobs": [],
                                    "exceptions": []})
                    return
                self.send_json({"success": False,
                                "error": "unknown render group"}, status=404)
                return
            self.send_json({"success": True, "active": not bool(snap["finished"]),
                            "group": group_id, **snap,
                            "exceptions": [x for x in snap["jobs"]
                                           if x["status"] == "failed"]})
            return

        if path == "/api/beats/assemble_status":
            # Spec H2 XXVII B2: async Assemble Master progress (?job=<id> or ?ep=<ep>).
            job_id = params.get("job", [""])[0]
            q_ep = clean_ep(params.get("ep", [""])[0] or H2_EPISODE) if "ep" in params else ""
            with H2_ASSEMBLE_LOCK:
                if not job_id and q_ep:
                    for _jid, _j in reversed(list(H2_ASSEMBLE_JOBS.items())):
                        if str(_j.get("ep")) == str(q_ep) and not _j.get("finished"):
                            job_id = _jid
                            break
                    if not job_id:
                        for _jid, _j in reversed(list(H2_ASSEMBLE_JOBS.items())):
                            if str(_j.get("ep")) == str(q_ep):
                                job_id = _jid
                                break
                job = dict(H2_ASSEMBLE_JOBS[job_id]) if (job_id and job_id in H2_ASSEMBLE_JOBS) else None
            if not job:
                if q_ep and not params.get("job", [""])[0]:
                    self.send_json({"success": True, "active": False,
                                    "job_id": None, "ep": q_ep,
                                    "finished": True, "status": "idle",
                                    "progress": 0, "stage": ""})
                    return
                self.send_json({"success": False,
                                "error": "unknown assemble job"}, status=404)
                return
            self.send_json({"success": True,
                            "active": not bool(job.get("finished")),
                            **job})
            return

        if path == "/api/beats/mosaic_status":
            # PURE READ — never starts a pipeline. Reports curator-side state only.
            ep = clean_ep(params.get("ep", ["248"])[0])
            try:
                clip_num = int(params.get("clip_num", ["1"])[0])
            except ValueError:
                self.send_json({"error": "bad clip_num"}, status=400)
                return
            project_id = f"episode_{ep}"
            try:
                with urllib.request.urlopen(
                        f"{CURATOR_BASE}/get-mosaic-status?id={project_id}&num={clip_num}",
                        timeout=10) as r:
                    self.send_json(json.loads(r.read().decode("utf-8")))
            except Exception as e:
                self.send_json({"status": "unknown", "error": f"curator unreachable: {e}"},
                               status=502)
            return

        self.send_error(404, "Endpoint not found")

    # ---------- POST ----------
    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        data = {}
        if length > 0:
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                data = {}

        if path == "/api/settings":
            hub_root = DD_HUB_ROOT if _hub_configured() else None
            vault_file = (hub_root / "vault" / "settings.json"
                          if hub_root is not None else None)
            local_file = DDMA_DIR / "settings.json"
            merged = {}
            for p in (local_file, vault_file):
                if p is not None and p.exists():
                    try:
                        merged.update(json.loads(p.read_text(encoding="utf-8")))
                    except Exception:
                        pass
            merged.update(data or {})
            local_file.write_text(json.dumps(merged, indent=2), encoding="utf-8")
            if hub_root is not None and hub_root.exists():
                vault_file.parent.mkdir(parents=True, exist_ok=True)
                vault_file.write_text(json.dumps(merged, indent=2), encoding="utf-8")
            self.send_json({"success": True, "settings": merged})
            return

        if path == "/api/beats/update_beat":
            ep = clean_ep(data.get("ep", "248"))
            try:
                clip_num = int(data.get("clip_num", 1))
                beat_index = int(data.get("beat_index", 1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num/beat_index"},
                               status=400)
                return
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                res = archetype_studio.update_single_scene_with_ai(
                    clip_num=clip_num,
                    beat_index=beat_index,
                    class_name=str(data.get("class_name", "")).strip(),
                    user_directive=str(data.get("user_directive", "")).strip(),
                    spoken_text=str(data.get("spoken_text", "")).strip(),
                    custom_code=data.get("custom_code"),
                    duration=float(data.get("duration", 7.5)),
                    ep_num=ep,
                )
                ch = archetype_studio.get_longform_chapter_beats(ep, clip_num)
                res["chapter_data"] = rewrite_beat_urls(ch)
                res["beat_video_url"] = (
                    f"/api/beats/beat_video?ep={ep}&clip_num={clip_num}"
                    f"&class_name={urllib.parse.quote(str(data.get('class_name', '')))}"
                    f"&t={int(time.time())}")
                self.send_json(res)
            except Exception as e:
                self.send_json({"success": False, "error": str(e)}, status=500)
            return

        if path == "/api/beats/patch":
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            try:
                clip_num = int(data.get("clip_num", 1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"}, status=400)
                return
            if str(ep) in ("249", "250"):
                if not _hub_configured():
                    self.send_json({"success": False, "error": HUB_NOT_CONFIGURED_MSG}, status=409)
                    return
                _ok, _msg = _h2_patch_clip(ep, clip_num)
                if _ok:
                    self.send_json({"success": True, "message": _msg})
                else:
                    self.send_json({"success": False, "error": _msg}, status=500)
                return
            try:
                from venv_python import resolve_python as _resolve_python
                cmd = [_resolve_python(("manim", "typer")), "render_longform_parallel.py", "--patch", str(clip_num)]
                res = subprocess.run(cmd, cwd=str(DDMA_DIR), capture_output=True,
                                     text=True, timeout=180)
                if res.returncode == 0:
                    self.send_json({"success": True,
                                    "message": f"Part {clip_num} patched into ep {ep} master."})
                else:
                    err = (res.stderr[-500:] if res.stderr else res.stdout[-500:])
                    self.send_json({"success": False, "error": f"Patch failed: {err}"},
                                   status=500)
            except Exception as ex:
                self.send_json({"success": False, "error": str(ex)}, status=500)
            return

        if path == "/api/beats/mosaic_retry":
            self.send_json(
                {"success": False,
                 "error": "Mosaic runs happen in Cutroom"},
                status=400)
            return

        if path == "/api/beats/set_engine":
            ep = clean_ep(data.get("ep", "248"))
            try:
                clip_num = int(data.get("clip_num", 1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"}, status=400)
                return
            vs = str(data.get("visual_source", "")).strip().lower()
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                res = archetype_studio.set_clip_visual_source(ep, clip_num, vs)
                self.send_json(res)
            except ValueError as ve:
                self.send_json({"success": False, "error": str(ve)}, status=400)
            except Exception as e:
                self.send_json({"success": False, "error": str(e)}, status=500)
            return

        if path == "/api/beats/manim_retrigger":
            # Production action only — never writes visual_source (Spec C §7).
            # Spec H2 XXVII Part C: shares the unified per-clip merge implementation.
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            try:
                clip_num = int(data.get("clip_num", 1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"}, status=400)
                return
            project_id = f"episode_{ep}"
            try:
                _rc = next((c for c in _h2_load_episode_plan_clips(ep) if int(c.get("num")) == int(clip_num)), {})
            except Exception:
                _rc = {}
            _re_body = {"force_regen": bool(data.get("force_regen", True)),
                          "transcript": _h2_clip_transcript(_rc) or "",
                          "title": str(_rc.get("title") or ""),
                          "directive": str(data.get("directive") or "")}
            for _sk in ("kind", "equation_ref", "diagram", "diagram_text",
                        "anchor_label", "anchor_hook", "link_platform", "prompt_override", "rerender", "toc_items","toc_title"):
                if _sk in data and data.get(_sk) is not None and (_sk == "diagram_text" or str(data.get(_sk)) != ""):
                    _re_body[_sk] = data[_sk]
            if str(data.get("kind") or "").lower() == "formula" and str(data.get("equation_ref") or "") != "":
                # Issue 199: same pre-queue renderability preflight as Design.
                try:
                    import manim_fresh_design as _fresh_pre2
                    _pre_refusal2 = _fresh_pre2.preflight_formula_choice(ep, data.get("equation_ref"))
                except Exception:
                    _pre_refusal2 = None
                if _pre_refusal2:
                    self.send_json({"success": False, "error": _pre_refusal2},
                                   status=400)
                    return
            req = urllib.request.Request(
                f"{CURATOR_BASE}/generate-manim-infographic?id={project_id}&num={clip_num}",
                data=json.dumps(_re_body).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    resp_obj = json.loads(r.read().decode("utf-8"))
                if isinstance(resp_obj, dict) and resp_obj.get("success") is not False:
                    try:
                        _merge_res = _h2_merge_clip_after_manim(ep, clip_num)
                        resp_obj["merge"] = _merge_res
                    except Exception as _me:
                        resp_obj["merge"] = {"status": "failed", "error": str(_me)}
                self.send_json(resp_obj)
            except urllib.error.HTTPError as he:
                try:
                    detail = he.read().decode("utf-8")[:500]
                except Exception:
                    detail = str(he)
                self.send_json({"success": False, "error": f"curator refused: {detail}"}, status=he.code)
            except Exception as e:
                self.send_json(
                    {"success": False, "error": f"curator unreachable on :8000 — open Cutroom first: {e}"},
                    status=502)
            return

        if path == "/api/beats/design_artifacts":
            # Spec H2 XXVII Part C: Per-clip Manim design + automatic composite
            # segment merge ONLY. Episode-wide batch fan-out is removed; any
            # request without clip_num is refused with HTTP 400.
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            refused = _h2_refused(ep)
            if refused:
                self.send_json(refused, status=400)
                return
            only = data.get("clip_num", None)
            if only is None or str(only).strip() == "":
                self.send_json(
                    {"success": False,
                     "error": ("Episode-wide Design artifacts batch is removed; "
                               "design Manim per clip and use Assemble Master")},
                    status=400)
                return
            try:
                target_clip_num = int(only)
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"},
                               status=400)
                return
            # Issue 255: same-clip designs serialize with an explicit busy
            # state; different clips proceed in parallel.
            _busy_group = _h2_clip_has_active_design(ep, target_clip_num)
            if _busy_group:
                self.send_json(
                    {"success": False,
                     "error": (f"Part {target_clip_num} design already running "
                               f"in group {_busy_group} — wait for it to finish, "
                               f"or use Merge now after it lands")},
                    status=409)
                return
            try:
                import spec_h2_composite_assembler as spec_h2
                clips = _h2_load_episode_plan_clips(ep)
            except Exception as e:
                self.send_json({"success": False,
                                "error": f"plan unreadable: {e}"}, status=500)
                return
            targets = [c for c in clips if int(c.get("num", -1)) == target_clip_num]
            _clip_directive = str(data.get("directive") or "")
            _is_rerender = bool(data.get("rerender"))
            _force_regen = (not _is_rerender) if "force_regen" not in data else bool(data.get("force_regen"))
            if _is_rerender:
                _sb_check = (DDMA_DIR / "projects" / ("episode_" + str(ep)) / "storyboards"
                             / f"clip_{target_clip_num}_storyboard.json")
                # Issue 273: a configurator design (kind) or an explicit
                # fresh cast may run with no stored storyboard; refuse only
                # when there is truly nothing to design from.
                _has_configurator_design = bool(str(data.get("kind") or "").strip())
                if (not _sb_check.exists() and not _has_configurator_design
                        and not bool(data.get("force_regen"))):
                    self.send_json({"success": False,
                                    "error": f"no stored design for clip {target_clip_num} (select a Manim kind in Beats Studio first)"},
                                   status=400)
                    return
            if not targets:
                self.send_json({"success": False,
                                "error": "no such clip in plan"}, status=404)
                return
            if str(data.get("kind") or "").lower() == "formula" and str(data.get("equation_ref") or "") != "":
                # Issue 199: renderability preflight BEFORE queueing — the
                # same renderer the design will use, temp SVG, named
                # construct on refusal. Never queue a doomed design.
                try:
                    import manim_fresh_design as _fresh_pre
                    _pre_refusal = _fresh_pre.preflight_formula_choice(ep, data.get("equation_ref"))
                except Exception as _pre_e:
                    _pre_refusal = None
                if _pre_refusal:
                    self.send_json({"success": False, "error": _pre_refusal},
                                   status=400)
                    return
            plan = spec_h2.plan_design_artifacts(
                [{"clip": c.get("num")} for c in targets])
            with H2_DESIGN_LOCK:
                H2_DESIGN_SEQ[0] += 1
                group_id = f"h2-{ep}-{H2_DESIGN_SEQ[0]}"
                jobs = []
                for c, desc in zip(targets, plan["jobs"]):
                    c_num = c.get("num")
                    raw_words, cap_src = spec_h2.resolve_clip_caption_words(
                        c, ep=ep, ddma_dir=DDMA_DIR, dd_hub_root=DD_HUB_ROOT)
                    if raw_words and cap_src != "plan":
                        spec_h2.persist_recovered_caption_words(
                            ep, c_num, raw_words,
                            c.get("segments") or [],
                            c.get("excisions") or [],
                            dd_hub_root=DD_HUB_ROOT,
                        )
                    words = [(float(w.get("start", 0)), float(w.get("end", 0)),
                              str(w.get("word", "")))
                             for w in raw_words]
                    j_entry = {"clip": c_num, "status": "queued",
                               "transcript_chars": len(_h2_clip_transcript(c)),
                               "body_words": words, "caption_source": cap_src,
                               "shape": desc["shape"],
                               "directive": _clip_directive,
                               "episode_scope": False,
                               "force_regen": _force_regen,
                               "rerender": _is_rerender,
                               "progress": 0, "stage": "queued"}
                    for _sk in ("kind", "equation_ref", "diagram", "diagram_text",
                                "anchor_label", "anchor_hook", "link_platform", "prompt_override", "toc_items","toc_title"):
                        if _sk in data and data.get(_sk) is not None and (_sk == "diagram_text" or str(data.get(_sk)) != ""):
                            j_entry[_sk] = data[_sk]
                    jobs.append(j_entry)
                H2_DESIGN_GROUPS[group_id] = {"ep": ep, "finished": False,
                                              "jobs": jobs}
            threading.Thread(target=_h2_run_design_group,
                             args=(group_id,), daemon=True).start()
            self.send_json({"success": True, "group": group_id, "ep": ep,
                            "planned": len(jobs),
                            "kill_status": plan["kill_status"],
                            "note": "Per-clip Manim design + composite segment "
                                    "merge queued in the background; poll "
                                    "design_status."})
            return

        if path == "/api/beats/render_both":
            # Spec H2 XXX (Issue 268): Render Both — one button renders the
            # horizontal 1920x1080 segment AND the vertical 1080x1920
            # composite from the one stored Manim design (no re-design).
            # Body: {ep, clip_num, formats?: ["horizontal","vertical"]}.
            # Failure isolation: each format runs in its own job; one
            # format's exception fails only its job. Retry = POST again
            # with formats:[failed one]; unchanged design reuses the
            # cached vertical TOC (no re-render).
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            if _h2_refused(ep):
                self.send_json(_h2_refused(ep), status=400)
                return
            try:
                clip_num = int(data.get("clip_num", -1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"}, status=400)
                return
            fmts = data.get("formats") or list(H2_RENDER_FORMATS)
            try:
                fmts = [str(f).strip().lower() for f in fmts]
            except Exception:
                fmts = list(H2_RENDER_FORMATS)
            fmts = [f for f in fmts if f in H2_RENDER_FORMATS]
            if not fmts:
                self.send_json({"success": False,
                                "error": "no known formats requested (want subset of horizontal, vertical)"},
                               status=400)
                return
            try:
                clips = _h2_load_episode_plan_clips(ep)
            except Exception as e:
                self.send_json({"success": False,
                                "error": "plan load failed: %s" % e}, status=500)
                return
            if not any(int(c.get("num", -1)) == clip_num for c in clips):
                self.send_json({"success": False, "ep": ep, "clip_num": clip_num,
                                "error": f"clip {clip_num} not in episode_{ep} plan (refused, never substituted)"},
                               status=404)
                return
            with H2_RENDER_LOCK:
                H2_RENDER_SEQ[0] += 1
                group_id = "h2render-%s-%d-%d" % (ep, clip_num, H2_RENDER_SEQ[0])
                H2_RENDER_GROUPS[group_id] = {
                    "ep": ep, "clip": clip_num, "finished": False,
                    "jobs": [{"format": f, "status": "queued", "progress": 0,
                              "stage": "queued", "path": None, "duration": None,
                              "message": "", "error": ""} for f in fmts],
                }
            threading.Thread(target=_h2_run_render_both,
                             args=(group_id,), daemon=True).start()
            self.send_json({"success": True, "group": group_id,
                            "ep": ep, "clip_num": clip_num, "formats": fmts})
            return

        if path == "/api/beats/publish_vertical":
            # Issue 270: forward Publish vertical to the curator (the git
            # owner). Click-only; never called by render/merge/assemble.
            ep = clean_ep((data.get("ep") if isinstance(data, dict) else "") or H2_EPISODE)
            try:
                clip_num = int((data.get("clip_num") if isinstance(data, dict) else ""))
            except (TypeError, ValueError):
                self.send_json({"success": False,
                                "error": "bad ep/clip_num (refused, never substituted)"},
                               status=400)
                return
            try:
                freq = urllib.request.Request(
                    f"{CURATOR_BASE}/publish-vertical?id=episode_{ep}&num={clip_num}",
                    data=b"{}", headers={"Content-Type": "application/json"},
                    method="POST")
                with urllib.request.urlopen(freq, timeout=180) as fr:
                    fbody = fr.read().decode("utf-8")
                    fdata = json.loads(fbody)
                self.send_json(fdata, status=200 if fdata.get("success") else 500)
            except urllib.error.HTTPError as fhe:
                try:
                    edata = json.loads(fhe.read().decode("utf-8"))
                except Exception:
                    edata = {"success": False,
                             "error": f"curator refused HTTP {fhe.code}"}
                self.send_json(edata, status=fhe.code)
            except Exception as fe:
                self.send_json({"success": False,
                                "error": f"curator unreachable: {fe} -- restart the Cutroom server from the current tree, then retry"},
                               status=502)
            return

        if path == "/api/beats/merge_clip":
            # Spec H2 XXVII A1/A5: Trigger per-clip Manim+Mosaic composite merge
            # for one clip when both Manim and Mosaic run exist.
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            refused = _h2_refused(ep)
            if refused:
                self.send_json(refused, status=400)
                return
            try:
                clip_num = int(data.get("clip_num", 1))
            except (TypeError, ValueError):
                self.send_json({"success": False, "error": "bad clip_num"},
                               status=400)
                return
            if bool(data.get("sync")):
                try:
                    merge_res = _h2_merge_clip_after_manim(ep, clip_num)
                    self.send_json({"success": True, "ep": ep,
                                    "clip_num": clip_num, "merge": merge_res})
                except Exception as e:
                    self.send_json({"success": False, "ep": ep,
                                    "clip_num": clip_num, "error": str(e)},
                                   status=400)
                return
            group_id = _h2_spawn_auto_merge_if_needed(ep, clip_num)
            if not group_id:
                with H2_DESIGN_LOCK:
                    H2_DESIGN_SEQ[0] += 1
                    group_id = f"h2-{ep}-{H2_DESIGN_SEQ[0]}"
                    H2_DESIGN_GROUPS[group_id] = {
                        "ep": ep,
                        "finished": False,
                        "jobs": [{
                            "clip": int(clip_num),
                            "status": "running",
                            "progress": 80,
                            "stage": "merging composite segment",
                            "directive": "",
                        }],
                    }
                def _run_manual_merge():
                    j = H2_DESIGN_GROUPS[group_id]["jobs"][0]
                    try:
                        m_info = _h2_merge_clip_after_manim(ep, clip_num, job=j)
                        with H2_DESIGN_LOCK:
                            j["status"] = "done"
                            j["detail"] = {"merge": m_info}
                    except Exception as exc:
                        with H2_DESIGN_LOCK:
                            j["status"] = "failed"
                            j["error"] = str(exc)[:500]
                    finally:
                        with H2_DESIGN_LOCK:
                            H2_DESIGN_GROUPS[group_id]["finished"] = True
                threading.Thread(target=_run_manual_merge, daemon=True).start()
            self.send_json({"success": True, "group": group_id,
                            "ep": ep, "clip_num": clip_num})
            return

        if path == "/api/beats/set_clip_hidden":
            # Spec H2 XXX (Issue 164): per-clip Hide flag for Assemble Master.
            # Toggles "hide_from_longform" on the episode plan clip dict
            # (projects/episode_<ep>/plan.json). Hidden clips are skipped by
            # Assemble Master but stay previewable. Refuses unknown clips —
            # never creates entries, never substitutes another file.
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            if _h2_refused(ep):
                self.send_json(_h2_refused(ep), status=400)
                return
            try:
                clip_num = int(data.get("clip_num", -1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"}, status=400)
                return
            hidden = bool(data.get("hidden", False))
            try:
                plan_path = DDMA_DIR / "projects" / ("episode_" + str(ep)) / "plan.json"
                with H2_HIDE_LOCK:
                    raw = plan_path.read_text(encoding="utf-8")
                    plan = json.loads(raw)
                    clips = plan if isinstance(plan, list) else plan.get("clips", [])
                    target = None
                    for _c in clips:
                        try:
                            if int(_c.get("num", -1)) == clip_num:
                                target = _c
                                break
                        except (ValueError, TypeError):
                            continue
                    if target is None:
                        self.send_json({"success": False, "ep": ep, "clip_num": clip_num,
                                        "error": f"clip {clip_num} not in episode_{ep} plan (refused, never substituted)"},
                                       status=404)
                        return
                    target["hide_from_longform"] = hidden
                    unit = 4 if ("\n    {" in raw or "\n    \"" in raw) else 2
                    tmp = plan_path.with_name(plan_path.name + ".tmp")
                    tmp.write_text(json.dumps(plan, indent=unit), encoding="utf-8")
                    tmp.replace(plan_path)
            except Exception as e:
                self.send_json({"success": False, "error": f"hide flag write failed: {e}"}, status=500)
                return
            self.send_json({"success": True, "ep": ep, "clip_num": clip_num, "hidden": hidden})
            return
        if path == "/api/beats/set_strip_final_sting":
            # Spec Issue 195: per-clip "Strip final sting" toggle for the
            # longform merge. Persists "strip_final_sting" on the episode
            # plan clip dict (default ON when absent — only an explicit
            # False keeps the full Mosaic length). Flipping the toggle
            # changes the merge inputs fingerprint, so the segment reads
            # stale and Re-merge applies. Refuses unknown clips.
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            if _h2_refused(ep):
                self.send_json(_h2_refused(ep), status=400)
                return
            try:
                clip_num = int(data.get("clip_num", -1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num"}, status=400)
                return
            strip = data.get("strip", True)
            strip = False if strip is False or str(strip).lower() in ("0", "false", "no", "off") else True
            try:
                # Hub-first: the loader prefers the hub plan, so the flag
                # must be written where the loader reads (else the toggle
                # is silently masked). Refuse hub writes under a foreign
                # lease instead of forking the plan.
                _hub_plan = _hub_path("episodes", str(ep), "plan.json")
                _local_plan = DDMA_DIR / "projects" / ("episode_" + str(ep)) / "plan.json"
                plan_path = (_hub_plan if (_hub_plan is not None
                                            and _hub_plan.exists())
                             else _local_plan)
                if plan_path == _hub_plan:
                    try:
                        _writes_ok = hub_lease.writes_allowed()
                    except Exception:
                        _writes_ok = True
                    if not _writes_ok:
                        self.send_json({"success": False, "ep": ep, "clip_num": clip_num,
                                        "error": "hub is read-only under a foreign lease (toggle refused, nothing written)"},
                                       status=409)
                        return
                with H2_STRIP_LOCK:
                    raw = plan_path.read_text(encoding="utf-8")
                    plan = json.loads(raw)
                    clips = plan if isinstance(plan, list) else plan.get("clips", [])
                    target = None
                    for _c in clips:
                        try:
                            if int(_c.get("num", -1)) == clip_num:
                                target = _c
                                break
                        except (ValueError, TypeError):
                            continue
                    if target is None:
                        self.send_json({"success": False, "ep": ep, "clip_num": clip_num,
                                        "error": f"clip {clip_num} not in episode_{ep} plan (refused, never substituted)"},
                                       status=404)
                        return
                    target["strip_final_sting"] = strip
                    unit = 4 if ("\n    {" in raw or "\n    \"" in raw) else 2
                    tmp = plan_path.with_name(plan_path.name + ".tmp")
                    tmp.write_text(json.dumps(plan, indent=unit), encoding="utf-8")
                    tmp.replace(plan_path)
            except Exception as e:
                self.send_json({"success": False, "error": f"strip flag write failed: {e}"}, status=500)
                return
            self.send_json({"success": True, "ep": ep, "clip_num": clip_num, "strip": strip})
            return
        if path == "/api/beats/assemble_master":
            # Spec H2 XXVII Part B: Stitch the already-merged per-clip segments,
            # in clip order, into the episode's 1920x1080 longform master.
            # Refuses (never partial) if any clip has no merged segment yet.
            ep = clean_ep(data.get("ep") or H2_EPISODE)
            refused = _h2_refused(ep)
            if refused:
                self.send_json(refused, status=400)
                return
            if not _hub_configured():
                self.send_json({"success": False, "ep": ep,
                                "error": HUB_NOT_CONFIGURED_MSG}, status=409)
                return
            try:
                import spec_h2_composite_assembler as _h2a
                clips = _h2_load_episode_plan_clips(ep)
            except Exception as e:
                self.send_json({"success": False,
                                "error": f"plan unreadable: {e}"}, status=500)
                return
            if not clips:
                self.send_json({"success": False,
                                "error": f"episode_{ep} plan has no clips"},
                               status=400)
                return
            ordered = sorted(clips, key=lambda c: int(c.get("num", 0)))
            hidden_skipped = sorted(int(c.get("num", 0)) for c in ordered
                                    if _h2a.clip_hidden_from_longform(c))
            visible = [c for c in ordered if not _h2a.clip_hidden_from_longform(c)]
            missing = []
            for c in visible:
                c_num = int(c.get("num", 0))
                info = _h2a.inspect_clip_merge_readiness(ep, c, DDMA_DIR, DD_HUB_ROOT)
                _last = _h2_get_merge_outcome(ep, c_num)
                if not info.get("ready"):
                    reason = info.get("reason") or "not merged yet"
                    if isinstance(_last, dict) and _last.get("status") == "failed" and _last.get("error"):
                        reason = f"merge failed ({_last.get('error')})"
                    missing.append({
                        "clip": c_num,
                        "title": str(c.get("title") or f"Part {c_num}"),
                        "merge_state": info.get("merge_state"),
                        "reason": reason,
                    })
            if missing:
                summary = "; ".join(f"Part {m['clip']}: {m['reason']}" for m in missing)
                err_msg = (
                    f"Assemble Master refused for ep {ep} — {len(missing)}/{len(visible)} "
                    f"clip(s) not merged yet ({summary})"
                )
                if hidden_skipped:
                    hidden_txt = ", ".join("Part %d" % n for n in hidden_skipped)
                    err_msg += f" [{len(hidden_skipped)} hidden clip(s) skipped: {hidden_txt}]"
                self.send_json({
                    "success": False,
                    "ep": ep,
                    "error": err_msg,
                    "missing_clips": missing,
                    "hidden_skipped": hidden_skipped,
                }, status=409)
                return
            if bool(data.get("sync")):
                try:
                    res = _h2a.assemble_episode_master_from_segments(
                        ep=ep, clips=ordered, ddma_dir=DDMA_DIR, dd_hub_root=DD_HUB_ROOT)
                    self.send_json({"success": True, **res})
                except Exception as e:
                    self.send_json({
                        "success": False,
                        "ep": ep,
                        "error": str(e),
                        "missing_clips": getattr(e, "missing_clips", []),
                    }, status=409)
                return
            with H2_ASSEMBLE_LOCK:
                for _jid, _j in reversed(list(H2_ASSEMBLE_JOBS.items())):
                    if str(_j.get("ep")) == str(ep) and not _j.get("finished"):
                        self.send_json({"success": True, "job_id": _jid, "ep": ep})
                        return
                H2_ASSEMBLE_SEQ[0] += 1
                job_id = f"assemble-{ep}-{H2_ASSEMBLE_SEQ[0]}"
                H2_ASSEMBLE_JOBS[job_id] = {
                    "job_id": job_id,
                    "ep": ep,
                    "status": "queued",
                    "progress": 5,
                    "stage": "queued",
                    "finished": False,
                    "error": None,
                    "missing_clips": [],
                    "detail": None,
                }
            threading.Thread(target=_h2_run_assemble_job, args=(job_id,), daemon=True).start()
            self.send_json({"success": True, "job_id": job_id, "ep": ep})
            return

        if path == "/api/beats/longform_push":
            # Spec H section 6/8/9: "Push the movie to dd_hub" button backend.
            # Gate first, then copy to the episode longform slot + meta.
            ep = clean_ep(data.get("ep", "248"))
            if not _hub_configured():
                self.send_json({"success": False, "error": HUB_NOT_CONFIGURED_MSG}, status=409)
                return
            try:
                import spec_h_composite_longform as spec_h
                master = find_master_video(ep)
                if not master:
                    self.send_json({"success": False,
                                    "error": f"no longform master for ep {ep}"},
                                   status=404)
                    return
                local_master = DDMA_DIR / "clips" / f"{ep}-longform-master.mp4"
                gate = spec_h.longform_publish_gate(
                    master, local_master if local_master.exists() else None)
                if not gate["ok"]:
                    self.send_json({"success": False, "gate": gate}, status=409)
                    return
                dest = spec_h.longform_destination(DD_HUB_ROOT, ep)
                dest.parent.mkdir(parents=True, exist_ok=True)
                import shutil
                shutil.copy2(master, dest)
                container_d, stream_d = None, None
                if shutil.which("ffprobe") is not None:
                    try:
                        _fp = subprocess.run(
                            ["ffprobe", "-v", "error", "-show_entries",
                             "format=duration:stream=codec_type,duration",
                             "-of", "json", str(dest)],
                            capture_output=True, text=True, timeout=60)
                        _info = json.loads(_fp.stdout or "{}")
                        container_d = float(_info.get("format", {}).get("duration"))
                        stream_d = container_d
                        for _s in _info.get("streams", []):
                            if _s.get("codec_type") == "video" and _s.get("duration"):
                                stream_d = float(_s["duration"])
                                break
                    except Exception:
                        container_d, stream_d = None, None
                meta = spec_h.write_longform_meta(
                    dest, spec_h.sha256_of(dest), container_d, stream_d,
                    gate_ok=True)
                self.send_json({"success": True, "dest": str(dest),
                                "meta": meta, "gate": gate})
            except Exception as e:
                self.send_json({"success": False, "error": str(e)}, status=500)
            return

        if path == "/api/beats/personal/save":
            ep = clean_ep(data.get("ep", "248"))
            try:
                clip_num = int(data.get("clip_num", 1))
                beat_index = int(data.get("beat_index", 1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num/beat_index"}, status=400)
                return
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                tags_raw = data.get("tags", [])
                if isinstance(tags_raw, str):
                    tags_raw = [t.strip() for t in tags_raw.split(",") if t.strip()]
                saved = archetype_studio.save_personal_beat(
                    ep_num=ep,
                    clip_num=clip_num,
                    beat_index=beat_index,
                    class_name=str(data.get("class_name", "")).strip(),
                    title=str(data.get("title", "")).strip(),
                    tags=tags_raw,
                )
                self.send_json({"success": True, "beat": saved})
            except Exception as e:
                self.send_json({"success": False, "error": str(e)}, status=500)
            return

        if path == "/api/beats/personal/copy":
            ep = clean_ep(data.get("ep", "248"))
            try:
                clip_num = int(data.get("clip_num", 1))
                beat_index = int(data.get("beat_index", 1))
            except ValueError:
                self.send_json({"success": False, "error": "bad clip_num/beat_index"}, status=400)
                return
            try:
                import importlib
                import archetype_studio
                importlib.reload(archetype_studio)
                res = archetype_studio.copy_personal_beat_visual(
                    personal_beat_id=str(data.get("id", "")).strip(),
                    ep_num=ep,
                    clip_num=clip_num,
                    beat_index=beat_index,
                    target_class_name=str(data.get("class_name", "")).strip(),
                    compile_preview=bool(data.get("compile_preview", True)),
                )
                ch = archetype_studio.get_longform_chapter_beats(ep, clip_num)
                res["chapter_data"] = rewrite_beat_urls(ch)
                self.send_json(res)
            except Exception as e:
                self.send_json({"success": False, "error": str(e)}, status=500)
            return

        self.send_error(404, "Endpoint not found")


class DualStackThreadingHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, server_address, RequestHandlerClass):
        try:
            self.address_family = socket.AF_INET6
            super().__init__(server_address, RequestHandlerClass)
        except Exception:
            self.address_family = socket.AF_INET
            super().__init__(server_address, RequestHandlerClass)

    def server_bind(self):
        if self.address_family == socket.AF_INET6:
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except Exception:
                pass
        super().server_bind()


if __name__ == "__main__":
    print(f"[beats] DD_HUB_ROOT = {DD_HUB_ROOT}", flush=True)
    try:
        hub_lease.start_monitor(DD_HUB_ROOT if 'DD_HUB_ROOT' in dir() else None,
                                "beats")
    except Exception as _le:
        print(f"[beats] lease monitor not started: {_le}", flush=True)
    try:
        _sel, _src = _hub_selection()
        if _sel:
            _reconcile_hub_env(_sel, _src)
    except Exception:
        pass
    srv = DualStackThreadingHTTPServer(("127.0.0.1", PORT), BeatsHandler)
    print(f"[beats] Beats Studio on http://127.0.0.1:{PORT}/beats.html", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
