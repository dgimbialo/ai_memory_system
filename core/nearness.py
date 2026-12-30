"""How close an entry is to a prompt, once what all prompts share is taken away.

The multilingual model puts every prompt and every entry close together: any
pair scores 0.79-0.85, because both are short technical texts of one project.
Measured on 150 real Ukrainian prompts (900 pairs judged twice by an agent) the
plain cosine hardly told helpful entries from the rest: AUC 0.57, and whatever
the threshold, one shown entry in six helped.

So the average prompt is subtracted from the prompt and the average entry of the
store from the entry; the cosine of what remains is the nearness. On 149 other
prompts of five projects (the threshold was picked on these):

                              prompts helped   entries shown   helpful
    cosine   >= 0.83                35              214          16 %
    nearness >= 0.14, new store     57              280          25 %
    nearness >= 0.14, learned       64              276          26 %

At 0.16 fewer entries are shown (224) but the smallest store loses its hints.

The average prompt is learned per store. Only the sum of the vectors and their
number are kept, never a text. Until there are enough prompts it leans on
``GENERIC``, phrases that could be said in any project.
"""
from __future__ import annotations

import json
from typing import Any, List, Optional, Sequence

MIN_NEAR = 0.14
MIN_STORE = 20          # the average of fewer entries is mostly the entries themselves
START_WEIGHT = 10       # GENERIC counts as this many prompts
KEEP = 300              # then older prompts fade, so that the average follows the project
KV = "prompt_centre"

GENERIC = (
    "додай нову кнопку на цю сторінку", "чому програма не запускається",
    "виправ помилку, яка з'явилася після останньої зміни", "перевір, чи все працює", "зроби commit і push",
    "проаналізуй код і скажи, що можна покращити", "продовжуй далі", "поясни, як це працює",
    "запусти тести і покажи результат", "онови документацію", "текст занадто малий, зроби більшим",
    "після натискання нічого не відбувається", "зроби так, як було раніше", "що означає це повідомлення",
    "потрібно зберігати налаштування користувача", "збери програму і запусти",
    "порівняй два варіанти і вибери кращий", "додай переклад для нових рядків",
    "add a new option to the settings", "why does the build fail", "fix the bug from the last change",
    "check that everything works", "explain how this works", "run the tests and show the result",
    "refactor this function", "update the documentation", "make the window wider", "continue with the next step",
)

_generic: dict = {}


def _vector(text: str) -> Any:
    """Vector of a prompt, or None while only the fallback without a model is there."""
    import numpy as np
    from . import embeddings
    v = embeddings.embed_query(text)
    return None if len(v) == embeddings._HASH_DIM else np.asarray(v, dtype="float32")


def _generic_centre() -> Any:
    from . import embeddings
    if embeddings.RET_MODEL not in _generic:
        vectors = [_vector(t) for t in GENERIC]
        if any(v is None for v in vectors):
            return None
        _generic[embeddings.RET_MODEL] = sum(vectors) / len(vectors)
    return _generic[embeddings.RET_MODEL]


def _learned(st: Any) -> tuple:
    """(number of prompts, sum of their vectors) of this store."""
    from . import embeddings
    try:
        d = json.loads(st.meta_get(KV) or "{}")
        if d.get("model") == embeddings.RET_MODEL and d["n"] > 0:
            return float(d["n"]), d["sum"]
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return 0.0, None


def prompt_centre(st: Any) -> Any:
    """The average prompt of this store; None when there is no model."""
    try:
        import numpy as np
        centre = _generic_centre()
        n, total = _learned(st)
        if centre is None or not n or len(total) != len(centre):
            return centre
        return (START_WEIGHT * centre + np.asarray(total, dtype="float32")) / (START_WEIGHT + n)
    except Exception:
        return None


def learn(st: Any, prompt: str) -> None:
    """Add one prompt to the average."""
    import numpy as np
    from . import embeddings
    v = _vector(prompt)
    if v is None:
        return
    n, total = _learned(st)
    total = np.asarray(total, dtype="float32") if total is not None and len(total) == len(v) else np.zeros_like(v)
    if not total.any():
        n = 0.0
    if n >= KEEP:
        n, total = n / 2, total / 2
    st.meta_set(KV, json.dumps({"model": embeddings.RET_MODEL, "n": n + 1,
                                "sum": [round(float(x), 4) for x in total + v]}))


def nearness(entries: Sequence[dict], prompt: str, centre: Any) -> Optional[List[float]]:
    """-1..1 per entry; None when it cannot be told (small store, no model)."""
    if centre is None or len(entries) < MIN_STORE:
        return None
    try:
        import numpy as np
        from .search import _index
        mat = _index(entries, True)[1]
        v = _vector(prompt)
        if v is None or getattr(mat, "shape", (0, 0))[1] != len(v):
            return None
        rows, q = mat - mat.mean(axis=0), v - centre
        length = np.linalg.norm(rows, axis=1) * np.linalg.norm(q)
        return (rows @ q / np.maximum(length, 1e-9)).tolist()
    except Exception:
        return None
