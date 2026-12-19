# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Preread: a local web app (FastAPI + SQLite + plain JS) for a Chinese speaker living in the US. Before reading an English text, it finds the words they don't know, teaches them, shows the text annotated, and schedules FSRS reviews, building a lifelong personal vocabulary. The full spec is `docs/design.md`; §3a covers the known-word model. UI copy is Chinese.

**No paid AI API.** The AI step runs on the owner's subscriptions, in one of two ways: the article page calls ChatGPT (default) or Claude Code headless (`ai_step.py`, `providers.py`), or the user runs the command `/prep` (`.claude/commands/prep.md`). Both follow the rules in `app/prompts/` and produce JSON or Markdown files that the same code validates and imports. **The AI is called only on a user action** (submitting the selection, or the button on the article page): never on startup, on a schedule, or as an automatic retry; a failure never switches to the other provider. Claude never writes `data/vocab.db` directly. Everything else, including word selection and the known-word model, is local computation.

## Commands

All commands use the venv interpreter (Windows paths):

```bash
.venv/Scripts/python -m pytest                       # all tests (pytest.ini sets pythonpath and basetemp)
.venv/Scripts/python -m pytest tests/test_workflow.py::test_candidate_tiers -v   # one test
.venv/Scripts/python -m app.cli serve                # web app on http://127.0.0.1:8765 (--port N, --no-ai, --mcp [HOST])
.venv/Scripts/python -m app.cli status               # what /prep must do (JSON)
.venv/Scripts/python -m app.cli import <slug>        # validate + import reading/<slug>/prep.json
.venv/Scripts/python -m app.cli backup <dest>        # safe DB copy while the server runs
.venv/Scripts/python -m app.cli set-password         # turn on the login (data/auth.json); then restart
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
5. **Prep** (`AIStep.run` or `/prep`): Claude writes `prep.json`, with words and phrases/senses as separate calls (in one call the phrases get neglected). The same run fills `missing_meanings`. `import_prep` applies `lemma_fix` (renames), then `drop` (removes non-vocabulary words entirely), then validates the explanations.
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
- Entry types are `word` / `phrase` / `sense`. States are `new` / `learning` / `known` / `noted` / `ignored`. `noted` ("不值得学" on the study page) is annotated in every article like `new`, but never reviewed or asked about again; it writes no judgment. `review.start_learning` is the only way into `learning`: the entry is due at once and has no FSRS card until its first review; `vocab.set_state` refuses it.

**Manual adding** (`manual.py`, vocab page): look up a word/phrase (lemmatized), show the existing entry with editable sentences and phrases, or add it as `learning` with a `manual` judgment. Sentences go to `occurrences` with source `手动添加`; re-adding an entry resets its `created_at` to today. A meaning left empty is filled by the next prep through `missing_meanings`. The vocab list is grouped by local day of `created_at`.

**Dictionary** (`dictionary.py`): `data/ecdict.db` is built from `data/ecdict.csv`. The `cap` column marks words that ECDICT lists only capitalized; `ranked_bases()` (the calibration pool) excludes them. If you change the schema, rebuild the dictionary.

**Login** (`auth.py`): one password, off while `data/auth.json` is missing (local use). When on, every path except `/login`, `/static/` and the MCP/OAuth paths below needs the signed session cookie. A public server must run `serve --require-login` behind an HTTPS reverse proxy on the same machine; the app itself listens on 127.0.0.1 only.

**MCP** (`mcp_server.py`, off unless `serve --mcp`): three tools for the user's ChatGPT on `/mcp`, in the same process: `get_due_words`, `rate_review` (refuses a word that is not due, so a retry counts once) and `add_word` (looks up first; an existing entry is returned unchanged, unlike the vocab page). `--mcp HOST` serves it as `https://HOST/mcp` and needs a password; plain `--mcp` is for this computer.

**OAuth** (`oauth.py`, on when both the login and `--mcp` are on): `/mcp` takes only its own bearer tokens, never the web cookie. ChatGPT is the only client, recognised by its fixed client ID and callback (public client, PKCE, nothing registered or fetched); the web password is the consent. Tokens are signed with the secret in `data/auth.json` and not stored, so a new password plus a restart cancels them.

**AI providers** (`providers.py`, settings page `/settings`): the choice of provider and model is in `data/ai.json`. ChatGPT (`chatgpt.py`) uses "Sign in with ChatGPT": direct HTTPS calls to `api.openai.com/v1/responses` billed to the plan, no API key and no Codex. Its tokens are in `data/chatgpt.json`; the refresh token rotates, so never copy that file to a second machine or a second `VOCAB_HOME`: sign in on each. OpenAI returns the browser to `127.0.0.1`, so on a server the user pastes the callback address into the settings page. Claude uses the Claude Code sign-in of the computer the app runs on.

**Concurrency:** `ArticleStore.lock` is a process-wide `RLock`. Read-modify-write of an article's JSON files (selection, study state) must hold it.

## Conventions

- Keep the UI minimal: plain DOM helpers (`el`, `api`) from `app/static/common.js`, no framework.
- Tests use real temporary ECDICT databases built from CSV via `tests/conftest.py::make_dict`, plus in-memory SQLite (the `conn` fixture) and a temporary `ArticleStore` (the `store` fixture).
- When a prep behavior changes, update `app/prompts/`, `ai.SCHEMAS` and `.claude/commands/prep.md` together with `prep_import.validate` and `workflow.import_prep`.
