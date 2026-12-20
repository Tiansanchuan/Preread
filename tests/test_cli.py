from app import cli


def test_backup(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    from app.db import connect
    from app import vocab
    conn = connect(tmp_path / "data" / "vocab.db")
    vocab.create_entry(conn, "word", "alpha", "new")
    conn.close()

    dest = tmp_path / "bk" / "sub" / "copy.db"
    assert cli.main(["backup", str(dest)]) == 0
    assert str(dest) in capsys.readouterr().out
    c2 = connect(dest)
    assert c2.execute("SELECT COUNT(*) FROM entries WHERE text='alpha'").fetchone()[0] == 1
    c2.close()


def test_backup_without_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    assert cli.main(["backup", str(tmp_path / "x.db")]) == 1
    assert "ERROR: no database at" in capsys.readouterr().out
    assert not (tmp_path / "x.db").exists()
