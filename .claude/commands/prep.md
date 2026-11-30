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
     "words": {"<lemma>": {"meaning": "本文语境下的中文意思（≤30字）", "note": "词根词缀/记忆提示/用法（≤40字，可为空）", "sentence": 12}},
     "phrases": [{"text": "take into account", "words": ["take", "into", "account"], "kind": "phrasal_verb|idiom|slang|collocation", "meaning": "...", "note": "...", "sentence": 30}],
     "senses": [{"word": "novel", "meaning": "新颖的", "note": "熟义'小说'，此处作形容词", "sentence": 5}]
   }
   ```
   - `words`: exactly one key per selected lemma listed in the input. `sentence` = id of the sentence that best shows the meaning.
   - `phrases`: phrasal verbs, idioms, slang and fixed collocations in the text that an IELTS 6.5 learner may not know (American colloquial expressions especially). Skip trivial ones. `words` are the lemmas of each word in `text`, in order.
   - `senses`: common words used here in a less common sense. Only genuinely uncommon senses.
   Then run `.venv/Scripts/python -m app.cli import <slug>`. If it prints `ERROR`, fix the JSON and rerun. Mention any warnings in your summary.

4. Run `status` again. If `missing_meanings` is non-empty, write `data/meanings.json` as `[{"id": <id>, "meaning": "...", "note": "..."}]` using each item's `sentence` for context, then run `.venv/Scripts/python -m app.cli meanings data/meanings.json`.

5. Reply with a short Chinese summary: which articles were processed, how many words/phrases/senses, and any warnings.
