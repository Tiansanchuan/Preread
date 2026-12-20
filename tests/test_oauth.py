import asyncio
import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp.client.client import Client

from app import auth, cli, oauth
from app.config import Settings
from app.server import create_app
from test_mcp import serving

PW = "correct horse battery"
BASE = "https://words.example"
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
CLIENT = "https://chatgpt.com/oauth/client.json"
CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
AUTHORIZE = {"response_type": "code", "client_id": CLIENT, "redirect_uri": CALLBACK, "state": "s&1",
             "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": BASE + "/mcp", "scope": "vocab"}


@pytest.fixture
def settings(tmp_path):
    s = Settings(root=tmp_path)
    auth.set_password(s.auth_path, PW)
    return s


@pytest.fixture
def c(settings):
    with TestClient(create_app(settings, mcp_url=BASE), base_url=BASE, follow_redirects=False) as client:
        yield client


def allow(c, password=PW, **changes):
    return c.post("/oauth/authorize", params={**AUTHORIZE, **changes}, json={"password": password})


def get_code(c, **changes):
    r = allow(c, **changes)
    assert r.status_code == 200, r.text
    url = urlsplit(r.json()["redirect"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert (q["state"], q["iss"]) == ("s&1", BASE)
    return q["code"]


def exchange(c, code, **changes):
    data = {"grant_type": "authorization_code", "code": code, "client_id": CLIENT, "redirect_uri": CALLBACK,
            "code_verifier": VERIFIER, "resource": BASE + "/mcp", **changes}
    return c.post("/oauth/token", data={k: v for k, v in data.items() if v is not None})


def mcp(c, token=None):
    """The status of an MCP request: 401 means that the token was refused."""
    headers = {"Accept": "application/json, text/event-stream", **({"Authorization": f"Bearer {token}"} if token else {})}
    return c.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})


def test_discovery(c):
    r = mcp(c)
    assert r.status_code == 401
    where = BASE + "/.well-known/oauth-protected-resource/mcp"
    assert f'resource_metadata="{where}"' in r.headers["www-authenticate"]
    for url in (where, BASE + "/.well-known/oauth-protected-resource"):
        prm = c.get(url).json()
        assert prm["resource"] == BASE + "/mcp" and prm["authorization_servers"] == [BASE]
    meta = c.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == BASE
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["token_endpoint_auth_methods_supported"] == ["none"]
    assert meta["client_id_metadata_document_supported"] is True
    assert meta["authorization_response_iss_parameter_supported"] is True
    assert "registration_endpoint" not in meta
    assert c.get("/.well-known/openid-configuration").status_code == 404


def test_full_flow(c):
    page = c.get("/oauth/authorize", params=AUTHORIZE)
    assert page.status_code == 200 and page.headers["x-frame-options"] == "DENY"
    r = exchange(c, get_code(c))
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    t = r.json()
    assert t["token_type"] == "Bearer" and t["expires_in"] == 3600
    assert mcp(c, t["access_token"]).status_code == 200
    r = c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": CLIENT})
    assert r.status_code == 200 and mcp(c, r.json()["access_token"]).status_code == 200


def test_callback_id_client(c):
    ids = {"client_id": "https://chatgpt.com/oauth/ab-1_c/client.json",
           "redirect_uri": "https://chatgpt.com/connector/oauth/ab-1_c"}
    assert exchange(c, get_code(c, **ids), **ids).status_code == 200
    assert allow(c, **{**ids, "redirect_uri": "https://chatgpt.com/connector/oauth/other"}).status_code == 400


def test_tokens_and_cookies_do_not_mix(c, settings):
    t = exchange(c, get_code(c)).json()
    access, refresh = t["access_token"], t["refresh_token"]
    a = auth.Accounts(settings)
    session = a.new_session(auth.OWNER)
    assert mcp(c, refresh).status_code == 401
    assert mcp(c, session).status_code == 401
    assert a.session_user(access) is None and a.session_user(refresh) is None
    assert c.get("/api/articles", headers={"Authorization": f"Bearer {access}"}).status_code == 401
    assert c.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": access, "client_id": CLIENT}).status_code == 400
    c.cookies.set(auth.COOKIE, session)
    assert c.get("/api/articles").status_code == 200
    assert mcp(c).status_code == 401  # the web cookie does not open /mcp


def test_forged_and_expired_tokens(c, settings, monkeypatch):
    t = exchange(c, get_code(c)).json()
    good = t["access_token"]
    for bad in ("x", "..", "é", good[:-1] + ("0" if good[-1] != "0" else "1"), good.replace(".", ".9", 1)):
        assert mcp(c, bad.encode()if not bad.isascii() else bad).status_code == 401
    other = oauth.OAuth(auth.Accounts(settings), "https://other.example")
    assert other.user("access", good) is None  # bound to this server's address
    now = oauth.time.time()
    monkeypatch.setattr(oauth.time, "time", lambda: now + 3601)
    r = mcp(c, good)
    assert r.status_code == 401 and 'error="invalid_token"' in r.headers["www-authenticate"]
    refresh = {"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": CLIENT}
    assert c.post("/oauth/token", data=refresh).status_code == 200
    monkeypatch.setattr(oauth.time, "time", lambda: now + oauth.REFRESH_SECONDS + 1)
    assert c.post("/oauth/token", data=refresh).json() == {"error": "invalid_grant"}


def test_new_password_signs_chatgpt_out(c, settings):
    t = exchange(c, get_code(c)).json()
    auth.set_password(settings.auth_path, PW + "2")
    with TestClient(create_app(settings, mcp_url=BASE), base_url=BASE) as again:
        assert mcp(again, t["access_token"]).status_code == 401
        r = again.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["refresh_token"], "client_id": CLIENT})
        assert r.status_code == 400


@pytest.mark.parametrize("change", [
    {"code_verifier": "w" * 50}, {"code_verifier": None}, {"redirect_uri": CALLBACK + "x"}, {"client_id": "other"},
    {"resource": "https://other.example/mcp"}])
def test_bad_exchange_burns_the_code(c, change):
    code = get_code(c)
    assert exchange(c, code, **change).json() == {"error": "invalid_grant"}
    assert exchange(c, code).json() == {"error": "invalid_grant"}


def test_code_works_once_and_expires(c, monkeypatch):
    code = get_code(c)
    assert exchange(c, code).status_code == 200
    assert exchange(c, code).json() == {"error": "invalid_grant"}
    code, now = get_code(c), oauth.time.time()
    monkeypatch.setattr(oauth.time, "time", lambda: now + 301)
    assert exchange(c, code).json() == {"error": "invalid_grant"}
    assert c.post("/oauth/token", data={"grant_type": "password"}).json() == {"error": "unsupported_grant_type"}


@pytest.mark.parametrize("change", [
    {"redirect_uri": "https://evil.example/"}, {"redirect_uri": "https://chatgpt.com.evil.example/connector/oauth/a"},
    {"client_id": "https://evil.example/client.json"}, {"redirect_uri": CALLBACK + "\n"}])
def test_unknown_client_is_never_redirected(c, change):
    r = c.get("/oauth/authorize", params={**AUTHORIZE, **change})
    assert r.status_code == 400 and "location" not in r.headers
    assert allow(c, **change).status_code == 400


@pytest.mark.parametrize("change, error", [
    ({"response_type": "token"}, "unsupported_response_type"), ({"code_challenge": ""}, "invalid_request"),
    ({"code_challenge_method": "plain"}, "invalid_request"), ({"resource": "https://other.example"}, "invalid_target")])
def test_bad_request_returns_to_chatgpt(c, change, error):
    r = c.get("/oauth/authorize", params={**AUTHORIZE, **change})
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert r.headers["location"].startswith(CALLBACK + "?")
    assert (q["error"], q["iss"], q["state"]) == ([error], [BASE], ["s&1"])
    assert allow(c, **change).status_code == 400


def test_wrong_password_is_limited(c):
    for _ in range(auth.MAX_FAILURES):
        assert allow(c, password="wrong").status_code == 401
    assert allow(c).status_code == 429
    assert c.post("/login", json={"password": PW}).status_code == 429  # one limit for both


def test_cross_site_authorize_refused(c):
    r = c.post("/oauth/authorize", params=AUTHORIZE, json={"password": PW}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_no_oauth_without_mcp(settings):
    c = TestClient(create_app(settings), follow_redirects=False)
    assert c.get("/oauth/authorize", params=AUTHORIZE).status_code == 303
    assert c.post("/mcp", json={}).status_code == 401


def test_tools_with_a_token_over_http(settings):
    with serving(lambda url: create_app(settings, mcp_url=url)) as url:
        with httpx2.Client(base_url=url) as web:
            target = {**AUTHORIZE, "resource": url + "/mcp"}
            r = web.post("/oauth/authorize", params=target, json={"password": PW}).json()["redirect"]
            code = parse_qs(urlsplit(r).query)["code"][0]
            token = exchange(web, code, resource=url + "/mcp").json()["access_token"]

        class Bearer(httpx2.Auth):
            def auth_flow(self, request):
                request.headers["Authorization"] = f"Bearer {token}"
                yield request

        async def go():
            async with Client(url + "/mcp", auth=Bearer()) as m:
                added = await m.call_tool("add_word", {"text": "serendipity", "meaning": "意外发现"})
                due = await m.call_tool("get_due_words", {})
                return added.structured_content["added"], due.structured_content["due_count"]
        assert asyncio.run(go()) == (True, 1)


def test_serve(tmp_path, monkeypatch, capsys):
    started = []
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: started.append(k["port"]))
    assert cli.main(["serve", "--mcp", "words.example"]) == 1  # public, but no password
    assert cli.main(["serve", "--mcp", "https://words.example"]) == 1  # a host name, not an address
    assert not started
    assert cli.main(["serve", "--mcp"]) == 0  # this computer only
    auth.set_password(Settings().auth_path, PW)
    assert cli.main(["serve", "--require-login", "--mcp", "words.example"]) == 0
    assert "https://words.example/mcp" in capsys.readouterr().out
