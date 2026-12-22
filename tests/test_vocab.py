from app import vocab


def test_insert_words_and_known(conn):
    vocab.insert_words(conn, [
        {"lemma": "run", "state": "known", "forms": ["ran", "running"], "sentence": "He ran."},
        {"lemma": "mitigate", "state": "new", "forms": ["mitigates"], "sentence": "It mitigates risk."},
    ], source="Paper A")
    assert vocab.known_lemmas(conn) == {"run", "mitigate"}
    m = vocab.find(conn, "word", "mitigate")
    assert m["state"] == "new"
    assert vocab.latest_sentence(conn, m["id"]) == {"sentence": "It mitigates risk.", "source": "Paper A", "translation": ""}
    r = vocab.find(conn, "word", "run")
    assert vocab.latest_sentence(conn, r["id"]) is None
    forms = {x[0] for x in conn.execute("SELECT form FROM forms WHERE entry_id=?", (r["id"],))}
    assert forms == {"ran", "running"}


def test_insert_words_does_not_overwrite(conn):
    vocab.insert_words(conn, [{"lemma": "run", "state": "known", "forms": [], "sentence": ""}], "A")
    vocab.insert_words(conn, [{"lemma": "run", "state": "new", "forms": [], "sentence": "x"}], "B")
    assert vocab.find(conn, "word", "run")["state"] == "known"


def test_set_state_and_meaning(conn):
    i = vocab.create_entry(conn, "word", "novel", "known")
    vocab.set_state(conn, i, "ignored")
    vocab.update_meaning(conn, i, "小说", "n.")
    e = vocab.get_entry(conn, i)
    assert (e["state"], e["meaning"], e["note"]) == ("ignored", "小说", "n.")
    try:
        vocab.set_state(conn, i, "learning")
        assert False, "learning must go through review.start_learning"
    except ValueError:
        pass


def test_phrase_links_words(conn):
    w = vocab.create_entry(conn, "word", "account", "known")
    p = vocab.add_phrase(conn, ["Take", "into", "account"], "new", "考虑")
    assert vocab.get_entry(conn, p)["text"] == "take into account"
    assert [x["id"] for x in vocab.phrases_of_word(conn, w)] == [p]
    assert [x["id"] for x in vocab.active_phrases(conn)] == [p]
    assert vocab.add_phrase(conn, ["take", "into", "account"], "new") == p


def test_senses(conn):
    s1 = vocab.add_sense(conn, "novel", "new", "新颖的")
    s2 = vocab.add_sense(conn, "novel", "new", "长篇的")
    parent = vocab.find(conn, "word", "novel")
    assert parent["state"] == "known"
    assert [s["id"] for s in vocab.senses_of(conn, parent["id"])] == [s1, s2]
    assert vocab.display_text(conn, vocab.get_entry(conn, s1)) == "novel"


def test_delete_entry_cleans_up(conn):
    w = vocab.create_entry(conn, "word", "account", "known")
    p = vocab.add_phrase(conn, ["account", "for"], "new")
    s = vocab.add_sense(conn, "account", "new", "账户")
    vocab.add_occurrence(conn, w, "A", "sent")
    vocab.delete_entry(conn, w)
    assert vocab.get_entry(conn, w) is None
    assert vocab.get_entry(conn, s) is None
    assert vocab.get_entry(conn, p) is not None
    assert conn.execute("SELECT COUNT(*) FROM entry_words").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM occurrences").fetchone()[0] == 0


def test_search_stats_missing(conn):
    vocab.create_entry(conn, "word", "apple", "known")
    vocab.create_entry(conn, "word", "apply", "new")
    b = vocab.create_entry(conn, "word", "banana", "new", meaning="香蕉")
    assert {e["text"] for e in vocab.search(conn, q="app")} == {"apple", "apply"}
    assert [e["text"] for e in vocab.search(conn, state="new", q="ban")] == ["banana"]
    assert vocab.stats(conn) == {"word": {"known": 1, "new": 2}}
    missing = vocab.missing_meanings(conn)
    assert [m["text"] for m in missing] == ["apply"]
    assert b not in [m["id"] for m in missing]


def test_add_sense_after_delete(conn):
    s1 = vocab.add_sense(conn, "novel", "new", "新颖的")
    s2 = vocab.add_sense(conn, "novel", "new", "长篇的")
    vocab.delete_entry(conn, s1)
    s3 = vocab.add_sense(conn, "novel", "new", "第三")
    assert s3 != s2
    e = vocab.get_entry(conn, s3)
    assert e["text"] == "novel#3"
    assert e["meaning"] == "第三"


def test_similar_phrases(conn):
    from app import vocab
    team = vocab.add_phrase(conn, "put together a team".split(), "new")
    grant = vocab.add_phrase(conn, "take someone for grant".split(), "new")
    vocab.add_phrase(conn, "give up".split(), "new")
    ids = lambda words, **kw: [p["id"] for p in vocab.similar_phrases(conn, words.split(), **kw)]
    assert ids("put together") == [team]
    assert ids("put together a great team") == []  # words in between don't count
    assert ids("take for grant") == [grant]
    assert ids("give it up") == []
    assert ids("put together a team", exclude={team}) == []
    assert ids("put up") == []
