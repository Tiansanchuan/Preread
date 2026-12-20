"""Which AI does the AI step: the user's choice of provider and model, kept in data/ai.json."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import ai
from .chatgpt import ChatGPT
from .config import Settings

NAMES = {"chatgpt": "ChatGPT", "claude": "Claude"}  # the first is the default
DEFAULT_MODEL = {"chatgpt": "gpt-6.3-astra", "claude": "auto"}
CLAUDE_MODELS = ["auto", "opus", "sonnet", "haiku"]  # auto: ai.MODELS, a model per task


def claude_status() -> dict:
    if not shutil.which("claude"):
        return {"installed": False, "ready": False, "account": ""}
    try:
        r = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           env=ai.claude_env(), timeout=20, creationflags=ai.NO_WINDOW)
        d = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        d = {}
    return {"installed": True, "ready": bool(d.get("loggedIn")), "account": d.get("email") or ""}


class Providers:
    """The `ask` of ai.py, sent to the chosen provider. It never changes provider by itself.

    claude: whether Claude may be chosen. It runs on the sign-in of this computer, so only for the owner."""

    def __init__(self, path: Path, chatgpt: ChatGPT, claude: bool = True):
        self.path, self.chatgpt, self._claude_login = Path(path), chatgpt, None
        self.names = [n for n in NAMES if claude or n != "claude"]

    @classmethod
    def of(cls, settings: Settings, owner: bool) -> "Providers":
        return cls(settings.ai_path, ChatGPT(settings.chatgpt_path), claude=owner)

    def _saved(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def chosen(self) -> tuple[str, str]:
        saved = self._saved()
        provider = saved.get("provider") if saved.get("provider") in self.names else self.names[0]
        return provider, saved.get("models", {}).get(provider) or DEFAULT_MODEL[provider]

    def choose(self, provider: str, model: str = "") -> None:
        """Without a model, the provider's last one is kept. Raises ValueError."""
        if provider not in self.names:
            raise ValueError("没有这个 AI")
        if model and (model not in CLAUDE_MODELS if provider == "claude" else not re.fullmatch(r"\w[\w.-]{0,60}", model)):
            raise ValueError("没有这个模型")
        models = self._saved().get("models", {})
        if model:
            models[provider] = model
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"provider": provider, "models": models}), encoding="utf-8")
        os.replace(tmp, self.path)

    def _chatgpt(self) -> dict:
        ready, models, error = self.chatgpt.ready(), [], ""
        if ready:
            try:
                models = self.chatgpt.models()
            except ai.AIError as e:
                error = str(e)
        return {"installed": True, "ready": ready, "account": self.chatgpt.account(), "models": models, "error": error}

    def view(self) -> dict:
        """For the settings page. Reads sign-in states and the model list; it never calls a model."""
        saved, out = self._saved().get("models", {}), []
        for k in self.names:
            d = self._chatgpt() if k == "chatgpt" else {**claude_status(), "models": CLAUDE_MODELS, "error": ""}
            model = saved.get(k) or DEFAULT_MODEL[k]
            models = d["models"] if model in d["models"] else [model, *d["models"]]
            out.append({**d, "id": k, "name": NAMES[k], "model": model, "models": models})
        return {"provider": self.chosen()[0], "providers": out}

    def login_claude(self) -> None:
        """Claude Code's own sign-in; it opens the browser of the computer the app runs on."""
        if "claude" not in self.names:
            raise ai.AIError("这个账号不能用 Claude")
        if self._claude_login and self._claude_login.poll() is None:
            self._claude_login.terminate()
        try:
            self._claude_login = subprocess.Popen(["claude", "auth", "login"], env=ai.claude_env(), stdin=subprocess.DEVNULL,
                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                  creationflags=ai.NO_WINDOW)
        except OSError as e:
            raise ai.AIError(f"无法启动 Claude Code：{e}")

    def __call__(self, task: str, text: str, images=()) -> dict:
        provider, model = self.chosen()
        if provider == "chatgpt":
            return self.chatgpt.ask(model, task, text, images)
        return ai.ask_claude(task, text, images, None if model == "auto" else model)
