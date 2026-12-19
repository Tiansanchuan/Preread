"""The AI step on the owner's ChatGPT plan ("Sign in with ChatGPT"): no API key, no Codex.

The user signs in on the settings page; the tokens are refreshed here. The refresh token changes with every refresh,
so a credential file must have only one user: sign in on each machine, never copy it.
Docs: https://developers.openai.com/siwc/token-sharing-open-source
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

import httpx
import jwt

from .ai import SCHEMAS, AIError, UsageLimit, image_png, instructions

ISSUER = "https://auth.openai.com"
AUTHORIZE, TOKEN = ISSUER + "/api/accounts/authorize", ISSUER + "/api/accounts/oauth/token"
REVOKE = ISSUER + "/api/accounts/oauth/revoke"
JWKS = ISSUER + "/.well-known/jwks.json"
API = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
USAGE_URL = "https://chatgpt.com/settings/usage"
LOGIN_SECONDS = 600
MODELS_SECONDS = 3600
SIGN_IN = "请到「设置」里登录"


def _error(body: str) -> tuple[str, str]:
    """(code, message) of an error answer; OpenAI uses several shapes."""
    try:
        d = json.loads(body)
    except ValueError:
        return "", body.strip()[:300]
    e = d.get("error") if isinstance(d, dict) else None
    if isinstance(e, dict):
        return str(e.get("code") or ""), str(e.get("message") or e)[:300]
    if e:
        return str(e), str(d.get("error_description") or e)[:300]
    return "", str(d.get("detail") if isinstance(d, dict) and d.get("detail") else d)[:300]


def _failure(code: str, message: str, status: int = 0) -> AIError:
    if code == "subscription_sharing_usage_limit_exceeded" or status == 429:
        return UsageLimit(f"ChatGPT 额度用完了，用量见 {USAGE_URL}：{message}")
    if code == "subscription_sharing_user_not_eligible":
        return AIError(f"这个 ChatGPT 账号的套餐不支持：{message}")
    if status == 401:
        return AIError(f"ChatGPT 登录失效了，{SIGN_IN}：{message}")
    return AIError(f"ChatGPT 调用失败：{message or code or status}")


class ChatGPT:
    def __init__(self, path: Path, transport=None):
        self.path = Path(path)
        self.http = httpx.Client(timeout=httpx.Timeout(30, read=300), transport=transport)
        self._lock = threading.RLock()  # also serializes refreshes: the refresh token works once
        self._models = (0.0, [])
        self._pending = None  # the sign-in the user has started

    # ----- credentials -----
    def _load(self) -> dict:
        with self._lock:
            return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _save(self, creds: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump(creds, f, indent=1)
            os.replace(tmp, self.path)

    def account(self) -> str:
        return self._load().get("email") or ""

    def ready(self) -> bool:
        creds = self._load()
        return bool(creds.get("refresh_token")) and PLAN_SCOPE in creds.get("scopes", [])

    @staticmethod
    def _merge(creds: dict, tok: dict) -> dict:
        creds = {**creds, **{k: tok[k] for k in ("access_token", "refresh_token", "id_token") if tok.get(k)},
                 "expires_at": time.time() + tok.get("expires_in", 3600)}
        if tok.get("scope"):
            creds["scopes"] = tok["scope"].split()
        return creds

    def _token_request(self, data: dict) -> dict:
        try:
            r = self.http.post(TOKEN, data=data)
        except httpx.HTTPError as e:
            raise AIError(f"连不上 OpenAI：{e!r}")
        if r.status_code != 200:
            message = _error(r.text)[1]
            if r.status_code < 500 and r.status_code != 429:
                raise AIError(f"ChatGPT 登录失效了，{SIGN_IN}：{message}")
            raise AIError(f"OpenAI 暂时不可用（{r.status_code}）：{message}")
        return r.json()

    def _access(self) -> str:
        with self._lock:
            if not self.ready():
                raise AIError(f"还没有登录 ChatGPT，{SIGN_IN}")
            creds = self._load()
            if creds["expires_at"] < time.time() + 120:
                creds = self._merge(creds, self._token_request({
                    "grant_type": "refresh_token", "client_id": creds["client_id"],
                    "refresh_token": creds["refresh_token"], "resource": API}))
                self._save(creds)
            return creds["access_token"]

    # ----- calls -----
    def models(self) -> list[str]:
        """Models this account can use, best first; kept for an hour."""
        if self._models[0] < time.time():
            try:
                r = self.http.get(f"{API}/models", headers={"Authorization": f"Bearer {self._access()}"})
            except httpx.HTTPError as e:
                raise AIError(f"连不上 OpenAI：{e!r}")
            if r.status_code != 200:
                raise _failure(*_error(r.text), r.status_code)
            names = [m["slug"] for m in r.json().get("models", []) if m.get("visibility") == "list"]
            self._models = (time.time() + MODELS_SECONDS, names)
        return self._models[1]

    def ask(self, model: str, task: str, text: str, images=()) -> dict:
        content = [{"type": "input_image", "image_url": "data:image/png;base64," + image_png(p)} for p in images]
        body = {"model": model, "instructions": instructions(task), "store": False, "stream": True,
                "input": [{"role": "user", "content": content + [{"type": "input_text", "text": text}]}],
                "text": {"format": {"type": "json_schema", "name": task, "strict": True, "schema": SCHEMAS[task]}}}
        out, done = [], False
        try:
            with self.http.stream("POST", f"{API}/responses", json=body,
                                  headers={"Authorization": f"Bearer {self._access()}"}) as r:
                if r.status_code != 200:
                    raise _failure(*_error(r.read().decode(errors="replace")), r.status_code)
                for line in r.iter_lines():
                    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                        continue
                    e = json.loads(line[5:])
                    kind = e.get("type")
                    if kind == "response.output_text.delta":
                        out.append(e["delta"])
                    elif kind == "response.completed":
                        done = True
                    elif kind in ("response.failed", "response.incomplete", "error"):
                        d = e.get("response") or e
                        raise _failure(*_error(json.dumps({"error": d.get("error") or d.get("incomplete_details") or d})))
            if not done:
                raise AIError("ChatGPT 的回答中断了")
            return json.loads("".join(out))
        except httpx.TimeoutException:
            raise AIError("ChatGPT 超时没有返回")
        except httpx.HTTPError as e:
            raise AIError(f"连不上 OpenAI：{e!r}")
        except ValueError:
            raise AIError("ChatGPT 返回的内容不是有效的 JSON")

    # ----- sign in, from the settings page -----
    def start_login(self, port: int) -> str:
        """The address to open. OpenAI then sends the browser to 127.0.0.1:<port>/auth/callback: this app, or, when
        the app runs on a server, a page that fails to load and whose address the user pastes into the settings."""
        old = self._load()
        state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
        p = {"client_id": old.get("client_id"), "host": old.get("ext_agent_host_id") or f"urn:uuid:{uuid.uuid4()}",
             "state": state, "nonce": nonce, "verifier": verifier, "expires": time.time() + LOGIN_SECONDS,
             "redirect": f"http://127.0.0.1:{port}/auth/callback"}
        with self._lock:
            self._pending = p
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"client_id": p["client_id"] or "dynamic_agent_client", "ext_agent_host_id": p["host"],
                  "response_type": "code", "redirect_uri": p["redirect"], "scope": SCOPES, "resource": API,
                  "state": state, "nonce": nonce, "code_challenge_method": "S256", "code_challenge": challenge}
        if not p["client_id"]:
            params["agent_name_hint"] = "Preread"
        return f"{AUTHORIZE}?{urlencode(params)}"

    def finish_login(self, q: dict) -> None:
        """q: the query of the callback address."""
        with self._lock:
            p = self._pending
            if not p or p["expires"] < time.time() or not secrets.compare_digest(
                    q.get("state", "").encode(), p["state"].encode()):
                raise AIError("这次授权已经过期，请重新点登录")
            self._pending = None
        if "error" in q:
            raise AIError(f"授权没有完成：{q['error']} {q.get('error_description', '')}")
        client_id = q.get("client_id") or p["client_id"]
        if not client_id or not q.get("code") or (p["client_id"] and client_id != p["client_id"]):
            raise AIError("授权返回的内容不对，请重新登录")
        tok = self._token_request({"grant_type": "authorization_code", "client_id": client_id, "code": q["code"],
                                   "code_verifier": p["verifier"], "redirect_uri": p["redirect"], "resource": API})
        claims = check_id_token(tok.get("id_token", ""), client_id, p["nonce"])
        with self._lock:
            if self._load().get("subject", claims["sub"]) != claims["sub"]:
                raise AIError("这是另一个 ChatGPT 账号；要换账号，请先退出登录")
            self._save(self._merge({"client_id": client_id, "subject": claims["sub"], "email": claims.get("email"),
                                    "ext_agent_host_id": p["host"]}, tok))
            self._models = (0.0, [])
        if not self.ready():
            raise AIError("登录了，但没有允许使用 ChatGPT 套餐额度；请重新登录并允许")

    def logout(self) -> None:
        with self._lock:
            creds = self._load()
            self.path.unlink(missing_ok=True)
            self._models = (0.0, [])
        if creds.get("refresh_token"):
            try:
                self.http.post(REVOKE, data={"token": creds["refresh_token"], "token_type_hint": "refresh_token",
                                             "client_id": creds["client_id"]})
            except httpx.HTTPError:
                pass  # signed out here anyway; the token expires after 30 days


def check_id_token(token: str, client_id: str, nonce: str) -> dict:
    try:
        key = jwt.PyJWKClient(JWKS, timeout=30).get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=client_id, issuer=ISSUER, leeway=60,
                            options={"require": ["exp", "iss", "aud", "sub"]})
    except jwt.PyJWTError as e:
        raise AIError(f"OpenAI 的身份令牌没有通过验证：{e}")
    if claims.get("nonce") != nonce:
        raise AIError("OpenAI 的身份令牌没有通过验证：nonce")
    return claims
