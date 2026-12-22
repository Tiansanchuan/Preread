import json
import time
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
    assert store.meta(slug)["stage"] == "needs_prep"
    assert env.fake.tasks().count("words") == 1 and env.fake.tasks().count("phrases") <= 1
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
    c = TestClient(create_app(Settings(root=tmp_path), lambda *_: fake))
    slug = selected(c)
    c.post("/api/manual", json={"text": "risk"})
    TestClient(create_app(Settings(root=tmp_path), lambda *_: fake))  # a restart with an article waiting
    m = c.get(f"/api/articles/{slug}").json()
    assert fake.calls == [] and (m["stage"], m["ai_running"]) == ("needs_prep", False)

    fake.errors = {"words": ai.AIError("boom")}
    r = c.post(f"/api/articles/{slug}/prep")
    assert r.status_code == 502 and r.json()["detail"] == "boom"
    fake.errors = {}
    assert c.post(f"/api/articles/{slug}/prep").json()["stage"] == "study"


def test_server_without_ai(tmp_path):
    c = TestClient(create_app(Settings(root=tmp_path)))
    slug = selected(c)
    assert c.post(f"/api/articles/{slug}/prep").status_code == 400


# ---------- a long article: the phrases in parts ----------

def source(n, para=10, words="- mitigate: 0"):
    lines = []
    for i in range(n):
        if i and i % para == 0:
            lines.append("")
        lines.append(f"[{i}] " + "word word " * 10)
    return f"# T\n\n## Selected words (lemma: sentence ids)\n{words}\n\n## Sentences\n" + "\n".join(lines) + "\n"


def ids(text):
    return [int(x[1:x.index("]")]) for x in text.partition("## Sentences\n")[2].splitlines() if x.startswith("[")]


class PartAI:
    """Reports what `found` gives for the sentence ids of each part."""
    def __init__(self, found):
        self.found, self.inputs = found, []

    def __call__(self, task, text, images=()):
        if task == "words":
            return {"lemma_fix": [], "drop": [], "words": []}
        self.inputs.append(text)
        return self.found(ids(text))


def phrase(text, sentence, meaning="m", rank=1):
    return {"text": text, "words": text.split(), "kind": "idiom", "meaning": meaning, "note": "", "rank": rank,
            "sentence": sentence, "sentence_zh": ""}


def sense(word, sentence, meaning="m", rank=1):
    return {"word": word, "meaning": meaning, "note": "", "rank": rank, "sentence": sentence, "sentence_zh": ""}


def test_short_article_is_one_call():
    fake = PartAI(lambda i: {"phrases": [], "senses": []})
    ai.prep(fake, source(100))
    assert len(fake.inputs) == 1 and "## Context" not in fake.inputs[0]


@pytest.mark.parametrize("n,para", [(450, 10), (450, 1), (450, 1000), (125, 7)])
def test_parts_cover_every_sentence_once(n, para):
    fake = PartAI(lambda i: {"phrases": [], "senses": []})
    ai.prep(fake, source(n, para))
    parts = sorted(map(ids, fake.inputs))
    assert [i for p in parts for i in p] == list(range(n))
    assert len(parts) > 1
    assert max(map(len, parts)) < 1.5 * min(map(len, parts))
    if para == 10:
        assert all(p[0] % 10 == 0 for p in parts)  # cut between paragraphs


def test_context_is_the_end_of_the_part_before_without_ids():
    parts = ai._parts(source(450).partition("## Sentences\n")[2])
    assert parts[0][0] == []
    for (_, before), (context, _) in zip(parts, parts[1:]):
        assert context and before[-len(context):] == context
        assert sum(map(len, context)) <= ai.CONTEXT_CHARS
    text = ai._phrases_input("# T", *parts[1], 5, [])
    assert "[" not in text.partition("## Context")[2].partition("## Sentences")[0]


def test_merge_keeps_the_first_report_and_skips_foreign_sentences():
    def found(i):
        return {"phrases": [phrase("Figure out", i[0], f"m{i[0]}"), phrase(f"only p{i[0]}", i[0]), phrase("far away", 9999)],
                "senses": [sense("novel", i[-1], f"s{i[0]}")]}
    result, warnings = ai.prep(PartAI(found), source(450))
    texts = [p["text"] for p in result["phrases"]]
    assert texts.count("Figure out") == 1 and "far away" not in texts and len(texts) > 2
    assert result["phrases"][0]["meaning"] == "m0" and [s["meaning"] for s in result["senses"]] == ["s0"]
    assert warnings and all("far away" in w for w in warnings)


def test_one_failed_part_fails_the_whole_and_stops_the_queue():
    calls = []

    def found(i):
        calls.append(i[0])
        if i[0] == 0:
            raise ai.AIError("boom")
        time.sleep(0.2)
        return {"phrases": [], "senses": []}
    with pytest.raises(ai.AIError, match="boom"):
        ai.prep(PartAI(found), source(1600))
    assert len(calls) < len(ai._parts(source(1600).partition("## Sentences\n")[2]))


def test_prep_input_marks_paragraphs(store, conn):
    slug = store.create("a.txt", b"We mitigate risk. It works.\n\nThey figure it out.")
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["mitigate"], [])
    text = workflow.write_prep_input(store, slug).read_text(encoding="utf-8")
    assert text.endswith("[0] We mitigate risk.\n[1] It works.\n\n[2] They figure it out.\n")


# ---------- the limit, saved items and another batch ----------

def test_limit_follows_the_length():
    def quotas(n):
        fake = PartAI(lambda i: {"phrases": [], "senses": []})
        ai.prep(fake, source(n))
        return [int(t.split("at most ")[1].split()[0]) for t in fake.inputs]
    assert quotas(10) == [5]  # 200 words: the minimum
    assert quotas(100) == [10]
    long = quotas(450)
    assert sum(long) == 45 and max(long) - min(long) <= 1


def test_items_over_the_limit_are_cut_by_rank_across_both_kinds():
    def found(i):
        return {"phrases": [phrase(f"p {n}", 0, rank=n) for n in (1, 4, 6, 7)], "senses": [sense(f"s{n}", 0, rank=n) for n in (2, 3, 5)]}
    result, _ = ai.prep(PartAI(found), source(10))
    assert [p["text"] for p in result["phrases"]] == ["p 1", "p 4", "p 6"]
    assert [s["word"] for s in result["senses"]] == ["s2", "s3"]


def test_saved_items_are_sent_and_never_reported_again(env, store):
    with closing(connect(env.db)) as conn:
        vocab.add_phrase(conn, ["the", "novel"], "ignored", "旧短语")
        vocab.add_phrase(conn, ["not", "here"], "new", "没出现")
        vocab.add_sense(conn, "risk", "known", "旧僻义")
    env.step.run(env.article())
    text = next(t for k, t, _ in env.fake.calls if k == "phrases")
    assert "- the novel: 旧短语" in text and "- risk: 旧僻义" in text and "not here" not in text


def test_another_batch(env, store):
    slug = env.article()
    env.step.run(slug)
    assert env.step.more(slug) == 0  # the same phrase again
    assert "- figure out: 弄明白" in env.fake.calls[-1][1] and env.fake.calls[-1][0] == "phrases"

    env.step.ask = PartAI(lambda i: {"phrases": [phrase("novel risk", 0)], "senses": [sense("figure", 1), sense("risk", 0)]})
    assert env.step.more(slug) == 3
    with closing(connect(env.db)) as conn:
        view = workflow.study_view(store, conn, slug, env.step.dictionary)
        assert vocab.find(conn, "phrase", "novel risk")["state"] == "new"
    assert [p["text"] for p in view["phrases"]] == ["figure out", "novel risk"] and len(view["senses"]) == 2
    assert env.step.more(slug) == 0


def test_another_batch_needs_a_finished_article(env):
    assert env.step.more(env.article()) == 0 and env.fake.calls == []


def test_server_finds_more(tmp_path):
    fake = FakeAI()
    c = TestClient(create_app(Settings(root=tmp_path), lambda *_: fake))
    slug = selected(c)
    c.post(f"/api/articles/{slug}/prep")
    assert c.post(f"/api/articles/{slug}/more").json() == {"added": 0}
    fake.errors = {"phrases": ai.AIError("boom")}
    assert c.post(f"/api/articles/{slug}/more").status_code == 502
    assert c.get(f"/api/articles/{slug}").json()["stage"] == "study"


def test_senses_keep_their_places_and_free_places_go_to_the_other_kind():
    def run(phrases, senses):
        result, _ = ai.prep(PartAI(lambda i: {
            "phrases": [phrase(f"p {n}", 0, rank=n) for n in range(1, phrases + 1)],
            "senses": [sense(f"s{n}", 0, rank=50 + n) for n in range(senses)]}), source(10))
        return len(result["phrases"]), len(result["senses"])
    assert run(9, 9) == (3, 2) and run(9, 1) == (4, 1) and run(9, 0) == (5, 0) and run(1, 9) == (1, 4)


def test_a_single_word_phrase_is_a_sense():
    result, _ = ai.prep(PartAI(lambda i: {"phrases": [phrase("stink", 0, "糟透了")], "senses": []}), source(10))
    assert result["phrases"] == [] and result["senses"][0]["word"] == "stink" and result["senses"][0]["meaning"] == "糟透了"


def test_selected_words_go_in_batches_with_the_whole_article():
    lemmas, inputs = [f"w{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(54)], []

    def ask(task, text, images=()):
        if task == "phrases":
            return {"phrases": [], "senses": []}
        head, _, body = text.partition("\n## Sentences\n")
        mine = [x[2:].split(":")[0] for x in head.splitlines() if x.startswith("- ")]
        inputs.append((mine, body, head.startswith("# T\n\n## Selected words")))
        return {"lemma_fix": [{"wrong": mine[1], "right": "x" + mine[1]}], "drop": mine[:1],
                "words": [{"lemma": m, "meaning": "m", "note": "", "sentence": 0, "sentence_zh": ""} for m in mine[1:]]}
    src = source(100, words="\n".join(f"- {x}: 0" for x in lemmas))
    result, _ = ai.prep(ask, src)
    assert len(inputs) == 4 and max(len(m) for m, _, _ in inputs) <= ai.WORDS_BATCH and all(ok for _, _, ok in inputs)
    assert sorted(x for m, _, _ in inputs for x in m) == lemmas
    assert all(body == src.partition("\n## Sentences\n")[2] for _, body, _ in inputs)
    assert len(result["drop"]) == len(result["lemma_fix"]) == 4 and len(result["words"]) == 50


# ---------- the vocab page's add form, filled in by the AI ----------


def test_draft_fills_the_form_and_saves_nothing(tmp_path):
    calls = []

    def ask(task, text, images=()):
        calls.append((task, text))
        return {"text": "take into account", "meaning": "考虑到", "note": "", "sentence_zh": "他们考虑了风险。"}
    c = TestClient(create_app(Settings(root=tmp_path), lambda *_: ask))
    r = c.post("/api/manual/draft", json={"text": " took into  account ", "sentence": "They took the risk into account."})
    assert r.json() == {"text": "take into account", "meaning": "考虑到", "note": "", "translation": "他们考虑了风险。"}
    assert calls == [("draft", "## Entry\ntook into account\n\n## Sentence\nThey took the risk into account.\n")]
    assert c.get("/api/lookup", params={"q": "take into account"}).json()["entry"] is None

    r = c.post("/api/manual", json={"text": "take into account", "meaning": "考虑到", "sentence": "They took the risk into account.",
                                    "translation": "他们考虑了风险。"})
    occ = r.json()["entry"]["occurrences"]
    assert [(o["sentence"], o["translation"]) for o in occ] == [("They took the risk into account.", "他们考虑了风险。")]


def test_draft_without_a_sentence_has_no_translation_and_errors_are_reported(tmp_path):
    answer = {"text": "", "meaning": "缓解", "note": "", "sentence_zh": "x"}
    c = TestClient(create_app(Settings(root=tmp_path), lambda *_: lambda task, text, images=(): answer))
    assert c.post("/api/manual/draft", json={"text": "mitigate"}).json() == \
        {"text": "mitigate", "meaning": "缓解", "note": "", "translation": ""}
    assert c.post("/api/manual/draft", json={"text": "  "}).status_code == 400
    answer.pop("meaning")
    assert c.post("/api/manual/draft", json={"text": "mitigate"}).status_code == 502
    assert TestClient(create_app(Settings(root=tmp_path / "b"))).post(
        "/api/manual/draft", json={"text": "mitigate"}).status_code == 400
