from functools import lru_cache

import spacy

ANALYZED_KINDS = {"text", "heading", "caption"}


@lru_cache(maxsize=1)
def get_nlp():
    return spacy.load("en_core_web_sm", exclude=["ner"])


def analyze(paragraphs):
    nlp = get_nlp()
    sentences, tokens = [], {}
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
                toks.append({"s": t.idx, "e": t.idx + len(t.text), "l": t.lemma_.lower(),
                             "n": sid, "p": int(proper)})
        tokens[str(para["id"])] = toks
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
