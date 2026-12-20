import json
import sqlite3

import pytest

from app import judgments, review, vocab, workflow
from app.dictionary import Dictionary
from tests.conftest import make_dict
from tests.test_workflow import make

NO_DICT = "none.db"


def prepped(store, conn, tmp_path, prep):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, ["mitigate", "novel", "risk"], [])
    (store.path(slug) / "prep.json").write_text(json.dumps(prep), encoding="utf-8")
    return slug


def test_prep_drop_removes_word_from_learning_and_known(store, conn, tmp_path):
    slug = prepped(store, conn, tmp_path, {
        "words": {"mitigate": {"meaning": "缓解", "sentence": 0}, "novel": {"meaning": "新颖的", "sentence": 1}},
        "drop": ["risk", "researcher"]})
    warnings = workflow.import_prep(store, conn, slug)
    assert vocab.find(conn, "word", "risk") is None
    assert "risk" not in judgments.all(conn)
    assert any("researcher" in w for w in warnings)          # not selected → ignored with a warning
    assert not any("risk" in w for w in warnings)             # dropped words need no explanation
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / NO_DICT))
    assert {w["text"] for w in view["words"]} == {"mitigate", "novel"}
    (risk,) = view["dropped"]
    assert risk["text"] == "risk" and risk["dict"] == "" and "risk" in risk["example"] and risk["marks"]
    assert "risk" not in store.read_json(slug, "selection.json")["words"]


def test_drop_and_undo_from_study_page(store, conn, tmp_path):
    slug = prepped(store, conn, tmp_path, {"words": {
        "mitigate": {"meaning": "缓解", "note": "n", "sentence": 0}, "novel": {"meaning": "新颖的"},
        "risk": {"meaning": "风险"}}})
    workflow.import_prep(store, conn, slug)
    review.start_learning(conn, vocab.find(conn, "word", "mitigate")["id"])
    workflow.drop_word(store, conn, slug, "mitigate")
    assert vocab.find(conn, "word", "mitigate") is None and "mitigate" not in judgments.all(conn)
    workflow.undo_drop(store, conn, slug, "mitigate")
    e = vocab.find(conn, "word", "mitigate")
    assert e["state"] == "new" and e["meaning"] == "缓解" and judgments.all(conn)["mitigate"] == 0
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / NO_DICT))
    assert "mitigate" in {w["text"] for w in view["words"]} and view["dropped"] == []


def test_undo_drop_of_a_word_without_explanation(store, conn, tmp_path):
    slug = prepped(store, conn, tmp_path, {"words": {}, "drop": ["risk", "novel"]})
    workflow.import_prep(store, conn, slug)
    assert workflow.undo_drop(store, conn, slug, "risk") is True
    assert "risk" in vocab.latest_sentence(conn, vocab.find(conn, "word", "risk")["id"])["sentence"]
    # added elsewhere in the meantime: kept, and learned again
    eid = vocab.create_entry(conn, "word", "novel", "known", meaning="小说")
    assert workflow.undo_drop(store, conn, slug, "novel") is False
    e = vocab.get_entry(conn, eid)
    assert e["state"] == "new" and e["meaning"] == "小说"


def test_cannot_drop_a_reviewed_word(store, conn, tmp_path):
    slug = prepped(store, conn, tmp_path, {"words": {"mitigate": {"meaning": "缓解"}}})
    workflow.import_prep(store, conn, slug)
    eid = vocab.find(conn, "word", "mitigate")["id"]
    review.start_learning(conn, eid)
    review.rate(conn, eid, review.GOOD)
    with pytest.raises(ValueError):
        workflow.drop_word(store, conn, slug, "mitigate")


def test_reimport_after_drop_is_quiet(store, conn, tmp_path):
    slug = prepped(store, conn, tmp_path, {
        "words": {"mitigate": {"meaning": "缓解"}, "novel": {"meaning": "新颖的"}}, "drop": ["risk"]})
    workflow.import_prep(store, conn, slug)
    assert workflow.import_prep(store, conn, slug) == []
    workflow.drop_word(store, conn, slug, "novel")
    assert workflow.import_prep(store, conn, slug) == []
    assert vocab.find(conn, "word", "novel") is None


def test_study_view_lists_learning_words_seen_again(store, conn, tmp_path):
    rid = vocab.create_entry(conn, "word", "researcher", "new", meaning="研究员")
    review.start_learning(conn, rid)
    vocab.create_entry(conn, "word", "approach", "known")
    vocab.add_phrase(conn, ["take", "into", "account"], "learning", meaning="考虑")
    slug = prepped(store, conn, tmp_path, {"words": {"mitigate": {"meaning": "缓解"}}})
    workflow.import_prep(store, conn, slug)
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / NO_DICT))
    seen = {x["text"]: x for x in view["learning"]}
    assert set(seen) == {"researcher", "take into account"}
    assert seen["researcher"]["meaning"] == "研究员" and seen["researcher"]["example"].startswith("Researchers")
    assert seen["researcher"]["marks"] and seen["take into account"]["type"] == "phrase"


def test_learning_words_seen_again_have_phonetics(store, conn, tmp_path):
    make_dict(tmp_path, {"researcher": 1500}, name="phon")
    db = sqlite3.connect(tmp_path / "phon.db")
    db.execute("UPDATE dict SET phonetic = 'ri-search-er' WHERE word = 'researcher'")
    db.commit()
    db.close()
    review.start_learning(conn, vocab.create_entry(conn, "word", "researcher", "new", meaning="研究员"))
    slug = prepped(store, conn, tmp_path, {"words": {"mitigate": {"meaning": "缓解"}}})
    workflow.import_prep(store, conn, slug)
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "phon.db"))
    assert {x["text"]: x["phonetic"] for x in view["learning"]}["researcher"] == "ri-search-er"
