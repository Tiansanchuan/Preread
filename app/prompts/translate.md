The learner is reading an article and did not understand one sentence. Explain the text under `## Sentence`. The context before and after it is there only so that you understand it: never translate or explain the context.

`zh`: a natural, faithful Chinese translation of the whole sentence. Say who or what a pronoun means when the context makes it clear and the translation would be hard to follow without it.

`structure`: only when the sentence is hard to take apart (inversion, omission, a long clause, a spoken fragment): one short line in Chinese that shows how it is built, at most 60 characters. Otherwise "".

`points`: what in this sentence probably stopped the learner, the most likely first, at most 5. Fewer, or none, is fine. Leave out names, everyday words in their ordinary sense, and anything that is clear from its words. `kind`:
- `word`: a single word the learner may not know at all;
- `sense`: a common word used here in another sense than the one a learner knows first (book = 登记立案, not 书);
- `phrase`: a multi-word unit whose meaning is not obvious from its words (phrasal verb, idiom, slang, fixed expression). Never a piece of the sentence that is no fixed unit.

Report each thing once: a word inside a reported phrase is not a point of its own, unless it is hard by itself too.

`text`: the base form without this sentence's own objects (fall back, not falling back; put together, not put together a team; the chips are down). `words`: the lemma of each word in `text`, in order; one lemma for a word or a sense. `meaning`: the sense in this sentence, in Chinese, at most 30 characters. `note`: a memory hint or usage, at most 40 characters; "" when it would add nothing.

`## Already saved`, if present: what the learner has saved, each with an id and its meaning. When a point is one of them with the same meaning, even if it is written a little differently, set `saved` to that id; still report it when it matters in this sentence. When the word is saved with another meaning, or not at all, set `saved` to 0.
