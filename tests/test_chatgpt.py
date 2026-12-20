import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app import ai, chatgpt, providers
from app.chatgpt import PLAN_SCOPE, TOKEN, ChatGPT
from app.config import Settings
from app.providers import Providers
from app.server import create_app


class OpenAI:
    """Stands in for auth.openai.com and api.openai.com."""
    def __init__(self):
        self.requests, self.answer, self.refresh = [], None, None

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.requests.append(r)
        if str(r.url) == TOKEN:
            if self.refresh:
                return self.refresh
            return httpx.Response(200, json={"access_token": f"a{len(self.requests)}", "refresh_token": "r2",
                                             "id_token": "id", "expires_in": 3600, "scope": f"openid {PLAN_SCOPE}"})
        if r.url.path == "/v1/models":
            return httpx.Response(200, json={"models": [{"slug": "gpt-6.3-astra", "visibility": "list"},
                                                        {"slug": "gpt-6-sol", "visibility": "list"},
                                                        {"slug": "x", "visibility": "hidden"}]})
        return self.answer or httpx.Response(200)

    def paths(self):
        return [r.url.path for r in self.requests]


def sse(*events):
    return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))


OK = ({"type": "response.output_text.delta", "delta": '{"markdown":'}, {"type": "response.output_text.delta", "delta": '"hi"}'},
      {"type": "response.completed", "response": {}})


@pytest.fixture
def openai():
    return OpenAI()


@pytest.fixture
def gpt(tmp_path, openai):
    return ChatGPT(tmp_path / "data" / "chatgpt.json", httpx.MockTransport(openai))


def sign_in(gpt, expires=3600, **more):
    gpt._save({"client_id": "c1", "subject": "u1", "email": "me@x.com", "access_token": "a0", "refresh_token": "r1",
               "expires_at": time.time() + expires, "scopes": [PLAN_SCOPE], **more})


def test_ask(gpt, openai):
    sign_in(gpt)
    openai.answer = sse(*OK)
    assert gpt.ask("gpt-6-sol", "ocr", "read") == {"markdown": "hi"}
    r = openai.requests[0]
    body = json.loads(r.content)
    assert r.headers["authorization"] == "Bearer a0" and body["model"] == "gpt-6-sol"
    assert body["store"] is False and body["stream"] is True and body["text"]["format"]["schema"] == ai.SCHEMAS["ocr"]


def test_ask_sends_images(gpt, openai, tmp_path):
    import pymupdf
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).save(tmp_path / "p.png")
    sign_in(gpt)
    openai.answer = sse(*OK)
    gpt.ask("m", "ocr", "read", [tmp_path / "p.png"])
    image, text = json.loads(openai.requests[0].content)["input"][0]["content"]
    assert image["image_url"].startswith("data:image/png;base64,") and text["text"] == "read"


def test_failures_are_not_retried(gpt, openai):
    sign_in(gpt)
    limit = {"code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}
    cases = [(httpx.Response(429, json={"error": limit}), ai.UsageLimit),
             (sse({"type": "response.failed", "response": {"error": limit}}), ai.UsageLimit),
             (httpx.Response(401, json={"detail": "bad token"}), ai.AIError),
             (httpx.Response(503, text="down"), ai.AIError),
             (sse(*OK[:2]), ai.AIError)]  # cut off
    for n, (answer, error) in enumerate(cases, 1):
        openai.answer = answer
        with pytest.raises(error):
            gpt.ask("m", "ocr", "read")
        assert len(openai.requests) == n


def test_token_is_refreshed_and_the_new_one_kept(gpt, openai):
    sign_in(gpt, expires=10)
    openai.answer = sse(*OK)
    gpt.ask("m", "ocr", "read")
    assert b"refresh_token=r1" in openai.requests[0].content
    saved = json.loads(gpt.path.read_text("utf-8"))
    assert saved["refresh_token"] == "r2" and saved["email"] == "me@x.com"
    openai.answer = sse(*OK)
    gpt.ask("m", "ocr", "read")
    assert openai.paths().count(urlsplit(TOKEN).path) == 1


def test_refused_refresh_asks_to_sign_in_again(gpt, openai):
    sign_in(gpt, expires=10)
    openai.refresh = httpx.Response(400, json={"error": "invalid_grant"})
    with pytest.raises(ai.AIError, match="设置"):
        gpt.ask("m", "ocr", "read")


def test_not_signed_in(gpt, openai):
    with pytest.raises(ai.AIError, match="还没有登录"):
        gpt.ask("m", "ocr", "read")
    sign_in(gpt, scopes=["openid"])  # plan use not allowed
    with pytest.raises(ai.AIError):
        gpt.ask("m", "ocr", "read")
    assert openai.requests == []


# ---------- settings page ----------

@pytest.fixture
def no_claude(monkeypatch):
    monkeypatch.setattr(providers.shutil, "which", lambda name: None)


@pytest.fixture
def web(tmp_path, gpt, no_claude, monkeypatch):
    monkeypatch.setattr(chatgpt, "check_id_token", lambda token, client, nonce: {"sub": "u1", "email": "me@x.com"})
    app = create_app(Settings(root=tmp_path), lambda s, owner: Providers(s.ai_path, gpt, owner))
    return TestClient(app, base_url="http://127.0.0.1:8765", follow_redirects=False)


def view(c):
    d = c.get("/api/ai").json()
    return d["provider"], {p["id"]: p for p in d["providers"]}


def start(c):
    r = c.post("/api/ai/login", json={"provider": "chatgpt"}).json()
    return r, {k: v[0] for k, v in parse_qs(urlsplit(r["url"]).query).items()}


def test_sign_in_on_this_computer(web, openai):
    assert view(web)[0] == "chatgpt" and not view(web)[1]["chatgpt"]["ready"]
    r, q = start(web)
    assert q["redirect_uri"] == "http://127.0.0.1:8765/auth/callback" and r["paste"] is False
    back = web.get("/auth/callback", params={"state": q["state"], "code": "k", "client_id": "c1"})
    assert back.headers["location"] == "/settings"
    p = view(web)[1]["chatgpt"]
    assert p["ready"] and p["account"] == "me@x.com" and p["models"] == ["gpt-6.3-astra", "gpt-6-sol"]
    again = web.get("/auth/callback", params={"state": q["state"], "code": "k", "client_id": "c1"})
    assert "error=" in again.headers["location"]  # works once


def test_sign_in_through_the_public_address(web):
    c = TestClient(web.app, base_url="https://words.example.com")
    r, q = start(c)
    assert q["redirect_uri"] == "http://127.0.0.1:1455/auth/callback" and r["paste"] is True
    url = f"http://127.0.0.1:1455/auth/callback?code=k&client_id=c1&state={q['state']}"
    assert c.post("/api/ai/callback", json={"url": url}).status_code == 200
    assert view(c)[1]["chatgpt"]["ready"]
    assert c.post("/api/ai/login", json={"provider": "claude"}).status_code == 400


def test_callback_with_a_wrong_state_is_refused(web, openai, gpt):
    _, q = start(web)
    assert "error=" in web.get("/auth/callback?state=x&code=k&client_id=c1").headers["location"]
    assert openai.requests == [] and not gpt.ready()
    web.get("/auth/callback", params={"state": q["state"], "code": "k", "client_id": "c1"})
    assert gpt.ready()  # the real one still works


def test_other_account_needs_sign_out(web, gpt):
    sign_in(gpt, subject="someone")
    _, q = start(web)
    r = web.get("/auth/callback", params={"state": q["state"], "code": "k", "client_id": "c1"})
    assert "error=" in r.headers["location"] and gpt._load()["subject"] == "someone"
    assert web.post("/api/ai/logout", json={"provider": "chatgpt"}).status_code == 200
    assert not gpt.path.exists()


def test_choice_is_kept_per_provider(web, tmp_path, gpt, monkeypatch):
    put = lambda **b: web.put("/api/ai", json=b).status_code
    assert put(provider="chatgpt", model="gpt-6-sol") == put(provider="claude", model="opus") == 200
    assert put(provider="x") == put(provider="claude", model="--bad") == put(provider="chatgpt", model="--bad") == 400
    asked = []
    monkeypatch.setattr(ai, "ask_claude", lambda *a: asked.append(a))
    monkeypatch.setattr(gpt, "ask", lambda *a: asked.append(a))
    p = Providers(tmp_path / "data" / "ai.json", gpt)  # after a restart
    p("ocr", "t")
    assert put(provider="chatgpt") == 200
    p("ocr", "t")
    assert put(provider="claude", model="auto") == 200
    p("ocr", "t")
    assert asked == [("ocr", "t", (), "opus"), ("gpt-6-sol", "ocr", "t", ()), ("ocr", "t", (), None)]


def test_page_without_web_ai(tmp_path):
    c = TestClient(create_app(Settings(root=tmp_path)))
    assert c.get("/settings").status_code == 200 and c.get("/api/ai").status_code == 400
