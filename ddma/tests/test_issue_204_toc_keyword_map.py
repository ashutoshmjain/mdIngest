"""Issue 204 — TOC keyword map; Mosaic OCR dropped from the TOC flow."""
import sys
import os

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import toc_keywords as K
import manim_fresh_design as F


def _words(text, start=0.0, step=1.0):
    out, t = [], start
    for w in str(text).split():
        out.append((w, round(t, 2)))
        t += step
    return out


def test_keyword_items_chronological_spaced():
    tw = (_words("today we explore mind bending dimensional filter ideas", 0.0)
          + _words("aristotle syllogisms truth tables shape binary decisions", 30.0)
          + _words("algebraic constraints carving raw unbridled potential", 60.0)
          + _words("precondition existence invisible eight dimensional ocean", 100.0))
    r = K.extract_keyword_toc(tw, 132.4)
    assert r["source"] == "transcript_keywords"
    assert 2 <= len(r["items"]) <= 6
    assert r["times"] == sorted(r["times"])
    assert len(r["items"]) == len(r["times"])
    gaps = [b - a for a, b in zip(r["times"], r["times"][1:])]
    assert all(g >= 6.0 - 1e-9 for g in gaps)
    assert max(r["times"]) <= 132.4 - 2.0 + 1e-9
    assert any("toc-keywords: selected" in x for x in r["reports"])


def test_keyword_stopword_edges_trimmed():
    base = _words("the truth tables are central to binary decisions here", 5.0, 1.2)
    tw = [(w, t + 40.0 * k) for k in range(4) for w, t in base]
    r = K.extract_keyword_toc(tw, 200.0)
    for it in r["items"]:
        first, last = it.split()[0].lower(), it.split()[-1].lower()
        assert first not in K.STOPWORDS and last not in K.STOPWORDS


def test_keyword_late_occurrence_dropped_or_earlier():
    # phrase only mentioned in the final 2s cannot be revealed in time
    tw = _words("alpha beta gamma delta epsilon zeta eta theta", 0.0, 3.0)
    tw += [("lategem", 118.5), ("lategem", 119.0), ("lategem", 119.5)]
    tw += _words("morning light Fakery river stone honest signal beacon extra words", 60.0, 2.0)
    r = K.extract_keyword_toc(tw, 120.0)
    assert all(t <= 118.0 + 1e-9 for t in r["times"])


def test_keyword_poor_transcript_fails_visibly():
    with pytest.raises(Exception) as e:
        K.extract_keyword_toc([("hello", 1.0), ("world", 2.0)], 120.0)
    assert "TOC keyword map" in str(e.value)
    assert "type short outline titles" in str(e.value)


def test_keyword_too_few_credible_fails_visibly():
    tw = _words("yeah so like you know stuff things really very", 0.0, 2.0) * 6
    flat = [w for grp in [tw] for w in grp]
    with pytest.raises(Exception) as e:
        K.extract_keyword_toc(flat, 120.0)
    assert "TOC keyword map" in str(e.value)


def test_even_times_hold_final():
    times = K.even_times_for_typed(6, 132.4)
    assert times[0] == 0.0 and len(times) == 6
    assert times == sorted(times)
    assert 132.4 - times[-1] >= 3.0 - 1e-9
    assert K.even_times_for_typed(0, 132.4) == []


def test_design_toc_from_keywords_stages_hold():
    tw = (_words("today we explore mind bending dimensional filter ideas", 0.0)
          + _words("aristotle syllogisms truth tables shape binary decisions", 30.0)
          + _words("algebraic constraints carving raw unbridled potential", 60.0)
          + _words("precondition existence invisible eight dimensional ocean", 100.0))
    art, reports = F.design_clip_artifact(
        " ".join(w for w, _ in tw), "Clip Title", 132.4, [],
        kind="toc", timed_words=tw)
    d = art["design"]
    assert d["kind"] == "toc"
    items, times = d["toc_items"], d["toc_reveal_times"]
    assert 2 <= len(items) <= 6 and len(items) == len(times)
    assert any("transcript_keywords" in r for r in reports)
    stages = art["stages"]
    assert stages[0]["start"] == 0.0
    assert stages[-1]["end"] == round(132.4, 2)
    assert 132.4 - stages[-1]["start"] >= 3.0 - 1e-9
    vis = [s["visual"]["toc_visible"] for s in stages]
    assert vis == sorted(vis) and vis[0] == 0 and vis[-1] == len(items)
    assert stages[-1]["visual"]["toc_bright"] == -1
    assert all(s["kind"] == "toc" or s == stages[0] for s in stages)


def test_design_toc_typed_override_even_times():
    tw = _words("filler words here " * 30, 0.0, 1.0)
    typed = ["Alpha", "Beta Gamma", "Delta Epsilon Zeta"]
    art, reports = F.design_clip_artifact(
        " ".join(w for w, _ in tw), "Clip Title", 132.4, [],
        kind="toc", toc_items=typed, timed_words=tw)
    d = art["design"]
    assert d["toc_items"] == typed
    assert any("typed (3 items)" in r for r in reports)
    assert 132.4 - d["toc_reveal_times"][-1] >= 3.0 - 1e-9


def test_design_toc_no_words_fails_visibly():
    with pytest.raises(Exception) as e:
        F.design_clip_artifact("some transcript text", "Clip Title",
                               132.4, [], kind="toc", timed_words=[])
    assert "TOC keyword map" in str(e.value)
    assert "type short outline titles" in str(e.value)
