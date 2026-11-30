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


def test_backup_and_missing_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    from app.articles import ArticleStore
    from app.db import connect
    from app import workflow, vocab
    conn = connect(tmp_path / "data" / "vocab.db")
    vocab.create_entry(conn, "word", "alpha", "new")
    store = ArticleStore(tmp_path / "reading")
    slug = store.create("a.txt", b"Researchers mitigate risk.")
    workflow.ingest(store, conn, slug)
    workflow.submit_selection(store, conn, slug, ["mitigate"], [])
    conn.close()

    dest = tmp_path / "bk" / "sub" / "copy.db"
    assert cli.main(["backup", str(dest)]) == 0
    assert str(dest) in capsys.readouterr().out
    c2 = connect(dest)
    assert c2.execute("SELECT COUNT(*) FROM entries WHERE text='alpha'").fetchone()[0] == 1
    c2.close()

    assert cli.main(["import", slug]) == 1          # prep.json missing
    assert cli.main(["ocr-done", slug]) == 1        # ocr.md missing
    assert "ERROR" in capsys.readouterr().out


def test_backup_without_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    assert cli.main(["backup", str(tmp_path / "x.db")]) == 1
    assert "ERROR: no database at" in capsys.readouterr().out
    assert not (tmp_path / "x.db").exists()
