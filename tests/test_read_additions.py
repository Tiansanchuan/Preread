"""What the user adds while reading: a selected phrase, and the words explained by "done reading"."""
import json

import pytest
from fastapi.testclient import TestClient

from app import ai, vocab, workflow
from app.config import Settings
from app.dictionary import Dictionary
from app.server import create_app
from tests.test_translate import CHIPS, FIGURE, TEXT, count, slug  # noqa: F401 (slug is a fixture)

NO_DICT = Dictionary("none.db")


def found(text, words=None, saved=0):
    return {"text": text, "words": words or text.split(), "kind": "phrasal_verb", "meaning": "弄明白", "note": "提示",
            "sentence_zh": "整句译文", "saved": saved}


def span(first, last):
    """(para, start, end) of the text from `first` to `last`"""
    return 0, TEXT.index(first), TEXT.index(last) + len(last)


def save(store, conn, slug, where, raw):
    _, sid, picked = workflow.phrase_input(store, conn, slug, *where)
    return workflow.save_phrase(store, conn, NO_DICT, slug, sid, picked, raw)


def test_phrase_input_has_the_selection(store, conn, slug):
    text, sid, _ = workflow.phrase_input(store, conn, slug, *span("chips", "are"))
    assert sid == CHIPS and "## Sentence\nThe chips are down again.\n" in text and "## Selected\nchips are\n" in text
    text, sid, _ = workflow.phrase_input(store, conn, slug, *span("down", "figure"))
    assert sid == CHIPS and "## Selected\ndown again\n" in text  # only the sentence it starts in
    with pytest.raises(ValueError):
        workflow.phrase_input(store, conn, slug, *span("chips", "chips"))


def test_selected_phrase_is_completed_and_explained(store, conn, slug):
    card = save(store, conn, slug, span("figure", "novel"), found("figure out"))
    assert (card["text"], card["meaning"], card["zh"], card["state"], card["created"]) == \
        ("figure out", "弄明白", "整句译文", "learning", True)
    assert len(workflow.read_view(store, conn, slug)["phrases"]) == 2  # marked although its words are apart
    p, = workflow.study_view(store, conn, slug, NO_DICT)["phrases"]
    assert (p["id"], p["note"], p["sentence_zh"]) == (card["id"], "提示", "整句译文")
    again = save(store, conn, slug, span("figure", "out"), found("figure out"))
    assert again["id"] == card["id"] and not again["created"]
    assert len(store.read_json(slug, "prep_clean.json")["phrases"]) == 1
    workflow.queue_candidates(store, conn, slug)  # as at every start of the server
    vocab.delete_entry(conn, card["id"])  # undo
    workflow.queue_candidates(store, conn, slug)
    assert vocab.all_phrases(conn) == [] and workflow.study_view(store, conn, slug, NO_DICT)["phrases"] == []


def test_selected_phrase_uses_the_saved_one(store, conn, slug):
    old = vocab.add_phrase(conn, ["the", "chip", "be", "down"], "known", "紧要关头")
    card = save(store, conn, slug, span("chips", "are"), found("chips are down", ["chip", "be", "down"]))
    assert (card["id"], card["created"], card["meaning"], card["state"]) == (old, False, "紧要关头", "learning")


def test_unrelated_phrase_is_refused(store, conn, slug):
    n = count(conn)
    for raw in (found("give up"), found("the chips are down", ["the", "chip", "be", "down"]), found("figure")):
        with pytest.raises(ValueError):
            save(store, conn, slug, span("figure", "novel"), raw)
    assert count(conn) == n


def test_phrase_and_done_reading_on_the_server(tmp_path):
    calls, fail = [], []

    def ask(task, text, images=()):
        calls.append(task)
        if fail:
            raise fail.pop()
        if task == "phrases":
            return {"phrases": [], "senses": []}
        if task == "phrase":
            return found("figure out")
        return {"items": [{"id": i["id"], "meaning": "AI 的释义", "note": "", "sentence_zh": "译：" + i["sentence"]}
                          for i in json.loads(text)]}
    with TestClient(create_app(Settings(tmp_path), lambda s, owner: ask)) as c:
        slug = c.post("/api/articles", files={"file": ("a.txt", TEXT.encode())}).json()["slug"]
        url = f"/api/articles/{slug}"
        c.post(f"{url}/selection", json={"selected": []})
        c.post(f"{url}/prep")
        calls.clear()
        where = dict(zip(("para", "start", "end"), span("figure", "novel")))
        fail.append(ai.AIError("额度用完了"))
        assert c.post(f"{url}/phrases/explained", json=where).status_code == 502 and calls == ["phrase"]  # no retry
        assert c.get("/api/vocab", params={"type": "phrase"}).json()["items"] == []
        assert c.post(f"{url}/phrases/explained", json=where).json()["text"] == "figure out"
        calls.clear()

        assert c.post(f"{url}/done").json()["to_explain"] == 0  # the phrase is explained already
        assert c.post(f"{url}/explain").json() == [] and calls == []  # nothing to do: no call
        ids = [c.post(f"{url}/mark", json={"lemma": w, "sentence": s, "action": "unknown"}).json()["id"]
               for w, s in (("novel", FIGURE), ("chip", CHIPS), ("thing", FIGURE))]
        for i in ids[1:]:
            c.post(f"/api/entries/{i}/meaning", json={"meaning": "我写的"})
        # not "thing": it has a meaning, and its sentence was translated with the phrase
        assert c.post(f"{url}/done").json()["to_explain"] == 2 and calls == []
        fail.append(ai.AIError("额度用完了"))
        assert c.post(f"{url}/explain").status_code == 502 and calls == ["meanings"]
        cards = {x["id"]: x for x in c.post(f"{url}/explain").json()}
        assert [(cards[i]["meaning"], cards[i]["zh"]) for i in ids[:2]] == [  # what is there stays
            ("AI 的释义", "整句译文"), ("我写的", "译：The chips are down again.")]
        assert c.post(f"{url}/done").json()["to_explain"] == 0
