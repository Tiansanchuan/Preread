import json
import re
from pathlib import Path

from . import extract as ex
from . import prep_import, review, textproc, vocab
from .config import PAPER_IGNORE


# ---------- ingest ----------

def ingest(store, conn, slug, dictionary=None) -> str:
    meta = store.meta(slug)
    d = store.path(slug)
    paragraphs, needs_ocr = ex.extract(d / meta["source_file"], d)
    if needs_ocr:
        store.set_stage(slug, "needs_ocr")
        return "needs_ocr"
    process_paragraphs(store, conn, slug, paragraphs, dictionary)
    return "select"


def process_paragraphs(store, conn, slug, paragraphs, dictionary=None) -> None:
    refs = ex.find_references_start(paragraphs)
    sentences, tokens = textproc.analyze(paragraphs, dictionary)
    store.write_json(slug, "doc.json", {"paragraphs": paragraphs, "refs_start": refs})
    store.write_json(slug, "sentences.json", sentences)
    store.write_json(slug, "tokens.json", tokens)
    cands = textproc.build_candidates(paragraphs, tokens, sentences,
                                      vocab.known_lemmas(conn), PAPER_IGNORE, refs)
    store.write_json(slug, "candidates.json", cands)
    store.set_stage(slug, "select")


def finish_ocr(store, conn, slug, dictionary=None) -> None:
    md = (store.path(slug) / "ocr.md").read_text(encoding="utf-8")
    process_paragraphs(store, conn, slug, ex.paragraphs_from_markdown(md), dictionary)


# ---------- selection ----------

def _short(translation: str) -> str:
    return "；".join(l.strip() for l in translation.split("\n")[:2] if l.strip())


def candidates_view(store, conn, slug, dictionary) -> dict:
    cands = store.read_json(slug, "candidates.json")
    sentences = store.read_json(slug, "sentences.json")
    known = vocab.known_lemmas(conn)
    info = dictionary.lookup_many([c["lemma"] for g in cands.values() for c in g])

    def enrich(c):
        d = info.get(c["lemma"]) or {}
        return {**c, "translation": _short(d.get("translation", "")), "tags": d.get("tags", []),
                "rank": d.get("rank", 0), "example": sentences[c["sentence"]]["text"]}

    def group(name):
        items = [enrich(c) for c in cands[name] if c["lemma"] not in known]
        return sorted(items, key=lambda c: -(c["rank"] or 10 ** 6))

    return {"words": group("words"), "proper": group("proper")}


def submit_selection(store, conn, slug, selected, proper_selected, rest_known=True) -> None:
    """rest_known=False records only the picked words; unpicked candidates stay unrecorded."""
    if store.meta(slug).get("stage") != "select":
        raise ValueError("article is not in the selection stage")
    cands = store.read_json(slug, "candidates.json")
    sentences = store.read_json(slug, "sentences.json")
    source = store.meta(slug)["title"]
    sel = {s.lower() for s in selected}
    psel = {s.lower() for s in proper_selected}
    items, chosen = [], []
    for group, picked, default in (("words", sel, "known"), ("proper", psel, "ignored")):
        for c in cands[group]:
            state = "new" if c["lemma"] in picked else default
            if state == "new":
                chosen.append(c["lemma"])
            elif not rest_known:
                continue
            items.append({"lemma": c["lemma"], "forms": c["forms"], "state": state,
                          "sentence": sentences[c["sentence"]]["text"]})
    vocab.insert_words(conn, items, source)
    for lemma, row in vocab.word_rows(conn, chosen).items():
        if row["state"] in ("known", "ignored"):
            vocab.set_state(conn, row["id"], "new")
    store.write_json(slug, "selection.json", {"words": sorted(chosen)})
    store.set_stage(slug, "needs_prep")


def skip_selection(store, conn, slug) -> None:
    """Let the AI pick likely-unknown words: nothing is recorded now; the pool goes to /prep."""
    if store.meta(slug).get("stage") != "select":
        raise ValueError("article is not in the selection stage")
    known = vocab.known_lemmas(conn)
    pool = sorted(c["lemma"] for c in store.read_json(slug, "candidates.json")["words"]
                  if c["lemma"] not in known)
    store.write_json(slug, "selection.json", {"words": [], "auto": True, "pool": pool})
    store.set_stage(slug, "needs_prep")


# ---------- prep ----------

def _body_sentences(store, slug):
    doc = store.read_json(slug, "doc.json")
    refs = doc["refs_start"]
    sentences = store.read_json(slug, "sentences.json")
    return [s for s in sentences if refs is None or s["para"] < refs]


def write_prep_input(store, slug) -> Path:
    meta = store.meta(slug)
    sel = store.read_json(slug, "selection.json")
    auto = sel.get("auto", False)
    selection = sel["pool"] if auto else sel["words"]
    wanted = set(selection)
    tokens = store.read_json(slug, "tokens.json")
    where = {}
    for toks in tokens.values():
        for t in toks:
            if t["l"] in wanted:
                where.setdefault(t["l"], set()).add(t["n"])
    head = ("## Candidate words - AUTO mode: choose the ones the learner likely does not know (lemma: sentence ids)"
            if auto else "## Selected words (lemma: sentence ids)")
    lines = [f"# {meta['title']}", "", head]
    lines += [f"- {l}: {', '.join(map(str, sorted(where.get(l, set()))[:3]))}" for l in selection]
    lines += ["", "## Sentences"]
    lines += [f"[{s['id']}] {s['text']}" for s in _body_sentences(store, slug)]
    path = store.path(slug) / "prep_input.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _candidate_keys(clean):
    return ([p["text"] for p in clean.get("phrases", [])], [s["word"] for s in clean.get("senses", [])])


def import_prep(store, conn, slug) -> list[str]:
    stage = store.meta(slug).get("stage")
    if stage not in ("needs_prep", "study"):
        raise ValueError(f"article is in stage {stage!r}; prep can only be imported after selection")
    raw = json.loads((store.path(slug) / "prep.json").read_text(encoding="utf-8"))
    sel = store.read_json(slug, "selection.json")
    auto = sel.get("auto", False)
    selected = set(sel["pool"] if auto else sel["words"])
    sentences = store.read_json(slug, "sentences.json")
    source = store.meta(slug)["title"]
    clean, warnings = prep_import.validate(raw, selected, len(sentences), require_all=not auto)
    rows = vocab.word_rows(conn, clean["words"].keys())
    for lemma, w in clean["words"].items():
        row = rows.get(lemma)
        if row and (row["state"] == "new" or not row["meaning"]):
            vocab.update_meaning(conn, row["id"], w["meaning"], w["note"])
        sentence = _sentence_text(sentences, w["sentence"])
        if row and sentence and w["sentence_zh"]:
            vocab.set_sentence_translation(conn, row["id"], source, sentence, w["sentence_zh"])
    old = store.read_json(slug, "prep_clean.json")
    same_candidates = old is not None and _candidate_keys(old) == _candidate_keys(clean)
    store.write_json(slug, "prep_clean.json", clean)
    if (stage == "study" and not same_candidates) or store.read_json(slug, "study_state.json") is None:
        store.write_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
    store.set_stage(slug, "study")
    return warnings


# ---------- study ----------

def _sentence_text(sentences, sid):
    return sentences[sid]["text"] if sid is not None and 0 <= sid < len(sentences) else ""


def _marks(paras, tokens, sentences, sid, lemmas):
    """[[s, e], ...] UTF-16 offsets inside sentence `sid` of the tokens whose lemma is in `lemmas`."""
    if sid is None or not 0 <= sid < len(sentences):
        return []
    sent = sentences[sid]
    start = paras[sent["para"]]["text"].find(sent["text"])
    if start < 0:
        return []
    m = _utf16_map(sent["text"])
    out = []
    for t in tokens.get(str(sent["para"]), []):
        if t["n"] == sid and t["l"] in lemmas:
            s, e = t["s"] - start, t["e"] - start
            out.append([m[s], m[e]] if m else [s, e])
    return out


def study_view(store, conn, slug, dictionary) -> dict:
    clean = store.read_json(slug, "prep_clean.json")
    sentences = store.read_json(slug, "sentences.json")
    paras = {p["id"]: p for p in store.read_json(slug, "doc.json")["paragraphs"]}
    tokens = store.read_json(slug, "tokens.json")
    state = store.read_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
    sel = store.read_json(slug, "selection.json")
    auto = sel.get("auto", False)
    selection = list(clean["words"]) if auto else sel["words"]
    counts = {c["lemma"]: c["count"] for g in store.read_json(slug, "candidates.json").values() for c in g}
    rows = vocab.word_rows(conn, selection)
    info = dictionary.lookup_many(selection)
    words = []
    for lemma in sorted(selection, key=lambda l: -counts.get(l, 0)):
        e = rows.get(lemma)
        if not e and not auto:
            continue
        if not e:
            e = {"id": None, "state": "suggested", "meaning": "", "note": ""}
        w = clean["words"].get(lemma, {})
        example = _sentence_text(sentences, w.get("sentence"))
        marks = _marks(paras, tokens, sentences, w.get("sentence"), {lemma})
        if not example and e["id"]:
            occ = vocab.latest_sentence(conn, e["id"])
            example = occ["sentence"] if occ else ""
        example_zh = w.get("sentence_zh", "")
        if not example_zh and e["id"]:
            occ = vocab.latest_sentence(conn, e["id"])
            example_zh = occ["translation"] if occ and occ["sentence"] == example else ""
        d = info.get(lemma) or {}
        words.append({"example_zh": example_zh, "id": e["id"], "text": lemma, "state": e["state"],
                      "meaning": e["meaning"] or w.get("meaning", ""),
                      "note": e["note"] or w.get("note", ""), "example": example, "marks": marks,
                      "phonetic": d.get("phonetic", ""), "dict": _short(d.get("translation", ""))})

    def items(kind):
        out = []
        for i, c in enumerate(clean[kind + "s"]):
            st = state[kind].get(str(i))
            lemmas = set(c["words"]) if kind == "phrase" else {c["word"]}
            out.append({**c, "index": i, "example": _sentence_text(sentences, c["sentence"]),
                        "marks": _marks(paras, tokens, sentences, c["sentence"], lemmas),
                        "status": st["status"] if st else None})
        return out

    decided = state.get("word", {})
    for w in words:
        if w["text"] in decided:
            w["decision"] = decided[w["text"]]["status"]
    return {"auto": auto, "words": words, "phrases": items("phrase"), "senses": items("sense")}


def decide_suggested(store, conn, slug, lemma, know) -> int:
    """AUTO mode: the learner answers an AI-suggested word with know=True or False."""
    clean = store.read_json(slug, "prep_clean.json")
    if lemma not in clean["words"]:
        raise ValueError(f"not a suggested word: {lemma}")
    w = clean["words"][lemma]
    sentences = store.read_json(slug, "sentences.json")
    source = store.meta(slug)["title"]
    forms = next((c["forms"] for c in store.read_json(slug, "candidates.json")["words"]
                  if c["lemma"] == lemma), [])
    with store.lock:
        state = store.read_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
        decided = state.setdefault("word", {})
        if lemma in decided:
            return decided[lemma]["id"]
        created = vocab.find(conn, "word", lemma) is None
        sentence = _sentence_text(sentences, w["sentence"])
        vocab.insert_words(conn, [{"lemma": lemma, "forms": forms, "state": "known" if know else "new",
                                   "sentence": ""}], source)
        eid = vocab.find(conn, "word", lemma)["id"]
        if not know:
            vocab.update_meaning(conn, eid, w["meaning"], w["note"])
            if sentence:
                vocab.set_sentence_translation(conn, eid, source, sentence, w.get("sentence_zh", ""))
            if vocab.get_entry(conn, eid)["state"] in ("known", "ignored"):
                vocab.set_state(conn, eid, "new")
            review.start_learning(conn, eid)
        decided[lemma] = {"status": "known" if know else "unknown", "id": eid, "created": created}
        store.write_json(slug, "study_state.json", state)
        return eid


def undo_suggested(store, conn, slug, lemma) -> None:
    with store.lock:
        state = store.read_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
        st = state.get("word", {}).pop(lemma, None)
        if st and st.get("id"):
            if st.get("created", True):
                vocab.delete_entry(conn, st["id"])
            elif st["status"] == "unknown":
                try:
                    review.undo_study(conn, st["id"])
                except ValueError:
                    pass
        store.write_json(slug, "study_state.json", state)


def _remember_local_sense(store, slug, entry_id, lemma, sentence):
    with store.lock:
        local = store.read_json(slug, "local_senses.json", [])
        local.append({"id": entry_id, "lemma": lemma, "sentence": sentence})
        store.write_json(slug, "local_senses.json", local)


def decide_candidate(store, conn, slug, kind, index, add):
    if kind not in ("phrase", "sense"):
        raise ValueError(kind)
    clean = store.read_json(slug, "prep_clean.json")
    item = clean[kind + "s"][index]
    with store.lock:
        return _decide_locked(store, conn, slug, kind, index, add, item)


def _decide_locked(store, conn, slug, kind, index, add, item):
    state = store.read_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
    if str(index) in state[kind]:
        return state[kind][str(index)].get("id")
    eid = None
    if add:
        if kind == "phrase":
            created = vocab.find(conn, "phrase", " ".join(item["words"])) is None
            eid = vocab.add_phrase(conn, item["words"], "new", item["meaning"], item["note"])
        else:
            created = True
            eid = vocab.add_sense(conn, item["word"], "new", item["meaning"], item["note"])
            _remember_local_sense(store, slug, eid, item["word"], item["sentence"])
        sentence = _sentence_text(store.read_json(slug, "sentences.json"), item["sentence"])
        if sentence:
            vocab.add_occurrence(conn, eid, store.meta(slug)["title"], sentence, item.get("sentence_zh", ""))
        review.start_learning(conn, eid)
        state[kind][str(index)] = {"status": "added", "id": eid, "created": created}
    else:
        state[kind][str(index)] = {"status": "skipped"}
    store.write_json(slug, "study_state.json", state)
    return eid


def undo_candidate(store, conn, slug, kind, index) -> None:
    """Revert an 加入/跳过 decision on a study-page candidate."""
    if kind not in ("phrase", "sense"):
        raise ValueError(kind)
    with store.lock:
        state = store.read_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
        st = state[kind].pop(str(index), None)
        if st and st.get("status") == "added" and st.get("id"):
            eid = st["id"]
            if st.get("created", True):
                vocab.delete_entry(conn, eid)
            else:
                try:
                    review.undo_study(conn, eid)
                except ValueError:
                    pass
            if kind == "sense":
                local = [x for x in store.read_json(slug, "local_senses.json", []) if x["id"] != eid]
                store.write_json(slug, "local_senses.json", local)
        store.write_json(slug, "study_state.json", state)


# ---------- meanings / status ----------

def apply_meanings(conn, items):
    n, warnings = 0, []
    for it in items:
        e = vocab.get_entry(conn, it.get("id")) if isinstance(it, dict) else None
        meaning = str(it.get("meaning") or "").strip() if isinstance(it, dict) else ""
        if not e or not meaning:
            warnings.append(f"skipped: {it}")
            continue
        vocab.update_meaning(conn, e["id"], meaning, str(it.get("note") or "").strip())
        zh = str(it.get("sentence_zh") or "").strip()
        occ = vocab.latest_sentence(conn, e["id"])
        if zh and occ:
            vocab.set_sentence_translation(conn, e["id"], occ["source"], occ["sentence"], zh)
        n += 1
    return n, warnings


def _page_no(p: Path) -> int:
    m = re.search(r"(\d+)", p.stem)
    return int(m.group(1)) if m else 0


def status(store, conn) -> dict:
    arts = []
    for m in store.list():
        slug, d = m["slug"], store.path(m["slug"])
        item = {"slug": slug, "title": m["title"], "stage": m["stage"], "todo": None}
        if m["stage"] == "needs_ocr":
            item["todo"] = "ocr"
            item["images"] = [str(p) for p in sorted((d / "pages").glob("page-*"), key=_page_no)]
            item["write_to"] = str(d / "ocr.md")
        elif m["stage"] == "needs_prep":
            item["todo"] = "prep"
            item["auto"] = bool((store.read_json(slug, "selection.json") or {}).get("auto"))
            item["input"] = str(write_prep_input(store, slug))
            item["write_to"] = str(d / "prep.json")
        arts.append(item)
    return {"articles": arts, "missing_meanings": vocab.missing_meanings(conn)}


# ---------- reading ----------

def _phrase_spans(conn, tokens):
    by_first = {}
    for pid, toks in tokens.items():
        for i, t in enumerate(toks):
            by_first.setdefault(t["l"], []).append((pid, i))
    spans = []
    for ph in vocab.active_phrases(conn):
        seq = ph["text"].split()
        for pid, i in by_first.get(seq[0], []):
            toks = tokens[pid]
            window = toks[i:i + len(seq)]
            if len(window) == len(seq) and [t["l"] for t in window] == seq \
                    and all(t["n"] == window[0]["n"] for t in window):
                spans.append({"id": ph["id"], "state": ph["state"], "text": ph["text"],
                              "meaning": ph["meaning"], "para": int(pid),
                              "s": window[0]["s"], "e": window[-1]["e"]})
    return spans


def _sense_spans(store, conn, slug, tokens):
    spans = []
    for ls in store.read_json(slug, "local_senses.json", []):
        e = vocab.get_entry(conn, ls["id"])
        if not e or ls["sentence"] is None:
            continue
        for pid, toks in tokens.items():
            for t in toks:
                if t["n"] == ls["sentence"] and t["l"] == ls["lemma"]:
                    spans.append({"id": e["id"], "state": e["state"], "meaning": e["meaning"],
                                  "para": int(pid), "s": t["s"], "e": t["e"]})
    return spans


def _utf16_map(text):
    """code-point index -> UTF-16 index, or None when text has no non-BMP char."""
    if all(ord(c) < 0x10000 for c in text):
        return None
    m, n = [], 0
    for c in text:
        m.append(n)
        n += 2 if ord(c) >= 0x10000 else 1
    m.append(n)
    return m


def _to_utf16(doc, tokens, phrases, senses):
    maps = {p["id"]: _utf16_map(p["text"]) for p in doc["paragraphs"]}
    maps = {k: v for k, v in maps.items() if v}
    if not maps:
        return tokens, phrases, senses

    def conv(item, pid):
        m = maps.get(int(pid))
        return {**item, "s": m[item["s"]], "e": m[item["e"]]} if m else item

    tokens = {pid: [conv(t, pid) for t in toks] for pid, toks in tokens.items()}
    return (tokens, [conv(x, x["para"]) for x in phrases], [conv(x, x["para"]) for x in senses])


def read_view(store, conn, slug) -> dict:
    doc = store.read_json(slug, "doc.json")
    tokens = store.read_json(slug, "tokens.json")
    lemmas = {t["l"] for toks in tokens.values() for t in toks}
    states = {l: {"id": r["id"], "state": r["state"]} for l, r in vocab.word_rows(conn, lemmas).items()}
    phrases, senses = _phrase_spans(conn, tokens), _sense_spans(store, conn, slug, tokens)
    out_tokens, phrases, senses = _to_utf16(doc, tokens, phrases, senses)
    return {"title": store.meta(slug)["title"], "paragraphs": doc["paragraphs"],
            "refs_start": doc["refs_start"], "tokens": out_tokens, "states": states,
            "phrases": phrases, "senses": senses}


def word_info(conn, dictionary, lemma) -> dict:
    lemma = lemma.lower()
    e = vocab.find(conn, "word", lemma)
    return {"lemma": lemma, "dict": dictionary.lookup(lemma), "entry": e,
            "senses": vocab.senses_of(conn, e["id"]) if e else [],
            "phrases": vocab.phrases_of_word(conn, e["id"]) if e else []}


def mark_word(store, conn, slug, lemma, sentence_id, action) -> int:
    if action not in ("unknown", "known", "ignored", "sense"):
        raise ValueError(f"unknown action {action!r}")
    lemma = lemma.lower()
    sentences = store.read_json(slug, "sentences.json")
    sentence = _sentence_text(sentences, sentence_id)
    source = store.meta(slug)["title"]
    if action == "sense":
        with store.lock:
            for ls in store.read_json(slug, "local_senses.json", []):
                if ls["lemma"] == lemma and ls["sentence"] == sentence_id and vocab.get_entry(conn, ls["id"]):
                    return ls["id"]
            eid = vocab.add_sense(conn, lemma, "new")
            if sentence:
                vocab.add_occurrence(conn, eid, source, sentence)
            review.start_learning(conn, eid, rating=review.AGAIN)
            _remember_local_sense(store, slug, eid, lemma, sentence_id)
            return eid
    eid = vocab.create_entry(conn, "word", lemma, "known")
    if action == "unknown":
        e = vocab.get_entry(conn, eid)
        if e["state"] == "learning":
            review.rate(conn, eid, review.AGAIN, kind="read")
        else:
            review.start_learning(conn, eid, rating=review.AGAIN)
        if sentence:
            vocab.add_occurrence(conn, eid, source, sentence)
    elif action in ("known", "ignored"):
        vocab.set_state(conn, eid, action)
    else:
        raise ValueError(f"unknown action {action!r}")
    return eid


def add_user_phrase(store, conn, slug, para, start, end) -> int:
    """start/end are UTF-16 offsets (as sent by the browser)."""
    doc = store.read_json(slug, "doc.json")
    text = next((p["text"] for p in doc["paragraphs"] if p["id"] == para), "")
    m = _utf16_map(text)
    if m:
        back = {u: i for i, u in enumerate(m)}
        start = min((i for u, i in back.items() if u >= start), default=len(text))
        end = max((i for u, i in back.items() if u <= end), default=0)
    toks = [t for t in store.read_json(slug, "tokens.json").get(str(para), [])
            if t["s"] >= start and t["e"] <= end]
    if len(toks) < 2:
        raise ValueError("a phrase needs at least 2 words")
    eid = vocab.add_phrase(conn, [t["l"] for t in toks], "new")
    sentence = _sentence_text(store.read_json(slug, "sentences.json"), toks[0]["n"])
    if sentence:
        vocab.add_occurrence(conn, eid, store.meta(slug)["title"], sentence)
    review.start_learning(conn, eid, rating=review.AGAIN)
    return eid


def record_click(store, slug, entry_ids) -> None:
    if isinstance(entry_ids, int):
        entry_ids = [entry_ids]
    with store.lock:
        clicked = set(store.read_json(slug, "clicked.json", []))
        clicked.update(int(i) for i in entry_ids)
        store.write_json(slug, "clicked.json", sorted(clicked))


def finish_reading(store, conn, slug, now=None) -> int:
    if store.meta(slug).get("finished"):
        return 0
    v = read_view(store, conn, slug)
    ids = {s["id"] for s in v["states"].values() if s["state"] == "learning"}
    ids |= {p["id"] for p in v["phrases"] if p["state"] == "learning"}
    ids |= {s["id"] for s in v["senses"] if s["state"] == "learning"}
    clicked = set(store.read_json(slug, "clicked.json", []))
    n = review.apply_encounters(conn, ids, clicked, now=now)
    store.update_meta(slug, finished=True)
    return n


def review_cards(conn, dictionary, now=None) -> list[dict]:
    out = []
    for e in review.due_entries(conn, now=now):
        word = vocab.display_text(conn, e)
        occ = vocab.latest_sentence(conn, e["id"]) or {}
        d = (dictionary.lookup(word) if e["type"] != "phrase" else None) or {}
        out.append({"id": e["id"], "type": e["type"], "display": word, "speak": word,
                    "meaning": e["meaning"], "note": e["note"],
                    "example": occ.get("sentence", ""), "example_zh": occ.get("translation", ""),
                    "source": occ.get("source", ""),
                    "phonetic": d.get("phonetic", ""), "dict": _short(d.get("translation", ""))})
    return out
