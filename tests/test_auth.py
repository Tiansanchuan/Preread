import pytest
from fastapi.testclient import TestClient

from app import auth, cli
from app.config import Settings
from app.server import create_app

PW = "correct horse battery"


@pytest.fixture
def settings(tmp_path):
    s = Settings(root=tmp_path)
    auth.set_password(s.auth_path, PW)
    return s


def client(settings, **kw):
    return TestClient(create_app(settings), follow_redirects=False, **kw)


def test_no_password_means_no_login(tmp_path):
    assert client(Settings(root=tmp_path)).get("/api/articles").status_code == 200


def test_everything_needs_login(settings):
    c = client(settings)
    r = c.get("/article?slug=a&x=1")
    assert r.status_code == 303 and r.headers["location"] == "/login?next=%2Farticle%3Fslug%3Da%26x%3D1"
    assert c.get("/openapi.json").status_code == 303
    assert c.get("/api/articles").status_code == 401
    assert c.post("/api/manual", json={"text": "x"}).status_code == 401
    assert c.delete("/api/entries/1").status_code == 401
    assert c.get("/static/../api/articles").status_code == 401
    assert c.get("/static/%2e%2e/%2e%2e/data/auth.json").status_code != 200
    assert c.get("/login").status_code == 200
    assert c.get("/static/common.js").status_code == 200


def test_login_and_restart(settings):
    c = client(settings)
    assert c.post("/login", json={"password": "wrong"}).status_code == 401
    r = c.post("/login", json={"password": PW})
    assert r.status_code == 200
    assert "httponly" in r.headers["set-cookie"].lower() and "secure" not in r.headers["set-cookie"].lower()
    assert c.get("/api/articles").status_code == 200
    again = client(settings, cookies=dict(c.cookies))
    assert again.get("/api/articles").status_code == 200
    auth.set_password(settings.auth_path, PW + "2")  # signs out every device
    assert client(settings, cookies=dict(c.cookies)).get("/api/articles").status_code == 401


def test_secure_cookie_over_https(settings):
    r = client(settings, base_url="https://testserver").post("/login", json={"password": PW})
    assert "secure" in r.headers["set-cookie"].lower()


@pytest.mark.parametrize("token", ["", ".", "x", "..", "preread.9999999999.", "preread.9999999999.abc", "é.é.é", "bob.9999999999.abc"])
def test_forged_session(settings, token):
    assert auth.Accounts(settings).session_user(token) is None


def test_expired_session(settings, monkeypatch):
    a = auth.Accounts(settings)
    token = a.new_session(auth.OWNER)
    assert a.session_user(token) == auth.OWNER
    later = auth.time.time() + auth.SESSION_SECONDS + 1
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert a.session_user(token) is None


def test_too_many_failures(settings, monkeypatch):
    c = client(settings)
    for _ in range(auth.MAX_FAILURES):
        assert c.post("/login", json={"password": "wrong"}).status_code == 401
    assert c.post("/login", json={"password": PW}).status_code == 429
    later = auth.time.time() + auth.LOCK_SECONDS + 1
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert c.post("/login", json={"password": PW}).status_code == 200


def test_cross_site_post_refused(settings):
    c = client(settings)
    c.post("/login", json={"password": PW})
    body = {"text": "hello"}
    assert c.post("/api/manual", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/manual", json=body, headers={"Origin": "http://testserver"}).status_code != 403


def test_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    assert cli.main(["serve", "--require-login"]) == 1  # refuses to start unprotected
    answers = iter(["short", "short", PW, "different!!", PW, PW])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: next(answers))
    assert cli.main(["set-password"]) == 1
    assert cli.main(["set-password"]) == 1
    assert not Settings().auth_path.exists()
    assert cli.main(["set-password"]) == 0
    assert PW not in Settings().auth_path.read_text()
