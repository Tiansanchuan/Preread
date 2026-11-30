# English Reading Vocabulary Assistant — Design

Date: 2026-11-29
Status: Approved

## 1. Goal

A local tool that, before the user reads an English text, finds the words/phrases they don't know, teaches those first, then lets them read the text with annotations. It accumulates a lifelong personal vocabulary database (known / learning / ignored) and schedules daily reviews.

User profile: IELTS 6.5, lives in the US. Reads academic papers; also wants American colloquial phrases/idioms/slang.

## 2. Architecture

- **Backend**: Python 3.13 + FastAPI, serving a simple web UI on localhost.
- **DB**: SQLite single file (`data/vocab.db`). Backup = copy the file.
- **Frontend**: plain HTML/JS/CSS (no heavy framework).
- **AI**: no API calls. A Claude Code command `/prep` does the AI work and writes JSON files; scripts validate and import them.
- **Libraries**: PyMuPDF (PDF text, images, page renders), python-docx (Word), spaCy (tokenize, sentence split, lemmatize, POS), `fsrs` (spaced repetition), ECDICT (offline EN→ZH dictionary: IPA, basic meaning, frequency, exam tags).
- **Pronunciation**: browser `speechSynthesis` (en-US).

## 3. Article workflow

Articles live as folders under `reading/<slug>/`, not in the DB. Deleted when finished.

1. **Import** (web upload): PDF / DOCX / MD / TXT / image.
   - Text-based formats → script extracts text immediately → stage `select`.
   - Images and scanned PDFs (no text layer) → stage `needs_ocr`.
2. **OCR** (`/prep`): Claude reads images/page renders, writes extracted text → script builds candidates → stage `select`.
3. **Candidate generation** (script, no AI):
   - Split sentences, tokenize, lemmatize (spaCy).
   - Drop: numbers, single letters, URLs, symbols, everything after References/Bibliography, words in built-in paper-common ignore list (Figure, Fig., Table, et al., ...), any lemma already in DB (any state).
   - Capitalized mid-sentence words → separate "probable proper nouns" group, unchecked by default.
   - Each remaining word gets p(known) from the known-word model (§3a) and is put in a tier:
     - `p ≥ skip_p` (default 0.9) → **hidden**: assumed known, not shown, not written to DB.
     - `pick_p ≤ p < skip_p` → shown, unchecked.
     - `p < pick_p` (default 0.5), no frequency rank, or an explicit "don't know" judgment → shown, **pre-checked** as unknown.
4. **Selection** (web): the list is short; the user only corrects the model's guesses and submits.
   - Checked → state `new`. Shown but unchecked → state `known`. Proper-noun group unchecked → `ignored`.
   - Hidden words are not recorded. A collapsed "N hidden words" section can be expanded; checking one there makes it `new`.
   - Every shown word (checked or not) is saved as a judgment (§3a); proper nouns are not.
   - The client sends both the shown list and the checked list, so the server never recomputes tiers on submit.
   - Batch insert in one transaction with `INSERT OR IGNORE`.
   - Stage → `needs_prep`.
5. **Prep** (`/prep`): Claude writes `reading/<slug>/prep.json`:
   - explanations for selected words (context meaning in Chinese, note/root hint, sentence index)
   - phrase candidates (phrasal verbs, idioms, slang, collocations) with explanations
   - rare-sense candidates (known word used in an uncommon sense) with explanations
   - Script validates and imports → stage `study`.
6. **Study** (web, pre-read page): each new word/phrase card: context meaning, original sentence, IPA (ECDICT), speak button, root hint (toggle). Phrase/sense candidates have "Add / Skip". Studying a `new` entry → `learning` (enters FSRS).
7. **Read** (web): reflowed annotated text. Can switch between study and read freely.
8. **Finish**: "Done reading" → reading-encounter reviews applied → user deletes the article folder. Entries, progress, and sentences stay.

`/prep` is stage-aware: scans `reading/`, does OCR for `needs_ocr`, prep for `needs_prep`, skips others. Can process multiple articles per run.

### prep.json format

```json
{
  "words": {
    "mitigate": {"meaning": "缓解（本文指降低误差影响）", "note": "mitig-=软化，-ate 动词后缀", "sentence": 12}
  },
  "phrases": [
    {"text": "account for", "words": ["account", "for"], "kind": "phrasal_verb",
     "meaning": "解释；占（比例）", "note": "...", "sentence": 30}
  ],
  "senses": [
    {"word": "novel", "meaning": "新颖的", "note": "熟义'小说'，此处作形容词", "sentence": 5}
  ]
}
```

Sentence numbers refer to the script-produced sentence list (`sentences.json`); Claude never re-types sentences.

## 3a. Known-word model

Purpose: keep selection short from day one, without the user hand-filtering hundreds of words or bulk-marking thousands. Pure local computation; no AI, no tokens.

**Model.** Logistic regression with one feature:

```
x = log10(rank)            # rank = ECDICT frq (COCA); bnc as fallback; no rank → no prediction
p(known) = 1 / (1 + exp(-(a + b·x)))
```

- Training data = the `judgments` table (below). Fitted on demand (when candidates are built and on the calibration page) by Newton's method, ~10 iterations over ≤ tens of thousands of rows → milliseconds. Parameters are not stored.
- Prior: a default curve (p=0.5 at rank 5000, slope −4 per decade) entered as 30 weighted pseudo-samples with soft labels at 10 log-spaced ranks (100–50000), so the first few judgments don't swing the curve and separable data still has a finite fit.
- No time decay in v1 (each lemma keeps only its latest judgment, which already tracks change).

**Judgments.** Only explicit user decisions train the model; hidden (assumed-known) words never do, so the model can't reinforce its own guesses.

| Source | Label |
|---|---|
| Selection: shown word, unchecked / checked | known / unknown |
| Calibration answer | known / unknown |
| Read page "不会" / "会了" | unknown / known |
| Vocabulary page manual state change to known / learning | known / unknown |

- One row per lemma, upserted (latest decision wins).
- FSRS graduation does **not** write a judgment: a word known because it was studied says nothing about the user's prior vocabulary.
- Ranks are looked up from ECDICT at fit time (no rank column); judged words without a rank are simply ignored by the fit. Proper nouns are never judged.
- Migration: existing `entries` words backfill judgments — `known` → known, `new`/`learning` → unknown, `ignored` skipped.

**Explicit beats model.** A word with an explicit judgment never uses p: known → already in DB, filtered out; unknown but not in DB (from calibration) → pre-checked.

**Assumed-known words are recomputed every time.** Hidden words are not in DB, so each new article re-evaluates them with the current curve; if the curve moves (many "don't know"), a word hidden before can reappear.

**Calibration (method A).** A page reachable from the vocabulary page; used once at first launch (prompted when judgments < 30) and optionally any time later to add words and sharpen the curve.

- Pool: ECDICT entries with a frq rank, lowercase alphabetic, length ≥ 2, base forms, not capitalized-only in ECDICT (`cap` column set at build: drops *American*, *Mr*, *TV* …), with no judgment and not in `entries`.
- Each next word: 70% drawn where the current curve is uncertain (0.3 ≤ p ≤ 0.7), 30% drawn log-uniformly across ranks 1–30000 (keeps the slope honest).
- UI: one word at a time, buttons 认识 / 不认识; a "看释义" toggle for self-checking (does not count as an answer). Every answer is saved immediately; the user can stop at any time. Suggested length 100.
- 认识 → `entries` row in state `known` + judgment. 不认识 → judgment only (no entry; the word will be pre-checked when it shows up in a real article, so it is learned in context).
- The page shows the current midpoint rank and an estimated vocabulary size (Σ p over ranked base forms).

**Settings** (`app/config.py`): `skip_p` = 0.9, `pick_p` = 0.5.

## 4. Data model

Integer autoincrement primary keys. **No foreign-key constraints**; relations are integer ids joined via SELECT; application code cleans up dependent rows on delete.

```sql
entries(
  id INTEGER PRIMARY KEY,
  type TEXT,            -- 'word' | 'phrase' | 'sense'
  text TEXT,            -- lemma / phrase text / for sense: the word
  parent_id INTEGER,    -- sense → its word entry id; else 0
  state TEXT,           -- 'new' | 'learning' | 'known' | 'ignored'
  meaning TEXT, note TEXT,
  fsrs_card TEXT,       -- serialized FSRS card JSON
  due TEXT,             -- ISO datetime, for review query
  created_at TEXT, updated_at TEXT
)
UNIQUE(type, text, parent_id); INDEX(state, due)

forms(form TEXT, entry_id INTEGER, PRIMARY KEY(form, entry_id))
entry_words(phrase_id INTEGER, word_id INTEGER, PRIMARY KEY(phrase_id, word_id)); INDEX(word_id)
occurrences(id INTEGER PRIMARY KEY, entry_id INTEGER, source TEXT, sentence TEXT, created_at TEXT); INDEX(entry_id)
review_log(id INTEGER PRIMARY KEY, entry_id INTEGER, rating INTEGER, kind TEXT, reviewed_at TEXT)
judgments(lemma TEXT PRIMARY KEY, known INTEGER, source TEXT, judged_at TEXT)
  -- source: 'select' | 'calibrate' | 'read' | 'manual' | 'migrate'; backfill runs once (PRAGMA user_version 1)
```

Hard filter loads all word lemmas into an in-memory `set` at startup / per run.

Lemmatization is context-based (spaCy); `forms` is an observational record, not the source of truth.

## 5. States and transitions

| State | Entered when |
|---|---|
| new | checked in selection, not yet studied |
| learning | studied once in pre-read page; in FSRS |
| known | shown but unchecked in selection; 认识 in calibration; or FSRS interval > 30 days (graduation) |

Words hidden by the model (§3a) have no state: they are not in `entries` and are re-evaluated per article.
| ignored | proper-noun group / ignore list / manual |

- Read page: mark a known word "don't know" → `learning`; "this sense I don't know" → create `sense` entry in `learning`.
- Review "forgot" → FSRS shortens interval.
- Known entries are not scheduled; occurrences still recorded.

## 6. Review (FSRS)

- Ratings: Forgot (Again) / Fuzzy (Hard) / Remember (Good).
- Card front: entry + an original sentence; back: meaning + note.
- Daily cap 50 (configurable); overflow rolls over, most overdue first.
- **Reading encounter**: on "Done reading", every `learning` entry appearing in the article is reviewed: not clicked during reading → Good; clicked → Hard.
- Graduation: after a review, if scheduled interval > 30 days → `known`.

## 7. Papers: figures, tables, formulas, references

- Captions (`^(Figure|Fig\.|Table)\s*\d+`) stay in text flow and participate in selection.
- Raster images: placed between paragraphs on the same page with cropped image.
- Vector figures / tables: placeholder at caption location; click → full page render.
- Formulas: `[formula]` placeholder where detectable.
- Every paragraph has an "original page" button showing its page render.
- Everything after References/Bibliography excluded from candidates (still shown in read view, unannotated).
- Placement is approximate by design (floating figures, two-column heuristics).

## 8. Web UI

1. **Home**: list of reading articles, add (upload), delete.
2. **Article page** by stage: select → waiting for `/prep` → study → read.
3. **Review page**.
4. **Vocabulary page**: search, filter by type/state, edit state manually, simple counts; link to calibration.
5. **Calibration page** (§3a).

Read view colors: new/learning highlighted (distinct colors), known plain, ignored plain. Click any word → popup (ECDICT info + entry info + state actions). Drag-select words → "Add as phrase".

## 9. Out of scope (v1)

Original-layout PDF highlighting; browser extension; statistics charts; Anki export; automatic backup; subtitle-specific parsing (transcripts are treated as txt).
