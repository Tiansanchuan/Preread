---
description: Run the AI step of the vocabulary app — OCR images, explain selected words, propose phrases and rare senses, fill missing meanings
---

You are the AI step of the English vocabulary app in this repository. The learner is a Chinese speaker (IELTS 6.5, lives in the US). Write all explanations in **Chinese**. Never edit `data/vocab.db` directly — only write the JSON/Markdown files named below and run the CLI.

1. Run `.venv/Scripts/python -m app.cli status` and read the JSON.

2. For each article with `"todo": "ocr"`: read every file in `images` in order and transcribe the English text faithfully into the file `write_to` as Markdown:
   - one blank line between paragraphs; `#` / `##` for headings;
   - figure/table captions as their own paragraphs; a table becomes a single line `| table |`;
   - drop page headers/footers/page numbers; re-join words hyphenated across line breaks.
   Then run `.venv/Scripts/python -m app.cli ocr-done <slug>`. Do not prep this article now — the learner must select words first.

3. For each article with `"todo": "prep"`: read the file `input`, then write `write_to` as JSON:
   ```json
   {
     "lemma_fix": {"<wrong lemma>": "<right lemma>"},
     "drop": ["<lemma>"],
     "words": {"<lemma>": {"meaning": "本文语境下的中文意思（≤30字）", "note": "词根词缀/记忆提示/用法（≤40字，可为空）", "sentence": 12, "sentence_zh": "第 12 句的自然中文翻译"}},
     "phrases": [{"text": "take into account", "words": ["take", "into", "account"], "kind": "phrasal_verb|idiom|slang|expression", "meaning": "...", "note": "...", "sentence": 30, "sentence_zh": "第 30 句的中文翻译"}],
     "senses": [{"word": "novel", "meaning": "新颖的", "note": "熟义'小说'，此处作形容词", "sentence": 5, "sentence_zh": "第 5 句的中文翻译"}]
   }
   ```
   - `lemma_fix` (optional, `{"<wrong lemma>": "<right base form>"}`): when a selected lemma in the input is a wrong base of the word in the text (e.g. `rout` for "routing", which should be `route`), list it here and use the **right** form as the key in `words`. The script renames the entry and the article's tokens. Only fix genuine base-form mistakes, not spelling preferences.
   - `drop` (optional, list of lemmas): selected words that, **in this article**, are not English vocabulary to learn — command/program/library/file names, code identifiers, product or brand names, abbreviations used as names (e.g. `bash` used as the shell, `cd`, `pip`, `venv`, `pytest`, `scipy`, `cuda`). A dropped word is neither learned nor marked known. Only drop when it is clearly used as a name or code in every occurrence; if the article also uses it as an ordinary English word (e.g. "a bash" = a party), keep it. Do not put dropped words in `words`.
   - `words`: exactly one key per selected lemma listed in the input, except the ones in `drop`. `sentence` = id of the sentence that best shows the meaning; `sentence_zh` = a natural, faithful Chinese translation of that whole sentence (always fill it for words, phrases and senses).
   - `phrases`: only multi-word units whose meaning is NOT obvious from the individual words, so a learner who knows each word could still misread them:
     - `phrasal_verb`: verb + particle with a non-literal meaning (figure out, roll out, bail on, come up with);
     - `idiom`: idioms and figurative expressions (on the fly, under the hood, a moving target);
     - `slang`: informal/colloquial American usage (hang out, no big deal);
     - `expression`: fixed functional expressions (on demand, in terms of, as opposed to, at scale).
     NEVER include noun compounds or technical terms whose meaning is just the sum of their parts (access control, batch insert, reference count, lock contention, credential rotation) — if the learner knows both words they know the term; explain such terms inside the relevant word's `note` instead. When unsure, leave it out: an empty list is fine. `words` are the lemmas of each word in `text`, in order.
   - `senses`: common words used here in a less common sense. Only genuinely uncommon senses.
   Then run `.venv/Scripts/python -m app.cli import <slug>`. If it prints `ERROR`, fix the JSON and rerun. Mention any warnings in your summary.

4. Run `status` again. If `missing_meanings` is non-empty, write `data/meanings.json` as `[{"id": <id>, "meaning": "...", "note": "...", "sentence_zh": "该条 sentence 的中文翻译"}]` using each item's `sentence` for context, then run `.venv/Scripts/python -m app.cli meanings data/meanings.json`.

5. Reply with a short Chinese summary: which articles were processed, how many words/phrases/senses, and any warnings.
