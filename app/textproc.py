import re
import threading
from functools import lru_cache

import spacy

ANALYZED_KINDS = {"text", "heading", "caption"}


# One article is parsed at a time, whoever uploads it: parsing peaks near 500 MB on a 1 GB server.
# Never take ArticleStore.lock while holding it: finish_ocr takes the two in the other order.
PARSING = threading.Lock()
_loading = threading.Lock()


@lru_cache(maxsize=1)
def _load_nlp():
    return spacy.load("en_core_web_sm", exclude=["ner"])


def get_nlp():
    with _loading:  # two first calls at once would load the model twice
        return _load_nlp()


# Penn tags whose surface form is inflected (or proper-noun tags, where spaCy keeps the form as-is).
_INFLECTED = {"NNS", "NNPS", "NNP", "VBD", "VBN", "VBG", "VBZ", "JJR", "JJS"}
# Tags for which guessing a base by stripping suffixes is safe (not proper names).
_SUFFIX_OK = {"NNS", "VBD", "VBN", "VBG", "VBZ"}


def _suffix_candidates(f: str) -> list[str]:
    c = []
    if f.endswith("ies"):
        c.append(f[:-3] + "y")
    if f.endswith("es") and f[:-2].endswith(("s", "x", "z", "ch", "sh", "o")):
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


def _most_common_base(f, first, lex, rank):
    """ECDICT sometimes names a rare base for an ambiguous form (routing → rout, not route):
    among the plausible bases, take the most frequent one."""
    if not rank:
        return first
    alts = {first} | {c for c in _suffix_candidates(f) if lex.get(c) == ""}
    if lex.get(f):
        alts.add(lex[f])
    best = min(alts, key=lambda w: rank.get(w) or 10 ** 9)
    # switch only when clearly more common, so close calls (hated: hate / hat) keep the first guess
    return best if (rank.get(best) or 10 ** 9) * 4 <= (rank.get(first) or 10 ** 9) else first


def refine_lemma(form: str, lemma: str, tag: str, lex: dict, rank: dict | None = None) -> str:
    """Correct spaCy's lemma with the dictionary. `lex` maps known words to their base ('' = is a base);
    `rank` maps words to their frequency rank (optional)."""
    f, l = form.lower(), lemma.lower()
    if l != f and l in lex:
        if tag not in _SUFFIX_OK:
            return l
        if rank and lex.get(f) and lex[f] != l and lex[f] in lex:
            # spaCy and the dictionary disagree (hated: spaCy "hat", ECDICT "hate"): take the commoner
            l = min((l, lex[f]), key=lambda w: rank.get(w) or 10 ** 9)
        return _most_common_base(f, l, lex, rank)
    if tag in _INFLECTED or l not in lex:
        if lex.get(f):
            return _most_common_base(f, lex[f], lex, rank) if tag in _SUFFIX_OK else lex[f]
        if l not in lex and tag in _SUFFIX_OK:
            for cand in _suffix_candidates(f):
                if cand in lex:
                    return _most_common_base(f, lex[cand] or cand, lex, rank)
    if l not in lex and l != f and f not in lex:
        return f  # unknown word (e.g. tech jargon): keep the surface form rather than a bad guess
    return l


_EDGE_PUNCT = "()[]{}<>\"'.,;:!?*"
_CODE_CHARS = re.compile(r"[/\\_=@#$%^&|~`]|[A-Za-z0-9]\.[A-Za-z0-9]")
_INNER_CAP = re.compile(r"[a-z][A-Z]")


def _in_code(text, start, end, spans) -> bool:
    """Token is inside inline code, or part of a path / identifier / file name (app/config.py, run_server)."""
    if any(s <= start and end <= e for s, e in spans):
        return True
    a, b = start, end
    while a > 0 and not text[a - 1].isspace():
        a -= 1
    while b < len(text) and not text[b].isspace():
        b += 1
    return bool(_CODE_CHARS.search(text[a:b].strip(_EDGE_PUNCT)))


def analyze(paragraphs, dictionary=None):
    nlp = get_nlp()
    sentences, tokens, raw = [], {}, []
    targets = [p for p in paragraphs if p["kind"] in ANALYZED_KINDS and p["text"].strip()]
    for para, doc in zip(targets, nlp.pipe([p["text"] for p in targets])):
        toks = []
        text = para["text"]
        for sent in doc.sents:
            sid = len(sentences)
            sentences.append({"id": sid, "para": para["id"], "text": sent.text.strip()})
            for t in sent:
                if not t.is_alpha or not t.text.isascii():
                    continue
                if _in_code(para["text"], t.idx, t.idx + len(t.text), para.get("code", [])):
                    continue
                proper = bool(_INNER_CAP.search(t.text)) or (para["kind"] != "heading" and (
                    (t.text[0].isupper() and not t.is_sent_start
                     and any(ch.isalpha() for ch in text[sent.start_char:t.idx]))
                    or (len(t.text) >= 2 and t.text.isupper())))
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
            rank = {w: d["rank"] for w, d in dictionary.lookup_many(lex).items() if d["rank"]}
            for tok, text, tag in raw:
                tok["l"] = refine_lemma(text, tok["l"], tag, lex, rank)
    return sentences, tokens


def build_candidates(paragraphs, tokens, sentences, known, ignore, refs_start, lexicon=None):
    """lexicon: optional {lemma: is_ordinary_word} for lemmas found in the dictionary. Lemmas missing
    from it are treated like names; ordinary words (ranked, written lowercase in the dictionary)
    are never names just because they were capitalized here. Inner capitals (OpenAI) always are."""
    stats = {}
    for p in paragraphs:
        if refs_start is not None and p["id"] >= refs_start:
            continue
        for t in tokens.get(str(p["id"]), []):
            lemma = t["l"]
            if (len(lemma) < 2 or not lemma.isalpha() or not lemma.isascii()
                    or lemma in known or lemma in ignore):
                continue
            s = stats.setdefault(lemma, {"lemma": lemma, "forms": set(), "count": 0,
                                         "sentence": t["n"], "caps": 0, "inner": 0})
            s["forms"].add(p["text"][t["s"]:t["e"]].lower())
            s["count"] += 1
            s["caps"] += t["p"]
            s["inner"] += int(bool(_INNER_CAP.search(p["text"][t["s"]:t["e"]])))
    words, proper = [], []
    for s in stats.values():
        item = {"lemma": s["lemma"], "forms": sorted(s["forms"]), "count": s["count"],
                "sentence": s["sentence"]}
        if lexicon is None:
            name = s["caps"] * 2 > s["count"]
        elif s["lemma"] not in lexicon:
            name = True
        else:
            name = s["inner"] > 0 or (s["caps"] * 2 > s["count"] and not lexicon[s["lemma"]])
        (proper if name else words).append(item)
    return {"words": words, "proper": proper}
