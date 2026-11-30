from app.dictionary import Dictionary, build
from app.textproc import analyze

CSV = """word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio
schema,,,n. 模式,,,,,0,0,s:schemata,,
schemas,,,,,,,,0,0,0:schema/1:s,,
architect,,,n. 建筑师,,,,,0,0,s:architects,,
system,,,n. 系统,,,,,0,0,s:systems,,
systems,,,,,,,,0,0,0:system/1:s,,
left,,,adj. 左边的,,,,,0,0,0:leave/1:dp,,
leave,,,v. 离开,,,,,0,0,p:left,,
engineer,,,n. 工程师,,,,,0,0,,,
early,,,adv. 早,,,,,0,0,,,
redi,,,,,,,,0,0,,,
"""


def _lex(tmp_path):
    csv_path = tmp_path / "e.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    build(csv_path, tmp_path / "e.db")
    return Dictionary(tmp_path / "e.db")


def _lemmas(text, dictionary):
    para = {"id": 0, "kind": "text", "text": text, "page": None, "image": None}
    _, tokens = analyze([para], dictionary)
    return {text[t["s"]:t["e"]]: t["l"] for t in tokens["0"]}


def test_bases_from_exchange(tmp_path):
    d = _lex(tmp_path)
    assert d.bases(["schemas", "schema", "nope"]) == {"schemas": "schema", "schema": ""}


def test_dictionary_fixes_bad_spacy_lemmas(tmp_path):
    d = _lex(tmp_path)
    got = _lemmas("Our Systems use Schemas that were architected by engineers who left early.", d)
    assert got["architected"] == "architect"   # spaCy guesses "architecte"
    assert got["Schemas"] == "schema"          # proper-noun tag keeps the plural
    assert got["Systems"] == "system"
    assert got["left"] == "leave"


def test_left_adjective_stays_and_no_suffix_guess_on_names(tmp_path):
    d = _lex(tmp_path)
    got = _lemmas("Turn to the left side. We deploy Redis daily.", d)
    assert got["left"] == "left"
    assert got["Redis"] == "redis"


def test_without_dictionary_falls_back_to_spacy():
    para = {"id": 0, "kind": "text", "text": "They were architected.", "page": None, "image": None}
    _, tokens = analyze([para])
    assert [t["l"] for t in tokens["0"]][-1] == "architecte"


def test_unknown_word_keeps_surface_form(tmp_path):
    d = _lex(tmp_path)
    got = _lemmas("Engineers refactored it early.", d)
    assert got["refactored"] == "refactored"   # spaCy guesses "refactore"


def test_ambiguous_base_prefers_more_common_word():
    from app.textproc import refine_lemma
    lex = {"routing": "rout", "routed": "rout", "rout": "", "route": "", "hoping": "hope", "hope": "",
           "hop": "", "hopping": "hop", "dying": "die", "die": "", "dye": ""}
    rank = {"route": 2400, "rout": 30000, "hope": 300, "hop": 9000, "die": 500, "dye": 15000}
    assert refine_lemma("routing", "route", "VBG", lex, rank) == "route"
    assert refine_lemma("routing", "routing", "VBG", lex, rank) == "route"
    assert refine_lemma("routed", "routed", "VBN", lex, rank) == "route"
    assert refine_lemma("hoping", "hop", "VBG", lex, rank) == "hope"   # spaCy really says "hop"
    assert refine_lemma("hopping", "hopping", "VBG", lex, rank) == "hop"
    assert refine_lemma("dying", "dying", "VBG", lex, rank) == "die"


def test_close_calls_and_es_plurals_keep_the_first_guess():
    from app.textproc import refine_lemma
    lex = {"hated": "hate", "hate": "", "hat": "", "notes": "note", "note": "", "not": "", "boxes": "box", "box": ""}
    rank = {"hate": 1500, "hat": 2000, "note": 700, "not": 30, "box": 1200}
    assert refine_lemma("hated", "hate", "VBD", lex, rank) == "hate"
    assert refine_lemma("notes", "note", "NNS", lex, rank) == "note"
    assert refine_lemma("boxes", "box", "NNS", lex, rank) == "box"


def test_spacy_and_dictionary_disagree_take_the_commoner():
    from app.textproc import refine_lemma
    lex = {"hated": "hate", "hate": "", "hat": ""}
    assert refine_lemma("hated", "hat", "VBD", lex, {"hate": 1500, "hat": 2000}) == "hate"
