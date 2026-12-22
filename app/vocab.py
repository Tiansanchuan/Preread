from .db import now_iso

TYPES = ("word", "phrase", "sense")


def _row(r):
    return dict(r) if r else None


def known_lemmas(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT text FROM entries WHERE type='word'")}


def find(conn, type_, text, parent_id=0):
    return _row(conn.execute(
        "SELECT * FROM entries WHERE type=? AND text=? AND parent_id=?",
        (type_, text, parent_id)).fetchone())


def get_entry(conn, entry_id):
    return _row(conn.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone())


def create_entry(conn, type_, text, state, parent_id=0, meaning="", note="") -> int:
    ts = now_iso()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO entries(type,text,parent_id,state,meaning,note,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (type_, text, parent_id, state, meaning, note, ts, ts))
    return find(conn, type_, text, parent_id)["id"]


def word_rows(conn, lemmas) -> dict:
    out, lemmas = {}, list(lemmas)
    for i in range(0, len(lemmas), 500):
        chunk = lemmas[i:i + 500]
        q = ("SELECT * FROM entries WHERE type='word' AND parent_id=0 AND text IN (%s)"
             % ",".join("?" * len(chunk)))
        out.update({r["text"]: dict(r) for r in conn.execute(q, chunk)})
    return out


def word_ids(conn, lemmas) -> dict:
    return {k: v["id"] for k, v in word_rows(conn, lemmas).items()}


def insert_words(conn, items, source) -> None:
    ts = now_iso()
    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO entries(type,text,parent_id,state,created_at,updated_at)"
            " VALUES ('word',?,0,?,?,?)",
            [(i["lemma"], i["state"], ts, ts) for i in items])
    ids = word_ids(conn, [i["lemma"] for i in items])
    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO forms(form, entry_id) VALUES (?,?)",
            [(f, ids[i["lemma"]]) for i in items for f in i.get("forms", [])])
        conn.executemany(
            "INSERT INTO occurrences(entry_id,source,sentence,created_at) VALUES (?,?,?,?)",
            [(ids[i["lemma"]], source, i["sentence"], ts)
             for i in items if i["state"] == "new" and i.get("sentence")])


def set_state(conn, entry_id, state) -> None:
    if state not in ("new", "known", "ignored"):
        raise ValueError(f"set_state cannot set {state!r}; use review.start_learning")
    with conn:
        conn.execute("UPDATE entries SET state=?, due=NULL, updated_at=? WHERE id=?",
                     (state, now_iso(), entry_id))


def update_meaning(conn, entry_id, meaning, note="") -> None:
    with conn:
        conn.execute("UPDATE entries SET meaning=?, note=?, updated_at=? WHERE id=?",
                     (meaning, note, now_iso(), entry_id))


def add_occurrence(conn, entry_id, source, sentence, translation="", created_at=None) -> None:
    with conn:
        conn.execute("INSERT INTO occurrences(entry_id,source,sentence,created_at,translation) VALUES (?,?,?,?,?)",
                     (entry_id, source, sentence, created_at or now_iso(), translation))


def set_sentence_translation(conn, entry_id, source, sentence, translation) -> None:
    """Attach a translation to the entry's occurrence of `sentence` (adding the occurrence if missing)."""
    r = conn.execute("SELECT id FROM occurrences WHERE entry_id=? AND sentence=? ORDER BY id DESC LIMIT 1",
                     (entry_id, sentence)).fetchone()
    if r is None:
        add_occurrence(conn, entry_id, source, sentence, translation)
        return
    with conn:
        conn.execute("UPDATE occurrences SET translation=? WHERE id=?", (translation, r[0]))


def latest_sentence(conn, entry_id):
    r = conn.execute("SELECT sentence, source, translation FROM occurrences WHERE entry_id=? ORDER BY id DESC LIMIT 1",
                     (entry_id,)).fetchone()
    return dict(r) if r else None


def add_phrase(conn, lemmas, state, meaning="", note="", display="") -> int:
    """`text` holds the lemmas, for matching; display: how the phrase is written (the chips are down).
    The first spelling given stays."""
    words = [w.lower() for w in lemmas if w.strip()]
    pid = create_entry(conn, "phrase", " ".join(words), state, meaning=meaning, note=note)
    ids = word_ids(conn, set(words))
    with conn:
        conn.execute("UPDATE entries SET display=? WHERE id=? AND display=''", (display.strip(), pid))
        conn.executemany("INSERT OR IGNORE INTO entry_words(phrase_id, word_id) VALUES (?,?)",
                         [(pid, w) for w in ids.values()])
    return pid


def add_sense(conn, lemma, state, meaning="", note="") -> int:
    lemma = lemma.lower()
    parent = create_entry(conn, "word", lemma, "known")
    nums = [int(r[0].rsplit("#", 1)[1]) for r in conn.execute(
        "SELECT text FROM entries WHERE type='sense' AND parent_id=?", (parent,))]
    n = max(nums, default=0)
    return create_entry(conn, "sense", f"{lemma}#{n + 1}", state, parent_id=parent,
                        meaning=meaning, note=note)


def senses_of(conn, word_id):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM entries WHERE type='sense' AND parent_id=? ORDER BY id", (word_id,))]


def phrases_of_word(conn, word_id):
    return [dict(r) for r in conn.execute(
        "SELECT e.* FROM entries e JOIN entry_words w ON e.id=w.phrase_id WHERE w.word_id=? ORDER BY e.id",
        (word_id,))]


def active_phrases(conn):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM entries WHERE type='phrase' AND state IN ('new','learning') ORDER BY id")]


def all_phrases(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM entries WHERE type='phrase' ORDER BY id")]


FILLERS = frozenset("a an the one someone somebody something sb sth one's someone's somebody's "
                    "my your his her its our their".split())


def phrase_key(words) -> str:
    """Phrases that differ only in articles and placeholders are the same: (the) chips are down."""
    return " ".join([w for w in words if w not in FILLERS]) or " ".join(words)


def similar_phrases(conn, words, exclude=(), phrases=None) -> list[dict]:
    """Saved phrases that contain `words` side by side, or are contained in them, once articles and placeholders are
    left out (put together ~ put together a team). The shorter one needs two words; words in between don't count."""
    key = phrase_key(words).split()
    out = []
    for p in all_phrases(conn) if phrases is None else phrases:
        other = phrase_key(p["text"].split()).split()
        short, long_ = sorted((key, other), key=len)
        if p["id"] not in exclude and len(short) >= 2 and any(
                long_[i:i + len(short)] == short for i in range(len(long_) - len(short) + 1)):
            out.append(p)
    return out


def all_senses(conn) -> list[tuple[str, str]]:
    """(word, meaning) of every saved sense."""
    return [tuple(r) for r in conn.execute("SELECT w.text, s.meaning FROM entries s JOIN entries w ON w.id=s.parent_id"
                                           " WHERE s.type='sense' ORDER BY s.id")]


def display_text(conn, entry) -> str:
    if entry["type"] == "sense":
        parent = get_entry(conn, entry["parent_id"])
        return parent["text"] if parent else entry["text"].split("#")[0]
    return entry["display"] or entry["text"]


def delete_entry(conn, entry_id) -> None:
    children = [r[0] for r in conn.execute(
        "SELECT id FROM entries WHERE type='sense' AND parent_id=?", (entry_id,))]
    with conn:
        for eid in [entry_id, *children]:
            conn.execute("DELETE FROM entries WHERE id=?", (eid,))
            conn.execute("DELETE FROM forms WHERE entry_id=?", (eid,))
            conn.execute("DELETE FROM entry_words WHERE phrase_id=? OR word_id=?", (eid, eid))
            conn.execute("DELETE FROM occurrences WHERE entry_id=?", (eid,))
            conn.execute("DELETE FROM review_log WHERE entry_id=?", (eid,))


def _tz(tz_minutes: int) -> str:
    return f"{int(tz_minutes):+d} minutes"


def _filters(q="", type_=None, state=None, date_from="", date_to="", source="", tz_minutes=0):
    sql, params = " WHERE 1=1", []
    if q:
        sql += " AND (text LIKE ? OR display LIKE ?)"
        params += [q.lower() + "%"] * 2
    if type_:
        sql += " AND type=?"
        params.append(type_)
    if state:
        sql += " AND state=?"
        params.append(state)
    if date_from:
        sql += " AND date(created_at, ?) >= ?"
        params += [_tz(tz_minutes), date_from]
    if date_to:
        sql += " AND date(created_at, ?) <= ?"
        params += [_tz(tz_minutes), date_to]
    if source:
        sql += " AND id IN (SELECT entry_id FROM occurrences WHERE source=?)"
        params.append(source)
    return sql, params


def search(conn, q="", type_=None, state=None, limit=50, offset=0,
           date_from="", date_to="", source="", tz_minutes=0):
    """Entries newest-added first. Dates are local days (`tz_minutes` = offset from UTC)."""
    where, params = _filters(q, type_, state, date_from, date_to, source, tz_minutes)
    sql = ("SELECT *, date(created_at, ?) AS day FROM entries" + where
           + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?")
    rows = [dict(r) for r in conn.execute(sql, [_tz(tz_minutes), *params, limit, offset])]
    for e in rows:
        e["display"] = display_text(conn, e)
        occ = latest_sentence(conn, e["id"])
        e["example"] = occ["sentence"] if occ else ""
        e["source"] = occ["source"] if occ else ""
    return rows


def day_counts(conn, q="", type_=None, state=None, date_from="", date_to="", source="", tz_minutes=0) -> dict:
    where, params = _filters(q, type_, state, date_from, date_to, source, tz_minutes)
    sql = "SELECT date(created_at, ?) AS day, COUNT(*) AS n FROM entries" + where + " GROUP BY day"
    return {r["day"]: r["n"] for r in conn.execute(sql, [_tz(tz_minutes), *params])}


def stats(conn) -> dict:
    out = {}
    for r in conn.execute("SELECT type, state, COUNT(*) AS n FROM entries GROUP BY type, state"):
        out.setdefault(r["type"], {})[r["state"]] = r["n"]
    return out


def missing_meanings(conn, exclude_words=()):
    """exclude_words: lemmas that an article's own prep step will explain."""
    rows = conn.execute(
        "SELECT * FROM entries WHERE state IN ('new','learning') AND meaning='' ORDER BY id").fetchall()
    out, skip = [], set(exclude_words)
    for r in rows:
        e = dict(r)
        if e["type"] == "word" and e["text"] in skip:
            continue
        occ = latest_sentence(conn, e["id"])
        out.append({"id": e["id"], "type": e["type"], "text": display_text(conn, e),
                    "sentence": occ["sentence"] if occ else ""})
    return out
