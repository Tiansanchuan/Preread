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
   - Sort by ECDICT frequency, show exam tags.
4. **Selection** (web): user checks unknown words and submits.
   - Checked → state `new`. Unchecked → state `known`. Proper-noun group unchecked → `ignored`.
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
```

Hard filter loads all word lemmas into an in-memory `set` at startup / per run.

Lemmatization is context-based (spaCy); `forms` is an observational record, not the source of truth.

## 5. States and transitions

| State | Entered when |
|---|---|
| new | checked in selection, not yet studied |
| learning | studied once in pre-read page; in FSRS |
| known | unchecked in selection; or FSRS interval > 30 days (graduation) |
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
4. **Vocabulary page**: search, filter by type/state, edit state manually, simple counts.

Read view colors: new/learning highlighted (distinct colors), known plain, ignored plain. Click any word → popup (ECDICT info + entry info + state actions). Drag-select words → "Add as phrase".

## 9. Out of scope (v1)

Original-layout PDF highlighting; browser extension; statistics charts; Anki export; automatic backup; subtitle-specific parsing (transcripts are treated as txt).
