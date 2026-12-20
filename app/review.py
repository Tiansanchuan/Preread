from datetime import datetime, time, timedelta, timezone

from fsrs import Card, Rating, Scheduler

from . import vocab
from .config import DAILY_NEW_LIMIT, DAILY_REVIEW_LIMIT, GRADUATE_DAYS, NEW_SHARES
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
        if entry["state"] == "new":  # counts towards the daily limit of new words
            conn.execute("INSERT INTO review_log(entry_id,rating,kind,reviewed_at) VALUES (?,0,'new',?)",
                         (entry["id"], ts))
        conn.execute("INSERT INTO review_log(entry_id,rating,kind,reviewed_at) VALUES (?,?,?,?)",
                     (entry["id"], rating, kind, ts))
    return {"id": entry["id"], "state": state, "due": due}


def start_learning(conn, entry_id, now=None) -> dict:
    """Jump the queue of new words: due at once, with no FSRS rating: reading an explanation is not recall, so the first
    review (the same day) is what sets the interval."""
    now = _now(now)
    e = vocab.get_entry(conn, entry_id)
    if e is None:
        raise KeyError(entry_id)
    if e["state"] == "learning":
        return {"id": e["id"], "state": e["state"], "due": e["due"]}
    ts = now_iso(now)
    with conn:
        conn.execute("UPDATE entries SET state='learning', fsrs_card=NULL, due=?, updated_at=? WHERE id=?",
                     (ts, ts, entry_id))
        conn.execute("INSERT INTO review_log(entry_id,rating,kind,reviewed_at) VALUES (?,0,'study',?)", (entry_id, ts))
    return {"id": entry_id, "state": "learning", "due": ts}


def undo_study(conn, entry_id) -> None:
    """Revert start_learning: back to 'new', allowed only while no real review happened yet."""
    e = vocab.get_entry(conn, entry_id)
    if not e or e["state"] != "learning":
        raise ValueError("entry is not being learned")
    kinds = {r[0] for r in conn.execute("SELECT kind FROM review_log WHERE entry_id=?", (entry_id,))}
    if kinds - {"study"}:
        raise ValueError("already reviewed; cannot undo")
    with conn:
        conn.execute("DELETE FROM review_log WHERE entry_id=?", (entry_id,))
        conn.execute("UPDATE entries SET state='new', fsrs_card=NULL, due=NULL, updated_at=? WHERE id=?",
                     (now_iso(), entry_id))


def rate(conn, entry_id, rating, kind="review", now=None) -> dict:
    now = _now(now)
    e = vocab.get_entry(conn, entry_id)
    if e is None:
        raise KeyError(entry_id)
    if e["state"] not in ("new", "learning"):
        raise ValueError(f"entry {entry_id} is {e['state']}, not new or learning")
    # a new word may carry an old card from before it was reset: start over
    card = Card.from_json(e["fsrs_card"]) if e["state"] == "learning" and e["fsrs_card"] else Card(due=now)
    return _apply(conn, e, card, rating, kind, now)


def day_start(now, tz=None) -> datetime:
    """Midnight of `now`'s day in `tz` (default: the computer's zone; the server sets TZ)."""
    midnight = datetime.combine(now.astimezone(tz).date(), time())
    return midnight.replace(tzinfo=tz) if tz else midnight.astimezone()


def is_due(entry, now=None) -> bool:
    """May be rated now: a due word, or an explained new word waiting for its first review."""
    if entry["state"] == "new":
        return bool(entry["meaning"])
    return entry["state"] == "learning" and entry["due"] <= now_iso(_now(now))


def _new_entries(conn, n) -> list[dict]:
    """The next n explained new entries, those met most recently first: words, with phrases and
    senses spread evenly among them. When one type runs out, the others fill its places."""
    def top(type_):
        return [dict(r) for r in conn.execute(
            "SELECT * FROM entries e WHERE state='new' AND meaning != '' AND type=? ORDER BY COALESCE("
            "(SELECT MAX(created_at) FROM occurrences o WHERE o.entry_id=e.id), created_at) DESC, id LIMIT ?", (type_, n))]
    pool = {t: top(t) for t in vocab.TYPES}
    take = {t: min(len(pool[t]), round(n * NEW_SHARES.get(t, 0))) for t in pool}
    for t in pool:  # words first
        take[t] = min(len(pool[t]), take[t] + n - sum(take.values()))
    placed = [((i + 0.5) / take[t], e) for t in pool for i, e in enumerate(pool[t][:take[t]])]
    return [e for _, e in sorted(placed, key=lambda x: x[0])]


def due_entries(conn, limit=DAILY_REVIEW_LIMIT, now=None, new_limit=DAILY_NEW_LIMIT, extra=0) -> list[dict]:
    """Due words first, then explained new entries.
    extra: the user asks for this many more; the daily limits do not apply."""
    now = _now(now)
    today = now_iso(day_start(now))

    def done(kind):
        return conn.execute("SELECT COUNT(*) FROM review_log WHERE kind=? AND reviewed_at >= ?",
                            (kind, today)).fetchone()[0]

    remaining = extra or max(0, limit - done("review"))
    out = [dict(r) for r in conn.execute(
        "SELECT * FROM entries WHERE state='learning' AND due <= ? ORDER BY due, id LIMIT ?",
        (now_iso(now), remaining))]
    n_new = remaining - len(out) if extra else max(0, min(remaining - len(out), new_limit - done("new")))
    return out + _new_entries(conn, n_new)


def rated_today(conn, now=None) -> list[dict]:
    """Entries the user rated today, one row each with the last rating; the weakest first, then the latest.
    Only kind 'review': clicks while studying or reading and automatic encounters are not recall."""
    return [dict(r) for r in conn.execute(
        "SELECT e.*, l.rating FROM review_log l JOIN entries e ON e.id=l.entry_id WHERE l.id IN "
        "(SELECT MAX(id) FROM review_log WHERE kind='review' AND reviewed_at >= ? GROUP BY entry_id)"
        " ORDER BY l.rating, l.id DESC", (now_iso(day_start(_now(now))),))]


def ready_count(conn, now=None) -> int:
    """Everything that could be reviewed now, without the daily limits."""
    return conn.execute("SELECT COUNT(*) FROM entries WHERE (state='new' AND meaning != '')"
                        " OR (state='learning' AND due <= ?)", (now_iso(_now(now)),)).fetchone()[0]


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
