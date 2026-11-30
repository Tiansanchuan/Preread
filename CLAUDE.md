# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Preread: a local web app (FastAPI + SQLite + plain JS) for a Chinese speaker living in the US. Before reading an English text, it finds the words they don't know, teaches them, shows the text annotated, and schedules FSRS reviews, building a lifelong personal vocabulary. The full spec is `docs/design.md`; §3a covers the known-word model. UI copy is Chinese.

**No paid AI API.** All AI work happens in the Claude Code command `/prep` (`.claude/commands/prep.md`). Claude writes JSON or Markdown files, and the CLI validates and imports them. Claude never writes `data/vocab.db` directly. Everything else, including word selection and the known-word model, is local computation.

## Commands

All commands use the venv interpreter (Windows paths):

```bash
.venv/Scripts/python -m pytest                       # all tests (pytest.ini sets pythonpath and basetemp)
.venv/Scripts/python -m pytest tests/test_workflow.py::test_candidate_tiers -v   # one test
.venv/Scripts/python -m app.cli serve                # web app on http://127.0.0.1:8765 (--port N)
.venv/Scripts/python -m app.cli status               # what /prep must do (JSON)
.venv/Scripts/python -m app.cli import <slug>        # validate + import reading/<slug>/prep.json
.venv/Scripts/python -m app.cli backup <dest>        # safe DB copy while the server runs
.venv/Scripts/python scripts/build_ecdict.py         # download ECDICT and build data/ecdict.db
```

Setup: `pip install -r requirements.txt`, then `python -m spacy download en_core_web_sm`, then build ECDICT. There is no linter or build step.

- The running server does not reload. Restart it after Python changes; static files only need a browser refresh.
- To try things without touching real data, set `VOCAB_HOME=<dir>`. The app then uses `<dir>/data` and `<dir>/reading`.
- `data/` (the vocab DB, the dictionary and backups) and `reading/` (article folders) are git-ignored and hold the user's real data. Back up before mutating them.

## Architecture

**Article pipeline.** Each article is a folder `reading/<slug>/` of JSON files, not DB rows. A stage in `meta.json` drives the flow: `needs_ocr` → `select` → `needs_prep` → `study`.

1. **Ingest** (`workflow.ingest`): `extract.py` turns PDF/DOCX/MD/TXT into paragraphs. Markdown fenced code becomes `code` paragraphs, and inline code spans are recorded.
2. **Tokenize and lemmatize** (`textproc.analyze`): spaCy, corrected by ECDICT through `refine_lemma`. ECDICT `exchange` data and spaCy both make mistakes; ambiguous cases resolve to the clearly more frequent base.
3. **Build candidates** (`build_candidates`): drops code, paths and non-ASCII. Words split into two groups, `words` and `proper` (names). Lemmas missing from the dictionary count as names.
4. **Select** (`workflow.candidates_view` / `submit_selection`, web UI): the user corrects the model's guesses.
5. **Prep** (`/prep`): Claude writes `prep.json`. `import_prep` applies `lemma_fix` (renames), then `drop` (removes non-vocabulary words entirely), then validates the explanations.
6. **Study and read pages:** `study_view` and `read_view`; "done reading" applies reading-encounter reviews.

**Known-word model** (`known_model.py`, `judgments.py`, `calibrate.py`):
- A logistic regression on log10(COCA rank) (ECDICT `frq`, `bnc` as fallback), fitted on demand by Newton's method with a pseudo-sample prior. Nothing is stored.
- **Only explicit user decisions are training data**: the `judgments` table, one row per lemma, latest decision wins. Sources: selection, calibration, read page, manual state changes. FSRS graduation never writes a judgment, so studied words don't inflate the curve.
- Candidate tiers use the thresholds `SKIP_P` and `PICK_P` in `config.py`:
  - `p ≥ SKIP_P`: hidden and **not written to the DB**, so it is re-evaluated in every new article;
  - `p < PICK_P`: pre-checked as unknown;
  - in between: shown unchecked.
- The calibration page (`/calibrate`) samples words where the curve is uncertain.

**DB** (`db.py`):
- Integer IDs, **no foreign keys**. Application code deletes dependent rows itself (`vocab.delete_entry`).
- Migrations run in `_migrate` on every connect and are gated by `PRAGMA user_version`.
- Entry types are `word` / `phrase` / `sense`. States are `new` / `learning` / `known` / `ignored`. `review.start_learning` is the only way into `learning`; `vocab.set_state` refuses it.

**Dictionary** (`dictionary.py`): `data/ecdict.db` is built from `data/ecdict.csv`. The `cap` column marks words that ECDICT lists only capitalized; `ranked_bases()` (the calibration pool) excludes them. If you change the schema, rebuild the dictionary.

**Concurrency:** `ArticleStore.lock` is a process-wide `RLock`. Read-modify-write of an article's JSON files (selection, study state) must hold it.

## Conventions

- Keep the UI minimal: plain DOM helpers (`el`, `api`) from `app/static/common.js`, no framework.
- Tests use real temporary ECDICT databases built from CSV via `tests/conftest.py::make_dict`, plus in-memory SQLite (the `conn` fixture) and a temporary `ArticleStore` (the `store` fixture).
- When a `/prep` behavior changes, update `.claude/commands/prep.md` together with `prep_import.validate` and `workflow.import_prep`.
