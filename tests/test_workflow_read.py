import json

import pytest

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


def _emoji_setup(store, conn):
    slug = store.create("e.txt", "😀 We take into account the cost.".encode())
    workflow.ingest(store, conn, slug)
    return slug


def _u16(text, s, e):
    return text.encode("utf-16-le")[2 * s:2 * e].decode("utf-16-le")


def test_read_view_utf16_offsets(store, conn):
    slug = _emoji_setup(store, conn)
    p = vocab.add_phrase(conn, ["take", "into", "account"], "new", "考虑")
    review.start_learning(conn, p)
    v = workflow.read_view(store, conn, slug)
    text = v["paragraphs"][0]["text"]
    toks = v["tokens"]["0"]
    cost = next(t for t in toks if t["l"] == "cost")
    assert _u16(text, cost["s"], cost["e"]) == "cost"
    span = v["phrases"][0]
    assert _u16(text, span["s"], span["e"]) == "take into account"
    # on-disk tokens stay in code points
    disk = store.read_json(slug, "tokens.json")["0"]
    assert text[disk[-1]["s"]:disk[-1]["e"]] == "cost"


def test_add_user_phrase_utf16(store, conn):
    slug = _emoji_setup(store, conn)
    v = workflow.read_view(store, conn, slug)
    toks = v["tokens"]["0"]
    take = next(t for t in toks if t["l"] == "take")
    acc = next(t for t in toks if t["l"] == "account")
    pid = workflow.add_user_phrase(store, conn, slug, 0, take["s"], acc["e"])
    assert vocab.get_entry(conn, pid)["text"] == "take into account"


def test_submit_selection_and_import_guards(store, conn):
    slug = setup(store, conn)  # now in study stage
    with pytest.raises(ValueError):
        workflow.submit_selection(store, conn, slug, ["cost"], [])
    fresh = store.create("b.txt", b"hello")
    with pytest.raises(ValueError):
        workflow.import_prep(store, conn, fresh)
    kept = {"phrase": {"0": {"status": "skipped"}}, "sense": {}}
    store.write_json(slug, "study_state.json", kept)
    workflow.import_prep(store, conn, slug)  # same candidates -> decisions kept
    assert store.read_json(slug, "study_state.json") == kept
    (store.path(slug) / "prep.json").write_text(
        '{"words": {"cost": {"meaning": "成本"}}, "phrases": [{"text": "a b", "words": ["a", "b"], "meaning": "x"}]}',
        encoding="utf-8")
    workflow.import_prep(store, conn, slug)  # candidates changed -> start over
    first = vocab.find(conn, "phrase", "a b")
    assert store.read_json(slug, "study_state.json")["phrase"]["0"]["id"] == first["id"]
    (store.path(slug) / "prep.json").write_text('{"words": {"cost": {"meaning": "成本"}}}', encoding="utf-8")
    workflow.import_prep(store, conn, slug)  # the untouched entry goes with the old candidates
    assert vocab.find(conn, "phrase", "a b") is None


def test_sense_is_marked_in_its_sentence(store, conn):
    slug = setup(store, conn)
    (store.path(slug) / "prep.json").write_text(
        '{"words": {"cost": {"meaning": "成本"}}, "senses": [{"word": "novel", "sentence": 1, "meaning": "新颖的"}]}',
        encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    span, = workflow.read_view(store, conn, slug)["senses"]
    assert vocab.get_entry(conn, span["id"])["type"] == "sense" and span["meaning"] == "新颖的"


def test_mark_word_refuses_other_actions(store, conn):
    slug = setup(store, conn)
    n = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    for action in ("sense", "bogus"):
        with pytest.raises(ValueError):
            workflow.mark_word(store, conn, slug, "brandnew", 1, action)
    assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == n


def test_phrase_is_shown_as_written_and_matched_by_lemmas(store, conn):
    slug = store.create("b.txt", b"He knew the chips were down.")
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, [], [])
    phrase = {"text": "the chips are down", "words": ["the", "chip", "be", "down"], "meaning": "关键时刻", "sentence": 0}
    (store.path(slug) / "prep.json").write_text(json.dumps({"phrases": [phrase]}), encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    e = vocab.find(conn, "phrase", "the chip be down")
    assert vocab.display_text(conn, e) == "the chips are down"
    assert workflow.study_view(store, conn, slug, Dictionary("missing.db"))["phrases"][0]["text"] == "the chips are down"
    span = workflow.read_view(store, conn, slug)["phrases"][0]
    assert (span["text"], span["s"], span["e"]) == ("the chips are down", 8, 27)
    assert [o["text"] for o in workflow.owned_items(store, conn, slug)] == ["the chip be down"]
    assert [r["display"] for r in vocab.search(conn, q="the chips")] == ["the chips are down"]


def test_fill_phrase_display_keeps_everything_else(store, conn):
    from scripts.fill_phrase_display import fill
    slug = store.create("c.txt", b"x")
    phrase = {"text": "go down swinging", "words": ["go", "down", "swing"]}
    (store.path(slug) / "prep.json").write_text(json.dumps({"phrases": [phrase]}), encoding="utf-8")
    p = vocab.add_phrase(conn, phrase["words"], "new", "奋战到底", "n")
    review.start_learning(conn, p)
    before = vocab.get_entry(conn, p)
    assert fill(conn, store.path(slug).parent) == [("go down swing", "go down swinging")]
    assert vocab.get_entry(conn, p) == {**before, "display": "go down swinging"}
    assert fill(conn, store.path(slug).parent) == []
