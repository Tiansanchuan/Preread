"""Optional vocabulary test: asks words where the known-word curve is least sure."""
import bisect
import math
import random

from . import judgments, vocab

UNCERTAIN = (0.3, 0.7)
UNCERTAIN_SHARE = 0.7
MAX_RANK = 30000


def _pool(conn, dictionary):
    done = set(judgments.all(conn)) | vocab.known_lemmas(conn)
    return [(w, r) for w, r in dictionary.ranked_bases() if w not in done]


def _near_rank(pool, rng):
    ranks = [r for _, r in pool]
    target = 10 ** rng.uniform(0, math.log10(MAX_RANK))
    i = min(bisect.bisect_left(ranks, target), len(pool) - 1)
    if i > 0 and target - ranks[i - 1] < ranks[i] - target:
        i -= 1
    return pool[i]


def next_word(conn, dictionary, rng=random):
    pool = _pool(conn, dictionary)
    if not pool:
        return None
    pick = None
    if rng.random() < UNCERTAIN_SHARE:
        model = judgments.model(conn, dictionary)
        lo, hi = UNCERTAIN
        zone = [x for x in pool if lo <= model.p(x[1]) <= hi]
        if zone:
            pick = rng.choice(zone)
    word, rank = pick or _near_rank(pool, rng)
    d = dictionary.lookup(word) or {}
    return {"word": word, "rank": rank, "phonetic": d.get("phonetic", ""),
            "translation": d.get("translation", "")}


def answer(conn, word, known) -> None:
    word = word.lower()
    if known:
        vocab.create_entry(conn, "word", word, "known")
    judgments.record(conn, [(word, known)], "calibrate")


def summary(conn, dictionary) -> dict:
    labels = judgments.all(conn)
    model = judgments.model(conn, dictionary)
    size = sum(labels[w] if w in labels else model.p(r) for w, r in dictionary.ranked_bases())
    return {"n": len(labels), "mid": model.midpoint(), "vocab": round(size)}
