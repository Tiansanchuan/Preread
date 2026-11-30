import json

import pytest

from app import review, vocab, workflow

TEXT = "We take into account the cost. The cost is novel."


def prepared(store, conn, rest_known=True):
    slug = store.create("a.txt", TEXT.encode())
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["cost"], [], rest_known=rest_known)
    prep = {"words": {"cost": {"meaning": "成本", "sentence": 1, "sentence_zh": "成本是新的。"}},
            "phrases": [{"text": "take into account", "words": ["take", "into", "account"],
                         "kind": "idiom", "meaning": "考虑", "sentence": 0}],
            "senses": [{"word": "novel", "meaning": "新颖的", "sentence": 1}]}
    (store.path(slug) / "prep.json").write_text(json.dumps(prep, ensure_ascii=False), encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    return slug


def test_only_new_words_leaves_rest_unrecorded(store, conn):
    prepared(store, conn, rest_known=False)
    assert vocab.find(conn, "word", "cost")["state"] == "new"
    assert vocab.find(conn, "word", "we") is None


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


def test_undo_candidates(store, conn, tmp_path):
    from app.dictionary import Dictionary
    slug = prepared(store, conn)
    pid = workflow.decide_candidate(store, conn, slug, "phrase", 0, True)
    sid = workflow.decide_candidate(store, conn, slug, "sense", 0, True)
    workflow.undo_candidate(store, conn, slug, "phrase", 0)
    workflow.undo_candidate(store, conn, slug, "sense", 0)
    assert vocab.get_entry(conn, pid) is None and vocab.get_entry(conn, sid) is None
    assert store.read_json(slug, "local_senses.json", []) == []
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    assert view["phrases"][0]["status"] is None and view["senses"][0]["status"] is None
    workflow.decide_candidate(store, conn, slug, "phrase", 0, False)
    workflow.undo_candidate(store, conn, slug, "phrase", 0)
    assert workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))["phrases"][0]["status"] is None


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
