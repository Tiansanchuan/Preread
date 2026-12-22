"""Words, phrases and example sentences the user adds by hand on the vocab page."""
import re

from .db import now_iso
from . import judgments, review, vocab
from .textproc import _suffix_candidates, get_nlp, refine_lemma

SOURCE = "手动添加"


def _short(translation: str) -> str:
    return "；".join(l.strip() for l in translation.split("\n")[:2] if l.strip())


_ALTERNATIVES = re.compile(r"\s*/\s*[\w'’-]+")


def lemmas(dictionary, text) -> list[str]:
    """Base forms of the words in `text` (mitigated → mitigate, took into account → take into account). Of
    alternatives only the first counts: take someone/something for granted → take someone for grant."""
    toks = [t for t in get_nlp()(_ALTERNATIVES.sub("", text.strip())) if t.is_alpha]
    words = set()
    for t in toks:
        f = t.text.lower()
        words |= {f, t.lemma_.lower(), *_suffix_candidates(f)}
    lex = dictionary.bases(words)
    rank = {w: d["rank"] for w, d in dictionary.lookup_many(lex).items() if d["rank"]} if lex else {}
    return [refine_lemma(t.text, t.lemma_.lower(), t.tag_, lex, rank) if lex else t.lemma_.lower()
            for t in toks]


def _occurrences(conn, entry_id):
    return [dict(r) for r in conn.execute(
        "SELECT id, source, sentence, translation, created_at FROM occurrences"
        " WHERE entry_id=? ORDER BY id DESC", (entry_id,))]


def _detail(conn, e):
    e = dict(e)
    e["display"] = vocab.display_text(conn, e)
    e["occurrences"] = _occurrences(conn, e["id"])
    return e


def lookup(conn, dictionary, text) -> dict:
    """What the vocab already holds for `text` (a word or a phrase), plus dictionary info."""
    raw = " ".join(text.lower().split())
    lem = lemmas(dictionary, raw) or raw.split()
    kind = "phrase" if len(lem) > 1 else "word"
    key = " ".join(lem)
    d = dictionary.lookup(key) or (dictionary.lookup(raw) if raw != key else None) or {}
    e = vocab.find(conn, kind, key) or (vocab.find(conn, kind, raw) if raw != key else None)
    out = {"kind": kind, "lemma": e["text"] if e else key,
           "dict": {"phonetic": d.get("phonetic", ""), "translation": _short(d.get("translation", ""))},
           "in_dict": bool(d), "entry": None}
    if e:
        entry = _detail(conn, e)
        if kind == "word":
            entry["phrases"] = [_detail(conn, p) for p in vocab.phrases_of_word(conn, e["id"])]
            entry["senses"] = [_detail(conn, s) for s in vocab.senses_of(conn, e["id"])]
        out["entry"] = entry
    return out


def _start(conn, eid):
    e = vocab.get_entry(conn, eid)
    if e["state"] != "learning":
        review.start_learning(conn, eid)


def _touch_created(conn, eid):
    """Re-adding an existing entry files it under today."""
    ts = now_iso()
    with conn:
        conn.execute("UPDATE entries SET created_at=?, updated_at=? WHERE id=?", (ts, ts, eid))


def _add_sentence(conn, eid, sentence, translation=""):
    sentence = sentence.strip()
    if not sentence:
        return
    if conn.execute("SELECT 1 FROM occurrences WHERE entry_id=? AND sentence=?", (eid, sentence)).fetchone():
        return
    vocab.add_occurrence(conn, eid, SOURCE, sentence, translation.strip())


def add_phrase(conn, dictionary, text, meaning="", note="", sentence="", word_id=None, translation="") -> int:
    """`text` as the user wrote it is what is shown; its lemmas are what is matched."""
    text = " ".join(text.split())
    lem = lemmas(dictionary, text.lower()) or text.lower().split()
    if len(lem) < 2:
        raise ValueError("短语至少要两个词")
    key = " ".join(lem)
    existing = vocab.find(conn, "phrase", key)
    pid = vocab.add_phrase(conn, lem, "new", meaning=meaning.strip(), note=note.strip(), display=text)
    if existing:
        _touch_created(conn, pid)
        if meaning.strip() and not existing["meaning"]:
            vocab.update_meaning(conn, pid, meaning.strip(), note.strip() or existing["note"])
    if word_id:
        with conn:
            conn.execute("INSERT OR IGNORE INTO entry_words(phrase_id, word_id) VALUES (?,?)", (pid, word_id))
    _add_sentence(conn, pid, sentence, translation)
    _start(conn, pid)
    return pid


def add(conn, dictionary, text, meaning="", note="", sentence="", translation="") -> int:
    """Add a word (or a phrase) as something to learn. An existing entry is re-filed under today."""
    if len(text.split()) > 1:
        return add_phrase(conn, dictionary, text, meaning, note, sentence, translation=translation)
    text = " ".join(text.lower().split())
    if not text:
        raise ValueError("请输入单词")
    e = vocab.find(conn, "word", text)
    eid = vocab.create_entry(conn, "word", text, "new", meaning=meaning.strip(), note=note.strip())
    if e:
        _touch_created(conn, eid)
        if meaning.strip() or note.strip():
            vocab.update_meaning(conn, eid, meaning.strip() or e["meaning"], note.strip() or e["note"])
    judgments.record(conn, [(text, False)], "manual")
    _add_sentence(conn, eid, sentence, translation)
    _start(conn, eid)
    return eid


def draft_input(text, sentence="") -> str:
    """What the AI gets to fill in the add form."""
    text = " ".join(text.split())
    if not text:
        raise ValueError("请输入单词或短语")
    sentence = " ".join(sentence.split())
    return f"## Entry\n{text}\n" + (f"\n## Sentence\n{sentence}\n" if sentence else "")


def draft_result(raw, text, sentence="") -> dict:
    """The AI's answer as form values for the user to check; nothing is saved."""
    def s(k):
        v = raw.get(k) if isinstance(raw, dict) else None
        if not isinstance(v, str):
            raise ValueError(f"缺少 {k}")
        return " ".join(v.split())
    return {"text": s("text") or " ".join(text.split()), "meaning": s("meaning"), "note": s("note"),
            "translation": s("sentence_zh") if sentence.strip() else ""}


def add_sentence(conn, entry_id, sentence, translation="") -> None:
    if not sentence.strip():
        raise ValueError("句子不能为空")
    _add_sentence(conn, entry_id, sentence, translation)


def update_occurrence(conn, occ_id, sentence, translation) -> None:
    if not sentence.strip():
        raise ValueError("句子不能为空")
    with conn:
        conn.execute("UPDATE occurrences SET sentence=?, translation=? WHERE id=?",
                     (sentence.strip(), translation.strip(), occ_id))


def delete_occurrence(conn, occ_id) -> None:
    with conn:
        conn.execute("DELETE FROM occurrences WHERE id=?", (occ_id,))


def sources(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT source FROM occurrences GROUP BY source ORDER BY MAX(id) DESC")]
