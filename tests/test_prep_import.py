import pytest

from app.prep_import import validate


def test_validate():
    prep = {
        "words": {"Mitigate": {"meaning": " 缓解 ", "note": "mitig-", "sentence": 1},
                  "extra": {"meaning": "x"},
                  "empty": {"meaning": ""}},
        "phrases": [{"text": "Account for", "words": ["account", "for"], "kind": "phrasal_verb", "meaning": "解释", "sentence": 99},
                    {"text": "no meaning", "words": ["no", "meaning"]},
                    {"text": "hang out", "meaning": "闲逛", "kind": "weird"}],
        "senses": [{"word": "Novel", "meaning": "新颖的", "sentence": 0}, {"word": "x"}],
    }
    clean, warnings = validate(prep, {"mitigate", "empty", "absent"}, n_sentences=5)
    assert clean["words"] == {"mitigate": {"meaning": "缓解", "note": "mitig-", "sentence": 1, "sentence_zh": ""}}
    assert clean["phrases"] == [
        {"text": "account for", "words": ["account", "for"], "kind": "phrasal_verb", "meaning": "解释", "note": "", "sentence": None, "sentence_zh": ""},
        {"text": "hang out", "words": ["hang", "out"], "kind": "expression", "meaning": "闲逛", "note": "", "sentence": None, "sentence_zh": ""},
    ]
    assert clean["senses"] == [{"word": "novel", "meaning": "新颖的", "note": "", "sentence": 0, "sentence_zh": ""}]
    joined = "\n".join(warnings)
    for needle in ("extra", "empty", "absent", "no meaning", "senses[1]"):
        assert needle in joined


def test_validate_rejects_bad_shape():
    with pytest.raises(ValueError):
        validate([], set(), 1)
    with pytest.raises(ValueError):
        validate({"words": []}, set(), 1)
