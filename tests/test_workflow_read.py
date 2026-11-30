from datetime import datetime, timedelta, timezone

from app import review, vocab, workflow
from app.dictionary import Dictionary

TEXT = "We take into account the cost. The cost is novel.\n\nThey figure it out."


def setup(store, conn):
    slug = store.create("a.txt", TEXT.encode())
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["cost"], [])
    (store.path(slug) / "prep.json").write_text('{"words": {"cost": {"meaning": "成本"}}}', encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    return slug


def test_read_view_states_and_phrases(store, conn):
    slug = setup(store, conn)
    p = vocab.add_phrase(conn, ["take", "into", "account"], "new", "考虑")
    review.start_learning(conn, p)
    v = workflow.read_view(store, conn, slug)
    assert v["states"]["cost"]["state"] == "new"
    assert v["states"]["we"]["state"] == "known"
    span = v["phrases"][0]
    text = v["paragraphs"][span["para"]]["text"]
    assert text[span["s"]:span["e"]] == "take into account"


def test_mark_word_actions(store, conn):
    slug = setup(store, conn)
    eid = workflow.mark_word(store, conn, slug, "novel", 1, "unknown")
    assert vocab.get_entry(conn, eid)["state"] == "learning"
    assert vocab.latest_sentence(conn, eid)["sentence"] == "The cost is novel."
    sid = workflow.mark_word(store, conn, slug, "novel", 1, "sense")
    assert vocab.get_entry(conn, sid)["type"] == "sense"
    v = workflow.read_view(store, conn, slug)
    assert v["senses"][0]["id"] == sid
    workflow.mark_word(store, conn, slug, "novel", 1, "ignored")
    assert vocab.get_entry(conn, eid)["state"] == "ignored"


def test_user_phrase_and_finish(store, conn):
    slug = setup(store, conn)
    v = workflow.read_view(store, conn, slug)
    para = next(p for p in v["paragraphs"] if p["text"].startswith("They"))
    toks = v["tokens"][str(para["id"])]
    pid = workflow.add_user_phrase(store, conn, slug, para["id"], toks[1]["s"], toks[3]["e"])
    assert vocab.get_entry(conn, pid)["text"] == "figure it out"
    cost = vocab.find(conn, "word", "cost")["id"]
    review.start_learning(conn, cost, now=datetime.now(timezone.utc) - timedelta(days=3))
    workflow.record_click(store, slug, [cost])
    n = workflow.finish_reading(store, conn, slug)
    assert n == 1  # cost (phrase was studied just now → skipped)
    last = conn.execute("SELECT rating FROM review_log WHERE entry_id=? ORDER BY id DESC", (cost,)).fetchone()[0]
    assert last == review.HARD
    assert workflow.finish_reading(store, conn, slug) == 0


def test_word_info_and_review_cards(store, conn, tmp_path):
    slug = setup(store, conn)
    cost = vocab.find(conn, "word", "cost")["id"]
    review.start_learning(conn, cost, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    info = workflow.word_info(conn, Dictionary(tmp_path / "x.db"), "Cost")
    assert info["entry"]["id"] == cost and info["dict"] is None
    cards = workflow.review_cards(conn, Dictionary(tmp_path / "x.db"))
    assert cards[0]["display"] == "cost" and cards[0]["meaning"] == "成本"
