import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.server import create_app


def client(tmp_path):
    return TestClient(create_app(Settings(root=tmp_path)))


def test_full_flow(tmp_path):
    c = client(tmp_path)
    assert c.get("/").status_code == 200
    r = c.post("/api/articles", files={"file": ("a.txt", b"We mitigate the novel risk. They figure it out.", "text/plain")})
    assert r.status_code == 200, r.text
    slug = r.json()["slug"]
    assert r.json()["stage"] == "select"
    assert c.post("/api/articles", files={"file": ("a.exe", b"x")}).status_code == 400

    cands = c.get(f"/api/articles/{slug}/candidates").json()
    assert "mitigate" in {w["lemma"] for w in cands["words"]}
    assert c.post(f"/api/articles/{slug}/selection", json={"selected": ["mitigate"], "proper_selected": []}).status_code == 200

    (tmp_path / "reading" / slug / "prep.json").write_text(json.dumps({
        "words": {"mitigate": {"meaning": "缓解", "sentence": 0}},
        "phrases": [{"text": "figure out", "words": ["figure", "out"], "meaning": "弄明白", "sentence": 1}]}),
        encoding="utf-8")
    from app import workflow
    from app.articles import ArticleStore
    from app.db import connect
    workflow.import_prep(ArticleStore(tmp_path / "reading"), connect(tmp_path / "data" / "vocab.db"), slug)

    study = c.get(f"/api/articles/{slug}/study").json()
    wid = study["words"][0]["id"]
    assert c.post(f"/api/entries/{wid}/study").json()["state"] == "learning"
    assert study["phrases"][0]["state"] == "new"

    read = c.get(f"/api/articles/{slug}/read").json()
    assert read["states"]["mitigate"]["state"] == "learning"
    assert c.post(f"/api/articles/{slug}/mark", json={"lemma": "risk", "sentence": 0, "action": "unknown"}).status_code == 200
    assert c.post(f"/api/articles/{slug}/clicked", json={"entry_ids": [wid]}).status_code == 200
    assert c.post(f"/api/articles/{slug}/done").json() == {"reviewed": 0, "to_explain": 0}
    assert c.get("/api/dict/mitigate").json()["entry"]["id"] == wid

    v = c.get("/api/vocab", params={"state": "learning"}).json()
    assert {e["display"] for e in v["items"]} >= {"mitigate", "risk"}
    assert c.post(f"/api/entries/{wid}/state", json={"state": "known"}).status_code == 200
    assert c.post(f"/api/entries/{wid}/meaning", json={"meaning": "减轻", "note": ""}).status_code == 200
    assert {e["display"] for e in c.get("/api/review/due").json()["cards"]} == {"risk", "figure out"}  # added today, due today
    assert c.post(f"/api/review/{wid}", json={"rating": 3}).status_code == 400
    assert c.delete(f"/api/entries/{wid}").status_code == 200

    assert c.get(f"/api/articles/{slug}/file/../../data/vocab.db").status_code in (400, 404)
    assert c.delete(f"/api/articles/{slug}").status_code == 200
    assert c.get("/api/articles").json() == []


def test_delete_conflict_and_selection_guard(tmp_path, monkeypatch):
    c = client(tmp_path)
    slug = c.post("/api/articles", files={"file": ("a.txt", b"We mitigate the novel risk.", "text/plain")}).json()["slug"]
    assert c.post(f"/api/articles/{slug}/selection", json={"selected": [], "proper_selected": []}).status_code == 200
    assert c.post(f"/api/articles/{slug}/selection", json={"selected": [], "proper_selected": []}).status_code == 400
    import os
    monkeypatch.setattr(os, "rename", lambda *a, **k: (_ for _ in ()).throw(PermissionError("busy")))
    r = c.delete(f"/api/articles/{slug}")
    assert r.status_code == 409 and "删除失败" in r.json()["detail"]


def test_selection_shown_and_judgments(tmp_path):
    from app import judgments
    from app.db import connect
    c = client(tmp_path)
    slug = c.post("/api/articles", files={"file": ("a.txt", b"We mitigate the novel risk.", "text/plain")}).json()["slug"]
    cands = c.get(f"/api/articles/{slug}/candidates").json()
    assert {"words", "hidden", "proper", "model"} <= set(cands)
    r = c.post(f"/api/articles/{slug}/selection",
               json={"selected": ["mitigate"], "proper_selected": [], "shown": ["mitigate", "novel"]})
    assert r.status_code == 200
    conn = connect(tmp_path / "data" / "vocab.db")
    assert judgments.all(conn) == {"mitigate": 0, "novel": 1}
    risk = conn.execute("SELECT 1 FROM entries WHERE text='risk'").fetchone()
    assert risk is None
    nid = conn.execute("SELECT id FROM entries WHERE text='novel'").fetchone()[0]
    assert c.post(f"/api/entries/{nid}/state", json={"state": "learning"}).status_code == 200
    assert judgments.all(conn)["novel"] == 0
    conn.close()


def test_calibrate_endpoints(tmp_path):
    from tests.conftest import make_dict
    (tmp_path / "data").mkdir()
    make_dict(tmp_path / "data", {"apple": 500, "dwell": 5000, "hubris": 9000})
    c = client(tmp_path)
    assert c.get("/calibrate").status_code == 200
    first = c.get("/api/calibrate/next").json()
    assert first["word"]["word"] in {"apple", "dwell", "hubris"} and first["summary"]["n"] == 0
    r = c.post("/api/calibrate/answer", json={"word": first["word"]["word"], "known": True}).json()
    assert r["summary"]["n"] == 1 and r["word"]["word"] != first["word"]["word"]


def test_study_known_and_drop_endpoints(tmp_path):
    c = client(tmp_path)
    slug = c.post("/api/articles", files={"file": ("a.txt", b"We mitigate the novel risk.", "text/plain")}).json()["slug"]
    c.post(f"/api/articles/{slug}/selection", json={"selected": ["mitigate", "novel"], "proper_selected": []})
    (tmp_path / "reading" / slug / "prep.json").write_text(json.dumps({
        "words": {"mitigate": {"meaning": "缓解"}, "novel": {"meaning": "新颖的"}}}), encoding="utf-8")
    from app import workflow
    from app.articles import ArticleStore
    from app.db import connect
    store, conn = ArticleStore(tmp_path / "reading"), connect(tmp_path / "data" / "vocab.db")
    workflow.import_prep(store, conn, slug)
    words = {w["text"]: w for w in c.get(f"/api/articles/{slug}/study").json()["words"]}
    assert c.post(f"/api/entries/{words['novel']['id']}/state", json={"state": "known"}).status_code == 200
    workflow.drop_word(store, conn, slug, "mitigate")
    study = c.get(f"/api/articles/{slug}/study").json()
    assert [w["text"] for w in study["words"]] == ["novel"] and study["words"][0]["state"] == "known"
    assert [w["text"] for w in study["dropped"]] == ["mitigate"]
    assert c.post(f"/api/articles/{slug}/drop/mitigate/undo").json() == {"created": True}
    assert c.post(f"/api/articles/{slug}/drop/mitigate").status_code == 200
    assert c.post(f"/api/articles/{slug}/drop/mitigate").status_code == 400
    assert c.post(f"/api/articles/{slug}/drop/mitigate/undo").status_code == 200
    assert c.post(f"/api/articles/{slug}/drop/zzz/undo").status_code == 400


def test_ignored_word_is_never_annotated_or_reviewed(tmp_path):
    from contextlib import closing
    from app import judgments, vocab
    from app.db import connect
    settings = Settings(root=tmp_path)
    c = TestClient(create_app(settings))

    def upload(text):
        return c.post("/api/articles", files={"file": ("a.txt", text, "text/plain")}).json()["slug"]
    first = upload(b"We mitigate the risk.")
    c.post(f"/api/articles/{first}/selection", json={"selected": ["mitigate"]})
    with closing(connect(settings.db_path)) as conn:
        wid, before = vocab.find(conn, "word", "mitigate")["id"], judgments.all(conn)
    assert c.post(f"/api/entries/{wid}/state", json={"state": "ignored"}).json()["state"] == "ignored"
    with closing(connect(settings.db_path)) as conn:
        assert judgments.all(conn) == before

    second = upload(b"They mitigate the damage.")
    cands = c.get(f"/api/articles/{second}/candidates").json()
    assert "mitigate" not in {w["lemma"] for g in ("words", "hidden", "proper") for w in cands[g]}
    assert c.get(f"/api/articles/{second}/read").json()["states"]["mitigate"]["state"] == "ignored"
    assert c.post(f"/api/articles/{second}/done").json() == {"reviewed": 0, "to_explain": 0}
    assert c.get("/api/review/due").json() == {"cards": [], "waiting": 0}
    assert [w["text"] for w in c.get("/api/vocab?state=ignored").json()["items"]] == ["mitigate"]
