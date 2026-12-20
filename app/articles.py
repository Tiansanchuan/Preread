import json
import re
import os
import shutil
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from .db import now_iso

_SLUG = re.compile(r"^[a-z0-9-]+$")


class ArticleStore:
    lock = threading.RLock()  # shared by all instances

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        for t in self.root.glob(".trash-*"):
            shutil.rmtree(t, ignore_errors=True)

    def path(self, slug) -> Path:
        if not _SLUG.match(slug or ""):
            raise ValueError(f"bad slug: {slug!r}")
        return self.root / slug

    def exists(self, slug) -> bool:
        try:
            return (self.path(slug) / "meta.json").exists()
        except ValueError:
            return False

    def create(self, filename, data: bytes, title=None, url=None) -> str:
        """title: given for a web page, whose title is no file name. url: where the page is."""
        p = Path(filename)
        ext, title = p.suffix.lower(), title or p.stem
        base = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower()[:40] or "article"
        slug = f"{datetime.now():%Y%m%d}-{base}"
        if (self.root / slug).exists():
            slug += "-" + uuid.uuid4().hex[:4]
        d = self.root / slug
        d.mkdir(parents=True)
        (d / f"original{ext}").write_bytes(data)
        self.write_json(slug, "meta.json", {
            "slug": slug, "title": title, "source_file": f"original{ext}",
            "stage": "new", "created_at": now_iso(), "finished": False, **({"url": url} if url else {})})
        return slug

    def read_json(self, slug, name, default=None):
        f = self.path(slug) / name
        if not f.exists():
            return default
        return json.loads(f.read_text(encoding="utf-8"))

    def write_json(self, slug, name, obj) -> None:
        f = self.path(slug) / name
        tmp = f.with_name(f"{f.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        with self.lock:
            try:
                tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
                for attempt in range(5):
                    try:
                        os.replace(tmp, f)
                        return
                    except PermissionError:
                        if attempt == 4:
                            raise
                        time.sleep(0.05)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise

    def meta(self, slug) -> dict:
        m = self.read_json(slug, "meta.json")
        if m is None:
            raise KeyError(slug)
        return m

    def update_meta(self, slug, **kw) -> None:
        with self.lock:
            self.write_json(slug, "meta.json", {**self.meta(slug), **kw})

    def set_stage(self, slug, stage) -> None:
        self.update_meta(slug, stage=stage)

    def list(self) -> list[dict]:
        metas = []
        for f in self.root.glob("*/meta.json"):
            if f.parent.name.startswith("."):
                continue
            try:
                metas.append(json.loads(f.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                continue
        return sorted(metas, key=lambda m: (m["created_at"], m["slug"]), reverse=True)

    def delete(self, slug) -> None:
        src = self.path(slug)
        trash = self.root / f".trash-{slug}-{uuid.uuid4().hex[:8]}"
        os.rename(src, trash)  # raises OSError if the folder is in use
        try:
            shutil.rmtree(trash)
        except OSError:
            pass  # hidden leftover; purged on next startup
