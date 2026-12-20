"""OAuth 2.1 for /mcp: ChatGPT is the only client, and a user's web password is the consent.

ChatGPT's client IDs and callbacks are fixed and public (developers.openai.com/apps-sdk/build/auth), so nothing is
registered or fetched: a public client with PKCE. Tokens name their user, are signed with the secret in
that user's auth.json and are not stored; a new password plus a restart cancels them.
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

from .auth import Accounts, LoginIn

CODE_SECONDS, ACCESS_SECONDS, REFRESH_SECONDS = 300, 3600, 90 * 86400
SCOPE = "vocab"
PUBLIC = ("/oauth/authorize", "/oauth/token")


def known_client(client_id: str, redirect_uri: str) -> bool:
    if client_id == "https://chatgpt.com/oauth/client.json":
        return redirect_uri == "https://chatgpt.com/connector_platform_oauth_redirect"
    m = re.fullmatch(r"https://chatgpt\.com/oauth/([\w-]+)/client\.json", client_id, re.ASCII)
    return bool(m) and redirect_uri == f"https://chatgpt.com/connector/oauth/{m[1]}"


class OAuth:
    def __init__(self, accounts: Accounts, base: str):
        """base: the public address of the app, without a trailing slash; also the issuer."""
        self.accounts, self.base, self.resource = accounts, base, base + "/mcp"
        self._codes: dict[str, tuple] = {}
        self._lock = threading.Lock()

    # ----- tokens: <kind>.<user>.<expires>.<signature> -----
    def _token(self, kind: str, user: str, seconds: int) -> str:
        body = f"{kind}.{user}.{int(time.time()) + seconds}"
        return f"{body}.{self.accounts.sign(user, f'mcp|{self.resource}|{body}')}"

    def user(self, kind: str, token: str) -> str | None:
        """Whose valid token this is."""
        body, _, sig = token.rpartition(".")
        parts = body.split(".")
        if len(parts) != 3 or parts[0] != kind or parts[1] not in self.accounts:
            return None
        good = self.accounts.sign(parts[1], f"mcp|{self.resource}|{body}")
        return parts[1] if hmac.compare_digest(sig.encode(), good.encode()) and int(parts[2]) > time.time() else None

    def tokens(self, user: str) -> dict:
        return {"access_token": self._token("access", user, ACCESS_SECONDS), "token_type": "Bearer",
                "expires_in": ACCESS_SECONDS, "refresh_token": self._token("refresh", user, REFRESH_SECONDS),
                "scope": SCOPE}

    def bearer(self, request: Request) -> str | None:
        """The user of an /mcp request, from its access token."""
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        return self.user("access", token.strip()) if scheme.lower() == "bearer" else None

    def refusal(self, request: Request) -> JSONResponse:
        """The 401 for an /mcp request without a valid access token; it tells ChatGPT where to sign in."""
        token = request.headers.get("authorization", "").partition(" ")[2]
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

    def new_code(self, user: str, q) -> str:
        code, now = secrets.token_urlsafe(32), time.time()
        with self._lock:
            self._codes = {c: v for c, v in self._codes.items() if v[0] > now}
            self._codes[code] = (now + CODE_SECONDS, user, q["client_id"], q["redirect_uri"], q["code_challenge"])
        return code

    def redeem(self, f) -> str | None:
        """The user who allowed this code. It works once, even when the rest of the request is wrong."""
        with self._lock:
            found = self._codes.pop(f.get("code", ""), None)
        if not found:
            return None
        expires, user, client_id, redirect_uri, challenge = found
        digest = hashlib.sha256(f.get("code_verifier", "").encode()).digest()
        good = (expires > time.time() and f.get("client_id") == client_id and f.get("redirect_uri") == redirect_uri
                and self._ours(f)
                and hmac.compare_digest(base64.urlsafe_b64encode(digest).decode().rstrip("="), challenge))
        return user if good else None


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
        user = oauth.accounts.login(body, request)
        return {"redirect": oauth.callback(q, code=oauth.new_code(user, q))}

    @app.post("/oauth/token", include_in_schema=False)
    async def token(request: Request):
        f = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        kind, user, error = f.get("grant_type"), None, "invalid_grant"
        if kind == "authorization_code":
            user = oauth.redeem(f)
        elif kind == "refresh_token":
            user = oauth.user("refresh", f.get("refresh_token", ""))
        else:
            error = "unsupported_grant_type"
        return JSONResponse(oauth.tokens(user) if user else {"error": error}, 200 if user else 400,
                            headers={"Cache-Control": "no-store"})
