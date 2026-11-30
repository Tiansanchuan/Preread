import random

from app import calibrate, judgments, vocab
from tests.conftest import make_dict

WORDS = ["apple", "basic", "candle", "dwell", "ember", "forage", "gaunt", "hubris", "irk", "jovial",
         "knell", "lurid", "mire", "nadir", "ornate", "pithy", "quell", "rife", "sordid", "terse"]


def dictionary(tmp_path):
    ranks = {w: 500 * (i + 1) for i, w in enumerate(WORDS)}        # 500 … 10000
    ranks.update({"x1": 700, "Bob": 800, "a": 50})                  # excluded by the word filter
    return make_dict(tmp_path, ranks, bases={"apples": "apple"})


def test_ranked_bases_filters(tmp_path):
    d = dictionary(tmp_path)
    bases = d.ranked_bases()
    assert [w for w, _ in bases] == WORDS
    assert bases[0] == ("apple", 500)


def test_pool_excludes_judged_and_entries(conn, tmp_path):
    d = dictionary(tmp_path)
    judgments.record(conn, [(w, True) for w in WORDS[:10]], "calibrate")
    vocab.create_entry(conn, "word", "knell", "new")
    rng = random.Random(1)
    seen = {calibrate.next_word(conn, d, rng)["word"] for _ in range(200)}
    assert seen <= set(WORDS[11:]) and seen


def test_uncertain_zone_preferred(conn, tmp_path):
    d = dictionary(tmp_path)
    rng = random.Random(7)
    picks = [calibrate.next_word(conn, d, rng)["rank"] for _ in range(300)]
    near = sum(1 for r in picks if 3000 <= r <= 9000)             # default p in ~[0.3, 0.7]
    assert near / len(picks) > 0.6


def test_answer_and_summary(conn, tmp_path):
    d = dictionary(tmp_path)
    calibrate.answer(conn, "dwell", True)
    calibrate.answer(conn, "hubris", False)
    assert vocab.find(conn, "word", "dwell")["state"] == "known"
    assert vocab.find(conn, "word", "hubris") is None
    assert judgments.all(conn) == {"dwell": 1, "hubris": 0}
    s = calibrate.summary(conn, d)
    assert s["n"] == 2 and s["mid"] > 0 and 0 < s["vocab"] <= len(WORDS)


def test_exhausted_pool(conn, tmp_path):
    d = dictionary(tmp_path)
    judgments.record(conn, [(w, True) for w in WORDS], "calibrate")
    assert calibrate.next_word(conn, d) is None
