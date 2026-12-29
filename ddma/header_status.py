#!/usr/bin/env python3
"""Issue 291 Slice A — one shared header-status derivation.

Cockpit, Cutroom and Beats Studio all render the same header strip from
this module, so the numbers are identical in every app by construction.
Read-only: never writes, heals, renders or publishes anything.

Strip fields per episode (mock: 253 ->
"Locked 8/16 - Vertical published 8/8 - Master: none - Page synced 8/8"):
- locked:   plan clips with locked=true / plan clips total.
- vertical: plan clips with vertical_published=true / plan clips with a
  Mosaic run (mosaic_run_id) — the vertical-eligible set.
- master:   ready when the longform master exists (hub-first, same
  candidates as beats find_master_video), else none.
- page:     player.json set vs plan published set, page-bound: None (grey
  n/a in the UI) when the episode has no player page (pre-player era —
  older episodes stay untouched and unmisleading).

episode_options() lists episode IDs with a resolvable plan.json
(hub-first, then local projects), same rule as
archetype_studio.list_workspace_episodes, so the three header selects
offer the same options.
"""
import json
import os

VERTICAL_FLOOR = 253


def _read_json(path):
    try:
        if not path or not os.path.isfile(path):
            return None
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return None


def _as_clips(plan):
    if isinstance(plan, dict):
        clips = plan.get("clips", plan.get("plan", []))
    else:
        clips = plan
    if not isinstance(clips, list):
        return []
    return [c for c in clips if isinstance(c, dict)]


def _clean_ep(ep):
    return str(ep or "").replace(".md", "").lstrip("_") or ""


def _plan_path(repo_root, ep, hub_root=None):
    if hub_root:
        cand = os.path.join(str(hub_root), "episodes", str(ep), "plan.json")
        if os.path.isfile(cand):
            return cand
    cand = os.path.join(str(repo_root), "ddma", "projects",
                        "episode_%s" % str(ep), "plan.json")
    if os.path.isfile(cand):
        return cand
    return None


def episode_options(repo_root, hub_root=None):
    """Sorted episode IDs with a resolvable plan (hub-first, then local)."""
    eps = set()
    if hub_root:
        hub_eps = os.path.join(str(hub_root), "episodes")
        try:
            names = os.listdir(hub_eps) if os.path.isdir(hub_eps) else []
        except Exception:
            names = []
        for name in names:
            if os.path.isfile(os.path.join(hub_eps, name, "plan.json")):
                eps.add(_clean_ep(name))
    proj_dir = os.path.join(str(repo_root), "ddma", "projects")
    try:
        names = os.listdir(proj_dir) if os.path.isdir(proj_dir) else []
    except Exception:
        names = []
    for name in names:
        if name.startswith("episode_") and os.path.isfile(
                os.path.join(proj_dir, name, "plan.json")):
            eps.add(_clean_ep(name[len("episode_"):]))
    eps.discard("")
    return sorted(eps, key=lambda x: (0, int(x)) if x.isdigit() else (1, x))


def _manifest_nums(repo_root, ep):
    """Player.json website set for the episode (Issue 283 source)."""
    try:
        import carousel_sync as _csync
    except Exception:
        return None
    try:
        manifest = _csync.player_manifest(str(repo_root), str(ep))
    except Exception:
        return None
    try:
        return sorted(c["num"] for c in manifest.get("clips", []))
    except Exception:
        return None


def _page_nums(repo_root, ep):
    """Clip numbers carried by the episode player page, or None.

    None means the page has no player block (pre-player era) — the UI
    renders the page stat grey n/a instead of a misleading 0/m.
    """
    page = os.path.join(str(repo_root), "src", "%s.md" % str(ep))
    text = None
    try:
        if os.path.isfile(page):
            with open(page, "r", encoding="utf-8") as fh:
                text = fh.read()
    except Exception:
        return None
    if not text or "oph-cliplist-wrap" not in text:
        return None
    import re
    nums = set()
    m = re.search(r"window\.OPH_CLIPS_%s\s*=\s*\[(.*?)\];"
                  % re.escape(str(ep)), text, re.DOTALL)
    if m:
        nums.update(int(n) for n in re.findall(
            r"ddma/docs/episodes/%s/clips/%s-(\d+)[^\"\\s]*\.mp4"
            % (re.escape(str(ep)), re.escape(str(ep))), m.group(1)))
    nums.update(int(n) for n in re.findall(r'data-clip="(\d+)"', text))
    return sorted(nums)


def _src_files(repo_root):
    """{episode_num: filename} for block-template src/<num>.md files."""
    out = {}
    src_dir = os.path.join(str(repo_root), "src")
    try:
        names = os.listdir(src_dir) if os.path.isdir(src_dir) else []
    except Exception:
        return out
    for name in names:
        if not name.endswith(".md"):
            continue
        num = _clean_ep(name[:-3])
        if num and num[0].isdigit() and num not in out:
            out[num] = name
    return out


def _master_ready(repo_root, ep, hub_root=None):
    """Longform master exists (hub-first, beats find_master_video set)."""
    cands = []
    if hub_root:
        cands.append(os.path.join(str(hub_root), "video",
                                  "podcast_%s.mp4" % str(ep)))
    cands.append(os.path.join(str(repo_root), "ddma", "clips",
                              "%s-longform-master.mp4" % str(ep)))
    for cand in cands:
        try:
            if cand and os.path.isfile(cand):
                return True
        except Exception:
            pass
    return False


def episode_header_status(repo_root, ep, hub_root=None):
    """Header-strip numbers for one episode. Never raises for bad input."""
    ep = _clean_ep(ep)
    plan_path = _plan_path(repo_root, ep, hub_root=hub_root) if ep else None
    plan = _read_json(plan_path) if plan_path else None
    if not ep or plan is None:
        return {"ok": False, "episode": ep, "error": "no plan",
                "episodes": episode_options(repo_root, hub_root=hub_root)}
    clips = _as_clips(plan)
    locked_n = sum(1 for c in clips if c.get("locked"))
    vert_n = sum(1 for c in clips if c.get("vertical_published"))
    elig_m = sum(1 for c in clips if c.get("mosaic_run_id"))
    publish_set = sorted(set(
        c.get("num") for c in clips
        if isinstance(c.get("num"), int)
        and (c.get("vertical_published") or c.get("published"))))
    manifest = _manifest_nums(repo_root, ep) or []
    page = _page_nums(repo_root, ep)
    if page is None:
        page_stat = None
    else:
        page_stat = {"n": len(set(page) & set(manifest)),
                     "m": len(manifest)}
    return {
        "ok": True,
        "episode": ep,
        "episodes": episode_options(repo_root, hub_root=hub_root),
        "src_files": _src_files(repo_root),
        "locked": {"n": locked_n, "m": len(clips)},
        "vertical": {"n": vert_n, "m": elig_m},
        "master": {"state": "ready" if _master_ready(
            repo_root, ep, hub_root=hub_root) else "none"},
        "page": page_stat,
    }
