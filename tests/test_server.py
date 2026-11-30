import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.server import create_app


def client(tmp_path):
    return TestClient(create_app(Settings(root=tmp_path)))


def test_full_flow(tmp_path, monkeypatch):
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
    from app import cli
    monkeypatch.setenv("VOCAB_HOME", str(tmp_path))
    assert cli.main(["import", slug]) == 0

    study = c.get(f"/api/articles/{slug}/study").json()
    wid = study["words"][0]["id"]
    assert c.post(f"/api/entries/{wid}/study").json()["state"] == "learning"
    assert c.post(f"/api/articles/{slug}/candidates/phrase/0", json={"add": True}).status_code == 200

    read = c.get(f"/api/articles/{slug}/read").json()
    assert read["states"]["mitigate"]["state"] == "learning"
    assert c.post(f"/api/articles/{slug}/mark", json={"lemma": "risk", "sentence": 0, "action": "unknown"}).status_code == 200
    assert c.post(f"/api/articles/{slug}/clicked", json={"entry_ids": [wid]}).status_code == 200
    assert c.post(f"/api/articles/{slug}/done").json() == {"reviewed": 0}
    assert c.get("/api/dict/mitigate").json()["entry"]["id"] == wid

    v = c.get("/api/vocab", params={"state": "learning"}).json()
    assert {e["display"] for e in v["items"]} >= {"mitigate", "risk"}
    assert c.post(f"/api/entries/{wid}/state", json={"state": "known"}).status_code == 200
    assert c.post(f"/api/entries/{wid}/meaning", json={"meaning": "减轻", "note": ""}).status_code == 200
    assert c.get("/api/review/due").json() == []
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
    import shutil
    monkeypatch.setattr(shutil, "rmtree", lambda *a, **k: (_ for _ in ()).throw(PermissionError("busy")))
    r = c.delete(f"/api/articles/{slug}")
    assert r.status_code == 409 and "删除失败" in r.json()["detail"]
