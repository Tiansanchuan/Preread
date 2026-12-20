from datetime import datetime, timedelta, timezone

import pytest

from app import review, vocab
from app.db import now_iso

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _due(conn, i):
    return datetime.fromisoformat(vocab.get_entry(conn, i)["due"])


def test_start_learning_is_due_the_same_day(conn):
    a = vocab.create_entry(conn, "word", "alpha", "new")
    b = vocab.create_entry(conn, "word", "beta", "known")
    review.start_learning(conn, a, now=T0)
    review.start_learning(conn, b, now=T0)
    assert vocab.get_entry(conn, a)["state"] == "learning"
    assert [e["id"] for e in review.due_entries(conn, now=T0)] == [a, b]
    before = vocab.get_entry(conn, a)["due"]
    review.start_learning(conn, a, now=T0 + timedelta(hours=1))
    assert vocab.get_entry(conn, a)["due"] == before
    assert conn.execute("SELECT COUNT(*) FROM review_log").fetchone()[0] == 2
    # the first review sets the interval
    review.rate(conn, a, review.GOOD, now=T0)
    review.rate(conn, b, review.AGAIN, now=T0)
    assert _due(conn, a) - T0 == timedelta(days=2)
    assert _due(conn, b) - T0 == timedelta(days=1)


def test_rated_today_lists_only_real_reviews(conn):
    ids = {w: vocab.create_entry(conn, "word", w, "new") for w in
           ("good", "again", "twice", "studied", "read", "met", "yesterday")}
    review.rate(conn, ids["yesterday"], review.GOOD, now=T0 - timedelta(days=1))
    for w in ("studied", "read", "met", "twice"):
        review.start_learning(conn, ids[w], now=T0)
    review.rate(conn, ids["read"], review.AGAIN, kind="read", now=T0)
    review.rate(conn, ids["met"], review.GOOD, kind="encounter", now=T0)
    review.rate(conn, ids["twice"], review.AGAIN, now=T0)
    review.rate(conn, ids["again"], review.AGAIN, now=T0)
    review.rate(conn, ids["good"], review.GOOD, now=T0)
    review.rate(conn, ids["twice"], review.HARD, now=T0)
    assert [(e["text"], e["rating"]) for e in review.rated_today(conn, now=T0)] == [
        ("again", 1), ("twice", 2), ("good", 3)]


def test_relearning_a_graduated_word_starts_over(conn):
    a = vocab.create_entry(conn, "word", "alpha", "new")
    review.start_learning(conn, a, now=T0)
    while vocab.get_entry(conn, a)["state"] == "learning":
        review.rate(conn, a, review.GOOD, now=_due(conn, a))
    later = T0 + timedelta(days=100)
    review.start_learning(conn, a, now=later)
    review.rate(conn, a, review.GOOD, now=later)
    assert _due(conn, a) - later == timedelta(days=2)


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
    assert review.due_entries(conn, now=T0 - timedelta(hours=1)) == []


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


def test_daily_cap_counts_todays_reviews(conn):
    ids = []
    for w in ["a1", "a2", "a3"]:
        i = vocab.create_entry(conn, "word", w, "new")
        review.start_learning(conn, i, now=T0)
        ids.append(i)
    later = T0 + timedelta(days=5)
    assert len(review.due_entries(conn, limit=2, now=later)) == 2
    review.rate(conn, ids[0], review.GOOD, now=later)
    # one review already done today -> only 1 left of the cap of 2
    assert len(review.due_entries(conn, limit=2, now=later)) == 1
    review.rate(conn, ids[1], review.GOOD, now=later)
    assert review.due_entries(conn, limit=2, now=later) == []
    # next day the cap resets
    assert len(review.due_entries(conn, limit=2, now=later + timedelta(days=1))) >= 1


def test_daily_cap_resets_at_local_midnight(conn):
    est = timezone(timedelta(hours=-5))
    # 20:00 in New York is already the next day in UTC
    assert review.day_start(datetime(2026, 1, 2, 1, 0, tzinfo=timezone.utc), est) == datetime(2026, 1, 1, tzinfo=est)
    ids = [vocab.create_entry(conn, "word", w, "new") for w in ("a1", "a2")]
    for i in ids:
        review.start_learning(conn, i, now=T0)
    midnight = datetime(2026, 1, 10).astimezone().astimezone(timezone.utc)  # midnight on this computer
    review.rate(conn, ids[0], review.AGAIN, now=midnight - timedelta(minutes=1))
    assert review.due_entries(conn, limit=1, now=midnight - timedelta(seconds=30)) == []
    assert [e["id"] for e in review.due_entries(conn, limit=1, now=midnight)] == [ids[1]]


def _new(conn, word, seen, meaning="m"):
    i = vocab.create_entry(conn, "word", word, "new", meaning=meaning)
    conn.execute("UPDATE entries SET created_at=? WHERE id=?", (now_iso(seen), i))
    conn.commit()
    return i


def test_new_words_join_after_due_ones_newest_first(conn):
    old, recent = _new(conn, "old", T0 - timedelta(days=9)), _new(conn, "recent", T0)
    _new(conn, "unexplained", T0, meaning="")
    due = vocab.create_entry(conn, "word", "due", "new")
    review.start_learning(conn, due, now=T0)
    assert [e["id"] for e in review.due_entries(conn, now=T0)] == [due, recent, old]
    assert [e["id"] for e in review.due_entries(conn, limit=2, now=T0)] == [due, recent]
    assert review.ready_count(conn, now=T0) == 3
    # met again in a newer article: moves to the front
    conn.execute("INSERT INTO occurrences(entry_id,source,sentence,created_at) VALUES (?,'s','x',?)",
                 (old, now_iso(T0 + timedelta(hours=1))))
    assert [e["id"] for e in review.due_entries(conn, now=T0)] == [due, old, recent]


def test_first_rating_starts_learning_and_uses_the_daily_new_limit(conn):
    a, b, c = (_new(conn, w, T0) for w in ("a1", "a2", "a3"))
    assert review.rate(conn, a, review.AGAIN, now=T0)["state"] == "learning"
    assert not review.is_due(vocab.get_entry(conn, a), now=T0)  # a retry does not count twice
    assert [e["id"] for e in review.due_entries(conn, now=T0, new_limit=2)] == [b]
    # put in by hand: not part of the limit
    review.start_learning(conn, c, now=T0)
    review.rate(conn, c, review.GOOD, now=T0)
    assert [e["id"] for e in review.due_entries(conn, now=T0, new_limit=2)] == [b]
    assert [e["id"] for e in review.due_entries(conn, now=T0 + timedelta(days=1), new_limit=2)] == [a, b]


def test_new_word_with_an_old_card_starts_over(conn):
    a = _new(conn, "alpha", T0)
    while vocab.get_entry(conn, a)["state"] != "known":
        review.rate(conn, a, review.GOOD, now=_due(conn, a) if vocab.get_entry(conn, a)["due"] else T0)
    vocab.set_state(conn, a, "new")
    later = T0 + timedelta(days=200)
    review.rate(conn, a, review.GOOD, now=later)
    assert _due(conn, a) - later == timedelta(days=2)


def test_noted_entries_become_ignored(tmp_path):
    from app.db import connect
    conn = connect(tmp_path / "v.db")
    i = _new(conn, "alpha", T0)
    with conn:
        conn.execute("UPDATE entries SET state='noted'")
        conn.execute("PRAGMA user_version=1")
    conn.close()
    conn = connect(tmp_path / "v.db")
    assert vocab.get_entry(conn, i)["state"] == "ignored"
    conn.close()


def test_extra_ignores_the_daily_limits(conn):
    ids = [_new(conn, f"w{i}", T0) for i in range(4)]
    review.rate(conn, ids[0], review.GOOD, now=T0)
    assert review.due_entries(conn, limit=1, new_limit=1, now=T0) == []
    assert [e["id"] for e in review.due_entries(conn, limit=1, new_limit=1, now=T0, extra=2)] == ids[1:3]
    # words that are due still come first
    review.start_learning(conn, ids[3], now=T0)
    assert [e["id"] for e in review.due_entries(conn, limit=1, now=T0, extra=2)] == [ids[3], ids[1]]


def test_phrases_are_mixed_into_the_new_words(conn):
    for i in range(20):
        _new(conn, f"w{i}", T0)
        vocab.create_entry(conn, "phrase", f"p {i}", "new", meaning="m")
    types = [e["type"] for e in review.due_entries(conn, new_limit=10, now=T0)]
    assert types.count("phrase") == 2 and types[0] == "word" and "phrase" in types[:4]
    vocab.create_entry(conn, "sense", "w0#1", "new", parent_id=1, meaning="m")
    types = [e["type"] for e in review.due_entries(conn, new_limit=10, now=T0)]
    assert (types.count("word"), types.count("phrase"), types.count("sense")) == (7, 2, 1)
    conn.execute("UPDATE entries SET state='known' WHERE type!='phrase' AND text!='w0'")
    types = [e["type"] for e in review.due_entries(conn, new_limit=10, now=T0)]
    assert sorted(types) == ["phrase"] * 9 + ["word"]
