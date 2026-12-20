import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DAILY_REVIEW_LIMIT = 50  # all reviews, new words included
DAILY_NEW_LIMIT = 20     # new entries that join the reviews by themselves
NEW_SHARES = {"phrase": 0.2, "sense": 0.1}  # of those, the part for each type; the rest is words
GRADUATE_DAYS = 30
SKIP_P = 0.9   # p(known) at or above this: candidate hidden, assumed known
PICK_P = 0.5   # p(known) below this: candidate pre-checked as unknown
WORDS_PER_ITEM = 200  # the AI may report one phrase or sense per this many words of the article (2 per 400)
MIN_ITEMS = 5         # but at least this many for a short article
MAX_POINTS = 5        # what a translated sentence may list as hard
PAPER_IGNORE = frozenset(
    "fig figure table et al eq eqs cf vs etc ie eg viz ibid appendix".split()
)


def _default_root() -> Path:
    return Path(os.environ.get("VOCAB_HOME") or PROJECT_ROOT)


@dataclass(frozen=True)
class Settings:
    root: Path = field(default_factory=_default_root)

    @property
    def data_dir(self) -> Path:
        return Path(self.root) / "data"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "vocab.db"

    @property
    def auth_path(self) -> Path:
        return self.data_dir / "auth.json"

    @property
    def ai_path(self) -> Path:
        return self.data_dir / "ai.json"

    @property
    def chatgpt_path(self) -> Path:
        return self.data_dir / "chatgpt.json"

    @property
    def ecdict_path(self) -> Path:
        return self.data_dir / "ecdict.db"

    @property
    def users_dir(self) -> Path:
        """One folder per user other than the owner, each laid out like the root."""
        return Path(self.root) / "users"

    def user(self, name: str) -> "Settings":
        return Settings(self.users_dir / name)

    @property
    def reading_dir(self) -> Path:
        return Path(self.root) / "reading"
