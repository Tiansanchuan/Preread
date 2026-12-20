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
  updated_at TEXT NOT NULL,
  display TEXT NOT NULL DEFAULT ''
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
  sentence TEXT NOT NULL, created_at TEXT NOT NULL,
  translation TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_occ_entry ON occurrences(entry_id);
CREATE TABLE IF NOT EXISTS review_log (
  id INTEGER PRIMARY KEY, entry_id INTEGER NOT NULL, rating INTEGER NOT NULL,
  kind TEXT NOT NULL, reviewed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS judgments (
  lemma TEXT PRIMARY KEY, known INTEGER NOT NULL, source TEXT NOT NULL, judged_at TEXT NOT NULL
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
    _migrate(conn)
    return conn


def _migrate(conn) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(occurrences)")}
    if "translation" not in cols:
        with conn:
            conn.execute("ALTER TABLE occurrences ADD COLUMN translation TEXT NOT NULL DEFAULT ''")
    if "display" not in {r[1] for r in conn.execute("PRAGMA table_info(entries)")}:
        with conn:
            conn.execute("ALTER TABLE entries ADD COLUMN display TEXT NOT NULL DEFAULT ''")
    if conn.execute("PRAGMA user_version").fetchone()[0] < 1:
        _backfill_judgments(conn)
    if conn.execute("PRAGMA user_version").fetchone()[0] < 2:
        with conn:  # 'noted' (not reviewed but still annotated) was merged into 'ignored'
            conn.execute("UPDATE entries SET state='ignored' WHERE state='noted'")
            conn.execute("PRAGMA user_version=2")


def _backfill_judgments(conn) -> None:
    """Seed the known-word model from existing words. A known word that was ever reviewed
    was learned here, so its original judgment was 'unknown'."""
    ts = now_iso()
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO judgments(lemma, known, source, judged_at)"
            " SELECT e.text, CASE WHEN e.state='known' AND NOT EXISTS"
            "   (SELECT 1 FROM review_log r WHERE r.entry_id=e.id) THEN 1 ELSE 0 END, 'migrate', ?"
            " FROM entries e WHERE e.type='word' AND e.parent_id=0"
            " AND e.state IN ('known','new','learning')", (ts,))
        conn.execute("PRAGMA user_version=1")
