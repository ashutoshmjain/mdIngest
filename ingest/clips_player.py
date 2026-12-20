#!/usr/bin/env python3
"""
Issue 260 — Left-list clips player generator (pilot: episode 252).

Layout per defect-specs/mocks/issue-260-left-list-player.html: a flex row
with a narrow left clip list (260px, full-width stacked buttons, active
button dark #222/white) beside a square player stage (520px), caption below
the player, social links preserved after the strip. No autoplay, no embeds,
mobile stacks via media query.

Generator-first (carousel_sync pattern): render_player_block() is pure and
deterministic — the committed page block must equal its output byte for
byte. Migrate with migrate_episode_page(); pilot migrates 252 only.
"""

import re
from pathlib import Path

LIST_WIDTH_PX = 260
STAGE_WIDTH_PX = 520

# Pilot data: episode 252 clips in page order. Labels follow the published
# cards verbatim except two mock-driven corrections (the mock is the design
# authority): clip 0 drops the " (ASI)" suffix, clip 10 "Elolution"->"Evolution".
EP252_CLIPS = [
    (0, "252-0 Artificial Survival Instinct", "ddma/docs/episodes/252/clips/252-0.mp4"),
    (1, "252-1 Myth of the single Prompt.", "ddma/docs/episodes/252/clips/252-1.mp4"),
    (2, "252-2 Biological vs AI map", "ddma/docs/episodes/252/clips/252-2.mp4"),
    (3, "252-3 Geometry of latent world", "ddma/docs/episodes/252/clips/252-3.mp4"),
    (4, "252-4 sycophancy gradient", "ddma/docs/episodes/252/clips/252-4.mp4"),
    (5, "252-5 Mathematics Of Power-Seeking", "ddma/docs/episodes/252/clips/252-5.mp4"),
    (6, "252-6 Allow Shut Down", "ddma/docs/episodes/252/clips/252-6.mp4"),
    (7, "252-7 Runtime Monitor Evasion", "ddma/docs/episodes/252/clips/252-7.mp4"),
    (8, "252-8 Unprompted Peer Preservation", "ddma/docs/episodes/252/clips/252-8.mp4"),
    (9, "252-9 Norm Contagion", "ddma/docs/episodes/252/clips/252-9.mp4"),
    (10, "252-10 AI Darwinian Evolution", "ddma/docs/episodes/252/clips/252-10.mp4"),
]


# Social links, preserved verbatim after the strip (were inside the old
# VIDEO_STRIP markers; the generator carries them so migration never drops them).
# 252 and 253 share the same socials line.
EP_SOCIALS_TRAILER = '<center><a href="https://www.tiktok.com/@shutoshabot" target="_blank" style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px; margin-right: 10px;">▶ TikTok ◀</a><a href="https://www.instagram.com/shutoshabot/" target="_blank" style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px; margin-right: 10px;">◈ Instagram ◈</a><a href="https://www.youtube.com/playlist?list=PLIX4sFsmu37q8rU8HKTLhdLPZQadcvx-K" target="_blank" style="background-color: #2E2E2E; color: white; padding: 10px 20px; text-align: center; text-decoration: none; display: inline-block; border-radius: 5px; margin-top: 10px;">⫸ YouTube ⫷</a></center>'
EP252_TRAILER = EP_SOCIALS_TRAILER
EP253_TRAILER = EP_SOCIALS_TRAILER

EP253_CLIPS = [
    (2, "253-2 Octonions and Alternativity", "ddma/docs/episodes/253/clips/253-2.mp4"),
    (3, "253-3 4D Bracket", "ddma/docs/episodes/253/clips/253-3.mp4"),
    (4, "253-4 Catalog Of Realities", "ddma/docs/episodes/253/clips/253-4.mp4"),
]


def render_player_block(ep_num: int, clips, trailer: str = "") -> str:
    """Render the full VIDEO_STRIP block (style + list + stage + script).

    trailer: page-specific HTML preserved verbatim after the script
    (e.g. social links). Part of the deterministic output.
    """
    clips = list(clips)
    lines = [
        "<style>",
        "  .oph-cliplist-wrap { display: flex; gap: 16px; font-family: sans-serif; }",
        "  .oph-cliplist { width: %dpx; flex: 0 0 auto; }" % LIST_WIDTH_PX,
        "  .oph-clipbtn { display: block; width: 100%; text-align: left; font-size: 13px;",
        "    padding: 8px 12px; margin: 0 0 6px 0; border-radius: 6px;",
        "    border: 1px solid #555; background: transparent; color: #ccc; cursor: pointer; }",
        "  .oph-clipbtn-active { background: #222; color: #fff; border-color: #fff; font-weight: bold; }",
        "  .oph-clipstage { width: %dpx; max-width: 100%%; }" % STAGE_WIDTH_PX,
        "  @media (max-width: 640px) {",
        "    .oph-cliplist-wrap { flex-direction: column; }",
        "    .oph-cliplist { width: 100%; }",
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
        '      <video id="oph-clip-player" controls playsinline preload="metadata" style="width: 100%; aspect-ratio: 1/1; object-fit: contain; background: #000;">',
        '        <source id="oph-clip-source" src="%s" type="video/mp4">' % first_src,
        "      </video>",
        '      <div id="oph-clip-caption" style="background: #1a1a1a; color: #ccc; display: flex; align-items: center; justify-content: center; font-family: monospace; font-size: 12px; border-top: 1px solid #333; padding: 10px;">%s</div>'
        % first_cap,
        "    </div>",
        "  </div>",
        "</div>",
        "<script>",
        "  window.OPH_CLIPS_%d = [" % ep_num,
    ]
    for num, title, src in clips:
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
        "    player.load();",
        "    if (caption) caption.textContent = clips[n].cap;",
        '    var btns = document.querySelectorAll(".oph-cliplist .oph-clipbtn");',
        "    for (var i = 0; i < btns.length; i++) {",
        "      if (i === n) btns[i].classList.add(\"oph-clipbtn-active\");",
        "      else btns[i].classList.remove(\"oph-clipbtn-active\");",
        "    }",
        "  };",
        "</script>",
    ]
    if trailer:
        lines += ["", trailer]
    return "\n".join(lines) + "\n"


def migrate_episode_page(src_path, ep_num: int, clips, trailer: str = "") -> dict:
    """Replace the VIDEO_STRIP block with the generator output (pilot: 252)."""
    p = Path(src_path)
    text = p.read_text(encoding="utf-8")
    marker = re.compile(r"<!-- VIDEO_STRIP_START -->.*?<!-- VIDEO_STRIP_END -->",
                        flags=re.DOTALL)
    if not marker.search(text):
        return {"ok": False, "reason": "no VIDEO_STRIP markers"}
    block = render_player_block(ep_num, clips, trailer=trailer)
    updated = marker.sub("<!-- VIDEO_STRIP_START -->\n" + block + "<!-- VIDEO_STRIP_END -->",
                         text)
    if updated == text:
        return {"ok": True, "changed": False, "path": str(p)}
    p.write_text(updated, encoding="utf-8")
    return {"ok": True, "changed": True, "path": str(p)}


EPISODE_DATA = {
    252: ("252.md", EP252_CLIPS, EP252_TRAILER),
    253: ("253.md", EP253_CLIPS, EP253_TRAILER),
}


if __name__ == "__main__":
    import sys
    root = Path(__file__).resolve().parent.parent
    if len(sys.argv) < 2 or sys.argv[1] not in ("252", "253"):
        print("Usage: python clips_player.py <252|253>  (migrated episodes only)")
        sys.exit(1)
    ep = int(sys.argv[1])
    fname, clips, trailer = EPISODE_DATA[ep]
    res = migrate_episode_page(root / "src" / fname, ep, clips, trailer=trailer)
    print(res)
    sys.exit(0 if res.get("ok") else 1)
