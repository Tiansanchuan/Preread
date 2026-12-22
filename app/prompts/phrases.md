Find the places in this article where the learner knows every word and would still misread the text. Go through the article sentence by sentence and check every verb + particle, every fixed expression, and every common word. Then report only the ones this learner is most likely to misread.

The input says how many phrases and how many senses you may report. Look for both kinds with the same care: senses are easy to overlook, because the word itself is familiar. The numbers are limits, not targets: report fewer, or none, when fewer are worth learning. `rank`: 1 for the item most likely to be misread, 2 for the next, and so on, counted across `phrases` and `senses` together.

The learner has lived in the US for years and reads well, but misses idiomatic American usage. Worth reporting: the literal reading is wrong and the context does not give the meaning away (root for, pull through, go south, a heavy hitter, to flake on someone). Not worth reporting:
- everyday expressions such a learner already knows (come on, find out, at once, from now on, in case, guess what, pretty much);
- anything that is clear from its words (do harm, come in peace, whose side are you on);
- a piece of a sentence that is no fixed unit (low six figures, be doing).

`phrases`: multi-word units whose meaning is NOT obvious from the individual words.
- `phrasal_verb`: verb + particle with a non-literal meaning (bail on, pull off);
- `idiom`: idioms and figurative expressions (under the hood, a moving target);
- `slang`: informal/colloquial American usage (take a hike);
- `expression`: fixed functional expressions (as such, at scale).

NEVER include noun compounds or technical terms whose meaning is just the sum of their parts (access control, batch insert, reference count, lock contention), and never a single word (that is a sense). `text` is the base form without this sentence's own objects (fall back, not falling back; put together, not put together a team); `words` are the lemmas of each word in `text`, in order.

`senses`: common, everyday words used here in a sense other than the one a learner knows first (novel = 新颖的, not 小说; a software build; a mirror site; a cap on spending). Technical senses of everyday words count. Leave out the basic terms of computing (commit, clone, thread, string, frame, root directory, run or launch a program). Leave out words used in their ordinary sense and words that are rare in every sense. `word` is the lemma. Say in `note` what the familiar sense is.

`## Already saved`, if present: phrases and senses the learner has, with their meanings. Never report them again; another sense of the same word is fine.

`## Context`, if present: the text just before this part of the article. Use it only to understand the sentences, and report nothing from it.

Report each item once, with the sentence that shows it best.

`meaning`: the sense in this context, at most 30 characters. `note`: a memory hint or usage, at most 40 characters; leave it empty when it would add nothing. `sentence`: the sentence id. `sentence_zh`: a natural, faithful Chinese translation of that whole sentence (always fill it).
