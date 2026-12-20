import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from app import extract, web
from app.config import Settings
from app.server import create_app

PROSE = "".join(f"<p>We mitigate the novel risk number {w} before the team reads the whole report.</p>"
                for w in ("one", "two", "three", "four", "five"))


def page(body=PROSE, title="A/B tests: what we learned"):
    return (f"<html><head><title>{title}</title></head><body><nav><a href='/'>Menu</a></nav>"
            f"<article><h1>{title}</h1>{body}</article></body></html>").encode()


@pytest.fixture
def dns(monkeypatch):
    """Host name -> addresses; every other name is a public site."""
    names = {}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **_: [
        (0, 0, 0, "", (a, port)) for a in names.get(host, ["93.184.216.34"])])
    return names


def site(handler):
    return httpx.MockTransport(handler)


def html(data=None, **headers):
    return httpx.Response(200, content=page() if data is None else data,
                          headers={"content-type": "text/html; charset=utf-8", **headers})


def never(_):
    raise AssertionError("must not be requested")


def test_connects_to_the_checked_address(dns):
    seen = []
    web.fetch("blog.example/post?a=1", site(lambda r: seen.append(r) or html()))
    r = seen[0]
    assert str(r.url) == "https://93.184.216.34/post?a=1"
    assert r.headers["host"] == "blog.example" and r.extensions["sni_hostname"] == "blog.example"


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.4", "169.254.169.254", "168.63.129.16", "100.64.0.1",
                                     "0.0.0.0", "224.0.0.1", "::1", "fd00::1", "::ffff:127.0.0.1"])
def test_private_addresses_are_refused(dns, address):
    dns["evil.example"] = ["93.184.216.34", address]
    with pytest.raises(web.WebError, match="内网"):
        web.fetch("https://evil.example/", site(never))


def test_redirects_are_checked_too(dns):
    dns["inside.example"] = ["10.0.0.4"]
    to = {"/ok": "/post", "/in": "https://inside.example/", "/file": "file:///etc/passwd", "/loop": "/loop"}

    def handler(r):
        where = to.get(r.url.path)
        return httpx.Response(302, headers={"location": where}) if where else html()

    assert web.fetch("https://blog.example/ok", site(handler))[0] == "https://blog.example/post"
    for path in ("in", "file", "loop"):
        with pytest.raises(web.WebError):
            web.fetch(f"https://blog.example/{path}", site(handler))


@pytest.mark.parametrize("url", ["", "file:///etc/passwd", "ftp://a.example/", "http://a.example:8765/", "https://", "http://a.example:port/"])
def test_bad_urls(dns, url):
    with pytest.raises(web.WebError):
        web.fetch(url, site(never))


def test_bad_answers(dns, monkeypatch):
    monkeypatch.setattr(web, "MAX_BYTES", 100)
    for answer in (html(b"x" * 101), httpx.Response(403), html(b"%PDF", **{"content-type": "application/pdf"})):
        with pytest.raises(web.WebError):
            web.fetch("https://blog.example/", site(lambda _: answer))


@pytest.mark.parametrize("block", [
    "<pre>x = frobnicate(1)\n\ny = 2</pre>",
    "<pre><code><span>x = <b>frobnicate</b>(1)</span>\n\n<span>y = 2</span></code></pre>",
    "<div class='ScrollArea'><div role='presentation' style='overflow:scroll'><div><pre><code>"
    "x = frobnicate(1)\n\ny = 2</code></pre></div></div></div>"])
def test_code_stays_code(block):
    title, md = web.to_markdown(page(PROSE + "<h2>Part two</h2>" + block + PROSE))
    paras = extract.paragraphs_from_markdown(md)
    assert title == "A/B tests: what we learned"
    assert "Part two" in [p["text"] for p in paras if p["kind"] == "heading"]
    assert [p["kind"] for p in paras if "frobnicate" in p["text"]] == ["code"]
    assert "Menu" not in md


def test_page_without_text():
    for data in (b"", b"<html><body><div id='root'></div></body></html>"):
        with pytest.raises(web.WebError):
            web.to_markdown(data)


def test_article_from_url(tmp_path, monkeypatch):
    c = TestClient(create_app(Settings(root=tmp_path)))
    monkeypatch.setattr(web, "fetch", lambda url: (url, page()))
    r = c.post("/api/articles/url", json={"url": "https://blog.example/post"})
    assert r.status_code == 200, r.text
    m = r.json()
    assert (m["title"], m["stage"], m["url"]) == ("A/B tests: what we learned", "select", "https://blog.example/post")
    assert (tmp_path / "reading" / m["slug"] / "original.md").exists()
    assert "mitigate" in {w["lemma"] for w in c.get(f"/api/articles/{m['slug']}/candidates").json()["words"]}

    monkeypatch.setattr(web, "fetch", lambda url: (url, b"<html></html>"))
    assert c.post("/api/articles/url", json={"url": "https://blog.example/empty"}).status_code == 400
    assert len(c.get("/api/articles").json()) == 1
