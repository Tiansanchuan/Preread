from app import textproc, vocab, workflow
from app.extract import paragraphs_from_markdown
from tests.conftest import make_dict

README = """# Setup

Open a terminal and run the following. Then use `pip install torch torchaudio` here.

```bash
cd project
python -m venv .venv

pip install scipy
```

The subtitles come from OpenAI and its open model ([openai/whisper](https://x)). See app/config.py and run_server for details.
Install GitHub tools. The GitHub page explains latency in 简体中文.
"""


def candidates(text):
    paras = paragraphs_from_markdown(text)
    sentences, tokens = textproc.analyze(paras)
    return paras, textproc.build_candidates(paras, tokens, sentences, set(), set(), None)


def test_fenced_code_is_one_unanalyzed_paragraph():
    paras = paragraphs_from_markdown(README)
    code = [p for p in paras if p["kind"] == "code"]
    assert len(code) == 1 and "pip install scipy" in code[0]["text"] and "\n" in code[0]["text"]
    assert all("```" not in p["text"] for p in paras)


def test_code_paths_names_and_non_ascii_are_not_words():
    _, c = candidates(README)
    words = {w["lemma"] for w in c["words"]}
    proper = {w["lemma"] for w in c["proper"]}
    for gone in ("pip", "torch", "torchaudio", "scipy", "venv", "cd", "config", "py", "server", "whisper"):
        assert gone not in words and gone not in proper, gone
    assert "openai" in proper and "github" in proper      # inner capital / mostly capitalized
    assert {"terminal", "subtitle", "latency", "model"} <= words
    assert not any(not w.isascii() for w in words | proper)


def test_words_missing_from_dictionary_go_to_proper(store, conn, tmp_path):
    d = make_dict(tmp_path, {"terminal": 3000, "latency": 18000, "subtitle": 11000, "open": 100,
                             "model": 500, "use": 50})
    slug = store.create("readme.md", README.encode())
    workflow.ingest(store, conn, slug, d)
    view = workflow.candidates_view(store, conn, slug, d)
    shown = {w["lemma"] for w in view["words"]} | {w["lemma"] for w in view["hidden"]}
    proper = {w["lemma"] for w in view["proper"]}
    assert "latency" in shown and "terminal" in shown
    assert "come" in proper               # not in this tiny dictionary → treated like a name
    workflow.submit_selection(store, conn, slug, ["latency"], [], shown=[w["lemma"] for w in view["words"]])
    assert vocab.find(conn, "word", "come")["state"] == "ignored"
