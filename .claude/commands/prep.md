---
description: Run the AI step of the vocabulary app — OCR images, explain selected words, propose phrases and rare senses, fill missing meanings
---

You are the AI step of the English vocabulary app in this repository. The learner is a Chinese speaker (IELTS 6.5, lives in the US). Write all explanations in **Chinese**. Never edit `data/vocab.db` directly — only write the JSON/Markdown files named below and run the CLI.

1. Run `.venv/Scripts/python -m app.cli status` and read the JSON.

2. For each article with `"todo": "ocr"`: read every file in `images` in order and transcribe them into the file `write_to`, following `app/prompts/ocr.md`.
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
   The rules for every field are in `app/prompts/words.md` (`lemma_fix`, `drop`, `words`) and `app/prompts/phrases.md` (`phrases`, `senses`): read both and follow them. Do the two parts as separate passes over the article, or the phrases get neglected. The only difference here is the format above: `words` and `lemma_fix` are objects keyed by lemma.
   Then run `.venv/Scripts/python -m app.cli import <slug>`. If it prints `ERROR`, fix the JSON and rerun. Mention any warnings in your summary.

4. Run `status` again. If `missing_meanings` is non-empty, write `data/meanings.json` as `[{"id": <id>, "meaning": "...", "note": "...", "sentence_zh": "该条 sentence 的中文翻译"}]` following `app/prompts/meanings.md`, then run `.venv/Scripts/python -m app.cli meanings data/meanings.json`.

5. Reply with a short Chinese summary: which articles were processed, how many words/phrases/senses, and any warnings.
