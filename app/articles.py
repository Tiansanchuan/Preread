import json
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from .db import now_iso

_SLUG = re.compile(r"^[a-z0-9-]+$")


class ArticleStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, slug) -> Path:
        if not _SLUG.match(slug or ""):
            raise ValueError(f"bad slug: {slug!r}")
        return self.root / slug

    def exists(self, slug) -> bool:
        try:
            return (self.path(slug) / "meta.json").exists()
        except ValueError:
            return False

    def create(self, filename, data: bytes) -> str:
        p = Path(filename)
        ext = p.suffix.lower()
        base = re.sub(r"[^A-Za-z0-9]+", "-", p.stem).strip("-").lower()[:40] or "article"
        slug = f"{datetime.now():%Y%m%d}-{base}"
        if (self.root / slug).exists():
            slug += "-" + uuid.uuid4().hex[:4]
        d = self.root / slug
        d.mkdir(parents=True)
        (d / f"original{ext}").write_bytes(data)
        self.write_json(slug, "meta.json", {
            "slug": slug, "title": p.stem, "source_file": f"original{ext}",
            "stage": "new", "created_at": now_iso(), "finished": False})
        return slug

    def read_json(self, slug, name, default=None):
        f = self.path(slug) / name
        if not f.exists():
            return default
        return json.loads(f.read_text(encoding="utf-8"))

    def write_json(self, slug, name, obj) -> None:
        (self.path(slug) / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1),
                                           encoding="utf-8")

    def meta(self, slug) -> dict:
        m = self.read_json(slug, "meta.json")
        if m is None:
            raise KeyError(slug)
        return m

    def update_meta(self, slug, **kw) -> None:
        self.write_json(slug, "meta.json", {**self.meta(slug), **kw})

    def set_stage(self, slug, stage) -> None:
        self.update_meta(slug, stage=stage)

    def list(self) -> list[dict]:
        metas = [json.loads(f.read_text(encoding="utf-8")) for f in self.root.glob("*/meta.json")]
        return sorted(metas, key=lambda m: (m["created_at"], m["slug"]), reverse=True)

    def delete(self, slug) -> None:
        shutil.rmtree(self.path(slug), ignore_errors=True)
