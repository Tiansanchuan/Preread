import json

import pytest

from app import review, vocab, workflow

TEXT = "We take into account the cost. The cost is novel."


def prepared(store, conn):
    slug = store.create("a.txt", TEXT.encode())
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["cost"], [])
    prep = {"words": {"cost": {"meaning": "成本", "sentence": 1, "sentence_zh": "成本是新的。"}},
            "phrases": [{"text": "take into account", "words": ["take", "into", "account"],
                         "kind": "idiom", "meaning": "考虑", "sentence": 0}],
            "senses": [{"word": "novel", "meaning": "新颖的", "sentence": 1}]}
    (store.path(slug) / "prep.json").write_text(json.dumps(prep, ensure_ascii=False), encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    return slug


def test_study_marks_highlight_word_in_sentence(store, conn, tmp_path):
    from app.dictionary import Dictionary
    slug = prepared(store, conn)
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    w = view["words"][0]
    assert [w["example"][s:e] for s, e in w["marks"]] == ["cost"]
    p = view["phrases"][0]
    assert [p["example"][s:e] for s, e in p["marks"]] == ["take", "into", "account"]


def test_undo_study(conn):
    i = vocab.create_entry(conn, "word", "alpha", "new")
    review.start_learning(conn, i)
    review.undo_study(conn, i)
    e = vocab.get_entry(conn, i)
    assert (e["state"], e["fsrs_card"], e["due"]) == ("new", None, None)
    review.start_learning(conn, i)
    conn.execute("UPDATE entries SET due='2000-01-01T00:00:00+00:00' WHERE id=?", (i,))
    review.rate(conn, i, review.GOOD)
    with pytest.raises(ValueError):
        review.undo_study(conn, i)


def _study(store, conn, slug, tmp_path):
    from app.dictionary import Dictionary
    return workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))


def test_candidates_are_queued_once(store, conn, tmp_path):
    slug = prepared(store, conn)
    view = _study(store, conn, slug, tmp_path)
    phrase, sense = view["phrases"][0], view["senses"][0]
    assert (phrase["state"], sense["state"]) == ("new", "new")
    assert {e["id"] for e in review.due_entries(conn)} >= {phrase["id"], sense["id"]}
    vocab.set_state(conn, phrase["id"], "ignored")
    n = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    workflow.queue_candidates(store, conn, slug)
    workflow.import_prep(store, conn, slug)
    assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == n
    assert _study(store, conn, slug, tmp_path)["phrases"][0]["state"] == "ignored"
    assert workflow.read_view(store, conn, slug)["phrases"] == []
    # the same phrase in another article keeps the decision
    other = prepared(store, conn)
    assert _study(store, conn, other, tmp_path)["phrases"][0]["state"] == "ignored"
    vocab.delete_entry(conn, phrase["id"])
    assert _study(store, conn, slug, tmp_path)["phrases"] == []


def test_articles_imported_earlier_are_queued_at_start(tmp_path):
    from contextlib import closing
    from app.articles import ArticleStore
    from app.config import Settings
    from app.db import connect
    from app.server import create_app
    settings = Settings(root=tmp_path)
    store = ArticleStore(settings.reading_dir)
    with closing(connect(settings.db_path)) as conn:
        slug = prepared(store, conn)
        for (i,) in conn.execute("SELECT id FROM entries WHERE type!='word'").fetchall():
            vocab.delete_entry(conn, i)
        store.write_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
        create_app(settings)
        assert vocab.find(conn, "phrase", "take into account")["state"] == "new"


def test_phrases_of_the_newest_article_come_first(store, conn):
    old, recent = prepared(store, conn), prepared(store, conn)
    for slug, text, day in ((recent, "new one", "2026-02-01"), (old, "old one", "2026-01-01")):
        store.update_meta(slug, created_at=day + "T00:00:00+00:00")
        store.write_json(slug, "study_state.json", {"phrase": {}, "sense": {}})
        clean = store.read_json(slug, "prep_clean.json")
        clean["phrases"][0] |= {"text": text, "words": text.split()}
        store.write_json(slug, "prep_clean.json", clean)
        workflow.queue_candidates(store, conn, slug)
    texts = [e["text"] for e in review.due_entries(conn) if e["text"] in ("new one", "old one")]
    assert texts == ["new one", "old one"]


@pytest.mark.parametrize("text,words,marked", [
    ("You figure this out with him.", "figure out", ["figure", "out"]),
    ("The deal's off.", "the deal be off", ["The", "deal", "'s", "off"]),
    ("It is in the way of me and in a way it is fine.", "in a way", ["in", "a", "way"]),
    ("You caught me on a bad day.", "catch someone on a bad day", ["caught", "on", "a", "bad", "day"]),
])
def test_split_phrases_are_marked(store, conn, text, words, marked):
    slug = store.create("a.txt", text.encode())
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, [], [])
    (store.path(slug) / "prep.json").write_text(json.dumps({"words": {}, "phrases": [
        {"text": words, "words": words.split(), "meaning": "x", "sentence": 0}]}), encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    v = workflow.read_view(store, conn, slug)
    got = " ".join(text[x["s"]:x["e"]] for x in v["phrases"])
    assert got.replace("'s ", "").replace(" 's", "") == " ".join(m for m in marked if m != "'s")


def test_sentence_translation_flows_to_study_and_review(store, conn, tmp_path):
    from datetime import datetime, timezone
    from app.dictionary import Dictionary
    slug = prepared(store, conn)
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    assert view["words"][0]["example_zh"] == "成本是新的。"
    cost = vocab.find(conn, "word", "cost")["id"]
    review.start_learning(conn, cost, now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    card = workflow.review_cards(conn, Dictionary(tmp_path / "none.db"))[0]
    assert card["example"] == "The cost is novel." and card["example_zh"] == "成本是新的。"


def test_apply_meanings_with_sentence_translation(store, conn):
    slug = prepared(store, conn)
    eid = workflow.mark_word(store, conn, slug, "novel", 1, "unknown")
    workflow.apply_meanings(conn, [{"id": eid, "meaning": "新颖的", "sentence_zh": "成本是新的。"}])
    assert vocab.latest_sentence(conn, eid)["translation"] == "成本是新的。"
