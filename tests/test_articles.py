import pytest


def test_store_lifecycle(store):
    slug = store.create("我的 Paper (v2).pdf", b"%PDF")
    assert slug.endswith("-paper-v2")
    m = store.meta(slug)
    assert m["title"] == "我的 Paper (v2)" and m["stage"] == "new" and m["source_file"] == "original.pdf"
    assert (store.path(slug) / "original.pdf").read_bytes() == b"%PDF"
    store.set_stage(slug, "select")
    store.write_json(slug, "x.json", {"a": "中"})
    assert store.read_json(slug, "x.json") == {"a": "中"}
    assert store.read_json(slug, "missing.json", default=[]) == []
    slug2 = store.create("我的 Paper (v2).pdf", b"x")
    assert slug2 != slug
    assert [m["slug"] for m in store.list()][0] in {slug, slug2}
    store.delete(slug)
    assert not store.exists(slug)
    with pytest.raises(ValueError):
        store.path("../etc")


def test_concurrent_record_click(store):
    import threading
    from app import workflow
    slug = store.create("a.txt", b"x")
    errs = []

    def work(i):
        try:
            workflow.record_click(store, slug, [i, i + 100])
        except Exception as e:  # pragma: no cover
            errs.append(e)

    ts = [threading.Thread(target=work, args=(i,)) for i in range(40)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert store.read_json(slug, "clicked.json") == sorted(set(range(40)) | set(range(100, 140)))


def test_list_skips_corrupt_meta(store):
    slug = store.create("a.txt", b"x")
    bad = store.create("b.txt", b"x")
    (store.path(bad) / "meta.json").write_text("{oops", encoding="utf-8")
    assert [m["slug"] for m in store.list()] == [slug]


def test_delete_raises_on_failure(store, monkeypatch):
    import shutil
    slug = store.create("a.txt", b"x")

    def boom(*a, **k):
        raise PermissionError("busy")
    monkeypatch.setattr(shutil, "rmtree", boom)
    with pytest.raises(OSError):
        store.delete(slug)
