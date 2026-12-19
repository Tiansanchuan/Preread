from datetime import datetime, time, timedelta, timezone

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


def start_learning(conn, entry_id, now=None) -> dict:
    """Due at once, with no FSRS rating: reading an explanation is not recall, so the first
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
    if e["state"] != "learning":
        raise ValueError(f"entry {entry_id} is {e['state']}, not learning")
    card = Card.from_json(e["fsrs_card"]) if e["fsrs_card"] else Card(due=now)
    return _apply(conn, e, card, rating, kind, now)


def day_start(now, tz=None) -> datetime:
    """Midnight of `now`'s day in `tz` (default: the computer's zone; the server sets TZ)."""
    midnight = datetime.combine(now.astimezone(tz).date(), time())
    return midnight.replace(tzinfo=tz) if tz else midnight.astimezone()


def due_entries(conn, limit=DAILY_REVIEW_LIMIT, now=None) -> list[dict]:
    now = _now(now)
    done = conn.execute("SELECT COUNT(*) FROM review_log WHERE kind='review' AND reviewed_at >= ?",
                        (now_iso(day_start(now)),)).fetchone()[0]
    remaining = max(0, limit - done)
    return [dict(r) for r in conn.execute(
        "SELECT * FROM entries WHERE state='learning' AND due <= ? ORDER BY due, id LIMIT ?",
        (now_iso(now), remaining))]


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
