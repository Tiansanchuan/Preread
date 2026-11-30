from app import judgments, vocab
from app.db import _migrate
from tests.conftest import make_dict


def test_record_upserts_latest(conn):
    judgments.record(conn, [("Mitigate", False), ("run", True)], "select")
    judgments.record(conn, [("mitigate", True)], "read")
    assert judgments.all(conn) == {"mitigate": 1, "run": 1}
    assert judgments.count(conn) == 2
    src = conn.execute("SELECT source FROM judgments WHERE lemma='mitigate'").fetchone()[0]
    assert src == "read"


def test_migration_backfills_from_entries(conn):
    vocab.create_entry(conn, "word", "easy", "known")
    grad = vocab.create_entry(conn, "word", "graduated", "known")
    vocab.create_entry(conn, "word", "fresh", "new")
    vocab.create_entry(conn, "word", "smith", "ignored")
    vocab.create_entry(conn, "phrase", "take off", "learning")
    conn.execute("INSERT INTO review_log(entry_id,rating,kind,reviewed_at) VALUES (?,3,'study','x')", (grad,))
    conn.execute("DELETE FROM judgments")
    conn.execute("PRAGMA user_version=0")
    _migrate(conn)
    assert judgments.all(conn) == {"easy": 1, "graduated": 0, "fresh": 0}
    _migrate(conn)  # idempotent once user_version is set
    assert judgments.count(conn) == 3


def test_model_uses_dictionary_ranks(conn, tmp_path):
    ranks = {f"w{i}": i * 100 for i in range(1, 300)}  # w1..w299, ranks 100..29900
    d = make_dict(tmp_path, ranks)
    default_mid = judgments.model(conn, d).midpoint()
    judgments.record(conn, [(w, r <= 15000) for w, r in ranks.items()], "calibrate")
    judgments.record(conn, [("unranked", True)], "calibrate")
    mid = judgments.model(conn, d).midpoint()
    assert 4500 < default_mid < 5500
    assert 11000 < mid < 20000
