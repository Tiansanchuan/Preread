import json

from app import cli


def test_status_and_import(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    from app.articles import ArticleStore
    from app.db import connect
    from app import workflow
    store = ArticleStore(tmp_path / "reading")
    conn = connect(tmp_path / "data" / "vocab.db")
    slug = store.create("a.txt", b"Researchers mitigate risk.")
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["mitigate"], [])
    conn.close()

    assert cli.main(["status"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["articles"][0]["todo"] == "prep"

    (store.path(slug) / "prep.json").write_text('{"words": {"mitigate": {"meaning": "缓解"}}}', encoding="utf-8")
    assert cli.main(["import", slug]) == 0
    assert store.meta(slug)["stage"] == "study"

    (store.path(slug) / "prep.json").write_text("not json", encoding="utf-8")
    assert cli.main(["import", slug]) == 1

    mfile = tmp_path / "m.json"
    mfile.write_text("[]", encoding="utf-8")
    assert cli.main(["meanings", str(mfile)]) == 0
    assert not mfile.exists()
