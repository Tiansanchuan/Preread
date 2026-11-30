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


from app import judgments
from tests.conftest import make_dict

RANKS = {"the": 1, "they": 10, "into": 30, "take": 50, "then": 100, "run": 200, "test": 600,
         "risk": 300, "account": 400, "approach": 900, "researcher": 3000, "mitigate": 15000}


def test_candidate_tiers(store, conn, tmp_path):
    d = make_dict(tmp_path, RANKS)
    slug = make(store, conn, tmp_path)
    judgments.record(conn, [("approach", False)], "calibrate")
    view = workflow.candidates_view(store, conn, slug, d)
    shown = {w["lemma"]: w["checked"] for w in view["words"]}
    hidden = {w["lemma"] for w in view["hidden"]}
    assert shown == {"researcher": False, "mitigate": True, "novel": True, "approach": True}
    assert hidden == {"the", "they", "into", "take", "then", "run", "test", "risk", "account"}
    assert view["model"]["n"] == 1 and view["model"]["mid"] > 0
    assert "tags" not in view["words"][0]
    assert [w["lemma"] for w in view["words"]] == ["novel", "mitigate", "researcher", "approach"]  # rarest first


def test_submit_with_shown_skips_hidden_and_records_judgments(store, conn, tmp_path):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, ["mitigate", "risk"], [],
                              shown=["researcher", "mitigate", "novel"])
    assert vocab.find(conn, "word", "mitigate")["state"] == "new"
    assert vocab.find(conn, "word", "risk")["state"] == "new"        # checked from the hidden list
    assert vocab.find(conn, "word", "researcher")["state"] == "known"
    assert vocab.find(conn, "word", "the") is None                    # hidden, not recorded
    assert vocab.find(conn, "word", "smith")["state"] == "ignored"
    assert judgments.all(conn) == {"mitigate": 0, "risk": 0, "researcher": 1, "novel": 1}


def test_read_marks_write_judgments(store, conn, tmp_path):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, [], [], shown=[])
    workflow.mark_word(store, conn, slug, "risk", 0, "unknown")
    workflow.mark_word(store, conn, slug, "approach", 1, "known")
    workflow.mark_word(store, conn, slug, "smith", 2, "ignored")
    assert judgments.all(conn) == {"risk": 0, "approach": 1}


def test_status_does_not_repeat_words_awaiting_prep(store, conn, tmp_path):
    slug = make(store, conn, tmp_path)
    workflow.submit_selection(store, conn, slug, ["mitigate"], [])
    other = vocab.create_entry(conn, "word", "stray", "new")
    st = workflow.status(store, conn)
    assert [m["id"] for m in st["missing_meanings"]] == [other]
