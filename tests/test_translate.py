import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import ai, review, vocab, workflow
from app.ai_step import AIStep
from app.config import Settings
from app.db import connect
from app.dictionary import Dictionary
from app.server import create_app

TEXT = "We met. The chips are down again. They figure the novel thing out. It ends."
CHIPS, FIGURE = 1, 2  # sentence ids


def point(kind, text, words=None, meaning="意思", saved=0):
    return {"kind": kind, "text": text, "words": words or text.split(), "meaning": meaning, "note": "", "saved": saved}


def answer(*points):
    return {"zh": "译文", "structure": "", "points": list(points)}


@pytest.fixture
def slug(store, conn):
    slug = store.create("a.txt", TEXT.encode())
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, [], [])
    (store.path(slug) / "prep.json").write_text('{"words": {}}', encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    return slug


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]


def points(store, conn, slug, sid):
    return workflow.translations_view(store, conn, slug)[str(sid)]["points"]


def test_input_has_the_context_and_what_is_saved(store, conn, slug):
    pid = vocab.add_phrase(conn, ["figure", "out"], "known", "弄明白")
    vocab.add_phrase(conn, ["give", "up"], "known", "放弃")
    text = workflow.translation_input(store, conn, slug, FIGURE)
    assert "## Context before\nWe met. The chips are down again.\n" in text
    assert "## Sentence\nThey figure the novel thing out.\n" in text and "## Context after\nIt ends." in text
    assert f"- id {pid}, phrase: figure out = 弄明白" in text and "give up" not in text
    with pytest.raises(ValueError):
        workflow.translation_input(store, conn, slug, 99)


def test_translation_adds_nothing_until_a_point_is_chosen(store, conn, slug):
    before = count(conn)
    workflow.save_translation(store, conn, slug, FIGURE, answer(
        point("phrase", "figure out"), point("sense", "novel", meaning="新颖的"), point("word", "thing"),
        point("word", "absent"), point("word", "thing", meaning="重复")))
    ps = points(store, conn, slug, FIGURE)
    assert [(p["text"], p["state"]) for p in ps] == [("figure out", None), ("novel", None), ("thing", "known")]
    assert count(conn) == before
    assert workflow.translation_input(store, conn, slug, FIGURE) is None  # paid for once

    for i in range(3):
        eid = workflow.learn_point(store, conn, slug, FIGURE, i)
        assert vocab.latest_sentence(conn, eid) == {
            "sentence": "They figure the novel thing out.", "source": "a", "translation": "译文"}
    n = count(conn)
    assert {p["state"] for p in points(store, conn, slug, FIGURE)} == {"learning"}
    for i in range(3):
        workflow.learn_point(store, conn, slug, FIGURE, i)
    assert count(conn) == n
    view = workflow.read_view(store, conn, slug)
    assert [s["meaning"] for s in view["senses"]] == ["新颖的"]
    assert len(view["phrases"]) == 2  # the split phrase, one span per word
    judged = {r[0]: r[1] for r in conn.execute("SELECT lemma, known FROM judgments")}
    assert (judged["thing"], judged["novel"]) == (0, 1)  # of novel only the other sense is unknown


def test_saved_entries_are_reused(store, conn, slug):
    chips = vocab.add_phrase(conn, ["the", "chip", "be", "down"], "known", "紧要关头")
    workflow.save_translation(store, conn, slug, CHIPS, answer(point("phrase", "chips are down", ["chip", "be", "down"])))
    p, = points(store, conn, slug, CHIPS)
    assert (p["id"], p["state"]) == (chips, "known")
    n = count(conn)
    assert workflow.learn_point(store, conn, slug, CHIPS, 0) == chips and count(conn) == n
    e = vocab.get_entry(conn, chips)
    assert (e["state"], e["meaning"]) == ("learning", "紧要关头")


def test_the_ai_names_a_saved_sense_or_word(store, conn, slug):
    old = vocab.add_sense(conn, "novel", "known", "新奇的")
    workflow.save_translation(store, conn, slug, FIGURE, answer(point("sense", "novel", meaning="新颖的", saved=old)))
    assert points(store, conn, slug, FIGURE)[0]["id"] == old
    # a word that is being learned in this very meaning, reported as a sense
    word = vocab.find(conn, "word", "chip")["id"]  # known since the selection
    vocab.update_meaning(conn, word, "筹码")
    review.start_learning(conn, word)
    workflow.save_translation(store, conn, slug, CHIPS, answer(point("sense", "chip", meaning="赌场筹码", saved=word)))
    p, = points(store, conn, slug, CHIPS)
    assert (p["id"], p["state"]) == (word, "learning")


def test_another_meaning_is_a_new_sense_and_a_wrong_id_is_ignored(store, conn, slug):
    old = vocab.add_sense(conn, "novel", "learning", "小说")
    other = vocab.find(conn, "word", "chip")["id"]
    workflow.save_translation(store, conn, slug, FIGURE, answer(point("sense", "novel", meaning="新颖的", saved=other)))
    p, = points(store, conn, slug, FIGURE)
    assert (p["saved"], p["id"]) == (0, None)
    assert workflow.learn_point(store, conn, slug, FIGURE, 0) not in (old, other)


def test_deleted_entry_can_be_added_again(store, conn, slug):
    workflow.save_translation(store, conn, slug, FIGURE, answer(point("word", "thing")))
    vocab.delete_entry(conn, workflow.learn_point(store, conn, slug, FIGURE, 0))
    assert points(store, conn, slug, FIGURE)[0]["state"] is None
    workflow.learn_point(store, conn, slug, FIGURE, 0)
    assert points(store, conn, slug, FIGURE)[0]["state"] == "learning"


def test_translations_made_by_the_prep_are_reused(store, conn, slug):
    (store.path(slug) / "prep.json").write_text(json.dumps({"words": {}, "phrases": [
        {"text": "figure out", "words": ["figure", "out"], "meaning": "弄明白", "sentence": FIGURE, "sentence_zh": "预习译文"}]}),
        encoding="utf-8")
    workflow.import_prep(store, conn, slug)
    t = workflow.translations_view(store, conn, slug)
    assert list(t) == [str(FIGURE)]
    t = t[str(FIGURE)]
    p, = t["points"]
    assert (t["zh"], t["detailed"], p["text"], p["state"]) == ("预习译文", False, "figure out", "new")
    assert workflow.learn_point(store, conn, slug, FIGURE, 0) == p["id"]
    # a word added from this sentence gets the translation too
    eid = workflow.mark_word(store, conn, slug, "thing", FIGURE, "unknown")
    assert vocab.latest_sentence(conn, eid)["translation"] == "预习译文"

    # the user may still ask the AI; its points come first, and nothing is listed twice
    assert "## Sentence" in workflow.translation_input(store, conn, slug, FIGURE)
    workflow.save_translation(store, conn, slug, FIGURE, answer(point("sense", "novel", meaning="新颖的")))
    t = workflow.translations_view(store, conn, slug)[str(FIGURE)]
    assert (t["zh"], t["detailed"], [x["text"] for x in t["points"]]) == ("译文", True, ["novel", "figure out"])

    # the translation stays when the entry is deleted
    (store.path(slug) / "translations.json").unlink()
    vocab.delete_entry(conn, p["id"])
    vocab.delete_entry(conn, eid)
    t = workflow.translations_view(store, conn, slug)[str(FIGURE)]
    assert (t["zh"], t["points"]) == ("预习译文", [])


def test_server_translates_once_and_only_when_asked(tmp_path):
    calls, fail = [], [ai.AIError("额度用完了")]

    def ask(task, text, images=()):
        calls.append(task)
        if task == "phrases":
            return {"phrases": [], "senses": []}
        if fail:
            raise fail.pop()
        return answer(point("word", "thing"))
    with TestClient(create_app(Settings(tmp_path), lambda s, owner: ask)) as c:
        slug = c.post("/api/articles", files={"file": ("a.txt", TEXT.encode())}).json()["slug"]
        url = f"/api/articles/{slug}"
        c.post(f"{url}/selection", json={"selected": []})
        c.post(f"{url}/prep")
        calls.clear()
        assert c.get(f"{url}/read").json()["translations"] == {} and calls == []
        body = {"sentence": FIGURE}
        r = c.post(f"{url}/translate", json=body)
        assert r.status_code == 502 and "额度" in r.json()["detail"] and calls == ["translate"]  # no retry
        assert c.post(f"{url}/translate", json=body).status_code == 200
        assert c.post(f"{url}/translate", json=body).status_code == 200 and len(calls) == 2
        assert c.post(f"{url}/translate/learn", json={**body, "point": 5}).status_code == 400
        assert c.post(f"{url}/translate/learn", json={**body, "point": 0}).status_code == 200
        t = c.get(f"{url}/read").json()["translations"][str(FIGURE)]
        assert t["zh"] == "译文" and t["points"][0]["state"] == "learning"


def test_article_deleted_during_the_call(tmp_path, store):
    db = tmp_path / "vocab.db"
    with closing(connect(db)) as conn:
        slug = store.create("a.txt", TEXT.encode())
        workflow.ingest(store, conn, slug)
        store.set_stage(slug, "study")

    def ask(task, text, images=()):
        store.delete(slug)
        return answer()
    AIStep(store, db, Dictionary(tmp_path / "none.db"), ask).translate(slug, FIGURE)
    assert not store.exists(slug)


def test_a_point_names_similar_saved_phrases(store, conn, slug):
    vocab.add_phrase(conn, "figure something out quickly".split(), "learning", "很快弄明白",
                     display="figure something out quickly")
    workflow.save_translation(store, conn, slug, FIGURE, answer(point("phrase", "figure out")))
    p, = points(store, conn, slug, FIGURE)
    assert (p["id"], p["similar"]) == (None, ["figure something out quickly"])
