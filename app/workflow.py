import json
import re
from pathlib import Path

from . import extract as ex
from . import judgments, prep_import, review, textproc, vocab
from .config import PAPER_IGNORE, PICK_P, SKIP_P
from .db import now_iso


# ---------- ingest ----------

def ingest(store, conn, slug, dictionary=None) -> str:
    meta = store.meta(slug)
    d = store.path(slug)
    with textproc.PARSING:
        paragraphs, needs_ocr = ex.extract(d / meta["source_file"], d)
    if needs_ocr:
        store.set_stage(slug, "needs_ocr")
        return "needs_ocr"
    process_paragraphs(store, conn, slug, paragraphs, dictionary)
    return "select"


def process_paragraphs(store, conn, slug, paragraphs, dictionary=None) -> None:
    refs = ex.find_references_start(paragraphs)
    with textproc.PARSING:
        sentences, tokens = textproc.analyze(paragraphs, dictionary)
    store.write_json(slug, "doc.json", {"paragraphs": paragraphs, "refs_start": refs})
    store.write_json(slug, "sentences.json", sentences)
    store.write_json(slug, "tokens.json", tokens)
    lexicon = None
    if dictionary is not None and dictionary.available():
        lemmas = {t["l"] for toks in tokens.values() for t in toks}
        lexicon = {w: d["ordinary"] for w, d in dictionary.lookup_many(lemmas).items()}
    cands = textproc.build_candidates(paragraphs, tokens, sentences,
                                      vocab.known_lemmas(conn), PAPER_IGNORE, refs, lexicon)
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
    labels = judgments.all(conn)
    model = judgments.model(conn, dictionary)
    info = dictionary.lookup_many([c["lemma"] for g in cands.values() for c in g])

    def enrich(c):
        d = info.get(c["lemma"]) or {}
        rank = d.get("rank", 0)
        return {**c, "translation": _short(d.get("translation", "")), "rank": rank,
                "p": model.p(rank), "example": sentences[c["sentence"]]["text"]}

    def rarest_first(items):
        return sorted(items, key=lambda c: -(c["rank"] or 10 ** 6))

    words, hidden = [], []
    for c in (enrich(c) for c in cands["words"] if c["lemma"] not in known):
        p = c["p"]
        if labels.get(c["lemma"]) == 0 or p is None or p < PICK_P:
            words.append({**c, "checked": True})
        elif p >= SKIP_P:
            hidden.append({**c, "checked": False})
        else:
            words.append({**c, "checked": False})
    proper = [enrich(c) for c in cands["proper"] if c["lemma"] not in known]
    return {"words": rarest_first(words), "hidden": rarest_first(hidden), "proper": rarest_first(proper),
            "model": {"n": len(labels), "mid": model.midpoint()}}


def submit_selection(store, conn, slug, selected, proper_selected, shown=None) -> None:
    """Checked → new. Shown but unchecked → known. Hidden (not shown, not checked) → not recorded.
    shown=None means every candidate word was shown."""
    if store.meta(slug).get("stage") != "select":
        raise ValueError("article is not in the selection stage")
    cands = store.read_json(slug, "candidates.json")
    sentences = store.read_json(slug, "sentences.json")
    source = store.meta(slug)["title"]
    sel = {s.lower() for s in selected}
    psel = {s.lower() for s in proper_selected}
    seen = None if shown is None else {s.lower() for s in shown}
    items, chosen, judged = [], [], []
    for group, picked, default in (("words", sel, "known"), ("proper", psel, "ignored")):
        for c in cands[group]:
            if c["lemma"] in picked:
                state = "new"
                chosen.append(c["lemma"])
            elif group == "words" and seen is not None and c["lemma"] not in seen:
                continue
            else:
                state = default
            if group == "words":
                judged.append((c["lemma"], state == "known"))
            items.append({"lemma": c["lemma"], "forms": c["forms"], "state": state,
                          "sentence": sentences[c["sentence"]]["text"]})
    vocab.insert_words(conn, items, source)
    for lemma, row in vocab.word_rows(conn, chosen).items():
        if row["state"] in ("known", "ignored"):
            vocab.set_state(conn, row["id"], "new")
    judgments.record(conn, judged, "select")
    store.write_json(slug, "selection.json", {"words": sorted(chosen)})
    store.set_stage(slug, "needs_prep")


# ---------- prep ----------

def _body_sentences(store, slug):
    doc = store.read_json(slug, "doc.json")
    refs = doc["refs_start"]
    sentences = store.read_json(slug, "sentences.json")
    return [s for s in sentences if refs is None or s["para"] < refs]


def write_prep_input(store, slug) -> Path:
    meta = store.meta(slug)
    selection = store.read_json(slug, "selection.json")["words"]
    tokens = store.read_json(slug, "tokens.json")
    where = {}
    for toks in tokens.values():
        for t in toks:
            if t["l"] in selection:
                where.setdefault(t["l"], set()).add(t["n"])
    lines = [f"# {meta['title']}", "", "## Selected words (lemma: sentence ids)"]
    lines += [f"- {l}: {', '.join(map(str, sorted(where.get(l, set()))[:3]))}" for l in selection]
    lines += ["", "## Sentences"]
    para = None
    for s in _body_sentences(store, slug):  # one line each, a blank line between paragraphs: ai.py cuts there
        if para not in (None, s["para"]):
            lines.append("")
        para = s["para"]
        lines.append(f"[{s['id']}] {' '.join(s['text'].split())}")
    path = store.path(slug) / "prep_input.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _candidate_keys(clean):
    return ([" ".join(p["words"]) for p in clean.get("phrases", [])], [s["word"] for s in clean.get("senses", [])])


def import_prep(store, conn, slug) -> list[str]:
    stage = store.meta(slug).get("stage")
    if stage not in ("needs_prep", "study"):
        raise ValueError(f"article is in stage {stage!r}; prep can only be imported after selection")
    raw = json.loads((store.path(slug) / "prep.json").read_text(encoding="utf-8"))
    warnings = []
    fixes = raw.get("lemma_fix") if isinstance(raw, dict) else None
    for old, new in (fixes.items() if isinstance(fixes, dict) else []):
        try:
            fix_lemma(store, conn, slug, str(old), str(new))
        except ValueError as e:
            warnings.append(f"lemma_fix: {e}")
    sel = store.read_json(slug, "selection.json")
    selected, dropped = set(sel["words"]), set(sel.get("dropped", []))
    sentences = store.read_json(slug, "sentences.json")
    source = store.meta(slug)["title"]
    clean, more = prep_import.validate(raw, selected, len(sentences), dropped)
    warnings += more
    for lemma in set(clean["drop"]) - dropped:
        try:
            drop_word(store, conn, slug, lemma)
        except ValueError as e:
            warnings.append(str(e))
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
    if stage == "study" and not same_candidates:
        _discard_queued(store, conn, slug)
    queue_candidates(store, conn, slug)
    store.set_stage(slug, "study")
    return warnings


def add_found(store, conn, slug, found) -> int:
    """Append another batch of phrases and senses to a finished article; returns how many."""
    with store.lock:
        n = len(store.read_json(slug, "sentences.json"))
        new, _ = prep_import.validate({"phrases": found["phrases"], "senses": found["senses"]}, (), n)
        clean = store.read_json(slug, "prep_clean.json")
        for kind in ("phrases", "senses"):
            clean[kind] += new[kind]  # at the end: study_state.json refers to the positions
        store.write_json(slug, "prep_clean.json", clean)
        queue_candidates(store, conn, slug)
        return len(new["phrases"]) + len(new["senses"])


def owned_items(store, conn, slug) -> list[dict]:
    """The user's phrases and senses, in any state, that occur in this article, and what the AI already found in it:
    the next AI call must not spend its limit on them. sentences: where the text occurs; found_in: where the AI
    found this sense."""
    refs = store.read_json(slug, "doc.json")["refs_start"]
    body = {pid: toks for pid, toks in store.read_json(slug, "tokens.json").items() if refs is None or int(pid) < refs}
    where = {}
    for toks in body.values():
        for t in toks:
            where.setdefault(t["l"], set()).add(t["n"])
    out = {}

    def add(kind, text, meaning, sentences, found_in=()):
        o = out.setdefault((kind, text, meaning if kind == "sense" else ""),
                           {"kind": kind, "text": text, "meaning": meaning, "sentences": set(), "found_in": set()})
        o["sentences"] |= set(sentences)
        o["found_in"] |= set(found_in)

    for sp in _phrase_spans(conn, body, vocab.all_phrases(conn)):
        add("phrase", sp["key"], sp["meaning"], [sp["n"]])
    for lemma, meaning in vocab.all_senses(conn):
        if lemma in where:
            add("sense", lemma, meaning, where[lemma])
    clean = store.read_json(slug, "prep_clean.json") or {}
    for p in clean.get("phrases", []):
        add("phrase", " ".join(p["words"]), p["meaning"], [p["sentence"]])
    for s in clean.get("senses", []):
        add("sense", s["word"], s["meaning"], {s["sentence"]} | where.get(s["word"], set()), [s["sentence"]])
    return list(out.values())


# ---------- lemma fix: a selected word was reduced to the wrong base (routing -> rout) ----------

_LEMMA = re.compile(r"[a-z]+(?:-[a-z]+)*")


def fix_lemma(store, conn, slug, old, new) -> None:
    old, new = old.strip().lower(), new.strip().lower()
    if not _LEMMA.fullmatch(new):
        raise ValueError(f"bad lemma: {new!r}")
    with store.lock:
        sel = store.read_json(slug, "selection.json")
        if old not in sel["words"]:
            if new in sel["words"]:
                return  # already fixed (re-import)
            raise ValueError(f"not a selected word: {old}")
        if old == new:
            return
        e_old, e_new = vocab.find(conn, "word", old), vocab.find(conn, "word", new)
        if e_old and e_new:
            with conn:
                conn.execute("UPDATE OR IGNORE forms SET entry_id=? WHERE entry_id=?", (e_new["id"], e_old["id"]))
                conn.execute("UPDATE occurrences SET entry_id=? WHERE entry_id=?", (e_new["id"], e_old["id"]))
            vocab.delete_entry(conn, e_old["id"])
            if e_new["state"] in ("known", "ignored"):
                vocab.set_state(conn, e_new["id"], "new")  # selected as unknown in this article
        elif e_old:
            with conn:
                conn.execute("UPDATE entries SET text=?, updated_at=? WHERE id=?", (new, now_iso(), e_old["id"]))
        judgments.forget(conn, old)
        judgments.record(conn, [(new, False)], "select")
        sel["words"] = sorted((set(sel["words"]) - {old}) | {new})
        store.write_json(slug, "selection.json", sel)
        tokens = store.read_json(slug, "tokens.json")
        for toks in tokens.values():
            for t in toks:
                if t["l"] == old:
                    t["l"] = new
        store.write_json(slug, "tokens.json", tokens)
        cands = store.read_json(slug, "candidates.json")
        for group in cands.values():
            for c in group:
                if c["lemma"] == old:
                    c["lemma"] = new
        store.write_json(slug, "candidates.json", cands)
        clean = store.read_json(slug, "prep_clean.json")
        if clean and old in clean.get("words", {}):
            clean["words"].setdefault(new, clean["words"].pop(old))
            store.write_json(slug, "prep_clean.json", clean)


# ---------- drop: selected words that are not vocabulary here (commands, code, names) ----------

def drop_word(store, conn, slug, lemma) -> None:
    """Take a selected word out of this article entirely: neither learning nor known."""
    lemma = lemma.lower()
    with store.lock:
        sel = store.read_json(slug, "selection.json")
        if lemma not in sel["words"]:
            raise ValueError(f"not a selected word: {lemma}")
        e = vocab.find(conn, "word", lemma)
        if e:
            reviewed = conn.execute("SELECT 1 FROM review_log WHERE entry_id=? AND kind!='study'",
                                    (e["id"],)).fetchone()
            if reviewed:
                raise ValueError(f"already reviewed, not dropped: {lemma}")
            vocab.delete_entry(conn, e["id"])
        judgments.forget(conn, lemma)
        sel["words"].remove(lemma)
        sel["dropped"] = sorted(set(sel.get("dropped", [])) | {lemma})
        store.write_json(slug, "selection.json", sel)


def undo_drop(store, conn, slug, lemma) -> bool:
    """Learn a dropped word after all. Returns whether this made a new entry: one that was already there must not be
    deleted by dropping the word again."""
    lemma = lemma.lower()
    with store.lock:
        sel = store.read_json(slug, "selection.json")
        if lemma not in sel.get("dropped", []):
            raise ValueError(f"not a dropped word: {lemma}")
        w = (store.read_json(slug, "prep_clean.json") or {}).get("words", {}).get(lemma, {})
        old = vocab.find(conn, "word", lemma)
        eid = vocab.create_entry(conn, "word", lemma, "new", meaning=w.get("meaning", ""), note=w.get("note", ""))
        if old and old["state"] in ("known", "ignored"):
            vocab.set_state(conn, eid, "new")
        sid = w.get("sentence")
        if sid is None:  # the AI does not explain dropped words; the sentence is for its explanation later
            sid = _first_sentences(store, slug, store.read_json(slug, "tokens.json")).get(lemma)
        sentence = _sentence_text(store.read_json(slug, "sentences.json"), sid)
        if sentence:
            vocab.add_occurrence(conn, eid, store.meta(slug)["title"], sentence, w.get("sentence_zh", ""))
        judgments.record(conn, [(lemma, False)], "select")
        sel["dropped"].remove(lemma)
        sel["words"] = sorted(set(sel["words"]) | {lemma})
        store.write_json(slug, "selection.json", sel)
        return old is None


# ---------- study ----------

def _first_sentences(store, slug, tokens) -> dict:
    """{lemma: id of the first sentence of the article's body that has it}"""
    refs = store.read_json(slug, "doc.json")["refs_start"]
    first = {}
    for pid, toks in tokens.items():
        if refs is None or int(pid) < refs:
            for t in toks:
                first.setdefault(t["l"], t["n"])
    return first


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
    selection = sel["words"]
    counts = {c["lemma"]: c["count"] for g in store.read_json(slug, "candidates.json").values() for c in g}
    rows = vocab.word_rows(conn, selection)
    info = dictionary.lookup_many(selection)
    words = []
    for lemma in sorted(selection, key=lambda l: -counts.get(l, 0)):
        e = rows.get(lemma)
        if not e:
            continue
        w = clean["words"].get(lemma, {})
        example = _sentence_text(sentences, w.get("sentence"))
        marks = _marks(paras, tokens, sentences, w.get("sentence"), {lemma})
        if not example:
            occ = vocab.latest_sentence(conn, e["id"])
            example = occ["sentence"] if occ else ""
        example_zh = w.get("sentence_zh", "")
        if not example_zh:
            occ = vocab.latest_sentence(conn, e["id"])
            example_zh = occ["translation"] if occ and occ["sentence"] == example else ""
        d = info.get(lemma) or {}
        words.append({"example_zh": example_zh, "id": e["id"], "text": lemma, "state": e["state"],
                      "meaning": e["meaning"] or w.get("meaning", ""),
                      "note": e["note"] or w.get("note", ""), "example": example, "marks": marks,
                      "phonetic": d.get("phonetic", ""), "dict": _short(d.get("translation", ""))})

    sense_info = dictionary.lookup_many([c["word"] for c in clean["senses"]])

    saved = vocab.all_phrases(conn)

    def items(kind):
        out = []
        for i, c in enumerate(clean[kind + "s"]):
            e = vocab.get_entry(conn, state[kind].get(str(i), {}).get("id"))
            if e is None:  # deleted on the vocab page
                continue
            lemmas = set(c["words"]) if kind == "phrase" else {c["word"]}
            shown = ({"text": vocab.display_text(conn, e), "similar": [
                         vocab.display_text(conn, x)
                         for x in vocab.similar_phrases(conn, e["text"].split(), exclude={e["id"]}, phrases=saved)]}
                     if kind == "phrase"
                     else {"phonetic": (sense_info.get(c["word"].lower()) or {}).get("phonetic", "")})
            out.append({**c, **shown, "id": e["id"], "state": e["state"], "example": _sentence_text(sentences, c["sentence"]),
                        "marks": _marks(paras, tokens, sentences, c["sentence"], lemmas)})
        return out

    first = _first_sentences(store, slug, tokens)
    dropped_info = dictionary.lookup_many(sel.get("dropped", []))
    dropped = []
    for lemma in sel.get("dropped", []):
        d, sid = dropped_info.get(lemma) or {}, first.get(lemma)
        dropped.append({"text": lemma, "phonetic": d.get("phonetic", ""), "dict": _short(d.get("translation", "")),
                        "example": _sentence_text(sentences, sid),
                        "marks": _marks(paras, tokens, sentences, sid, {lemma})})

    own = {str(st.get("id")) for kind in state.values() for st in kind.values() if st.get("id")}
    return {"words": words, "phrases": items("phrase"), "senses": items("sense"),
            "dropped": dropped,
            "learning": _learning_seen_again(store, conn, slug, set(selection) | set(sel.get("dropped", [])),
                                             own, sentences, paras, tokens, dictionary)}


def _learning_seen_again(store, conn, slug, skip_lemmas, skip_ids, sentences, paras, tokens, dictionary):
    """Words/phrases from earlier articles, still new or learning, that occur in this article's body."""
    refs = store.read_json(slug, "doc.json")["refs_start"]
    body = {pid: toks for pid, toks in tokens.items() if refs is None or int(pid) < refs}
    first = _first_sentences(store, slug, tokens)
    out = []
    rows = vocab.word_rows(conn, set(first) - skip_lemmas)
    info = dictionary.lookup_many([l for l, e in rows.items() if e["state"] in ("new", "learning")])
    for lemma, e in rows.items():
        if e["state"] in ("new", "learning"):
            sid = first[lemma]
            out.append({"id": e["id"], "type": "word", "text": lemma, "state": e["state"],
                        "meaning": e["meaning"], "note": e["note"],
                        "phonetic": (info.get(lemma) or {}).get("phonetic", ""),
                        "example": _sentence_text(sentences, sid),
                        "marks": _marks(paras, tokens, sentences, sid, {lemma})})
    seen = set()
    for sp in _phrase_spans(conn, body):
        if sp["id"] in seen or str(sp["id"]) in skip_ids:
            continue
        seen.add(sp["id"])
        sid = next(t["n"] for t in body[str(sp["para"])] if t["s"] == sp["s"])
        e = vocab.get_entry(conn, sp["id"])
        out.append({"id": sp["id"], "type": "phrase", "text": sp["text"], "state": sp["state"],
                    "meaning": sp["meaning"], "note": e["note"] if e else "",
                    "example": _sentence_text(sentences, sid),
                    "marks": _marks(paras, tokens, sentences, sid, set(sp["key"].split()))})
    return out


def _remember_local_sense(store, slug, entry_id, lemma, sentence):
    with store.lock:
        local = store.read_json(slug, "local_senses.json", [])
        local.append({"id": entry_id, "lemma": lemma, "sentence": sentence})
        store.write_json(slug, "local_senses.json", local)


def queue_candidates(store, conn, slug) -> None:
    """Every phrase and sense the AI found becomes an entry, like the selected words: `new`, so it joins
    the reviews by itself. One that is already in the vocabulary keeps its state. Safe to repeat."""
    with store.lock:
        clean = store.read_json(slug, "prep_clean.json")
        if clean is None:
            return
        old = store.read_json(slug, "study_state.json")
        state = old or {"phrase": {}, "sense": {}}
        sentences, meta = store.read_json(slug, "sentences.json"), store.meta(slug)
        changed = old is None
        for kind in ("phrase", "sense"):
            for i, item in enumerate(clean[kind + "s"]):
                if str(i) in state[kind]:
                    continue
                if kind == "phrase":
                    created = vocab.find(conn, "phrase", " ".join(item["words"])) is None
                    eid = vocab.add_phrase(conn, item["words"], "new", item["meaning"], item["note"],
                                           display=item["text"])
                else:
                    created = True
                    eid = vocab.add_sense(conn, item["word"], "new", item["meaning"], item["note"])
                    _remember_local_sense(store, slug, eid, item["word"], item["sentence"])
                sentence = _sentence_text(sentences, item["sentence"])
                if sentence:
                    # the article's date, so that the newest article comes first in the reviews
                    vocab.add_occurrence(conn, eid, meta["title"], sentence, item.get("sentence_zh", ""),
                                         created_at=meta["created_at"])
                state[kind][str(i)] = {"id": eid, "created": created}
                changed = True
        if changed:
            store.write_json(slug, "study_state.json", state)


def _discard_queued(store, conn, slug) -> None:
    """The AI step gave other candidates: forget the old ones, and delete the entries that only this
    article added and nobody has touched yet."""
    with store.lock:
        state = store.read_json(slug, "study_state.json") or {}
        source, gone = store.meta(slug)["title"], set()
        for st in (st for kind in state.values() for st in kind.values()):
            e = vocab.get_entry(conn, st.get("id"))
            if not e or e["state"] != "new" or not st.get("created"):
                continue
            if conn.execute("SELECT 1 FROM occurrences WHERE entry_id=? AND source!=?", (e["id"], source)).fetchone():
                continue
            vocab.delete_entry(conn, e["id"])
            gone.add(e["id"])
        local = store.read_json(slug, "local_senses.json", [])
        store.write_json(slug, "local_senses.json", [x for x in local if x["id"] not in gone])
        store.write_json(slug, "study_state.json", {"phrase": {}, "sense": {}})


# ---------- meanings ----------

def apply_meanings(conn, items):
    """A meaning or a translation that is there already stays."""
    n, warnings = 0, []
    for it in items:
        e = vocab.get_entry(conn, it.get("id")) if isinstance(it, dict) else None
        meaning = str(it.get("meaning") or "").strip() if isinstance(it, dict) else ""
        if not e or not meaning:
            warnings.append(f"skipped: {it}")
            continue
        if not e["meaning"]:
            vocab.update_meaning(conn, e["id"], meaning, str(it.get("note") or "").strip())
        zh = str(it.get("sentence_zh") or "").strip()
        occ = vocab.latest_sentence(conn, e["id"])
        if zh and occ and not occ["translation"]:
            vocab.set_sentence_translation(conn, e["id"], occ["source"], occ["sentence"], zh)
        n += 1
    return n, warnings


def _page_no(p: Path) -> int:
    m = re.search(r"(\d+)", p.stem)
    return int(m.group(1)) if m else 0


def page_images(store, slug) -> list[Path]:
    return sorted((store.path(slug) / "pages").glob("page-*"), key=_page_no)


def missing_meanings(store, conn) -> list[dict]:
    """Entries to explain, without the words that an article's own prep is about to explain."""
    pending = {w for m in store.list() if m["stage"] == "needs_prep"
               for w in (store.read_json(m["slug"], "selection.json") or {}).get("words", [])}
    return vocab.missing_meanings(conn, pending)


def to_explain(store, conn, slug) -> list[dict]:
    """For the end of reading: entries without a meaning, and those being learned from this article whose sentence
    is not translated."""
    out = missing_meanings(store, conn)
    have = {x["id"] for x in out}
    rows = conn.execute("SELECT e.*, o.sentence FROM entries e JOIN occurrences o ON o.id="
                        "(SELECT MAX(id) FROM occurrences WHERE entry_id=e.id)"
                        " WHERE e.state='learning' AND o.source=? AND o.translation='' ORDER BY e.id",
                        (store.meta(slug)["title"],)).fetchall()
    return out + [{"id": e["id"], "type": e["type"], "text": vocab.display_text(conn, e), "sentence": e["sentence"]}
                  for e in map(dict, rows) if e["id"] not in have]


def entry_cards(conn, dictionary, ids) -> list[dict]:
    """Entries with their explanation and latest sentence, for the read page."""
    out = []
    for e in filter(None, (vocab.get_entry(conn, i) for i in ids)):
        text, occ = vocab.display_text(conn, e), vocab.latest_sentence(conn, e["id"]) or {}
        d = (dictionary.lookup(text) if e["type"] != "phrase" else None) or {}
        out.append({"id": e["id"], "type": e["type"], "text": text, "state": e["state"], "meaning": e["meaning"],
                    "note": e["note"], "phonetic": d.get("phonetic", ""),
                    "example": occ.get("sentence", ""), "zh": occ.get("translation", "")})
    return out


# ---------- reading ----------

def _phrase_spans(conn, tokens, phrases=None):
    """phrases: the ones to look for; by default those that are new or learning."""
    by_first = {}
    for pid, toks in tokens.items():
        for i, t in enumerate(toks):
            by_first.setdefault(t["l"], []).append((pid, i))
    spans = []
    for ph in vocab.active_phrases(conn) if phrases is None else phrases:
        seq = ph["text"].split()
        for pid, i in by_first.get(seq[0], []):
            toks = tokens[pid]
            window = toks[i:i + len(seq)]
            if len(window) == len(seq) and [t["l"] for t in window] == seq \
                    and all(t["n"] == window[0]["n"] for t in window):
                spans.append({"id": ph["id"], "state": ph["state"], "key": ph["text"],
                              "text": vocab.display_text(conn, ph),
                              "meaning": ph["meaning"], "para": int(pid), "n": window[0]["n"],
                              "s": window[0]["s"], "e": window[-1]["e"]})
    return spans


def _split_phrase_spans(store, conn, slug, doc, tokens, found, translations):
    """This article's own phrases in the sentence the AI took them from, when the words are not side by
    side there (figure it out) or one is missing (the deal's off): one span per word."""
    clean = store.read_json(slug, "prep_clean.json") or {}
    state = store.read_json(slug, "study_state.json") or {}
    texts = {str(p["id"]): p["text"] for p in doc["paragraphs"]}
    by_sentence = {}
    for pid, toks in tokens.items():
        for t in toks:
            by_sentence.setdefault(t["n"], (pid, []))[1].append(t)
    seen = {(x["id"], x["para"], x["s"]) for x in found}
    spans = []
    items = [(state.get("phrase", {}).get(str(i), {}).get("id"), p) for i, p in enumerate(clean.get("phrases", []))]
    items += [(p["id"], {**p, "sentence": int(sid)}) for sid, t in translations.items()
              for p in t["points"] if p["kind"] == "phrase"]
    done = set()
    for eid, item in items:
        e = vocab.get_entry(conn, eid)
        if (eid, item["sentence"]) in done:
            continue
        done.add((eid, item["sentence"]))
        if not e or e["state"] not in ("new", "learning") or item["sentence"] not in by_sentence:
            continue
        pid, toks = by_sentence[item["sentence"]]
        if any((e["id"], int(pid), t["s"]) in seen for t in toks):
            continue
        for t in _loose_match(item["words"], toks, texts[pid]):
            spans.append({"id": e["id"], "state": e["state"], "text": vocab.display_text(conn, e), "meaning": e["meaning"],
                          "para": int(pid), "s": t["s"], "e": t["e"]})
    return spans


def _loose_match(words, toks, text, gap=8):
    """The tokens that match most of `words` in order, at most `gap` apart, the closest together."""
    def same(t, w):
        return w in (t["l"], text[t["s"]:t["e"]].lower())
    best, best_key = [], (0, 0)
    for start in range(len(toks)):
        for first in range(len(words)):
            if not same(toks[start], words[first]):
                continue
            hit = [start]
            for w in words[first + 1:]:
                nxt = next((j for j in range(hit[-1] + 1, min(len(toks), hit[-1] + 1 + gap)) if same(toks[j], w)), None)
                if nxt is not None:
                    hit.append(nxt)
            key = (len(hit), hit[0] - hit[-1])
            if key > best_key:
                best, best_key = [toks[j] for j in hit], key
    # a single short word (be, in) says nothing about where the phrase is
    return best if len(best) > 1 or (best and best[0]["e"] - best[0]["s"] > 3) else []


def _sense_spans(store, conn, slug, tokens):
    spans = []
    for ls in store.read_json(slug, "local_senses.json", []):
        e = vocab.get_entry(conn, ls["id"])
        if not e or e["state"] not in ("new", "learning") or ls["sentence"] is None:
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
    translations = translations_view(store, conn, slug)
    phrases += _split_phrase_spans(store, conn, slug, doc, tokens, phrases, translations)
    out_tokens, phrases, senses = _to_utf16(doc, tokens, phrases, senses)
    return {"title": store.meta(slug)["title"], "paragraphs": doc["paragraphs"],
            "refs_start": doc["refs_start"], "tokens": out_tokens, "states": states,
            "phrases": phrases, "senses": senses, "translations": translations}


def word_info(conn, dictionary, lemma) -> dict:
    lemma = lemma.lower()
    e = vocab.find(conn, "word", lemma)
    return {"lemma": lemma, "dict": dictionary.lookup(lemma), "entry": e,
            "senses": vocab.senses_of(conn, e["id"]) if e else [],
            "phrases": vocab.phrases_of_word(conn, e["id"]) if e else []}


def mark_word(store, conn, slug, lemma, sentence_id, action) -> int:
    if action not in ("unknown", "known", "ignored"):
        raise ValueError(f"unknown action {action!r}")
    lemma = lemma.lower()
    sentences = store.read_json(slug, "sentences.json")
    sentence = _sentence_text(sentences, sentence_id)
    source = store.meta(slug)["title"]
    eid = vocab.create_entry(conn, "word", lemma, "known")
    if action in ("unknown", "known"):
        judgments.record(conn, [(lemma, action == "known")], "read")
    if action == "unknown":
        e = vocab.get_entry(conn, eid)
        if e["state"] == "learning":
            review.rate(conn, eid, review.AGAIN, kind="read")
        else:
            review.start_learning(conn, eid)
        if sentence:
            vocab.add_occurrence(conn, eid, source, sentence, _known_zh(store, conn, slug, sentence_id))
    elif action in ("known", "ignored"):
        vocab.set_state(conn, eid, action)
    else:
        raise ValueError(f"unknown action {action!r}")
    return eid


def _selected_tokens(store, slug, para, start, end) -> list[dict]:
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
        raise ValueError("短语至少要两个词")
    return toks


def add_user_phrase(store, conn, slug, para, start, end) -> int:
    """The selected words as they are, without the AI."""
    toks = _selected_tokens(store, slug, para, start, end)
    text = next(p["text"] for p in store.read_json(slug, "doc.json")["paragraphs"] if p["id"] == para)
    eid = vocab.add_phrase(conn, [t["l"] for t in toks], "new", display=" ".join(text[toks[0]["s"]:toks[-1]["e"]].split()))
    sentence = _sentence_text(store.read_json(slug, "sentences.json"), toks[0]["n"])
    if sentence:
        vocab.add_occurrence(conn, eid, store.meta(slug)["title"], sentence, _known_zh(store, conn, slug, toks[0]["n"]))
    review.start_learning(conn, eid)
    return eid


# ---------- translating one sentence ----------

_phrase_key = vocab.phrase_key


def _sentence_tokens(store, slug, sid) -> tuple[str, list[dict]]:
    """(text of the paragraph, tokens of the sentence)"""
    para = store.read_json(slug, "sentences.json")[sid]["para"]
    text = next(p["text"] for p in store.read_json(slug, "doc.json")["paragraphs"] if p["id"] == para)
    return text, [t for t in store.read_json(slug, "tokens.json").get(str(para), []) if t["n"] == sid]


def _saved_in(conn, toks) -> list[dict]:
    """The user's explained words, senses and phrases that may be in this sentence, in any state."""
    lemmas = {t["l"] for t in toks}
    out = []
    for lemma, e in sorted(vocab.word_rows(conn, lemmas).items()):
        out += [e, *vocab.senses_of(conn, e["id"])]
    out += [p for p in vocab.all_phrases(conn) if set(_phrase_key(p["text"].split()).split()) <= lemmas]
    return [e for e in out if e["meaning"]]


def _sentence_input(store, conn, slug, sid, selected="") -> str:
    """A sentence for the AI, with its context and what the user has saved of it."""
    meta, sentences = store.meta(slug), store.read_json(slug, "sentences.json", [])
    if meta["stage"] != "study" or not 0 <= sid < len(sentences):
        raise ValueError("没有这个句子")

    def text(part):
        return " ".join(" ".join(s["text"].split()) for s in part)
    lines = [f"# {meta['title']}"]
    for name, part in (("Context before", sentences[max(0, sid - 2):sid]), ("Sentence", sentences[sid:sid + 1]),
                       ("Context after", sentences[sid + 1:sid + 3])):
        if part:
            lines += ["", f"## {name}", text(part)]
    if selected:
        lines += ["", "## Selected", selected]
    saved = _saved_in(conn, _sentence_tokens(store, slug, sid)[1])
    if saved:
        lines += ["", "## Already saved", *(f"- id {e['id']}, {e['type']}: {vocab.display_text(conn, e)} = {e['meaning']}"
                                            for e in saved)]
    return "\n".join(lines) + "\n"


def translation_input(store, conn, slug, sid) -> str | None:
    """None when the AI was asked about this sentence already."""
    source = _sentence_input(store, conn, slug, sid)
    return None if str(sid) in store.read_json(slug, "translations.json", {}) else source


def save_translation(store, conn, slug, sid, raw) -> None:
    """Keeps the points that are in the sentence, each once. Nothing enters the vocabulary here."""
    t = prep_import.validate_translation(raw)
    text, toks = _sentence_tokens(store, slug, sid)
    saved = {e["id"]: e for e in _saved_in(conn, toks)}
    points, seen = [], set()
    for p in t["points"]:
        if p["kind"] == "phrase":
            if not _loose_match(p["words"], toks, text):
                continue
            key = _phrase_key(p["words"])
        else:
            w = p["words"][0]
            key = next((x["l"] for x in toks if w in (x["l"], text[x["s"]:x["e"]].lower())), None)
            if key is None:
                continue
            p["words"], p["text"] = [key], key
        e = saved.get(p["saved"])
        if not e or (e["type"] == "phrase") != (p["kind"] == "phrase") \
                or (e["type"] != "phrase" and vocab.display_text(conn, e) != key):
            p["saved"] = 0
        marks = {key, p["saved"] or key}
        if not marks & seen:
            seen |= marks
            points.append(p)
    with store.lock:
        done = store.read_json(slug, "translations.json", {})
        done[str(sid)] = {**t, "points": points}
        store.write_json(slug, "translations.json", done)


def _point_entry(conn, p, sid, phrases, local):
    """The entry a point already has in the vocabulary, or None.
    phrases: {_phrase_key: entry}; local: local_senses.json of the article."""
    e = vocab.get_entry(conn, p["saved"]) if p["saved"] else None
    if e:
        return e
    if p["kind"] == "phrase":
        return vocab.find(conn, "phrase", " ".join(p["words"])) or phrases.get(_phrase_key(p["words"]))
    word = vocab.find(conn, "word", p["words"][0])
    if p["kind"] == "word" or not word:
        return word
    here = {x["id"] for x in local if x["lemma"] == word["text"] and x["sentence"] == sid}
    return next((s for s in vocab.senses_of(conn, word["id"]) if s["id"] in here or s["meaning"] == p["meaning"]),
                word if word["meaning"] == p["meaning"] else None)


def _phrases_by_key(conn) -> dict:
    return {_phrase_key(p["text"].split()): p for p in reversed(vocab.all_phrases(conn))}


def _translated_on_the_way(store, conn, slug) -> dict:
    """{sentence id: translation} of the sentences that the AI translated while it explained something in them. The
    points are the entries that have the sentence as an example."""
    out = {}

    def add(sid, zh):
        return out.setdefault(str(sid), {"zh": zh, "structure": "", "points": [], "detailed": False})["points"]
    clean = store.read_json(slug, "prep_clean.json") or {}
    for x in [*clean.get("words", {}).values(), *clean.get("phrases", []), *clean.get("senses", [])]:
        if x.get("sentence") is not None and x.get("sentence_zh"):  # also of words that were dropped since
            add(x["sentence"], x["sentence_zh"])
    ids = {}
    for s in store.read_json(slug, "sentences.json"):
        ids.setdefault(s["text"], []).append(s["id"])
    rows = conn.execute("SELECT e.*, o.sentence, o.translation FROM occurrences o JOIN entries e ON e.id=o.entry_id"
                        " WHERE o.source=? AND o.translation!='' ORDER BY o.id", (store.meta(slug)["title"],)).fetchall()
    for e in map(dict, rows):
        text = vocab.display_text(conn, e)
        for sid in ids.get(e["sentence"], []):
            points = add(sid, e["translation"])
            if e["meaning"] and e["id"] not in {p["id"] for p in points}:
                points.append({"kind": e["type"], "text": text, "meaning": e["meaning"], "note": e["note"],
                               "words": e["text"].split() if e["type"] == "phrase" else [text],
                               "saved": e["id"], "id": e["id"], "state": e["state"]})
    return out


def translations_view(store, conn, slug) -> dict:
    """{sentence id: translation}; every point with the id and state of its entry, None when it has none.
    detailed: the user asked the AI about this very sentence; the others were translated on the way."""
    out = _translated_on_the_way(store, conn, slug)
    saved = vocab.all_phrases(conn)
    phrases = {_phrase_key(p["text"].split()): p for p in reversed(saved)}
    local = store.read_json(slug, "local_senses.json", [])
    for sid, t in store.read_json(slug, "translations.json", {}).items():
        points = []
        for p in t["points"]:
            e = _point_entry(conn, p, int(sid), phrases, local)
            similar = [] if e or p["kind"] != "phrase" else vocab.similar_phrases(conn, p["words"], phrases=saved)
            points.append({**p, "id": e["id"] if e else None, "state": e["state"] if e else None,
                           "similar": [vocab.display_text(conn, x) for x in similar]})
        have = {p["id"] for p in points}
        points += [p for p in out.get(sid, {}).get("points", []) if p["id"] not in have]
        out[sid] = {**t, "points": points, "detailed": True}
    return out


def _known_zh(store, conn, slug, sid) -> str:
    return translations_view(store, conn, slug).get(str(sid), {}).get("zh", "")


def learn_point(store, conn, slug, sid, index) -> int:
    """Start learning one point of a translated sentence. What is in the vocabulary already is used, not added again."""
    with store.lock:
        t = translations_view(store, conn, slug).get(str(sid))
        if not t or not 0 <= index < len(t["points"]):
            raise ValueError("没有这一条")
        p = t["points"][index]
        return _learn(store, conn, slug, sid, p, p["id"], t["zh"])


def _learn(store, conn, slug, sid, p, eid, zh) -> int:
    """Start learning `p` ({kind, text, words, meaning, note}) from sentence `sid`; eid: its entry, if it has one."""
    with store.lock:
        if eid is None and p["kind"] == "phrase":
            eid = vocab.add_phrase(conn, p["words"], "new", p["meaning"], p["note"], display=p["text"])
        elif eid is None and p["kind"] == "sense":
            eid = vocab.add_sense(conn, p["words"][0], "new", p["meaning"], p["note"])
            _remember_local_sense(store, slug, eid, p["words"][0], sid)
        elif eid is None:
            eid = vocab.create_entry(conn, "word", p["words"][0], "new", meaning=p["meaning"], note=p["note"])
        e = vocab.get_entry(conn, eid)
        if not e["meaning"]:
            vocab.update_meaning(conn, eid, p["meaning"], e["note"] or p["note"])
        if e["state"] != "learning":
            if e["type"] == "word":
                judgments.record(conn, [(e["text"], False)], "read")
            review.start_learning(conn, eid)
        vocab.set_sentence_translation(conn, eid, store.meta(slug)["title"],
                                       _sentence_text(store.read_json(slug, "sentences.json"), sid), zh)
        return eid


# ---------- a phrase the user selected ----------

def phrase_input(store, conn, slug, para, start, end) -> tuple[str, int, set[str]]:
    """(input for the AI, sentence id, the selected words, as written and as lemmas). Only what is selected of the
    first sentence counts."""
    toks = _selected_tokens(store, slug, para, start, end)
    sid = toks[0]["n"]
    toks = [t for t in toks if t["n"] == sid]
    text = _sentence_tokens(store, slug, sid)[0]
    selected = " ".join(text[toks[0]["s"]:toks[-1]["e"]].split())
    picked = {w for t in toks for w in (t["l"], text[t["s"]:t["e"]].lower())}
    return _sentence_input(store, conn, slug, sid, selected), sid, picked


def save_phrase(store, conn, dictionary, slug, sid, picked, raw) -> dict:
    """Adds the phrase the AI made of a selection as learning, or uses the entry it already has, and lists it with the
    article's own phrases. Returns its card."""
    found = prep_import.validate({"phrases": [{**raw, "sentence": sid}]}, (), sid + 1)[0]["phrases"]
    text, toks = _sentence_tokens(store, slug, sid)
    if not found or not set(found[0]["words"]) & picked or not _loose_match(found[0]["words"], toks, text):
        raise ValueError("AI 给的短语和选中的词对不上")
    item = found[0]
    saved = {e["id"] for e in _saved_in(conn, toks) if e["type"] == "phrase"}
    p = {**item, "kind": "phrase", "saved": raw.get("saved") if raw.get("saved") in saved else 0}
    with store.lock:
        old = _point_entry(conn, p, sid, _phrases_by_key(conn), [])
        eid = _learn(store, conn, slug, sid, p, old["id"] if old else None, item["sentence_zh"])
        prep = store.read_json(slug, "prep_clean.json")
        state = store.read_json(slug, "study_state.json") or {"phrase": {}, "sense": {}}
        if prep is not None and eid not in {x.get("id") for x in state["phrase"].values()}:
            # created False: another AI step for the article must not take away what the user added
            state["phrase"][str(len(prep["phrases"]))] = {"id": eid, "created": False}
            prep["phrases"].append(item)
            store.write_json(slug, "prep_clean.json", prep)
            store.write_json(slug, "study_state.json", state)
    return {**entry_cards(conn, dictionary, [eid])[0], "kind": item["kind"], "created": old is None}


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


def review_cards(conn, dictionary, now=None, extra=0) -> list[dict]:
    out = []
    for e in review.due_entries(conn, now=now, extra=extra):
        word = vocab.display_text(conn, e)
        occ = vocab.latest_sentence(conn, e["id"]) or {}
        d = (dictionary.lookup(word) if e["type"] != "phrase" else None) or {}
        out.append({"id": e["id"], "type": e["type"], "is_new": e["state"] == "new", "display": word, "speak": word,
                    "meaning": e["meaning"], "note": e["note"],
                    "example": occ.get("sentence", ""), "example_zh": occ.get("translation", ""),
                    "source": occ.get("source", ""),
                    "phonetic": d.get("phonetic", ""), "dict": _short(d.get("translation", ""))})
    return out
