#!/usr/bin/env python3
"""
update_listen_buttons.py

Deterministic updater for episode-specific Listen buttons on mdBook episode pages (src/<ep>.md).
Reads dd_hub/episodes/<ep>/podcast_urls.json and renders exactly three buttons (Spotify, Apple Podcasts, Fountain.fm).
YouTube Music is excluded from page rendering by design decision.

Wrapped in <!-- LISTEN_BUTTONS_START --> ... <!-- LISTEN_BUTTONS_END -->.
"""

import os
import sys
import json
import re
from pathlib import Path

# Resolve repo root anchored on this script
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
SRC_DIR = PROJECT_ROOT / "src"

DEFAULT_FALLBACKS = {
    "spotify": "https://open.spotify.com/show/7doWf0GON9JsG6r8igc7RE",
    "apple_podcasts": "https://podcasts.apple.com/us/podcast/deep-dive-with-gemini/id1844532251",
    "fountain": "https://fountain.fm/show/7LBvZT6ffpGyubvk8aSF"
}

EPISODE_LINKS_MIN_EPISODE = 254


def _is_links_episode(clean_ep: str) -> bool:
    """Issue 258: episode 254+ uses verified episode-URL blocks (no backfill)."""
    try:
        return int(clean_ep) >= EPISODE_LINKS_MIN_EPISODE
    except (TypeError, ValueError):
        return False

def resolve_hub_root() -> Path:
    # One rule everywhere: saved workspace selection (ingest/settings.json)
    # > DD_HUB_ROOT env seed > existing candidate dirs. A differing env never
    # silently wins over the selection.
    try:
        sel_file = SCRIPT_DIR / "settings.json"
        if sel_file.exists():
            cfg = json.loads(sel_file.read_text(encoding="utf-8")).get("dd_hub_root")
            if cfg and Path(cfg).exists():
                env_now = (os.environ.get("DD_HUB_ROOT") or "").strip()
                if env_now and env_now != str(cfg):
                    print(f"WARNING: DD_HUB_ROOT env '{env_now}' differs from saved workspace "
                          f"selection '{cfg}' -- saved selection wins (no shell change made).",
                          flush=True)
                try:
                    if os.environ.get("DD_HUB_ROOT") != str(cfg):
                        os.environ["DD_HUB_ROOT"] = str(cfg)
                except Exception:
                    pass
                return Path(cfg)
    except Exception:
        pass
    env_hub = os.environ.get("DD_HUB_ROOT")
    if env_hub and os.path.exists(env_hub):
        return Path(env_hub)
    candidates = [
        Path("/mnt/gdrive/dd_hub"),
        Path("/workspace/dd_hub"),
        Path.home() / "Google Drive" / "dd_hub",
        Path.home() / "dd_hub"
    ]
    for c in candidates:
        if c.exists():
            return c
    return Path.home() / "dd_hub"

def generate_button_block(spotify_url: str, apple_url: str, fountain_url: str) -> str:
    btn_style_mid = 'style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px; margin-right: 10px;"'
    btn_style_end = 'style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px;"'
    
    html = (
        '<!-- LISTEN_BUTTONS_START -->\n'
        f'<center><a href="{spotify_url}" target="_blank" {btn_style_mid}>Spotify</a>'
        f'<a href="{apple_url}" target="_blank" {btn_style_mid}>Apple Podcasts</a>'
        f'<a href="{fountain_url}" target="_blank" {btn_style_end}>Fountain.fm</a></center>\n'
        '<!-- LISTEN_BUTTONS_END -->'
    )
    return html

def _resolve_episode_listen_urls(clean_ep: str, hub_root: Path = None) -> tuple[dict, bool]:
    """Read-only: resolve (urls_dict, has_hub_urls) from dd_hub/episodes/<ep>/podcast_urls.json.

    Per-platform fallback to show URL only when episode URL is absent; never guesses URLs.
    """
    hroot = Path(hub_root) if hub_root is not None else resolve_hub_root()
    urls_file = hroot / "episodes" / clean_ep / "podcast_urls.json"

    spotify_url = DEFAULT_FALLBACKS["spotify"]
    apple_url = DEFAULT_FALLBACKS["apple_podcasts"]
    fountain_url = DEFAULT_FALLBACKS["fountain"]
    has_hub = False

    if urls_file.exists():
        try:
            with open(urls_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            platforms = data.get("platforms", {}) or {}
            fallbacks = data.get("fallback_show_urls", {}) or {}
            spotify_url = platforms.get("spotify") or fallbacks.get("spotify") or spotify_url
            apple_url = platforms.get("apple_podcasts") or fallbacks.get("apple_podcasts") or apple_url
            fountain_url = platforms.get("fountain") or fallbacks.get("fountain") or fountain_url
            has_hub = bool(platforms.get("spotify") or platforms.get("apple_podcasts") or platforms.get("fountain"))
        except Exception as e:
            print(f"[WARN] Failed to read {urls_file}: {e}. Retaining fallback show URLs.", file=sys.stderr)
    return {
        "spotify": spotify_url,
        "apple_podcasts": apple_url,
        "fountain": fountain_url,
        "urls_file": str(urls_file),
    }, has_hub


def check_listen_buttons_status(ep_num: str, src_dir: Path = None, hub_root: Path = None) -> dict:
    """Read-only status check: compares hub podcast_urls.json against src/<ep>.md (never writes)."""
    clean_ep = str(ep_num).replace('.md', '').lstrip('_')
    sdir = Path(src_dir) if src_dir is not None else SRC_DIR
    md_path = sdir / f"{clean_ep}.md"
    urls, has_hub = _resolve_episode_listen_urls(clean_ep, hub_root=hub_root)
    expected_block = generate_button_block(urls["spotify"], urls["apple_podcasts"], urls["fountain"])
    if _is_links_episode(clean_ep):
        # Issue 258: 254+ expects the verified episode-URL block (4 platforms,
        # no fallbacks) — the same block publish_episode_links writes.
        _verified = read_verified_episode_urls(clean_ep, hub_root=hub_root)
        if _verified:
            expected_block = generate_episode_links_block(_verified)
            has_hub = True
    if not md_path.exists():
        return {"has_hub_urls": has_hub, "page_has_markers": False, "in_sync": False, "needs_update": False}
    raw_text = md_path.read_text(encoding="utf-8")
    has_markers = "<!-- LISTEN_BUTTONS_START -->" in raw_text and "<!-- LISTEN_BUTTONS_END -->" in raw_text
    in_sync = expected_block in raw_text
    return {
        "has_hub_urls": has_hub,
        "page_has_markers": has_markers,
        "in_sync": in_sync,
        "needs_update": bool(has_hub and not in_sync),
    }


def update_episode_listen_buttons(ep_num: str, src_dir: Path = None, hub_root: Path = None) -> bool:
    clean_ep = str(ep_num).replace('.md', '').lstrip('_')
    sdir = Path(src_dir) if src_dir is not None else SRC_DIR
    md_path = sdir / f"{clean_ep}.md"
    if not md_path.exists():
        print(f"[ERROR] Markdown file {md_path} does not exist.", file=sys.stderr)
        return False

    urls, has_hub = _resolve_episode_listen_urls(clean_ep, hub_root=hub_root)
    if has_hub:
        print(f"[INFO] Loaded verified URLs from {urls['urls_file']}")
    else:
        print(f"[INFO] {urls['urls_file']} not found or empty; using generic show fallbacks.")

    new_block = generate_button_block(urls["spotify"], urls["apple_podcasts"], urls["fountain"])
    if _is_links_episode(clean_ep):
        # Issue 258: 254+ writes the verified episode-URL block (4 platforms,
        # no fallbacks) — the Update button can never regress a Publish.
        _verified = read_verified_episode_urls(clean_ep, hub_root=hub_root)
        if _verified:
            new_block = generate_episode_links_block(_verified)

    raw_text = md_path.read_text(encoding="utf-8")

    # 1. Check for existing LISTEN_BUTTONS markers
    marker_regex = re.compile(r'<!-- LISTEN_BUTTONS_START -->.*?<!-- LISTEN_BUTTONS_END -->', re.DOTALL)
    if marker_regex.search(raw_text):
        updated_text = marker_regex.sub(new_block, raw_text)
    else:
        # 2. Check for existing legacy spotify <center> block
        legacy_regex = re.compile(r'<center><a href="https://open\.spotify\.com/[^"]+".*?</center>', re.DOTALL)
        if legacy_regex.search(raw_text):
            updated_text = legacy_regex.sub(new_block, raw_text)
        elif '<!-- SOCIALS_END -->' in raw_text:
            updated_text = raw_text.replace('<!-- SOCIALS_END -->', f"{new_block}\n\n<!-- SOCIALS_END -->")
        else:
            updated_text = raw_text + f"\n\n{new_block}\n"

    if updated_text == raw_text:
        print(f"[INFO] Episode {clean_ep} listen buttons already up to date. No write performed.")
        return True

    md_path.write_text(updated_text, encoding="utf-8")
    print(f"[SUCCESS] Updated listen buttons in {md_path}")
    return True

EPISODE_LINKS_MIN_EPISODE = 254

EPISODE_LINKS_PLATFORMS = (
    ("spotify", "Spotify"),
    ("apple_podcasts", "Apple Podcasts"),
    ("fountain", "Fountain.fm"),
    ("youtube_music", "YouTube Music"),
)


def generate_episode_links_block(verified: dict) -> str:
    """Issue 258: research-page block with exact episode URLs only.

    One button per verified platform (no fallbacks, no dead buttons).
    Missing platform gets no button.
    """
    btn_mid = 'style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px; margin-right: 10px;"'
    btn_end = 'style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px;"'
    labels = dict(EPISODE_LINKS_PLATFORMS)
    present = [k for k, _ in EPISODE_LINKS_PLATFORMS if verified.get(k)]
    links = []
    for i, key in enumerate(present):
        style = btn_end if i == len(present) - 1 else btn_mid
        links.append(f'<a href="{verified[key]}" target="_blank" {style}>{labels[key]}</a>')
    return (
        '<!-- LISTEN_BUTTONS_START -->\n'
        f"<center>{''.join(links)}</center>\n"
        '<!-- LISTEN_BUTTONS_END -->'
    )


def read_verified_episode_urls(clean_ep: str, hub_root: Path = None) -> dict:
    """Read-only: episode-level verified URLs from platforms only (no fallbacks)."""
    hroot = Path(hub_root) if hub_root is not None else resolve_hub_root()
    urls_file = hroot / "episodes" / clean_ep / "podcast_urls.json"
    if not urls_file.exists():
        return {}
    try:
        with open(urls_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"[WARN] Failed to read {urls_file}: {e}.", file=sys.stderr)
        return {}
    platforms = (data or {}).get("platforms", {}) or {}
    verified = {}
    for key, _label in EPISODE_LINKS_PLATFORMS:
        url = (platforms.get(key) or "").strip()
        if url:
            verified[key] = url
    return verified


def publish_episode_links(ep_num: str, src_dir: Path = None, hub_root: Path = None,
                          listen_dir: Path = None) -> dict:
    """Issue 258: publish an episode's verified links (manual trigger).

    1. Reads verified episode URLs (platforms only, never fallbacks).
    2. Embeds the exact episode URLs into the research page (src/<ep>.md),
       replacing the generic show links block. Missing platform: no button.
    3. Builds the GitHub listen artifact (<repo>/listen/<ep>.md, NOT
       SUMMARY, NOT deployed) via build_listen_pages.
    No git work here — the caller commits/pushes. Never writes on refusal.
    """
    clean_ep = str(ep_num).replace(".md", "").lstrip("_")
    try:
        ep_int = int(clean_ep)
    except ValueError:
        return {"success": False, "ep": clean_ep,
                "error": "not an episode number"}
    if ep_int < EPISODE_LINKS_MIN_EPISODE:
        return {"success": False, "ep": clean_ep,
                "error": f"episode {clean_ep} below {EPISODE_LINKS_MIN_EPISODE} (no backfill)"}
    sdir = Path(src_dir) if src_dir is not None else SRC_DIR
    verified = read_verified_episode_urls(clean_ep, hub_root=hub_root)
    if not verified:
        return {"success": False, "ep": clean_ep,
                "error": "no verified episode URLs in podcast_urls.json"}
    new_block = generate_episode_links_block(verified)
    md_path = sdir / f"{clean_ep}.md"
    if not md_path.exists():
        return {"success": False, "ep": clean_ep,
                "error": f"research page src/{clean_ep}.md not found"}
    raw_text = md_path.read_text(encoding="utf-8")
    marker_regex = re.compile(r'<!-- LISTEN_BUTTONS_START -->.*?<!-- LISTEN_BUTTONS_END -->', re.DOTALL)
    page_updated = False
    if marker_regex.search(raw_text):
        updated_text = marker_regex.sub(new_block, raw_text)
    else:
        legacy_regex = re.compile(r'<center><a href="https://open\.spotify\.com/[^"]+".*?</center>', re.DOTALL)
        if legacy_regex.search(raw_text):
            updated_text = legacy_regex.sub(new_block, raw_text)
        elif '<!-- SOCIALS_END -->' in raw_text:
            updated_text = raw_text.replace('<!-- SOCIALS_END -->', f"{new_block}\n\n<!-- SOCIALS_END -->")
        else:
            updated_text = raw_text + f"\n\n{new_block}\n"
    if updated_text != raw_text:
        md_path.write_text(updated_text, encoding="utf-8")
        page_updated = True
    import build_listen_pages as _blp
    art = _blp.build_listen_page(clean_ep, src_dir=sdir,
                                 hub_root=hub_root, listen_dir=listen_dir)
    if not art.get("ok"):
        return {"success": False, "ep": clean_ep,
                "error": f"research page updated; listen artifact refused: {art.get('reason')}",
                "page_updated": page_updated, "artifact": None,
                "buttons": [k for k in verified]}
    return {"success": True, "ep": clean_ep,
            "buttons": [k for k in verified],
            "page_updated": page_updated,
            "artifact": art.get("path"), "artifact_changed": art.get("changed"),
            "message": f"Episode {clean_ep} links published "
                       f"({', '.join(k for k in verified)})."}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python update_listen_buttons.py <episode_num_or_slug>")
        sys.exit(1)
    ep = sys.argv[1]
    update_episode_listen_buttons(ep)
