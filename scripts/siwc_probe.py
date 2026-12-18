"""Probe: can the /prep step run on the owner's ChatGPT plan ("Sign in with ChatGPT")?

    python scripts/siwc_probe.py login
    python scripts/siwc_probe.py models
    python scripts/siwc_probe.py prep <slug> --out <dir> [--model <name>]

Reads reading/<slug>/prep_input.md and writes the result only to --out: the vocab DB and
the article are never touched. Credentials live outside the repository, in ~/.config/preread/.
Flow: https://developers.openai.com/siwc/token-sharing-open-source/sign-in
"""
import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import ai  # noqa: E402
from app.prep_import import validate  # noqa: E402

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
API = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
CONFIG = Path.home() / ".config" / "preread"
CREDS, HOST = CONFIG / "chatgpt.json", CONFIG / "host_id"
LOGIN_TIMEOUT = 540


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def load_creds() -> dict:
    if not CREDS.exists():
        sys.exit("ERROR: not signed in; run the login command first")
    return json.loads(CREDS.read_text(encoding="utf-8"))


def host_id() -> str:
    if not HOST.exists():
        write_private(HOST, f"urn:uuid:{uuid.uuid4()}")
    return HOST.read_text(encoding="utf-8").strip()


def token_request(data: dict) -> dict:
    r = httpx.post(TOKEN, data=data, timeout=30)
    if r.status_code != 200:
        sys.exit(f"ERROR: token endpoint returned {r.status_code}: {r.text[:500]}")
    return r.json()


def save_tokens(creds: dict, tok: dict) -> dict:
    creds = {**creds, **{k: tok[k] for k in ("access_token", "refresh_token", "id_token") if tok.get(k)},
             "expires_at": time.time() + tok.get("expires_in", 3600)}
    if tok.get("scope"):
        creds["scopes"] = tok["scope"].split()
    write_private(CREDS, json.dumps(creds, indent=1))
    return creds


def check_id_token(token: str, client_id: str, nonce: str) -> dict:
    """Claims check only: the token came straight from the issuer over TLS.
    The real integration should also verify the signature against the JWKS."""
    body = token.split(".")[1]
    c = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    aud = c.get("aud")
    ok = (c.get("iss") == ISSUER and client_id in (aud if isinstance(aud, list) else [aud])
          and c.get("exp", 0) > time.time() and c.get("nonce") == nonce)
    if not ok:
        sys.exit("ERROR: the ID token failed validation")
    return c


def wait_for_callback(server: HTTPServer, state: str) -> dict:
    """Serve until a callback carrying our state arrives; anything else is ignored."""
    got = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            ok = url.path == "/auth/callback" and secrets.compare_digest(q.get("state", "").encode(), state.encode())
            if ok:
                got.update(q)
            self.send_response(200 if ok else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("已收到，可以关闭此页面并回到终端。" if ok else "not found").encode())

        def log_message(self, *a):  # the URL holds the authorization code
            pass

    server.RequestHandlerClass = Handler
    server.timeout = 5
    end = time.time() + LOGIN_TIMEOUT
    while not got and time.time() < end:
        server.handle_request()
    if not got:
        sys.exit("ERROR: timed out waiting for the browser sign-in")
    return got


def login() -> None:
    old = json.loads(CREDS.read_text(encoding="utf-8")) if CREDS.exists() else {}
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    try:
        server = HTTPServer(("127.0.0.1", 1455), BaseHTTPRequestHandler)
    except OSError:
        server = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    redirect = f"http://127.0.0.1:{server.server_port}/auth/callback"
    params = {
        "client_id": old.get("client_id", "dynamic_agent_client"), "ext_agent_host_id": host_id(),
        "response_type": "code", "redirect_uri": redirect, "scope": SCOPES, "resource": API,
        "state": state, "nonce": nonce, "code_challenge_method": "S256",
        "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
    }
    if not old:
        params["agent_name_hint"] = "Preread"
    url = f"{AUTHORIZE}?{urlencode(params)}"
    print(f"Opening the browser. If nothing opens, visit:\n{url}\n", flush=True)
    webbrowser.open(url)
    with server:
        q = wait_for_callback(server, state)
    if "error" in q:
        sys.exit(f"ERROR: authorization failed: {q['error']} {q.get('error_description', '')}")
    client_id = q.get("client_id") or old.get("client_id")
    if not client_id or not q.get("code"):
        sys.exit("ERROR: the callback has no client ID or code; registration is incomplete")
    if old and client_id != old["client_id"]:
        sys.exit("ERROR: the callback returned a different client ID")
    # Keep the issued ID first: after invalid_grant the next attempt must reuse it.
    if not old:
        write_private(CREDS, json.dumps({"issuer": ISSUER, "client_id": client_id,
                                         "ext_agent_host_id": host_id()}, indent=1))
    print(f"callback received: fields {sorted(q)}, code length {len(q['code'])}", flush=True)
    tok = token_request({"grant_type": "authorization_code", "client_id": client_id, "code": q["code"],
                         "code_verifier": verifier, "redirect_uri": redirect, "resource": API})
    claims = check_id_token(tok["id_token"], client_id, nonce)
    if old.get("subject") and claims["sub"] != old["subject"]:
        sys.exit("ERROR: signed in to a different account")
    creds = save_tokens({"issuer": ISSUER, "client_id": client_id, "subject": claims["sub"],
                         "email": claims.get("email"), "ext_agent_host_id": host_id()}, tok)
    print("signed in; ChatGPT plan use:", "granted" if PLAN_SCOPE in creds.get("scopes", []) else "NOT granted")


def access_token() -> str:
    creds = load_creds()
    if PLAN_SCOPE not in creds.get("scopes", []):
        sys.exit("ERROR: ChatGPT plan use was not granted; sign in again and allow it")
    if creds["expires_at"] < time.time() + 120:
        creds = save_tokens(creds, token_request({
            "grant_type": "refresh_token", "client_id": creds["client_id"],
            "refresh_token": creds["refresh_token"], "resource": API}))
    return creds["access_token"]


def models(token: str) -> list[dict]:
    r = httpx.get(f"{API}/models", headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if r.status_code != 200:
        sys.exit(f"ERROR: model list returned {r.status_code}: {r.text[:500]}")
    return [m for m in r.json().get("models", []) if m.get("visibility") == "list"]


def respond(token: str, body: dict) -> tuple[str, dict]:
    text, usage, done = [], {}, False
    with httpx.stream("POST", f"{API}/responses", json=body, headers={"Authorization": f"Bearer {token}"},
                      timeout=httpx.Timeout(30, read=300)) as r:
        if r.status_code != 200:
            sys.exit(f"ERROR: the API returned {r.status_code} (request {r.headers.get('x-request-id')}): "
                     f"{r.read().decode(errors='replace')[:800]}")
        for line in r.iter_lines():
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            e = json.loads(line[5:])
            kind = e.get("type")
            if kind == "response.output_text.delta":
                text.append(e["delta"])
            elif kind == "response.completed":
                usage, done = e["response"].get("usage") or {}, True
            elif kind in ("response.failed", "response.incomplete", "error"):
                detail = e.get("response", e)
                sys.exit(f"ERROR: {kind}: {detail.get('error') or detail.get('incomplete_details') or detail}")
    if not done:
        sys.exit("ERROR: the stream ended before response.completed")
    return "".join(text), usage


def prep(slug: str, out: Path, model: str | None) -> None:
    source = (ROOT / "reading" / slug / "prep_input.md").read_text(encoding="utf-8")
    head, _, sentences = source.partition("\n## Sentences\n")
    selected = set(re.findall(r"^- (\S+):", head, re.M))
    n = len(re.findall(r"^\[\d+\] ", sentences, re.M))
    token = access_token()
    if not model:
        listed = models(token)
        if not listed:
            sys.exit("ERROR: no model is available to this account")
        model = listed[0]["slug"]
    print(f"model {model}; {len(selected)} words, {n} sentences", flush=True)
    usage = {}

    def ask(task, text, images=()):
        answer, usage[task] = respond(token, {
            "model": model, "instructions": ai.instructions(task), "input": [{"role": "user", "content": text}],
            "text": {"format": {"type": "json_schema", "name": task, "strict": True, "schema": ai.SCHEMAS[task]}},
            "store": False, "stream": True})
        return json.loads(answer)

    start = time.time()
    result = ai.prep(ask, source)
    out.mkdir(parents=True, exist_ok=True)
    (out / "prep.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    renamed = {result["lemma_fix"].get(w, w) for w in selected}
    clean, warnings = validate(result, renamed, n)
    print(f"done in {time.time() - start:.0f}s; usage {json.dumps(usage)}")
    print({k: len(v) for k, v in clean.items()}, "lemma_fix:", result["lemma_fix"])
    print("\n".join(warnings) if warnings else "no warnings")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    sub.add_parser("models")
    pr = sub.add_parser("prep")
    pr.add_argument("slug")
    pr.add_argument("--out", type=Path, required=True)
    pr.add_argument("--model")
    a = p.parse_args()
    if a.cmd == "login":
        login()
    elif a.cmd == "models":
        for m in models(access_token()):
            print(m["slug"], "|", m.get("display_name"))
    else:
        prep(a.slug, a.out, a.model)


if __name__ == "__main__":
    main()
