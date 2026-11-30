import pytest

from app.db import connect


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()


from app.articles import ArticleStore


@pytest.fixture
def store(tmp_path):
    return ArticleStore(tmp_path / "reading")


from app.dictionary import Dictionary, build


def make_dict(tmp_path, ranks, bases=None, name="ecdict"):
    """Build a tiny real ECDICT db: ranks = {word: frq}, bases = {inflected: base}."""
    bases = bases or {}
    lines = ["word,phonetic,definition,translation,pos,collins,oxford,tag,bnc,frq,exchange,detail,audio"]
    for w, r in {**ranks, **{k: 0 for k in bases if k not in ranks}}.items():
        exch = f"0:{bases[w]}" if w in bases else ""
        lines.append(f"{w},,,{w}的释义,,,,,0,{r},{exch},,")
    csv_path = tmp_path / f"{name}.csv"
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    build(csv_path, tmp_path / f"{name}.db")
    return Dictionary(tmp_path / f"{name}.db")
