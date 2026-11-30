from app.textproc import analyze, build_candidates

PARAS = [
    {"id": 0, "kind": "heading", "text": "Deep Learning Models", "page": None, "image": None},
    {"id": 1, "kind": "text", "text": "The mice ran quickly. Then Smith studied NASA data.", "page": None, "image": None},
    {"id": 2, "kind": "figure", "text": "", "page": 1, "image": "x.png"},
    {"id": 3, "kind": "text", "text": "Smith J. Running mice.", "page": None, "image": None},
]


def test_analyze():
    sentences, tokens = analyze(PARAS)
    assert [s["para"] for s in sentences][:1] == [0]
    assert "2" not in tokens
    t1 = tokens["1"]
    lemmas = [t["l"] for t in t1]
    assert lemmas[:3] == ["the", "mouse", "run"]
    assert "study" in lemmas
    text = PARAS[1]["text"]
    mice = t1[1]
    assert text[mice["s"]:mice["e"]] == "mice"
    proper = {PARAS[1]["text"][t["s"]:t["e"]] for t in t1 if t["p"]}
    assert proper == {"Smith", "NASA"}
    assert all(t["p"] == 0 for t in tokens["0"])
    assert len({t["n"] for t in t1}) == 2


def test_build_candidates():
    sentences, tokens = analyze(PARAS)
    c = build_candidates(PARAS, tokens, sentences, known={"the", "then"}, ignore={"data"}, refs_start=3)
    words = {w["lemma"]: w for w in c["words"]}
    assert "the" not in words and "data" not in words
    assert words["mouse"]["forms"] == ["mice"] and words["mouse"]["count"] == 1
    assert {p["lemma"] for p in c["proper"]} == {"smith", "nasa"}
    assert "deep" in words  # heading words are never proper
