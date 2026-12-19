"""OAuth 2.1 for /mcp: ChatGPT is the only client, and the web password is the consent.

ChatGPT's client IDs and callbacks are fixed and public (developers.openai.com/apps-sdk/build/auth), so nothing is
registered or fetched: a public client with PKCE. Tokens are signed with the secret in data/auth.json and not stored;
a new password plus a restart cancels them all.
"""
import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse

from .auth import Auth, LoginIn

CODE_SECONDS, ACCESS_SECONDS, REFRESH_SECONDS = 300, 3600, 90 * 86400
SCOPE = "vocab"
PUBLIC = ("/oauth/authorize", "/oauth/token")


def known_client(client_id: str, redirect_uri: str) -> bool:
    if client_id == "https://chatgpt.com/oauth/client.json":
        return redirect_uri == "https://chatgpt.com/connector_platform_oauth_redirect"
    m = re.fullmatch(r"https://chatgpt\.com/oauth/([\w-]+)/client\.json", client_id, re.ASCII)
    return bool(m) and redirect_uri == f"https://chatgpt.com/connector/oauth/{m[1]}"


class OAuth:
    def __init__(self, auth: Auth, base: str):
        """base: the public address of the app, without a trailing slash; also the issuer."""
        self.auth, self.base, self.resource = auth, base, base + "/mcp"
        self._codes: dict[str, tuple] = {}
        self._lock = threading.Lock()

    # ----- tokens: <kind>.<expires>.<signature> -----
    def _token(self, kind: str, seconds: int) -> str:
        body = f"{kind}.{int(time.time()) + seconds}"
        return f"{body}.{self.auth.sign(f'mcp|{self.resource}|{body}')}"

    def valid(self, kind: str, token: str) -> bool:
        body, _, sig = token.rpartition(".")
        return (hmac.compare_digest(sig.encode(), self.auth.sign(f"mcp|{self.resource}|{body}").encode())
                and body.startswith(kind + ".") and int(body.partition(".")[2]) > time.time())

    def tokens(self) -> dict:
        return {"access_token": self._token("access", ACCESS_SECONDS), "token_type": "Bearer",
                "expires_in": ACCESS_SECONDS, "refresh_token": self._token("refresh", REFRESH_SECONDS), "scope": SCOPE}

    def refuse(self, request: Request) -> JSONResponse | None:
        """The 401 for an /mcp request without a valid access token; it tells ChatGPT where to sign in."""
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and self.valid("access", token.strip()):
            return None
        error = 'error="invalid_token", ' if token else ""
        where = f"{self.base}/.well-known/oauth-protected-resource/mcp"
        return JSONResponse({"detail": "请先授权"}, 401, headers={
            "WWW-Authenticate": f'Bearer {error}resource_metadata="{where}", scope="{SCOPE}"'})

    # ----- authorization code -----
    def request_error(self, q) -> str:
        if q.get("response_type") != "code":
            return "unsupported_response_type"
        if q.get("code_challenge_method") != "S256" or not re.fullmatch(r"[\w-]{43}", q.get("code_challenge", ""), re.ASCII):
            return "invalid_request"
        return "" if self._ours(q) else "invalid_target"

    def _ours(self, q) -> bool:
        return q.get("resource", self.resource).rstrip("/") == self.resource

    def callback(self, q, **answer) -> str:
        if "state" in q:
            answer["state"] = q["state"]
        return f"{q['redirect_uri']}?{urlencode({**answer, 'iss': self.base})}"

    def new_code(self, q) -> str:
        code, now = secrets.token_urlsafe(32), time.time()
        with self._lock:
            self._codes = {c: v for c, v in self._codes.items() if v[0] > now}
            self._codes[code] = (now + CODE_SECONDS, q["client_id"], q["redirect_uri"], q["code_challenge"])
        return code

    def redeem(self, f) -> bool:
        """A code works once, even when the rest of the request is wrong."""
        with self._lock:
            found = self._codes.pop(f.get("code", ""), None)
        if not found:
            return False
        expires, client_id, redirect_uri, challenge = found
        digest = hashlib.sha256(f.get("code_verifier", "").encode()).digest()
        return (expires > time.time() and f.get("client_id") == client_id and f.get("redirect_uri") == redirect_uri
                and self._ours(f)
                and hmac.compare_digest(base64.urlsafe_b64encode(digest).decode().rstrip("="), challenge))


def install(app: FastAPI, oauth: OAuth, page: Path) -> None:
    base = oauth.base

    @app.get("/.well-known/oauth-protected-resource", include_in_schema=False)
    @app.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
    def resource_metadata():
        return {"resource": oauth.resource, "authorization_servers": [base], "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"], "resource_name": "Preread"}

    @app.get("/.well-known/oauth-authorization-server", include_in_schema=False)
    def server_metadata():
        return {"issuer": base, "authorization_endpoint": f"{base}/oauth/authorize", "token_endpoint": f"{base}/oauth/token",
                "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
                "scopes_supported": [SCOPE], "client_id_metadata_document_supported": True,
                "authorization_response_iss_parameter_supported": True}

    @app.get("/oauth/authorize", include_in_schema=False)
    def authorize_page(request: Request):
        q = dict(request.query_params)
        if not known_client(q.get("client_id", ""), q.get("redirect_uri", "")):
            return PlainTextResponse("授权请求不是来自 ChatGPT，已拒绝。", 400)
        if error := oauth.request_error(q):
            return RedirectResponse(oauth.callback(q, error=error), 303)
        return FileResponse(page, headers={"X-Frame-Options": "DENY", "Cache-Control": "no-store"})

    @app.post("/oauth/authorize", include_in_schema=False)
    def authorize(body: LoginIn, request: Request):
        q = dict(request.query_params)
        if not known_client(q.get("client_id", ""), q.get("redirect_uri", "")) or oauth.request_error(q):
            raise HTTPException(400, "授权请求无效，请回到 ChatGPT 重新连接")
        if not oauth.auth.check(body.password, request.client.host if request.client else ""):
            raise HTTPException(401, "密码不对")
        return {"redirect": oauth.callback(q, code=oauth.new_code(q))}

    @app.post("/oauth/token", include_in_schema=False)
    async def token(request: Request):
        f = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        kind = f.get("grant_type")
        if kind == "authorization_code":
            error = "" if oauth.redeem(f) else "invalid_grant"
        elif kind == "refresh_token":
            error = "" if oauth.valid("refresh", f.get("refresh_token", "")) else "invalid_grant"
        else:
            error = "unsupported_grant_type"
        return JSONResponse({"error": error} if error else oauth.tokens(), 400 if error else 200,
                            headers={"Cache-Control": "no-store"})
