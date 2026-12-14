"""Carousel sync for the episode-page clip carousel (publish time & backfill).

When a Cutroom clip publish succeeds, ``sync_carousel_card`` adds the
clip's card to ``src/<ep>.md`` inside the ``video-carousel-container``
div -- in clip-number order, in the EXACT existing card format -- or
bootstraps the canonical ``<!-- VIDEO_STRIP_START -->`` carousel block
when the episode page does not have one yet.

Called from the publish handler in ``scratch/run_curator.py`` after the
plan is flagged published and before the scoped publish commit, so the
``.md`` change rides the same commit as the clip.

Rules (per deepdive-spec-carousel-auto-sync.md & Issue 231):
- hub-first plan lookup: checks canonical dd_hub plan, then published
  ``src/ddma/docs/episodes/<ep>/plan.json``, then local
  ``ddma/projects/episode_<ep>/plan.json``.
- line-ending preserving: respects both CRLF (Windows) and LF (WSL/Linux)
  episode markdown files without corrupting line endings.
- preconditions: the compiled mp4 exists at
  ``src/ddma/docs/episodes/<ep>/clips/<ep>-<n>.mp4`` AND (for single-clip
  publish sync) the plan marks the clip ``published:true``. Otherwise no
  card is added and the reason is reported (a card with a dead video is
  never allowed).
- idempotent: an existing card (same ``<video src>``) is reported
  "already present", never duplicated.
- add-only: never removes a card, never reorders existing cards,
  never touches other episodes, the Reels tab, or the Research tab.
- read-only status check: ``check_carousel_sync_status`` never writes or
  heals files on disk.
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
    new_text, status, detail = _insert_card_into_text(text, ep_num, clip_num, title, nl)
    if status == 'card added' and new_text != text:
        _write(page, new_text, nl)
    return status, detail


def _list_published_mp4_nums(repo_root, ep_num):
    """Read-only scan of canonical non-empty <ep>-<n>.mp4 files in src/ddma/docs/episodes/<ep>/clips/."""
    ep_num = str(ep_num)
    clips_dir = os.path.join(repo_root, 'src', 'ddma', 'docs', 'episodes', ep_num, 'clips')
    if not os.path.isdir(clips_dir):
        return []
    pat = re.compile(r'^%s-(\d+)\.mp4$' % re.escape(ep_num))
    nums = []
    for name in os.listdir(clips_dir):
        m = pat.match(name)
        if not m:
            continue
        full = os.path.join(clips_dir, name)
        if os.path.isfile(full) and os.path.getsize(full) > 0:
            nums.append(int(m.group(1)))
    return sorted(set(nums))


def _list_page_clip_nums(text, ep_num):
    ep_num = str(ep_num)
    found = re.findall(
        r'<video src="ddma/docs/episodes/%s/clips/%s-(\d+)\.mp4"'
        % (re.escape(ep_num), re.escape(ep_num)),
        text,
    )
    return sorted(set(int(n) for n in found))


def check_carousel_sync_status(repo_root, ep_num, hub_root=None):
    """Read-only check comparing published clip mp4s vs episode page carousel cards.

    Never writes, creates, or heals any file.
    """
    ep_num = str(ep_num).replace('.md', '').lstrip('_')
    page = os.path.join(repo_root, 'src', '%s.md' % ep_num)
    has_page = os.path.isfile(page)
    published_nums = _list_published_mp4_nums(repo_root, ep_num)
    page_nums = _list_page_clip_nums(_read(page), ep_num) if has_page else []
    missing = [n for n in published_nums if n not in page_nums]
    extra = [n for n in page_nums if n not in published_nums]
    return {
        'episode': ep_num,
        'has_page': has_page,
        'published_clips': published_nums,
        'page_clips': page_nums,
        'missing_in_page': missing,
        'extra_in_page': extra,
        'published_count': len(published_nums),
        'page_count': len(page_nums),
        'needs_sync': bool(has_page and missing),
        'in_sync': bool(has_page and not missing),
    }


def sync_episode_carousel(repo_root, ep_num, hub_root=None):
    """Add all missing published clip cards for an episode to src/<ep>.md (add-only, idempotent)."""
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
    published_nums = _list_published_mp4_nums(repo_root, ep_num)
    clips, _ = _load_plan_clips(repo_root, ep_num, hub_root=hub_root)
    titles = {}
    if clips:
        for c in clips:
            n = _clip_number(c)
            if n is not None and c.get('title'):
                titles[int(n)] = str(c.get('title'))

    text = _read(page)
    nl = _detect_nl(text)
    before = _list_page_clip_nums(text, ep_num)
    added = []
    skipped = []
    cur_text = text
    for n in published_nums:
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
