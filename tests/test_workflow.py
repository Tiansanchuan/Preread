import json

from app import vocab, workflow
from app.dictionary import Dictionary

TEXT = ("Researchers mitigate the risk. They take into account the novel approach.\n\n"
        "Then Smith ran tests.\n\nReferences\n\n[1] Obscurename J. Journal.")


def make(store, conn, tmp_path, text=TEXT):
    slug = store.create("paper.txt", text.encode())
    assert workflow.ingest(store, conn, slug) == "select"
    return slug


def test_ingest_and_candidates(store, conn, tmp_path):
    vocab.create_entry(conn, "word", "the", "known")
    slug = make(store, conn, tmp_path)
    view = workflow.candidates_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    lemmas = {c["lemma"] for c in view["words"]}
    assert {"mitigate", "researcher", "novel"} <= lemmas
    assert "the" not in lemmas and "obscurename" not in lemmas
    assert {c["lemma"] for c in view["proper"]} == {"smith"}
    assert view["words"][0]["example"]


def test_selection_to_study(store, conn, tmp_path):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, ["mitigate", "Novel"], [])
    assert store.meta(slug)["stage"] == "needs_prep"
    assert vocab.find(conn, "word", "mitigate")["state"] == "new"
    assert vocab.find(conn, "word", "researcher")["state"] == "known"
    assert vocab.find(conn, "word", "smith")["state"] == "ignored"
    inp = workflow.write_prep_input(store, slug).read_text(encoding="utf-8")
    assert "- mitigate: 0" in inp and "[0] Researchers mitigate the risk." in inp
    assert "Obscurename" not in inp

    prep = {"words": {"mitigate": {"meaning": "缓解", "note": "", "sentence": 0},
                      "novel": {"meaning": "新颖的", "sentence": 1}},
            "phrases": [{"text": "take into account", "words": ["take", "into", "account"],
                         "kind": "idiom", "meaning": "考虑", "sentence": 1}],
            "senses": []}
    (store.path(slug) / "prep.json").write_text(json.dumps(prep, ensure_ascii=False), encoding="utf-8")
    assert workflow.import_prep(store, conn, slug) == []
    assert store.meta(slug)["stage"] == "study"
    assert vocab.find(conn, "word", "mitigate")["meaning"] == "缓解"

    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    assert {w["text"] for w in view["words"]} == {"mitigate", "novel"}
    assert view["phrases"][0]["status"] is None
    pid = workflow.decide_candidate(store, conn, slug, "phrase", 0, True)
    assert vocab.get_entry(conn, pid)["state"] == "learning"
    view = workflow.study_view(store, conn, slug, Dictionary(tmp_path / "none.db"))
    assert view["phrases"][0]["status"] == "added"


def test_meanings_and_status(store, conn, tmp_path):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, ["mitigate"], [])
    st = workflow.status(store, conn)
    art = st["articles"][0]
    assert art["todo"] == "prep" and art["input"].endswith("prep_input.md")
    m = vocab.find(conn, "word", "mitigate")
    n, warns = workflow.apply_meanings(conn, [{"id": m["id"], "meaning": "缓解", "note": ""}, {"id": 9999, "meaning": "x"}])
    assert n == 1 and warns
