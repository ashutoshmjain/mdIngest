"""TOC keyword map (Issue 204): derive outline items from the clip transcript's
word timestamps. No Mosaic run, no OCR, no Tesseract, no Gemini, no local LLM.

Input: ordered (word, start_sec) pairs, e.g. from plan caption_chunks words.
Output: up to 6 chronological {item, at} pairs plus human-readable reports,
or a visible Exception naming the reason (never a silent fallback).
"""

import math

SOURCE = "transcript_keywords"

CONTRACTIONS = frozenset(
    "you're we're it's don't can't won't isn't aren't wasn't that's there's "
    "what's i'm i've i'll you've you'll we've they're he's she's doesn't didn't "
    "hasn't haven't couldn't wouldn't shouldn't".split())

STOPWORDS = frozenset((
    "so and but well actually basically yeah okay ok now then just really very quite "
    "still also even not no do does did have has had will would can could should may "
    "might must shall it this that these those there here what when where which who "
    "how why your my our their his her its a an the of to in on for with as at by from never ever is are was were be been "
    "hmm um uh erm like kinda sorta gonna wanna stuff thing things something anything "
    "everything nothing little bit lot lots much many more most some such only even ever "
    "back into out up down over under again once twice really truly almost quite rather "
    "mean means meant say says said says tell tells told talk talks talked going come comes "
    "came get gets got know knows knew think thinks thought see sees saw look looks looked "
    "want wants wanted need needs needed take takes took make makes made use uses used put puts "
    "today yesterday tomorrow now here there then than too either neither whether while during "
    "between through per via without within along across behind beyond plus except "
    "i you he she it we they me him her us them my mine your yours his hers ours theirs "
    "myself yourself himself herself itself ourselves themselves what whatever which whichever "
    "who whoever whom whose that those these this those am lets let s t d m re ve ll don "
    "can t won t isn t aren t wasn t weren t doesn t didn t hasn t haven t hasn t had hadn "
    "would wouldn couldn should shan willn mustn needn ought shan you re we re it s don t can t won t isn t aren t wasn t that s there s what s i m i ve i ll you ve you ll we ve they re he s she s wow hey oh ah ooh huh".split()
))

STOPWORDS = STOPWORDS | CONTRACTIONS

COMMON_TOP = frozenset((
    "the of and to in is you that it he was for on are as with his they i at be "
    "this have from or one had by word but not what all were we when your can said "
    "there use an each which she do how their if will up other about out many then "
    "them these so some her would make like him into time has look two more write go "
    "see number no way could people my than first water been call who oil its now "
    "find long down day did get come made may part over new sound take only little "
    "work know place year live me back give most very after thing our just name good "
    "sentence man think say great where help through much before line right too mean "
    "old any same tell boy follow came want show also around form three small set put "
    "end does another well large must big even such because turn here why ask went men "
    "read need land different home us move try kind hand picture again change off play "
    "spell air away animal house point page letter mother answer found study still "
    "learn should plant cover food sun four between state keep eye never last let "
    "thought city tree cross farm hard start might story saw left late run don while "
    "press close night real life few north open seem together next white children "
    "begin got walk example ease paper group always music those both mark often letter "
    "until mile river car feet care second book carry took science eat room friend "
    "began idea fish mountain stop once base hear horse cut sure watch color face "
    "wood main enough plain girl usual young ready above ever red list though feel "
    "talk bird soon body dog family direct pose leave song measure door product "
    "black short numeral class wind question happen complete ship area half rock "
    "order fire south problem piece told knew pass since top whole king space heard "
    "best hour better during hundred five remember step early hold west ground "
    "interest reach fast verb sing listen six table travel less morning ten simple "
    "several vowel toward war lay against pattern slow center love person money "
    "serve appear road map rain rule govern pull cold notice voice unit power town "
    "fine certain fly fall lead cry dark machine note wait plan figure star box noun "
    "field rest correct able pound done beauty drive stood contain front teach week "
    "final gave green oh quick develop ocean warm free minute strong special mind "
    "behind clear tail produce fact street inch lot nothing course stay wheel full "
    "force blue object decide surface deep moon island foot system busy test record "
    "boat common gold possible plane stead dry wonder laugh thousand ago ran check "
    "game shape equate hot miss brought heat snow tide little sit basic south glass "
    "human".split()
))

MIN_TIMED_WORDS = 20
WEAK_WORDS = frozenset("introduce introduces introduced example kinds sorts lots kind sort lot".split())
WEAK_WORDS = frozenset("introduce introduces introduced example kinds sorts lots kind sort lot".split())
MIN_ITEMS = 2


def _clean_word(w):
    w = str(w or "").strip().strip(",.?!:;\"'()[]{}").strip()
    w = w.strip("-" + chr(8211) + chr(8212)).strip()
    return w


def timed_words_from_chunks(chunks):
    """Flatten caption_chunks into [(word, start)] keeping author word order."""
    out = []
    for ch in (chunks or []):
        for w in (ch.get("words") or []):
            word = _clean_word((w or {}).get("word"))
            try:
                start = float((w or {}).get("start"))
            except (TypeError, ValueError):
                continue
            if word:
                out.append((word, start))
    out.sort(key=lambda p: p[1])
    return out


def timed_words_from_caption_words(words):
    """Convert body-relative caption word dicts/tuples into [(word, start)] (Issue 242)."""
    out = []
    for w in (words or []):
        if isinstance(w, dict):
            word = _clean_word(w.get("word"))
            raw_start = w.get("start")
        elif isinstance(w, (list, tuple)) and len(w) >= 3:
            raw_start = w[0]
            word = _clean_word(w[2])
        else:
            continue
        try:
            start = float(raw_start)
        except (TypeError, ValueError):
            continue
        if word:
            out.append((word, start))
    out.sort(key=lambda p: p[1])
    return out


def _is_function_edge(word_lc):
    return (not word_lc) or (word_lc in STOPWORDS) or (len(word_lc) == 1 and not word_lc.isdigit())


def _candidates(timed):
    """Build 1-3 gram candidates: {key, words, occs:[starts], caps:bool, tech:float}."""
    n = len(timed)
    lowers = [_clean_word(w).lower() for w, _ in timed]
    cands = {}
    for i in range(n):
        for size in (1, 2, 3):
            j = i + size
            if j > n:
                break
            words = lowers[i:j]
            if any(not w for w in words):
                continue
            if _is_function_edge(words[0]) or _is_function_edge(words[-1]):
                continue
            if all(w in STOPWORDS for w in words):
                continue
            if all(len(w) == 1 for w in words):
                continue
            key = " ".join(words)
            if len(key) > 48:
                continue
            entry = cands.get(key)
            if entry is None:
                entry = {"words": words, "occs": [], "caps": False,
                         "digit": False, "hyphen": False, "long": 0}
                cands[key] = entry
            entry["occs"].append(timed[i][1])
            surf = [_clean_word(w) for w, _ in timed[i:j]]
            if any((len(s) > 1 and any(c.isupper() for c in s[1:])) or s.isupper()
                   for s in surf if s):
                entry["caps"] = True
            if any(any(c.isdigit() for c in s) for s in surf):
                entry["digit"] = True
            if any("-" in s for s in surf):
                entry["hyphen"] = True
            entry["long"] = max(entry["long"], sum(1 for s in surf if len(s) >= 8))
    return cands


def _score(entry, words, sibling_texts, directive_toks):
    n = len(words)
    score = 2.0 * (n - 1)
    if entry["caps"]:
        score += 1.5
    if entry["digit"]:
        score += 2.0
    if entry["hyphen"]:
        score += 1.5
    score += min(1.5, 0.75 * entry["long"])
    score += min(2.0, math.log2(len(entry["occs"]) + 1))
    if all(w in COMMON_TOP for w in words):
        score -= 4.0
    score -= 0.75 * sum(1 for w in words[1:-1] if w in STOPWORDS)
    if sibling_texts:
        hits = sum(1 for t in sibling_texts if " ".join(words) in t)
        ratio = hits / max(1, len(sibling_texts))
        if ratio > 0.5:
            score -= 2.0
        elif ratio > 0.25:
            score -= 1.0
    if directive_toks:
        overlap = directive_toks & set(words)
        score += min(4.5, 1.5 * len(overlap))
    if len(" ".join(words)) > 34:
        score -= 3.0
    if any(w in WEAK_WORDS for w in words):
        score -= 2.0
    return round(score, 2)


def _jaccard(a, b):
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def extract_keyword_toc(timed_words, body_duration, title=None,
                        other_texts=None, directive=None, max_items=6):
    """Select up to max_items chronological keyword items.

    Returns {"items", "times", "reports", "source"}. Raises Exception with a
    user-actionable reason when the transcript cannot yield a credible
    outline (too few timed words, no credible keywords, all occurrences too
    late). Deterministic: no randomness, no network, no models.
    """
    try:
        body = float(body_duration or 0.0)
    except (TypeError, ValueError):
        body = 0.0
    if body < 8.0:
        raise Exception(
            "TOC keyword map: clip body is %.1fs - too short for a progressive "
            "outline; type short outline titles (one per line) in the TOC box "
            "and press Design this clip." % body)
    words = [(w, float(s)) for w, s in (timed_words or []) if str(w or "").strip()]
    if len(words) < MIN_TIMED_WORDS:
        raise Exception(
            "TOC keyword map: only %d timestamped transcript words (need %d) - "
            "transcribe/caption this clip first, or type short outline titles "
            "(one per line) in the TOC box and press Design this clip."
            % (len(words), MIN_TIMED_WORDS))
    hard_latest = body - 2.0
    min_gap = max(6.0, body / 15.0)
    cands = _candidates(words)
    sib = [str(t or "").lower() for t in (other_texts or []) if str(t or "").strip()]
    dir_toks = set(str(directive or "").lower().replace(",", " ").replace(".", " ").split()) - STOPWORDS
    scored = []
    for key, entry in cands.items():
        entry["occs"] = sorted(set(entry["occs"]))
        scored.append((_score(entry, entry["words"], sib, dir_toks), key, entry))
    scored.sort(key=lambda p: (-p[0], p[2]["occs"][0] if p[2]["occs"] else 0.0))
    reports = ["toc-keywords: %d candidates from %d timed words (source=%s)"
               % (len(scored), len(words), SOURCE)]
    selected, dropped_late = [], []
    ranked = []
    for score, key, entry in scored:
        if score < 1.0:
            continue
        weak_hits = sum(1 for w in entry["words"] if w in WEAK_WORDS)
        inner_stop = sum(1 for w in entry["words"][1:-1] if w in STOPWORDS)
        first_occ = entry["occs"][0] if entry["occs"] else 0.0
        ranked.append((score, weak_hits, inner_stop, first_occ, key, entry))
    ranked.sort(key=lambda p: (-p[0], p[1], p[2], p[3]))
    n_win = min(max_items, 6)
    for w in range(n_win):
        w0, w1 = body * w / n_win, body * (w + 1) / n_win
        best = None
        for score, _weak_hits, _inner_stop, _first_occ, key, entry in ranked:
            if any(key == s["key"] for s in selected):
                continue
            if any(_jaccard(entry["words"], s["words"]) >= 0.6 for s in selected):
                continue
            pick = None
            for occ in entry["occs"]:
                if occ < w0 - 1e-9 or occ >= w1 - 1e-9:
                    continue
                if occ > hard_latest + 1e-9:
                    continue
                if all(abs(occ - s["at"]) >= min_gap - 1e-9 for s in selected):
                    pick = occ
                    break
            if pick is None:
                continue
            if best is None or score > best[0]:
                best = (score, key, entry, pick)
        if best is None:
            reports.append("toc-keywords: window %d (%.0f-%.0fs): no credible candidate"
                           % (w + 1, w0, w1))
            continue
        score, key, entry, pick = best
        selected.append({"key": key, "words": entry["words"],
                         "at": round(pick, 2), "score": score})
    for _s, _w, _i, _f, key, entry in ranked:
        if all(occ > hard_latest + 1e-9 for occ in entry["occs"]):
            dropped_late.append(key)
    selected.sort(key=lambda s: s["at"])
    if dropped_late:
        reports.append("toc-keywords: dropped %d late-occurring candidate(s) (all mentions in final 2s): %s"
                       % (len(dropped_late), "; ".join(dropped_late[:6])))
    if len(selected) < MIN_ITEMS:
        raise Exception(
            "TOC keyword map: only %d credible keyword(s) in this transcript "
            "(need %d) - the clip may be music/ambience or uncaptained speech; "
            "type short outline titles (one per line) in the TOC box and press "
            "Design this clip." % (len(selected), MIN_ITEMS))
    items = [" ".join(w.capitalize() for w in s["words"]) for s in selected]
    times = [float(s["at"]) for s in selected]
    reports.append("toc-keywords: selected %d item(s): %s"
                   % (len(items), " | ".join(
                       "%s @%.1fs (%.1f)" % (it, t, s["score"])
                       for it, t, s in zip(items, times, selected))))
    reports.append("toc-source: %s" % SOURCE)
    return {"items": items, "times": times, "reports": reports, "source": SOURCE}


def even_times_for_typed(n, body_duration):
    """Evenly spread reveal times for manually typed items with a final hold.

    First item at 0, last reveal leaves HOLD seconds of completed outline.
    """
    body = max(1.0, float(body_duration or 0.0))
    if n <= 0:
        return []
    hold = 3.0 if body >= 20.0 else max(1.0, body * 0.15)
    span = max(0.0, body - hold)
    if n == 1:
        return [0.0]
    return [round(span * i / n, 2) for i in range(n)]
