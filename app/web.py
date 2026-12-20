"""Fetch a web page and turn its main text into Markdown. Local computation: no AI."""
import ipaddress
import re
import socket
import time

import httpx

from . import textproc

MAX_BYTES = 5_000_000
MAX_SECONDS = 30
MAX_REDIRECTS = 5
MIN_WORDS = 30  # less than this is a menu, a login page or a page built by JavaScript
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible)", "Accept": "text/html,application/xhtml+xml",
           "Accept-Language": "en"}
AZURE_HOST = ipaddress.ip_address("168.63.129.16")  # a public address, but it serves the VM's own platform


class WebError(Exception):
    """Told to the user as it is."""


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast and ip != AZURE_HOST


def _address(host: str, port: int) -> str:
    """The checked IP to connect to. Connecting to it, not to the name, leaves no second DNS answer to trust."""
    try:
        found = [a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        raise WebError("找不到这个网站，请检查网址")
    if not found or not all(map(_public, found)):
        raise WebError("不能访问内网地址")
    return next((a for a in found if ":" not in a), found[0])  # IPv4 first: a server may have no IPv6


def _get(client, url: httpx.URL, deadline: float):
    """One request. Returns (redirect target, None) or (None, page)."""
    if url.scheme not in ("http", "https") or not url.host:
        raise WebError("请输入 http:// 或 https:// 开头的网址")
    if url.port not in (None, 80, 443):
        raise WebError("不支持带端口的网址")
    ip = _address(url.host, url.port or (443 if url.scheme == "https" else 80))
    with client.stream("GET", url.copy_with(host=ip, userinfo=b""),
                       headers={**HEADERS, "Host": url.netloc.decode("ascii")},
                       extensions={"sni_hostname": url.raw_host.decode("ascii")}) as r:
        if r.has_redirect_location:
            return url.join(r.headers["location"]), None
        if r.status_code != 200:
            raise WebError(f"网站拒绝了访问或页面不存在（HTTP {r.status_code}）")
        kind = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind not in ("text/html", "application/xhtml+xml"):
            raise WebError("这个网址不是网页；如果是文件，请下载后上传")
        page = bytearray()
        for chunk in r.iter_bytes():
            page += chunk
            if len(page) > MAX_BYTES:
                raise WebError("网页太大")
            if time.monotonic() > deadline:
                raise WebError("网站响应太慢")
        return None, bytes(page)


def fetch(url: str, transport=None) -> tuple[str, bytes]:
    """Returns (final address, HTML)."""
    url = url.strip()
    deadline = time.monotonic() + MAX_SECONDS
    try:
        at = httpx.URL(url if "://" in url else "https://" + url)
        with httpx.Client(timeout=10, transport=transport, trust_env=False) as client:
            for _ in range(MAX_REDIRECTS + 1):
                to, page = _get(client, at, deadline)
                if to is None:
                    return str(at), page
                client.cookies.clear()  # all requests go to bare IPs, so cookies could reach another site
                at = to
    except httpx.InvalidURL:
        raise WebError("网址格式不对")
    except httpx.TimeoutException:
        raise WebError("网站响应太慢")
    except httpx.HTTPError as e:
        raise WebError(f"打不开这个网址：{e}")
    raise WebError("网址跳转次数太多")


def _plain_code(tree) -> None:
    """Make every code block a bare <pre><code>: trafilatura drops one inside a scrolling widget and
    takes a highlighted one for prose, whose words would then be offered for study."""
    from lxml import etree

    for pre in list(tree.iter("pre")):
        for br in pre.iter("br"):
            br.tail = "\n" + (br.tail or "")
        text = "".join(pre.itertext())
        if not text.strip():
            continue
        box = pre
        while (up := box.getparent()) is not None and up.tag in ("div", "figure", "span") \
                and "".join(up.itertext()).strip() == text.strip():
            box = up
        if box.getparent() is None:
            continue
        new = etree.Element("pre")
        etree.SubElement(new, "code").text = text
        new.tail = box.tail
        box.getparent().replace(box, new)


def to_markdown(page: bytes) -> tuple[str, str]:
    """Returns (title, Markdown); the title is empty when the page has none."""
    import trafilatura  # slow to load

    with textproc.PARSING:
        tree = trafilatura.load_html(page)
        if tree is None:
            raise WebError("网页内容无法解析")
        meta = trafilatura.extract_metadata(tree)
        _plain_code(tree)
        md = trafilatura.extract(tree, output_format="markdown", include_formatting=True,
                                 include_comments=False, include_tables=True) or ""
    if len(re.findall(r"[A-Za-z]+", md)) < MIN_WORDS:
        raise WebError("没有找到正文：网页可能要登录，或靠脚本显示内容。可以在浏览器里存成 PDF 再上传")
    return " ".join((meta and meta.title or "").split()), md
