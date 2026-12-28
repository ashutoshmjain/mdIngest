"""Carousel sync for the episode-page clip carousel (publish time & backfill).

When a Cutroom clip publish succeeds, ``sync_carousel_card`` adds the
clip's card to ``src/<ep>.md`` inside the ``video-carousel-container``
div -- in clip-number order, in the EXACT existing card format -- or
bootstraps the canonical ``<!-- VIDEO_STRIP_START -->`` carousel block
when the episode page does not have one yet.

Called from the publish handler in ``scratch/run_curator.py`` after the
plan is flagged published and before the scoped publish commit, so the
``.md`` change rides the same commit as the clip.

Rules (per deepdive-spec-carousel-auto-sync.md, Issue 231 & Issue 263):
- NAMED RULE (Issue 263, Option A — GitHub-presence): the website set is
  exactly the clips whose MP4 is committed to GitHub under
  ``src/ddma/docs/episodes/<ep>/clips/`` (git-tracked, non-empty).
  ``sync_carousel_card`` (single-clip, called from the publish path) and
  ``sync_episode_carousel`` (backfill) apply the SAME rule. Intentional
  difference, explicit: single-clip additionally requires plan
  ``published:true`` because it runs inside the publish flow (the clip's
  MP4 rides the same publish commit, so GitHub presence is atomic);
  backfill never checks the publish flag.
- hub-first plan lookup: checks canonical dd_hub plan, then published
  ``src/ddma/docs/episodes/<ep>/plan.json``, then local
  ``ddma/projects/episode_<ep>/plan.json``.
- line-ending preserving: respects both CRLF (Windows) and LF (WSL/Linux)
  episode markdown files without corrupting line endings.
- preconditions: the compiled mp4 is in the website set (single-clip: on
  disk now, riding the publish commit) AND (for single-clip publish sync)
  the plan marks the clip ``published:true``. Otherwise no card is added
  and the reason is reported (a card with a dead video is never allowed).
- idempotent: an existing card (same ``<video src>`` / same player block)
  is reported "already present", never duplicated.
- add-only: never removes a card, never reorders existing cards,
  never touches other episodes, the Reels tab, or the Research tab.
- player-aware (Issue 263): on a left-list player page
  (``oph-cliplist-wrap`` + ``window.OPH_CLIPS_<ep>``) the sync rebuilds the
  player block in place via the ``clips_player`` generator (titles from the
  plan + Issue-262 corrections, socials trailer preserved, byte-identical
  rerun). It NEVER bootstraps an old carousel above/below a player.
  Old-carousel (pre-252, unmigrated) pages keep the card-insert behavior.
- read-only status check: ``check_carousel_sync_status`` never writes or
  heals files on disk. It reports the website set under ``website_clips``
  (repo MP4 presence is NOT called "published" anymore) plus a divergence
  report (plan-ready vs website vs page) with copyable lines.
"""
import html as _html
import io
import json
import os
import re

CARD_OPEN = ('  <div style="flex: 0 0 60%; scroll-snap-align: center; '
             'position: relative; border-radius: 12px; overflow: hidden; '
             'background: #000; aspect-ratio: 1/1; display: flex; '
             'flex-direction: column; '
             'box-shadow: 0 4px 15px rgba(0,0,0,0.3);">')
VIDEO = ('    <video src="ddma/docs/episodes/{ep}/clips/{ep}-{n}.mp4" '
         'style="width: 100%; height: 85%; object-fit: contain;" '
         'playsinline loop preload="auto" muted autoplay></video>')
LABEL = ('    <div style="height: 15%; background: #1a1a1a; color: #ccc; '
         'display: flex; align-items: center; justify-content: center; '
         'font-family: monospace; font-size: 12px; '
         'border-top: 1px solid #333;">{ep}-{n} {title}</div>')
BUTTON = ('    <button class="vid-toggle" '
          'onclick="window.oph_play_toggle(this)" style="position: absolute; '
          'top: 10px; right: 10px; background: rgba(0,0,0,0.8); '
          'color: white; border: 2px solid white; border-radius: 50%; '
          'width: 45px; height: 45px; cursor: pointer; font-size: 22px; '
          'z-index: 100;">\U0001f507</button>')
CARD_CLOSE = '  </div>'
NL = '\r\n'
CARD_SRC_RE = r'<video src="ddma/docs/episodes/%s/clips/%s-%s\.mp4"'

SOCIAL_BAR = (
    '<center>'
    '<a href="https://www.tiktok.com/@shutoshabot" target="_blank" '
    'style="background-color: #2E2E2E; color: white; padding: 10px 20px; '
    'text-align: center; text-decoration: none; display: inline-block; '
    'border-radius: 5px; margin-top: 10px; margin-right: 10px;">▶ TikTok ◀</a>'
    '<a href="https://www.instagram.com/shutoshabot/" target="_blank" '
    'style="background-color: #2E2E2E; color: white; padding: 10px 20px; '
    'text-align: center; text-decoration: none; display: inline-block; '
    'border-radius: 5px; margin-top: 10px; margin-right: 10px;">◈ Instagram ◈</a>'
    '<a href="https://www.youtube.com/playlist?list=PLIX4sFsmu37q8rU8HKTLhdLPZQadcvx-K" target="_blank" '
    'style="background-color: #2E2E2E; color: white; padding: 10px 20px; '
    'text-align: center; text-decoration: none; display: inline-block; '
    'border-radius: 5px; margin-top: 10px;">⫸ YouTube ⫷</a>'
    '</center>'
)


def _detect_nl(text):
    """Detect dominant line ending of an existing file."""
    return '\r\n' if '\r\n' in text else '\n'


def render_card(ep_num, clip_num, title, nl=NL):
    safe_title = _html.escape(str(title)) if title else ''
    return nl.join([
        CARD_OPEN,
        VIDEO.format(ep=ep_num, n=clip_num),
        LABEL.format(ep=ep_num, n=clip_num, title=safe_title),
        BUTTON,
        CARD_CLOSE,
    ])


def render_video_strip(cards_joined, nl=NL):
    """Build the canonical VIDEO_STRIP block using the target newline style."""
    lines = [
        '<!-- VIDEO_STRIP_START -->',
        '<div class="video-carousel-container" style="display: flex; overflow-x: auto; scroll-snap-type: x mandatory; gap: 15px; padding: 20px 0; scroll-behavior: smooth;">',
        cards_joined,
        '</div>',
        '',
        SOCIAL_BAR,
        '',
        '<script>',
        '  window.oph_play_toggle = window.oph_play_toggle || function(btn) {',
        '    const parent = btn.parentElement;',
        '    const vid = parent.querySelector("video");',
        '    const container = btn.closest(".video-carousel-container");',
        '    if (vid.paused || vid.muted) {',
        '      container.querySelectorAll("video").forEach(v => { v.pause(); v.muted = true; v.parentElement.querySelector(".vid-toggle").innerText = "\U0001f507"; });',
        '      vid.muted = false; vid.volume = 1.0;',
        '      vid.play().then(() => { btn.innerText = "\U0001f50a"; }).catch(e => console.error(e));',
        '    } else {',
        '      vid.pause(); vid.muted = true; btn.innerText = "\U0001f507";',
        '    }',
        '  };',
        '</script>',
        '<!-- VIDEO_STRIP_END -->',
    ]
    return nl.join(lines)


def _read(path):
    with io.open(path, 'r', encoding='utf-8', newline='') as fh:
        return fh.read()


def _write(path, text, nl):
    if nl == '\r\n':
        assert text.count('\n') == text.count('\r\n'), \
            'bare LF would corrupt %s' % path
    with io.open(path, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)


def _resolve_hub_root(hub_root=None):
    if hub_root:
        return str(hub_root)
    try:
        import dd_hub_sync
        root = dd_hub_sync.get_dd_hub_root()
        if root:
            return str(root)
    except Exception:
        pass
    env = os.environ.get('DD_HUB_ROOT', '').strip()
    return env if env else None


def _load_plan_clips(repo_root, ep_num, hub_root=None):
    """Load episode plan clips list hub-first, returning (clips_list, source_path)."""
    ep_num = str(ep_num)
    candidates = []
    resolved_hub = _resolve_hub_root(hub_root)
    if resolved_hub:
        candidates.append(os.path.join(resolved_hub, 'episodes', ep_num, 'plan.json'))
    candidates.append(os.path.join(repo_root, 'src', 'ddma', 'docs', 'episodes', ep_num, 'plan.json'))
    candidates.append(os.path.join(repo_root, 'ddma', 'projects', 'episode_%s' % ep_num, 'plan.json'))

    for path in candidates:
        if os.path.isfile(path):
            with io.open(path, encoding='utf-8-sig') as fh:
                raw = json.load(fh)
            if isinstance(raw, list):
                clips = [c for c in raw if isinstance(c, dict)]
            elif isinstance(raw, dict):
                clips = [c for c in (raw.get('parts') or raw.get('clips') or []) if isinstance(c, dict)]
            else:
                clips = []
            return clips, path
    return None, candidates[-1]


def _clip_number(c):
    n = c.get('num')
    if n is None:
        n = c.get('part_number')
    return n


def _plan_clip(repo_root, ep_num, clip_num, hub_root=None):
    clips, plan_path = _load_plan_clips(repo_root, ep_num, hub_root=hub_root)
    if clips is None:
        return None, 'plan not found: %s' % plan_path
    for c in clips:
        if str(_clip_number(c)) == str(clip_num):
            return c, ''
    return None, 'clip %s not in %s' % (clip_num, plan_path)


def _clips_player(repo_root):
    """Lazy import of ingest/clips_player.py (Issue 263 derived website set)."""
    import sys
    ing = os.path.join(str(repo_root), 'ingest')
    if ing not in sys.path:
        sys.path.insert(0, ing)
    import clips_player as _cp
    return _cp


def _plan_title_map(repo_root, ep_num, hub_root=None):
    """{clip_num: title} from the hub-first episode plan (Issue 263 title source)."""
    clips, plan_path = _load_plan_clips(repo_root, ep_num, hub_root=hub_root)
    titles = {}
    if clips:
        for c in clips:
            n = _clip_number(c)
            if n is None or not c.get('title'):
                continue
            try:
                titles[int(n)] = str(c.get('title'))
            except (TypeError, ValueError):
                continue
    return titles, plan_path


def plan_ready_nums(repo_root, ep_num, hub_root=None):
    """Clips the plan marks ready: locked AND mosaic_run_id present.

    Returns (sorted_nums, plan_path_or_None). Never raises for a missing plan.
    """
    clips, plan_path = _load_plan_clips(repo_root, ep_num, hub_root=hub_root)
    if not clips:
        return [], None
    out = []
    for c in clips:
        n = _clip_number(c)
        if n is None:
            continue
        if c.get('locked') and c.get('mosaic_run_id'):
            try:
                out.append(int(n))
            except (TypeError, ValueError):
                continue
    return sorted(set(out)), plan_path


def _insert_video_strip(text, strip_block, nl):
    """Insert a brand-new VIDEO_STRIP block right after the H1 + optional SIDEBAR_TITLE."""
    pattern = (
        r'(?m)^(?:#\s+[^\r\n]+(?:\r?\n)+)'
        r'(?:<!--\s*SIDEBAR_TITLE:[^\r\n]+-->(?:\r?\n)+)?'
    )
    m_h1 = re.search(pattern, text)
    if m_h1:
        pos = m_h1.end()
        return text[:pos] + strip_block + nl + nl + text[pos:]
    return strip_block + nl + nl + text


def _insert_card_into_text(text, ep_num, clip_num, title, nl):
    """Insert one card into text (bootstrapping VIDEO_STRIP if missing).

    Returns (new_text, status, detail).
    """
    ep_num, clip_num = str(ep_num), str(clip_num)
    src_re = CARD_SRC_RE % (re.escape(ep_num), re.escape(ep_num), re.escape(clip_num))
    if re.search(src_re, text):
        return text, 'already present', '%s-%s card present' % (ep_num, clip_num)

    new_card = render_card(ep_num, clip_num, title, nl=nl)
    m = re.search(
        r'(<div class="video-carousel-container"[^>]*>'
        r'\r?\n)(.*?)(\r?\n</div>\r?\n\r?\n<center>)',
        text,
        re.DOTALL,
    )
    if not m:
        strip_block = render_video_strip(new_card, nl=nl)
        new_text = _insert_video_strip(text, strip_block, nl)
        return new_text, 'card added', '%s-%s %s (bootstrapped carousel)' % (ep_num, clip_num, title)

    head, body, tail = m.group(1), m.group(2), m.group(3)
    existing = re.findall(
        r'<video src="ddma/docs/episodes/%s/clips/%s-(\d+)\.mp4"'
        % (re.escape(ep_num), re.escape(ep_num)),
        body,
    )
    if existing:
        first = existing[0]
        lab = re.search(r'>%s-%s (.*?)</div>' % (re.escape(ep_num), re.escape(first)), body)
        raw_lab = _html.unescape(lab.group(1)) if lab else ''
        probe = render_card(ep_num, first, raw_lab, nl=nl)
        if not body.lstrip('\r\n').startswith(probe):
            reason = 'card format drift in src/%s.md' % ep_num
            return text, 'not added (%s)' % reason, reason

    nums = sorted(int(n) for n in existing)
    if not nums or int(clip_num) > nums[-1]:
        new_body = body + nl + new_card if body else new_card
        anchor_old = body + tail
        anchor_new = new_body + tail
    else:
        nxt = next(n for n in nums if n > int(clip_num))
        nxt_open = (
            CARD_OPEN + nl + ' ' * 4
            + '<video src="ddma/docs/episodes/%s/clips/%s-%d.mp4"' % (ep_num, ep_num, nxt)
        )
        idx = body.find(nxt_open)
        if idx < 0:
            reason = 'anchor card %s-%d not found' % (ep_num, nxt)
            return text, 'not added (%s)' % reason, reason
        new_body = body[:idx] + new_card + nl + body[idx:]
        anchor_old = head + body + tail
        anchor_new = head + new_body + tail

    if anchor_old not in text:
        reason = 'carousel anchor mismatch in src/%s.md' % ep_num
        return text, 'not added (%s)' % reason, reason
    if not nums or int(clip_num) > nums[-1]:
        new_text = text.replace(body + tail, new_body + tail, 1)
    else:
        new_text = text.replace(anchor_old, anchor_new, 1)
    return new_text, 'card added', '%s-%s %s' % (ep_num, clip_num, title)


def sync_carousel_card(repo_root, ep_num, clip_num, hub_root=None):
    """Add one carousel card; return (status, detail).

    status is one of "card added" / "already present" /
    "not added (reason)". Never raises for carousel-level problems
    (missing page, format drift); raises only on unreadable
    plan JSON or an unparseable write so the caller notices.
    """
    ep_num, clip_num = str(ep_num), str(clip_num)
    clip, err = _plan_clip(repo_root, ep_num, clip_num, hub_root=hub_root)
    if clip is None:
        return 'not added (%s)' % err, err
    if not clip.get('published'):
        reason = 'plan does not mark clip %s-%s published' % (
            ep_num, clip_num)
        return 'not added (%s)' % reason, reason
    title = clip.get('title') or ''
    if not title:
        reason = 'plan clip %s-%s has no title' % (ep_num, clip_num)
        return 'not added (%s)' % reason, reason
    mp4 = os.path.join(repo_root, 'src', 'ddma', 'docs', 'episodes',
                       ep_num, 'clips', '%s-%s.mp4' % (ep_num, clip_num))
    if not (os.path.isfile(mp4) and os.path.getsize(mp4) > 0):
        reason = 'mp4 missing: %s' % os.path.relpath(mp4, repo_root)
        return 'not added (%s)' % reason, reason
    page = os.path.join(repo_root, 'src', '%s.md' % ep_num)
    if not os.path.isfile(page):
        reason = 'no episode page: src/%s.md' % ep_num
        return 'not added (%s)' % reason, reason
    text = _read(page)
    nl = _detect_nl(text)
    if _page_has_player(text, ep_num):
        # Player page: rebuild the block in place from the manifest website
        # set plus this clip (its MP4 rides the same publish commit — GitHub
        # presence is atomic). The player.json manifest rides along (Issue
        # 283: same source for the page and Shutri Infographics). Never
        # bootstraps an old carousel.
        mchanged, _mpath, _manifest = write_player_manifest(
            repo_root, ep_num, hub_root=hub_root)
        new_text, changed, meta = _sync_player_page(text, repo_root, ep_num,
                                                    extra_nums=(int(clip_num),),
                                                    hub_root=hub_root, nl=nl)
        if not meta.get('ok'):
            reason = meta.get('error', 'player rebuild failed')
            return 'not added (%s)' % reason, reason
        if changed:
            _write(page, new_text, nl)
            return 'card added', '%s-%s %s (player block rebuilt%s)' % (
                ep_num, clip_num, title,
                ' + manifest' if mchanged else '')
        if mchanged:
            return 'card added', '%s-%s %s (manifest updated)' % (
                ep_num, clip_num, title)
        return 'already present', '%s-%s card present' % (ep_num, clip_num)
    new_text, status, detail = _insert_card_into_text(text, ep_num, clip_num, title, nl)
    if status == 'card added' and new_text != text:
        _write(page, new_text, nl)
    return status, detail


def website_clip_nums(repo_root, ep_num):
    """Issue-263 Option A website set: GitHub-tracked non-empty <ep>-<n>.mp4.

    Returns (sorted_nums, source) with source 'git-tracked' (authoritative:
    untracked local MP4s are NOT website clips) or 'disk' (fallback when git
    is unavailable, e.g. fixture trees — reported, never silent).
    A tracked file that is present on disk with size 0 is excluded.
    """
    import subprocess
    ep_num = str(ep_num)
    clips_rel = os.path.join('src', 'ddma', 'docs', 'episodes', ep_num, 'clips')
    try:
        r = subprocess.run(['git', 'ls-files', clips_rel], cwd=str(repo_root),
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            pat = re.compile(r'^src/ddma/docs/episodes/%s/clips/%s-(\d+)\.mp4$'
                             % (re.escape(ep_num), re.escape(ep_num)))
            nums = []
            for line in r.stdout.splitlines():
                m = pat.match(line.strip())
                if not m:
                    continue
                full = os.path.join(str(repo_root), 'src', 'ddma', 'docs',
                                    'episodes', ep_num, 'clips',
                                    '%s-%s.mp4' % (ep_num, m.group(1)))
                if os.path.isfile(full) and os.path.getsize(full) == 0:
                    continue
                nums.append(int(m.group(1)))
            return sorted(set(nums)), 'git-tracked'
    except Exception:
        pass
    clips_dir = os.path.join(str(repo_root), 'src', 'ddma', 'docs', 'episodes', ep_num, 'clips')
    if not os.path.isdir(clips_dir):
        return [], 'disk'
    pat = re.compile(r'^%s-(\d+)\.mp4$' % re.escape(ep_num))
    nums = []
    for name in os.listdir(clips_dir):
        m = pat.match(name)
        if not m:
            continue
        full = os.path.join(clips_dir, name)
        if os.path.isfile(full) and os.path.getsize(full) > 0:
            nums.append(int(m.group(1)))
    return sorted(set(nums)), 'disk'


# --------------------------------------------------------------------------
# Issue 283 — vertical-first player pickup (episode 253 onward).
#
# Priority per clip (ep >= VERTICAL_EPISODE_MIN): the published vertical
# (<ep>-<n>-vertical.mp4) when the plan flags it published AND the file is
# website-present, else the Cutroom horizontal (<ep>-<n>.mp4) fallback,
# else absent. "Published" for verticals is the explicit Publish-vertical
# plan flag — a re-render alone never flips the web pickup (last published
# vertical only). Episodes below the floor keep the horizontal-only rule
# byte-for-byte (pre-253 migration is out of scope).
# The episode page player block AND the player.json manifest are both
# derived from player_manifest() — one source for the page and for
# Shutri Infographics. No manual src edit: both publish paths rewrite
# the manifest + rebuild the page in the same commit.
# --------------------------------------------------------------------------
VERTICAL_EPISODE_MIN = 253

MANIFEST_RELPATH = 'src/ddma/docs/episodes/%s/player.json'

VERT_SRC_RE = r'<video src="ddma/docs/episodes/%s/clips/%s-(\d+)-vertical\.mp4"'


def _website_vertical_candidates(repo_root, ep_num):
    """Git-tracked non-empty <ep>-<n>-vertical.mp4 numbers (disk fallback).

    Mirrors website_clip_nums() (git-tracked authoritative, disk fallback,
    zero-size excluded) for the vertical names only.
    """
    import subprocess
    ep_num = str(ep_num)
    clips_rel = os.path.join('src', 'ddma', 'docs', 'episodes', ep_num, 'clips')
    pat = re.compile(r'^src/ddma/docs/episodes/%s/clips/%s-(\d+)-vertical\.mp4$'
                     % (re.escape(ep_num), re.escape(ep_num)))
    try:
        r = subprocess.run(['git', 'ls-files', clips_rel], cwd=str(repo_root),
                           capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            nums = []
            for line in r.stdout.splitlines():
                m = pat.match(line.strip())
                if not m:
                    continue
                full = os.path.join(str(repo_root), 'src', 'ddma', 'docs',
                                    'episodes', ep_num, 'clips',
                                    '%s-%s-vertical.mp4' % (ep_num, m.group(1)))
                if os.path.isfile(full) and os.path.getsize(full) == 0:
                    continue
                nums.append(int(m.group(1)))
            return sorted(set(nums)), 'git-tracked'
    except Exception:
        pass
    clips_dir = os.path.join(str(repo_root), 'src', 'ddma', 'docs',
                             'episodes', ep_num, 'clips')
    if not os.path.isdir(clips_dir):
        return [], 'disk'
    dpat = re.compile(r'^%s-(\d+)-vertical\.mp4$' % re.escape(ep_num))
    nums = []
    for name in os.listdir(clips_dir):
        m = dpat.match(name)
        if not m:
            continue
        full = os.path.join(clips_dir, name)
        if os.path.isfile(full) and os.path.getsize(full) > 0:
            nums.append(int(m.group(1)))
    return sorted(set(nums)), 'disk'


def website_vertical_nums(repo_root, ep_num):
    """Vertical-published clip numbers for the web player (Issue 283).

    Episodes below VERTICAL_EPISODE_MIN always return []. Otherwise the
    set is plan-flagged (vertical_published) AND website-present
    (git-tracked, non-empty) — the flag is set only by explicit Publish
    vertical, so a re-render alone never picks up.
    Returns (sorted_nums, source).
    """
    ep_num = str(ep_num)
    try:
        if int(ep_num) < VERTICAL_EPISODE_MIN:
            return [], 'below-vertical-floor'
    except (TypeError, ValueError):
        return [], 'below-vertical-floor'
    flagged = set()
    try:
        clips, _pp = _load_plan_clips(repo_root, ep_num)
        for c in clips or []:
            n = _clip_number(c)
            if n is None:
                continue
            if not c.get('vertical_published'):
                continue
            try:
                flagged.add(int(n))
            except (TypeError, ValueError):
                continue
    except Exception:
        pass
    present, psource = _website_vertical_candidates(repo_root, ep_num)
    return sorted(flagged.intersection(present)), 'flag+file(%s)' % psource


def assert_no_tracked_vertical_downgrade(repo_root, ep_num, hub_root=None):
    """Issue 287: tracked + flagged verticals the manifest does NOT list.

    Returns [clip nums] that are git-tracked AND plan-flagged
    vertical_published but missing from player_manifest()'s vertical set —
    the 253-6 shape (file committed, manifest horizontal). Publish paths
    must refuse on a non-empty return instead of committing the lie; the
    usual cause is computing the manifest before the file is staged.
    """
    ep_num = str(ep_num)
    try:
        clips, _pp = _load_plan_clips(repo_root, ep_num, hub_root=hub_root)
    except Exception:
        return []
    flagged = set()
    for c in clips or []:
        try:
            if c.get('vertical_published'):
                flagged.add(int(_clip_number(c)))
        except (TypeError, ValueError):
            continue
    import subprocess
    tracked = set()
    clips_rel = os.path.join('src', 'ddma', 'docs', 'episodes', ep_num, 'clips')
    pat = re.compile(r'^src/ddma/docs/episodes/%s/clips/%s-(\d+)-vertical\.mp4$'
                     % (re.escape(ep_num), re.escape(ep_num)))
    try:
        r = subprocess.run(['git', 'ls-files', '--staged', clips_rel],
                           cwd=str(repo_root), capture_output=True,
                           text=True, timeout=30)
        staged = set()
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                m = pat.match(line.strip())
                if m:
                    staged.add(int(m.group(1)))
        r = subprocess.run(['git', 'ls-files', clips_rel],
                           cwd=str(repo_root), capture_output=True,
                           text=True, timeout=30)
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                m = pat.match(line.strip())
                if m:
                    tracked.add(int(m.group(1)))
        tracked |= staged
    except Exception:
        pass
    # A file present on disk but not yet staged is a publish-in-flight, not
    # a downgrade — only report files git already knows about. NOTE: this
    # reads the ON-DISK player.json (not a fresh recompute) — the stale
    # disk state is exactly the 253-6 shape this guard exists to catch.
    try:
        with io.open(manifest_path(repo_root, ep_num), 'r',
                     encoding='utf-8') as fh:
            disk = json.load(fh)
        listed = set(c['num'] for c in disk.get('clips', [])
                     if c.get('format') == 'vertical')
    except Exception:
        listed = set()
    return sorted((flagged.intersection(tracked)) - listed)


def player_manifest(repo_root, ep_num, hub_root=None):
    """One player source for the episode page and Shutri Infographics.

    Returns {"episode", "clips": [{"num", "title", "src", "format"}]} with
    per-clip priority vertical > horizontal > absent (vertical only at/above
    VERTICAL_EPISODE_MIN). Titles are the plan titles verbatim. Never raises
    for missing data — missing pieces yield absent clips, never invented srcs.
    """
    ep_num = str(ep_num)
    titles, _plan_path = _plan_title_map(repo_root, ep_num, hub_root=hub_root)
    hnums, _hsource = website_clip_nums(repo_root, ep_num)
    vnums, _vsource = website_vertical_nums(repo_root, ep_num)
    vset = set(vnums)
    want = sorted(set(int(x) for x in hnums) | vset)
    clips = []
    for n in want:
        title = titles.get(n, "Clip %d" % n)
        if n in vset:
            src = ("ddma/docs/episodes/%s/clips/%s-%d-vertical.mp4"
                   % (ep_num, ep_num, n))
            fmt = "vertical"
        else:
            src = ("ddma/docs/episodes/%s/clips/%s-%d.mp4"
                   % (ep_num, ep_num, n))
            fmt = "horizontal"
        clips.append({"num": n, "title": title, "src": src,
                      "format": fmt})
    return {"episode": ep_num, "clips": clips}


def manifest_path(repo_root, ep_num):
    """Repo-absolute path of the episode's player manifest."""
    return os.path.join(str(repo_root), MANIFEST_RELPATH % str(ep_num))


def write_player_manifest(repo_root, ep_num, hub_root=None):
    """Write src/ddma/docs/episodes/<ep>/player.json from player_manifest().

    Idempotent (byte-identical rerun writes nothing). Returns
    (changed, path, manifest). Never raises for missing plan/page —
    an empty-clip manifest still writes so Infographics sees the episode.
    """
    ep_num = str(ep_num)
    manifest = player_manifest(repo_root, ep_num, hub_root=hub_root)
    text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    path = manifest_path(repo_root, ep_num)
    old = ""
    if os.path.isfile(path):
        old = _read(path)
    if old == text:
        return False, path, manifest
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)
    return True, path, manifest


def _list_page_clip_nums(text, ep_num):
    """Clip numbers shown on the episode page: old carousel AND player format.

    Parses ``<video src>`` cards, ``data-clip="<n>"`` buttons, and the
    ``window.OPH_CLIPS_<ep>`` array srcs — the union, so a player page like
    253 reads [2, 3, 4], not [first clip only].
    """
    ep_num = str(ep_num)
    found = re.findall(
        r'<video src="ddma/docs/episodes/%s/clips/%s-(\d+)\.mp4"'
        % (re.escape(ep_num), re.escape(ep_num)),
        text,
    )
    found += re.findall(r'data-clip="(\d+)"', text)
    m = re.search(r'window\.OPH_CLIPS_%s\s*=\s*\[(.*?)\];'
                  % re.escape(ep_num), text, re.DOTALL)
    if m:
        found += re.findall(
            r'ddma/docs/episodes/%s/clips/%s-(\d+)\.mp4'
            % (re.escape(ep_num), re.escape(ep_num)),
            m.group(1),
        )
    return sorted(set(int(n) for n in found))


def _page_has_player(text, ep_num):
    """True when the page carries the Issue-260 left-list player for this episode."""
    return ('oph-cliplist-wrap' in text
            and ('window.OPH_CLIPS_%s' % str(ep_num)) in text)


def _sync_player_page(text, repo_root, ep_num, extra_nums=(), hub_root=None, nl=None):
    """Rebuild the player block in place from the player manifest set.

    The set is the manifest website set (vertical-first at/above
    VERTICAL_EPISODE_MIN, horizontal-only below) ∪ extra_nums (extra covers
    the single-clip publish path, whose MP4 rides the same commit). Titles
    come from the hub-first plan + Issue-262 corrections; vertical clips
    resolve to their -vertical.mp4 src via the manifest (Issue 283); the
    existing trailer (socials) is preserved verbatim. Never bootstraps an
    old carousel.

    Returns (new_text, changed, meta) where meta carries added/before/after/
    trailer info. Raises nothing for page-shape problems — reports them in meta.
    """
    ep_num = str(ep_num)
    cp = _clips_player(repo_root)
    manifest = player_manifest(repo_root, ep_num, hub_root=hub_root)
    mset = set(c["num"] for c in manifest["clips"])
    _hnums, wsource = website_clip_nums(repo_root, ep_num)
    try:
        want = sorted(mset | set(int(x) for x in extra_nums))
    except (TypeError, ValueError):
        return text, False, {'ok': False, 'error': 'bad extra clip numbers: %r' % (extra_nums,)}
    titles, plan_path = _plan_title_map(repo_root, ep_num, hub_root=hub_root)
    overrides = {c["num"]: c["src"] for c in manifest["clips"]
                 if c.get("format") == "vertical"}
    formats = {c["num"]: c.get("format", "horizontal")
               for c in manifest["clips"]}
    derived = cp.build_derived_clips(ep_num, want, titles,
                                     src_overrides=overrides or None)

    m = re.search(r'<!-- VIDEO_STRIP_START -->(.*?)<!-- VIDEO_STRIP_END -->',
                  text, re.DOTALL)
    if not m:
        return text, False, {'ok': False,
                             'error': 'player page has no VIDEO_STRIP markers'}
    inner = m.group(1)
    # Issue 267: the socials trailer lives inside the stage between
    # OPH_SOCIALS markers; pre-267 pages carry it after the script.
    m_soc = re.search(r'<!-- OPH_SOCIALS_START -->(.*?)<!-- OPH_SOCIALS_END -->',
                      inner, re.DOTALL)
    if m_soc:
        trailer = m_soc.group(1).strip(' \t\r\n')
    elif '</script>' in inner:
        trailer = inner.split('</script>', 1)[1].strip(' \t\r\n')
    else:
        trailer = ''
    if not trailer:
        trailer = cp.EP_SOCIALS_TRAILER
    if nl is None:
        nl = _detect_nl(text)
    block = cp.render_player_block(int(ep_num), derived, trailer=trailer,
                                     formats=formats or None)
    block = block.replace('\n', nl)
    # Issue 285 guard: the rebuilt block must carry exactly the manifest's
    # srcs — a downgrade (vertical src replaced by horizontal) or a drop
    # (manifest clip missing from the block) fails the sync instead of
    # silently shipping a regressed page.
    block_srcs = set(re.findall(
        r'ddma/docs/episodes/%s/clips/%s-[^"\s]+\.mp4'
        % (re.escape(ep_num), re.escape(ep_num)), block))
    manifest_srcs = set(c["src"] for c in manifest["clips"])
    # extra_nums (single-clip publish path) legitimately add the new clip's
    # src ahead of the manifest rewrite — allow exactly those.
    allowed = set(manifest_srcs)
    for _n, _t, _s in derived:
        allowed.add(_s)
    if not block_srcs <= allowed or not manifest_srcs <= block_srcs:
        return text, False, {'ok': False,
                             'error': ('page/manifest src mismatch: block=%s manifest=%s'
                                       % (sorted(block_srcs), sorted(manifest_srcs)))}
    new_inner = nl + block
    if inner == new_inner:
        return text, False, {'ok': True, 'added': [], 'before': _list_page_clip_nums(text, ep_num),
                             'after': want, 'website_source': wsource,
                             'trailer': 'preserved', 'plan': plan_path}
    new_text = text[:m.start(1)] + new_inner + text[m.end(1):]
    before = _list_page_clip_nums(text, ep_num)
    return new_text, True, {'ok': True, 'added': [n for n in want if n not in before],
                            'before': before, 'after': want, 'website_source': wsource,
                            'trailer': 'preserved', 'plan': plan_path}


def staged_unpublished_clip_warnings(repo_root, hub_root=None):
    """Report-only guard (Issue 264, Req 7): staged clip MP4s whose plan clip
    lacks ``published:true``.

    A bulk ``git add src/`` must not carry unpublished clip MP4s to GitHub
    (that is how 253-2/3/4 leaked). Returns [warning strings]; never raises.
    Clips with no plan entry are skipped (cannot verify — no false alarms).
    hub_root pins the hub-first plan lookup (None = ambient resolution);
    pass an explicit hub so callers and tests are deterministic.
    """
    import subprocess
    try:
        r = subprocess.run(
            ['git', 'diff', '--cached', '--name-only', '--',
             'src/ddma/docs/episodes/*/clips/*.mp4'],
            cwd=str(repo_root), capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return []
        pat = re.compile(r'^src/ddma/docs/episodes/(\d+)/clips/\1-(\d+)\.mp4$')
        out = []
        for line in r.stdout.splitlines():
            m = pat.match(line.strip())
            if not m:
                continue
            ep_num, clip_num = m.group(1), m.group(2)
            try:
                clip, _err = _plan_clip(repo_root, ep_num, clip_num, hub_root=hub_root)
            except Exception:
                continue
            if clip is None:
                continue
            if not clip.get('published'):
                out.append(
                    'staged but not plan-published: src/ddma/docs/episodes/%s/clips/%s-%s.mp4 '
                    '(plan %s-%s has no published:true)' % (ep_num, ep_num, clip_num, ep_num, clip_num))
        return out
    except Exception:
        return []


def divergence_lines_for(repo_root, ep_num, hub_root=None):
    """Copyable divergence report lines: plan-ready vs website vs page.

    Read-only. A ready clip absent from the website and an unready clip
    present on the website are both named, never silently omitted/included.
    """
    return _divergence(repo_root, ep_num, hub_root=hub_root)[0]


def _divergence(repo_root, ep_num, hub_root=None):
    """(lines, info): divergence lines plus the machine-readable info dict."""
    ep_num = str(ep_num).replace('.md', '').lstrip('_')
    cp = _clips_player(repo_root)
    rule = cp.WEBSITE_RULE
    wnums, wsource = website_clip_nums(repo_root, ep_num)
    ready, plan_path = plan_ready_nums(repo_root, ep_num, hub_root=hub_root)
    page = os.path.join(repo_root, 'src', '%s.md' % ep_num)
    page_nums = _list_page_clip_nums(_read(page), ep_num) if os.path.isfile(page) else []
    ready_missing = [n for n in ready if n not in wnums]
    website_not_ready = [n for n in wnums if n not in ready]
    missing = [n for n in wnums if n not in page_nums]
    extra = [n for n in page_nums if n not in wnums]

    def _fmt(nums):
        return ', '.join(str(n) for n in nums) if nums else 'none'
    lines = [
        'rule: %s' % rule,
        'website source: %s' % wsource,
        'plan: %s' % (plan_path if plan_path else 'not found'),
        'plan-ready (locked+mosaic %s) missing from website: %s'
        % (_fmt(ready), _fmt(ready_missing)),
        'on website but not plan-ready: %s' % _fmt(website_not_ready),
        'on website but missing from page: %s' % _fmt(missing),
        'on page but not on website: %s' % _fmt(extra),
    ]
    info = {
        'rule': rule,
        'website_source': wsource,
        'plan_source': plan_path,
        'plan_ready_clips': ready,
        'ready_missing_from_website': ready_missing,
        'website_not_ready': website_not_ready,
    }
    return lines, info


def check_carousel_sync_status(repo_root, ep_num, hub_root=None):
    """Read-only check comparing the website set vs the episode page player/cards.

    Never writes, creates, or heals any file. The website set is the
    GitHub-tracked MP4s (``website_clips``) — repo presence is NOT called
    "published" anymore (Issue 263). ``divergence_lines`` names the
    plan-ready/website/page symmetric differences in copyable form.
    """
    ep_num = str(ep_num).replace('.md', '').lstrip('_')
    page = os.path.join(repo_root, 'src', '%s.md' % ep_num)
    has_page = os.path.isfile(page)
    website_nums, wsource = website_clip_nums(repo_root, ep_num)
    page_nums = _list_page_clip_nums(_read(page), ep_num) if has_page else []
    missing = [n for n in website_nums if n not in page_nums]
    extra = [n for n in page_nums if n not in website_nums]
    lines, dinfo = _divergence(repo_root, ep_num, hub_root=hub_root)
    return {
        'episode': ep_num,
        'has_page': has_page,
        'website_clips': website_nums,
        'website_count': len(website_nums),
        'website_source': wsource,
        'page_clips': page_nums,
        'missing_in_page': missing,
        'extra_in_page': extra,
        'page_count': len(page_nums),
        'needs_sync': bool(has_page and missing),
        'in_sync': bool(has_page and not missing),
        'divergence_lines': lines,
        'plan_ready_clips': dinfo['plan_ready_clips'],
        'plan_source': dinfo['plan_source'],
        'ready_missing_from_website': dinfo['ready_missing_from_website'],
        'website_not_ready': dinfo['website_not_ready'],
    }


def sync_episode_carousel(repo_root, ep_num, hub_root=None):
    """Add all missing website-set clips for an episode to src/<ep>.md (add-only, idempotent).

    Player pages get an in-place generator rebuild; old-carousel pages get
    per-card backfill. No publish-flag gate (Issue 263 Option A).
    """
    ep_num = str(ep_num).replace('.md', '').lstrip('_')
    page = os.path.join(repo_root, 'src', '%s.md' % ep_num)
    if not os.path.isfile(page):
        return {
            'success': False,
            'episode': ep_num,
            'error': 'no episode page: src/%s.md' % ep_num,
            'added': [],
            'changed': False,
        }
    text = _read(page)
    nl = _detect_nl(text)
    if _page_has_player(text, ep_num):
        # Player page: rebuild the block in place from the manifest website
        # set (backfill never checks the publish flag — Option A, no publish
        # gate). The player.json manifest rides along (Issue 283).
        _mchanged, _mpath, _manifest = write_player_manifest(
            repo_root, ep_num, hub_root=hub_root)
        new_text, changed, meta = _sync_player_page(text, repo_root, ep_num,
                                                    hub_root=hub_root, nl=nl)
        if not meta.get('ok'):
            return {
                'success': False,
                'episode': ep_num,
                'error': meta.get('error', 'player rebuild failed'),
                'added': [],
                'changed': False,
            }
        if changed:
            _write(page, new_text, nl)
        after = _list_page_clip_nums(new_text, ep_num)
        return {
            'success': True,
            'episode': ep_num,
            'before': meta.get('before', []),
            'after': after,
            'added': meta.get('added', []),
            'skipped': [],
            'changed': changed,
            'total_clips': len(after),
            'website_source': meta.get('website_source'),
            'trailer': meta.get('trailer'),
        }
    website_nums, _wsource = website_clip_nums(repo_root, ep_num)
    titles, _plan_path = _plan_title_map(repo_root, ep_num, hub_root=hub_root)

    before = _list_page_clip_nums(text, ep_num)
    added = []
    skipped = []
    cur_text = text
    for n in website_nums:
        if n in before:
            continue
        title = titles.get(n) or ('Clip %d' % n)
        next_text, status, detail = _insert_card_into_text(cur_text, ep_num, n, title, nl)
        if status == 'card added':
            cur_text = next_text
            added.append(n)
        else:
            skipped.append({'clip': n, 'status': status, 'detail': detail})

    changed = (cur_text != text)
    if changed:
        _write(page, cur_text, nl)
    after = _list_page_clip_nums(cur_text, ep_num)
    return {
        'success': True,
        'episode': ep_num,
        'before': before,
        'after': after,
        'added': added,
        'skipped': skipped,
        'changed': changed,
        'total_clips': len(after),
    }
