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
