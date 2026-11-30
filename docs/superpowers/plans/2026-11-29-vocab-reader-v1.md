# English Reading Vocabulary Assistant v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local web app + Claude Code `/prep` command that finds unknown words in an article before reading, teaches them, shows the article annotated, and schedules FSRS reviews over a lifelong vocabulary DB.

**Architecture:** Python package `app/` with focused modules (db, vocab repo, review/FSRS, dictionary, text processing, extraction, article folder store, prep validation, workflow orchestration, CLI, FastAPI server) plus a vanilla-JS static frontend. Articles live as folders under `reading/<slug>/` (JSON files), the vocabulary lives in SQLite `data/vocab.db`. Claude never writes the DB: it writes JSON files that the CLI validates and imports.

**Tech Stack:** Python 3.13, FastAPI, SQLite, spaCy `en_core_web_sm`, PyMuPDF + pymupdf4llm (layout boxes), python-docx, fsrs 6.x, ECDICT, pytest.

Spec: `docs/design.md`.

## Global Constraints

- Python venv at `.venv`; run everything with `.venv/Scripts/python` (Windows, Git Bash).
- Pinned versions: fastapi==0.165.0, uvicorn==0.55.0, python-multipart==0.0.34, pymupdf==2.2, pymupdf4llm==2.2, python-docx==1.2.0, spacy==3.8.18, fsrs==6.3.4, pytest==9.2.0, httpx==0.29.0.
- SQLite: integer autoincrement primary keys, **no foreign-key constraints**; code cleans up dependent rows.
- States: `new | learning | known | ignored`. Types: `word | phrase | sense`.
- FSRS: `Scheduler(learning_steps=(), relearning_steps=())`; ratings used: 1 Again (忘了), 2 Hard (模糊), 3 Good (记得).
- Graduation: after a review, if `card.due - now > 30 days` → state `known`, `due = NULL`.
- Daily review cap: 50, most overdue first.
- All timestamps: UTC ISO strings via `app.db.now_iso()` (`timespec="seconds"`), so string comparison == time comparison.
- UI text in Chinese. Explanations by Claude in Chinese.
- Server binds 127.0.0.1:8765.
- Paper-common ignore list: `fig figure table et al eq eqs cf vs etc ie eg viz ibid appendix`.

## File Structure

```
requirements.txt, pytest.ini, .gitignore, README.md
app/__init__.py
app/config.py        Settings (paths), constants
app/db.py            connect(), schema, now_iso()
app/vocab.py         entry repository (CRUD, bulk insert, phrases, senses, search, stats)
app/review.py        FSRS: start_learning, rate, due_entries, apply_encounters
app/dictionary.py    ECDICT build() + Dictionary lookup
app/textproc.py      spaCy analyze() + build_candidates()
app/extract.py       file → paragraphs (txt/md/docx/pdf/image), references detection
app/articles.py      ArticleStore: article folders + JSON files + stage
app/prep_import.py   validate prep.json
app/workflow.py      orchestration used by CLI and server
app/cli.py           status / ocr-done / import / meanings / serve
app/server.py        FastAPI JSON API + static pages
app/static/          index.html article.html review.html vocab.html app.css common.js index.js article.js review.js vocab.js
scripts/build_ecdict.py
.claude/commands/prep.md
tests/conftest.py + tests/test_*.py
```

Article folder `reading/<slug>/`: `meta.json` (slug, title, source_file, stage, created_at, finished), `original.<ext>`, `pages/page-N.png`, `figures/*.png`, `doc.json` ({paragraphs, refs_start}), `sentences.json`, `tokens.json`, `candidates.json`, `selection.json`, `prep_input.md`, `prep.json` (Claude), `prep_clean.json`, `study_state.json`, `local_senses.json`, `clicked.json`, `ocr.md` (Claude).

Stages: `new` → (`needs_ocr` →) `select` → `needs_prep` → `study`.

Paragraph dict: `{"id": int, "kind": "text|heading|caption|figure|table|formula", "text": str, "page": int|None, "image": str|None}` (image is a path relative to the article folder).
Sentence dict: `{"id": int, "para": int, "text": str}`.
Token dict (alphabetic tokens only): `{"s": start, "e": end, "l": lemma_lower, "n": sentence_id, "p": 0|1 probable proper noun}`; `tokens.json` maps `str(para_id)` → list.

---

### Task 1: Project scaffold, config, DB schema

**Files:**
- Create: `requirements.txt`, `pytest.ini`, `.gitignore`, `app/__init__.py`, `app/config.py`, `app/db.py`, `tests/conftest.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Produces: `Settings(root: Path)` with `.data_dir .db_path .ecdict_path .reading_dir`; constants `DAILY_REVIEW_LIMIT=50`, `GRADUATE_DAYS=30`, `PAPER_IGNORE`; `connect(path) -> sqlite3.Connection` (row_factory=Row, schema created); `now_iso(dt=None) -> str`. Fixtures `conn` (in-memory) and `store` (ArticleStore in tmp; defined in Task 6, add fixture then).

- [ ] **Step 1: Init repo and files**

```bash
cd F:/ai/pdf-English-learning && git init
```

`requirements.txt`:
```
fastapi==0.165.0
uvicorn==0.55.0
python-multipart==0.0.34
pymupdf==2.2
pymupdf4llm==2.2
python-docx==1.2.0
spacy==3.8.18
fsrs==6.3.4
pytest==9.2.0
httpx==0.29.0
```

`pytest.ini`:
```ini
[pytest]
testpaths = tests
pythonpath = .
```

`.gitignore`:
```
.venv/
data/
reading/
__pycache__/
.pytest_cache/
```

`app/__init__.py`: empty file.

`app/config.py`:
```python
import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DAILY_REVIEW_LIMIT = 50
GRADUATE_DAYS = 30
PAPER_IGNORE = frozenset(
    "fig figure table et al eq eqs cf vs etc ie eg viz ibid appendix".split()
)


def _default_root() -> Path:
    return Path(os.environ.get("VOCAB_HOME") or PROJECT_ROOT)


@dataclass(frozen=True)
class Settings:
    root: Path = field(default_factory=_default_root)

    @property
    def data_dir(self) -> Path:
        return Path(self.root) / "data"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vocab.db"

    @property
    def ecdict_path(self) -> Path:
        return self.data_dir / "ecdict.db"

    @property
    def reading_dir(self) -> Path:
        return Path(self.root) / "reading"
```

- [ ] **Step 2: Write the failing test** `tests/test_db.py`

```python
from datetime import datetime, timezone

from app.db import connect, now_iso


def test_connect_creates_tables(tmp_path):
    conn = connect(tmp_path / "sub" / "v.db")
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"entries", "forms", "entry_words", "occurrences", "review_log"} <= names
    conn.close()


def test_unique_entry_key(conn):
    ts = now_iso()
    sql = "INSERT OR IGNORE INTO entries(type,text,parent_id,state,created_at,updated_at) VALUES ('word','run',0,'known',?,?)"
    conn.execute(sql, (ts, ts))
    conn.execute(sql, (ts, ts))
    assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 1


def test_now_iso_is_utc_seconds():
    s = now_iso(datetime(2026, 1, 2, 3, 4, 5, 999, tzinfo=timezone.utc))
    assert s == "2026-01-02T03:04:05+00:00"
```

`tests/conftest.py`:
```python
import pytest

from app.db import connect


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()
```

- [ ] **Step 3: Run to verify failure**

Run: `.venv/Scripts/python -m pytest tests/test_db.py -v`
Expected: FAIL (`ModuleNotFoundError: app.db`)

- [ ] **Step 4: Implement** `app/db.py`

```python
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL,
  text TEXT NOT NULL,
  parent_id INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL,
  meaning TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  fsrs_card TEXT,
  due TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_entries_key ON entries(type, text, parent_id);
CREATE INDEX IF NOT EXISTS ix_entries_due ON entries(state, due);
CREATE TABLE IF NOT EXISTS forms (
  form TEXT NOT NULL, entry_id INTEGER NOT NULL, PRIMARY KEY (form, entry_id)
);
CREATE TABLE IF NOT EXISTS entry_words (
  phrase_id INTEGER NOT NULL, word_id INTEGER NOT NULL, PRIMARY KEY (phrase_id, word_id)
);
CREATE INDEX IF NOT EXISTS ix_entry_words_word ON entry_words(word_id);
CREATE TABLE IF NOT EXISTS occurrences (
  id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL, source TEXT NOT NULL,
  sentence TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_occ_entry ON occurrences(entry_id);
CREATE TABLE IF NOT EXISTS review_log (
  id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL, rating INTEGER NOT NULL,
  kind TEXT NOT NULL, reviewed_at TEXT NOT NULL
);
"""


def now_iso(dt: datetime | None = None) -> str:
    dt = dt or datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def connect(path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn
```

- [ ] **Step 5: Run tests** — `.venv/Scripts/python -m pytest tests/test_db.py -v` → 3 PASS

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "feat: project scaffold, config and SQLite schema"
```

---

### Task 2: Vocabulary repository

**Files:**
- Create: `app/vocab.py`
- Test: `tests/test_vocab.py`

**Interfaces:**
- Consumes: `app.db.now_iso`
- Produces (all take `conn` first; mutators commit):
  - `known_lemmas(conn) -> set[str]` (all `word` entries, any state)
  - `find(conn, type_, text, parent_id=0) -> dict|None`; `get_entry(conn, id) -> dict|None`
  - `create_entry(conn, type_, text, state, parent_id=0, meaning="", note="") -> int` (insert-if-missing; existing untouched)
  - `insert_words(conn, items: list[dict], source: str) -> None`, item = `{"lemma","state","forms":[str],"sentence":str}`; occurrence recorded only for `state=="new"`
  - `word_rows(conn, lemmas) -> dict[str, dict]`; `word_ids(conn, lemmas) -> dict[str,int]`
  - `set_state(conn, id, state)` for `new|known|ignored` (clears due); raises ValueError for others
  - `update_meaning(conn, id, meaning, note="")`
  - `add_occurrence(conn, id, source, sentence)`; `latest_sentence(conn, id) -> {"sentence","source"}|None`
  - `add_phrase(conn, lemmas: list[str], state, meaning="", note="") -> int` (text = lemmas joined by space; links existing word entries)
  - `add_sense(conn, lemma, state, meaning="", note="") -> int` (parent word created as `known` if missing; text `"{lemma}#{n}"`)
  - `senses_of(conn, word_id) -> list[dict]`; `phrases_of_word(conn, word_id) -> list[dict]`; `active_phrases(conn) -> list[dict]` (phrase, state new/learning)
  - `display_text(conn, entry) -> str` (sense → parent word text)
  - `delete_entry(conn, id)` (also child senses, forms, links, occurrences, logs)
  - `search(conn, q="", type_=None, state=None, limit=50, offset=0) -> list[dict]` (each has `display`)
  - `stats(conn) -> dict[type, dict[state, int]]`
  - `missing_meanings(conn) -> list[{"id","type","text","sentence"}]` (new/learning with empty meaning)

- [ ] **Step 1: Write the failing test** `tests/test_vocab.py`

```python
from app import vocab


def test_insert_words_and_known(conn):
    vocab.insert_words(conn, [
        {"lemma": "run", "state": "known", "forms": ["ran", "running"], "sentence": "He ran."},
        {"lemma": "mitigate", "state": "new", "forms": ["mitigates"], "sentence": "It mitigates risk."},
    ], source="Paper A")
    assert vocab.known_lemmas(conn) == {"run", "mitigate"}
    m = vocab.find(conn, "word", "mitigate")
    assert m["state"] == "new"
    assert vocab.latest_sentence(conn, m["id"]) == {"sentence": "It mitigates risk.", "source": "Paper A"}
    r = vocab.find(conn, "word", "run")
    assert vocab.latest_sentence(conn, r["id"]) is None
    forms = {x[0] for x in conn.execute("SELECT form FROM forms WHERE entry_id=?", (r["id"],))}
    assert forms == {"ran", "running"}


def test_insert_words_does_not_overwrite(conn):
    vocab.insert_words(conn, [{"lemma": "run", "state": "known", "forms": [], "sentence": ""}], "A")
    vocab.insert_words(conn, [{"lemma": "run", "state": "new", "forms": [], "sentence": "x"}], "B")
    assert vocab.find(conn, "word", "run")["state"] == "known"


def test_set_state_and_meaning(conn):
    i = vocab.create_entry(conn, "word", "novel", "known")
    vocab.set_state(conn, i, "ignored")
    vocab.update_meaning(conn, i, "小说", "n.")
    e = vocab.get_entry(conn, i)
    assert (e["state"], e["meaning"], e["note"]) == ("ignored", "小说", "n.")
    try:
        vocab.set_state(conn, i, "learning")
        assert False, "learning must go through review.start_learning"
    except ValueError:
        pass


def test_phrase_links_words(conn):
    w = vocab.create_entry(conn, "word", "account", "known")
    p = vocab.add_phrase(conn, ["Take", "into", "account"], "new", "考虑")
    assert vocab.get_entry(conn, p)["text"] == "take into account"
    assert [x["id"] for x in vocab.phrases_of_word(conn, w)] == [p]
    assert [x["id"] for x in vocab.active_phrases(conn)] == [p]
    assert vocab.add_phrase(conn, ["take", "into", "account"], "new") == p


def test_senses(conn):
    s1 = vocab.add_sense(conn, "novel", "new", "新颖的")
    s2 = vocab.add_sense(conn, "novel", "new", "长篇的")
    parent = vocab.find(conn, "word", "novel")
    assert parent["state"] == "known"
    assert [s["id"] for s in vocab.senses_of(conn, parent["id"])] == [s1, s2]
    assert vocab.display_text(conn, vocab.get_entry(conn, s1)) == "novel"


def test_delete_entry_cleans_up(conn):
    w = vocab.create_entry(conn, "word", "account", "known")
    p = vocab.add_phrase(conn, ["account", "for"], "new")
    s = vocab.add_sense(conn, "account", "new", "账户")
    vocab.add_occurrence(conn, w, "A", "sent")
    vocab.delete_entry(conn, w)
    assert vocab.get_entry(conn, w) is None
    assert vocab.get_entry(conn, s) is None
    assert vocab.get_entry(conn, p) is not None
    assert conn.execute("SELECT COUNT(*) FROM entry_words").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM occurrences").fetchone()[0] == 0


def test_search_stats_missing(conn):
    vocab.create_entry(conn, "word", "apple", "known")
    vocab.create_entry(conn, "word", "apply", "new")
    b = vocab.create_entry(conn, "word", "banana", "new", meaning="香蕉")
    assert {e["text"] for e in vocab.search(conn, q="app")} == {"apple", "apply"}
    assert [e["text"] for e in vocab.search(conn, state="new", q="ban")] == ["banana"]
    assert vocab.stats(conn) == {"word": {"known": 1, "new": 2}}
    missing = vocab.missing_meanings(conn)
    assert [m["text"] for m in missing] == ["apply"]
    assert b not in [m["id"] for m in missing]
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_vocab.py -v` → FAIL (no module)

- [ ] **Step 3: Implement** `app/vocab.py`

```python
from .db import now_iso

STATES = ("new", "learning", "known", "ignored")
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


def add_occurrence(conn, entry_id, source, sentence) -> None:
    with conn:
        conn.execute("INSERT INTO occurrences(entry_id,source,sentence,created_at) VALUES (?,?,?,?)",
                     (entry_id, source, sentence, now_iso()))


def latest_sentence(conn, entry_id):
    r = conn.execute("SELECT sentence, source FROM occurrences WHERE entry_id=? ORDER BY id DESC LIMIT 1",
                     (entry_id,)).fetchone()
    return dict(r) if r else None


def add_phrase(conn, lemmas, state, meaning="", note="") -> int:
    words = [w.lower() for w in lemmas if w.strip()]
    pid = create_entry(conn, "phrase", " ".join(words), state, meaning=meaning, note=note)
    ids = word_ids(conn, set(words))
    with conn:
        conn.executemany("INSERT OR IGNORE INTO entry_words(phrase_id, word_id) VALUES (?,?)",
                         [(pid, w) for w in ids.values()])
    return pid


def add_sense(conn, lemma, state, meaning="", note="") -> int:
    lemma = lemma.lower()
    parent = create_entry(conn, "word", lemma, "known")
    n = conn.execute("SELECT COUNT(*) FROM entries WHERE type='sense' AND parent_id=?",
                     (parent,)).fetchone()[0]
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


def display_text(conn, entry) -> str:
    if entry["type"] == "sense":
        parent = get_entry(conn, entry["parent_id"])
        return parent["text"] if parent else entry["text"].split("#")[0]
    return entry["text"]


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


def search(conn, q="", type_=None, state=None, limit=50, offset=0):
    sql, params = "SELECT * FROM entries WHERE 1=1", []
    if q:
        sql += " AND text LIKE ?"
        params.append(q.lower() + "%")
    if type_:
        sql += " AND type=?"
        params.append(type_)
    if state:
        sql += " AND state=?"
        params.append(state)
    sql += " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?"
    params += [limit, offset]
    rows = [dict(r) for r in conn.execute(sql, params)]
    for e in rows:
        e["display"] = display_text(conn, e)
    return rows


def stats(conn) -> dict:
    out = {}
    for r in conn.execute("SELECT type, state, COUNT(*) AS n FROM entries GROUP BY type, state"):
        out.setdefault(r["type"], {})[r["state"]] = r["n"]
    return out


def missing_meanings(conn):
    rows = conn.execute(
        "SELECT * FROM entries WHERE state IN ('new','learning') AND meaning='' ORDER BY id").fetchall()
    out = []
    for r in rows:
        e = dict(r)
        occ = latest_sentence(conn, e["id"])
        out.append({"id": e["id"], "type": e["type"], "text": display_text(conn, e),
                    "sentence": occ["sentence"] if occ else ""})
    return out
```

Note on `search(q="ban")` with sense entries: sense text is `"novel#1"`, so prefix search on the word also finds its senses — intended.

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_vocab.py -v` → all PASS
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: vocabulary repository"`

---

### Task 3: FSRS review module

**Files:**
- Create: `app/review.py`
- Test: `tests/test_review.py`

**Interfaces:**
- Consumes: `vocab.get_entry`, `vocab.create_entry`, `db.now_iso`, config constants
- Produces:
  - `AGAIN, HARD, GOOD = 1, 2, 3`
  - `start_learning(conn, entry_id, rating=GOOD, now=None) -> dict` — if entry already `learning`: no-op returning `{"id","state","due"}`; else fresh card + first review with `rating`, kind `"study"`.
  - `rate(conn, entry_id, rating, kind="review", now=None) -> {"id","state","due"}` — entry must be `learning` (ValueError otherwise); graduates to `known` when interval > 30 days.
  - `due_entries(conn, limit=50, now=None) -> list[dict]`
  - `apply_encounters(conn, entry_ids, clicked, now=None) -> int` — for each `learning` id not reviewed in the last 12h: rate HARD if in `clicked` else GOOD, kind `"encounter"`; returns count.

- [ ] **Step 1: Write the failing test** `tests/test_review.py`

```python
from datetime import datetime, timedelta, timezone

import pytest

from app import review, vocab
from app.db import now_iso

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _due(conn, i):
    return datetime.fromisoformat(vocab.get_entry(conn, i)["due"])


def test_start_learning_good_and_again(conn):
    a = vocab.create_entry(conn, "word", "alpha", "new")
    b = vocab.create_entry(conn, "word", "beta", "known")
    review.start_learning(conn, a, now=T0)
    review.start_learning(conn, b, rating=review.AGAIN, now=T0)
    assert vocab.get_entry(conn, a)["state"] == "learning"
    assert _due(conn, a) - T0 == timedelta(days=2)
    assert _due(conn, b) - T0 == timedelta(days=1)
    before = vocab.get_entry(conn, a)["due"]
    review.start_learning(conn, a, now=T0 + timedelta(hours=1))
    assert vocab.get_entry(conn, a)["due"] == before
    assert conn.execute("SELECT COUNT(*) FROM review_log").fetchone()[0] == 2


def test_rate_requires_learning(conn):
    a = vocab.create_entry(conn, "word", "alpha", "known")
    with pytest.raises(ValueError):
        review.rate(conn, a, review.GOOD, now=T0)


def test_graduates_after_long_interval(conn):
    a = vocab.create_entry(conn, "word", "alpha", "new")
    review.start_learning(conn, a, now=T0)
    now = T0
    for _ in range(15):
        e = vocab.get_entry(conn, a)
        if e["state"] == "known":
            break
        now = datetime.fromisoformat(e["due"])
        review.rate(conn, a, review.GOOD, now=now)
    e = vocab.get_entry(conn, a)
    assert e["state"] == "known" and e["due"] is None


def test_due_entries_order_and_limit(conn):
    ids = []
    for k, w in enumerate(["a1", "a2", "a3"]):
        i = vocab.create_entry(conn, "word", w, "new")
        review.start_learning(conn, i, now=T0 + timedelta(hours=k))
        ids.append(i)
    later = T0 + timedelta(days=5)
    assert [e["id"] for e in review.due_entries(conn, limit=2, now=later)] == ids[:2]
    assert review.due_entries(conn, now=T0) == []


def test_apply_encounters(conn):
    a = vocab.create_entry(conn, "word", "alpha", "new")
    b = vocab.create_entry(conn, "word", "beta", "new")
    c = vocab.create_entry(conn, "word", "gamma", "known")
    review.start_learning(conn, a, now=T0)
    review.start_learning(conn, b, now=T0)
    assert review.apply_encounters(conn, {a, b, c}, clicked={b}, now=T0 + timedelta(hours=1)) == 0
    n = review.apply_encounters(conn, {a, b, c}, clicked={b}, now=T0 + timedelta(days=1))
    assert n == 2
    kinds = conn.execute("SELECT entry_id, rating FROM review_log WHERE kind='encounter' ORDER BY entry_id").fetchall()
    assert [tuple(r) for r in kinds] == [(a, 3), (b, 2)]
```

- [ ] **Step 2: Run** → FAIL (no module)

- [ ] **Step 3: Implement** `app/review.py`

```python
from datetime import datetime, timedelta, timezone

from fsrs import Card, Rating, Scheduler

from . import vocab
from .config import DAILY_REVIEW_LIMIT, GRADUATE_DAYS
from .db import now_iso

AGAIN, HARD, GOOD = 1, 2, 3
SCHEDULER = Scheduler(learning_steps=(), relearning_steps=())


def _now(now):
    return now or datetime.now(timezone.utc)


def _apply(conn, entry, card, rating, kind, now) -> dict:
    card, _ = SCHEDULER.review_card(card, Rating(rating), review_datetime=now)
    graduated = card.due - now > timedelta(days=GRADUATE_DAYS)
    state = "known" if graduated else "learning"
    due = None if graduated else now_iso(card.due)
    ts = now_iso(now)
    with conn:
        conn.execute("UPDATE entries SET state=?, fsrs_card=?, due=?, updated_at=? WHERE id=?",
                     (state, card.to_json(), due, ts, entry["id"]))
        conn.execute("INSERT INTO review_log(entry_id,rating,kind,reviewed_at) VALUES (?,?,?,?)",
                     (entry["id"], rating, kind, ts))
    return {"id": entry["id"], "state": state, "due": due}


def start_learning(conn, entry_id, rating=GOOD, now=None) -> dict:
    now = _now(now)
    e = vocab.get_entry(conn, entry_id)
    if e is None:
        raise KeyError(entry_id)
    if e["state"] == "learning":
        return {"id": e["id"], "state": e["state"], "due": e["due"]}
    return _apply(conn, e, Card(due=now), rating, "study", now)


def rate(conn, entry_id, rating, kind="review", now=None) -> dict:
    now = _now(now)
    e = vocab.get_entry(conn, entry_id)
    if e is None:
        raise KeyError(entry_id)
    if e["state"] != "learning":
        raise ValueError(f"entry {entry_id} is {e['state']}, not learning")
    card = Card.from_json(e["fsrs_card"]) if e["fsrs_card"] else Card(due=now)
    return _apply(conn, e, card, rating, kind, now)


def due_entries(conn, limit=DAILY_REVIEW_LIMIT, now=None) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM entries WHERE state='learning' AND due <= ? ORDER BY due, id LIMIT ?",
        (now_iso(_now(now)), limit))]


def apply_encounters(conn, entry_ids, clicked, now=None) -> int:
    now = _now(now)
    cutoff = now_iso(now - timedelta(hours=12))
    n = 0
    for eid in sorted(entry_ids):
        e = vocab.get_entry(conn, eid)
        if not e or e["state"] != "learning":
            continue
        last = conn.execute("SELECT MAX(reviewed_at) FROM review_log WHERE entry_id=?", (eid,)).fetchone()[0]
        if last and last > cutoff:
            continue
        rate(conn, eid, HARD if eid in clicked else GOOD, kind="encounter", now=now)
        n += 1
    return n
```

`Card(due=now)` — verified: fsrs 6.3.4 `Card.__init__` accepts `due`.

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_review.py -v` → PASS. If `test_start_learning_good_and_again` intervals differ by fuzzing, confirm fuzz is off for < 2.5 day intervals (it is in fsrs 6); do not loosen the assertion without checking.
- [ ] **Step 5: Commit** — `git commit -am "feat: FSRS review scheduling" ` (use `git add -A` first)

---

### Task 4: ECDICT dictionary

**Files:**
- Create: `app/dictionary.py`, `scripts/build_ecdict.py`
- Test: `tests/test_dictionary.py`

**Interfaces:**
- Produces: `build(csv_path, db_path) -> int` (rows); `Dictionary(db_path)` with `lookup(word) -> dict|None` and `lookup_many(words) -> dict[str, dict]`; result dict `{"word","phonetic","translation","tags":[中文标签],"rank":int}` (rank = frq or bnc, 0 = unknown). Missing DB file → lookups return empty.

- [ ] **Step 1: Write the failing test** `tests/test_dictionary.py`

```python
from app.dictionary import Dictionary, build

CSV = '''word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio
mitigate,'mitigeit,,"vt. 减轻\\nvt. 缓和",,,,cet6 ielts gre,8000,7500,,,
Apple,'æpl,,n. 苹果,,,,zk gk,1500,0,,,
'''


def test_build_and_lookup(tmp_path):
    csv_path = tmp_path / "e.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    assert build(csv_path, tmp_path / "e.db") == 2
    d = Dictionary(tmp_path / "e.db")
    m = d.lookup("Mitigate")
    assert m["translation"] == "vt. 减轻\nvt. 缓和"
    assert m["tags"] == ["六级", "雅思", "GRE"]
    assert m["rank"] == 7500
    assert d.lookup("apple")["rank"] == 1500
    assert set(d.lookup_many(["apple", "nope"])) == {"apple"}


def test_missing_db(tmp_path):
    d = Dictionary(tmp_path / "none.db")
    assert d.lookup("x") is None and d.lookup_many(["x"]) == {}
```

- [ ] **Step 2: Run** → FAIL

- [ ] **Step 3: Implement** `app/dictionary.py`

```python
import csv
import sqlite3
from pathlib import Path

TAGS = {"zk": "中考", "gk": "高考", "cet4": "四级", "cet6": "六级", "ky": "考研",
        "ielts": "雅思", "toefl": "托福", "gre": "GRE"}


def _int(v) -> int:
    try:
        return int(v or 0)
    except ValueError:
        return 0


def build(csv_path, db_path) -> int:
    csv.field_size_limit(10 ** 8)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "DROP TABLE IF EXISTS dict;"
        "CREATE TABLE dict(word TEXT PRIMARY KEY, phonetic TEXT, translation TEXT,"
        " tag TEXT, bnc INTEGER, frq INTEGER);")
    with open(csv_path, encoding="utf-8", newline="") as f:
        rows = ((r["word"].strip().lower(), r.get("phonetic") or "",
                 (r.get("translation") or "").replace("\\n", "\n").strip(),
                 r.get("tag") or "", _int(r.get("bnc")), _int(r.get("frq")))
                for r in csv.DictReader(f) if (r.get("word") or "").strip())
        conn.executemany("INSERT OR IGNORE INTO dict VALUES (?,?,?,?,?,?)", rows)
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM dict").fetchone()[0]
    conn.close()
    return n


class Dictionary:
    def __init__(self, db_path):
        self.path = Path(db_path)
        self._conn = None

    def _c(self):
        if self._conn is None and self.path.exists():
            self._conn = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro",
                                         uri=True, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    @staticmethod
    def _fmt(r) -> dict:
        return {"word": r["word"], "phonetic": r["phonetic"] or "",
                "translation": r["translation"] or "",
                "tags": [TAGS[t] for t in (r["tag"] or "").split() if t in TAGS],
                "rank": r["frq"] or r["bnc"] or 0}

    def lookup_many(self, words) -> dict:
        c = self._c()
        if c is None:
            return {}
        words, out = list({w.lower() for w in words}), {}
        for i in range(0, len(words), 500):
            chunk = words[i:i + 500]
            q = "SELECT * FROM dict WHERE word IN (%s)" % ",".join("?" * len(chunk))
            out.update({r["word"]: self._fmt(r) for r in c.execute(q, chunk)})
        return out

    def lookup(self, word):
        return self.lookup_many([word]).get(word.lower())
```

`scripts/build_ecdict.py`:
```python
"""Download ECDICT (MIT, github.com/skywind3000/ECDICT) and build data/ecdict.db."""
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import Settings  # noqa: E402
from app.dictionary import build  # noqa: E402

URL = "https://raw.githubusercontent.com/skywind3000/ECDICT/master/ecdict.csv"


def main():
    s = Settings()
    csv_path = s.data_dir / "ecdict.csv"
    s.data_dir.mkdir(parents=True, exist_ok=True)
    if not csv_path.exists():
        print("downloading", URL)
        urllib.request.urlretrieve(URL, csv_path)
    print("rows:", build(csv_path, s.ecdict_path))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run tests** → PASS
- [ ] **Step 5: Build the real dictionary**: `.venv/Scripts/python scripts/build_ecdict.py` → prints `rows: ~770000`. If the raw URL 404s, check the ECDICT repo README for the current CSV location (it may be shipped as `ecdict.csv` in a release zip) and update `URL`.
- [ ] **Step 6: Commit** — `git add -A && git commit -m "feat: ECDICT offline dictionary"`

---

### Task 5: Text processing (lemmatize + candidates)

**Files:**
- Create: `app/textproc.py`
- Test: `tests/test_textproc.py`

**Interfaces:**
- Produces:
  - `analyze(paragraphs) -> (sentences: list[dict], tokens: dict[str, list[dict]])` — only paragraphs of kind text/heading/caption are analyzed; tokens are alphabetic only (any length); `p=1` when capitalized mid-sentence or ALL-CAPS (len≥2), never in headings.
  - `build_candidates(paragraphs, tokens, sentences, known: set, ignore: set, refs_start: int|None) -> {"words": [...], "proper": [...]}`; item `{"lemma","forms":[sorted lower surface forms],"count","sentence": first sentence id}`; skips lemmas of length < 2, known, ignored, and paragraphs with id ≥ refs_start. A lemma that appears at least once non-proper goes to `words`.

- [ ] **Step 1: Write the failing test** `tests/test_textproc.py`

```python
from app.textproc import analyze, build_candidates

PARAS = [
    {"id": 0, "kind": "heading", "text": "Deep Learning Models", "page": None, "image": None},
    {"id": 1, "kind": "text", "text": "The mice ran quickly. Then Smith studied NASA data.", "page": None, "image": None},
    {"id": 2, "kind": "figure", "text": "", "page": 1, "image": "x.png"},
    {"id": 3, "kind": "text", "text": "Smith J. Running mice.", "page": None, "image": None},
]


def test_analyze():
    sentences, tokens = analyze(PARAS)
    assert [s["para"] for s in sentences][:1] == [0]
    assert "2" not in tokens
    t1 = tokens["1"]
    lemmas = [t["l"] for t in t1]
    assert lemmas[:3] == ["the", "mouse", "run"]
    assert "study" in lemmas
    text = PARAS[1]["text"]
    mice = t1[1]
    assert text[mice["s"]:mice["e"]] == "mice"
    proper = {PARAS[1]["text"][t["s"]:t["e"]] for t in t1 if t["p"]}
    assert proper == {"Smith", "NASA"}
    assert all(t["p"] == 0 for t in tokens["0"])
    assert len({t["n"] for t in t1}) == 2


def test_build_candidates():
    sentences, tokens = analyze(PARAS)
    c = build_candidates(PARAS, tokens, sentences, known={"the", "then"}, ignore={"data"}, refs_start=3)
    words = {w["lemma"]: w for w in c["words"]}
    assert "the" not in words and "data" not in words
    assert words["mouse"]["forms"] == ["mice"] and words["mouse"]["count"] == 1
    assert {p["lemma"] for p in c["proper"]} == {"smith", "nasa"}
    assert "deep" in words  # heading words are never proper
```

- [ ] **Step 2: Run** → FAIL

- [ ] **Step 3: Implement** `app/textproc.py`

```python
from functools import lru_cache

import spacy

ANALYZED_KINDS = {"text", "heading", "caption"}


@lru_cache(maxsize=1)
def get_nlp():
    return spacy.load("en_core_web_sm", exclude=["ner"])


def analyze(paragraphs):
    nlp = get_nlp()
    sentences, tokens = [], {}
    targets = [p for p in paragraphs if p["kind"] in ANALYZED_KINDS and p["text"].strip()]
    for para, doc in zip(targets, nlp.pipe([p["text"] for p in targets])):
        toks = []
        for sent in doc.sents:
            sid = len(sentences)
            sentences.append({"id": sid, "para": para["id"], "text": sent.text.strip()})
            for t in sent:
                if not t.is_alpha:
                    continue
                proper = para["kind"] != "heading" and (
                    (t.text[0].isupper() and not t.is_sent_start)
                    or (len(t.text) >= 2 and t.text.isupper()))
                toks.append({"s": t.idx, "e": t.idx + len(t.text), "l": t.lemma_.lower(),
                             "n": sid, "p": int(proper)})
        tokens[str(para["id"])] = toks
    return sentences, tokens


def build_candidates(paragraphs, tokens, sentences, known, ignore, refs_start):
    stats = {}
    for p in paragraphs:
        if refs_start is not None and p["id"] >= refs_start:
            continue
        for t in tokens.get(str(p["id"]), []):
            lemma = t["l"]
            if len(lemma) < 2 or not lemma.isalpha() or lemma in known or lemma in ignore:
                continue
            s = stats.setdefault(lemma, {"lemma": lemma, "forms": set(), "count": 0,
                                         "sentence": t["n"], "proper": True})
            s["forms"].add(p["text"][t["s"]:t["e"]].lower())
            s["count"] += 1
            if not t["p"]:
                s["proper"] = False
    words, proper = [], []
    for s in stats.values():
        item = {"lemma": s["lemma"], "forms": sorted(s["forms"]), "count": s["count"],
                "sentence": s["sentence"]}
        (proper if s["proper"] else words).append(item)
    return {"words": words, "proper": proper}
```

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_textproc.py -v` → PASS. If spaCy lemmatizes a test word differently (model version drift), print `analyze(PARAS)` and adjust only the test's expected lemma, not the logic.
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: lemmatization and candidate extraction"`

---

### Task 6: File extraction + article store

**Files:**
- Create: `app/extract.py`, `app/articles.py`
- Modify: `tests/conftest.py` (add `store` fixture)
- Test: `tests/test_extract.py`, `tests/test_articles.py`

**Interfaces:**
- Produces:
  - `extract.SUPPORTED: set[str]` of extensions
  - `extract.extract(path: Path, out_dir: Path) -> (paragraphs, needs_ocr: bool)` — PDFs always render `out_dir/pages/page-N.png`; figures/tables/formulas cropped to `out_dir/figures/`; scanned PDF (avg < 50 text chars/page) or image → `([], True)`; image copied to `out_dir/pages/page-1<ext>`.
  - `extract.paragraphs_from_markdown(md: str) -> paragraphs`
  - `extract.find_references_start(paragraphs) -> int|None`
  - `ArticleStore(root)`: `create(filename, data: bytes) -> slug`, `path(slug) -> Path` (ValueError on bad slug), `exists(slug)`, `meta(slug)`, `update_meta(slug, **kw)`, `set_stage(slug, stage)`, `list() -> list[meta]` newest first, `read_json(slug, name, default=None)`, `write_json(slug, name, obj)`, `delete(slug)`.

- [ ] **Step 1: Write failing tests** `tests/test_extract.py`

```python
import docx
import pymupdf

from app.extract import extract, find_references_start, paragraphs_from_markdown

LONG = ("Deep learning models mitigate overfitting when regularization is applied "
        "to the training data in many different settings. ") * 4


def test_markdown():
    md = "# Title\n\nFirst *para* with [a link](http://x).\nsecond line.\n\n| a | b |\n|---|---|\n\nFigure 1: A plot.\n\n## References\n\n[1] Smith."
    ps = paragraphs_from_markdown(md)
    assert [p["kind"] for p in ps] == ["heading", "text", "table", "caption", "heading", "text"]
    assert ps[1]["text"] == "First para with a link. second line."
    assert [p["id"] for p in ps] == list(range(6))
    assert find_references_start(ps) == 4


def test_txt_without_blank_lines(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("Line one here.\nLine two here.\n", encoding="utf-8")
    ps, ocr = extract(f, tmp_path / "out")
    assert not ocr and [p["text"] for p in ps] == ["Line one here.", "Line two here."]


def test_docx(tmp_path):
    d = docx.Document()
    d.add_heading("My Title", 1)
    d.add_paragraph("Hello world paragraph.")
    d.add_table(rows=1, cols=2)
    d.add_paragraph("After table.")
    f = tmp_path / "a.docx"
    d.save(f)
    ps, ocr = extract(f, tmp_path / "out")
    assert [p["kind"] for p in ps] == ["heading", "text", "table", "text"]


def _make_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 40, 545, 70), "A Study of Things", fontsize=18)
    page.insert_textbox(pymupdf.Rect(50, 80, 545, 200), LONG, fontsize=10)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 120), False)
    pix.clear_with(180)
    page.insert_image(pymupdf.Rect(100, 210, 400, 400), pixmap=pix)
    page.insert_textbox(pymupdf.Rect(50, 410, 545, 430), "Figure 2: A gray box.", fontsize=9)
    page.insert_textbox(pymupdf.Rect(50, 440, 545, 560), LONG, fontsize=10)
    page.insert_textbox(pymupdf.Rect(50, 600, 545, 700), "References\n[1] Smith J. et al. Journal 2020.", fontsize=10)
    doc.save(path)


def test_pdf(tmp_path):
    f = tmp_path / "p.pdf"
    _make_pdf(f)
    out = tmp_path / "out"
    ps, ocr = extract(f, out)
    assert not ocr
    assert (out / "pages" / "page-1.png").exists()
    kinds = [p["kind"] for p in ps]
    assert "figure" in kinds and "caption" in kinds
    fig = next(p for p in ps if p["kind"] == "figure")
    assert (out / fig["image"]).exists() and fig["page"] == 1
    assert any("mitigate" in p["text"] for p in ps)
    r = find_references_start(ps)
    assert r is not None and all("mitigate" not in p["text"] for p in ps[r:])


def test_scanned_pdf_and_image(tmp_path):
    doc = pymupdf.open()
    page = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    f = tmp_path / "s.pdf"
    doc.save(f)
    ps, ocr = extract(f, tmp_path / "o1")
    assert ps == [] and ocr and (tmp_path / "o1" / "pages" / "page-1.png").exists()
    img = tmp_path / "x.png"
    pix.save(img)
    ps, ocr = extract(img, tmp_path / "o2")
    assert ocr and (tmp_path / "o2" / "pages" / "page-1.png").exists()
```

`tests/test_articles.py`:
```python
import pytest


def test_store_lifecycle(store):
    slug = store.create("我的 Paper (v2).pdf", b"%PDF")
    assert slug.endswith("-paper-v2")
    m = store.meta(slug)
    assert m["title"] == "我的 Paper (v2)" and m["stage"] == "new" and m["source_file"] == "original.pdf"
    assert (store.path(slug) / "original.pdf").read_bytes() == b"%PDF"
    store.set_stage(slug, "select")
    store.write_json(slug, "x.json", {"a": "中"})
    assert store.read_json(slug, "x.json") == {"a": "中"}
    assert store.read_json(slug, "missing.json", default=[]) == []
    slug2 = store.create("我的 Paper (v2).pdf", b"x")
    assert slug2 != slug
    assert [m["slug"] for m in store.list()][0] in {slug, slug2}
    store.delete(slug)
    assert not store.exists(slug)
    with pytest.raises(ValueError):
        store.path("../etc")
```

Add to `tests/conftest.py`:
```python
from app.articles import ArticleStore


@pytest.fixture
def store(tmp_path):
    return ArticleStore(tmp_path / "reading")
```

- [ ] **Step 2: Run** both test files → FAIL

- [ ] **Step 3: Implement** `app/articles.py`

```python
import json
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from .db import now_iso

_SLUG = re.compile(r"^[a-z0-9-]+$")


class ArticleStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, slug) -> Path:
        if not _SLUG.match(slug or ""):
            raise ValueError(f"bad slug: {slug!r}")
        return self.root / slug

    def exists(self, slug) -> bool:
        try:
            return (self.path(slug) / "meta.json").exists()
        except ValueError:
            return False

    def create(self, filename, data: bytes) -> str:
        p = Path(filename)
        ext = p.suffix.lower()
        base = re.sub(r"[^A-Za-z0-9]+", "-", p.stem).strip("-").lower()[:40] or "article"
        slug = f"{datetime.now():%Y%m%d}-{base}"
        if (self.root / slug).exists():
            slug += "-" + uuid.uuid4().hex[:4]
        d = self.root / slug
        d.mkdir(parents=True)
        (d / f"original{ext}").write_bytes(data)
        self.write_json(slug, "meta.json", {
            "slug": slug, "title": p.stem, "source_file": f"original{ext}",
            "stage": "new", "created_at": now_iso(), "finished": False})
        return slug

    def read_json(self, slug, name, default=None):
        f = self.path(slug) / name
        if not f.exists():
            return default
        return json.loads(f.read_text(encoding="utf-8"))

    def write_json(self, slug, name, obj) -> None:
        (self.path(slug) / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1),
                                           encoding="utf-8")

    def meta(self, slug) -> dict:
        m = self.read_json(slug, "meta.json")
        if m is None:
            raise KeyError(slug)
        return m

    def update_meta(self, slug, **kw) -> None:
        self.write_json(slug, "meta.json", {**self.meta(slug), **kw})

    def set_stage(self, slug, stage) -> None:
        self.update_meta(slug, stage=stage)

    def list(self) -> list[dict]:
        metas = [json.loads(f.read_text(encoding="utf-8")) for f in self.root.glob("*/meta.json")]
        return sorted(metas, key=lambda m: (m["created_at"], m["slug"]), reverse=True)

    def delete(self, slug) -> None:
        shutil.rmtree(self.path(slug), ignore_errors=True)
```

`app/extract.py`:
```python
import re
import shutil
from pathlib import Path

import pymupdf

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
TEXT_EXTS = {".txt", ".md", ".markdown"}
SUPPORTED = IMAGE_EXTS | TEXT_EXTS | {".pdf", ".docx"}

_CAPTION = re.compile(r"^(figure|fig\.|table)\s*\d+", re.I)
_REFS = re.compile(r"^\W*(?:\d+\.?\s*)?(references|bibliography)\b", re.I)
_REFS_LIST = re.compile(r"^\W*(references|bibliography)\s*(\[1\]|1\.)", re.I)
_LAYOUT_KIND = {"picture": "figure", "table": "table", "formula": "formula",
                "caption": "caption", "section-header": "heading", "title": "heading"}


def _clean(s: str) -> str:
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"^\s*#+\s*", "", s)
    s = re.sub(r"(\*\*|__|`)", "", s)
    s = re.sub(r"(?<!\w)[*_](\S[^*_]*?)[*_](?!\w)", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def _para(kind, text="", page=None, image=None):
    return {"kind": kind, "text": text, "page": page, "image": image}


def _finalize(paras):
    out = []
    for p in paras:
        if p["kind"] in ("text", "heading", "caption"):
            p["text"] = _clean(p["text"])
            if not p["text"]:
                continue
            if p["kind"] == "text" and _CAPTION.match(p["text"]):
                p["kind"] = "caption"
        p["id"] = len(out)
        out.append(p)
    return out


def paragraphs_from_markdown(md: str):
    paras = []
    for block in re.split(r"\n\s*\n", md.replace("\r\n", "\n")):
        lines = [l for l in block.strip().split("\n") if l.strip()]
        if not lines:
            continue
        if all(l.strip().startswith("|") for l in lines):
            paras.append(_para("table"))
            continue
        if re.match(r"^#{1,6}\s+", lines[0]):
            paras.append(_para("heading", lines[0]))
            lines = lines[1:]
        if lines:
            body = " ".join(re.sub(r"^\s*(?:[-*+>]|\d+\.)\s+", "", l) for l in lines)
            paras.append(_para("text", body))
    return _finalize(paras)


def _text_file(path: Path):
    text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()
    if path.suffix.lower() == ".txt" and "\n\n" not in text:
        text = "\n\n".join(text.split("\n"))
    return paragraphs_from_markdown(text)


def _docx(path: Path):
    import docx
    from docx.text.paragraph import Paragraph

    d = docx.Document(str(path))
    paras = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            paras.append(_para("table"))
        elif tag == "p":
            p = Paragraph(child, d)
            style = (p.style.name if p.style is not None else "").lower()
            kind = "heading" if style.startswith("heading") or style == "title" else "text"
            paras.append(_para(kind, p.text))
    return _finalize(paras)


def _pdf(path: Path, out_dir: Path):
    import pymupdf4llm

    doc = pymupdf.open(str(path))
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    chars = 0
    for i, page in enumerate(doc, 1):
        page.get_pixmap(dpi=110).save(str(pages_dir / f"page-{i}.png"))
        chars += len(page.get_text().strip())
    if chars < 50 * max(len(doc), 1):
        return [], True
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(exist_ok=True)
    paras = []
    for pno, chunk in enumerate(pymupdf4llm.to_markdown(doc, page_chunks=True), 1):
        text, page = chunk["text"], doc[pno - 1]
        for b in chunk["page_boxes"]:
            cls = b["class"]
            seg = text[b["pos"][0]:b["pos"][1]].strip()
            if cls in ("page-header", "page-footer") and len(seg) < 80:
                continue
            kind = _LAYOUT_KIND.get(cls, "text")
            if kind in ("figure", "table", "formula"):
                name = f"figures/p{pno}-{b['index']}.png"
                page.get_pixmap(dpi=150, clip=pymupdf.Rect(b["bbox"])).save(str(out_dir / name))
                paras.append(_para(kind, page=pno, image=name))
            else:
                paras.append(_para(kind, seg, page=pno))
    return _finalize(paras), False


def extract(path, out_dir):
    path, out_dir = Path(path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        (out_dir / "pages").mkdir(exist_ok=True)
        shutil.copy(path, out_dir / "pages" / f"page-1{ext}")
        return [], True
    if ext == ".pdf":
        return _pdf(path, out_dir)
    if ext == ".docx":
        return _docx(path), False
    if ext in TEXT_EXTS:
        return _text_file(path), False
    raise ValueError(f"unsupported file type: {ext}")


def find_references_start(paragraphs):
    for p in paragraphs:
        if p["kind"] not in ("heading", "text"):
            continue
        t = p["text"]
        if _REFS.match(t) and (p["kind"] == "heading" or len(t) < 40 or _REFS_LIST.match(t)):
            return p["id"]
    return None
```

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_extract.py tests/test_articles.py -v` → PASS. If `test_pdf` fails on layout classification (e.g. the image is not reported as `picture`), print `pymupdf4llm.to_markdown(doc, page_chunks=True)[0]["page_boxes"]` and adapt `_LAYOUT_KIND` / the test fixture positions — do not remove the figure assertion.
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: document extraction and article store"`

---

### Task 7: prep.json validation

**Files:**
- Create: `app/prep_import.py`
- Test: `tests/test_prep_import.py`

**Interfaces:**
- Produces: `validate(prep, selected: set[str], n_sentences: int) -> (clean: dict, warnings: list[str])`; raises `ValueError` if `prep` is not a dict or `words` is not a dict. `clean = {"words": {lemma: {"meaning","note","sentence"}}, "phrases": [{"text","words","kind","meaning","note","sentence"}], "senses": [{"word","meaning","note","sentence"}]}`; invalid sentence ids become `None`; phrase `text` = `" ".join(words)`; unknown `kind` → `"collocation"`.

- [ ] **Step 1: Write the failing test** `tests/test_prep_import.py`

```python
import pytest

from app.prep_import import validate


def test_validate():
    prep = {
        "words": {"Mitigate": {"meaning": " 缓解 ", "note": "mitig-", "sentence": 1},
                  "extra": {"meaning": "x"},
                  "empty": {"meaning": ""}},
        "phrases": [{"text": "Account for", "words": ["account", "for"], "kind": "phrasal_verb", "meaning": "解释", "sentence": 99},
                    {"text": "no meaning", "words": ["no", "meaning"]},
                    {"text": "hang out", "meaning": "闲逛", "kind": "weird"}],
        "senses": [{"word": "Novel", "meaning": "新颖的", "sentence": 0}, {"word": "x"}],
    }
    clean, warnings = validate(prep, {"mitigate", "empty", "absent"}, n_sentences=5)
    assert clean["words"] == {"mitigate": {"meaning": "缓解", "note": "mitig-", "sentence": 1}}
    assert clean["phrases"] == [
        {"text": "account for", "words": ["account", "for"], "kind": "phrasal_verb", "meaning": "解释", "note": "", "sentence": None},
        {"text": "hang out", "words": ["hang", "out"], "kind": "collocation", "meaning": "闲逛", "note": "", "sentence": None},
    ]
    assert clean["senses"] == [{"word": "novel", "meaning": "新颖的", "note": "", "sentence": 0}]
    joined = "\n".join(warnings)
    for needle in ("extra", "empty", "absent", "no meaning", "senses[1]"):
        assert needle in joined


def test_validate_rejects_bad_shape():
    with pytest.raises(ValueError):
        validate([], set(), 1)
    with pytest.raises(ValueError):
        validate({"words": []}, set(), 1)
```

- [ ] **Step 2: Run** → FAIL
- [ ] **Step 3: Implement** `app/prep_import.py`

```python
KINDS = {"phrasal_verb", "idiom", "slang", "collocation"}


def _s(v) -> str:
    return str(v or "").strip()


def validate(prep, selected, n_sentences):
    if not isinstance(prep, dict):
        raise ValueError("prep.json must be a JSON object")
    words = prep.get("words") or {}
    if not isinstance(words, dict):
        raise ValueError("'words' must be an object keyed by lemma")

    def sent(v):
        return v if isinstance(v, int) and 0 <= v < n_sentences else None

    warnings = []
    out = {"words": {}, "phrases": [], "senses": []}
    for lemma, w in words.items():
        key = _s(lemma).lower()
        if key not in selected:
            warnings.append(f"word not selected, skipped: {lemma}")
            continue
        if not isinstance(w, dict) or not _s(w.get("meaning")):
            warnings.append(f"word missing meaning: {lemma}")
            continue
        out["words"][key] = {"meaning": _s(w["meaning"]), "note": _s(w.get("note")),
                             "sentence": sent(w.get("sentence"))}
    for lemma in sorted(set(selected) - out["words"].keys()):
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
        kind = ph.get("kind") if ph.get("kind") in KINDS else "collocation"
        out["phrases"].append({"text": " ".join(lemmas), "words": lemmas, "kind": kind,
                               "meaning": meaning, "note": _s(ph.get("note")),
                               "sentence": sent(ph.get("sentence"))})

    for i, se in enumerate(prep.get("senses") or []):
        if not isinstance(se, dict) or not _s(se.get("word")) or not _s(se.get("meaning")):
            warnings.append(f"senses[{i}] needs word and meaning")
            continue
        out["senses"].append({"word": _s(se["word"]).lower(), "meaning": _s(se["meaning"]),
                              "note": _s(se.get("note")), "sentence": sent(se.get("sentence"))})
    return out, warnings
```

- [ ] **Step 4: Run** → PASS
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: prep.json validation"`

---

### Task 8: Workflow — ingest, selection, prep, study

**Files:**
- Create: `app/workflow.py`
- Test: `tests/test_workflow.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `ingest(store, conn, slug) -> stage` ("needs_ocr" | "select")
  - `process_paragraphs(store, conn, slug, paragraphs) -> None`
  - `finish_ocr(store, conn, slug) -> None` (reads `ocr.md`)
  - `candidates_view(store, conn, slug, dictionary) -> {"words","proper"}` each item + `translation` (first two dict lines joined by "；"), `tags`, `rank`, `example`; already-known lemmas filtered out; words sorted rarest first
  - `submit_selection(store, conn, slug, selected, proper_selected) -> None`
  - `write_prep_input(store, slug) -> Path` (`prep_input.md`)
  - `import_prep(store, conn, slug) -> list[str]` warnings (raises ValueError / json.JSONDecodeError on bad file)
  - `study_view(store, conn, slug, dictionary) -> {"words","phrases","senses"}`; word item `{"id","text","state","meaning","note","example","phonetic","dict"}`; phrase/sense items are the clean items plus `"index","example","status"` (`None|"added"|"skipped"`)
  - `decide_candidate(store, conn, slug, kind: "phrase"|"sense", index, add: bool) -> int|None`
  - `apply_meanings(conn, items) -> (int, list[str])`
  - `status(store, conn) -> {"articles": [...], "missing_meanings": [...]}`

- [ ] **Step 1: Write the failing test** `tests/test_workflow.py`

```python
import json

from app import vocab, workflow
from app.dictionary import Dictionary

TEXT = ("Researchers mitigate the risk. They take into account the novel approach.\n\n"
        "Then Smith ran tests.\n\nReferences\n\n[1] Obscurename J. Journal.")


def make(store, conn, tmp_path, text=TEXT):
    slug = store.create("paper.txt", text.encode())
    assert workflow.ingest(store, conn, slug) == "select"
    return slug


def test_ingest_and_candidates(store, conn, tmp_path):
    vocab.create_entry(conn, "word", "the", "known")
    slug = make(store, conn, tmp_path)
    view = workflow.candidates_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    lemmas = {c["lemma"] for c in view["words"]}
    assert {"mitigate", "researcher", "novel"} <= lemmas
    assert "the" not in lemmas and "obscurename" not in lemmas
    assert {c["lemma"] for c in view["proper"]} == {"smith"}
    assert view["words"][0]["example"]


def test_selection_to_study(store, conn, tmp_path):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, ["mitigate", "Novel"], [])
    assert store.meta(slug)["stage"] == "needs_prep"
    assert vocab.find(conn, "word", "mitigate")["state"] == "new"
    assert vocab.find(conn, "word", "researcher")["state"] == "known"
    assert vocab.find(conn, "word", "smith")["state"] == "ignored"
    inp = workflow.write_prep_input(store, slug).read_text(encoding="utf-8")
    assert "- mitigate: 0" in inp and "[0] Researchers mitigate the risk." in inp
    assert "Obscurename" not in inp

    prep = {"words": {"mitigate": {"meaning": "缓解", "note": "", "sentence": 0},
                      "novel": {"meaning": "新颖的", "sentence": 1}},
            "phrases": [{"text": "take into account", "words": ["take", "into", "account"],
                         "kind": "idiom", "meaning": "考虑", "sentence": 1}],
            "senses": []}
    (store.path(slug) / "prep.json").write_text(json.dumps(prep, ensure_ascii=False), encoding="utf-8")
    assert workflow.import_prep(store, conn, slug) == []
    assert store.meta(slug)["stage"] == "study"
    assert vocab.find(conn, "word", "mitigate")["meaning"] == "缓解"

    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    assert {w["text"] for w in view["words"]} == {"mitigate", "novel"}
    assert view["phrases"][0]["status"] is None
    pid = workflow.decide_candidate(store, conn, slug, "phrase", 0, True)
    assert vocab.get_entry(conn, pid)["state"] == "learning"
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    assert view["phrases"][0]["status"] == "added"


def test_meanings_and_status(store, conn, tmp_path):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, ["mitigate"], [])
    st = workflow.status(store, conn)
    art = st["articles"][0]
    assert art["todo"] == "prep" and art["input"].endswith("prep_input.md")
    m = vocab.find(conn, "word", "mitigate")
    n, warns = workflow.apply_meanings(conn, [{"id": m["id"], "meaning": "缓解", "note": ""}, {"id": 9999, "meaning": "x"}])
    assert n == 1 and warns
```

- [ ] **Step 2: Run** → FAIL

- [ ] **Step 3: Implement** `app/workflow.py` (part 1; Task 9 appends read-view functions)

```python
import json
import re
from pathlib import Path

from . import extract as ex
from . import prep_import, review, textproc, vocab
from .config import PAPER_IGNORE


# ---------- ingest ----------

def ingest(store, conn, slug) -> str:
    meta = store.meta(slug)
    d = store.path(slug)
    paragraphs, needs_ocr = ex.extract(d / meta["source_file"], d)
    if needs_ocr:
        store.set_stage(slug, "needs_ocr")
        return "needs_ocr"
    process_paragraphs(store, conn, slug, paragraphs)
    return "select"


def process_paragraphs(store, conn, slug, paragraphs) -> None:
    refs = ex.find_references_start(paragraphs)
    sentences, tokens = textproc.analyze(paragraphs)
    store.write_json(slug, "doc.json", {"paragraphs": paragraphs, "refs_start": refs})
    store.write_json(slug, "sentences.json", sentences)
    store.write_json(slug, "tokens.json", tokens)
    cands = textproc.build_candidates(paragraphs, tokens, sentences,
                                      vocab.known_lemmas(conn), PAPER_IGNORE, refs)
    store.write_json(slug, "candidates.json", cands)
    store.set_stage(slug, "select")


def finish_ocr(store, conn, slug) -> None:
    md = (store.path(slug) / "ocr.md").read_text(encoding="utf-8")
    process_paragraphs(store, conn, slug, ex.paragraphs_from_markdown(md))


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


def submit_selection(store, conn, slug, selected, proper_selected) -> None:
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
            items.append({"lemma": c["lemma"], "forms": c["forms"], "state": state,
                          "sentence": sentences[c["sentence"]]["text"]})
    vocab.insert_words(conn, items, source)
    for lemma, row in vocab.word_rows(conn, chosen).items():
        if row["state"] in ("known", "ignored"):
            vocab.set_state(conn, row["id"], "new")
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
    lines += [f"[{s['id']}] {s['text']}" for s in _body_sentences(store, slug)]
    path = store.path(slug) / "prep_input.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def import_prep(store, conn, slug) -> list[str]:
    raw = json.loads((store.path(slug) / "prep.json").read_text(encoding="utf-8"))
    selected = set(store.read_json(slug, "selection.json")["words"])
    n = len(store.read_json(slug, "sentences.json"))
    clean, warnings = prep_import.validate(raw, selected, n)
    rows = vocab.word_rows(conn, clean["words"].keys())
    for lemma, w in clean["words"].items():
        row = rows.get(lemma)
        if row and (row["state"] == "new" or not row["meaning"]):
            vocab.update_meaning(conn, row["id"], w["meaning"], w["note"])
    store.write_json(slug, "prep_clean.json", clean)
    if store.read_json(slug, "study_state.json") is None:
        store.write_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
    store.set_stage(slug, "study")
    return warnings


# ---------- study ----------

def _sentence_text(sentences, sid):
    return sentences[sid]["text"] if sid is not None and 0 <= sid < len(sentences) else ""


def study_view(store, conn, slug, dictionary) -> dict:
    clean = store.read_json(slug, "prep_clean.json")
    sentences = store.read_json(slug, "sentences.json")
    state = store.read_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
    selection = store.read_json(slug, "selection.json")["words"]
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
        if not example:
            occ = vocab.latest_sentence(conn, e["id"])
            example = occ["sentence"] if occ else ""
        d = info.get(lemma) or {}
        words.append({"id": e["id"], "text": lemma, "state": e["state"],
                      "meaning": e["meaning"] or w.get("meaning", ""),
                      "note": e["note"] or w.get("note", ""), "example": example,
                      "phonetic": d.get("phonetic", ""), "dict": _short(d.get("translation", ""))})

    def items(kind):
        out = []
        for i, c in enumerate(clean[kind + "s"]):
            st = state[kind].get(str(i))
            out.append({**c, "index": i, "example": _sentence_text(sentences, c["sentence"]),
                        "status": st["status"] if st else None})
        return out

    return {"words": words, "phrases": items("phrase"), "senses": items("sense")}


def _remember_local_sense(store, slug, entry_id, lemma, sentence):
    local = store.read_json(slug, "local_senses.json", [])
    local.append({"id": entry_id, "lemma": lemma, "sentence": sentence})
    store.write_json(slug, "local_senses.json", local)


def decide_candidate(store, conn, slug, kind, index, add):
    if kind not in ("phrase", "sense"):
        raise ValueError(kind)
    clean = store.read_json(slug, "prep_clean.json")
    item = clean[kind + "s"][index]
    state = store.read_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
    if str(index) in state[kind]:
        return state[kind][str(index)].get("id")
    eid = None
    if add:
        if kind == "phrase":
            eid = vocab.add_phrase(conn, item["words"], "new", item["meaning"], item["note"])
        else:
            eid = vocab.add_sense(conn, item["word"], "new", item["meaning"], item["note"])
            _remember_local_sense(store, slug, eid, item["word"], item["sentence"])
        sentence = _sentence_text(store.read_json(slug, "sentences.json"), item["sentence"])
        if sentence:
            vocab.add_occurrence(conn, eid, store.meta(slug)["title"], sentence)
        review.start_learning(conn, eid)
        state[kind][str(index)] = {"status": "added", "id": eid}
    else:
        state[kind][str(index)] = {"status": "skipped"}
    store.write_json(slug, "study_state.json", state)
    return eid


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
            item["input"] = str(write_prep_input(store, slug))
            item["write_to"] = str(d / "prep.json")
        arts.append(item)
    return {"articles": arts, "missing_meanings": vocab.missing_meanings(conn)}
```

Note: `status()["missing_meanings"]` will include words of `needs_prep` articles (meaning still empty). The `/prep` command (Task 10) processes articles first and re-runs `status` before filling missing meanings, so they are not explained twice.

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_workflow.py -v` → PASS
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: article workflow through study stage"`

---

### Task 9: Workflow — read view, marking, phrases, finish

**Files:**
- Modify: `app/workflow.py` (append)
- Test: `tests/test_workflow_read.py`

**Interfaces:**
- Produces:
  - `read_view(store, conn, slug) -> {"title","paragraphs","refs_start","tokens","states": {lemma: {"id","state"}}, "phrases": [{"id","state","text","meaning","para","s","e"}], "senses": [{"id","state","meaning","para","s","e"}]}`
  - `word_info(conn, dictionary, lemma) -> {"lemma","dict","entry","senses","phrases"}`
  - `mark_word(store, conn, slug, lemma, sentence_id, action) -> int` — action `unknown|known|ignored|sense`
  - `add_user_phrase(store, conn, slug, para, start, end) -> int` (ValueError if < 2 tokens)
  - `record_click(store, slug, entry_id) -> None`
  - `finish_reading(store, conn, slug, now=None) -> int` (idempotent via `meta.finished`)
  - `review_cards(conn, dictionary, now=None) -> list[{"id","type","display","speak","meaning","note","example","source","phonetic","dict"}]`

- [ ] **Step 1: Write the failing test** `tests/test_workflow_read.py`

```python
from datetime import datetime, timedelta, timezone

from app import review, vocab, workflow
from app.dictionary import Dictionary

TEXT = "We take into account the cost. The cost is novel.\n\nThey figure it out."


def setup(store, conn):
    slug = store.create("a.txt", TEXT.encode())
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["cost"], [])
    (store.path(slug) / "prep.json").write_text('{"words": {"cost": {"meaning": "成本"}}}', encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    return slug


def test_read_view_states_and_phrases(store, conn):
    slug = setup(store, conn)
    p = vocab.add_phrase(conn, ["take", "into", "account"], "new", "考虑")
    review.start_learning(conn, p)
    v = workflow.read_view(store, conn, slug)
    assert v["states"]["cost"]["state"] == "new"
    assert v["states"]["we"]["state"] == "known"
    span = v["phrases"][0]
    text = v["paragraphs"][span["para"]]["text"]
    assert text[span["s"]:span["e"]] == "take into account"


def test_mark_word_actions(store, conn):
    slug = setup(store, conn)
    eid = workflow.mark_word(store, conn, slug, "novel", 1, "unknown")
    assert vocab.get_entry(conn, eid)["state"] == "learning"
    assert vocab.latest_sentence(conn, eid)["sentence"] == "The cost is novel."
    sid = workflow.mark_word(store, conn, slug, "novel", 1, "sense")
    assert vocab.get_entry(conn, sid)["type"] == "sense"
    v = workflow.read_view(store, conn, slug)
    assert v["senses"][0]["id"] == sid
    workflow.mark_word(store, conn, slug, "novel", 1, "ignored")
    assert vocab.get_entry(conn, eid)["state"] == "ignored"


def test_user_phrase_and_finish(store, conn):
    slug = setup(store, conn)
    v = workflow.read_view(store, conn, slug)
    para = next(p for p in v["paragraphs"] if p["text"].startswith("They"))
    toks = v["tokens"][str(para["id"])]
    pid = workflow.add_user_phrase(store, conn, slug, para["id"], toks[1]["s"], toks[3]["e"])
    assert vocab.get_entry(conn, pid)["text"] == "figure it out"
    cost = vocab.find(conn, "word", "cost")["id"]
    review.start_learning(conn, cost, now=datetime.now(timezone.utc) - timedelta(days=3))
    workflow.record_click(store, slug, cost)
    n = workflow.finish_reading(store, conn, slug)
    assert n == 1  # cost (phrase was studied just now → skipped)
    last = conn.execute("SELECT rating FROM review_log WHERE entry_id=? ORDER BY id DESC", (cost,)).fetchone()[0]
    assert last == review.HARD
    assert workflow.finish_reading(store, conn, slug) == 0


def test_word_info_and_review_cards(store, conn, tmp_path):
    slug = setup(store, conn)
    cost = vocab.find(conn, "word", "cost")["id"]
    review.start_learning(conn, cost, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    info = workflow.word_info(conn, Dictionary(tmp_path / "x.db"), "Cost")
    assert info["entry"]["id"] == cost and info["dict"] is None
    cards = workflow.review_cards(conn, Dictionary(tmp_path / "x.db"))
    assert cards[0]["display"] == "cost" and cards[0]["meaning"] == "成本"
```

- [ ] **Step 2: Run** → FAIL

- [ ] **Step 3: Append to** `app/workflow.py`

```python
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


def read_view(store, conn, slug) -> dict:
    doc = store.read_json(slug, "doc.json")
    tokens = store.read_json(slug, "tokens.json")
    lemmas = {t["l"] for toks in tokens.values() for t in toks}
    states = {l: {"id": r["id"], "state": r["state"]} for l, r in vocab.word_rows(conn, lemmas).items()}
    return {"title": store.meta(slug)["title"], "paragraphs": doc["paragraphs"],
            "refs_start": doc["refs_start"], "tokens": tokens, "states": states,
            "phrases": _phrase_spans(conn, tokens),
            "senses": _sense_spans(store, conn, slug, tokens)}


def word_info(conn, dictionary, lemma) -> dict:
    lemma = lemma.lower()
    e = vocab.find(conn, "word", lemma)
    return {"lemma": lemma, "dict": dictionary.lookup(lemma), "entry": e,
            "senses": vocab.senses_of(conn, e["id"]) if e else [],
            "phrases": vocab.phrases_of_word(conn, e["id"]) if e else []}


def mark_word(store, conn, slug, lemma, sentence_id, action) -> int:
    lemma = lemma.lower()
    sentences = store.read_json(slug, "sentences.json")
    sentence = _sentence_text(sentences, sentence_id)
    source = store.meta(slug)["title"]
    if action == "sense":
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


def record_click(store, slug, entry_id) -> None:
    clicked = set(store.read_json(slug, "clicked.json", []))
    clicked.add(int(entry_id))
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
                    "example": occ.get("sentence", ""), "source": occ.get("source", ""),
                    "phonetic": d.get("phonetic", ""), "dict": _short(d.get("translation", ""))})
    return out
```

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/ -v` → all PASS. If spaCy tokenizes "it" in "figure it out" with lemma other than `it`, adjust the expected phrase text after printing the tokens.
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: read view, marking, user phrases, encounter reviews"`

---

### Task 10: CLI and the `/prep` Claude Code command

**Files:**
- Create: `app/cli.py`, `.claude/commands/prep.md`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `workflow.status/finish_ocr/import_prep/apply_meanings`, `server.create_app` (Task 11; imported lazily in `serve`).
- Produces: `main(argv=None) -> int`; commands `status`, `ocr-done <slug>`, `import <slug>`, `meanings <file>`, `serve [--port 8765]`. Invoked as `.venv/Scripts/python -m app.cli ...`.

- [ ] **Step 1: Write the failing test** `tests/test_cli.py`

```python
import json

from app import cli


def test_status_and_import(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    from app.articles import ArticleStore
    from app.db import connect
    from app import workflow
    store = ArticleStore(tmp_path / "reading")
    conn = connect(tmp_path / "data" / "vocab.db")
    slug = store.create("a.txt", b"Researchers mitigate risk.")
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["mitigate"], [])
    conn.close()

    assert cli.main(["status"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["articles"][0]["todo"] == "prep"

    (store.path(slug) / "prep.json").write_text('{"words": {"mitigate": {"meaning": "缓解"}}}', encoding="utf-8")
    assert cli.main(["import", slug]) == 0
    assert store.meta(slug)["stage"] == "study"

    (store.path(slug) / "prep.json").write_text("not json", encoding="utf-8")
    assert cli.main(["import", slug]) == 1

    mfile = tmp_path / "m.json"
    mfile.write_text("[]", encoding="utf-8")
    assert cli.main(["meanings", str(mfile)]) == 0
    assert not mfile.exists()
```

- [ ] **Step 2: Run** → FAIL

- [ ] **Step 3: Implement** `app/cli.py`

```python
import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

from . import workflow
from .articles import ArticleStore
from .config import Settings
from .db import connect


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="list articles needing OCR/prep and entries missing meanings")
    sub.add_parser("ocr-done", help="build candidates from reading/<slug>/ocr.md").add_argument("slug")
    sub.add_parser("import", help="validate and import reading/<slug>/prep.json").add_argument("slug")
    sub.add_parser("meanings", help="apply a meanings JSON list [{id, meaning, note}]").add_argument("file")
    sv = sub.add_parser("serve", help="run the web app")
    sv.add_argument("--port", type=int, default=8765)
    args = p.parse_args(argv)

    settings = Settings()
    if args.cmd == "serve":
        import uvicorn
        from .server import create_app
        print(f"open http://127.0.0.1:{args.port}")
        uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port)
        return 0

    store = ArticleStore(settings.reading_dir)
    with closing(connect(settings.db_path)) as conn:
        if args.cmd == "status":
            _print(workflow.status(store, conn))
        elif args.cmd == "ocr-done":
            workflow.finish_ocr(store, conn, args.slug)
            print(f"ok: {args.slug} is ready for word selection in the web app")
        elif args.cmd == "import":
            try:
                warnings = workflow.import_prep(store, conn, args.slug)
            except (ValueError, json.JSONDecodeError) as e:
                print(f"ERROR: {e}")
                return 1
            print("ok" if not warnings else "ok with warnings:\n" + "\n".join(warnings))
        elif args.cmd == "meanings":
            f = Path(args.file)
            try:
                items = json.loads(f.read_text(encoding="utf-8"))
                if not isinstance(items, list):
                    raise ValueError("meanings file must be a JSON list")
            except (ValueError, json.JSONDecodeError) as e:
                print(f"ERROR: {e}")
                return 1
            n, warnings = workflow.apply_meanings(conn, items)
            f.unlink()
            print(f"updated {n}" + ("\n" + "\n".join(warnings) if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

`.claude/commands/prep.md`:
````markdown
---
description: Run the AI step of the vocabulary app — OCR images, explain selected words, propose phrases and rare senses, fill missing meanings
---

You are the AI step of the English vocabulary app in this repository. The learner is a Chinese speaker (IELTS 6.5, lives in the US). Write all explanations in **Chinese**. Never edit `data/vocab.db` directly — only write the JSON/Markdown files named below and run the CLI.

1. Run `.venv/Scripts/python -m app.cli status` and read the JSON.

2. For each article with `"todo": "ocr"`: read every file in `images` in order and transcribe the English text faithfully into the file `write_to` as Markdown:
   - one blank line between paragraphs; `#` / `##` for headings;
   - figure/table captions as their own paragraphs; a table becomes a single line `| table |`;
   - drop page headers/footers/page numbers; re-join words hyphenated across line breaks.
   Then run `.venv/Scripts/python -m app.cli ocr-done <slug>`. Do not prep this article now — the learner must select words first.

3. For each article with `"todo": "prep"`: read the file `input`, then write `write_to` as JSON:
   ```json
   {
     "words": {"<lemma>": {"meaning": "本文语境下的中文意思（≤30字）", "note": "词根词缀/记忆提示/用法（≤40字，可为空）", "sentence": 12}},
     "phrases": [{"text": "take into account", "words": ["take", "into", "account"], "kind": "phrasal_verb|idiom|slang|collocation", "meaning": "...", "note": "...", "sentence": 30}],
     "senses": [{"word": "novel", "meaning": "新颖的", "note": "熟义'小说'，此处作形容词", "sentence": 5}]
   }
   ```
   - `words`: exactly one key per selected lemma listed in the input. `sentence` = id of the sentence that best shows the meaning.
   - `phrases`: phrasal verbs, idioms, slang and fixed collocations in the text that an IELTS 6.5 learner may not know (American colloquial expressions especially). Skip trivial ones. `words` are the lemmas of each word in `text`, in order.
   - `senses`: common words used here in a less common sense. Only genuinely uncommon senses.
   Then run `.venv/Scripts/python -m app.cli import <slug>`. If it prints `ERROR`, fix the JSON and rerun. Mention any warnings in your summary.

4. Run `status` again. If `missing_meanings` is non-empty, write `data/meanings.json` as `[{"id": <id>, "meaning": "...", "note": "..."}]` using each item's `sentence` for context, then run `.venv/Scripts/python -m app.cli meanings data/meanings.json`.

5. Reply with a short Chinese summary: which articles were processed, how many words/phrases/senses, and any warnings.
````

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/test_cli.py -v` → PASS
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: CLI and /prep command"`

---

### Task 11: FastAPI server

**Files:**
- Create: `app/server.py`, `app/static/` (empty placeholder `index.html` with `<h1>vocab</h1>` so the static route works; replaced in Task 12)
- Test: `tests/test_server.py`

**Interfaces:**
- Produces: `create_app(settings: Settings | None = None) -> FastAPI` with routes:
  - pages: `GET /`, `/article`, `/review`, `/vocab` → static html; `/static/*`
  - `GET /api/articles` → list of meta; `POST /api/articles` (multipart `file`) → meta (400 on unsupported or parse failure); `GET /api/articles/{slug}` → meta; `DELETE /api/articles/{slug}`
  - `GET /api/articles/{slug}/file/{path}` → file inside article folder
  - `GET /api/articles/{slug}/candidates`; `POST /api/articles/{slug}/selection` `{selected, proper_selected}`
  - `GET /api/articles/{slug}/study`; `POST /api/articles/{slug}/candidates/{kind}/{index}` `{add}`
  - `GET /api/articles/{slug}/read`; `POST /api/articles/{slug}/mark` `{lemma, sentence, action}`; `POST /api/articles/{slug}/phrases` `{para, start, end}`; `POST /api/articles/{slug}/clicked` `{entry_id}`; `POST /api/articles/{slug}/done` → `{"reviewed": n}`
  - `GET /api/dict/{word}` → `word_info`
  - `POST /api/entries/{id}/study`; `POST /api/entries/{id}/state` `{state}`; `POST /api/entries/{id}/meaning` `{meaning, note}`; `DELETE /api/entries/{id}`
  - `GET /api/review/due`; `POST /api/review/{id}` `{rating}`
  - `GET /api/vocab?q=&type=&state=&offset=` → `{"items", "stats"}`

- [ ] **Step 1: Write the failing test** `tests/test_server.py`

```python
import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.server import create_app


def client(tmp_path):
    return TestClient(create_app(Settings(root=tmp_path)))


def test_full_flow(tmp_path):
    c = client(tmp_path)
    assert c.get("/").status_code == 200
    r = c.post("/api/articles", files={"file": ("a.txt", b"We mitigate the novel risk. They figure it out.", "text/plain")})
    assert r.status_code == 200, r.text
    slug = r.json()["slug"]
    assert r.json()["stage"] == "select"
    assert c.post("/api/articles", files={"file": ("a.exe", b"x")}).status_code == 400

    cands = c.get(f"/api/articles/{slug}/candidates").json()
    assert "mitigate" in {w["lemma"] for w in cands["words"]}
    assert c.post(f"/api/articles/{slug}/selection", json={"selected": ["mitigate"], "proper_selected": []}).status_code == 200

    (tmp_path / "reading" / slug / "prep.json").write_text(json.dumps({
        "words": {"mitigate": {"meaning": "缓解", "sentence": 0}},
        "phrases": [{"text": "figure out", "words": ["figure", "out"], "meaning": "弄明白", "sentence": 1}]}),
        encoding="utf-8")
    from app import cli
    import os
    os.environ["VOCAB_HOME"] = str(tmp_path)
    try:
        assert cli.main(["import", slug]) == 0
    finally:
        del os.environ["VOCAB_HOME"]

    study = c.get(f"/api/articles/{slug}/study").json()
    wid = study["words"][0]["id"]
    assert c.post(f"/api/entries/{wid}/study").json()["state"] == "learning"
    assert c.post(f"/api/articles/{slug}/candidates/phrase/0", json={"add": True}).status_code == 200

    read = c.get(f"/api/articles/{slug}/read").json()
    assert read["states"]["mitigate"]["state"] == "learning"
    assert c.post(f"/api/articles/{slug}/mark", json={"lemma": "risk", "sentence": 0, "action": "unknown"}).status_code == 200
    assert c.post(f"/api/articles/{slug}/clicked", json={"entry_id": wid}).status_code == 200
    assert c.post(f"/api/articles/{slug}/done").json() == {"reviewed": 0}
    assert c.get("/api/dict/mitigate").json()["entry"]["id"] == wid

    v = c.get("/api/vocab", params={"state": "learning"}).json()
    assert {e["display"] for e in v["items"]} >= {"mitigate", "risk"}
    assert c.post(f"/api/entries/{wid}/state", json={"state": "known"}).status_code == 200
    assert c.post(f"/api/entries/{wid}/meaning", json={"meaning": "减轻", "note": ""}).status_code == 200
    assert c.get("/api/review/due").json() == []
    assert c.post(f"/api/review/{wid}", json={"rating": 3}).status_code == 400
    assert c.delete(f"/api/entries/{wid}").status_code == 200

    assert c.get(f"/api/articles/{slug}/file/../../data/vocab.db").status_code in (400, 404)
    assert c.delete(f"/api/articles/{slug}").status_code == 200
    assert c.get("/api/articles").json() == []
```

- [ ] **Step 2: Run** → FAIL

- [ ] **Step 3: Implement** `app/server.py`

```python
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import review, vocab, workflow
from .articles import ArticleStore
from .config import Settings
from .db import connect
from .dictionary import Dictionary
from .extract import SUPPORTED

STATIC = Path(__file__).parent / "static"


class SelectionIn(BaseModel):
    selected: list[str] = []
    proper_selected: list[str] = []


class DecideIn(BaseModel):
    add: bool


class MarkIn(BaseModel):
    lemma: str
    sentence: int | None = None
    action: str


class PhraseIn(BaseModel):
    para: int
    start: int
    end: int


class ClickIn(BaseModel):
    entry_id: int


class StateIn(BaseModel):
    state: str


class MeaningIn(BaseModel):
    meaning: str
    note: str = ""


class RateIn(BaseModel):
    rating: int


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = ArticleStore(settings.reading_dir)
    dictionary = Dictionary(settings.ecdict_path)
    app = FastAPI(title="vocab")
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    def db():
        return closing(connect(settings.db_path))

    def need(slug):
        if not store.exists(slug):
            raise HTTPException(404, "article not found")

    def entry_or_404(conn, entry_id):
        e = vocab.get_entry(conn, entry_id)
        if not e:
            raise HTTPException(404, "entry not found")
        return e

    for page in ("index", "article", "review", "vocab"):
        route = "/" if page == "index" else f"/{page}"
        app.add_api_route(route, (lambda p=page: FileResponse(STATIC / f"{p}.html")),
                          methods=["GET"], include_in_schema=False)

    # ----- articles -----
    @app.get("/api/articles")
    def list_articles():
        return store.list()

    @app.post("/api/articles")
    def upload(file: UploadFile = File(...)):
        ext = Path(file.filename or "").suffix.lower()
        if ext not in SUPPORTED:
            raise HTTPException(400, f"不支持的文件类型：{ext}")
        slug = store.create(file.filename, file.file.read())
        try:
            with db() as conn:
                workflow.ingest(store, conn, slug)
        except Exception as e:  # parsing failures are reported to the user
            store.delete(slug)
            raise HTTPException(400, f"解析失败：{e}")
        return store.meta(slug)

    @app.get("/api/articles/{slug}")
    def get_article(slug: str):
        need(slug)
        return store.meta(slug)

    @app.delete("/api/articles/{slug}")
    def delete_article(slug: str):
        need(slug)
        store.delete(slug)
        return {"ok": True}

    @app.get("/api/articles/{slug}/file/{path:path}")
    def article_file(slug: str, path: str):
        need(slug)
        base = store.path(slug).resolve()
        f = (base / path).resolve()
        if base not in f.parents or not f.is_file():
            raise HTTPException(404)
        return FileResponse(f)

    @app.get("/api/articles/{slug}/candidates")
    def candidates(slug: str):
        need(slug)
        with db() as conn:
            return workflow.candidates_view(store, conn, slug, dictionary)

    @app.post("/api/articles/{slug}/selection")
    def selection(slug: str, body: SelectionIn):
        need(slug)
        with db() as conn:
            workflow.submit_selection(store, conn, slug, body.selected, body.proper_selected)
        return store.meta(slug)

    @app.get("/api/articles/{slug}/study")
    def study(slug: str):
        need(slug)
        with db() as conn:
            return workflow.study_view(store, conn, slug, dictionary)

    @app.post("/api/articles/{slug}/candidates/{kind}/{index}")
    def decide(slug: str, kind: str, index: int, body: DecideIn):
        need(slug)
        try:
            with db() as conn:
                return {"id": workflow.decide_candidate(store, conn, slug, kind, index, body.add)}
        except (ValueError, IndexError) as e:
            raise HTTPException(400, str(e))

    @app.get("/api/articles/{slug}/read")
    def read(slug: str):
        need(slug)
        with db() as conn:
            return workflow.read_view(store, conn, slug)

    @app.post("/api/articles/{slug}/mark")
    def mark(slug: str, body: MarkIn):
        need(slug)
        try:
            with db() as conn:
                return {"id": workflow.mark_word(store, conn, slug, body.lemma, body.sentence, body.action)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/articles/{slug}/phrases")
    def phrase(slug: str, body: PhraseIn):
        need(slug)
        try:
            with db() as conn:
                return {"id": workflow.add_user_phrase(store, conn, slug, body.para, body.start, body.end)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/articles/{slug}/clicked")
    def clicked(slug: str, body: ClickIn):
        need(slug)
        workflow.record_click(store, slug, body.entry_id)
        return {"ok": True}

    @app.post("/api/articles/{slug}/done")
    def done(slug: str):
        need(slug)
        with db() as conn:
            return {"reviewed": workflow.finish_reading(store, conn, slug)}

    # ----- dictionary / entries -----
    @app.get("/api/dict/{word}")
    def dict_word(word: str):
        with db() as conn:
            return workflow.word_info(conn, dictionary, word)

    @app.post("/api/entries/{entry_id}/study")
    def study_entry(entry_id: int):
        with db() as conn:
            entry_or_404(conn, entry_id)
            return review.start_learning(conn, entry_id)

    @app.post("/api/entries/{entry_id}/state")
    def set_state(entry_id: int, body: StateIn):
        with db() as conn:
            entry_or_404(conn, entry_id)
            if body.state == "learning":
                return review.start_learning(conn, entry_id)
            try:
                vocab.set_state(conn, entry_id, body.state)
            except ValueError as e:
                raise HTTPException(400, str(e))
            return {"id": entry_id, "state": body.state}

    @app.post("/api/entries/{entry_id}/meaning")
    def set_meaning(entry_id: int, body: MeaningIn):
        with db() as conn:
            entry_or_404(conn, entry_id)
            vocab.update_meaning(conn, entry_id, body.meaning.strip(), body.note.strip())
        return {"ok": True}

    @app.delete("/api/entries/{entry_id}")
    def delete_entry(entry_id: int):
        with db() as conn:
            entry_or_404(conn, entry_id)
            vocab.delete_entry(conn, entry_id)
        return {"ok": True}

    # ----- review / vocab -----
    @app.get("/api/review/due")
    def due():
        with db() as conn:
            return workflow.review_cards(conn, dictionary)

    @app.post("/api/review/{entry_id}")
    def rate(entry_id: int, body: RateIn):
        if body.rating not in (review.AGAIN, review.HARD, review.GOOD):
            raise HTTPException(400, "rating must be 1, 2 or 3")
        with db() as conn:
            entry_or_404(conn, entry_id)
            try:
                return review.rate(conn, entry_id, body.rating)
            except ValueError as e:
                raise HTTPException(400, str(e))

    @app.get("/api/vocab")
    def vocab_list(q: str = "", type: str = "", state: str = "", offset: int = 0):
        with db() as conn:
            return {"items": vocab.search(conn, q=q, type_=type or None, state=state or None,
                                          limit=50, offset=offset),
                    "stats": vocab.stats(conn)}

    return app
```

Create `app/static/index.html` containing `<!doctype html><h1>vocab</h1>` (replaced in Task 12).

- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest tests/ -v` → all PASS
- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: FastAPI JSON API"`

---

### Task 12: Frontend — shared assets, home page, review page, vocab page

**Files:**
- Create/replace: `app/static/app.css`, `app/static/common.js`, `app/static/index.html`, `app/static/index.js`, `app/static/review.html`, `app/static/review.js`, `app/static/vocab.html`, `app/static/vocab.js`
- Test: manual (Step 3) + `tests/test_server.py` still passes

**Interfaces:**
- Produces in `common.js` (global functions used by all pages, including Task 13): `api(path, opts) -> Promise<json>` (opts.body object → JSON), `el(tag, attrs, ...children) -> Element` (attrs starting with `on` are event handlers; `null` children skipped), `speak(text)`, `STATE_ZH`, `TYPE_ZH`, `nav(active)` (inserts top nav into `<header id="nav">`).

- [ ] **Step 1: Write files**

`app/static/app.css`:
```css
:root { --fg:#1f2328; --muted:#6b7280; --bg:#fafaf7; --card:#fff; --line:#e5e7eb;
        --new:#fde68a; --learning:#bfdbfe; --accent:#2563eb; }
* { box-sizing: border-box; }
body { margin:0; font: 16px/1.6 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; color:var(--fg); background:var(--bg); }
header#nav { display:flex; gap:16px; padding:10px 24px; border-bottom:1px solid var(--line); background:#fff; position:sticky; top:0; z-index:5; }
header#nav a { color:var(--muted); text-decoration:none; } header#nav a.on { color:var(--fg); font-weight:600; }
main, .wrap { max-width: 820px; margin: 0 auto; padding: 20px 24px 80px; }
h1 { font-size: 22px; } h2 { font-size: 18px; margin-top: 28px; }
button { font: inherit; padding: 4px 12px; border:1px solid var(--line); background:#fff; border-radius:6px; cursor:pointer; }
button.primary { background: var(--accent); color:#fff; border-color: var(--accent); }
button:hover { filter: brightness(0.96); }
.hint, .meta, .ex, .dict { color: var(--muted); font-size: 14px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; margin:12px 0; }
.card .head { display:flex; align-items:center; gap:10px; }
.word { font-size: 20px; } .word.big { font-size: 30px; }
.phon { color: var(--muted); }
.meaning { margin: 6px 0; font-size: 17px; }
.note { font-size: 14px; color:#7c3aed; }
.badge { font-size:12px; padding:1px 8px; border-radius:10px; background:#f3f4f6; }
.badge.st-new { background: var(--new); } .badge.st-learning { background: var(--learning); }
.cands { display:grid; grid-template-columns: 1fr; gap: 2px; }
.cand { display:grid; grid-template-columns: 24px 160px 1fr; align-items:baseline; gap:8px; padding:4px 6px; border-radius:6px; cursor:pointer; }
.cand:hover { background:#f3f4f6; } .cand .ex { grid-column: 2 / 4; font-size: 13px; }
.cand input:checked + b { color: #b91c1c; }
table { width:100%; border-collapse: collapse; } td, th { border-bottom:1px solid var(--line); padding:6px; text-align:left; vertical-align: top; }
.para { position:relative; } .para.refs { color: var(--muted); font-size: 14px; }
.para.caption { font-style: italic; font-size: 15px; }
.tok { cursor:pointer; border-radius:3px; } .tok:hover { background:#f3f4f6; }
.tok.st-new { background: var(--new); } .tok.st-learning { background: var(--learning); }
.tok.in-phrase { text-decoration: underline 2px #16a34a; text-underline-offset: 3px; }
.tok.sense { text-decoration: underline dotted 2px #7c3aed; text-underline-offset: 3px; }
.page-btn { font-size: 12px; padding: 0 6px; margin-left: 6px; color: var(--muted); }
.figure { border:1px dashed var(--line); border-radius:8px; padding:10px; color:var(--muted); cursor:pointer; margin: 12px 0; text-align:center; }
#popup { position:absolute; z-index:10; width:340px; background:#fff; border:1px solid var(--line); border-radius:10px; box-shadow:0 8px 24px rgba(0,0,0,.12); padding:12px; }
#popup .actions, .card .actions { display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }
#phrase-btn { position:absolute; z-index:11; }
#modal { position:fixed; inset:0; background:rgba(0,0,0,.6); display:flex; align-items:center; justify-content:center; z-index:20; }
#modal img { max-width:95vw; max-height:95vh; background:#fff; }
.tabs { display:flex; gap:8px; margin: 8px 0 16px; } .tabs button.on { background:#111827; color:#fff; }
[hidden] { display:none !important; }
```

`app/static/common.js`:
```js
const STATE_ZH = { new: '新词', learning: '正在学', known: '会了', ignored: '忽略' };
const TYPE_ZH = { word: '单词', phrase: '短语', sense: '义项' };

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.body && !(opts.body instanceof FormData)) {
    init.body = JSON.stringify(opts.body);
    init.headers = { 'Content-Type': 'application/json' };
  }
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = await r.text();
    try { msg = JSON.parse(msg).detail || msg; } catch (_) {}
    alert('出错了：' + msg);
    throw new Error(msg);
  }
  return r.json();
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith('on')) node[k] = v; else node.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function speak(text) {
  const u = new SpeechSynthesisUtterance(text);
  u.lang = 'en-US';
  speechSynthesis.cancel();
  speechSynthesis.speak(u);
}

function nav(active) {
  const links = [['/', '文章', 'index'], ['/review', '复习', 'review'], ['/vocab', '词库', 'vocab']];
  document.getElementById('nav').append(...links.map(([href, label, key]) =>
    el('a', { href, class: key === active ? 'on' : null }, label)));
}
```

`app/static/index.html`:
```html
<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>正在读</title><link rel="stylesheet" href="/static/app.css"></head>
<body><header id="nav"></header>
<main>
  <h1>正在读</h1>
  <div class="card">
    <input type="file" id="file" accept=".pdf,.docx,.md,.markdown,.txt,.png,.jpg,.jpeg,.webp,.bmp">
    <button class="primary" id="upload">添加文章</button>
    <span class="hint" id="upload-hint"></span>
  </div>
  <div id="list"></div>
</main>
<script src="/static/common.js"></script><script src="/static/index.js"></script>
</body></html>
```

`app/static/index.js`:
```js
nav('index');
const STAGE_ZH = {
  new: '处理中', needs_ocr: '待识别文字（在 Claude Code 运行 /prep）', select: '待选词',
  needs_prep: '待讲解（在 Claude Code 运行 /prep）', study: '可预习 / 阅读',
};

async function load() {
  const list = document.getElementById('list');
  const arts = await api('/api/articles');
  list.innerHTML = '';
  if (!arts.length) list.append(el('p', { class: 'hint' }, '还没有文章，先添加一篇吧。'));
  for (const a of arts) {
    list.append(el('div', { class: 'card' },
      el('div', { class: 'head' },
        el('a', { href: `/article?slug=${a.slug}`, class: 'word' }, a.title),
        el('span', { class: 'badge' }, STAGE_ZH[a.stage] || a.stage),
        a.finished ? el('span', { class: 'badge' }, '已读完') : null,
        el('span', { style: 'flex:1' }),
        el('button', { onclick: async () => {
          if (!confirm(`删除《${a.title}》？词库里的单词和复习进度会保留。`)) return;
          await api(`/api/articles/${a.slug}`, { method: 'DELETE' });
          load();
        } }, '删除'))));
  }
}

document.getElementById('upload').onclick = async () => {
  const f = document.getElementById('file').files[0];
  if (!f) return alert('先选择文件');
  const hint = document.getElementById('upload-hint');
  hint.textContent = '解析中…（论文可能需要几十秒）';
  const fd = new FormData();
  fd.append('file', f);
  try {
    const meta = await api('/api/articles', { method: 'POST', body: fd });
    location.href = `/article?slug=${meta.slug}`;
  } finally { hint.textContent = ''; }
};

load();
```

`app/static/review.html`:
```html
<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>复习</title><link rel="stylesheet" href="/static/app.css"></head>
<body><header id="nav"></header>
<main><h1>今日复习</h1><p class="hint">空格 = 显示答案，1 忘了 / 2 模糊 / 3 记得</p><div id="main"></div></main>
<script src="/static/common.js"></script><script src="/static/review.js"></script>
</body></html>
```

`app/static/review.js`:
```js
nav('review');
let queue = [], cur = null, revealed = false;
const box = document.getElementById('main');

async function load() { queue = await api('/api/review/due'); next(); }

function next() {
  box.innerHTML = '';
  revealed = false;
  cur = queue.shift();
  if (!cur) { box.append(el('p', {}, '今天没有要复习的了 🎉')); return; }
  box.append(el('p', { class: 'hint' }, `剩余 ${queue.length + 1}`));
  const card = el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word big' }, cur.display),
      cur.type !== 'word' ? el('span', { class: 'badge' }, TYPE_ZH[cur.type]) : null,
      el('button', { onclick: () => speak(cur.speak) }, '🔊')),
    cur.example ? el('div', { class: 'ex' }, cur.example) : null,
    cur.source ? el('div', { class: 'meta' }, '来自：' + cur.source) : null);
  const show = el('button', { class: 'primary', onclick: () => reveal(card, show) }, '显示答案');
  card.append(show);
  box.append(card);
  speak(cur.speak);
}

function reveal(card, show) {
  if (revealed) return;
  revealed = true;
  show.remove();
  card.append(
    cur.phonetic ? el('div', { class: 'phon' }, `/${cur.phonetic}/`) : null,
    el('div', { class: 'meaning' }, cur.meaning || '（暂无讲解）'),
    cur.note ? el('div', { class: 'note' }, cur.note) : null,
    cur.dict ? el('div', { class: 'dict' }, '词典：' + cur.dict) : null,
    el('div', { class: 'actions' },
      ...[[1, '忘了'], [2, '模糊'], [3, '记得']].map(([r, label]) =>
        el('button', { class: r === 3 ? 'primary' : null, onclick: () => rate(r) }, `${r} ${label}`))));
}

async function rate(r) {
  if (!cur || !revealed) return;
  await api(`/api/review/${cur.id}`, { method: 'POST', body: { rating: r } });
  next();
}

document.addEventListener('keydown', (e) => {
  if (!cur) return;
  if (e.key === ' ') { e.preventDefault(); const b = box.querySelector('button.primary'); if (!revealed && b) b.click(); }
  if (['1', '2', '3'].includes(e.key)) rate(Number(e.key));
});

load();
```

`app/static/vocab.html`:
```html
<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>词库</title><link rel="stylesheet" href="/static/app.css"></head>
<body><header id="nav"></header>
<main>
  <h1>词库</h1>
  <p class="hint" id="stats"></p>
  <div class="card">
    <input id="q" placeholder="搜索（前缀）">
    <select id="type"><option value="">全部类型</option><option value="word">单词</option><option value="phrase">短语</option><option value="sense">义项</option></select>
    <select id="state"><option value="">全部状态</option><option value="new">新词</option><option value="learning">正在学</option><option value="known">会了</option><option value="ignored">忽略</option></select>
  </div>
  <table><thead><tr><th>词条</th><th>类型</th><th>状态</th><th>释义（点击编辑）</th><th></th></tr></thead><tbody id="rows"></tbody></table>
  <button id="more" hidden>加载更多</button>
</main>
<script src="/static/common.js"></script><script src="/static/vocab.js"></script>
</body></html>
```

`app/static/vocab.js`:
```js
nav('vocab');
const $ = (id) => document.getElementById(id);
let offset = 0;

function fmtStats(stats) {
  return Object.entries(stats).map(([type, s]) =>
    `${TYPE_ZH[type]}：` + Object.entries(s).map(([st, n]) => `${STATE_ZH[st]} ${n}`).join('，')).join('　｜　') || '词库是空的';
}

function row(e) {
  const sel = el('select', { onchange: () => api(`/api/entries/${e.id}/state`, { method: 'POST', body: { state: sel.value } }) },
    ...Object.keys(STATE_ZH).map((s) => el('option', { value: s, selected: s === e.state }, STATE_ZH[s])));
  const meaning = el('td', { title: '点击编辑', style: 'cursor:pointer', onclick: async () => {
    const m = prompt(`「${e.display}」的释义`, e.meaning);
    if (m === null) return;
    await api(`/api/entries/${e.id}/meaning`, { method: 'POST', body: { meaning: m, note: e.note } });
    e.meaning = m;
    meaning.textContent = m;
  } }, e.meaning);
  const tr = el('tr', {}, el('td', {}, e.display), el('td', {}, TYPE_ZH[e.type]), el('td', {}, sel), meaning,
    el('td', {}, el('button', { onclick: async () => {
      if (!confirm(`删除「${e.display}」？`)) return;
      await api(`/api/entries/${e.id}`, { method: 'DELETE' });
      tr.remove();
    } }, '删除')));
  return tr;
}

async function load(reset = true) {
  if (reset) { offset = 0; $('rows').innerHTML = ''; }
  const params = new URLSearchParams({ q: $('q').value.trim(), type: $('type').value, state: $('state').value, offset });
  const d = await api('/api/vocab?' + params);
  $('stats').textContent = fmtStats(d.stats);
  d.items.forEach((e) => $('rows').append(row(e)));
  offset += d.items.length;
  $('more').hidden = d.items.length < 50;
}

let timer;
$('q').oninput = () => { clearTimeout(timer); timer = setTimeout(load, 250); };
$('type').onchange = () => load();
$('state').onchange = () => load();
$('more').onclick = () => load(false);
load();
```

- [ ] **Step 2: Run tests** — `.venv/Scripts/python -m pytest tests/ -q` → all PASS
- [ ] **Step 3: Manual check** — `.venv/Scripts/python -m app.cli serve`, open http://127.0.0.1:8765: home renders, upload a .txt, redirected to `/article?slug=...` (blank until Task 13); `/review` shows "今天没有要复习的了"; `/vocab` shows stats after a selection. Stop the server.
- [ ] **Step 4: Commit** — `git add -A && git commit -m "feat: home, review and vocabulary pages"`

---

### Task 13: Frontend — article page (select / wait / study / read)

**Files:**
- Create: `app/static/article.html`, `app/static/article.js`
- Test: manual end-to-end (Step 2)

**Interfaces:**
- Consumes: `common.js` globals; API routes from Task 11.

- [ ] **Step 1: Write files**

`app/static/article.html`:
```html
<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>文章</title><link rel="stylesheet" href="/static/app.css"></head>
<body><header id="nav"></header>
<div class="wrap">
  <h1 id="title"></h1>
  <div class="tabs" id="tabs" hidden><button data-tab="study">预习</button><button data-tab="read">阅读</button></div>
  <div id="main">加载中…</div>
</div>
<div id="popup" hidden></div>
<button id="phrase-btn" class="primary" hidden>加为短语</button>
<div id="modal" hidden></div>
<script src="/static/common.js"></script><script src="/static/article.js"></script>
</body></html>
```

`app/static/article.js`:
```js
nav('index');
const slug = new URLSearchParams(location.search).get('slug');
const main = document.getElementById('main');
const popup = document.getElementById('popup');
const phraseBtn = document.getElementById('phrase-btn');
const modal = document.getElementById('modal');
let tab = sessionStorage.getItem('tab:' + slug) || 'study';

async function load() {
  const meta = await api(`/api/articles/${slug}`);
  document.getElementById('title').textContent = meta.title;
  document.title = meta.title;
  const tabs = document.getElementById('tabs');
  tabs.hidden = meta.stage !== 'study';
  tabs.querySelectorAll('button').forEach((b) => {
    b.classList.toggle('on', b.dataset.tab === tab);
    b.onclick = () => { tab = b.dataset.tab; sessionStorage.setItem('tab:' + slug, tab); load(); };
  });
  if (meta.stage === 'select') return renderSelect();
  if (meta.stage === 'needs_ocr' || meta.stage === 'needs_prep') return renderWaiting(meta.stage);
  if (meta.stage === 'study') return tab === 'read' ? renderRead() : renderStudy();
  main.textContent = '处理中…';
}

// ---------- select ----------
async function renderSelect() {
  const d = await api(`/api/articles/${slug}/candidates`);
  main.innerHTML = '';
  main.append(el('p', { class: 'hint' },
    `勾选你不会的词（已按难度排序，生僻词在前）。未勾选的候选词会记为"会了"，未勾选的专有名词会记为"忽略"。`));
  const section = (title, items, name) => [
    el('h2', {}, `${title}（${items.length}）`),
    el('div', { class: 'cands' }, ...items.map((c) => el('label', { class: 'cand', title: c.translation || '' },
      el('input', { type: 'checkbox', name, value: c.lemma }),
      el('b', {}, c.lemma),
      el('span', { class: 'meta' }, [c.forms.join(', '), `×${c.count}`, ...c.tags].join('  ')),
      el('div', { class: 'ex' }, c.example)))),
  ];
  main.append(...section('候选词', d.words, 'w'), ...section('可能是专有名词', d.proper, 'p'));
  main.append(el('p', {}, el('button', { class: 'primary', onclick: async () => {
    const pick = (n) => [...main.querySelectorAll(`input[name=${n}]:checked`)].map((i) => i.value);
    const selected = pick('w'), proper_selected = pick('p');
    if (!confirm(`选了 ${selected.length + proper_selected.length} 个生词，其余记为"会了 / 忽略"。确定提交？`)) return;
    await api(`/api/articles/${slug}/selection`, { method: 'POST', body: { selected, proper_selected } });
    load();
  } }, '提交选词')));
}

function renderWaiting(stage) {
  main.innerHTML = '';
  main.append(el('div', { class: 'card' },
    el('p', {}, `请在 Claude Code 中运行 /prep（${stage === 'needs_ocr' ? '识别图片文字' : '生成生词讲解、短语和熟词僻义'}）。`),
    el('button', { class: 'primary', onclick: load }, '完成了，刷新')));
}

// ---------- study ----------
async function renderStudy() {
  const d = await api(`/api/articles/${slug}/study`);
  const showNote = localStorage.getItem('showNote') !== '0';
  main.innerHTML = '';
  const fresh = d.words.filter((w) => w.state === 'new');
  main.append(el('p', {},
    el('label', {}, el('input', { type: 'checkbox', checked: showNote, onchange: (e) => {
      localStorage.setItem('showNote', e.target.checked ? '1' : '0'); renderStudy();
    } }), ' 显示词根 / 记忆提示'),
    fresh.length ? el('button', { style: 'margin-left:12px', onclick: async () => {
      for (const w of fresh) await api(`/api/entries/${w.id}/study`, { method: 'POST' });
      renderStudy();
    } }, `全部标为学过（${fresh.length}）`) : null));
  main.append(el('h2', {}, `生词（${d.words.length}）`), ...d.words.map((w) => wordCard(w, showNote)));
  if (d.phrases.length) main.append(el('h2', {}, '短语候选'), ...d.phrases.map((p) => candCard('phrase', p, p.text, showNote)));
  if (d.senses.length) main.append(el('h2', {}, '熟词僻义候选'), ...d.senses.map((s) => candCard('sense', s, s.word, showNote)));
  main.append(el('p', {}, el('button', { class: 'primary', onclick: () => document.querySelector('[data-tab=read]').click() }, '去读原文 →')));
}

function wordCard(w, showNote) {
  return el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word' }, w.text),
      w.phonetic ? el('span', { class: 'phon' }, `/${w.phonetic}/`) : null,
      el('button', { onclick: () => speak(w.text) }, '🔊'),
      el('span', { class: `badge st-${w.state}` }, STATE_ZH[w.state])),
    el('div', { class: 'meaning' }, w.meaning || '（暂无讲解）'),
    w.example ? el('div', { class: 'ex' }, w.example) : null,
    showNote && w.note ? el('div', { class: 'note' }, w.note) : null,
    w.dict ? el('div', { class: 'dict' }, '词典：' + w.dict) : null,
    w.state === 'new' ? el('div', { class: 'actions' }, el('button', { class: 'primary', onclick: async () => {
      await api(`/api/entries/${w.id}/study`, { method: 'POST' }); renderStudy();
    } }, '学过了')) : null);
}

function candCard(kind, c, title, showNote) {
  const decide = async (add) => {
    await api(`/api/articles/${slug}/candidates/${kind}/${c.index}`, { method: 'POST', body: { add } });
    renderStudy();
  };
  return el('div', { class: 'card' },
    el('div', { class: 'head' },
      el('b', { class: 'word' }, title),
      kind === 'phrase' ? el('span', { class: 'badge' }, c.kind) : null,
      el('button', { onclick: () => speak(title) }, '🔊')),
    el('div', { class: 'meaning' }, c.meaning),
    c.example ? el('div', { class: 'ex' }, c.example) : null,
    showNote && c.note ? el('div', { class: 'note' }, c.note) : null,
    c.status ? el('span', { class: 'badge' }, c.status === 'added' ? '已加入' : '已跳过')
      : el('div', { class: 'actions' },
        el('button', { class: 'primary', onclick: () => decide(true) }, '加入'),
        el('button', { onclick: () => decide(false) }, '跳过')));
}

// ---------- read ----------
async function renderRead() {
  const d = await api(`/api/articles/${slug}/read`);
  const y = window.scrollY;
  main.innerHTML = '';
  const group = (list) => list.reduce((m, x) => ((m[x.para] ||= []).push(x), m), {});
  const phraseAt = group(d.phrases), senseAt = group(d.senses);
  for (const p of d.paragraphs) {
    if (['figure', 'table', 'formula'].includes(p.kind)) {
      const label = { figure: '图', table: '表格', formula: '公式' }[p.kind];
      main.append(el('div', { class: 'figure', onclick: p.image ? () => showImage(p.image) : null },
        `[${label}]${p.image ? ' 点击查看' : ''}`));
      continue;
    }
    const refs = d.refs_start !== null && p.id >= d.refs_start;
    const node = el(p.kind === 'heading' ? 'h2' : 'p', { class: `para ${p.kind}${refs ? ' refs' : ''}`, 'data-para': p.id });
    renderTokens(node, p, d.tokens[p.id] || [], d.states, phraseAt[p.id] || [], senseAt[p.id] || []);
    if (p.page) node.append(el('button', { class: 'page-btn', onclick: () => showImage(`pages/page-${p.page}.png`) }, '原页'));
    main.append(node);
  }
  main.append(el('p', {}, el('button', { class: 'primary', onclick: finish }, '读完了')));
  window.scrollTo(0, y);
}

function renderTokens(node, p, toks, states, phrases, senses) {
  let pos = 0;
  const text = p.text;
  for (const t of toks) {
    if (t.s > pos) node.append(text.slice(pos, t.s));
    const st = states[t.l];
    const ph = phrases.filter((x) => t.s >= x.s && t.e <= x.e);
    const se = senses.find((x) => x.s === t.s);
    const cls = ['tok'];
    if (st && (st.state === 'new' || st.state === 'learning')) cls.push('st-' + st.state);
    if (ph.length) cls.push('in-phrase');
    if (se) cls.push('sense');
    const span = el('span', { class: cls.join(' '), 'data-s': t.s, 'data-e': t.e }, text.slice(t.s, t.e));
    span.onclick = (ev) => openPopup(ev, t, st, ph, se);
    node.append(span);
    pos = t.e;
  }
  if (pos < text.length) node.append(text.slice(pos));
}

async function openPopup(ev, t, st, phrases, sense) {
  ev.stopPropagation();
  if (!getSelection().isCollapsed) return;
  const info = await api(`/api/dict/${encodeURIComponent(t.l)}`);
  const e = info.entry;
  popup.innerHTML = '';
  const act = (action) => async () => {
    await api(`/api/articles/${slug}/mark`, { method: 'POST', body: { lemma: t.l, sentence: t.n, action } });
    popup.hidden = true;
    renderRead();
  };
  popup.append(
    el('div', { class: 'head' },
      el('b', { class: 'word' }, t.l),
      info.dict && info.dict.phonetic ? el('span', { class: 'phon' }, `/${info.dict.phonetic}/`) : null,
      el('button', { onclick: () => speak(t.l) }, '🔊'),
      e ? el('span', { class: `badge st-${e.state}` }, STATE_ZH[e.state]) : null),
    e && e.meaning ? el('div', { class: 'meaning' }, e.meaning) : null,
    info.dict ? el('div', { class: 'dict' }, info.dict.translation) : null,
    ...info.senses.map((s) => el('div', { class: 'note' }, `义项：${s.meaning || '（待讲解）'}`)),
    ...phrases.map((p) => el('div', { class: 'note' }, `短语 ${p.text}：${p.meaning || '（待讲解）'}`)),
    el('div', { class: 'actions' },
      el('button', { onclick: act('unknown') }, '不会'),
      el('button', { onclick: act('known') }, '会了'),
      el('button', { onclick: act('ignored') }, '忽略'),
      el('button', { onclick: act('sense') }, '这个意思我不懂')));
  popup.style.top = ev.pageY + 14 + 'px';
  popup.style.left = Math.max(8, Math.min(ev.pageX - 20, window.innerWidth - 360)) + 'px';
  popup.hidden = false;
  const ids = [st && st.state === 'learning' ? st.id : null,
    ...phrases.filter((p) => p.state === 'learning').map((p) => p.id),
    sense ? sense.id : null].filter(Boolean);
  for (const id of ids) api(`/api/articles/${slug}/clicked`, { method: 'POST', body: { entry_id: id } });
}

document.addEventListener('click', (ev) => { if (!popup.contains(ev.target)) popup.hidden = true; });

document.addEventListener('mouseup', (ev) => {
  if (ev.target === phraseBtn) return;
  const sel = getSelection();
  phraseBtn.hidden = true;
  if (!sel.rangeCount || sel.isCollapsed) return;
  const range = sel.getRangeAt(0);
  const anchor = range.commonAncestorContainer;
  const para = (anchor.nodeType === 1 ? anchor : anchor.parentElement).closest('[data-para]');
  if (!para) return;
  const toks = [...para.querySelectorAll('.tok')].filter((s) => range.intersectsNode(s));
  if (toks.length < 2) return;
  phraseBtn.style.top = ev.pageY + 10 + 'px';
  phraseBtn.style.left = ev.pageX + 'px';
  phraseBtn.hidden = false;
  phraseBtn.onclick = async () => {
    await api(`/api/articles/${slug}/phrases`, { method: 'POST', body: {
      para: Number(para.dataset.para), start: Number(toks[0].dataset.s), end: Number(toks[toks.length - 1].dataset.e) } });
    phraseBtn.hidden = true;
    sel.removeAllRanges();
    renderRead();
  };
});

function showImage(path) {
  modal.innerHTML = '';
  modal.append(el('img', { src: `/api/articles/${slug}/file/${path}` }));
  modal.hidden = false;
  modal.onclick = () => { modal.hidden = true; };
}

async function finish() {
  const r = await api(`/api/articles/${slug}/done`, { method: 'POST' });
  alert(`已记录 ${r.reviewed} 个词条的阅读复习。读完的文章可以回首页删除。`);
}

load();
```

- [ ] **Step 2: Manual end-to-end check** (server running via `.venv/Scripts/python -m app.cli serve`):
  1. Upload a short .txt → select page lists candidates; check 2 words, submit → waiting card.
  2. In Claude Code run `/prep` → it writes prep.json and imports. Click "完成了，刷新" → study page shows word cards with meanings, phrase/sense candidates; "学过了" flips badge to 正在学; 加入 a phrase.
  3. 阅读 tab: studied words highlighted blue, added phrase underlined green; click a word → popup with dictionary info; "不会" on a plain word turns it blue; drag-select two words → "加为短语" works; "原页" only appears for PDFs.
  4. Upload a real two-column PDF paper: figures appear as "[图] 点击查看" and open the cropped image; References section is gray and its names were not candidates.
  5. Upload a phone photo of text → stage 待识别; `/prep` OCRs; select page appears.
  6. `/vocab`: stats and editing work. `/review`: empty today (first due in 2 days). To check review UI now, temporarily run `.venv/Scripts/python -c "import sqlite3; c=sqlite3.connect('data/vocab.db'); c.execute(\"UPDATE entries SET due='2000-01-01T00:00:00+00:00' WHERE state='learning'\"); c.commit()"`, then review cards and rate with keys 1/2/3.
  Fix any bug found before committing (use superpowers:systematic-debugging).
- [ ] **Step 3: Commit** — `git add -A && git commit -m "feat: article page with selection, study and annotated reading"`

---

### Task 14: README

**Files:**
- Create: `README.md`

- [ ] **Step 1: Write** `README.md`

````markdown
# 英文阅读生词助手

读之前先学生词，再读带标注的原文；所有词条与复习进度保存在 `data/vocab.db`。

## 安装（一次）
```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python -m spacy download en_core_web_sm
.venv/Scripts/python scripts/build_ecdict.py      # 下载并构建离线词典
```

## 日常使用
1. `.venv/Scripts/python -m app.cli serve`，打开 http://127.0.0.1:8765
2. 添加文章（PDF / Word / md / txt / 图片）→ 勾选不会的词 → 提交
3. 在 Claude Code 里运行 `/prep`（图片/扫描件也靠它识别文字）
4. 回网页：预习 → 阅读 → 读完了 → 删除文章
5. 每天到「复习」页复习

## 备份
复制 `data/vocab.db` 即可。

## 测试
`.venv/Scripts/python -m pytest`
````

- [ ] **Step 2: Commit** — `git add -A && git commit -m "docs: README"`

---

## Self-Review Notes

- Spec coverage: workflow §3 → Tasks 6/8/9/10/13; data model §4 → Tasks 1/2; states §5 → Tasks 2/3/9; FSRS §6 → Task 3/9/12; papers §7 → Tasks 5/6/13; UI §8 → Tasks 12/13; dictionary/pronunciation → Task 4/12/13. Out-of-scope items untouched.
- Missing meanings for user-flagged words/phrases/senses are filled by `/prep` step 4 (Task 10).
- Names cross-checked: `start_learning`, `rate`, `apply_encounters`, `word_rows`, `word_ids`, `study_state.json` keys `phrase`/`sense`, `local_senses.json`, `prep_clean.json`.
