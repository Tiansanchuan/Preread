Explain the selected words of this article. They may be only some of the words the learner selected; explain just the ones listed.

`meaning`: the sense in this context, at most 30 characters. `note`: word roots, a memory hint or usage, at most 40 characters, may be empty; say something the meaning does not already say. `sentence`: the id of the sentence that best shows the meaning. `sentence_zh`: a natural, faithful Chinese translation of that whole sentence (always fill it).

`lemma_fix`: when a selected lemma is a wrong base of the word in the text (e.g. `rout` for "routing", which should be `route`), list it here and use the **right** form in `words`. The script renames the entry and the article's tokens. Only fix genuine base-form mistakes, not spelling preferences.

`drop`: selected words that, **in this article**, are not English vocabulary to learn — command/program/library/file names, code identifiers, product or brand names, abbreviations used as names (e.g. `bash` used as the shell, `cd`, `pip`, `venv`, `pytest`, `scipy`, `cuda`). A dropped word is neither learned nor marked known. Only drop when it is clearly used as a name or code in every occurrence; if it is also an ordinary English word with the same meaning (e.g. a component called Transcriber), or the article also uses it as one, keep it. Do not put dropped words in `words`.

`words`: exactly one item per selected lemma listed in the input, except the ones in `drop`.
