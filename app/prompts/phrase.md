The learner is reading an article and selected some words under `## Selected`, in the text under `## Sentence`, to learn them as one phrase. The selection is often inexact: a word is missing at either end, or there is one too many. Find the complete phrase the learner means and explain it. The context before and after the sentence is there only so that you understand it.

The phrase is the smallest fixed unit of the sentence (phrasal verb, idiom, slang, fixed expression) that covers what was selected: selected "chips are" in "the chips are down" is the chips are down; "bailed on us" is bail on. Its words may be apart in the sentence (figure it out is figure out). When the selection belongs to no fixed unit, keep the selected words themselves. Always at least two words, all of them in the sentence.

`text`: the base form (fall back, not falling back; the chips are down). `words`: the lemma of each word in `text`, in order. `kind`: `phrasal_verb`, `idiom`, `slang`, or `expression` for anything else.

`meaning`: the sense in this sentence, in Chinese, at most 30 characters. `note`: a memory hint or usage, at most 40 characters; "" when it would add nothing. `sentence_zh`: a natural, faithful Chinese translation of the whole sentence (always fill it).

`## Already saved`, if present: what the learner has saved, each with an id and its meaning. When the phrase is one of them with the same meaning, even if it is written a little differently, set `saved` to that id; otherwise set it to 0.
