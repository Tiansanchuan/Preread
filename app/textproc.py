from functools import lru_cache

import spacy

ANALYZED_KINDS = {"text", "heading", "caption"}


@lru_cache(maxsize=1)
def get_nlp():
    return spacy.load("en_core_web_sm", exclude=["ner"])


# Penn tags whose surface form is inflected (or proper-noun tags, where spaCy keeps the form as-is).
_INFLECTED = {"NNS", "NNPS", "NNP", "VBD", "VBN", "VBG", "VBZ", "JJR", "JJS"}
# Tags for which guessing a base by stripping suffixes is safe (not proper names).
_SUFFIX_OK = {"NNS", "VBD", "VBN", "VBG", "VBZ"}


def _suffix_candidates(f: str) -> list[str]:
    c = []
    if f.endswith("ies"):
        c.append(f[:-3] + "y")
    if f.endswith("es"):
        c.append(f[:-2])
    if f.endswith("s") and not f.endswith("ss"):
        c.append(f[:-1])
    if f.endswith("ied"):
        c.append(f[:-3] + "y")
    if f.endswith("ed"):
        c += [f[:-2], f[:-1]]
        if len(f) > 4 and f[-3] == f[-4]:
            c.append(f[:-3])
    if f.endswith("ing"):
        c += [f[:-3], f[:-3] + "e"]
        if len(f) > 5 and f[-4] == f[-5]:
            c.append(f[:-4])
    return [x for x in c if len(x) >= 3]


def refine_lemma(form: str, lemma: str, tag: str, lex: dict) -> str:
    """Correct spaCy's lemma with the dictionary. `lex` maps known words to their base ('' = is a base)."""
    f, l = form.lower(), lemma.lower()
    if l != f and l in lex:
        return l
    if tag in _INFLECTED or l not in lex:
        if lex.get(f):
            return lex[f]
        if l not in lex and tag in _SUFFIX_OK:
            for cand in _suffix_candidates(f):
                if cand in lex:
                    return lex[cand] or cand
    if l not in lex and l != f and f not in lex:
        return f  # unknown word (e.g. tech jargon): keep the surface form rather than a bad guess
    return l


def analyze(paragraphs, dictionary=None):
    nlp = get_nlp()
    sentences, tokens, raw = [], {}, []
    targets = [p for p in paragraphs if p["kind"] in ANALYZED_KINDS and p["text"].strip()]
    for para, doc in zip(targets, nlp.pipe([p["text"] for p in targets])):
        toks = []
        for sent in doc.sents:
            sid = len(sentences)
            sentences.append({"id": sid, "para": para["id"], "text": sent.text.strip()})
            for t in sent:
                if not t.is_alpha:
                    continue
                proper = para["kind"] != "heading" and (
                    (t.text[0].isupper() and not t.is_sent_start)
                    or (len(t.text) >= 2 and t.text.isupper()))
                tok = {"s": t.idx, "e": t.idx + len(t.text), "l": t.lemma_.lower(),
                       "n": sid, "p": int(proper)}
                toks.append(tok)
                raw.append((tok, t.text, t.tag_))
        tokens[str(para["id"])] = toks
    if dictionary is not None and raw:
        words = set()
        for tok, text, _ in raw:
            f = text.lower()
            words |= {f, tok["l"], *_suffix_candidates(f)}
        lex = dictionary.bases(words)
        if lex:
            for tok, text, tag in raw:
                tok["l"] = refine_lemma(text, tok["l"], tag, lex)
    return sentences, tokens


def build_candidates(paragraphs, tokens, sentences, known, ignore, refs_start):
    stats = {}
    for p in paragraphs:
        if refs_start is not None and p["id"] >= refs_start:
            continue
        for t in tokens.get(str(p["id"]), []):
            lemma = t["l"]
            if len(lemma) < 2 or not lemma.isalpha() or lemma in known or lemma in ignore:
                continue
            s = stats.setdefault(lemma, {"lemma": lemma, "forms": set(), "count": 0,
                                         "sentence": t["n"], "proper": True})
            s["forms"].add(p["text"][t["s"]:t["e"]].lower())
            s["count"] += 1
            if not t["p"]:
                s["proper"] = False
    words, proper = [], []
    for s in stats.values():
        item = {"lemma": s["lemma"], "forms": sorted(s["forms"]), "count": s["count"],
                "sentence": s["sentence"]}
        (proper if s["proper"] else words).append(item)
    return {"words": words, "proper": proper}
