#!/usr/bin/env python3
"""
Issue 260 — Left-list clips player generator (pilot: episode 252).

Layout per defect-specs/mocks/issue-260-left-list-player.html, compacted by
Issue 267 (mock issue-267-compact-clips-player-mobile.html): a flex row with
a narrow left clip list (260px, full-width stacked buttons, active button
dark #222/white) beside a square player stage (520px); the list scrolls
internally at the stage height (JS fit), caption below the player, social
links inside the stage under the caption. No autoplay, no embeds. Mobile
(<=640px): column-reverse puts the player first, socials under it, the
picker below capped at 220px scroll.

Generator-first (carousel_sync pattern): render_player_block() is pure and
deterministic — the committed page block must equal its output byte for
byte. Migrate with migrate_episode_page(); pilot migrates 252 only.
"""

import re
from pathlib import Path

LIST_WIDTH_PX = 260
STAGE_WIDTH_PX = 520

# Issue 263 (Option A: GitHub-presence) — the website set is derived from data,
# never from a hardcoded per-episode registry. The clip SET is the
# GitHub-tracked MP4s (see carousel_sync.website_clip_nums); the TITLES are the
# episode-plan titles verbatim, with exactly the two exceptions below.
#
# The exceptions are user-approved Issue-262 mock corrections (the mock is the
# design authority): 252-0 drops the plan's " (ASI)" suffix, 252-10 fixes the
# plan's "Elolution" typo. No other title deviates from the plan.
TITLE_CORRECTIONS = {
    (252, 0): "Artificial Survival Instinct",
    (252, 10): "AI Darwinian Evolution",
}

# Named rule (Issue 263, Option A): the website player lists exactly the clips
# whose MP4 is committed to GitHub under src/ddma/docs/episodes/<ep>/clips/.
WEBSITE_RULE = (
    "website set = clips with MP4 committed to GitHub "
    "under src/ddma/docs/episodes/<ep>/clips/ (git-tracked, non-empty)"
)


def clip_label(ep_num, clip_num, plan_title):
    """Player card label: "<ep>-<n> <title>" with Issue-262 corrections applied."""
    title = TITLE_CORRECTIONS.get((int(ep_num), int(clip_num)),
                                  str(plan_title or ""))
    return "%s-%s %s" % (ep_num, clip_num, title)


def build_derived_clips(ep_num, nums, plan_titles, src_overrides=None):
    """Build the player clip list from data: [(num, label, src)] in number order.

    nums: GitHub-tracked clip numbers (website set). plan_titles: {num: title}
    from the episode plan. A clip with no plan title gets "Clip <n>".
    src_overrides: optional {num: src} (Issue 283: vertical-priority src
    per clip). Default None reproduces the horizontal-only output exactly.
    """
    ep_num = str(ep_num)
    overrides = src_overrides or {}
    out = []
    for n in sorted(set(int(x) for x in nums)):
        title = plan_titles.get(n, "Clip %d" % n)
        src = overrides.get(n)
        if not src:
            src = "ddma/docs/episodes/%s/clips/%s-%d.mp4" % (ep_num, ep_num, n)
        out.append((n, clip_label(ep_num, n, title), src))
    return out


# Social links, preserved verbatim after the strip (were inside the old
# VIDEO_STRIP markers; the generator carries them so migration never drops them).
# 252 and 253 share the same socials line.
EP_SOCIALS_TRAILER = '<center><a href="https://www.tiktok.com/@shutoshabot" target="_blank" style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px; margin-right: 10px;">▶ TikTok ◀</a><a href="https://www.instagram.com/shutoshabot/" target="_blank" style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px; margin-right: 10px;">◈ Instagram ◈</a><a href="https://www.youtube.com/playlist?list=PLIX4sFsmu37q8rU8HKTLhdLPZQadcvx-K" target="_blank" style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px;">⫸ YouTube ⫷</a></center>'
EP252_TRAILER = EP_SOCIALS_TRAILER
EP253_TRAILER = EP_SOCIALS_TRAILER


def render_player_block(ep_num: int, clips, trailer: str = "",
                       formats=None) -> str:
    """Render the full VIDEO_STRIP block (style + list + stage + script).

    trailer: page-specific HTML preserved verbatim after the script
    (e.g. social links). Part of the deterministic output.
    formats: optional {clip_num: "vertical" | "horizontal"} (Issue 284).
    None (or no vertical entry) reproduces the legacy square-stage output
    byte for byte — pre-253 pages stay untouched.
    """
    clips = list(clips)
    formats = {int(k): v for k, v in (formats or {}).items()}
    vertical = {num for num, _t, _s in clips
                if formats.get(int(num)) == "vertical"}
    legacy = not vertical
    if legacy:
        stage_css = "width: 100%; aspect-ratio: 1/1; object-fit: contain; background: #000;"
    else:
        # Per-clip stage (Issue 284): the video element carries the aspect;
        # vertical clips play 9:16 full-height, horizontal fallback 16:9.
        stage_css = ("width: 100%%; aspect-ratio: %s; object-fit: contain; "
                     "background: #000; max-width: 100%%; height: auto;"
                     % ("9/16" if formats.get(int(clips[0][0])) == "vertical"
                        else "16/9"))
    lines = [
        "<style>",
        "  .oph-cliplist-wrap { display: flex; gap: 16px; align-items: stretch; font-family: sans-serif; }",
        "  .oph-cliplist { width: %dpx; flex: 0 0 auto; min-height: 0; overflow-y: auto; }" % LIST_WIDTH_PX,
        "  .oph-clipbtn { display: block; width: 100%; text-align: left; font-size: 13px;",
        "    padding: 8px 12px; margin: 0 0 6px 0; border-radius: 6px;",
        "    border: 1px solid #555; background: transparent; color: #ccc; cursor: pointer; }",
        "  .oph-clipbtn-active { background: #222; color: #fff; border-color: #fff; font-weight: bold; }",
        "  .oph-clipstage { width: %dpx; max-width: 100%%; }" % STAGE_WIDTH_PX,
        "  @media (max-width: 640px) {",
        "    .oph-cliplist-wrap { flex-direction: column-reverse; }",
        "    .oph-cliplist { width: 100%; max-height: 220px; }",
        "    .oph-clipstage { width: 100%; }",
        "  }",
        "</style>",
        '<div class="oph-cliplist-wrap">',
        '  <div class="oph-cliplist">',
    ]
    for i, (num, title, _src) in enumerate(clips):
        active = " oph-clipbtn-active" if i == 0 else ""
        # onclick takes the array index (select() indexes the clips array);
        # data-clip carries the episode clip number.
        lines.append(
            '    <button class="oph-clipbtn%s" data-clip="%d" '
            'onclick="window.oph_clip_select(%d)">%s</button>'
            % (active, num, i, title))
    first_src, first_cap = clips[0][2], clips[0][1]
    lines += [
        "  </div>",
        '  <div class="oph-clipstage">',
        '    <div style="border-radius: 12px; overflow: hidden; background: #000; box-shadow: 0 4px 15px rgba(0,0,0,0.3);">',
        '      <video id="oph-clip-player" controls playsinline preload="metadata" style="%s">'
        % stage_css,
        '        <source id="oph-clip-source" src="%s" type="video/mp4">' % first_src,
        "      </video>",
        '      <div id="oph-clip-caption" style="background: #1a1a1a; color: #ccc; display: flex; align-items: center; justify-content: center; font-family: monospace; font-size: 12px; border-top: 1px solid #333; padding: 10px;">%s</div>'
        % first_cap,
        "    </div>",
    ]
    if trailer:
        lines += [
            "    <!-- OPH_SOCIALS_START -->",
            "    " + trailer,
            "    <!-- OPH_SOCIALS_END -->",
        ]
    lines += [
        "  </div>",
        "</div>",
        "<script>",
        "  window.OPH_CLIPS_%d = [" % ep_num,
    ]
    for num, title, src in clips:
        if not legacy and int(num) in vertical:
            lines.append('    { src: "%s", cap: "%s", v: 1 },' % (src, title))
        else:
            lines.append('    { src: "%s", cap: "%s" },' % (src, title))
    lines += [
        "  ];",
        "  window.oph_clip_select = window.oph_clip_select || function(n) {",
        "    var clips = window.OPH_CLIPS_%d;" % ep_num,
        "    if (!clips || n < 0 || n >= clips.length) return;",
        '    var player = document.getElementById("oph-clip-player");',
        '    var source = document.getElementById("oph-clip-source");',
        '    var caption = document.getElementById("oph-clip-caption");',
        "    if (!player || !source) return;",
        '    source.setAttribute("src", clips[n].src);',
    ]
    if not legacy:
        # Issue 284: the stage follows the clip format — 9:16 for vertical
        # (full height, contain = no squish, no pillarbox), 16:9 fallback.
        lines += [
            "    player.style.aspectRatio = clips[n].v ? '9 / 16' : '16 / 9';",
        ]
    lines += [
        "    player.load();",
        "    if (caption) caption.textContent = clips[n].cap;",
        '    var btns = document.querySelectorAll(".oph-cliplist .oph-clipbtn");',
        "    for (var i = 0; i < btns.length; i++) {",
        "      if (i === n) btns[i].classList.add(\"oph-clipbtn-active\");",
        "      else btns[i].classList.remove(\"oph-clipbtn-active\");",
        "    }",
        "    if (btns[n] && btns[n].scrollIntoView) {",
        "      try { btns[n].scrollIntoView({ block: 'nearest' }); } catch (e) {}",
        "    }",
    ]
    if not legacy:
        # Issue 284: the stage height changed with the aspect — re-fit the
        # list so the full clip index stays beside the taller stage.
        lines += [
            "    if (window.oph_clip_fit) window.oph_clip_fit();",
        ]
    lines += [
        "  };",
        "  window.oph_clip_fit = window.oph_clip_fit || function() {",
        "    var narrow = window.innerWidth <= 640;",
        "    var wraps = document.querySelectorAll('.oph-cliplist-wrap');",
        "    for (var w = 0; w < wraps.length; w++) {",
        "      var wrap = wraps[w];",
        "      var list = (wrap && wrap.querySelector) ? wrap.querySelector('.oph-cliplist') : null;",
        "      var stage = (wrap && wrap.querySelector) ? wrap.querySelector('.oph-clipstage') : null;",
        "      if (!list || !stage || !stage.offsetHeight) continue;",
        "      if (narrow) { list.style.maxHeight = ''; continue; }",
        "      list.style.maxHeight = stage.offsetHeight + 'px';",
        "    }",
        "  };",
        "  window.oph_clip_fit();",
        "  try {",
        "    var ab = document.querySelector ? document.querySelector('.oph-cliplist .oph-clipbtn-active') : null;",
        "    if (ab && ab.scrollIntoView) ab.scrollIntoView({ block: 'nearest' });",
        "  } catch (e) {}",
        "  if (document.readyState === 'complete') { window.oph_clip_fit(); }",
        "  else if (window.addEventListener) {",
        "    window.addEventListener('load', window.oph_clip_fit);",
        "    window.addEventListener('resize', window.oph_clip_fit);",
        "  }",
        "</script>",
    ]
    return "\n".join(lines) + "\n"


def migrate_episode_page(src_path, ep_num: int, clips, trailer: str = "",
                         formats=None) -> dict:
    """Replace the VIDEO_STRIP block with the generator output (pilot: 252).

    formats threads through to render_player_block (Issue 285: the legacy
    derive path now resolves verticals itself, so a bare migrate can no
    longer silently downgrade a vertical page to horizontal).
    """
    p = Path(src_path)
    text = p.read_text(encoding="utf-8")
    marker = re.compile(r"<!-- VIDEO_STRIP_START -->.*?<!-- VIDEO_STRIP_END -->",
                        flags=re.DOTALL)
    if not marker.search(text):
        return {"ok": False, "reason": "no VIDEO_STRIP markers"}
    block = render_player_block(ep_num, clips, trailer=trailer,
                                formats=formats)
    updated = marker.sub("<!-- VIDEO_STRIP_START -->\n" + block + "<!-- VIDEO_STRIP_END -->",
                         text)
    if updated == text:
        return {"ok": True, "changed": False, "path": str(p)}
    p.write_text(updated, encoding="utf-8")
    return {"ok": True, "changed": True, "path": str(p)}


EPISODE_TRAILERS = {
    252: EP252_TRAILER,
    253: EP253_TRAILER,
}


def _repo_plan_titles(repo_root, ep_num):
    """Plan titles from the repo copy (published plan first, then project plan)."""
    import json
    ep_num = str(ep_num)
    cands = [
        Path(repo_root) / "src" / "ddma" / "docs" / "episodes" / ep_num / "plan.json",
        Path(repo_root) / "ddma" / "projects" / ("episode_%s" % ep_num) / "plan.json",
    ]
    for p in cands:
        if not p.is_file():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        clips = raw if isinstance(raw, list) else (raw.get("parts") or raw.get("clips") or [])
        out = {}
        for c in clips:
            if not isinstance(c, dict):
                continue
            n = c.get("num", c.get("part_number"))
            if n is None or not c.get("title"):
                continue
            try:
                out[int(n)] = str(c.get("title"))
            except (TypeError, ValueError):
                continue
        return out
    return {}


def _git_tracked_clip_nums(repo_root, ep_num):
    """GitHub-tracked clip numbers for the episode (git ls-files; disk fallback)."""
    import subprocess
    ep_num = str(ep_num)
    clips_rel = "src/ddma/docs/episodes/%s/clips" % ep_num
    try:
        r = subprocess.run(["git", "ls-files", clips_rel], cwd=str(repo_root),
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            import re
            pat = re.compile(r"^src/ddma/docs/episodes/%s/clips/%s-(\d+)\.mp4$"
                             % (re.escape(ep_num), re.escape(ep_num)))
            nums = []
            for line in r.stdout.splitlines():
                m = pat.match(line.strip())
                if m:
                    nums.append(int(m.group(1)))
            if nums:
                return sorted(set(nums)), "git-tracked"
    except Exception:
        pass
    clips_dir = Path(repo_root) / "src" / "ddma" / "docs" / "episodes" / ep_num / "clips"
    nums = []
    if clips_dir.is_dir():
        import re
        pat = re.compile(r"^%s-(\d+)\.mp4$" % re.escape(ep_num))
        for name in sorted(p.name for p in clips_dir.iterdir()):
            m = pat.match(name)
            if m:
                nums.append(int(m.group(1)))
    return sorted(set(nums)), "disk"


def _manifest_module():
    """Lazy import of ddma/carousel_sync.py (Issue 285: vertical-aware derive).

    Module-level import would cycle (carousel_sync lazily imports this
    module). Returns None outside a full repo checkout.
    """
    import sys
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ddma"))
        import carousel_sync as _cs
        return _cs
    except Exception:
        return None
    finally:
        try:
            sys.path.remove(str(Path(__file__).resolve().parent.parent / "ddma"))
        except ValueError:
            pass


def derive_episode_clips(repo_root, ep_num):
    """Issue-263 derived website set + Issue-285 vertical awareness.

    Returns (clips, meta); meta gains "formats" ({num: vertical|horizontal}).
    At/above the vertical floor the set AND srcs come from the player
    manifest (vertical-first pickup); below it the legacy horizontal-only
    derivation is kept byte-for-byte.
    """
    cs = _manifest_module()
    if cs is not None:
        try:
            manifest = cs.player_manifest(repo_root, ep_num)
        except Exception:
            manifest = {"episode": str(ep_num), "clips": []}
        if any(c.get("format") == "vertical" for c in manifest.get("clips", [])):
            clips = [(c["num"], clip_label(ep_num, c["num"], c.get("title")),
                      c["src"]) for c in manifest["clips"]]
            formats = {c["num"]: c.get("format", "horizontal")
                       for c in manifest["clips"]}
            return clips, {"rule": WEBSITE_RULE + " + vertical-first manifest",
                           "website_source": "player-manifest",
                           "nums": [n for n, _, _ in clips],
                           "formats": formats}
    nums, source = _git_tracked_clip_nums(repo_root, ep_num)
    titles = _repo_plan_titles(repo_root, ep_num)
    clips = build_derived_clips(ep_num, nums, titles)
    return clips, {"rule": WEBSITE_RULE, "website_source": source,
                   "nums": [n for n, _, _ in clips],
                   "formats": {n: "horizontal" for n, _, _ in clips}}


if __name__ == "__main__":
    import sys
    root = Path(__file__).resolve().parent.parent
    if len(sys.argv) < 2 or sys.argv[1] not in ("252", "253"):
        print("Usage: python clips_player.py <252|253>  (migrated episodes only)")
        sys.exit(1)
    ep = int(sys.argv[1])
    clips, meta = derive_episode_clips(root, ep)
    trailer = EPISODE_TRAILERS[ep]
    res = migrate_episode_page(root / "src" / ("%d.md" % ep), ep, clips,
                               trailer=trailer,
                               formats=meta.get("formats"))
    print({**res, "website_source": meta["website_source"], "clips": len(clips)})
    sys.exit(0 if res.get("ok") else 1)
