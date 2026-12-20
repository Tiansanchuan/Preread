"""Several users on one server: each sees only their own data."""
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app import ai, auth, cli, workflow
from app.config import Settings
from app.providers import Providers
from app.server import create_app
from test_oauth import AUTHORIZE, BASE, CLIENT, exchange

PW = {"preread": "owner password", "alice": "alice password", "bob": "bob's password"}


@pytest.fixture
def settings(tmp_path):
    s = Settings(root=tmp_path)
    for name, pw in PW.items():
        auth.set_password((s if name == auth.OWNER else s.user(name)).auth_path, pw)
    return s


def sign_in(app, name):
    c = TestClient(app, follow_redirects=False)
    assert c.post("/login", json={"username": name, "password": PW[name]}).status_code == 200
    return c


def test_each_user_has_their_own_data(settings):
    app = create_app(settings)
    users = {name: sign_in(app, name) for name in PW}
    for name, c in users.items():
        assert c.get("/api/me").json() == {"user": name}
        assert c.post("/api/manual", json={"text": name}).status_code == 200
    slug = users["alice"].post("/api/articles", files={"file": ("a.txt", b"We mitigate risk.")}).json()["slug"]
    for name, c in users.items():
        assert [e["display"] for e in c.get("/api/vocab").json()["items"]] == [name]
        mine = name == "alice"
        assert len(c.get("/api/articles").json()) == mine
        for path in ("", "/candidates", "/file/original.txt"):
            assert c.get(f"/api/articles/{slug}{path}").status_code == (200 if mine else 404)
    assert users["bob"].delete(f"/api/articles/{slug}").status_code == 404
    assert (settings.user("alice").reading_dir / slug).is_dir() and settings.user("bob").db_path.exists()


def test_login(settings):
    c = TestClient(create_app(settings), follow_redirects=False)
    for name, pw in (("alice", PW["bob"]), ("nobody", PW["alice"]), ("../alice", PW["alice"]), ("", "x")):
        assert c.post("/login", json={"username": name, "password": pw}).status_code == 401
    assert c.post("/login", json={"username": " Alice ", "password": PW["alice"]}).status_code == 200
    assert c.get("/api/me").json() == {"user": "alice"}
    assert c.post("/logout").status_code == 200
    assert c.get("/api/me").status_code == 401


def test_own_login_gives_no_new_guesses_at_others(settings):
    c = TestClient(create_app(settings))
    codes = []
    for _ in range(auth.MAX_FAILURES + 1):
        codes.append(c.post("/login", json={"username": "bob", "password": "guess"}).status_code)
        c.post("/login", json={"username": "alice", "password": PW["alice"]})
    assert codes == [401] * auth.MAX_FAILURES + [429]


def test_session_cannot_be_renamed(settings):
    a = auth.Accounts(settings)
    rest = a.new_session("alice").split(".", 1)[1]
    assert a.session_user("alice." + rest) == "alice" and a.session_user("bob." + rest) is None


def test_new_password_signs_out_one_user(settings):
    app = create_app(settings)
    cookies = {name: dict(sign_in(app, name).cookies) for name in PW}
    auth.set_password(settings.user("alice").auth_path, "another password")
    settings.user("bob").auth_path.unlink()  # blocked; the data stays
    app = create_app(settings)
    codes = {n: TestClient(app, cookies=k).get("/api/articles").status_code for n, k in cookies.items()}
    assert codes == {"preread": 200, "alice": 401, "bob": 401}


def test_mcp_belongs_to_the_user_who_allowed_it(settings):
    with TestClient(create_app(settings, mcp_url=BASE), base_url=BASE, follow_redirects=False) as c:
        def call(token, tool, **args):
            return c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                        "params": {"name": tool, "arguments": args}},
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                                   "MCP-Protocol-Version": "2025-06-18"})

        tokens = {}
        for name in PW:
            r = c.post("/oauth/authorize", params=AUTHORIZE, json={"username": name, "password": PW[name]})
            t = exchange(c, parse_qs(urlsplit(r.json()["redirect"]).query)["code"][0]).json()
            r = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                                             "client_id": CLIENT})
            tokens[name] = r.json()["access_token"]
        for name, t in tokens.items():
            assert call(t, "add_word", text=name, meaning="x").json()["result"]["structuredContent"]["added"]
        for name, t in tokens.items():
            due = call(t, "get_due_words").json()["result"]["structuredContent"]
            assert due["due_count"] == 1 and name in json.dumps(due["words"])
        assert call(tokens["alice"].replace("alice", "bob"), "get_due_words").status_code == 401


def test_ai_sign_in_is_per_user_and_claude_is_the_owners(settings, monkeypatch):
    monkeypatch.setattr("app.providers.shutil.which", lambda _: None)
    app = create_app(settings, Providers.of)
    owner, alice = sign_in(app, "preread"), sign_in(app, "alice")

    def ids(c):
        return [p["id"] for p in c.get("/api/ai").json()["providers"]]
    assert ids(owner) == ["chatgpt", "claude"] and ids(alice) == ["chatgpt"]
    assert alice.put("/api/ai", json={"provider": "claude"}).status_code == 400
    assert owner.put("/api/ai", json={"provider": "claude"}).status_code == 200
    assert alice.get("/api/ai").json()["provider"] == "chatgpt"
    own = settings.user("alice")
    own.ai_path.write_text(json.dumps({"provider": "claude"}))  # even if the file says so
    p = Providers.of(own, False)
    assert p.chosen()[0] == "chatgpt" and p.chatgpt.path == own.chatgpt_path
    with pytest.raises(ai.AIError):
        p.login_claude()


def test_one_article_is_parsed_at_a_time(settings, monkeypatch):
    app, running, most = create_app(settings), [], []
    real = workflow.ex.extract

    def slow(*a):
        running.append(1)
        most.append(len(running))
        time.sleep(0.1)
        running.pop()
        return real(*a)
    monkeypatch.setattr(workflow.ex, "extract", slow)
    clients = [sign_in(app, n) for n in PW]
    threads = [threading.Thread(target=c.post, args=("/api/articles",),
                                kwargs={"files": {"file": ("a.txt", b"We mitigate risk.")}}) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert most == [1, 1, 1] and all(len(c.get("/api/articles").json()) == 1 for c in clients)


def test_add_user(tmp_path, monkeypatch):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: "a long password")
    assert cli.main(["add-user", "alice"]) == 1  # the owner comes first
    assert cli.main(["set-password"]) == 0
    for bad in ("../x", "Alice", "a.b", "preread", ""):
        assert cli.main(["add-user", bad]) == 1
    assert cli.main(["set-password", "alice"]) == 1  # a typo makes no user
    assert not Settings().users_dir.exists()
    assert cli.main(["add-user", "alice"]) == 0
    assert cli.main(["add-user", "alice"]) == 1
    assert cli.main(["set-password", "alice"]) == 0
    assert list(auth.Accounts(Settings())) == ["preread", "alice"]
