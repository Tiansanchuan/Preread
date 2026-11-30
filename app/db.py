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
  sentence TEXT NOT NULL, created_at TEXT NOT NULL,
  translation TEXT NOT NULL DEFAULT ''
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
    _migrate(conn)
    return conn


def _migrate(conn) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(occurrences)")}
    if "translation" not in cols:
        with conn:
            conn.execute("ALTER TABLE occurrences ADD COLUMN translation TEXT NOT NULL DEFAULT ''")
