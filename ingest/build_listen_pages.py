#!/usr/bin/env python3
"""
Issue 257 — Smart-link listen pages (src/listen/<N>.md), episode 254 onward.

Reads dd_hub/episodes/<N>/podcast_urls.json and renders a static, no-JS page:
per-episode title, cover when a repo cover exists (src/img/<N>.png|jpg,
else omitted — never invented), one button per platform that has a VERIFIED
episode URL (Spotify / Apple Podcasts / Fountain / YouTube Music, in that
order), and an absolute Research link to the deployed episode page.

Issue 258 correction: the artifact lives at <repo>/listen/<N>.md (NOT
src/, NOT SUMMARY, NOT mdbook-deployed). The distribution agent picks it up
from GitHub; the GitHub Action deploys research only.

A platform with no URL gets no button (never dead). Fallback show URLs are
never used on this page. A page with zero verified URLs is refused.
Episodes below 254 are refused (no backfill of old episodes).
"""

import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
SRC_DIR = PROJECT_ROOT / "src"

MIN_EPISODE = 254

PLATFORMS = (
    ("spotify", "Spotify"),
    ("apple_podcasts", "Apple Podcasts"),
    ("fountain", "Fountain"),
    ("youtube_music", "YouTube Music"),
)


def resolve_hub_root():
    # One rule everywhere (shared with update_listen_buttons.py).
    from update_listen_buttons import resolve_hub_root as _shared
    return _shared()


def _clean_ep(ep_num) -> str:
    return str(ep_num).replace(".md", "").lstrip("_")


def _read_hub_urls(clean_ep: str, hub_root) -> tuple:
    """Read-only: (title, verified_urls, research_url) from podcast_urls.json.

    URLs come from platforms only (never fallbacks). The research link is
    absolute (the artifact is consumed from GitHub, not the deployed site):
    canonical_url when present, else the deployed episode URL.
    """
    urls_file = Path(hub_root) / "episodes" / clean_ep / "podcast_urls.json"
    if not urls_file.exists():
        return None, {}, None
    try:
        data = json.loads(urls_file.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[WARN] Failed to read {urls_file}: {e}.", file=sys.stderr)
        return None, {}, None
    title = (data.get("title") or "").strip() or None
    platforms = data.get("platforms", {}) or {}
    verified = {}
    for key, _label in PLATFORMS:
        url = (platforms.get(key) or "").strip()
        if url:
            verified[key] = url
    research = (data.get("canonical_url") or "").strip() or None
    if not research:
        research = f"https://deepdive.shutri.com/{clean_ep}.html"
    return title, verified, research


def _read_episode_h1(clean_ep: str, src_dir) -> str:
    md_path = Path(src_dir) / f"{clean_ep}.md"
    if not md_path.exists():
        return None
    try:
        for line in md_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                return line[2:].strip() or None
    except Exception:
        pass
    return None


def _find_cover(clean_ep: str, src_dir):
    """Repo cover convention (src/img/<N>.png|jpg); None when absent."""
    for ext in (".png", ".jpg"):
        if (Path(src_dir) / "img" / f"{clean_ep}{ext}").exists():
            return f"../img/{clean_ep}{ext}"
    return None


def render_listen_md(clean_ep: str, title: str, verified: dict, cover_rel,
                     research_url: str) -> str:
    """Static no-JS page: plain anchors (in-app webview safe, no target)."""
    labels = dict(PLATFORMS)
    btn = ('<a href="{url}" '
           'style="display:block;background-color:#2E2E2E;color:white;'
           'padding:12px 20px;text-align:center;text-decoration:none;'
           'border-radius:8px;margin:10px auto;max-width:320px;">{label}</a>')
    parts = [
        f"# {title}",
        "",
        "<div style=\"font-family:sans-serif;max-width:480px;margin:auto;text-align:center\">",
        "<p>Listen in your player</p>",
    ]
    if cover_rel:
        parts.append(
            f"<img src=\"{cover_rel}\" alt=\"{title} cover\" "
            "style=\"max-width:320px;width:100%;border-radius:8px;\" />")
    for key, _label in PLATFORMS:
        if key in verified:
            parts.append(btn.format(url=verified[key], label=labels[key]))
    parts.append(f"<p><a href=\"{research_url}\">Research page</a></p>")
    parts.append("</div>")
    return "\n".join(parts) + "\n"


def build_listen_page(ep_num, src_dir=None, hub_root=None, listen_dir=None) -> dict:
    """Build <repo>/listen/<ep>.md (Issue 258: NOT src/, NOT SUMMARY).

    Returns status dict; never writes on refusal.
    """
    from update_listen_buttons import resolve_hub_root as _rr
    clean_ep = _clean_ep(ep_num)
    sdir = Path(src_dir) if src_dir is not None else SRC_DIR
    ldir = Path(listen_dir) if listen_dir is not None else PROJECT_ROOT / "listen"
    try:
        ep_int = int(clean_ep)
    except ValueError:
        return {"ok": False, "ep": clean_ep, "reason": "not an episode number"}
    if ep_int < MIN_EPISODE:
        return {"ok": False, "ep": clean_ep,
                "reason": f"episode {clean_ep} below {MIN_EPISODE} (no backfill)"}
    hroot = Path(hub_root) if hub_root is not None else _rr()
    title, verified, research_url = _read_hub_urls(clean_ep, hroot)
    if not verified:
        return {"ok": False, "ep": clean_ep,
                "reason": "no verified platform URLs in podcast_urls.json"}
    if not title:
        title = _read_episode_h1(clean_ep, sdir)
    if not title:
        return {"ok": False, "ep": clean_ep, "reason": "no title (hub + page)"}
    cover_rel = _find_cover(clean_ep, sdir)
    body = render_listen_md(clean_ep, title, verified, cover_rel, research_url)
    out = ldir / f"{clean_ep}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    prev = out.read_text(encoding="utf-8") if out.exists() else None
    out.write_text(body, encoding="utf-8")
    return {"ok": True, "ep": clean_ep, "path": str(out),
            "buttons": [k for k, _ in PLATFORMS if k in verified],
            "cover": bool(cover_rel), "research_url": research_url,
            "changed": prev != body}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python build_listen_pages.py <episode_num> [...]")
        sys.exit(1)
    failed = 0
    for arg in sys.argv[1:]:
        res = build_listen_page(arg)
        print(f"[{'OK' if res['ok'] else 'REFUSED'}] {res}")
        if not res["ok"]:
            failed += 1
    sys.exit(1 if failed else 0)
