import asyncio
import socket
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone

import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp.client.client import Client

from app import mcp_server, review, vocab, workflow
from app.config import DAILY_NEW_LIMIT, Settings
from app.db import connect, now_iso
from app.server import create_app
from conftest import make_dict


@pytest.fixture
def env(tmp_path):
    class Env:
        db = tmp_path / "vocab.db"
        dictionary = make_dict(tmp_path, {"mitigate": 9000, "account": 500, "take": 50, "into": 60},
                               {"mitigated": "mitigate", "took": "take"})
        server = mcp_server.build(db, dictionary)

        def conn(self):
            return closing(connect(self.db))

        def call(self, name, **args):
            async def go():
                async with Client(self.server) as c:
                    return await c.call_tool(name, args)
            return asyncio.run(go())

        def ok(self, name, **args):
            r = self.call(name, **args)
            assert not r.is_error, r.content
            return r.structured_content

        def error(self, name, **args):
            r = self.call(name, **args)
            assert r.is_error
            return r.content[0].text

        def learning(self, *words):
            with self.conn() as c:
                ids = [vocab.create_entry(c, "word", w, "new", meaning=w + "的意思") for w in words]
                for i in ids:
                    review.start_learning(c, i)
                return ids

        def dump(self):
            with self.conn() as c:
                return list(c.iterdump())
    return Env()


def test_tools_and_annotations(env):
    async def go():
        async with Client(env.server) as c:
            return (await c.list_tools()).tools
    tools = {t.name: t.annotations for t in asyncio.run(go())}
    assert set(tools) == {"get_due_words", "rate_review", "add_word", "update_word"}
    assert [n for n, a in tools.items() if a.read_only_hint] == ["get_due_words"]


def test_card_is_linked_and_served(env):
    async def go():
        async with Client(env.server) as c:
            tools = (await c.list_tools()).tools
            return tools, (await c.read_resource(mcp_server.CARD_URI)).contents[0]
    tools, page = asyncio.run(go())
    assert {t.name for t in tools if t.meta and t.meta["ui"]["resourceUri"] == mcp_server.CARD_URI} \
        == {"get_due_words", "add_word"}
    assert page.mime_type == "text/html;profile=mcp-app" and "speechSynthesis" in page.text


def test_old_card_addresses_serve_the_current_page(env):
    async def go():
        async with Client(env.server) as c:
            return [(await c.read_resource(f"ui://preread/card-v{v}.html")).contents[0].text
                    for v in range(1, mcp_server.CARD_VERSION + 1)]
    assert set(asyncio.run(go())) == {mcp_server.CARD.read_text(encoding="utf-8")}


def test_phonetic_is_returned(env, monkeypatch):
    real = env.dictionary.lookup
    monkeypatch.setattr(env.dictionary, "lookup", lambda w: {**(real(w) or {}), "phonetic": "ipa-" + w})
    for _ in range(2):  # added, then found
        assert env.ok("add_word", text="mitigated")["entry"]["phonetic"] == "ipa-mitigate"
    assert env.ok("get_due_words")["words"][0]["phonetic"] == "ipa-mitigate"
    assert env.ok("add_word", text="took into account")["entry"]["phonetic"] == ""


def test_due_words_match_the_review_page(env):
    assert env.ok("get_due_words") == {"due_count": 0, "waiting": 0, "words": []}
    env.learning(*[f"w{i}" for i in range(12)])
    with env.conn() as c:
        cards = workflow.review_cards(c, env.dictionary)
    for limit, n in ((None, 10), (3, 3), (50, 12)):
        r = env.ok("get_due_words", **({"limit": limit} if limit else {}))
        assert r["due_count"] == 12
        assert r["words"] == [{k: v for k, v in card.items() if k != "speak"} for card in cards[:n]]
    env.error("get_due_words", limit=0)
    env.error("get_due_words", limit=51)


def test_extra_goes_past_the_daily_limits_like_the_review_page(env):
    with env.conn() as c:
        for i in range(DAILY_NEW_LIMIT + 12):
            vocab.create_entry(c, "word", f"w{i}", "new", meaning="意思")
    today = env.ok("get_due_words", limit=50)
    assert (today["due_count"], today["waiting"]) == (DAILY_NEW_LIMIT, 12)
    for w in today["words"]:
        env.ok("rate_review", id=w["id"], rating=3)
    assert env.ok("get_due_words") == {"due_count": 0, "waiting": 12, "words": []}
    with env.conn() as c:
        cards = workflow.review_cards(c, env.dictionary, extra=10)
    batch = env.ok("get_due_words", extra=True)
    assert (batch["due_count"], batch["waiting"]) == (10, 2)
    assert [w["id"] for w in batch["words"]] == [card["id"] for card in cards]
    for w in batch["words"]:
        env.ok("rate_review", id=w["id"], rating=3)
    assert env.ok("get_due_words") == {"due_count": 0, "waiting": 2, "words": []}
    assert len(env.ok("get_due_words", extra=True)["words"]) == 2


def test_rating_matches_the_web_and_counts_once(env, tmp_path):
    a, b, c_, d = env.learning("alpha", "beta", "gamma", "delta")
    for eid, rating in ((a, 1), (b, 2), (c_, 3)):
        r = env.ok("rate_review", id=eid, rating=rating)
        with env.conn() as c:
            entry = vocab.get_entry(c, eid)
            twin = vocab.create_entry(c, "word", f"twin{rating}", "new")
            review.start_learning(c, twin)
            expected = review.rate(c, twin, rating)
        assert (r["state"], r["due"]) == (entry["state"], entry["due"])
        gap = datetime.fromisoformat(r["due"]) - datetime.fromisoformat(expected["due"])
        assert abs(gap) < timedelta(minutes=1)
    before = env.dump()
    assert "不用复习" in env.error("rate_review", id=a, rating=3)
    assert "找不到" in env.error("rate_review", id=999, rating=3)
    env.error("rate_review", id=d, rating=4)
    assert env.dump() == before
    with env.conn() as c:
        vocab.set_state(c, d, "known")
    assert "不用复习" in env.error("rate_review", id=d, rating=3)


def test_parallel_ratings_count_once(env):
    [a] = env.learning("alpha")

    async def go():
        async with Client(env.server) as c:
            return await asyncio.gather(*[c.call_tool("rate_review", {"id": a, "rating": 3}) for _ in range(5)])
    assert sorted(r.is_error for r in asyncio.run(go())) == [False] + [True] * 4
    with env.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM review_log WHERE kind='review'").fetchone()[0] == 1


def test_add_new_word_is_due_today(env):
    r = env.ok("add_word", text=" Mitigated ", meaning="缓解", note="正式", sentence="It mitigated risk.",
               sentence_zh="它降低了风险。")
    assert r["added"] and r["in_dict"]
    e = r["entry"]
    assert (e["text"], e["state"], e["meaning"], e["note"]) == ("mitigate", "learning", "缓解", "正式")
    assert [{k: v for k, v in s.items() if k != "id"} for s in e["sentences"]] == [{"sentence": "It mitigated risk.", "translation": "它降低了风险。", "source": "手动添加"}]
    [w] = env.ok("get_due_words")["words"]
    assert (w["id"], w["example_zh"]) == (e["id"], "它降低了风险。")
    assert env.ok("rate_review", id=e["id"], rating=3)["state"] == "learning"


@pytest.mark.parametrize("state", ["new", "learning", "known", "ignored"])
def test_existing_word_is_returned_unchanged(env, state):
    with env.conn() as c:
        eid = vocab.create_entry(c, "word", "mitigate", "new", meaning="旧释义")
        vocab.add_occurrence(c, eid, "a.txt", "Old sentence.", "旧句子")
        with c:
            c.execute("UPDATE entries SET state=?, due=? WHERE id=?",
                      (state, now_iso(datetime.now(timezone.utc) + timedelta(days=9)) if state == "learning" else None, eid))
    before = env.dump()
    r = env.ok("add_word", text="mitigated", meaning="新释义", sentence="New one.")
    assert not r["added"]
    assert (r["entry"]["id"], r["entry"]["state"], r["entry"]["meaning"]) == (eid, state, "旧释义")
    assert [s["sentence"] for s in r["entry"]["sentences"]] == ["Old sentence."]
    assert env.dump() == before


@pytest.mark.parametrize("text, again, kind", [
    ("took into account", "take into account", "phrase"),
    ("well-being", "Well-Being", "word"),
    ("flibbertix", "flibbertix", "word"),
])
def test_adding_twice_adds_once(env, text, again, kind):
    first = env.ok("add_word", text=text)
    assert first["added"] and first["entry"]["type"] == kind and not first["in_dict"]
    before = env.dump()
    second = env.ok("add_word", text=again)
    assert not second["added"] and second["entry"] == first["entry"]
    assert env.dump() == before


def test_update_word(env):
    eid = env.ok("add_word", text="took into account", meaning="考虑", note="旧说明",
                 sentence="They took it into account.")["entry"]["id"]
    with env.conn() as c:
        for i in range(4):
            vocab.add_occurrence(c, eid, "a.txt", f"Sentence {i}.")
    before = env.dump()
    shown = env.ok("update_word", text="take into account")["entry"]
    assert shown["id"] == eid and len(shown["sentences"]) == 5
    assert env.ok("update_word", id=eid)["entry"] == shown
    assert env.dump() == before
    bad = [s["id"] for s in shown["sentences"] if s["sentence"].startswith("Sentence")][:2]
    r = env.ok("update_word", id=eid, meaning=" 把…考虑在内 ", delete_sentences=bad,
               add_sentence="Take the cost into account.", sentence_zh="把成本考虑在内。")["entry"]
    assert (r["meaning"], r["note"]) == ("把…考虑在内", "旧说明")
    assert [s["sentence"] for s in r["sentences"]][:1] == ["Take the cost into account."]
    assert r["sentences"][0]["translation"] == "把成本考虑在内。"
    assert [s["sentence"] for s in r["sentences"]][1:] == ["Sentence 1.", "Sentence 0.", "They took it into account."]
    assert env.ok("update_word", id=eid, note="")["entry"]["note"] == ""
    assert env.ok("update_word", id=eid)["entry"]["meaning"] == "把…考虑在内"


def test_update_word_refuses(env):
    a = env.ok("add_word", text="mitigate", sentence="It mitigated risk.")["entry"]
    b = env.ok("add_word", text="account", sentence="An account.")["entry"]
    before = env.dump()
    assert "没有这个词" in env.error("update_word", text="flibbertix", meaning="x")
    assert "没有这个词" in env.error("update_word", id=999, meaning="x")
    assert "请给出" in env.error("update_word", meaning="x")
    assert "释义不能为空" in env.error("update_word", id=a["id"], meaning="  ")
    assert "不属于" in env.error("update_word", id=a["id"], meaning="新", delete_sentences=[b["sentences"][0]["id"]])
    assert env.dump() == before


def test_empty_text(env):
    assert "请输入单词" in env.error("add_word", text="  ")


def test_off_by_default(tmp_path):
    assert TestClient(create_app(Settings(root=tmp_path))).post("/mcp", json={}).status_code == 404


def test_only_listed_hosts(tmp_path):
    with TestClient(create_app(Settings(root=tmp_path), mcp_url="https://words.example")) as c:
        def status(host, **headers):
            return c.post("/mcp", json={}, headers={"host": host, **headers}).status_code
        assert status("evil.example") == 421
        assert status("words.example", origin="https://evil.example") == 403
        assert status("words.example") not in (403, 404, 421)
        assert status("127.0.0.1:8765") not in (403, 404, 421)
        assert c.get("/api/articles").status_code == 200


@contextmanager
def serving(make_app):
    """Run make_app(url) on a free local port."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(make_app(url), port=port, log_level="error"))
    t = threading.Thread(target=server.run)
    t.start()
    try:
        deadline = time.time() + 20
        while not server.started and time.time() < deadline:
            time.sleep(0.02)
        yield url
    finally:
        server.should_exit = True
        t.join(20)


def test_over_http(tmp_path):
    with serving(lambda url: create_app(Settings(root=tmp_path), mcp_url=url)) as url:
        async def go():
            async with Client(url + "/mcp") as c:
                return await c.call_tool("get_due_words", {})
        assert asyncio.run(go()).structured_content == {"due_count": 0, "waiting": 0, "words": []}


def test_phrase_is_shown_as_written(env):
    e = env.ok("add_word", text="Take  someone/something for granted")["entry"]
    assert e["text"] == "Take someone/something for granted"
    with env.conn() as c:
        assert vocab.get_entry(c, e["id"])["text"] == "take someone for granted"
    assert [w["display"] for w in env.ok("get_due_words")["words"]] == ["Take someone/something for granted"]
    assert not env.ok("add_word", text="take someone for granted")["added"]


def test_similar_phrase_needs_force(env):
    first = env.ok("add_word", text="put together a team")["entry"]
    before = env.dump()
    r = env.ok("add_word", text="put together")
    assert not r["added"] and "entry" not in r
    assert [s["id"] for s in r["similar"]] == [first["id"]]
    assert env.dump() == before
    r = env.ok("add_word", text="put together", force=True)
    assert r["added"] and r["entry"]["text"] == "put together"
