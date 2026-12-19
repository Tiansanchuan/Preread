"""Single-user password login. Off until `python -m app.cli set-password` writes data/auth.json."""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

COOKIE = "preread_session"
SESSION_SECONDS = 365 * 86400
MIN_LENGTH = 10
MAX_FAILURES, LOCK_SECONDS = 5, 15 * 60


def _hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def set_password(path: Path, password: str) -> None:
    """Also replaces the signing secret, so every signed-in device is signed out."""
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
    password: str = Field(max_length=200)


class Auth:
    def __init__(self, path: Path):
        cfg = json.loads(path.read_text(encoding="utf-8"))
        self._salt, self._hash, self._secret = cfg["salt"], cfg["hash"], bytes.fromhex(cfg["secret"])
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def sign(self, expires: str) -> str:
        return hmac.new(self._secret, expires.encode(), "sha256").hexdigest()

    def new_session(self) -> str:
        expires = str(int(time.time()) + SESSION_SECONDS)
        return f"{expires}.{self.sign(expires)}"

    def valid_session(self, token: str) -> bool:
        expires, _, sig = token.partition(".")
        return (hmac.compare_digest(sig.encode(), self.sign(expires).encode())
                and int(expires) > time.time())

    def check(self, password: str, client: str) -> bool:
        """Raises 429 after MAX_FAILURES wrong passwords from one address within LOCK_SECONDS."""
        with self._lock:  # one at a time: parallel guesses can't pass the limit, and hashing stays cheap
            now = time.time()
            self._failures = {c: recent for c, times in self._failures.items()
                              if (recent := [t for t in times if t > now - LOCK_SECONDS])}
            if len(self._failures.get(client, [])) >= MAX_FAILURES:
                raise HTTPException(429, "密码错误次数太多，请 15 分钟后再试")
            if hmac.compare_digest(_hash(password, self._salt), self._hash):
                self._failures.pop(client, None)
                return True
            self._failures.setdefault(client, []).append(now)
            return False


def install(app: FastAPI, auth: Auth, login_page: Path, oauth=None) -> None:
    """oauth: guards /mcp with its own tokens (oauth.OAuth); without it /mcp is like any other path."""
    from .oauth import PUBLIC

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if oauth and path == "/mcp":
            return oauth.refuse(request) or await call_next(request)
        origin = request.headers.get("origin")
        if (request.method not in ("GET", "HEAD") and origin
                and urlsplit(origin).netloc != request.headers.get("host")):
            return JSONResponse({"detail": "cross-site request refused"}, 403)
        if (path == "/login" or path.startswith("/static/")
                or (oauth and (path in PUBLIC or path.startswith("/.well-known/")))
                or auth.valid_session(request.cookies.get(COOKIE, ""))):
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
        if not auth.check(body.password, request.client.host if request.client else ""):
            raise HTTPException(401, "密码不对")
        response.set_cookie(COOKIE, auth.new_session(), max_age=SESSION_SECONDS, httponly=True,
                            samesite="lax", secure=request.url.scheme == "https")
        return {"ok": True}
