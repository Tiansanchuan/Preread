"""The AI step of one article, started by the user from its page: what /prep does, in one blocking call.

Nothing here runs on its own: no schedule, no automatic retry.
"""
import json
import threading
from contextlib import closing

from . import ai, workflow
from .db import connect

STAGES = ("needs_ocr", "needs_prep")


class Busy(Exception):
    """This article is already being processed."""


class AIStep:
    def __init__(self, store, db_path, dictionary, ask):
        self.store, self.db_path, self.dictionary, self.ask = store, db_path, dictionary, ask
        self._running = set()
        self._lock = threading.Lock()

    def _db(self):
        return closing(connect(self.db_path))

    def running(self, slug) -> bool:
        return slug in self._running

    def run(self, slug) -> list[str]:
        """Returns warnings. Raises Busy or ai.AIError; the article then stays at its stage."""
        with self._lock:
            if slug in self._running:
                raise Busy(slug)
            self._running.add(slug)
        try:
            return self._run(slug)
        finally:
            with self._lock:
                self._running.discard(slug)

    def _run(self, slug) -> list[str]:
        stage = self.store.meta(slug)["stage"]
        if stage not in STAGES:
            return []
        if stage == "needs_ocr":
            result = ai.ocr(self.ask, workflow.page_images(self.store, slug))
        else:
            result = ai.prep(self.ask, workflow.write_prep_input(self.store, slug).read_text(encoding="utf-8"))
        with self.store.lock, self._db() as conn:
            # The call takes a while: the article may be gone, or done through /prep.
            if not self.store.exists(slug) or self.store.meta(slug)["stage"] != stage:
                return []
            folder = self.store.path(slug)
            if stage == "needs_ocr":
                (folder / "ocr.md").write_text(result, encoding="utf-8")
                workflow.finish_ocr(self.store, conn, slug, self.dictionary)
                return []
            (folder / "prep.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            warnings = workflow.import_prep(self.store, conn, slug)
        try:
            self._fill_meanings()
        except ai.AIError as e:  # the article itself is done
            warnings.append(f"补释义没有完成：{e}")
        return warnings

    def _missing(self) -> list[dict]:
        with self._db() as conn:
            return workflow.status(self.store, conn)["missing_meanings"]

    def _fill_meanings(self) -> None:
        """Entries without a meaning, e.g. added by hand; no call when there are none."""
        items = self._missing()
        if not items:
            return
        answers = ai.meanings(self.ask, items)
        still = {x["id"] for x in self._missing()}  # not typed, or deleted, by the user in the meantime
        with self._db() as conn:
            workflow.apply_meanings(conn, [a for a in answers if a["id"] in still])
