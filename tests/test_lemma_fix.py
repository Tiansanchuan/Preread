import json

import pytest

from app import judgments, vocab, workflow
from tests.test_workflow import make


def selected(store, conn, tmp_path, words):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, words, [])
    return slug


def test_rename_moves_entry_tokens_and_selection(store, conn, tmp_path):
    slug = selected(store, conn, tmp_path, ["mitigate", "researcher"])
    old = vocab.find(conn, "word", "researcher")["id"]
    workflow.fix_lemma(store, conn, slug, "researcher", "research")
    e = vocab.find(conn, "word", "research")
    assert e["id"] == old and e["state"] == "new" and vocab.find(conn, "word", "researcher") is None
    assert "research" in store.read_json(slug, "selection.json")["words"]
    toks = [t["l"] for ts in store.read_json(slug, "tokens.json").values() for t in ts]
    assert "research" in toks and "researcher" not in toks
    assert judgments.all(conn)["research"] == 0 and "researcher" not in judgments.all(conn)


def test_rename_merges_into_existing_entry(store, conn, tmp_path):
    vocab.create_entry(conn, "word", "research", "known")
    slug = selected(store, conn, tmp_path, ["researcher"])
    workflow.fix_lemma(store, conn, slug, "researcher", "research")
    assert vocab.find(conn, "word", "researcher") is None
    assert vocab.find(conn, "word", "research")["state"] == "new"   # selected as unknown here


def test_prep_json_lemma_fix(store, conn, tmp_path):
    slug = selected(store, conn, tmp_path, ["mitigate", "researcher"])
    (store.path(slug) / "prep.json").write_text(json.dumps({
        "lemma_fix": {"researcher": "research", "nope": "x"},
        "words": {"mitigate": {"meaning": "缓解"}, "research": {"meaning": "研究"}}}), encoding="utf-8")
    warnings = workflow.import_prep(store, conn, slug)
    assert vocab.find(conn, "word", "research")["meaning"] == "研究"
    assert any("nope" in w for w in warnings) and not any("research" in w for w in warnings)


def test_bad_fix_rejected(store, conn, tmp_path):
    slug = selected(store, conn, tmp_path, ["mitigate"])
    with pytest.raises(ValueError):
        workflow.fix_lemma(store, conn, slug, "mitigate", "two words")
