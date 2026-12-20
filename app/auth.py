"""Password login, one account per user. Off until `python -m app.cli set-password` writes data/auth.json.

The owner's data is at the root; every other user has a folder users/<name>/ with the same layout, made by
`python -m app.cli add-user`. Each has their own auth.json, read when the server starts.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .config import Settings

OWNER = "preread"  # the owner's user name
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")  # a folder name, and no dot: tokens are split at dots
USER = "preread_user"  # where the guard leaves the signed-in user in the ASGI scope
COOKIE = "preread_session"
SESSION_SECONDS = 365 * 86400
MIN_LENGTH = 10
MAX_FAILURES, LOCK_SECONDS = 5, 15 * 60


def _hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def set_password(path: Path, password: str) -> None:
    """Also replaces the signing secret, so every device of this user is signed out."""
    if len(password) < MIN_LENGTH:
        raise ValueError(f"password needs at least {MIN_LENGTH} characters")
    salt = secrets.token_hex(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump({"salt": salt, "hash": _hash(password, salt), "secret": secrets.token_hex(32)}, f)
    os.replace(tmp, path)


class LoginIn(BaseModel):
    username: str = Field(OWNER, max_length=100)
    password: str = Field(max_length=200)


class Accounts:
    """The users who can sign in: the owner, and everyone in users/ with an auth.json."""

    def __init__(self, settings: Settings):
        paths = {d.name: settings.user(d.name).auth_path for d in settings.users_dir.glob("*")
                 if NAME.fullmatch(d.name) and d.name != OWNER}
        self._users = {name: json.loads(path.read_text(encoding="utf-8"))
                       for name, path in {OWNER: settings.auth_path, **paths}.items() if path.exists()}
        self._failures: dict[str, list[tuple[float, str]]] = {}
        self._lock = threading.Lock()

    def __iter__(self):
        return iter(self._users)

    def __contains__(self, name) -> bool:
        return name in self._users

    def sign(self, name: str, text: str) -> str:
        return hmac.new(bytes.fromhex(self._users[name]["secret"]), text.encode(), "sha256").hexdigest()

    # ----- sessions: <user>.<expires>.<signature> -----
    def new_session(self, name: str) -> str:
        body = f"{name}.{int(time.time()) + SESSION_SECONDS}"
        return f"{body}.{self.sign(name, body)}"

    def session_user(self, token: str) -> str | None:
        """Whose valid session this is."""
        body, _, sig = token.rpartition(".")
        name, _, expires = body.partition(".")
        if name not in self._users or not hmac.compare_digest(sig.encode(), self.sign(name, body).encode()):
            return None
        return name if int(expires) > time.time() else None

    def login(self, body: LoginIn, request: Request) -> str:
        """The user. Raises 401, or 429 after MAX_FAILURES wrong tries from one address within LOCK_SECONDS."""
        name, client = body.username.strip().lower(), request.client.host if request.client else ""
        user = self._users.get(name) or {"salt": "00", "hash": ""}  # unknown: takes as long, and never matches
        with self._lock:  # one at a time: parallel guesses can't pass the limit, and hashing stays cheap
            now = time.time()
            self._failures = {c: recent for c, tries in self._failures.items()
                              if (recent := [t for t in tries if t[0] > now - LOCK_SECONDS])}
            tries = self._failures.get(client, [])
            if len(tries) >= MAX_FAILURES:
                raise HTTPException(429, "密码错误次数太多，请 15 分钟后再试")
            if hmac.compare_digest(_hash(body.password, user["salt"]), user["hash"]):
                # only this user's: signing in to your own account gives no new guesses at another
                self._failures[client] = [t for t in tries if t[1] != name]
                return name
            self._failures[client] = [*tries, (now, name)]
            raise HTTPException(401, "用户名或密码不对")


def install(app: FastAPI, accounts: Accounts, login_page: Path, oauth=None) -> None:
    """Lets only signed-in requests through, and leaves the user in scope[USER].
    oauth: guards /mcp with its own tokens (oauth.OAuth); without it /mcp is like any other path."""
    from .oauth import PUBLIC

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if oauth and path == "/mcp":
            user = oauth.bearer(request)
            if not user:
                return oauth.refusal(request)
            request.scope[USER] = user
            return await call_next(request)
        origin = request.headers.get("origin")
        if (request.method not in ("GET", "HEAD") and origin
                and urlsplit(origin).netloc != request.headers.get("host")):
            return JSONResponse({"detail": "cross-site request refused"}, 403)
        user = accounts.session_user(request.cookies.get(COOKIE, ""))
        if user:
            request.scope[USER] = user
        if (user or path == "/login" or path.startswith("/static/")
                or (oauth and (path in PUBLIC or path.startswith("/.well-known/")))):
            return await call_next(request)
        if path.startswith("/api/") or request.method != "GET":
            return JSONResponse({"detail": "请先登录"}, 401)
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse("/login?next=" + quote(path + query, safe=""), 303)

    @app.get("/login", include_in_schema=False)
    def login_form():
        return FileResponse(login_page)

    @app.post("/login", include_in_schema=False)
    def login(body: LoginIn, request: Request, response: Response):
        user = accounts.login(body, request)
        response.set_cookie(COOKIE, accounts.new_session(user), max_age=SESSION_SECONDS, httponly=True,
                            samesite="lax", secure=request.url.scheme == "https")
        return {"ok": True}

    @app.post("/logout", include_in_schema=False)
    def logout(response: Response):
        response.delete_cookie(COOKIE)
        return {"ok": True}
