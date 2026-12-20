from .config import MAX_POINTS

KINDS = {"phrasal_verb", "idiom", "slang", "expression"}
POINT_KINDS = {"word", "phrase", "sense"}


def _s(v) -> str:
    return str(v or "").strip()


def validate(prep, selected, n_sentences, dropped=()):
    """dropped: words already taken out of this article; accepted silently."""
    dropped = set(dropped)
    selected = set(selected) | dropped
    if not isinstance(prep, dict):
        raise ValueError("prep.json must be a JSON object")
    words = prep.get("words")
    if words is None:
        words = {}
    if not isinstance(words, dict):
        raise ValueError("'words' must be an object keyed by lemma")

    def sent(v):
        return v if isinstance(v, int) and 0 <= v < n_sentences else None

    warnings = []
    out = {"words": {}, "phrases": [], "senses": [], "drop": []}
    for lemma in prep.get("drop") or []:
        key = _s(lemma).lower()
        if key in selected:
            out["drop"].append(key)
        else:
            warnings.append(f"drop: word not selected, skipped: {lemma}")
    for lemma, w in words.items():
        key = _s(lemma).lower()
        if key in out["drop"]:
            continue
        if key not in selected:
            warnings.append(f"word not selected, skipped: {lemma}")
            continue
        if not isinstance(w, dict) or not _s(w.get("meaning")):
            warnings.append(f"word missing meaning: {lemma}")
            continue
        out["words"][key] = {"meaning": _s(w["meaning"]), "note": _s(w.get("note")),
                             "sentence": sent(w.get("sentence")),
                             "sentence_zh": _s(w.get("sentence_zh"))}
    for lemma in sorted(selected - dropped - out["words"].keys() - set(out["drop"])):
        warnings.append(f"selected word has no explanation: {lemma}")

    for i, ph in enumerate(prep.get("phrases") or []):
        if not isinstance(ph, dict):
            warnings.append(f"phrases[{i}] is not an object")
            continue
        raw = ph.get("words") or _s(ph.get("text")).split()
        lemmas = [_s(x).lower() for x in raw if _s(x)]
        meaning = _s(ph.get("meaning"))
        if len(lemmas) < 2 or not meaning:
            warnings.append(f"phrases[{i}] needs >=2 words and a meaning: {ph.get('text')}")
            continue
        kind = ph.get("kind") if ph.get("kind") in KINDS else "expression"
        out["phrases"].append({"text": " ".join(_s(ph.get("text")).split()) or " ".join(lemmas), "words": lemmas, "kind": kind,
                               "meaning": meaning, "note": _s(ph.get("note")),
                               "sentence": sent(ph.get("sentence")),
                               "sentence_zh": _s(ph.get("sentence_zh"))})

    for i, se in enumerate(prep.get("senses") or []):
        if not isinstance(se, dict) or not _s(se.get("word")) or not _s(se.get("meaning")):
            warnings.append(f"senses[{i}] needs word and meaning")
            continue
        out["senses"].append({"word": _s(se["word"]).lower(), "meaning": _s(se["meaning"]),
                              "note": _s(se.get("note")), "sentence": sent(se.get("sentence")),
                              "sentence_zh": _s(se.get("sentence_zh"))})
    return out, warnings


def validate_translation(raw) -> dict:
    """One translated sentence: {zh, structure, points}. Points without a meaning or of the wrong shape are left out."""
    if not isinstance(raw, dict) or not _s(raw.get("zh")):
        raise ValueError("没有译文")
    points = []
    for p in raw.get("points") or []:
        if not isinstance(p, dict) or p.get("kind") not in POINT_KINDS:
            continue
        text = " ".join(_s(p.get("text")).split())
        words = [_s(w).lower() for w in p.get("words") or [] if _s(w)] or text.lower().split()
        if not _s(p.get("meaning")) or not words or (p["kind"] == "phrase") != (len(words) > 1):
            continue
        points.append({"kind": p["kind"], "text": text or " ".join(words), "words": words, "meaning": _s(p["meaning"]),
                       "note": _s(p.get("note")), "saved": p["saved"] if isinstance(p.get("saved"), int) else 0})
    return {"zh": _s(raw["zh"]), "structure": _s(raw.get("structure")), "points": points[:MAX_POINTS]}
