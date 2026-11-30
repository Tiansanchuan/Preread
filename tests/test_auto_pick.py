import json

from app import vocab, workflow
from app.dictionary import Dictionary

TEXT = "Researchers mitigate the risk. The cost is novel."


def auto_article(store, conn):
    slug = store.create("a.txt", TEXT.encode())
    workflow.ingest(store, conn, slug)
    workflow.skip_selection(store, conn, slug)
    return slug


def test_skip_records_nothing_and_offers_pool_to_ai(store, conn):
    slug = auto_article(store, conn)
    assert store.meta(slug)["stage"] == "needs_prep"
    assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
    text = workflow.write_prep_input(store, slug).read_text(encoding="utf-8")
    assert "AUTO mode" in text and "- mitigate: 0" in text and "- the:" in text


def test_suggested_words_decided_on_study_page(store, conn, tmp_path):
    slug = auto_article(store, conn)
    prep = {"words": {"mitigate": {"meaning": "缓解", "sentence": 0, "sentence_zh": "研究者降低风险。"},
                      "novel": {"meaning": "新颖的", "sentence": 1}}}
    (store.path(slug) / "prep.json").write_text(json.dumps(prep, ensure_ascii=False), encoding="utf-8")
    assert workflow.import_prep(store, conn, slug) == []  # no "missing explanation" noise in auto mode
    d = Dictionary(tmp_path / "none.db")
    view = workflow.study_view(store, conn, slug, d)
    assert view["auto"] is True
    assert {w["text"]: w["state"] for w in view["words"]} == {"mitigate": "suggested", "novel": "suggested"}

    m = workflow.decide_suggested(store, conn, slug, "mitigate", know=False)
    n = workflow.decide_suggested(store, conn, slug, "novel", know=True)
    e = vocab.get_entry(conn, m)
    assert (e["state"], e["meaning"]) == ("learning", "缓解")
    assert vocab.latest_sentence(conn, m)["translation"] == "研究者降低风险。"
    assert vocab.get_entry(conn, n)["state"] == "known"
    assert vocab.find(conn, "word", "researcher") is None  # words the AI did not pick stay unrecorded
    view = workflow.study_view(store, conn, slug, d)
    assert {w["text"]: w.get("decision") for w in view["words"]} == {"mitigate": "unknown", "novel": "known"}

    workflow.undo_suggested(store, conn, slug, "mitigate")
    assert vocab.find(conn, "word", "mitigate") is None
    assert workflow.study_view(store, conn, slug, d)["words"][0]["state"] == "suggested"
