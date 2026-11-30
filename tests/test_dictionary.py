from app.dictionary import Dictionary, build

CSV = '''word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio
mitigate,'mitigeit,,"vt. 减轻\\nvt. 缓和",,,,cet6 ielts gre,8000,7500,,,
Apple,'æpl,,n. 苹果,,,,zk gk,1500,0,,,
'''


def test_build_and_lookup(tmp_path):
    csv_path = tmp_path / "e.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    assert build(csv_path, tmp_path / "e.db") == 2
    d = Dictionary(tmp_path / "e.db")
    m = d.lookup("Mitigate")
    assert m["translation"] == "vt. 减轻\nvt. 缓和"
    assert m["tags"] == ["六级", "雅思", "GRE"]
    assert m["rank"] == 7500
    assert d.lookup("apple")["rank"] == 1500
    assert set(d.lookup_many(["apple", "nope"])) == {"apple"}


def test_missing_db(tmp_path):
    d = Dictionary(tmp_path / "none.db")
    assert d.lookup("x") is None and d.lookup_many(["x"]) == {}
