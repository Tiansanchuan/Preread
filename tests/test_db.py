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
