"""The AI step of one article, started by the user from its page: one blocking call.

Nothing here runs on its own: no schedule, no automatic retry.
"""
import json
import threading
from contextlib import closing

from . import ai, manual, workflow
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
        return self._alone(slug, lambda: self._run(slug))

    def more(self, slug) -> int:
        """Another batch of phrases and senses for an article that is done; returns how many were added."""
        return self._alone(slug, lambda: self._more(slug))

    def translate(self, slug, sentence) -> None:
        """One sentence of an article being read; no call when it is translated already. It may run beside the
        article's other AI calls."""
        self._alone((slug, sentence), lambda: self._translate(slug, sentence))

    def phrase(self, slug, para, start, end) -> dict:
        """The complete phrase behind a selection, explained and added as learning; returns its card."""
        return self._alone((slug, para, start, end), lambda: self._phrase(slug, para, start, end))

    def explain(self, slug) -> list[dict]:
        """What the user added while reading and nobody explained yet; returns the cards. No call when there is
        nothing."""
        return self._alone((slug, "explain"), lambda: self._explain(slug))

    def draft(self, text, sentence="") -> dict:
        """Form values for a word or phrase the user is adding by hand; the user checks them, nothing is saved."""
        source = manual.draft_input(text, sentence)
        return self._alone(("draft", source), lambda: manual.draft_result(ai.draft(self.ask, source), text, sentence))

    def _alone(self, key, work):
        with self._lock:
            if key in self._running:
                raise Busy(key)
            self._running.add(key)
        try:
            return work()
        finally:
            with self._lock:
                self._running.discard(key)

    def _run(self, slug) -> list[str]:
        stage = self.store.meta(slug)["stage"]
        if stage not in STAGES:
            return []
        if stage == "needs_ocr":
            result = ai.ocr(self.ask, workflow.page_images(self.store, slug))
        else:
            result, skipped = ai.prep(self.ask, *self._source(slug))
        with self.store.lock, self._db() as conn:
            # The call takes a while: the article may be gone by now.
            if not self.store.exists(slug) or self.store.meta(slug)["stage"] != stage:
                return []
            folder = self.store.path(slug)
            if stage == "needs_ocr":
                (folder / "ocr.md").write_text(result, encoding="utf-8")
                workflow.finish_ocr(self.store, conn, slug, self.dictionary)
                return []
            (folder / "prep.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
            warnings = skipped + workflow.import_prep(self.store, conn, slug)
        try:
            self._fill_meanings()
        except ai.AIError as e:  # the article itself is done
            warnings.append(f"补释义没有完成：{e}")
        return warnings

    def _source(self, slug):
        with self._db() as conn:
            owned = workflow.owned_items(self.store, conn, slug)
        return workflow.write_prep_input(self.store, slug).read_text(encoding="utf-8"), owned

    def _more(self, slug) -> int:
        if self.store.meta(slug)["stage"] != "study":
            return 0
        found, _ = ai.more(self.ask, *self._source(slug))
        with self.store.lock, self._db() as conn:
            if not self.store.exists(slug) or self.store.meta(slug)["stage"] != "study":
                return 0
            return workflow.add_found(self.store, conn, slug, found)

    def _translate(self, slug, sentence) -> None:
        with self._db() as conn:
            source = workflow.translation_input(self.store, conn, slug, sentence)
        if source is None:
            return
        raw = ai.translate(self.ask, source)
        with self.store.lock, self._db() as conn:
            if self.store.exists(slug):
                workflow.save_translation(self.store, conn, slug, sentence, raw)

    def _phrase(self, slug, para, start, end) -> dict:
        with self._db() as conn:
            source, sid, picked = workflow.phrase_input(self.store, conn, slug, para, start, end)
        raw = ai.phrase(self.ask, source)
        with self.store.lock, self._db() as conn:
            if not self.store.exists(slug):
                return {}
            return workflow.save_phrase(self.store, conn, self.dictionary, slug, sid, picked, raw)

    def _to_explain(self, slug) -> list[dict]:
        with self._db() as conn:
            return workflow.to_explain(self.store, conn, slug)

    def _explain(self, slug) -> list[dict]:
        items = self._to_explain(slug)
        if not items:
            return []
        answers = ai.meanings(self.ask, items)
        if not self.store.exists(slug):
            return []
        still = {x["id"] for x in self._to_explain(slug)}
        with self._db() as conn:
            workflow.apply_meanings(conn, [a for a in answers if a["id"] in still])
            return workflow.entry_cards(conn, self.dictionary, [x["id"] for x in items])

    def _missing(self) -> list[dict]:
        with self._db() as conn:
            return workflow.missing_meanings(self.store, conn)

    def _fill_meanings(self) -> None:
        """Entries without a meaning, e.g. added by hand; no call when there are none."""
        items = self._missing()
        if not items:
            return
        answers = ai.meanings(self.ask, items)
        still = {x["id"] for x in self._missing()}  # not typed, or deleted, by the user in the meantime
        with self._db() as conn:
            workflow.apply_meanings(conn, [a for a in answers if a["id"] in still])
