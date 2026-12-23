"""H2 fresh-cast Manim design (new rules, Spec H s3 + Severity-1 stale-Manim fix).

Every design request means a FRESH cast: this module never reads a cached
storyboard file and never reuses a plan clip's existing infographic_scenes.
It generates a new design from the clip's transcript text + title + the
episode-page equation catalog, implements the new rules (one sustained
artifact per clip: title first, one equation OR one diagram OR one anchor
label+arrow, stages at sentence boundaries, no archetype list, no reuse
without a report), and renders deterministic Manim code (white-on-black Text
plus vector-path math (KaTeX-validated TeX via SVGMobject) for formula stages).
"""

import json
import os
import re
import urllib.request
from html.parser import HTMLParser

EPISODE_PAGE_URL = "https://deepdive.shutri.com/{ep}.html"

FRESH_KINDS = ("title", "formula", "diagram", "anchor", "links", "toc")
DIAGRAM_KINDS = ("tunnel", "numberline", "groundzero",
                   "funnel", "loop", "layers", "gate")
LINK_PLATFORMS = ("web", "spotify", "apple_podcasts", "fountain", "youtube_music")
LINK_LABELS = {
    "web": "Web",
    "spotify": "Spotify",
    "apple_podcasts": "Apple Podcasts",
    "fountain": "Fountain",
    "youtube_music": "YouTube Music",
}


_LINKS_HERE = os.path.dirname(os.path.abspath(__file__))


def _reconcile_hub_env(winner, source):
    """Warn once per distinct stale env value naming both paths and which won;
    align the process env with the winner. Never edits shell rc files.
    """
    try:
        env = (os.environ.get("DD_HUB_ROOT") or "").strip()
    except Exception:
        env = ""
    if not winner:
        return ""
    if env and env != winner:
        try:
            if os.environ.get("_DD_HUB_STALE_WARNED_FOR") != env:
                print(f"WARNING: DD_HUB_ROOT env '{env}' differs from saved workspace "
                      f"{source} '{winner}' -- saved selection wins (no shell change made).",
                      flush=True)
                os.environ["_DD_HUB_STALE_WARNED_FOR"] = env
        except Exception:
            pass
    try:
        if os.environ.get("DD_HUB_ROOT") != winner:
            os.environ["DD_HUB_ROOT"] = winner
    except Exception:
        pass
    return env if (env and env != winner) else ""


def _resolve_hub_root_for_links(hub_root=None):
    if hub_root and os.path.exists(str(hub_root)):
        return str(hub_root)
    here = _LINKS_HERE
    try:
        _sel = os.path.join(here, "..", "ingest", "settings.json")
        if os.path.exists(_sel):
            with open(_sel, "r", encoding="utf-8") as fh:
                _cfg = json.load(fh).get("dd_hub_root")
            if _cfg and os.path.exists(_cfg):
                _reconcile_hub_env(_cfg, "selection")
                return _cfg
    except Exception:
        pass
    env_h = os.environ.get("DD_HUB_ROOT")
    if env_h and os.path.exists(env_h):
        return env_h
    for cand in [
        os.path.join(here, "settings.json"),
        os.path.join(here, "..", "settings.json"),
    ]:
        if os.path.exists(cand):
            try:
                with open(cand, "r", encoding="utf-8") as fh:
                    cfg = json.load(fh).get("dd_hub_root")
                if cfg and os.path.exists(cfg):
                    _reconcile_hub_env(cfg, "legacy")
                    return cfg
            except Exception:
                pass
    for cand_dir in ["/workspace/dd_hub", os.path.join(here, "..", "dd_hub")]:
        if os.path.exists(cand_dir):
            return cand_dir
    return os.path.join(here, "..", "dd_hub")


def fetch_episode_dissemination_links(ep_num, hub_root=None):
    """Read-only lookup of an episode's Web URL + podcast_urls.json platform links."""
    raw_ep = str(ep_num or "index").strip()
    page_stem = re.sub(r"\.md$", "", raw_ep, flags=re.IGNORECASE)
    clean_ep = page_stem.lstrip("_") or "index"
    web_url = EPISODE_PAGE_URL.format(ep=page_stem)
    root = _resolve_hub_root_for_links(hub_root)
    urls_file = None
    for cand in [
        os.path.join(root, "episodes", clean_ep, "podcast_urls.json"),
        os.path.join(root, "episodes", page_stem, "podcast_urls.json"),
    ]:
        if os.path.exists(cand) and os.path.isfile(cand):
            urls_file = cand
            break
    out = {
        "web": web_url,
        "spotify": "",
        "apple_podcasts": "",
        "fountain": "",
        "youtube_music": "",
        "has_podcast_urls": False,
    }
    if not urls_file:
        return out
    try:
        with open(urls_file, "r", encoding="utf-8") as fh:
            raw_data = json.load(fh)
        if not isinstance(raw_data, dict):
            return out
        platforms_in = raw_data.get("platforms") if isinstance(raw_data.get("platforms"), dict) else {}
        fallbacks_in = raw_data.get("fallback_show_urls") if isinstance(raw_data.get("fallback_show_urls"), dict) else {}
        out["spotify"] = str(
            platforms_in.get("spotify")
            or raw_data.get("spotify")
            or raw_data.get("spotify_url")
            or fallbacks_in.get("spotify")
            or ""
        ).strip()
        out["apple_podcasts"] = str(
            platforms_in.get("apple_podcasts")
            or platforms_in.get("apple")
            or raw_data.get("apple_podcasts")
            or raw_data.get("apple_podcasts_url")
            or raw_data.get("apple")
            or fallbacks_in.get("apple_podcasts")
            or fallbacks_in.get("apple")
            or ""
        ).strip()
        out["fountain"] = str(
            platforms_in.get("fountain")
            or raw_data.get("fountain")
            or raw_data.get("fountain_url")
            or fallbacks_in.get("fountain")
            or ""
        ).strip()
        out["youtube_music"] = str(
            platforms_in.get("youtube_music")
            or platforms_in.get("youtube")
            or raw_data.get("youtube_music")
            or raw_data.get("youtube_music_url")
            or raw_data.get("youtube")
            or fallbacks_in.get("youtube_music")
            or fallbacks_in.get("youtube")
            or ""
        ).strip()
        out["has_podcast_urls"] = any(out[k] for k in ("spotify", "apple_podcasts", "fountain", "youtube_music"))
    except Exception:
        pass
    return out


_QR_V_INFO = {
    1: (26, 7, 1, 19, 0, 0, []),
    2: (44, 10, 1, 34, 0, 0, [6, 18]),
    3: (70, 15, 1, 55, 0, 0, [6, 22]),
    4: (100, 20, 1, 80, 0, 0, [6, 26]),
    5: (134, 26, 1, 108, 0, 0, [6, 30]),
    6: (172, 18, 2, 68, 0, 0, [6, 34]),
    7: (196, 20, 2, 78, 0, 0, [6, 22, 38]),
    8: (242, 24, 2, 97, 0, 0, [6, 24, 42]),
    9: (292, 30, 2, 116, 0, 0, [6, 26, 46]),
    10: (346, 18, 2, 68, 2, 69, [6, 28, 50]),
}


def _gf_tables():
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_GF_EXP, _GF_LOG = _gf_tables()


def _gf_mul(a, b):
    return 0 if (a == 0 or b == 0) else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree):
    g = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        ng = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            ng[j] ^= c
            ng[j + 1] ^= _gf_mul(c, root)
        g = ng
    return g


def _rs_encode(data_bytes, ec_len):
    gen = _rs_gen_poly(ec_len)
    res = list(data_bytes) + [0] * ec_len
    for i in range(len(data_bytes)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data_bytes):]


def _qr_matrix_pure_python(text):
    """ISO/IEC 18004 pure-Python QR code matrix fallback (Byte mode, Level L, Mask 0)."""
    raw = str(text or "").encode("utf-8")
    ver = None
    for v, info in sorted(_QR_V_INFO.items()):
        _, _, b1, d1, b2, d2, _ = info
        cap = b1 * d1 + b2 * d2
        hdr_bytes = 2 if v <= 9 else 3
        if len(raw) + hdr_bytes <= cap:
            ver = v
            break
    if ver is None:
        raise ValueError("QR URL too long for versions 1..10")
    _, ec_cw, b1, d1, b2, d2, align = _QR_V_INFO[ver]
    data_cap = b1 * d1 + b2 * d2
    bits = [0, 1, 0, 0]
    cc_bits = 8 if ver <= 9 else 16
    for i in range(cc_bits - 1, -1, -1):
        bits.append((len(raw) >> i) & 1)
    for b in raw:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)
    for _ in range(min(4, data_cap * 8 - len(bits))):
        bits.append(0)
    while len(bits) % 8 != 0:
        bits.append(0)
    cws = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i:i + 8]:
            val = (val << 1) | b
        cws.append(val)
    pads = [0xEC, 0x11]
    pi = 0
    while len(cws) < data_cap:
        cws.append(pads[pi % 2])
        pi += 1
    blocks = []
    idx = 0
    for _ in range(b1):
        blk = cws[idx:idx + d1]
        idx += d1
        blocks.append((blk, _rs_encode(blk, ec_cw)))
    for _ in range(b2):
        blk = cws[idx:idx + d2]
        idx += d2
        blocks.append((blk, _rs_encode(blk, ec_cw)))
    final_cws = []
    max_d = max(d1, d2)
    for i in range(max_d):
        for blk, _ in blocks:
            if i < len(blk):
                final_cws.append(blk[i])
    for i in range(ec_cw):
        for _, ec in blocks:
            final_cws.append(ec[i])
    stream = []
    for cw in final_cws:
        for i in range(7, -1, -1):
            stream.append((cw >> i) & 1)
    size = 17 + 4 * ver
    mat = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r, c, val):
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = bool(val)
            is_func[r][c] = True

    def place_finder(r0, c0):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                rr, cc = r0 + dr, c0 + dc
                if 0 <= rr < size and 0 <= cc < size:
                    in_outer = (0 <= dr <= 6 and 0 <= dc <= 6)
                    on_border = in_outer and (dr in (0, 6) or dc in (0, 6))
                    in_core = (2 <= dr <= 4 and 2 <= dc <= 4)
                    set_func(rr, cc, on_border or in_core)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for i in range(8, size - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    for ar in align:
        for ac in align:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == size - 7) or (ar == size - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0))
                    set_func(ar + dr, ac + dc, val)

    set_func(4 * ver + 9, 8, True)
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, size - 1 - i, False)
        set_func(size - 1 - i, 8, False)

    if ver >= 7:
        rem = ver << 12
        for i in range(5, -1, -1):
            if (rem >> (i + 12)) & 1:
                rem ^= (0x1F25 << i)
        vbits = (ver << 12) | rem
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a, b = i // 3, i % 3 + size - 11
            set_func(a, b, bit)
            set_func(b, a, bit)

    bi = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    bit = bool(stream[bi]) if bi < len(stream) else False
                    bi += 1
                    if (r + c) % 2 == 0:
                        bit = not bit
                    mat[r][c] = bit
        up = not up
        col -= 2

    fmt_data = 0b01000
    rem = fmt_data << 10
    for i in range(4, -1, -1):
        if (rem >> (i + 10)) & 1:
            rem ^= (0x537 << i)
    fmt = ((fmt_data << 10) | rem) ^ 0x5412
    f_coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
                 (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for i, (r, c) in enumerate(f_coords1):
        mat[r][c] = bool((fmt >> (14 - i)) & 1)
    for i in range(7):
        mat[size - 1 - i][8] = bool((fmt >> (14 - i)) & 1)
    for i in range(7, 15):
        mat[8][size - 15 + i] = bool((fmt >> (14 - i)) & 1)

    return mat


def generate_qr_matrix(url):
    """Generate a boolean NxN QR module matrix (True=dark, False=light) with zero border."""
    u = str(url or "https://deepdive.shutri.com").strip() or "https://deepdive.shutri.com"
    try:
        import qrcode
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=1,
            border=0,
        )
        qr.add_data(u)
        qr.make(fit=True)
        return [[bool(cell) for cell in row] for row in qr.get_matrix()]
    except Exception:
        pass
    try:
        import segno
        q = segno.make(u, error="m")
        return [[bool(cell) for cell in row] for row in q.matrix]
    except Exception:
        pass
    return _qr_matrix_pure_python(u)


def _qr_horizontal_bars(url, box_side=3.6, quiet=4, cx=0.0, cy=0.45):
    """Convert QR boolean matrix into merged horizontal black bar tuples (w, h, x, y) on a box_side square."""
    mat = generate_qr_matrix(url)
    n = len(mat)
    tot = n + 2 * quiet
    ms = float(box_side) / float(tot)
    bars = []
    for r, row in enumerate(mat):
        c = 0
        while c < n:
            if row[c]:
                c0 = c
                while c < n and row[c]:
                    c += 1
                rw = c - c0
                w = rw * ms + 0.0025
                h = ms + 0.0025
                x = cx - box_side / 2.0 + (quiet + c0 + rw / 2.0) * ms
                y = cy + box_side / 2.0 - (quiet + r + 0.5) * ms
                bars.append((round(w, 5), round(h, 5), round(x, 5), round(y, 5)))
            else:
                c += 1
    return bars

_ZW = "\u200b\ue020\uf000\uf001"


def normalize_eq(text):
    """Canonical form for equation comparison (catalog membership, reuse)."""
    t = str(text or "")
    t = re.sub(r"\ue020\s*=", "≠", t)
    for ch in _ZW:
        t = t.replace(ch, "")
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"(?<![=+\-−⋅×/≡≠])(\s\d+)+$", "", t).strip()
    return t


def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", str(text or "").strip())
    return [p.strip() for p in parts if p.strip()]


def hook_sentence(transcript):
    sents = split_sentences(transcript)
    for s in sents:
        words = re.sub(r"[^a-z ]", "", s.lower()).split()
        if len(words) >= 4 and not (words and words[0] in ('okay', 'ok', 'so', 'um', 'uh', 'well', 'right', 'yeah', 'yes', 'hi', 'hey', 'alright') and len(words) <= 6):
            return s
    return sents[0] if sents else ""


class _DisplayMathParser(HTMLParser):
    """Collect text strictly inside span.katex-display blocks + section head.

    Understands KaTeX HTML structure (mfrac, sqrt, msupsub, \ue020 negation)
    so fractions, square roots, subscripts, and negated operators extract cleanly.
    """

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.blocks = []
        self.section = ""
        self._in_head = False
        self._head = ""
        self._stack = []

    def _cur_buf(self):
        for frame in reversed(self._stack):
            if frame["buf"] is not None:
                return frame["buf"]
        return None

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3"):
            self._in_head = True
            self._head = ""
            return
        if tag == "span":
            cls = ""
            for k, v in attrs:
                if k == "class":
                    cls = v or ""
            cls_tokens = set(cls.split())
            if "katex-display" in cls_tokens:
                if self.depth == 0:
                    self._stack = [{"type": "root", "buf": []}]
                else:
                    self._stack.append({"type": "span", "buf": None})
                self.depth += 1
                cb = self._cur_buf()
                if cb is not None:
                    cb.append(" ")
            elif self.depth > 0:
                self.depth += 1
                if "mfrac" in cls_tokens:
                    self._stack.append({"type": "mfrac", "buf": None, "parts": []})
                elif "frac-line" in cls_tokens:
                    self._stack.append({"type": "ignore", "buf": []})
                elif "vlist-s" in cls_tokens:
                    self._stack.append({"type": "ignore", "buf": []})
                elif "sqrt" in cls_tokens:
                    self._stack.append({"type": "sqrt", "buf": []})
                elif "msupsub" in cls_tokens:
                    self._stack.append({"type": "msupsub", "buf": []})
                else:
                    is_mfrac_row = False
                    for frame in reversed(self._stack):
                        if frame["type"] in ("sqrt", "msupsub"):
                            break
                        if frame["type"] == "mfrac":
                            for k, v in attrs:
                                if k == "style" and "top:" in (v or ""):
                                    is_mfrac_row = True
                                    break
                            break
                    if is_mfrac_row:
                        self._stack.append({"type": "mfrac_part", "buf": []})
                    else:
                        self._stack.append({"type": "span", "buf": None})
                        cb = self._cur_buf()
                        if cb is not None:
                            cb.append(" ")

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3"):
            if self._head.strip():
                self.section = re.sub(r"\s+", " ", self._head).strip()[:100]
            self._in_head = False
            return
        if tag == "span" and self.depth > 0:
            self.depth -= 1
            frame = self._stack.pop() if self._stack else {"type": "span", "buf": None}
            ftype = frame["type"]
            if ftype == "mfrac_part":
                part_txt = re.sub(r"\s+", " ", "".join(frame["buf"])).strip()
                if part_txt:
                    for pframe in reversed(self._stack):
                        if pframe["type"] == "mfrac":
                            pframe["parts"].append(part_txt)
                            break
            elif ftype == "mfrac":
                parts = frame.get("parts") or []
                cb = self._cur_buf()
                if cb is not None:
                    if len(parts) == 2:
                        denom, numer = parts[0], parts[1]
                        n_str = f"( {numer} )" if " " in numer else numer
                        d_str = f"( {denom} )" if " " in denom else denom
                        cb.append(f" {n_str} / {d_str} ")
                    elif parts:
                        cb.append(" " + " ".join(parts) + " ")
            elif ftype == "sqrt":
                inner = re.sub(r"\s+", " ", "".join(frame["buf"])).strip()
                cb = self._cur_buf()
                if cb is not None and inner:
                    cb.append(f" √({inner}) " if " " in inner else f" √{inner} ")
            elif ftype == "msupsub":
                sub_txt = re.sub(r"\s+", "", "".join(frame["buf"])).strip()
                cb = self._cur_buf()
                if cb is not None and sub_txt:
                    while cb and cb[-1] == " ":
                        cb.pop()
                    if cb and re.search(r"[A-Za-z0-9\u0370-\u03ff]$", cb[-1]) and sub_txt.isdigit():
                        cb[-1] = cb[-1] + "_" + sub_txt
                    else:
                        cb.append(" " + sub_txt)
                    cb.append(" ")
            elif ftype == "root":
                raw = "".join(frame["buf"])
                raw = re.sub(r"\ue020\s*=", "≠", raw)
                txt = re.sub(r"\s+", " ", raw).strip()
                if len(txt) > 4:
                    self.blocks.append({"section": self.section, "text": txt})
            else:
                cb = self._cur_buf()
                if cb is not None:
                    cb.append(" ")

    def handle_data(self, data):
        if self._in_head:
            self._head += data
        elif self.depth > 0:
            cb = self._cur_buf()
            if cb is not None:
                cb.append(data)


def _tex_to_readable_norm(tex):
    """Fallback readable plain-unicode equation norm from a TeX string."""
    t = str(tex or "").strip()
    if not t:
        return ""
    if r"\begin{pmatrix}" in t:
        def _fmt_mat(m):
            rows = [r.strip() for r in m.group(1).split(r"\\") if r.strip()]
            r_strs = [" ".join(c.strip() for c in r.split("&")) for r in rows]
            return "( " + " ; ".join(r_strs) + " )"
        t = re.sub(r"\\begin\{pmatrix\}([\s\S]*?)\\end\{pmatrix\}", _fmt_mat, t)
    t = re.sub(r"\\frac\{([^{}]+)\}\{\\sqrt\{([^{}]+)\}\}", r"( \1 ) / √\2", t)
    t = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"( \1 ) / ( \2 )", t)
    t = re.sub(r"\\sqrt\{([^{}]+)\}", r"√\1", t)
    t = re.sub(r"_\{([^{}]+)\}", r"_\1", t)
    t = re.sub(r"\^\{([^{}]+)\}", r"^\1", t)
    repls = [
        (r"\equiv", "≡"), (r"\neq", "≠"), (r"\cdot", "⋅"), (r"\times", "×"),
        (r"\sum", "∑"), (r"\forall", "∀"), (r"\in", "∈"), (r"\mathbb{O}", "O"),
        (r"\mathbb{R}", "R"), (r"\mathbb{E}", "E"), (r"\mathcal{M}", "M"),
        (r"\mathrm{KL}", "KL"), (r"\mathrm{thermal}", "thermal"),
        (r"\alpha", "α"), (r"\beta", "β"), (r"\eta", "η"), (r"\rho", "ρ"),
        (r"\Delta", "Δ"), (r"\left", ""), (r"\right", ""), (r"\quad", " "),
        (r"\;", " "), (r"\,", " "), ("-", "−"),
    ]
    for k, v in repls:
        t = t.replace(k, v)
    t = re.sub(r"\\text\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _is_broken_equation_norm(norm):
    """Return True if an extracted equation norm is truncated or missing a side."""
    n = str(norm or "").strip()
    if not n or len(n) < 3:
        return True
    if n[-1] in ("=", "+", "-", "−", "⋅", "×", "/", "≡", "≠"):
        return True
    if n[0] in ("=", "⋅", "×", "/", "≡", "≠"):
        return True
    return False


def _src_markdown_display_blocks(ep_num):
    """Extract display math $$...$$ blocks in page order from src/<ep>.md."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "..", "src", f"{ep_num}.md"),
        os.path.join(here, "src", f"{ep_num}.md"),
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    txt = f.read()
                return [b.strip() for b in re.findall(r"\$\$([\s\S]*?)\$\$", txt)
                        if b.strip()]
            except Exception:
                pass
    return []


def resolve_catalog_tex(entry, idx=None, ep_num=None):
    """Resolve TeX source for a catalog entry (explicit tex, norm match, or src/<ep>.md index)."""
    if isinstance(entry, dict) and entry.get("tex"):
        return str(entry["tex"]).strip()
    norm = entry.get("norm", "") if isinstance(entry, dict) else str(entry or "")
    m_idx = match_tex_for_norm(norm)
    if m_idx is not None and 0 <= m_idx < len(EPISODE_TEX_SOURCES):
        return EPISODE_TEX_SOURCES[m_idx]
    if ep_num is not None and idx is not None:
        blocks = _src_markdown_display_blocks(ep_num)
        if 0 <= int(idx) < len(blocks):
            return blocks[int(idx)]
    return None


def fetch_episode_equations(ep_num, cache_path=None, refresh=False):
    """Episode-page equation catalog: [{section, text, norm, tex?}]. Cached JSON."""
    if cache_path is None:
        here = os.path.dirname(os.path.abspath(__file__))
        cache_path = os.path.join(here, "scratch", f"ep{ep_num}_equations_v2.json")
    catalog = None
    if os.path.exists(cache_path) and not refresh:
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, list) and loaded and not any(
                    _is_broken_equation_norm(c.get("norm", "")) for c in loaded if isinstance(c, dict)):
                catalog = loaded
        except Exception:
            catalog = None
    if catalog is None:
        url = EPISODE_PAGE_URL.format(ep=ep_num)
        req = urllib.request.Request(url, headers={"User-Agent": "deepdive-h2/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            html_text = r.read().decode("utf-8", "replace")
        parser = _DisplayMathParser()
        parser.feed(html_text)
        md_blocks = _src_markdown_display_blocks(ep_num)
        catalog = []
        seen = set()
        for idx, b in enumerate(parser.blocks):
            norm = normalize_eq(b["text"])
            tex = md_blocks[idx] if idx < len(md_blocks) else resolve_catalog_tex({"norm": norm}, idx=idx, ep_num=ep_num)
            if _is_broken_equation_norm(norm) and tex:
                norm = _tex_to_readable_norm(tex)
            if _is_broken_equation_norm(norm) or len(norm) < 5 or norm in seen:
                continue
            seen.add(norm)
            entry = {"section": b["section"], "text": b["text"][:400], "norm": norm}
            if tex:
                entry["tex"] = tex
            catalog.append(entry)
        try:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(catalog, f, ensure_ascii=False, indent=1)
        except Exception:
            pass
    cleaned_catalog = []
    for idx, entry in enumerate(catalog):
        if not isinstance(entry, dict):
            continue
        if not entry.get("tex"):
            tex = resolve_catalog_tex(entry, idx=idx, ep_num=ep_num)
            if tex:
                entry["tex"] = tex
        if _is_broken_equation_norm(entry.get("norm", "")) and entry.get("tex"):
            entry["norm"] = _tex_to_readable_norm(entry["tex"])
        if not isinstance(entry.get("renderable"), bool):
            _tex_m = entry.get("tex")
            if _tex_m:
                _ok_m, _why_m = tex_renderability(_tex_m)
            else:
                _ok_m, _why_m = False, "no TeX source"
            entry["renderable"] = bool(_ok_m)
            entry["unsupported"] = None if _ok_m else _why_m
            try:
                with open(cache_path, "w", encoding="utf-8") as _cf:
                    json.dump(catalog, _cf, ensure_ascii=False, indent=1)
            except Exception:
                pass
        if not _is_broken_equation_norm(entry.get("norm", "")):
            cleaned_catalog.append(entry)
    return cleaned_catalog


_FRESH_PROMPT = """You design ONE sustained Manim artifact for a single podcast clip.
Transcript (this clip only):
{transcript}

Clip title: {title}
Clip duration: {body_duration:.1f}s. Sentences ({n_sent}): {sent_list}

Candidate equations from the episode page (use ONLY these; never invent):
{catalog}

Equations already used by other clips (avoid; reuse must be reported, so prefer an unused one):
{prior}

NEW DESIGN RULES (absolute):
1. ONE design call for this clip; output ONE artifact: the clip title first, plus AT MOST ONE of: (a) an equation from the catalog above, (b) one diagram, (c) one anchor (a label + arrow keyed to the hook sentence below). Never a list of per-beat scenes. Never a figurative cartoon, never an archetype.
2. Equation ONLY if it is that clip's own (it must match the transcript topic). If none fits, choose diagram or anchor. If the clip has no suitable artifact at all, choose anchor with the title words as the label (title-only is retired; never emit it).
3. Hook sentence (first sentence, for the anchor fallback): {hook}
4. Formula reuse across clips is allowed only when the equation genuinely belongs to both clips; it is reported, never silent.{context_block}

Return ONLY a JSON object, no other text:
{{"kind": "equation|diagram|anchor",
  "equation_ref": <catalog index or null>,
  "equation_display": "<short display form, <=140 chars, plain unicode, no TeX commands>",
  "anchor_label": "<1-4 WORD LABEL or null>",
  "diagram": "tunnel|numberline|groundzero|funnel|loop|layers|gate|null",
  "reason": "<one line: why this artifact is this clip's own>"}}"""


def compose_design_prompt(transcript, title, body_duration, catalog,
                          prior_equations=None, hook=None, directive=None,
                          kind=None, equation_ref=None, diagram=None,
                          diagram_text=None, anchor_label=None,
                          anchor_hook=None, link_platform=None,
                          link_url=None, ep_num=None, rerender=False,
                          toc_items=None,toc_title=None):
    """Compose the full effective prompt the design system uses for a clip."""
    transcript = str(transcript or "").strip()
    title = str(title or "Deep Dive").strip()
    body_duration = float(body_duration or 120.0)
    catalog = [c for c in (catalog or [])
               if isinstance(c, dict) and not _is_broken_equation_norm(c.get("norm", ""))]
    prior = prior_equations or {}
    if hook is None:
        hook = hook_sentence(transcript)
    cat_lines = [f"[{i}] ({c.get('section', '')[:60]}) {c.get('norm', '')[:200]}"
                 for i, c in enumerate(catalog)]
    sents = split_sentences(transcript)
    struct_parts = []
    k_clean = str(kind or "").strip().lower()
    if k_clean in ("formula", "equation", "anchor", "diagram", "links", "toc"):
        k_norm = "formula" if k_clean == "equation" else k_clean
        struct_parts.append(f"kind={k_norm.upper()}")
        if k_norm == "formula" and equation_ref is not None and str(equation_ref) != "":
            struct_parts.append(f"equation_ref={equation_ref}")
        elif k_norm == "diagram":
            if diagram:
                struct_parts.append(f"diagram={str(diagram).strip().lower()}")
            if diagram_text is not None and str(diagram_text).strip() != "":
                struct_parts.append(f"diagram_text={str(diagram_text).strip()[:220]!r}")
        elif k_norm == "anchor":
            if anchor_label:
                struct_parts.append(f"anchor_label={str(anchor_label).strip().upper()[:32]!r}")
            if anchor_hook:
                struct_parts.append(f"anchor_hook={str(anchor_hook).strip()[:220]!r}")
        elif k_norm == "toc":
            _toc_struct = [str(x).strip() for x in (toc_items or []) if str(x).strip()][:6]
            if _toc_struct:
                struct_parts.append("toc_items=" + str(len(_toc_struct)) + " items: " + " | ".join(_toc_struct) + (" toc_title=" + repr(str(toc_title).strip()[:80]) if (toc_title and str(toc_title).strip()) else ""))
            else:
                struct_parts.append("toc_items=<to be extracted from the Mosaic run artifact>")
        elif k_norm == "links":
            lp = str(link_platform or "spotify").strip().lower()
            if lp not in LINK_PLATFORMS:
                lp = "web"
            lbl = LINK_LABELS.get(lp, "Web")
            struct_parts.append(f"link_platform={lp}")
            struct_parts.append(f"link_label={lbl!r}")
            if link_url:
                struct_parts.append(f"link_url={str(link_url).strip()!r}")
    ctx_lines = []
    if k_clean == "toc":
        ctx_lines.append(
            "TOC mode: render a progressive outline — unnumbered items, "
            "current bright, prior dim, footer TOC — from the Mosaic segment titles; never scene code.")
    if k_clean == "links":
        lp = str(link_platform or "spotify").strip().lower()
        if lp not in LINK_PLATFORMS:
            lp = "web"
        lbl = LINK_LABELS.get(lp, "Web")
        ep_tag = str(ep_num or "").strip()
        footer_right = f"deepDive podcast \u00b7 Ep {ep_tag}" if ep_tag else "deepDive podcast"
        ctx_lines.append(
            f"Render a single scannable QR code for the chosen link ({lbl}).\n"
            f"Center the QR code, large, high contrast, with a quiet zone. "
            f"Show the destination label \"{lbl}\" below the code. Title at the top:\n"
            f"{title}\n"
            f"LINKS | {footer_right}"
        )
    if struct_parts:
        ctx_lines.append("Structured design parameters: " + ", ".join(struct_parts))
        if rerender:
            ctx_lines.append(
                "Design mode: RE-RENDER — the structured design parameters above "
                "explicitly decide the artifact choice (they override fresh selection).")
        else:
            ctx_lines.append(
                "Design mode: CONFIGURED / FRESH DESIGN — when structured design "
                "parameters are set above (or on Re-render), they explicitly override "
                "fresh selection; otherwise choose the best artifact under the rules above.")
    else:
        ctx_lines.append(
            "Design mode: FRESH DESIGN — choose the best artifact for this clip "
            "under the rules above.")
    if directive and str(directive).strip():
        ctx_lines.append(
            "User design instruction for this clip (honor it; the "
            "catalog-membership rule still applies): "
            + str(directive).strip()[:300])
    context_block = ("\n\n" + "\n".join(ctx_lines)) if ctx_lines else ""
    prompt = _FRESH_PROMPT.format(
        transcript=transcript[:6000], title=title,
        body_duration=body_duration, n_sent=len(sents),
        sent_list=json.dumps(sents, ensure_ascii=False),
        catalog="\n".join(cat_lines) if cat_lines else "(none)",
        prior=json.dumps(prior, ensure_ascii=False)[:800] or "(none)",
        hook=str(hook)[:300],
        context_block=context_block)
    return prompt


def _gemini_fresh_choice(transcript, title, body_duration, catalog, prior,
                         genai_mod, hook, instruction=None,
                         prompt_override=None):
    if genai_mod is None:
        return None
    if prompt_override and str(prompt_override).strip():
        prompt = str(prompt_override).strip()
    else:
        prompt = compose_design_prompt(
            transcript, title, body_duration, catalog,
            prior_equations=prior, hook=hook, directive=instruction)
    for m_name in ["gemini-3.5-flash-lite", "gemini-flash-lite-latest",
                   "gemini-3.5-flash", "gemini-3.8-flash"]:
        try:
            m = genai_mod.GenerativeModel(m_name)
            res = m.generate_content(prompt)
            raw = res.text.strip()
            if "```json" in raw:
                raw = raw.split("```json")[1].split("```")[0].strip()
            elif "```" in raw:
                raw = raw.split("```")[1].split("```")[0].strip()
            choice = json.loads(raw)
            if isinstance(choice, dict) and choice.get("kind") in (
                    "equation", "diagram", "anchor"):
                return choice
        except Exception as e_m:
            print(f"[FreshDesign] Gemini {m_name} failed: {e_m}")
            continue
    return None


def _wrap_lines(text, width=38):
    words = str(text or "").split()
    lines, cur = [], ""
    for w in words:
        if len((cur + " " + w).strip()) > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return chr(10).join(lines) if lines else ""


def default_diagram_stage_text(transcript, title="Deep Dive"):
    """Default transcript-derived stage text shown on the first diagram stage."""
    sents = split_sentences(transcript)
    if not sents:
        return str(title or "Deep Dive")
    rest = sents[1:]
    if not rest:
        return sents[0][:220]
    n_build = min(5, max(1, len(rest)))
    per = max(1, (len(rest) + n_build - 1) // n_build)
    return " ".join(rest[:per])[:220]


def _build_stages(title, kind, visual, transcript, body_duration,
                  diagram_text=None, toc_reveal_times=None):
    """Stages at sentence boundaries: title stage, then build stages of the
    ONE visual. Returns (stages, reports)."""
    sents = split_sentences(transcript)
    if not sents:
        sents = [title]
    groups = [[sents[0]]]
    rest = sents[1:]
    n_build = min(5, max(1, len(rest)))
    if rest:
        per = max(1, (len(rest) + n_build - 1) // n_build)
        for i in range(0, len(rest), per):
            groups.append(rest[i:i + per])
    lens = [max(1, sum(len(s) for s in g)) for g in groups]
    total = float(sum(lens))
    diag_override = (str(diagram_text).strip()[:220]
                     if (kind == "diagram" and diagram_text is not None and str(diagram_text).strip() != "")
                     else None)
    _toc_bounds = None
    if kind == "toc":
        # Issue 204: stage boundaries come from the keyword reveal times
        # themselves, not from sentence groups. One stage per interval
        # between consecutive boundaries; the completed outline holds on
        # the final interval through the body end.
        _toc_n = len(visual.get("items") or [])
        _tt = sorted(set(
            [max(0.0, min(float(body_duration or 0.0), float(x)))
             for x in (toc_reveal_times or [])]))
        if len(_tt) == _toc_n and _toc_n > 0:
            _toc_bounds = sorted(set([0.0] + _tt + [float(body_duration or 0.0)]))
    stages, t = [], 0.0
    if _toc_bounds is not None:
        _seg = [(round(_toc_bounds[i], 2), round(_toc_bounds[i + 1], 2))
                for i in range(len(_toc_bounds) - 1)
                if _toc_bounds[i + 1] - _toc_bounds[i] >= 0.5]
        if not _seg:
            _seg = [(0.0, round(float(body_duration or 0.0), 2))]
        _items = [str(x) for x in (visual.get("items") or [])]
        for gi, (_bs, _be) in enumerate(_seg):
            if gi == len(_seg) - 1:
                # final hold: the completed outline holds through the
                # body end even if a reveal time clamped to the body.
                _vis = len(_items)
            else:
                _vis = max(0, min(len(_items), sum(
                    1 for _at in _tt if _at <= _bs + 1e-9)))
            if _vis <= 0:
                _toc_bright, _toc_visible = -2, 0
                _text = title
            elif _vis >= len(_items):
                _toc_bright, _toc_visible = -1, len(_items)
                _text = _items[-1]
            else:
                _toc_bright, _toc_visible = _vis - 1, _vis
                _text = _items[_vis - 1]
            _frac = gi / max(1, len(_seg) - 1) if len(_seg) > 1 else 1.0
            stages.append({"start": _bs, "end": _be, "kind": "toc",
                           "title": title, "text": _text,
                           "labels": [title.upper()[:24]],
                           "archetype": "fresh-toc",
                           "footer_label": "TOC",
                           "visual": dict(visual, progress=round(_frac, 3),
                                          stage_index=gi,
                                          stage_count=len(_seg),
                                          toc_bright=_toc_bright,
                                          toc_visible=_toc_visible)})
        return stages, []
    for gi, g in enumerate(groups):
        dur = max(3.0, body_duration * lens[gi] / total)
        start = round(t, 2)
        end = round(body_duration if gi == len(groups) - 1 else t + dur, 2)
        t += dur
        if gi == 0 and kind != "links":
            skind, text = "title", title
        else:
            skind = kind if kind in ("formula", "diagram", "anchor", "links", "toc") else "title"
            text = (str(visual.get("link_label") or title) if skind == "links"
                    else (diag_override if (skind == "diagram" and diag_override is not None) else " ".join(g)[:220]))
        frac = (gi) / max(1, len(groups) - 1) if len(groups) > 1 else 1.0
        _toc_bright = None
        if kind == "toc":
            _toc_n = len(visual.get("items") or [])
            _n_build = max(1, len(groups) - 1)
            _times = [max(0.0, min(float(body_duration or 0.0), float(x)))
                      for x in (toc_reveal_times or [])]
            _use_times = (len(_times) == _toc_n and _toc_n > 0)
            if gi == 0:
                _toc_bright = -2
                _toc_visible = 0
            elif gi == len(groups) - 1:
                _toc_bright = -1
                _toc_visible = _toc_n
            elif _use_times:
                # Issue 202: reveal at Mosaic first-appearance times. An
                # item is visible from the stage containing its reveal.
                _toc_visible = max(0, min(_toc_n, sum(
                    1 for _at in _times if _at <= start + 1e-9)))
                _toc_bright = _toc_visible - 1
            else:
                _toc_bright = min(max(0, _toc_n - 1), (gi - 1) * max(0, _toc_n) // max(1, _n_build))
                _toc_visible = min(_toc_n, _toc_bright + 1)
        stages.append({"start": start, "end": end, "kind": skind,
                       "title": title, "text": text,
                       "labels": [title.upper()[:24]],
                       "archetype": f"fresh-{skind}",
                       "footer_label": skind.upper(),
                       "visual": dict(visual, progress=round(frac, 3),
                                      stage_index=gi,
                                      stage_count=len(groups),
                                      **({"toc_bright": _toc_bright, "toc_visible": _toc_visible} if kind == "toc" else {}))})
    return stages, []


def _normalize_anchor_label(raw_label, fallback_title):
    words = [w for w in str(raw_label or "").strip().split() if w][:4]
    if words:
        return " ".join(words).upper()[:32]
    twords = [w for w in re.sub(r"[^A-Za-z0-9 ]", "", str(fallback_title or "")).split() if w][:4]
    return (" ".join(twords).upper() or str(fallback_title or "DEEP DIVE").upper())[:24]


def design_clip_artifact(transcript, title, body_duration, catalog,
                         genai_mod=None, prior_equations=None, clip_num=None,
                         directive=None, kind=None, equation_ref=None,
                         diagram=None, diagram_text=None, anchor_label=None,
                         anchor_hook=None, prompt_override=None,
                         link_platform=None, links_map=None, ep_num=None,
                         toc_items=None,toc_title=None, toc_times=None, timed_words=None,
                         other_texts=None):
    """Fresh-cast ONE artifact. Returns (storyboard_design_dict, reports).

    Never reads caches or plan scenes. The returned equation (if any) is
    always a catalog member; anything else degrades to anchor
    and is reported. A non-empty directive (per-clip design instruction)
    is honored deterministically: unnegated "anchor" forces kind anchor;
    an equation name picks the best-matching catalog member (never
    invented); anything else acts as a topic hint. Structured parameters
    (kind, equation_ref, diagram, diagram_text, anchor_label, anchor_hook,
    link_platform, prompt_override, toc_items) from the Manim configurator are resolved
    deterministically with full catalog-guard enforcement. Empty directive +
    no structured params means exactly the historical behavior (no extra keys
    are stored).
    """
    reports = []
    transcript = str(transcript or "").strip()
    title = str(title or "Deep Dive").strip()
    default_hook = hook_sentence(transcript)
    hook = str(anchor_hook).strip()[:220] if (anchor_hook is not None and str(anchor_hook).strip()) else default_hook
    prior = prior_equations or {}
    directive = str(directive or "").strip()
    p_override = str(prompt_override or "").strip()
    d_text = str(diagram_text).strip()[:220] if (diagram_text is not None and str(diagram_text).strip() != "") else ""
    req_kind = str(kind or "").strip().lower()
    if req_kind == "equation":
        req_kind = "formula"
    has_structured = bool(
        req_kind in ("formula", "anchor", "diagram", "links", "toc")
        or (equation_ref is not None and str(equation_ref).strip() != "")
        or (diagram is not None and str(diagram).strip() != "")
        or d_text
        or (anchor_label is not None and str(anchor_label).strip() != "")
        or (anchor_hook is not None and str(anchor_hook).strip() != "")
        or (link_platform is not None and str(link_platform).strip() != "")
        or p_override
    )
    outcome_parts = []
    forced = None
    if directive:
        if _directive_forces_anchor(directive):
            forced = ("anchor", None, "directive-honored: forced anchor")
        else:
            _idx = _directive_equation_match(directive, catalog)
            if _idx is not None:
                forced = ("equation", _idx,
                          "directive-honored: equation " + str(_idx))
            elif _directive_forces_toc(directive):
                forced = ("toc", None,
                          "directive-honored: forced toc")
            elif _directive_names_equation(directive):
                forced = ("anchor", None,
                          "directive-unmatched: no catalog equation matched '"
                          + directive[:120] + "'; degraded to anchor")

    choice = None
    used_gemini_override = False
    if p_override and genai_mod is not None:
        g_choice = _gemini_fresh_choice(
            transcript, title, body_duration, catalog, prior, genai_mod, hook,
            instruction=directive or None, prompt_override=p_override)
        if g_choice is not None:
            choice = g_choice
            used_gemini_override = True
            outcome_parts.append("prompt-override: gemini")
            reports.append("prompt-override: gemini")

    if p_override and not used_gemini_override:
        outcome_parts.append("prompt-override: fallback-deterministic")
        reports.append("prompt-override: fallback-deterministic")

    if forced is not None:
        kind_name, ref = forced[0], forced[1]
        outcome_parts.append(forced[2])
        if kind_name == "toc":
            choice = {"kind": "toc",
                      "equation_ref": None, "equation_display": "",
                      "anchor_label": None, "diagram": None,
                      "reason": "directive forced toc"}
        elif kind_name == "anchor":
            choice = {"kind": "anchor",
                      "anchor_label": _normalize_anchor_label(anchor_label, title) if anchor_label else None,
                      "equation_ref": None, "equation_display": "",
                      "diagram": None,
                      "reason": "directive forced anchor"}
        else:
            entry = catalog[ref]
            choice = {"kind": "equation", "equation_ref": ref,
                      "equation_display": entry.get("norm", ""),
                      "anchor_label": None, "diagram": None,
                      "reason": "directive picked catalog member"}
        reports.append("directive: " + directive[:200])
        reports.append(forced[2])
    elif req_kind in ("formula", "anchor", "diagram", "links", "toc") and not used_gemini_override:
        if directive:
            reports.append("directive: " + directive[:200])
        if req_kind == "links":
            outcome_parts.append("kind-forced: links")
            reports.append("kind-forced: links")
            req_lp = str(link_platform or "spotify").strip().lower()
            if req_lp not in LINK_PLATFORMS:
                req_lp = "web"
            eff_links = dict(links_map) if isinstance(links_map, dict) else fetch_episode_dissemination_links(ep_num or "index")
            web_fallback_url = str(eff_links.get("web") or EPISODE_PAGE_URL.format(ep=ep_num or "index")).strip()
            chosen_url = str(eff_links.get(req_lp) or "").strip()
            if chosen_url:
                res_lp = req_lp
                res_lbl = LINK_LABELS.get(res_lp, "Web")
                res_url = chosen_url
                outcome_parts.append(f"link-picked: {res_lp}")
                reports.append(f"link-picked: {res_lp} ({res_url})")
                reason_str = f"kind-forced: links ({res_lp})"
            elif web_fallback_url:
                res_lp = "web"
                res_lbl = "Web"
                res_url = web_fallback_url
                fb_msg = f"link-fallback-web: {req_lp} unavailable in podcast_urls.json; fell back to web ({res_url})"
                outcome_parts.append(fb_msg)
                reports.append(fb_msg)
                reason_str = fb_msg
            else:
                res_lp = None
                res_lbl = None
                res_url = None
            if res_url:
                choice = {
                    "kind": "links",
                    "link_platform": res_lp,
                    "link_label": res_lbl,
                    "link_url": res_url,
                    "equation_ref": None,
                    "equation_display": "",
                    "anchor_label": None,
                    "diagram": None,
                    "reason": reason_str,
                }
            else:
                fb_anc = "link-degraded-anchor: no dissemination URL available; degraded to anchor"
                outcome_parts.append(fb_anc)
                reports.append(fb_anc)
                choice = {
                    "kind": "anchor",
                    "anchor_label": _normalize_anchor_label(anchor_label, title),
                    "equation_ref": None,
                    "equation_display": "",
                    "diagram": None,
                    "reason": fb_anc,
                }
        elif req_kind == "anchor":
            outcome_parts.append("kind-forced: anchor")
            reports.append("kind-forced: anchor")
            lab_val = _normalize_anchor_label(anchor_label, title)
            if anchor_label and str(anchor_label).strip():
                outcome_parts.append("anchor-label: " + lab_val)
                reports.append("anchor-label: " + lab_val)
            choice = {"kind": "anchor",
                      "anchor_label": lab_val,
                      "equation_ref": None, "equation_display": "",
                      "diagram": None,
                      "reason": "kind-forced: anchor"}
        elif req_kind == "diagram":
            d_val = str(diagram or "").strip().lower()
            if d_val not in DIAGRAM_KINDS:
                if d_val:
                    _unk_msg = ("diagram-unknown: " + repr(d_val)
                                + "; drew groundzero")
                    outcome_parts.append(_unk_msg)
                    reports.append(_unk_msg)
                d_val = "groundzero"
            outcome_parts.append("kind-forced: diagram")
            outcome_parts.append("diagram-picked: " + d_val)
            reports.append("kind-forced: diagram")
            reports.append("diagram-picked: " + d_val)
            choice = {"kind": "diagram", "diagram": d_val,
                      "equation_ref": None, "equation_display": "",
                      "anchor_label": None,
                      "reason": "kind-forced: diagram (" + d_val + ")"}
        elif req_kind == "formula":
            outcome_parts.append("kind-forced: formula")
            reports.append("kind-forced: formula")
            ref_idx = None
            if equation_ref is not None and str(equation_ref).strip() != "":
                try:
                    cand_idx = int(equation_ref)
                    if 0 <= cand_idx < len(catalog):
                        ref_idx = cand_idx
                except Exception:
                    ref_idx = None
            if ref_idx is not None:
                entry = catalog[ref_idx]
                outcome_parts.append(f"equation-picked: catalog {ref_idx}")
                reports.append(f"equation-picked: catalog {ref_idx}")
                choice = {"kind": "equation", "equation_ref": ref_idx,
                          "equation_display": entry.get("norm", ""),
                          "anchor_label": None, "diagram": None,
                          "reason": f"equation-picked: catalog {ref_idx}"}
            else:
                bad_msg = (f"equation-rejected-not-on-page: invalid equation_ref "
                           f"{equation_ref!r}; degraded to anchor")
                outcome_parts.append(bad_msg)
                reports.append(bad_msg)
                choice = {"kind": "anchor",
                          "anchor_label": _normalize_anchor_label(anchor_label, title),
                          "equation_ref": None, "equation_display": "",
                          "reason": "invalid equation_ref degraded to anchor"}
        elif req_kind == "toc":
            outcome_parts.append("kind-forced: toc")
            reports.append("kind-forced: toc")
            choice = {"kind": "toc",
                      "equation_ref": None, "equation_display": "",
                      "anchor_label": None, "diagram": None,
                      "reason": "kind-forced: toc"}
    elif choice is None:
        if equation_ref is not None and str(equation_ref).strip() != "":
            try:
                cand_idx = int(equation_ref)
                if not (0 <= cand_idx < len(catalog)):
                    raise ValueError("out of range")
                entry = catalog[cand_idx]
                outcome_parts.append(f"equation-picked: catalog {cand_idx}")
                reports.append(f"equation-picked: catalog {cand_idx}")
                choice = {"kind": "equation", "equation_ref": cand_idx,
                          "equation_display": entry.get("norm", ""),
                          "anchor_label": None, "diagram": None,
                          "reason": f"equation-picked: catalog {cand_idx}"}
            except Exception:
                bad_msg = (f"equation-rejected-not-on-page: invalid equation_ref "
                           f"{equation_ref!r}; degraded to anchor")
                outcome_parts.append(bad_msg)
                reports.append(bad_msg)
                choice = {"kind": "anchor",
                          "anchor_label": _normalize_anchor_label(anchor_label, title),
                          "equation_ref": None, "equation_display": "",
                          "diagram": None,
                          "reason": "invalid equation_ref degraded to anchor"}
        else:
            choice = _gemini_fresh_choice(transcript, title, body_duration,
                                          catalog, prior, genai_mod, hook,
                                          instruction=directive or None,
                                          prompt_override=p_override or None)
            if directive:
                reports.append("directive: " + directive[:200])

    kind_out, visual = "anchor", {"type": "anchor",
                                  "label": _normalize_anchor_label(anchor_label, title),
                                  "hook": hook[:220]}
    equation_norm, equation_section = None, ""
    resolved_eq_ref = None
    reuse_of = None
    if choice is None:
        choice = _deterministic_choice(transcript, title, hook, catalog,
                                       prior, directive=directive or None)
        reports.append("deterministic-design-call: " + str(choice.get("reason", "")))
    want = choice.get("kind")
    _toc_times = None
    if want == "equation":
        try:
            ref = int(choice.get("equation_ref"))
            if ref < 0 or ref >= len(catalog):
                raise IndexError("negative or out-of-range catalog ref")
            entry = catalog[ref]
            resolved_eq_ref = ref
            equation_norm = entry["norm"]
            equation_section = entry.get("section", "")
        except Exception:
            entry = None
        if entry is None:
            text_norm = normalize_eq(choice.get("equation_display") or "")
            for c_idx, c in enumerate(catalog):
                if c["norm"] == text_norm:
                    entry = c
                    resolved_eq_ref = c_idx
                    equation_norm = entry["norm"]
                    equation_section = entry.get("section", "")
                    break
        if entry is None:
            rej = ("equation-rejected-not-on-page: "
                   "design call returned an equation outside the "
                   "episode catalog; degraded to anchor")
            reports.append(rej)
            if has_structured:
                outcome_parts.append(rej)
            want = "anchor"
        else:
            disp = normalize_eq(choice.get("equation_display") or "")
            if not disp:
                disp = equation_norm[:140]
            for other_clip, other_eq in (prior or {}).items():
                if other_eq and other_eq == equation_norm and str(
                        other_clip) != str(clip_num):
                    reuse_of = other_clip
                    break
            if reuse_of is not None:
                reports.append(f"formula-reuse: same equation as clip "
                               f"{reuse_of} (reported, never silent)")
            kind_out = "formula"
            visual = {"type": "formula", "full": disp[:280],
                      "section": equation_section}
    if want == "diagram":
        d = str(choice.get("diagram") or diagram or "").strip().lower()
        if d not in DIAGRAM_KINDS:
            if d:
                _unk_msg = "diagram-unknown: " + repr(d) + "; drew groundzero"
                outcome_parts.append(_unk_msg)
                reports.append(_unk_msg)
            d = "groundzero"
        kind_out = "diagram"
        visual = {"type": "diagram", "diagram": d}
        if d_text:
            visual["diagram_text"] = d_text
            outcome_parts.append("diagram-text: override")
            reports.append("diagram-text: override")
        elif has_structured or diagram_text is not None:
            outcome_parts.append("diagram-text: transcript")
            reports.append("diagram-text: transcript")
    elif want == "links":
        res_lp = str(choice.get("link_platform") or link_platform or "web").strip().lower()
        if res_lp not in LINK_PLATFORMS:
            res_lp = "web"
        res_lbl = str(choice.get("link_label") or LINK_LABELS.get(res_lp, "Web")).strip()
        res_url = str(choice.get("link_url") or "").strip()
        if not res_url:
            eff_links = dict(links_map) if isinstance(links_map, dict) else fetch_episode_dissemination_links(ep_num or "index")
            res_url = str(eff_links.get(res_lp) or eff_links.get("web") or EPISODE_PAGE_URL.format(ep=ep_num or "index")).strip()
        kind_out = "links"
        visual = {
            "type": "links",
            "link_platform": res_lp,
            "link_label": res_lbl,
            "link_url": res_url,
        }
    elif want == "toc":
        _toc_items, _toc_times = _resolve_toc_items(
            transcript, title, toc_items, toc_times, timed_words,
            body_duration, directive, reports, outcome_parts,
            max_words=_directive_word_cap(directive),
            other_texts=other_texts)
        if _toc_times is not None:
            _raw_times = list(_toc_times)
            _toc_times = [max(0.0, min(float(body_duration or 0.0),
                                       float(t or 0.0))) for t in _toc_times]
            if any(abs(a - b) > 1e-9 for a, b in zip(_raw_times, _toc_times)):
                _msg = ("toc-reveal: clamped to body %.1fs"
                        % float(body_duration or 0.0))
                reports.append(_msg)
                outcome_parts.append(_msg)
        kind_out = "toc"
        _toc_title = (str(toc_title).strip() if (toc_title is not None and str(toc_title).strip()) else str(title or "Deep Dive").strip())
        visual = {"type": "toc", "items": _toc_items, "title": _toc_title}
    elif want == "anchor":
        raw_lab = anchor_label if (anchor_label is not None and str(anchor_label).strip()) else choice.get("anchor_label")
        lab = _normalize_anchor_label(raw_lab, title)
        kind_out = "anchor"
        visual = {"type": "anchor", "label": lab[:32],
                  "hook": hook[:220]}
    diagram_drop_warning = None
    if d_text and kind_out != "diagram":
        diagram_drop_warning = (
            "diagram-text-dropped: typed text " + repr(d_text[:120])
            + " not drawn (kind=" + kind_out + "); re-render with "
            "kind=diagram to show it")
        reports.append(diagram_drop_warning)
        outcome_parts.append(diagram_drop_warning)
    stages, _ = _build_stages(title, kind_out, visual, transcript, body_duration,
                              diagram_text=d_text if kind_out == "diagram" else None,
                              toc_reveal_times=_toc_times if kind_out == "toc" else None)
    design = {"kind": kind_out, "title": title,
              "equation_text": visual.get("full") if kind_out == "formula"
              else None,
              "equation_norm": equation_norm,
              "equation_section": equation_section,
              "reuse_of": reuse_of,
              "anchor": {"label": visual.get("label"),
                         "hook": visual.get("hook")}
              if kind_out == "anchor" else None,
              "diagram": visual.get("diagram") if kind_out == "diagram" else None,
              "diagram_text_warning": diagram_drop_warning,
              "stage_text": False,
              "reports": reports,
              "reason": str((choice or {}).get("reason") or "")[:300]}
    if kind_out == "toc":
        design["toc_items"] = list(visual.get("items") or [])
        design["toc_title"] = str(visual.get("title") or title or "Deep Dive")
        design["toc_reveal_times"] = [float(x) for x in (_toc_times or [])]
    if kind_out == "links":
        design["link_platform"] = visual.get("link_platform")
        design["link_label"] = visual.get("link_label")
        design["link_url"] = visual.get("link_url")
    if kind_out == "diagram" and (has_structured or diagram_text is not None or d_text):
        design["diagram_text"] = d_text if d_text else None
    if resolved_eq_ref is not None and has_structured:
        design["equation_ref"] = resolved_eq_ref
    if p_override:
        design["prompt_override"] = p_override
    directive_outcome = "; ".join(p for p in outcome_parts if p)
    if directive:
        design["directive"] = directive
        design["directive_report"] = directive_outcome
    elif has_structured and directive_outcome:
        design["directive_report"] = directive_outcome
    return {"design": design, "stages": stages}, reports


def apply_configurator_overrides_to_storyboard(
        storyboard, transcript, title, body_duration, catalog,
        prior_equations=None, clip_num=None, kind=None, equation_ref=None,
        diagram=None, diagram_text=None, anchor_label=None, anchor_hook=None,
        directive=None, prompt_override=None, ep_num=None,
        link_platform=None, links_map=None, toc_items=None,toc_title=None,
        toc_times=None, timed_words=None, other_texts=None):
    """Update a stored storyboard in-place with explicit configurator overrides
    for Re-render (layers 2+3). If no fields changed from the stored design,
    leaves the storyboard dict untouched (pure redraw, byte-identical)."""
    if not isinstance(storyboard, dict):
        raise ValueError("storyboard must be a dict")
    stored = storyboard.get("design") or {}
    catalog = list(catalog or [])
    prior = prior_equations or {}
    stored_kind = str(stored.get("kind") or "anchor").lower()
    req_kind = str(kind or stored_kind).strip().lower()
    if req_kind == "equation":
        req_kind = "formula"
    if req_kind not in ("formula", "anchor", "diagram", "links", "toc"):
        req_kind = stored_kind if stored_kind in ("formula", "anchor", "diagram", "links", "toc") else "anchor"

    # Determine stored equation_ref
    stored_eq_ref = stored.get("equation_ref")
    if stored_eq_ref is None and stored.get("equation_norm"):
        for idx, c in enumerate(catalog):
            if c.get("norm") == stored.get("equation_norm"):
                stored_eq_ref = idx
                break
    stored_diag = stored.get("diagram")
    stored_diag_text = str(stored.get("diagram_text") or "").strip()
    stored_anc = stored.get("anchor") or {}
    stored_lab = stored_anc.get("label") or ""
    stored_hook = stored_anc.get("hook") or ""
    stored_link_platform = str(stored.get("link_platform") or "").strip().lower()
    stored_toc_items = list(stored.get("toc_items") or [])
    stored_toc_title = str(stored.get("toc_title") or "").strip()
    stored_dir = str(stored.get("directive") or "")
    stored_po = str(stored.get("prompt_override") or "")

    eff_eq_ref = stored_eq_ref if (equation_ref is None or str(equation_ref).strip() == "") else equation_ref
    eff_diag = (str(diagram).strip().lower() if (diagram is not None and str(diagram).strip() != "")
                else (stored_diag or "groundzero"))
    default_d_txt = default_diagram_stage_text(transcript, title)
    if diagram_text is not None:
        cand_dt = str(diagram_text).strip()[:220]
        eff_diag_text = "" if cand_dt == default_d_txt else cand_dt
    else:
        eff_diag_text = stored_diag_text
    eff_lab = (str(anchor_label).strip() if (anchor_label is not None and str(anchor_label).strip() != "")
               else stored_lab)
    eff_hook = (str(anchor_hook).strip() if (anchor_hook is not None and str(anchor_hook).strip() != "")
                else (stored_hook or hook_sentence(transcript)))
    eff_link_platform = (str(link_platform).strip().lower() if (link_platform is not None and str(link_platform).strip() != "")
                         else (stored_link_platform or "spotify"))
    if toc_items is not None:
        eff_toc_items = _normalize_toc_items(toc_items)
    else:
        eff_toc_items = list(stored_toc_items)
    eff_toc_title = (str(toc_title).strip() if (toc_title is not None and str(toc_title).strip() != "") else (stored_toc_title or str(title or "Deep Dive").strip()))
    eff_toc_times = (list(toc_times) if toc_times is not None
                     else list(stored.get("toc_reveal_times") or []))
    eff_dir = str(directive).strip() if directive is not None else stored_dir
    eff_po = str(prompt_override).strip() if prompt_override is not None else stored_po

    # Check if anything actually changed from the stored design
    same_kind = (req_kind == stored_kind)
    same_dir = (eff_dir == stored_dir)
    same_po = (eff_po == stored_po)
    same_slot = False
    if req_kind == "anchor":
        same_slot = (_normalize_anchor_label(eff_lab, title) == stored_lab and eff_hook == stored_hook)
    elif req_kind == "diagram":
        same_slot = (eff_diag == stored_diag and eff_diag_text == stored_diag_text)
    elif req_kind == "formula":
        try:
            same_slot = (int(eff_eq_ref) == int(stored_eq_ref))
        except Exception:
            same_slot = False
    elif req_kind == "links":
        same_slot = (eff_link_platform == stored_link_platform and bool(stored.get("link_url")))
    elif req_kind == "toc":
        same_slot = (eff_toc_items == stored_toc_items and eff_toc_title == stored_toc_title and bool(stored_toc_items))

    if same_kind and same_slot and same_dir and same_po and storyboard.get("stages"):
        if req_kind == "formula" and not stored.get("equation_tex") and stored.get("equation_norm"):
            eq_idx = stored_eq_ref
            tex = resolve_catalog_tex(
                catalog[eq_idx] if (eq_idx is not None and 0 <= int(eq_idx) < len(catalog)) else {"norm": stored["equation_norm"]},
                idx=eq_idx, ep_num=ep_num)
            if tex:
                updated = dict(storyboard)
                upd_design = dict(stored)
                upd_design["equation_tex"] = tex
                if eq_idx is not None and upd_design.get("equation_ref") is None:
                    upd_design["equation_ref"] = int(eq_idx)
                updated["design"] = upd_design
                return updated, True
        return storyboard, False

    art, reports = design_clip_artifact(
        transcript, title, body_duration, catalog,
        genai_mod=None, prior_equations=prior, clip_num=clip_num,
        directive=eff_dir or None, kind=req_kind, equation_ref=eff_eq_ref,
        diagram=eff_diag, diagram_text=eff_diag_text,
        anchor_label=eff_lab, anchor_hook=eff_hook,
        prompt_override=eff_po or None,
        link_platform=eff_link_platform, links_map=links_map, ep_num=ep_num,
        toc_items=eff_toc_items if req_kind == "toc" else None,
        toc_title=eff_toc_title if req_kind == "toc" else None,
        toc_times=eff_toc_times if req_kind == "toc" else None,
        timed_words=timed_words,
        other_texts=other_texts)
    new_design = art["design"]
    if new_design.get("kind") == "formula" and new_design.get("equation_norm"):
        eq_idx = new_design.get("equation_ref")
        tex = resolve_catalog_tex(
            catalog[eq_idx] if (eq_idx is not None and 0 <= eq_idx < len(catalog)) else {"norm": new_design["equation_norm"]},
            idx=eq_idx, ep_num=ep_num)
        if tex:
            new_design["equation_tex"] = tex
    stages = art["stages"]
    for st in stages:
        st.setdefault("labels", [str(title).upper()[:24]])
        st.setdefault("archetype", "fresh-" + str(st.get("kind", "title")))
    updated = dict(storyboard)
    updated["design"] = new_design
    updated["scenes"] = stages
    updated["stages"] = stages
    updated["total_duration"] = round(float(body_duration), 2)
    return updated, True




ALIASES = {
    '8d': 'eight octonion octonionic dimensional',
    'totality': 'whole substrate',
    'sensory': 'perception interface desktop',
    'division': 'division associator algebra algebras',
    'algebras': 'algebra associator bracket',
    'quaternions': 'quaternion ijk hamilton',
    'volumetric': 'volume knot topology',
    'commutativity': 'artin alternative associator',
    'illusion': 'interface desktop perception',
    'color': 'charge gluon qcd',
    'chiral': 'mirror parity modular',
    'spin': 'fermion half pauli',
    'arrows': 'thermal arrow entropy',
    'time': 'thermal modular arrow entropy',
    'equilibrium': 'balance',
    'imbalance': 'delta asymmetry',
    'creation': 'cosmology infinite',
    'zero': 'ground vacuum origin',
    'state': 'ground vacuum',
    'observer': 'measurement observed wigner',
    'scalar': 'identity higgs',
    'confinement': 'charge gluon qcd',
    'anticolors': 'charge gluon qcd',
    'electric': 'charge maxwell u1',
    'reality': 'real ontology',
    '2d': 'two dimensional flatland',
}


def _expand(toks):
    out = set(toks)
    for t in list(toks):
        hit = ALIASES.get(t)
        if hit:
            out.update(hit.split())
    return out
STOPWORDS = set('the a an and or of to in on for with as at by from is are was were be been it its this that these those we you they he she him her our your their there here what when where which who how why not no yes do does did will would can could should have has had having than then also just into over under more most such only own same so very'.split())


def _tokens(text):
    out = []
    for t in re.findall('[a-z0-9]+', str(text or '').lower()):
        if t in STOPWORDS or len(t) < 2:
            continue
        if len(t) > 5 and t.endswith('ing'):
            t = t[:-3]
        elif len(t) > 4 and t.endswith('es'):
            t = t[:-2]
        elif len(t) > 4 and t.endswith('s') and not t.endswith('ss'):
            t = t[:-1]
        if len(t) > 1 and t not in STOPWORDS:
            out.append(t)
    return out


SECTION_ENTRY_TOPICS = {
    '1.': ['octonion octonian eight totality basis identity substrate division hurwitz',
        'associator associative bracket division hurwitz frobenius alternative artin commutativity',
        'moufang automorphism g2 octonion division',
        'operator multiplication left algebra octonion'],
    '2.': ['free energy inference active perception interface sensory markov surprise bayesian split'],
    '4.': ['modular flow tomita observer ignorance statistical algebra mirror',
        'thermal arrow entropy origin ignorance time observer creation'],
}


def _entry_topics(catalog):
    topics = []
    seen = {}
    for entry in catalog:
        sec = str(entry.get('section', ''))
        key = sec[:2]
        slot = seen.get(key, 0)
        seen[key] = slot + 1
        bank = SECTION_ENTRY_TOPICS.get(key)
        if bank is not None and slot < len(bank):
            topics.append(bank[slot])
        else:
            topics.append(sec)
    return topics


def _directive_forces_anchor(directive):
    """Unnegated 'anchor' word forces kind anchor (e.g. 'make this an
    anchor', 'anchor only'). Never invents; the anchor path is unchanged."""
    toks = set(_tokens(directive or ""))
    if "anchor" not in toks:
        return False
    low = str(directive or "").lower()
    for neg in ("no anchor", "not anchor", "without anchor", "never anchor",
                "don't anchor", "dont anchor", "isn't anchor", "isnt anchor"):
        if neg in low:
            return False
    return True


def _directive_equation_match(directive, catalog):
    """Best catalog member for a directive naming an equation, or None.

    Scores directive words against entry topics + normalized text. The
    pick is always a catalog member (returned as index); None means
    no member matched (caller degrades to anchor and reports it)."""
    dtoks = set(_tokens(directive or ""))
    if not dtoks:
        return None
    topics = _entry_topics(catalog)
    best, best_score = None, 0
    for idx, entry in enumerate(catalog):
        tset = set(_tokens(topics[idx]))
        nset = set(_tokens(entry.get("norm", "")))
        score = 3 * len(dtoks & tset) + len(dtoks & nset)
        if score > best_score:
            best, best_score = idx, score
    if best is not None and best_score >= 4:
        return best
    return None


def _directive_names_equation(directive):
    low = str(directive or "").lower()
    return ("equation" in low or "formula" in low or "theorem" in low
            or "identity" in low or "=" in low)


def _normalize_toc_items(items, max_items=6, max_chars=120):
    """Clean an ordered TOC item list: strip, drop empties, cap count and
    length (word-boundary truncation). Never invents entries."""
    if isinstance(items, str):
        items = items.splitlines()
    out = []
    for x in (items or []):
        s = str(x or "").strip()
        if not s:
            continue
        if len(s) > max_chars:
            cut = s[:max_chars].rsplit(" ", 1)[0].strip() or s[:max_chars].strip()
            s = cut + "\u2026"
        out.append(s)
        if len(out) >= max_items:
            break
    return out


def _directive_word_cap(directive, default=5):
    toks = str(directive or '').lower().replace(',', ' ').replace('.', ' ').replace('-', ' ').split()
    for i, t in enumerate(toks):
        if t in ('word', 'words') and i > 0 and toks[i - 1].isdigit():
            return max(1, int(toks[i - 1]))
    return default


def _directive_forces_toc(directive):
    """A per-clip instruction naming TOC forces kind toc (unnegated)."""
    toks = set(_tokens(directive or ""))
    low = str(directive or "").lower()
    if "table of contents" in low and not ("not table of contents" in low or "no table of contents" in low):
        return True
    for word in ("toc", "outline"):
        if word not in toks:
            continue
        for neg in ("no " + word, "not " + word, "without " + word,
                    "never " + word, "don't " + word, "dont " + word,
                    "isn't " + word, "isnt " + word):
            if neg in low:
                break
        else:
            return True
    return False


def _resolve_toc_items(transcript, title, toc_items, toc_times, timed_words,
                       body_duration, directive, reports, outcome_parts,
                       max_words=5, other_texts=None):
    """Single resolution site (Issue 204): explicit typed items, else the
    transcript keyword map, else a visible failure. Never falls back to
    transcript sentences/fragments, never to Gemini, never to OCR: a TOC
    that cannot name credible memory words must say so instead of
    inventing an outline.

    Returns (items, times). Typed items keep their order and get evenly
    spread reveal times with a final hold; keyword items carry the
    selected occurrence word-start times.
    """
    import toc_keywords as _kw
    other_texts = [str(t or "") for t in (other_texts or []) if str(t or "").strip()]
    items = _normalize_toc_items(toc_items if toc_items is not None else [])
    if toc_times is not None:
        times = [max(0.0, float(t or 0.0)) for t in (toc_times or [])]
        if len(times) == len(items) and items:
            reports.append("toc-times: stored design times reused")
            return items, times
    if items:
        times = _kw.even_times_for_typed(len(items), body_duration)
        outcome_parts.append("toc-items: typed (%d items)" % len(items))
        reports.append("toc-items: typed (%d items)" % len(items))
        reports.append("toc-times: even spread with final hold: %s"
                       % ", ".join("%.1fs" % t for t in times))
        return items, times
    if not timed_words:
        raise Exception('TOC keyword map needs timestamped transcript words and this clip has none - '
                        'transcribe/caption this clip first, or type short outline '
                        'titles (one per line) in the TOC box and press Design this clip.')
    kw = _kw.extract_keyword_toc(
        timed_words, body_duration, title=title, other_texts=other_texts or None,
        directive=directive)
    for _r in kw["reports"]:
        reports.append(_r)
        outcome_parts.append(_r)
    items = _normalize_toc_items(kw["items"])
    if max_words and max_words > 0:
        items = _normalize_toc_items(
            [" ".join(str(x).split()[:max_words]) for x in items])
    return items, [float(t) for t in kw["times"][:len(items)]]


def _deterministic_choice(transcript, title, hook, catalog, prior,
                         directive=None):
    '''One deterministic design call per clip (no AI key needed).

    Matches the clip title+transcript against the episode-page catalog.
    Returns a choice dict in the Gemini shape. Cannot invent: the equation
    is always a catalog member by construction. A non-empty directive acts
    as a topic hint (score boost); forced outcomes are resolved by the
    caller before this runs.'''
    title_toks = _expand(set(_tokens(title)))
    title_raw = set(_tokens(title))
    text_toks = _expand(set(_tokens(transcript)))
    topics = _entry_topics(catalog)
    hint_toks = _expand(set(_tokens(directive))) if directive else set()
    scored = []
    for idx, entry in enumerate(catalog):
        tset = set(_tokens(topics[idx]))
        overlap_title = title_toks & tset
        score = 4 * len(overlap_title) + len(text_toks & tset)
        if hint_toks:
            score += 2 * len(hint_toks & tset)
        used = any(e == entry.get('norm') for e in (prior or {}).values())
        scored.append((score, bool(overlap_title), used, idx))
    scored.sort(reverse=True)
    gated = [(s, u, x) for (s, g, u, x) in scored if s >= 5 and (title_raw & set(_tokens(topics[x])))]
    if gated:
        gated.sort(reverse=True)
        _, used, idx = gated[0]
        entry = catalog[idx]
        return {'kind': 'equation', 'equation_ref': idx,
                'equation_display': entry.get('norm', '')[:140],
                'anchor_label': None, 'diagram': None,
                'reason': 'deterministic title+transcript overlap'}
    words = [w for w in re.sub('[^A-Za-z0-9 ]', '', title).split() if w][:4]
    return {'kind': 'anchor', 'equation_ref': None,
            'equation_display': '', 'anchor_label': (" ".join(words).upper() or title.upper()[:24]),
            'diagram': None,
            'reason': 'deterministic: no catalog equation clears threshold'}
def check_equation_reuse(equation_norm, prior_equations, clip_num):
    for other_clip, other_eq in (prior_equations or {}).items():
        if other_eq and other_eq == equation_norm and str(other_clip) != str(
                clip_num):
            return other_clip
    return None


def _lit(s):
    return json.dumps(str(s or ""), ensure_ascii=False)


FOCUS_MAX_CHARS = 36
SUB_ROW_FONT_SIZE = 14

# Equation TeX sources, verbatim from the author's page markdown
# (deepDive src/249.md display blocks, in page order). The stored
# plain-text norms are lossy renderings of these same equations.
EPISODE_TEX_SOURCES = [
    r'x = x_0 e_0 + \sum_{i=1}^7 x_i e_i',
    r'[x, y, z] \equiv (xy)z - x(yz) \neq 0',
    r'(ux)(yu) = u(xy)u',
    r'L_x y \equiv xy \quad \text{for } x, y \in \mathbb{O}',
    (r'F = \mathbb{E}_{q(\eta)} \left[ \ln q(\eta) - \ln p(\eta, s) '
     r'\right] = D_{\mathrm{KL}}\left(q(\eta) \,||\, p(\eta | s)'
     r'\right) - \ln p(s)'),
    (r'\alpha_t^\rho(A) = \Delta^{it} A \Delta^{-it} \quad \forall A '
     r'\in \mathcal{M}, \; t \in \mathbb{R}'),
    r't_{\mathrm{thermal}} = -\frac{1}{\beta} \ln \rho',
]


def match_tex_for_norm(norm):
    """Map a stored plain-text equation norm to its TeX source index.

    Returns the index into EPISODE_TEX_SOURCES, or None when the norm
    is not one of the four equations the 249 designs use (the caller
    must refuse to render math in that case, never invent TeX).
    """
    t = str(norm or '')
    if ('D KL (' in t or 'D_KL (' in t) and (t.startswith('F = E q') or t.startswith('F = E_q')):
        return 4
    if t.startswith('[ x , y , z ]'):
        return 1
    if t.startswith('t thermal') or t.startswith('t_thermal'):
        return 6
    if t.startswith('\u03b1 t \u03c1') or t.startswith('\u03b1_t'):
        return 5
    return None


def split_tex_rows(tex):
    """Split TeX into rows at top-level operators only.

    Breaks before depth-0 ``=`` (always binary) and depth-0 ``+``/``-``
    that follow an operand (never unary, never mid-number, never inside
    any ``{}``/``()``/``[]``/``\\left…\\right`` group). Returns the
    list of row strings; a single row when nothing qualifies.
    """
    ops = []
    depth = 0
    i, n = 0, len(tex)
    while i < n:
        ch = tex[i]
        if ch == '\\':
            j = i + 1
            if j < n and tex[j] == '\\':
                i += 2
                continue
            if j < n and tex[j] == ' ':
                i += 2
                continue
            k = j
            while k < n and tex[k].isalpha():
                k += 1
            word = tex[j:k]
            if word in ('left', 'right'):
                depth += 1 if word == 'left' else -1
                i = k
                # Issue 199: consume the delimiter after \left/\right
                # (opening AND closing) so it never leaks into depth.
                if k < n and tex[k] in '([{)}]|.':
                    i = k + 1
                continue
            if word in ('begin', 'end'):
                depth += 1 if word == 'begin' else -1
                i = k
                if k < n and tex[k] == '{':
                    close_b = tex.find('}', k + 1)
                    if close_b != -1:
                        i = close_b + 1
                continue
            i = k if k > j else j + 1
            continue
        if ch in '{([':
            depth += 1
        elif ch in '})]':
            depth -= 1
        elif depth == 0 and ch == '=':
            ops.append(i)
        elif depth == 0 and ch in '+-':
            j = i - 1
            while j >= 0 and tex[j] in ' \t':
                j -= 1
            if j >= 0 and (tex[j].isalnum() or tex[j] in ')}]'):
                ops.append(i)
        i += 1
    if not ops:
        return [tex.strip()]
    rows, start = [], 0
    for o in ops:
        rows.append(tex[start:o].strip())
        start = o
    rows.append(tex[start:].strip())
    return [r for r in rows if r]


ROW_MAX_PT = 440.0


def _katex_validate(tex):
    """Strict-parse gate: the TeX must be valid KaTeX (npm global).

    Raises on any failure (missing node/katex or a parse error) so the
    caller refuses instead of rendering something unvalidated.
    """
    import os
    import shutil
    import subprocess
    node = shutil.which('node')
    if not node:
        raise RuntimeError('katex gate: node not found')
    npm = shutil.which('npm')
    node_path = os.environ.get('NODE_PATH') or ''
    if not node_path and npm:
        try:
            p = subprocess.run(
                [npm, 'root', '-g'], capture_output=True, text=True,
                timeout=30)
            if p.returncode == 0 and p.stdout.strip():
                node_path = p.stdout.strip()
        except Exception:
            pass
    js = ('const k=require("katex");'
          'k.renderToString(%s,{throwOnError:true});'
          'console.log("TEX-OK");' % __import__('json').dumps(tex))
    env = dict(os.environ)
    if node_path:
        env['NODE_PATH'] = (node_path + os.pathsep +
                            env.get('NODE_PATH', ''))
    r = subprocess.run([node, '-e', js], capture_output=True, text=True,
                       timeout=60, env=env)
    if r.returncode != 0 or 'TEX-OK' not in (r.stdout or ''):
        raise RuntimeError('katex gate rejected TeX: ' +
                           ((r.stderr or r.stdout)[:300] if r else '?'))


def _svg_width_pt(path):
    import re as _re2
    with open(path, 'rb') as fh:
        raw = fh.read()[:2000].decode('utf-8', 'replace')
    m = _re2.search(r'width="([\d.]+)pt"', raw)
    return float(m.group(1)) if m else 0.0


_MATHTEXT_ENV_DELIMS = {
    'pmatrix': ('(', ')'),
    'bmatrix': ('[', ']'),
    'Bmatrix': (r'\{', r'\}'),
    'vmatrix': ('|', '|'),
    'Vmatrix': (r'\|', r'\|'),
    'matrix': ('.', '.'),
    'smallmatrix': ('(', ')'),
    'cases': (r'\{', '.'),
    'dcases': (r'\{', '.'),
    'rcases': ('.', r'\}'),
    'aligned': ('.', '.'),
    'align': ('.', '.'),
    'align*': ('.', '.'),
    'array': ('.', '.'),
    'gathered': ('.', '.'),
    'split': ('.', '.'),
}


def _install_centered_mathtext_substack():
    """Patch matplotlib._mathtext.Parser.substack once so multi-row columns
    (from pmatrix/bmatrix/substack) are vertically centered on the math axis
    inside \\left(...)\\right) delimiters."""
    try:
        import matplotlib._mathtext as _mt
        if getattr(_mt.Parser, '_dd_centered_substack', False):
            return
        _orig_substack = _mt.Parser.substack

        def _centered_substack(self, toks):
            res = _orig_substack(self, toks)
            try:
                state = self.get_state()
                axis_h = state.fontset.get_axis_height(
                    state.font, state.fontsize, state.dpi)
                hlist = res[0]
                vlt = hlist.children[0]
                vlt.shift_amount = (vlt.height - vlt.depth) / 2.0 - axis_h
                hlist.hpack()
            except Exception:
                pass
            return res

        _mt.Parser.substack = _centered_substack
        _mt.Parser._dd_centered_substack = True
    except Exception:
        pass


def _split_top_level_tex(s, sep):
    parts = []
    depth = 0
    start = 0
    i = 0
    n = len(s)
    L = len(sep)
    while i < n:
        if s[i : i + L] == sep and depth == 0:
            parts.append(s[start:i])
            i += L
            start = i
            continue
        ch = s[i]
        if ch == '\\':
            i += 2
            continue
        if ch in '{([':
            depth += 1
        elif ch in '})]':
            depth = max(0, depth - 1)
        i += 1
    parts.append(s[start:])
    return parts


def _convert_env_to_mathtext(env_name, body):
    ldelim, rdelim = _MATHTEXT_ENV_DELIMS.get(env_name, ('.', '.'))
    body = str(body or '').strip()
    if env_name == 'array' and body.startswith('{'):
        d = 0
        for idx, ch in enumerate(body):
            if ch == '{':
                d += 1
            elif ch == '}':
                d -= 1
                if d == 0:
                    body = body[idx + 1:].strip()
                    break
    raw_rows = [r.strip() for r in _split_top_level_tex(body, r'\\') if r.strip()]
    if not raw_rows:
        return ''
    grid = [[c.strip() or r'\;' for c in _split_top_level_tex(r, '&')]
            for r in raw_rows]
    n_cols = max(len(r) for r in grid)
    for r in grid:
        while len(r) < n_cols:
            r.append(r'\;')
    cols = []
    for c_idx in range(n_cols):
        col_cells = [grid[r_idx][c_idx] for r_idx in range(len(grid))]
        cols.append(r'\substack{' + r' \\ '.join(col_cells) + '}')
    inner = r' \;\; '.join(cols)
    if ldelim == '.' and rdelim == '.':
        return inner
    return rf'\left{ldelim} {inner} \right{rdelim}'


def _normalize_katex_to_mathtext(tex):
    """Translate KaTeX-valid constructs (matrix environments, sizing macros,
    command aliases) into matplotlib-mathtext equivalents so the SVG renderer
    supports the full subset accepted by _katex_validate."""
    out = str(tex or '').strip()
    # 0. Brace annotations (@B@underbrace/@B@overbrace): matplotlib
    # mathtext has no extensible horizontal brace, so emulate with
    # @B@underset/@B@overset + @B@underline/@B@overline. Labels survive
    # verbatim (never substituted, never deleted).
    out = _translate_brace_annotations(out)
    # 1. Convert environments (\begin{pmatrix}...\end{pmatrix}, etc.), innermost first
    env_pat = re.compile(r'\\begin\{([A-Za-z*]+)\}([\s\S]*?)\\end\{\1\}')
    while True:
        m = env_pat.search(out)
        if not m:
            break
        env_name = m.group(1)
        if env_name not in _MATHTEXT_ENV_DELIMS:
            raise RuntimeError(
                f"Manim formula renderer does not support '\\begin{{{env_name}}}' "
                f"— pick an equation without it.")
        repl = _convert_env_to_mathtext(env_name, m.group(2))
        out = out[:m.start()] + repl + out[m.end():]
    # Check for any remaining unclosed or unsupported \begin{...}
    m_rem = re.search(r'\\begin\{([^}]+)\}', out)
    if m_rem:
        raise RuntimeError(
            f"Manim formula renderer does not support '\\begin{{{m_rem.group(1)}}}' "
            f"— pick an equation without it.")
    # 2. Sizing macros (\Big, \bigg, \big, \Bigg, and l/r/m variants)
    out = re.sub(
        r'\\(?:[Bb]igg?[lrm]?)(?![A-Za-z])\s*(\\?[()\[\]|{}]|\\[A-Za-z]+)',
        r'\1', out)
    out = re.sub(r'\\(?:[Bb]igg?[lrm]?)(?![A-Za-z])', '', out)
    # 3. KaTeX command aliases not built into matplotlib mathtext
    cmd_aliases = [
        (r'\\implies(?![A-Za-z])', r'\\Rightarrow'),
        (r'\\iff(?![A-Za-z])', r'\\Leftrightarrow'),
        (r'\\impliedby(?![A-Za-z])', r'\\Leftarrow'),
        (r'\\ge(?![A-Za-z])', r'\\geq'),
        (r'\\le(?![A-Za-z])', r'\\leq'),
        (r'\\ne(?![A-Za-z])', r'\\neq'),
        (r'\\land(?![A-Za-z])', r'\\wedge'),
        (r'\\lor(?![A-Za-z])', r'\\vee'),
        (r'\\lnot(?![A-Za-z])', r'\\neg'),
        (r'\\gets(?![A-Za-z])', r'\\leftarrow'),
        (r'\\empty(?![A-Za-z])', r'\\emptyset'),
        (r'\\degree(?![A-Za-z])', r'^\\circ'),
        (r'\\colon(?![A-Za-z])', r':'),
        (r'\\rvert(?![A-Za-z])', r'|'),
        (r'\\lvert(?![A-Za-z])', r'|'),
        (r'\\rVert(?![A-Za-z])', r'\\|'),
        (r'\\lVert(?![A-Za-z])', r'\\|'),
        (r'\\textasciitilde(?![A-Za-z])', r'\\sim'),
        (r'\\ldots(?![A-Za-z])', r'\\dots'),
    ]
    for pat, rep in cmd_aliases:
        out = re.sub(pat, rep, out)
    return out


def _read_braced(s, i, cmd_name):
    """Read a {...} group starting at s[i]; return (inner, next_index)."""
    assert s[i] == '{', (cmd_name, i)
    depth, j = 0, i
    while j < len(s):
        if s[j] == '{':
            depth += 1
        elif s[j] == '}':
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1
    raise RuntimeError(
        "Manim formula renderer does not support '%s' — unbalanced braces; pick an equation without it."
        % cmd_name)


def _translate_braces_once(tex):
    """Translate one layer of \\underbrace/\\overbrace; return (changed, tex)."""
    out, i, changed = [], 0, False
    while i < len(tex):
        cmd = None
        for _c in ('underbrace', 'overbrace'):
            if tex.startswith('\\' + _c, i):
                _after = i + 1 + len(_c)
                if _after >= len(tex) or not tex[_after].isalpha():
                    cmd = _c
                    break
        if cmd is None:
            out.append(tex[i])
            i += 1
            continue
        j = i + 1 + len(cmd)
        while j < len(tex) and tex[j] in ' 	':
            j += 1
        if j >= len(tex) or tex[j] != '{':
            out.append(tex[i])
            i += 1
            continue
        body, k = _read_braced(tex, j, '\\' + cmd)
        label, k2 = '', k
        kk = k
        while kk < len(tex) and tex[kk] in ' 	':
            kk += 1
        if kk < len(tex) and tex[kk] in '_^':
            kk2 = kk + 1
            while kk2 < len(tex) and tex[kk2] in ' 	':
                kk2 += 1
            if kk2 < len(tex) and tex[kk2] == '{':
                label, k2 = _read_braced(tex, kk2, '\\' + cmd)
            elif kk2 < len(tex) and tex[kk2] == '\\':
                t = kk2 + 1
                while t < len(tex) and tex[t].isalpha():
                    t += 1
                label, k2 = tex[kk2:t], t
            elif kk2 < len(tex):
                label, k2 = tex[kk2], kk2 + 1
        if cmd == 'underbrace':
            inner = '\\underline{%s}' % body
            repl = ('\\underset{%s}{%s}' % (label, inner)) if label else inner
        else:
            inner = '\\overline{%s}' % body
            repl = ('\\overset{%s}{%s}' % (label, inner)) if label else inner
        out.append(repl)
        i = k2
        changed = True
    return changed, ''.join(out)


def _translate_brace_annotations(tex):
    """Translate all \\underbrace/\\overbrace to mathtext-safe stacking.

    Runs to a fixpoint (bounded) so nested annotations translate too.
    Labels are copied verbatim.
    """
    for _ in range(10):
        changed, tex = _translate_braces_once(tex)
        if not changed:
            break
    return tex


def tex_renderability(tex):
    """Renderability preflight using the SAME capability the SVG renderer
    uses (KaTeX gate + mathtext normalizer). Returns (True, None) or
    (False, reason-naming-the-construct). No files, no render.
    """
    try:
        _katex_validate(tex)
    except Exception as exc:
        # KaTeX names the offender at the END of its message
        # ("ParseError: ... No such environment: foo ..."), so keep
        # the tail, single-lined, instead of the head stack.
        _tail = ' '.join(str(exc).split())[-220:]
        return (False, 'katex gate rejected TeX: %s' % _tail)
    try:
        _normalize_katex_to_mathtext(tex)
    except RuntimeError as exc:
        msg = str(exc)
        if msg.startswith('Manim formula renderer does not support '):
            return (False, msg)
        return (False, 'Manim formula renderer does not support an equation construct: %s' % msg[:120])
    except Exception as exc:
        return (False, 'Manim formula renderer cannot normalize TeX: %s' % str(exc)[:120])
    return (True, None)


def annotate_catalog_renderability(catalog, ep_num=None):
    """Mark each catalog entry with renderable/unsupported (in place).

    Uses tex_renderability (gate + normalizer = the renderer front end),
    so the picker marks match what the renderer accepts. Entries without
    a resolvable TeX source are marked not-renderable (no silent fallback
    later). Returns the catalog.
    """
    for idx, entry in enumerate(catalog or []):
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get('renderable'), bool):
            continue
        tex = entry.get('tex') or resolve_catalog_tex(entry, idx=idx, ep_num=ep_num)
        if not tex:
            entry['renderable'] = False
            entry['unsupported'] = 'no TeX source'
            continue
        ok, why = tex_renderability(tex)
        entry['renderable'] = bool(ok)
        entry['unsupported'] = None if ok else why
    return catalog


def preflight_formula_choice(ep_num, equation_ref):
    """Synchronous design-accept preflight for an explicit formula pick.

    Renders the chosen catalog equation to a temp SVG with the SAME
    renderer the design will use. Returns None when renderable, else the
    clean refusal naming the unsupported construct. Infra failures
    (unreachable catalog) return None — the worker fast-fails as today;
    only renderability refusals block the queue.
    """
    import tempfile as _tf
    import shutil as _sh
    try:
        catalog = fetch_episode_equations(ep_num)
    except Exception:
        return None
    try:
        ref = int(equation_ref)
    except Exception:
        return "bad equation_ref %r — pick an equation from the catalog" % (equation_ref,)
    if not (0 <= ref < len(catalog or [])):
        return "equation_ref %d out of range (catalog has %d) — pick an equation from the catalog" % (ref, len(catalog or []))
    tex = resolve_catalog_tex(catalog[ref], idx=ref, ep_num=ep_num)
    if not tex:
        return "catalog [%d] has no TeX source — pick another equation" % ref
    tmp = _tf.mkdtemp(prefix='texpreflight')
    try:
        render_tex_rows_svg(tex, tmp, 'preflight')
    except Exception as exc:
        return _format_clean_tex_render_error(exc, tex)
    finally:
        _sh.rmtree(tmp, ignore_errors=True)
    return None


def _format_clean_tex_render_error(raw_exc, original_tex):
    """Turn a raw parser/mathtext exception into a plain-language design error
    naming the unsupported construct, never exposing ParseFatalException or
    char/line/col coordinates."""
    msg = str(raw_exc or '')
    if msg.startswith('Manim formula renderer does not support '):
        return msg
    m_env = re.search(r'\\begin\{([^}]+)\}', str(original_tex or ''))
    if m_env and (r'\begin' in msg or m_env.group(1) in msg):
        construct = rf'\begin{{{m_env.group(1)}}}'
        return (f"Manim formula renderer does not support '{construct}' "
                f"— pick an equation without it.")
    m_sym = re.search(r'Unknown symbol:\s*(\\[A-Za-z]+)', msg)
    if m_sym:
        construct = m_sym.group(1)
        return (f"Manim formula renderer does not support '{construct}' "
                f"— pick an equation without it.")
    m_esc = re.search(r'Undefined control sequence\s*(\\[A-Za-z]+)', msg)
    if m_esc:
        construct = m_esc.group(1)
        return (f"Manim formula renderer does not support '{construct}' "
                f"— pick an equation without it.")
    m_cmd = re.findall(r'\\[A-Za-z]+', str(original_tex or ''))
    construct = m_cmd[0] if m_cmd else str(original_tex or '')[:32].strip()
    return (f"Manim formula renderer does not support '{construct}' "
            f"— pick an equation without it.")


def _render_one_tex_svg(tex, path, fontsize=22):
    import matplotlib
    matplotlib.use('SVG')
    import matplotlib.pyplot as plt
    _install_centered_mathtext_substack()
    norm_tex = _normalize_katex_to_mathtext(tex)
    fig = plt.figure(figsize=(8, 2))
    try:
        fig.patch.set_alpha(0.0)
        fig.text(0.01, 0.4, '$%s$' % norm_tex, fontsize=fontsize, color='white')
        fig.savefig(path, format='svg', transparent=True,
                    bbox_inches='tight', pad_inches=0.05)
    except Exception as exc:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
        raise RuntimeError(_format_clean_tex_render_error(exc, tex)) from None
    finally:
        plt.close(fig)


def render_tex_rows_svg(tex, out_dir, tag, fontsize=22):
    """Validate (KaTeX gate), split if needed, render TeX rows to SVG.

    Returns row SVG paths (absolute, forward slashes). Single row when
    the whole equation fits ROW_MAX_PT; otherwise split at top-level
    operators only. The Manim side additionally scales the row group
    to the pane, so fit is guaranteed twice over.
    """
    import os as _os
    try:
        _katex_validate(tex)
    except Exception as exc:
        raise RuntimeError(_format_clean_tex_render_error(exc, tex)) from None
    _os.makedirs(out_dir, exist_ok=True)
    whole = _os.path.join(out_dir, '%s_row0.svg' % tag)
    _render_one_tex_svg(tex, whole, fontsize=fontsize)
    if _svg_width_pt(whole) <= ROW_MAX_PT:
        return [whole.replace('\\', '/')]
    rows = split_tex_rows(tex)
    if len(rows) <= 1:
        return [whole.replace('\\', '/')]
    try:
        _os.remove(whole)
    except OSError:
        pass
    out = []
    try:
        for idx, row in enumerate(rows):
            path = _os.path.join(out_dir, '%s_row%d.svg' % (tag, idx))
            _render_one_tex_svg(row, path, fontsize=fontsize)
            out.append(path.replace('\\', '/'))
    except Exception:
        for p in out:
            try:
                if _os.path.exists(p):
                    _os.remove(p)
            except OSError:
                pass
        raise
    return out


def _format_focus(text, limit=FOCUS_MAX_CHARS):
    """Uppercase footer focus label, numeric section prefix stripped,
    truncated at a word boundary (with ellipsis) so the sub-row never
    collides. The single-line budget (~36 caps at sub-row size) was
    measured from rendered frames; longer section names cannot fit."""
    t = re.sub(r'^\d+\.\s*', '', str(text or '')).strip().upper()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    if ' ' in cut:
        cut = cut.rsplit(' ', 1)[0]
    return cut + "\u2026"


def _chrome_bottom(title, archetype="", ep=None):
    """Two-row footer: clip PLAN title above the divider line; below the
    line the archetype type (left) and the fixed credit (right).

    Below-left is the clip's archetype (ANCHOR / FORMULA / DIAGRAM),
    constant through the clip -- never the focus. Below-right is
    always ``deepDive podcast \u00b7 Ep {ep}`` (mixed case,
    middle-dot, episode number always present). The footer title
    shrink-fits long titles (clip 0) instead of truncating.

    The untouched render engine's base scene draws its own duplicate
    rule + sub-row at y ~-3.35/-3.6; this module may not touch the
    engine file, so the chrome first paints a black cover strip over
    that region, then draws the single canonical footer on top.
    """
    arch = str(archetype or "ANCHOR").upper()
    if arch not in ("ANCHOR", "FORMULA", "DIAGRAM", "LINKS", "TOC"):
        arch = "ANCHOR"
    right = ("deepDive podcast \u00b7 Ep " + str(ep) if ep
             else "deepDive podcast")
    parts = [
        f'    _cover = Rectangle(width=8.0, height=0.85, '
        f'fill_color="#000000", fill_opacity=1, '
        f'stroke_width=0).move_to([0, -3.65, 0])\n',
        f'    bottom = Text({_lit(title.upper())}, font="DejaVu Sans", '
        f'font_size=22, color="#FFFFFF")\n',
        f'    _btw = bottom.width\n',
        f'    if _btw > 6.8:\n',
        f'        bottom.scale_to_fit_width(6.8)\n',
        f'    bottom.move_to([0, -2.70, 0])\n',
        f'    foot = Line([-3.4, -3.45, 0], [3.4, -3.45, 0], '
        f'color="#FFFFFF", stroke_width=2, stroke_opacity=0.35)\n',
        f'    _arch_l = Text({_lit(arch)}, font="DejaVu Sans", '
        f'font_size={SUB_ROW_FONT_SIZE}, color="#FFFFFF")\n'
        f'    _arch_l.move_to('
        f'[-3.4 + _arch_l.width / 2, -3.72, 0])\n',
    ]
    adds = ['_cover', 'bottom', 'foot', '_arch_l']
    parts.append(
        f'    _focus_r = Text({_lit(right)}, font="DejaVu Sans", '
        f'font_size={SUB_ROW_FONT_SIZE}, color="#FFFFFF")\n'
        f'    _focus_r.move_to('
        f'[3.4 - _focus_r.width / 2, -3.72, 0])\n')
    adds.append('_focus_r')
    parts.append(f'    self.add({", ".join(adds)})\n')
    return "".join(parts)


def _timings(duration):
    dur = max(3.0, float(duration))
    t_enter = round(min(1.0, dur * 0.15), 2)
    t_build = round(min(2.5, dur * 0.30), 2)
    t_hold = round(max(1.0, dur - t_enter - t_build), 2)
    return t_enter, t_build, t_hold


def _render_stage_body(stage, cls_name, duration):
    """Deterministic white-on-black Manim code for one fresh stage.

    Formula stages embed KaTeX-validated TeX as vector paths;
    every stage also shows its sentence text on the pane. Every
    template keeps the clip title chrome at the bottom, fills the
    canvas (never left-empty), and ends with slow ambient motion
    so the frame is visibly alive.
    """
    kind = str(stage.get("kind") or "title").lower()
    title = str(stage.get("title") or "DEEP DIVE")
    visual = stage.get("visual") or {}
    t_enter, t_build, t_hold = _timings(duration)
    arch = str((stage or {}).get("_render_archetype") or "").upper()
    if arch not in ("ANCHOR", "FORMULA", "DIAGRAM", "LINKS", "TOC"):
        _ak = str(stage.get("kind") or "").lower()
        arch = {"formula": "FORMULA",
                "diagram": "DIAGRAM",
                "links": "LINKS", "toc": "TOC"}.get(_ak, "ANCHOR")
    ep = (stage or {}).get("_render_ep")
    # Above-line chrome title is the clip's PLAN title (transient
    # in-memory ``_render_title`` hint from the render driver; falls
    # back to the stage title when no hint is present). Below-left is
    # the clip-constant archetype (transient ``_render_archetype``
    # hint from the driver, taken from the board design kind).
    chrome_title = str((stage or {}).get("_render_title") or title)
    if kind == "links":
        link_url = str(visual.get("link_url") or EPISODE_PAGE_URL.format(ep=ep or "index")).strip()
        link_label = str(visual.get("link_label") or LINK_LABELS.get(str(visual.get("link_platform") or "web").lower(), "Web")).strip()
        box_side = 3.6
        cx, cy = 0.0, 0.45
        bars = _qr_horizontal_bars(link_url, box_side=box_side, quiet=4, cx=cx, cy=cy)
        head_links = (
            f"class {cls_name}(Scene):\n    def construct(self):\n"
            + _chrome_bottom(chrome_title, archetype="LINKS", ep=ep)
            + f'    _top_t = Text({_lit(chrome_title)}, font="DejaVu Sans", weight=BOLD, font_size=22, color="#FFFFFF")\n'
            + f'    if _top_t.width > 6.6:\n'
            + f'        _top_t.scale_to_fit_width(6.6)\n'
            + f'    _top_t.move_to([0, 3.25, 0])\n'
            + f'    _top_div = Line([-3.2, 2.82, 0], [3.2, 2.82, 0], color="#FFFFFF", stroke_width=2, stroke_opacity=0.35)\n'
            + f'    _qr_bg = Square(side_length={box_side}, fill_color="#FFFFFF", fill_opacity=1.0, stroke_width=0).move_to([{cx}, {cy}, 0])\n'
            + f'    _qr_bars = VGroup(*[Rectangle(width=w, height=h, fill_color="#000000", fill_opacity=1.0, stroke_width=0).move_to([x, y, 0]) for (w, h, x, y) in {bars!r}])\n'
            + f'    _qr_grp = VGroup(_qr_bg, _qr_bars)\n'
            + f'    _dest_lbl = Text({_lit(link_label)}, font="DejaVu Sans", weight=BOLD, font_size=24, color="#FFFFFF").move_to([0, -1.85, 0])\n'
            + f'    if _dest_lbl.width > 6.2:\n'
            + f'        _dest_lbl.scale_to_fit_width(6.2)\n'
            + f'    self.add(_top_t, _top_div, _qr_grp, _dest_lbl)\n'
            + f'    self.play(_dest_lbl.animate.scale(1.04), run_time={t_enter + t_build:.2f})\n'
            + f'    self.play(_dest_lbl.animate.scale(1 / 1.04), run_time={t_hold:.2f})\n'
        )
        return head_links
    if kind == "toc":
        items = [str(x) for x in (visual.get("items") or [])][:6]
        try:
            bright = int(visual.get("toc_bright", -1))
        except Exception:
            bright = -1
        try:
            shown = int(visual.get("toc_visible", len(items)))
        except Exception:
            shown = len(items)
        shown = max(0, min(len(items), shown))
        if bright >= shown:
            bright = shown - 1
        head_txt = str(visual.get("title") or title or "Deep Dive")
        parts = [
            f"class {cls_name}(Scene):\n    def construct(self):\n",
            f'    _toc_t = Text({_lit(head_txt)}, font="DejaVu Sans", weight=BOLD, font_size=34, color="#FFFFFF")\n',
            '    if _toc_t.width > 6.6:\n        _toc_t.scale_to_fit_width(6.6)\n    _toc_t.move_to([0, 2.95, 0])\n',
            '    _toc_t_div = Line([-3.6, 2.45, 0], [3.6, 2.45, 0], color="#FFFFFF", stroke_width=2, stroke_opacity=0.35)\n',
        ]
        _ty = 1.55
        for _i in range(shown):
            _col = "#FFFFFF" if (bright < 0 or _i == bright) else "#888888"
            parts.append(
                f'    _toc_{_i} = Text({_lit(items[_i])}, font="DejaVu Sans", font_size=26, color="{_col}")\n' +
                f'    if _toc_{_i}.width > 6.4:\n        _toc_{_i}.scale_to_fit_width(6.4)\n    _toc_{_i}.move_to([0, {_ty:.2f}, 0])\n')
            _ty -= 0.80
        parts.extend([
            '    _cover = Rectangle(width=8.0, height=0.85, fill_color="#000000", fill_opacity=1, stroke_width=0).move_to([0, -3.65, 0])\n',
            '    _foot = Line([-3.4, -3.45, 0], [3.4, -3.45, 0], color="#FFFFFF", stroke_width=2, stroke_opacity=0.35)\n',
            f'    _toc_l = Text({_lit("TOC")}, font="DejaVu Sans", font_size={SUB_ROW_FONT_SIZE}, color="#FFFFFF")\n',
            '    _toc_l.move_to([-3.4 + _toc_l.width / 2, -3.72, 0])\n',
            f'    _toc_r = Text({_lit(("deepDive podcast · Ep " + str(ep)) if ep else "deepDive podcast")}, font="DejaVu Sans", font_size={SUB_ROW_FONT_SIZE}, color="#FFFFFF")\n',
            '    _toc_r.move_to([3.4 - _toc_r.width / 2, -3.72, 0])\n',
        ])
        _all_ids = ["_toc_t", "_toc_t_div"] + ["_toc_%d" % i for i in range(shown)] + ["_cover", "_foot", "_toc_l", "_toc_r"]
        if shown > 0 and bright >= 0:
            _prior_ids = ["_toc_t", "_toc_t_div"] + ["_toc_%d" % i for i in range(max(0, shown - 1))] + ["_cover", "_foot", "_toc_l", "_toc_r"]
            _new_id = "_toc_%d" % (shown - 1)
            parts.append('    self.add(%s)\n' % ", ".join(_prior_ids))
            parts.append(f'    self.play(FadeIn({_new_id}, shift=RIGHT*0.25), run_time={t_enter})\n')
            parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1.015), run_time={t_build})\n')
            parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1 / 1.015), run_time={t_hold})\n')
        else:
            parts.append('    self.add(%s)\n' % ", ".join(_all_ids))
            parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1.015), run_time={t_enter + t_build})\n')
            parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1 / 1.015), run_time={t_hold})\n')
        return "".join(parts)
    head = (f"class {cls_name}(Scene):\n    def construct(self):\n"
            + _chrome_bottom(chrome_title, archetype=arch, ep=ep))
    if kind == "formula":
        svg_rows = (stage or {}).get("_render_svg_rows") or []
        if svg_rows:
            # Real math: KaTeX-validated TeX rendered to SVG rows by
            # the driver, embedded as vector paths. The row group is
            # scaled to the pane (width 5.8u ~= 536px, height-capped),
            # so fit is guaranteed regardless of equation width.
            parts = []
            for i, p in enumerate(svg_rows):
                parts.append(
                    f'    _eqr{i} = SVGMobject({_lit(p)})\n')
            group = ('    _eq_rows = VGroup(%s).arrange(DOWN, buff=0.35, '
                     'aligned_edge=ORIGIN)\n'
                     % ", ".join("_eqr%d" % i
                                 for i in range(len(svg_rows))))
            return (head + "".join(parts) + group +
                    '    _eq_rows.scale(min(1.6, 5.8 / _eq_rows.width))\n'
                    '    _eq_rows.scale(min(1.0, 4.2 / _eq_rows.height))\n'
                    '    _eq_rows.move_to([0, 0.5, 0])\n'
                    f'    self.play(FadeIn(_eq_rows), run_time={t_enter})\n'
                    '    self.play(_eq_rows.animate.shift(UP * 0.25).scale('
                    '1.02), '
                    f'run_time={t_build})\n'
                    '    self.play(_eq_rows.animate.shift(DOWN * 0.25).scale('
                    '1 / 1.02), '
                    f'run_time={t_hold})\n')
        full = str(visual.get("full") or title)
        toks = full.split()
        prog = float(visual.get("progress") or 1.0)
        cut = max(1, int(len(toks) * min(1.0, max(0.15, prog))))
        shown = _wrap_lines(" ".join(toks[:cut]))
        return (head +
                f'    eq = Text({_lit(shown)}, font="DejaVu Sans", '
                f'font_size=20, color="#FFFFFF")\n'
                f'    eq.scale_to_fit_width(6.4).move_to([0, 0.5, 0])\n'
                f'    self.play(FadeIn(eq), run_time={t_enter})\n'
                f'    self.play(eq.animate.shift(UP * 0.25).scale(1.02), '
                f'run_time={t_build})\n'
                f'    self.play(eq.animate.shift(DOWN * 0.25).scale(1 / 1.02), '
                f'run_time={t_hold})\n')
    if kind == "diagram":
        which = str(visual.get("diagram") or "groundzero").lower()
        if which not in DIAGRAM_KINDS:
            which = "groundzero"
        prog = float(visual.get("progress") or 1.0)
        # Issue 266: the clip's diagram text (custom override, else the
        # stage's transcript text) is drawn as artifact content at the top
        # of the pane on every diagram stage — never silently omitted.
        dtxt_raw = _wrap_lines(str(stage.get("text") or "").strip(), 44)
        dtxt_code = (f'    _dtxt = Text({_lit(dtxt_raw)}, '
                     f'font="DejaVu Sans", font_size=20, color="#FFFFFF")\n'
                     f'    if _dtxt.width > 6.6:\n'
                     f'        _dtxt.scale_to_fit_width(6.6)\n'
                     f'    if _dtxt.height > 1.2:\n'
                     f'        _dtxt.scale(1.2 / _dtxt.height)\n'
                     f'    _dtxt.move_to([0, 2.95, 0])\n') if dtxt_raw else ""
        dtxt_play = ", FadeIn(_dtxt)" if dtxt_raw else ""
        if which == "tunnel":
            n = max(2, min(4, 1 + int(round(prog * 3))))
            squares = ", ".join(
                f'Square(side_length={1.2 + i * 0.9:.1f}, color="#FFFFFF", '
                f'stroke_width=5)' for i in range(4))
            return (head + dtxt_code +
                    f'    sqs = [{squares}]\n'
                    f'    tunnel = VGroup(*sqs).move_to([0, 0.0, 0])\n'
                    f'    dot = Dot(color="#FFFFFF").move_to([-3, 0.0, 0])\n'
                    f'    self.play(FadeIn(tunnel){dtxt_play}, '
                    f'run_time={t_enter})\n'
                    f'    self.play(*[FadeIn(sqs[i]) for i in range({n})], '
                    f'run_time={t_build})\n'
                    f'    self.play(dot.animate.move_to([3, 0.0, 0]), '
                    f'run_time={t_hold})\n')
        if which == "numberline":
            n = max(2, min(6, 2 + int(round(prog * 4))))
            return (head + dtxt_code +
                    f'    line = Line([-3.2, 0.0, 0], [3.2, 0.0, 0], '
                    f'color="#FFFFFF", stroke_width=5)\n'
                    f'    ticks = VGroup(*[Line([x, -0.25, 0], [x, 0.25, 0], '
                    f'color="#FFFFFF", stroke_width=4) for x in '
                    f'[-2.4, -1.2, 0.0, 1.2, 2.4][: {n}]])\n'
                    f'    dot = Dot(color="#FFFFFF").move_to([-3.2, 0.0, 0])\n'
                    f'    self.play(FadeIn(line){dtxt_play}, '
                    f'run_time={t_enter})\n'
                    f'    self.play(FadeIn(ticks), run_time={t_build})\n'
                    f'    self.play(dot.animate.move_to([3.2, 0.0, 0]), '
                    f'run_time={t_hold})\n')
        if which == "funnel":
            return (head + dtxt_code +
                    f'    funnel = Polygon([-2.8, 1.8, 0], [2.8, 1.8, 0], '
                    f'[0.6, -1.2, 0], [-0.6, -1.2, 0], color="#FFFFFF", '
                    f'stroke_width=5).move_to([0, 0.3, 0])\n'
                    f'    drop = Dot(color="#FFFFFF").move_to([0, 2.1, 0])\n'
                    f'    self.play(FadeIn(funnel){dtxt_play}, '
                    f'run_time={t_enter})\n'
                    f'    self.play(FadeIn(drop), run_time={t_build})\n'
                    f'    self.play(drop.animate.move_to([0, -1.6, 0]), '
                    f'run_time={t_hold})\n')
        if which == "loop":
            return (head + dtxt_code +
                    f'    loop = Circle(radius=1.6, color="#FFFFFF", '
                    f'stroke_width=5).move_to([0, 0.3, 0])\n'
                    f'    bead = Dot(color="#FFFFFF").move_to([0, 1.9, 0])\n'
                    f'    self.play(FadeIn(loop){dtxt_play}, '
                    f'run_time={t_enter})\n'
                    f'    self.play(FadeIn(bead), run_time={t_build})\n'
                    f'    self.play(MoveAlongPath(bead, loop), '
                    f'run_time={t_hold})\n')
        if which == "layers":
            return (head + dtxt_code +
                    f'    lay2 = Rectangle(width=4.6, height=0.7, '
                    f'color="#FFFFFF", stroke_width=5).move_to([0, -0.7, 0])\n'
                    f'    lay1 = Rectangle(width=3.4, height=0.7, '
                    f'color="#FFFFFF", stroke_width=5).move_to([0, 0.15, 0])\n'
                    f'    lay0 = Rectangle(width=2.2, height=0.7, '
                    f'color="#FFFFFF", stroke_width=5).move_to([0, 1.0, 0])\n'
                    f'    self.play(FadeIn(lay2){dtxt_play}, '
                    f'run_time={t_enter})\n'
                    f'    self.play(FadeIn(lay1), run_time={t_build})\n'
                    f'    self.play(FadeIn(lay0), run_time={t_hold})\n')
        if which == "gate":
            return (head + dtxt_code +
                    f'    post_l = Line([-0.5, 1.8, 0], [-0.5, -1.4, 0], '
                    f'color="#FFFFFF", stroke_width=5)\n'
                    f'    post_r = Line([0.5, 1.8, 0], [0.5, -1.4, 0], '
                    f'color="#FFFFFF", stroke_width=5)\n'
                    f'    bar = Line([-0.5, 1.1, 0], [0.5, 1.1, 0], '
                    f'color="#FFFFFF", stroke_width=5)\n'
                    f'    pas = Dot(color="#FFFFFF").move_to([-2.6, -0.6, 0])\n'
                    f'    self.play(FadeIn(VGroup(post_l, post_r, bar))'
                    f'{dtxt_play}, run_time={t_enter})\n'
                    f'    self.play(FadeIn(pas), run_time={t_build})\n'
                    f'    self.play(pas.animate.move_to([2.6, -0.6, 0]), '
                    f'run_time={t_hold})\n')
        n = max(1, min(3, 1 + int(round(prog * 2))))
        rings = ", ".join(
            f'Circle(radius={0.7 + i * 0.8:.1f}, color="#FFFFFF", '
            f'stroke_width=5)' for i in range(3))
        return (head + dtxt_code +
                f'    rings = [{rings}]\n'
                f'    gz = VGroup(*rings).move_to([0, 0.0, 0])\n'
                f'    core = Dot(color="#FFFFFF").scale(1.4).move_to([0, 0.0, 0])\n'
                f'    self.play(FadeIn(gz){dtxt_play}, run_time={t_enter})\n'
                f'    self.play(*[FadeIn(rings[i]) for i in range({n})], '
                f'FadeIn(core), run_time={t_build})\n'
                f'    self.play(core.animate.scale(1.6), run_time={t_hold / 2:.2f})\n'
                f'    self.play(core.animate.scale(1 / 1.6), '
                f'run_time={t_hold / 2:.2f})\n')
    if kind == "anchor":
        label = str(visual.get("label") or title.upper()[:24])
        hook_txt = _wrap_lines(visual.get("hook") or "", 44)
        return (head +
                f'    lab = Text({_lit(label)}, font="DejaVu Sans", '
                f'weight=BOLD, font_size=34, color="#FFFFFF").move_to([0, 0.9, 0])\n'
                f'    arr = Arrow([0, 0.25, 0], [0, -0.55, 0], '
                f'color="#FFFFFF", stroke_width=6)\n'
                f'    hook = Text({_lit(hook_txt)}, font="DejaVu Sans", '
                f'font_size=14, color="#FFFFFF").move_to([0, -1.5, 0])\n'
                f'    hook.scale_to_fit_width(6.2)\n'
                f'    self.play(FadeIn(lab), run_time={t_enter})\n'
                f'    self.play(GrowArrow(arr), FadeIn(hook), '
                f'run_time={t_build})\n'
                f'    self.play(lab.animate.shift(UP * 0.15), '
                f'hook.animate.shift(DOWN * 0.15), run_time={t_hold})\n')
    big = _wrap_lines(title.upper(), 20)
    return (head +
            f'    big = Text({_lit(big)}, font="DejaVu Sans", weight=BOLD, '
            f'font_size=42, color="#FFFFFF").move_to([0, 0.5, 0])\n'
            f'    big.scale_to_fit_width(6.4)\n'
            f'    self.play(FadeIn(big), run_time={t_enter})\n'
            f'    self.play(big.animate.shift(UP * 0.2), run_time={t_build})\n'
            f'    self.play(big.animate.shift(DOWN * 0.2), '
            f'run_time={t_hold})\n')


def render_stage_manim_code(stage, cls_name, duration):
    """Deterministic white-on-black Manim code for one fresh stage.

    Body lines are indented one extra level so they sit inside
    ``def construct`` (the templates are written at class level and get
    shifted here, keeping the template source readable).
    """
    code = _render_stage_body(stage, cls_name, duration)
    lines = code.split("\n")
    fixed = lines[:2] + [("    " + ln) if ln.strip() else ln
                         for ln in lines[2:]]
    return "\n".join(fixed)


# --------------------------------------------------------------------------
# Issue 268: vertical longform Manim pane (1080x912 TOC rows only).
# Same storyboard stages drive both formats; this template draws only the
# TOC rows (no title, no chrome, no footer) in a 1080x912 frame so the
# vertical stack shows rows adding gradually with the active row bright.
# --------------------------------------------------------------------------
VERT_TOC_W = 1080
VERT_TOC_H = 912
# Issue 271 safe zone: the 1080x912 Manim box sits at y=1008..1920 of the
# 1080x1920 stack, but the bottom 27% of the frame (y>=1402) is the platform
# hijack zone (caption/search/handle overlays). All rows must end above it:
# 1402px maps to Manim y ~= +0.46, so 6 rows fit between +2.75 and +0.65
# (step 0.42, ~25px clear). Smaller text (20 vs 26), tighter spacing.
VERT_TOC_TOP_Y = 2.75
VERT_TOC_ROW_STEP = 0.42
VERT_TOC_MAX_ROWS = 6
VERT_TOC_FONT_SIZE = 20


def render_stage_manim_code_vertical_toc(stage, cls_name, duration):
    """Deterministic rows-only TOC Manim code for one stage (Issue 268).

    Rows sit at fixed positions (no jumping as rows add); the clip's
    visible subset (visual toc_visible/toc_bright) decides which rows
    draw and which is bright. No title, chrome, footer, or captions.
    Issue 271: rows are compressed into the safe zone above the bottom-27%
    platform hijack (see VERT_TOC_* constants).
    """
    visual = stage.get("visual") or {}
    items = [str(x) for x in (visual.get("items") or [])][:VERT_TOC_MAX_ROWS]
    try:
        bright = int(visual.get("toc_bright", -1))
    except Exception:
        bright = -1
    try:
        shown = int(visual.get("toc_visible", len(items)))
    except Exception:
        shown = len(items)
    shown = max(0, min(len(items), shown))
    if bright >= shown:
        bright = shown - 1
    t_enter, t_build, t_hold = _timings(duration)
    parts = [f"class {cls_name}(Scene):\n    def construct(self):\n"]
    _vy = VERT_TOC_TOP_Y
    for _i in range(shown):
        _col = "#FFFFFF" if (bright < 0 or _i == bright) else "#888888"
        parts.append(
            f'    _vtoc_{_i} = Text({_lit(items[_i])}, font="DejaVu Sans", font_size={VERT_TOC_FONT_SIZE}, color="{_col}")\n' +
            f'    if _vtoc_{_i}.width > 7.0:\n        _vtoc_{_i}.scale_to_fit_width(7.0)\n    _vtoc_{_i}.move_to([0, {_vy:.2f}, 0])\n')
        _vy -= VERT_TOC_ROW_STEP
    _all_ids = ["_vtoc_%d" % i for i in range(shown)]
    if shown > 0 and bright >= 0:
        _prior_ids = ["_vtoc_%d" % i for i in range(max(0, shown - 1))]
        _new_id = "_vtoc_%d" % (shown - 1)
        if _prior_ids:
            parts.append('    self.add(%s)\n' % ", ".join(_prior_ids))
        parts.append(f'    self.play(FadeIn({_new_id}, shift=RIGHT*0.25), run_time={t_enter})\n')
        if _all_ids:
            parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1.015), run_time={t_build})\n')
            parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1 / 1.015), run_time={t_hold})\n')
    elif shown > 0:
        parts.append('    self.add(%s)\n' % ", ".join(_all_ids))
        parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1.015), run_time={t_enter + t_build})\n')
        parts.append(f'    self.play(VGroup({", ".join(_all_ids)}).animate.scale(1 / 1.015), run_time={t_hold})\n')
    else:
        parts.append(f'    self.wait({max(0.5, round(float(duration), 2))})\n')
    code = "".join(parts)
    lines = code.split("\n")
    fixed = lines[:2] + [("    " + ln) if ln.strip() else ln
                         for ln in lines[2:]]
    return "\n".join(fixed)
