"""Explicit known/unknown decisions — the only training data of the known-word model."""
from . import known_model
from .db import now_iso


def record(conn, items, source) -> None:
    """items: iterable of (lemma, known). Latest decision per lemma wins."""
    ts = now_iso()
    rows = [(lemma.lower(), 1 if known else 0, source, ts) for lemma, known in items]
    with conn:
        conn.executemany(
            "INSERT INTO judgments(lemma, known, source, judged_at) VALUES (?,?,?,?)"
            " ON CONFLICT(lemma) DO UPDATE SET known=excluded.known, source=excluded.source,"
            " judged_at=excluded.judged_at", rows)


def forget(conn, lemma) -> None:
    with conn:
        conn.execute("DELETE FROM judgments WHERE lemma=?", (lemma.lower(),))


def all(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT lemma, known FROM judgments")}


def count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM judgments").fetchone()[0]


def model(conn, dictionary) -> known_model.Model:
    labels = all(conn)
    info = dictionary.lookup_many(labels) if labels else {}
    return known_model.fit([(info[l]["rank"], y) for l, y in labels.items() if l in info])
