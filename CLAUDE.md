# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Preread: a web app (FastAPI + SQLite + plain JS) for its owner, a Chinese speaker living in the US, and a few people the owner adds (about 3-5). Before reading an English text, it finds the words they don't know, teaches them, shows the text annotated, and schedules FSRS reviews, building a lifelong personal vocabulary. UI copy is Chinese.

`docs/` is git-ignored, so these exist only on the owner's computer: `docs/design.md` (full spec; §3a covers the known-word model) and `docs/specs/` (one file per larger change, including planned ones).

## Rules that must hold

- **No paid AI API.** The AI step runs on each user's own ChatGPT subscription; the owner may also use Claude.
- **The AI is called only on a user action** (submitting the selection, or a button on the article page): never on startup, on a schedule, or as an automatic retry. A failure never switches to the other provider.
- **The AI never writes `data/vocab.db` directly.** It produces JSON or Markdown files that the same code validates and imports. Everything else, including word selection and the known-word model, is local computation.
- **`data/`, `reading/` and `users/` hold the users' real data** and are git-ignored. Back up before mutating them. To try things, set `VOCAB_HOME=<dir>`: the app then uses `<dir>/data`, `<dir>/reading` and `<dir>/users`.
- **Starting the server writes to the real DB**: migrations run on connect, and `queue_candidates` runs for every article in stage `study`.

## Commands

All commands use the venv interpreter (Windows paths; `.venv/bin/python` on Linux):

```bash
.venv/Scripts/python -m pytest                       # all tests (pytest.ini sets pythonpath and basetemp)
.venv/Scripts/python -m pytest tests/test_workflow.py::test_candidate_tiers -v   # one test
.venv/Scripts/python -m app.cli serve                # http://127.0.0.1:8765 (--port N, --require-login, --mcp [HOST])
.venv/Scripts/python -m app.cli backup <dest>        # safe DB copy while the server runs (not reading/)
.venv/Scripts/python -m app.cli set-password [user]  # turn on the login (data/auth.json), or change a password; then restart
.venv/Scripts/python -m app.cli add-user <user>      # let one more person sign in; then restart
.venv/Scripts/python scripts/build_ecdict.py         # download ECDICT and build data/ecdict.db
```

Setup: `pip install -r requirements-dev.txt` (the server installs only `requirements.txt`, without pytest), then `python -m spacy download en_core_web_sm`, then build ECDICT. There is no linter or build step.

The running server does not reload: a backend (Python) change takes effect only after a restart, while static files only need a browser refresh. **Do not restart the local server after a change** unless the user asks. When you do start it, run it as a background task inside Claude Code (port 8765, same arguments as before), never in a new window, and check that it answers.

**Commit by yourself**: when a part of the code changes is finished and its tests pass, commit it to the local branch without asking, one commit per topic. Push to GitHub only when the user asks.

## Where things are

| Area | Files |
|---|---|
| HTTP routes, pages | `server.py`, `static/` (one `.html` + `.js` per page, shared `common.js`) |
| Article pipeline | `workflow.py` (the center), `articles.py` (JSON files), `web.py`, `extract.py`, `textproc.py`, `prep_import.py` |
| AI step | `ai_step.py`, `ai.py`, `providers.py`, `chatgpt.py`, `prompts/` |
| Vocabulary and reviews | `db.py`, `vocab.py`, `review.py`, `manual.py` |
| Known-word model | `known_model.py`, `judgments.py`, `calibrate.py` |
| Dictionary | `dictionary.py`, `scripts/build_ecdict.py` |
| Login, ChatGPT tools | `auth.py`, `oauth.py`, `mcp_server.py` |
| Limits and thresholds | `config.py` |
| Server install, backup | `deploy/install.sh`, `deploy/backup.sh` |

Paths without a folder are under `app/`.

## Article pipeline

Each article is a folder `reading/<slug>/` of JSON files, not DB rows. A stage in `meta.json` drives the flow: `needs_ocr` → `select` → `needs_prep` → `study`.

1. **Ingest** (`workflow.ingest`): `extract.py` turns PDF/DOCX/MD/TXT into paragraphs. Markdown fenced code becomes `code` paragraphs, and inline code spans are recorded. A web address (`web.py`) is fetched and turned into `original.md` first, without images; after that it is an ordinary Markdown article, with `url` in `meta.json`. `web.fetch` connects only to public addresses, checked again on every redirect.
2. **Tokenize and lemmatize** (`textproc.analyze`): spaCy, corrected by ECDICT through `refine_lemma`. ECDICT `exchange` data and spaCy both make mistakes; ambiguous cases resolve to the clearly more frequent base.
3. **Build candidates** (`build_candidates`): drops code, paths and non-ASCII. Words split into two groups, `words` and `proper` (names). Lemmas missing from the dictionary count as names.
4. **Select** (`candidates_view` / `submit_selection`): the user corrects the model's guesses in the web UI.
5. **Prep** (`AIStep.run`): the AI writes `prep.json`, with words and phrases/senses as separate calls (in one call the phrases get neglected). Selected words go in batches of `WORDS_BATCH`, each with the whole article. The phrases of a long article are found in parallel parts (`ai._parts`) and merged by code, the first report of an item winning. `WORDS_PER_ITEM` and `MIN_ITEMS` (`config.py`) limit how many phrases and senses together an article gets, a third of the places being for senses first; saved ones that occur in the text are sent along so they take no place (`workflow.owned_items`). The study page's button calls `AIStep.more` for another batch. The same run fills `missing_meanings`.
6. **Import** (`import_prep`): applies `lemma_fix` (renames), then validates, then applies `drop` (removes non-vocabulary words entirely) and the explanations. `queue_candidates` then adds every phrase and sense as a `new` entry; one already in the vocabulary keeps its state. If a re-import brings other candidates, `_discard_queued` first deletes the untouched entries that only this article added.
7. **Study and read** (`study_view`, `read_view`): "done reading" applies reading-encounter reviews. Phrases are marked where their words stand side by side; `_split_phrase_spans` also marks an article's own phrases when they are split (figure it out).

**Translating one sentence** (read page, `AIStep.translate`): the AI gets the sentence, two sentences on each side and the saved entries that occur in it, and returns the translation and up to `MAX_POINTS` hard points. `translations.json` keeps them, so a sentence is paid for once. A sentence that the AI translated on the way (prep, an added phrase, done reading) is shown without a call, with the entries that have it as an example as its points (`_translated_on_the_way`); the user may still ask the AI about it (`detailed`). A point enters the vocabulary only when the user adds it (`workflow.learn_point`): an entry it already has (`_point_entry`: the id the AI names in `saved`, then the lemmas) is used, never a second one.

**Adding a phrase while reading** (`AIStep.phrase`): the AI turns the selected words into the complete phrase and explains it. `save_phrase` adds it as `learning`, with the same check for an existing entry, and appends it to `prep_clean.json`, so it is marked in the text and listed on the study page. If the call fails nothing is added; the user may then add the words as selected (`add_user_phrase`).

**Done reading** also calls the AI (`AIStep.explain`) when `to_explain` finds something: entries without a meaning, and those being learned from this article whose sentence has no translation. A meaning that is there stays.

`ArticleStore.lock` is a process-wide `RLock`. Read-modify-write of an article's JSON files (selection, study state) must hold it.

## Vocabulary and reviews

**DB** (`db.py`): integer IDs, **no foreign keys**; application code deletes dependent rows itself (`vocab.delete_entry`). Migrations run in `_migrate` on every connect and are gated by `PRAGMA user_version`.

Entry types are `word` / `phrase` / `sense`. A phrase's `text` holds its lemmas (`the chip be down`), for matching only; `display` is how it is written (`the chips are down`), empty when nobody gave a spelling. Show entries through `vocab.display_text`. Every way of adding a phrase passes the written form as `display`; of `a/b` alternatives only the first goes into `text`. The read and study pages name similar saved phrases, so the user can delete one. States:

| State | UI | Meaning |
|---|---|---|
| `new` | 新词 | waiting for its first review; joins the daily reviews by itself once it has a meaning |
| `learning` | 正在学 | scheduled by FSRS |
| `known` | 会了 | not reviewed, not annotated; also reached when the FSRS interval passes `GRADUATE_DAYS` |
| `ignored` | 不学 | never reviewed, annotated or asked about again; writes no judgment; the default for names |

**Daily reviews** (`review.due_entries`): due entries first, then `new` ones, the most recently met first. At most `DAILY_REVIEW_LIMIT` reviews and `DAILY_NEW_LIMIT` new entries a day, words mixed with phrases and senses by `NEW_SHARES`. `extra` ("我还要学") goes past both limits.

**Reviewed today** (`review.rated_today`, the folded list on the review page): only `review_log` rows of kind `review`. The other kinds are `new` (counts the daily new limit), `study` (`start_learning`), `read` (marked unknown while reading) and `encounter` (done reading).

**Into `learning`**: the first rating of a `new` entry, or `review.start_learning`, which skips the queue: the entry is due at once and has no FSRS card until its first review. `vocab.set_state` refuses `learning`.

**Manual adding** (`manual.py`, vocab page): look up a word/phrase (lemmatized), show the existing entry with editable sentences and phrases, or add it as `learning` with a `manual` judgment. Sentences go to `occurrences` with source `手动添加`; re-adding an entry resets its `created_at` to today. The "AI 补全" button (`AIStep.draft`) only fills the form, completing the word or phrase and writing the meaning, note and sentence translation; the user checks it and adds it. A meaning left empty is filled by the next prep or "done reading" through `missing_meanings`. The vocab list is grouped by local day of `created_at`.

## Known-word model

- A logistic regression on log10(COCA rank) (ECDICT `frq`, `bnc` as fallback), fitted on demand by Newton's method with a pseudo-sample prior. The fit is not stored.
- **Only explicit user decisions are training data**: the `judgments` table, one row per lemma, latest decision wins. Sources: selection, calibration, read page, manual state changes. FSRS graduation never writes a judgment, so studied words don't inflate the curve.
- Candidate tiers use the thresholds `SKIP_P` and `PICK_P` in `config.py`:
  - `p ≥ SKIP_P`: hidden and **not written to the DB**, so it is re-evaluated in every new article;
  - `p < PICK_P`: pre-checked as unknown;
  - in between: shown unchecked.
- The calibration page (`/calibrate`) samples words where the curve is uncertain.
- It covers single words only: phrases and senses have no frequency rank.

**Dictionary** (`dictionary.py`): `data/ecdict.db` is built from `data/ecdict.csv`. The `cap` column marks words that ECDICT lists only capitalized; `ranked_bases()` (the calibration pool) excludes them. If you change the schema, rebuild the dictionary.

## AI providers

Each user chooses provider and model on `/settings`; the choice is kept in their `data/ai.json`.

- **ChatGPT** (default, `chatgpt.py`): "Sign in with ChatGPT", direct HTTPS calls to `api.openai.com/v1/responses` billed to the plan, no API key and no Codex. Tokens are in `data/chatgpt.json`; the refresh token rotates, so never copy that file to a second machine or a second `VOCAB_HOME`: sign in on each. OpenAI returns the browser to `127.0.0.1`, so on a server the user pastes the callback address into the settings page.
- **Claude**: Claude Code headless, on the sign-in of the computer the app runs on, so only the owner can choose it.

## Users, login, MCP and deployment

**Users**: `create_app` builds one `user_app` per user, each with its own DB, articles, AI sign-in and MCP server; only the dictionary and spaCy are shared. The owner (`preread`) stays at the root; the others live in `users/<name>/` with the same layout. Code inside `user_app` never sees another user, so there is no `user_id` anywhere. Accounts are read at startup. Deleting a user's `auth.json` blocks them and keeps their data. `textproc.PARSING` lets one article be parsed at a time, because the server has 1 GB of memory.

**Login** (`auth.py`): user name and password, off while the owner's `data/auth.json` is missing (local use; everything is then the owner's). When on, every path except `/login`, `/static/` and the MCP/OAuth paths below needs the signed session cookie. The guard leaves the user in `scope[auth.USER]`, which picks the `user_app`.

**MCP** (`mcp_server.py`, off unless `serve --mcp`): tools for the user's ChatGPT on `/mcp`, in the same process. `--mcp HOST` serves it as `https://HOST/mcp` and needs a password; plain `--mcp` is for this computer.
- `get_due_words`: the same queue as the review page. `extra` gives `limit` more past the daily limits; when today's words are done, the card has the review page's "我还要学" button, which sends that request as the user's chat message (`ui/message`).
- `rate_review`: refuses an entry that is not due, so a retry counts once.
- `add_word`: looks up first; an existing entry is returned unchanged, unlike the vocab page. A phrase close to a saved one (`vocab.similar_phrases`: one contains the other side by side, articles and placeholders left out) is not added: it returns `similar`, and ChatGPT asks the user before calling again with `force`.
- `update_word`: changes an existing entry (by id or text): meaning, note, deletes sentences by id, adds one. With nothing to change it returns the entry with all its sentences and their ids; it never adds an entry.
- `get_due_words` and `add_word` also show a card in the chat (MCP Apps, `static/mcp_card.html`) with phonetics and a read-aloud button. `INSTRUCTIONS` and the tool descriptions tell ChatGPT to leave the card as it is and not restate it. Raise `CARD_VERSION` when that page changes, and never lower it, even to undo a change. All earlier addresses serve the current page, because ChatGPT goes on asking for an old address after a deploy, for days, until the connector is refreshed (server log, 2026-12-21 and 2026-12-23), although our results say `ttlMs: 0`; for the same reason keep the tools' names, parameters and results compatible with older versions.

**OAuth** (`oauth.py`, on when both the login and `--mcp` are on): `/mcp` takes only its own bearer tokens, never the web cookie. ChatGPT is the only client, recognised by its fixed client ID and callback (public client, PKCE, nothing registered or fetched); a user's web password is the consent. Tokens name their user, are signed with the secret in that user's `auth.json` and are not stored, so a new password plus a restart cancels them.

**Server**: the app listens on 127.0.0.1 only. A public server must run `serve --require-login` behind an HTTPS reverse proxy on the same machine. `deploy/install.sh` installs an Ubuntu server (usage and restore steps are in its header); code and data live in separate folders there.

**Deploying** (only when the user asks): run the tests, `git push`, then `ssh preread sudo bash /opt/preread/deploy/update.sh` (`preread` is an SSH alias on the owner's computer). `update.sh` backs up, fast-forwards to `origin/main`, runs `install.sh` only when `requirements.txt` or `deploy/` changed (otherwise just restarts), and checks that the app answers; if it does not, it returns to the previous commit and, when the schema version changed, restores the vocab DBs from that backup. The site is down for a few seconds. Read-only checks over SSH (status, logs) need no permission; anything that changes the server's data needs a backup and the user's consent.

## Conventions

- Keep the UI minimal: plain DOM helpers (`el`, `api`) from `common.js`, no framework.
- `el()` skips `null` children, but the DOM's own `append` / `replaceChildren` print the text "null". Pass optional parts to them as `...[a, b].filter(Boolean)`.
- Tests use real temporary ECDICT databases built from CSV via `tests/conftest.py::make_dict`, plus in-memory SQLite (the `conn` fixture) and a temporary `ArticleStore` (the `store` fixture). They do not cover the JavaScript: check page changes in a browser, on a copy of the data.
- When a prep behavior changes, update `app/prompts/` and `ai.SCHEMAS` together with `prep_import.validate` and `workflow.import_prep`.
