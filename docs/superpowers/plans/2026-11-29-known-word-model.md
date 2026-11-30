# Known-Word Model Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep word selection short from day one by predicting which candidate words the user already knows (local logistic regression on COCA rank), plus an optional, repeatable calibration test.

**Architecture:** A pure-Python model module (`known_model.py`) fits a 2-parameter logistic curve to rows of a new `judgments` table (explicit user decisions only). `candidates_view` splits candidates into hidden / shown / pre-checked tiers using the curve; `submit_selection` records judgments and no longer writes hidden words. A calibration module + page samples words near the curve's uncertain zone.

**Tech Stack:** Python 3.13, FastAPI, SQLite, plain JS. No new dependencies. Tests: pytest (`.venv/Scripts/python -m pytest`).

## Global Constraints

- No AI / API calls in any of this; pure local computation.
- Rank = ECDICT `frq` (COCA), `bnc` as fallback (existing `Dictionary._fmt` "rank"); rank 0 = no prediction.
- `SKIP_P = 0.9`, `PICK_P = 0.5` in `app/config.py`.
- Prior = default curve with p=0.5 at rank 5000, as ~30 pseudo-samples.
- Only explicit decisions become judgments; FSRS graduation never writes one; proper nouns never judged.
- No Chinese exam tags in the selection UI/data.
- UI copy in Chinese, consistent with existing pages.

## File Structure

- Create `app/known_model.py` — fit/predict, no DB access.
- Create `app/judgments.py` — judgments table read/write + fitted model from DB+dictionary.
- Create `app/calibrate.py` — next-word sampling, answer, summary.
- Create `app/static/calibrate.html`, `app/static/calibrate.js`.
- Modify `app/db.py` — schema + `user_version` migration/backfill.
- Modify `app/config.py` — thresholds.
- Modify `app/dictionary.py` — `ranked_bases()`.
- Modify `app/workflow.py` — `candidates_view`, `submit_selection`, `mark_word`.
- Modify `app/server.py` — selection body `shown`, state endpoint judgments, calibrate routes/page.
- Modify `app/static/article.js`, `app/static/app.css`, `app/static/vocab.html` — selection UI, calibrate link.
- Tests: `tests/test_known_model.py`, `tests/test_judgments.py`, `tests/test_calibrate.py`, additions to `tests/test_workflow.py`, `tests/test_server.py`; helper `make_dict` in `tests/conftest.py`.

---

### Task 1: Known-word model (pure)

**Files:** Create `app/known_model.py`; Test `tests/test_known_model.py`

**Interfaces — Produces:**
- `fit(samples: list[tuple[int, int]]) -> Model` — samples are `(rank, known)`; rank ≤ 0 ignored.
- `Model(a: float, b: float)` dataclass with `p(rank: int) -> float | None` (None for rank ≤ 0) and `midpoint() -> int` (rank where p = 0.5).
- `DEFAULT_MID = 5000`.

- [ ] Step 1: tests
```python
from app import known_model as km

def test_no_data_gives_default_curve():
    m = km.fit([])
    assert 4500 < m.midpoint() < 5500
    assert m.p(500) > 0.9 and m.p(50000) < 0.1 and m.p(0) is None

def test_data_moves_midpoint():
    samples = [(r, 1) for r in range(100, 12000, 100)] + [(r, 0) for r in range(12000, 40000, 300)]
    assert 9000 < km.fit(samples).midpoint() < 15000

def test_monotone_and_one_surprise_moves_little():
    base = [(r, 1) for r in range(100, 8000, 100)] + [(r, 0) for r in range(8000, 30000, 300)]
    m1, m2 = km.fit(base), km.fit(base + [(20000, 1)])
    assert m1.p(1000) > m1.p(5000) > m1.p(20000)
    assert abs(m2.midpoint() - m1.midpoint()) < 0.1 * m1.midpoint()

def test_separable_data_stays_finite():
    m = km.fit([(1000, 1)] * 500 + [(2000, 0)] * 500)
    assert 0 <= m.p(1500) <= 1
```
- [ ] Step 2: run → fails (module missing).
- [ ] Step 3: implement: x = log10(rank); default b0 = -4, a0 = -b0·log10(5000); 30 pseudo-samples (10 log-spaced ranks 100..50000, weight 3, soft label = default p); Newton's method on (a, b), max 50 iterations, stop when step < 1e-8.
- [ ] Step 4: run → pass.
- [ ] Step 5: commit `feat: local logistic known-word model`.

### Task 2: Judgments table, migration, recording

**Files:** Create `app/judgments.py`; Modify `app/db.py`, `app/config.py`; Test `tests/test_judgments.py`; `tests/conftest.py` gets `make_dict`.

**Interfaces — Produces:**
- Table `judgments(lemma TEXT PRIMARY KEY, known INTEGER NOT NULL, source TEXT NOT NULL, judged_at TEXT NOT NULL)` (rank is looked up from the dictionary at fit time, so no rank column).
- `judgments.record(conn, items: Iterable[tuple[str, bool]], source: str) -> None` (upsert, lower-cased).
- `judgments.all(conn) -> dict[str, int]`; `judgments.count(conn) -> int`.
- `judgments.model(conn, dictionary) -> known_model.Model`.
- `db._migrate`: when `PRAGMA user_version < 1`, backfill from `entries` (type word, parent 0): `known` with no `review_log` rows → 1; `new`/`learning`, or `known` with review_log → 0; `ignored` skipped; source `migrate`; then `user_version = 1`.
- `config.SKIP_P = 0.9`, `config.PICK_P = 0.5`.
- conftest `make_dict(tmp_path, ranks: dict[str, int], bases: dict[str, str] | None = None) -> Dictionary` building a real ECDICT file via `dictionary.build`.

- [ ] Step 1: tests — upsert keeps latest; migration backfill (insert entries + a review_log row, reset `user_version` to 0, delete judgments, call `_migrate`, check labels); `model()` ignores lemmas with no rank and shifts midpoint with data.
- [ ] Step 2: run → fail. Step 3: implement. Step 4: pass. Step 5: commit `feat: judgments table with backfill from existing vocabulary`.

### Task 3: Candidate tiers and selection submit

**Files:** Modify `app/workflow.py` (`candidates_view`, `submit_selection`, `mark_word`); Test `tests/test_workflow.py`.

**Interfaces:**
- Consumes: `judgments.model/all/record`, `config.SKIP_P/PICK_P`.
- `candidates_view(...) -> {"words": [...], "hidden": [...], "proper": [...], "model": {"n": int, "mid": int}}`. Each word item: existing keys minus `tags`, plus `"p": float | None`, `"checked": bool`. Tiering: explicit unknown judgment or rank 0 or p < PICK_P → shown+checked; p ≥ SKIP_P → hidden; else shown unchecked. Sort each list rarest first (unchanged rule).
- `submit_selection(store, conn, slug, selected, proper_selected, shown=None)`: `shown=None` means all candidate words shown (old behaviour). Word in `selected` → new; in `shown` and not selected → known; otherwise not written. Judgments: shown words + selected hidden words, source `select`.
- `mark_word`: action unknown → judgment 0, known → judgment 1, source `read`.

- [ ] Step 1: tests — with `make_dict` ranks: common word hidden, mid-rank shown unchecked, rare word checked, unranked checked, calibration-unknown checked; submit with `shown` doesn't insert hidden words, writes judgments; selected hidden → new; read mark writes judgment.
- [ ] Steps 2–5: fail → implement → pass → commit `feat: hide likely-known candidates and record selection judgments`.

### Task 4: Calibration backend

**Files:** Create `app/calibrate.py`; Modify `app/dictionary.py` (`ranked_bases()`); Test `tests/test_calibrate.py`.

**Interfaces — Produces:**
- `Dictionary.ranked_bases() -> list[tuple[str, int]]` — words with frq > 0, `base == ''`, matching `^[a-z]{2,}$`, sorted by rank; cached on the instance.
- `calibrate.next_word(conn, dictionary, rng=random) -> dict | None` — `{"word", "rank", "phonetic", "translation"}`; pool excludes judged lemmas and lemmas in entries; 70% uniform among pool words with 0.3 ≤ p ≤ 0.7 (fallback to log-uniform if none), 30% log-uniform rank in [1, 30000] → nearest unjudged pool word.
- `calibrate.answer(conn, word, known: bool)` — known → `create_entry(word, 'known')` + judgment 1; unknown → judgment 0 only; source `calibrate`.
- `calibrate.summary(conn, dictionary) -> {"n": int, "mid": int, "vocab": int}` — vocab = Σ over ranked bases of (explicit label if judged else p).

- [ ] Steps 1–5: tests (pool excludes judged/entries; answer effects; uncertain-zone sampling with seeded rng; summary) → fail → implement → pass → commit `feat: calibration sampling backend`.

### Task 5: API + UI

**Files:** Modify `app/server.py`, `app/static/article.js`, `app/static/app.css`, `app/static/vocab.html`; Create `app/static/calibrate.html`, `app/static/calibrate.js`; Test `tests/test_server.py`.

**Interfaces:**
- `SelectionIn.shown: list[str] | None = None` passed to `submit_selection`.
- `POST /api/entries/{id}/state` on a word entry (parent 0): known → judgment 1, new/learning → judgment 0, source `manual`.
- `GET /api/calibrate/next` → `{"word": <next_word or null>, "summary": <summary>}`; `POST /api/calibrate/answer` body `{"word": str, "known": bool}` → same shape as next; page route `/calibrate`.
- Selection UI: `picked` starts with checked words; hidden words clickable in article view (subtle style) and in a collapsed `<details>` in list view; submit sends `shown`; help/confirm text explains red = guessed unknown, hidden count; when `model.n < 30` show link to `/calibrate`.
- Calibrate page: word, 🔊, 认识 / 不认识, 看释义 toggle, live summary (已答 n、中点排名、估计词汇量), suggested 100.
- Vocab page: link "词汇测试".

- [ ] Steps: server tests (shown honoured; calibrate endpoints; state endpoint writes judgment) → fail → implement → pass; manually drive the app (`run` skill) to check selection and calibrate pages → commit `feat: selection tiers UI and calibration page`.

### Task 6: Docs sync

- [ ] Update `docs/design.md` §3a/§4 for decisions made in implementation (no rank column; pseudo-sample prior; read "会了" also a judgment). Commit `docs: sync known-word model design`.
