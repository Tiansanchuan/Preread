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
