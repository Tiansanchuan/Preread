import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import ai, vocab, workflow
from app.ai_step import AIStep, Busy
from app.config import Settings
from app.db import connect
from app.dictionary import Dictionary
from app.server import create_app

X = {"note": "", "sentence": 0, "sentence_zh": "译文"}


class FakeAI:
    def __init__(self):
        self.calls, self.errors, self.hook = [], {}, None

    def __call__(self, task, text, images=()):
        self.calls.append((task, text, list(images)))
        if self.hook:
            self.hook(task)
        if task in self.errors:
            raise self.errors[task]
        if task == "words":
            return {"lemma_fix": [], "drop": [], "words": [{"lemma": "mitigate", "meaning": "缓解", **X}]}
        if task == "phrases":
            return {"phrases": [{"text": "figure out", "words": ["figure", "out"], "kind": "phrasal_verb",
                                 "meaning": "弄明白", **X}], "senses": []}
        if task == "ocr":
            return {"markdown": "Researchers mitigate risk."}
        return {"items": [{"id": i["id"], "meaning": "补上", "note": "", "sentence_zh": ""} for i in json.loads(text)]}

    def tasks(self):
        return sorted(c[0] for c in self.calls)


@pytest.fixture
def env(tmp_path, store):
    class Env:
        db = tmp_path / "vocab.db"
        fake = FakeAI()
        step = AIStep(store, db, Dictionary(tmp_path / "none.db"), fake)

        def article(self, words=("mitigate",)):
            slug = store.create("a.txt", b"We mitigate the novel risk. They figure it out.")
            with closing(connect(self.db)) as conn:
                workflow.ingest(store, conn, slug)
                workflow.submit_selection(store, conn, slug, list(words), [])
            return slug

        def add(self, text):
            with closing(connect(self.db)) as conn:
                return vocab.create_entry(conn, "word", text, "new")

        def meaning(self, text):
            with closing(connect(self.db)) as conn:
                return vocab.find(conn, "word", text)["meaning"]
    return Env()


def test_article_is_prepped(env, store):
    slug = env.article()
    assert env.step.run(slug) == []
    assert store.meta(slug)["stage"] == "study"
    assert env.meaning("mitigate") == "缓解"
    assert store.read_json(slug, "prep_clean.json")["phrases"][0]["text"] == "figure out"
    assert env.fake.tasks() == ["phrases", "words"]  # nothing missing: no meanings call
    phrase_input = next(t for k, t, _ in env.fake.calls if k == "phrases")
    assert "Selected words" not in phrase_input and "[0] We mitigate" in phrase_input


def test_finished_article_makes_no_call(env):
    slug = env.article()
    env.step.run(slug)
    n = len(env.fake.calls)
    assert env.step.run(slug) == [] and len(env.fake.calls) == n


def test_missing_meanings_are_filled_in_the_same_run(env):
    env.add("alpha")
    env.step.run(env.article(("mitigate", "novel")))
    assert env.meaning("novel") == env.meaning("alpha") == "补上"


def test_failed_meanings_do_not_undo_the_article(env, store):
    env.add("alpha")
    env.fake.errors = {"meanings": ai.AIError("boom")}
    slug = env.article()
    assert "boom" in env.step.run(slug)[-1]
    assert store.meta(slug)["stage"] == "study"


def test_no_selected_words_skips_the_word_call(env, store):
    slug = env.article(())
    env.step.run(slug)
    assert store.meta(slug)["stage"] == "study" and env.fake.tasks() == ["phrases"]


def test_failure_is_not_retried_and_keeps_the_stage(env, store):
    slug = env.article()
    env.fake.errors = {"words": ai.UsageLimit("limit")}
    with pytest.raises(ai.UsageLimit):
        env.step.run(slug)
    assert store.meta(slug)["stage"] == "needs_prep" and env.fake.tasks() == ["phrases", "words"]
    assert not env.step.running(slug)


def test_second_run_is_refused_while_running(env):
    slug = env.article()
    seen = []

    def again(task):
        if task == "words":
            with pytest.raises(Busy):
                env.step.run(slug)
            seen.append(env.step.running(slug))
    env.fake.hook = again
    env.step.run(slug)
    assert seen == [True] and len(env.fake.calls) == 2


def test_article_deleted_during_the_call(env, store):
    slug = env.article()
    env.fake.hook = lambda task: store.delete(slug) if task == "words" else None
    env.step.run(slug)
    assert not store.path(slug).exists()


def test_user_meaning_typed_during_the_call_wins(env):
    eid = env.add("alpha")

    def type_meaning(task):
        if task == "meanings":
            with closing(connect(env.db)) as conn:
                vocab.update_meaning(conn, eid, "我写的")
    env.fake.hook = type_meaning
    env.step.run(env.article())
    assert env.meaning("alpha") == "我写的"


def test_ocr_then_selection(env, store):
    slug = store.create("p.png", b"x")
    store.set_stage(slug, "needs_ocr")
    (store.path(slug) / "pages").mkdir()
    for n in (10, 2):
        (store.path(slug) / "pages" / f"page-{n}.png").write_bytes(b"x")
    env.step.run(slug)
    assert store.meta(slug)["stage"] == "select"
    assert [p.name for p in env.fake.calls[0][2]] == ["page-2.png", "page-10.png"]


def test_parse_claude_output():
    def line(**kw):
        return json.dumps({"type": "result", **kw})
    good = line(is_error=False, structured_output={"a": 1})
    assert ai._parse(good, "", 0) == {"a": 1}
    assert ai._parse('{"type":"system"}\n' + good, "", 0) == {"a": 1}
    with pytest.raises(ai.UsageLimit):
        ai._parse(line(is_error=True, result="You've hit your session limit · resets 3pm"), "", 1)
    with pytest.raises(ai.UsageLimit):
        ai._parse(line(is_error=True, api_error_status=429, result="x"), "", 1)
    with pytest.raises(ai.AIError) as e:
        ai._parse("", "not logged in", 1)
    assert not isinstance(e.value, ai.UsageLimit) and "not logged in" in str(e.value)


def selected(c):
    slug = c.post("/api/articles", files={"file": ("a.txt", b"We mitigate risk. They figure it out.")}).json()["slug"]
    c.post(f"/api/articles/{slug}/selection", json={"selected": ["mitigate"]})
    return slug


def test_server_calls_the_ai_only_when_asked(tmp_path):
    fake = FakeAI()
    c = TestClient(create_app(Settings(root=tmp_path), fake))
    slug = selected(c)
    c.post("/api/manual", json={"text": "risk"})
    TestClient(create_app(Settings(root=tmp_path), fake))  # a restart with an article waiting
    m = c.get(f"/api/articles/{slug}").json()
    assert fake.calls == [] and (m["stage"], m["ai_on"], m["ai_running"]) == ("needs_prep", True, False)

    fake.errors = {"words": ai.AIError("boom")}
    r = c.post(f"/api/articles/{slug}/prep")
    assert r.status_code == 502 and r.json()["detail"] == "boom"
    fake.errors = {}
    assert c.post(f"/api/articles/{slug}/prep").json()["stage"] == "study"


def test_server_without_ai_leaves_it_to_prep(tmp_path):
    c = TestClient(create_app(Settings(root=tmp_path)))
    slug = selected(c)
    assert c.get(f"/api/articles/{slug}").json()["ai_on"] is False
    assert c.post(f"/api/articles/{slug}/prep").status_code == 400
