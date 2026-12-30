"""Choosing entries for a prompt by meaning: what all prompts share does not count."""
from __future__ import annotations

import json

import pytest

from core import embeddings, nearness, search
from core.recall import recall_for_prompt, select
from core.storage import Storage

np = pytest.importorskip("numpy")
TOPICS = ["payment", "cart", "login", "search", "email"]
WORDS = {"оплата": "payment", "кошик": "cart", "вхід": "login", "пошук": "search", "лист": "email"}


def _vec(text, common):
    """A model like e5: a big part common to all texts, a small part for the topic."""
    v = np.zeros(300)
    v[common] = 1.0
    v[2] = 1.0
    for k, name in enumerate(TOPICS):
        if name in text or any(uk in text and en == name for uk, en in WORDS.items()):
            v[10 + k] = 0.25
    v[20 + 130 * common + sum(map(ord, text)) % 130] += 0.1       # wording: never shared by a prompt and an entry
    return tuple((v / np.linalg.norm(v)).tolist())


@pytest.fixture(autouse=True)
def model(monkeypatch):
    monkeypatch.setattr(embeddings, "embed_query", lambda t: list(_vec(t, 0)))
    monkeypatch.setattr(embeddings, "embed_passages", lambda ts: [_vec(t, 1) for t in ts])
    nearness._generic.clear()
    search._INDEX.clear()
    yield
    nearness._generic.clear()
    search._INDEX.clear()


def _entries(n=40):
    return [{"id": f"id{i:010d}", "type": "note", "status": "active", "confidence": 0.6, "tags": [], "files": [],
             "functions": [], "timestamp": f"2026-12-01T10:{i:02d}:00+00:00",
             "description": f"{TOPICS[i % 5]} entry number {i}"} for i in range(n)]


PROMPT = "чому оплата проходить двічі після повторного замовлення"


def test_only_the_topic_counts(tmp_path):
    entries, st = _entries(), Storage(tmp_path)
    near = nearness.nearness(entries, PROMPT, nearness.prompt_centre(st))
    best = sorted(range(40), key=lambda i: -near[i])[:8]
    assert {i % 5 for i in best} == {0} and near[best[-1]] > nearness.MIN_NEAR
    assert max(near[i] for i in range(40) if i % 5) < nearness.MIN_NEAR
    shown = select(entries, PROMPT, True, centre=nearness.prompt_centre(st))["related"]
    assert len(shown) == 3 and all("payment" in e["description"] for e in shown)


def test_prompt_without_a_topic_shows_nothing(tmp_path):
    picked = select(_entries(), "подивись будь ласка уважно тепер ще раз", True, centre=nearness.prompt_centre(Storage(tmp_path)))
    assert not picked["related"] and not picked["strong"]


def test_small_store_or_no_model_uses_the_old_rule(tmp_path, monkeypatch):
    centre = nearness.prompt_centre(Storage(tmp_path))
    assert nearness.nearness(_entries(10), PROMPT, centre) is None
    assert nearness.nearness(_entries(), PROMPT, None) is None
    nearness._generic.clear()
    monkeypatch.setattr(embeddings, "embed_query", lambda t: [0.1] * embeddings._HASH_DIM)
    assert nearness.prompt_centre(Storage(tmp_path)) is None


def test_average_is_learned_without_texts(tmp_path):
    st = Storage(tmp_path)
    st.write("memory.json", _entries())
    before = nearness.prompt_centre(st)
    assert "payment" in recall_for_prompt(tmp_path, "shop", PROMPT, "s1", semantic=True)
    saved = st.meta_get(nearness.KV)
    assert json.loads(saved)["n"] == 1 and "оплата" not in saved
    assert not np.allclose(before, nearness.prompt_centre(st))
    recall_for_prompt(tmp_path, "shop", "так", "s1", semantic=True)          # nothing to learn from
    recall_for_prompt(tmp_path, "shop", PROMPT, "s1", semantic=False)        # no model in this process
    assert json.loads(st.meta_get(nearness.KV))["n"] == 1


def test_old_prompts_fade_and_another_model_starts_anew(tmp_path, monkeypatch):
    st = Storage(tmp_path)
    monkeypatch.setattr(nearness, "KEEP", 4)
    for i in range(6):
        nearness.learn(st, f"{PROMPT} {i}")
    assert json.loads(st.meta_get(nearness.KV))["n"] == 4        # 4 -> halved -> 3 -> 4
    monkeypatch.setattr(embeddings, "RET_MODEL", "another/model")
    assert nearness._learned(st) == (0.0, None)
