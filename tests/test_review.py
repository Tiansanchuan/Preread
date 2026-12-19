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
