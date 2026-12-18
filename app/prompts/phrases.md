Find the places in this article where the learner knows every word and would still misread the text. Go through the article sentence by sentence and check every verb + particle, every fixed expression, and every common word.

`phrases`: multi-word units whose meaning is NOT obvious from the individual words.
- `phrasal_verb`: verb + particle with a non-literal meaning (figure out, roll out, bail on, come up with);
- `idiom`: idioms and figurative expressions (on the fly, under the hood, a moving target);
- `slang`: informal/colloquial American usage (hang out, no big deal);
- `expression`: fixed functional expressions (on demand, in terms of, as opposed to, at scale).

NEVER include noun compounds or technical terms whose meaning is just the sum of their parts (access control, batch insert, reference count, lock contention), and never a single word. `text` is the base form (fall back, not falling back); `words` are the lemmas of each word in `text`, in order.

`senses`: common, everyday words used here in a sense other than the one a learner knows first (novel = 新颖的, not 小说; a software build; a mirror site; a cap on spending). Technical senses of everyday words count. Leave out the basic terms of computing (commit, clone, thread, string, frame, root directory, run or launch a program). Leave out words used in their ordinary sense and words that are rare in every sense. `word` is the lemma. Say in `note` what the familiar sense is.

Report each item once, with the sentence that shows it best. Most articles of this kind contain several of each, but never pad the list: an item belongs only if a learner could really misread it.

`meaning`: the sense in this context, at most 30 characters. `note`: a memory hint or usage, at most 40 characters, may be empty. `sentence`: the sentence id. `sentence_zh`: a natural, faithful Chinese translation of that whole sentence (always fill it).
