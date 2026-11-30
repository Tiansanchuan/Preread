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
