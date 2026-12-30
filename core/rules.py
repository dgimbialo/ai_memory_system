"""Standing rules: which ones apply always, which only to a topic.

A store with 180 live rules cannot show them all at session start (19 fitted,
picked by date, audit #5). So every rule has a scope:

* ``always`` - how to work whatever the task is (language, commits, safety):
  shown at every session start.
* ``topic``  - about one window, file, feature or task: shown when a prompt or
  a file touches that topic (core/recall.py, core/file_recall.py).

The scope is stored on the entry (``scope``). Without one it is derived: a rule
tied to files or to a task is about a topic, any other applies always.
"""
from __future__ import annotations

import re
from typing import Any, Dict

SCOPES = ("always", "topic")

# "USER RULE (2026-12-04, angry, repeated): text" -> "text": the label and the
# date cost ~50 characters per line and say nothing the section title does not.
_LABEL = re.compile(
    r"^\s*(?:(?:USER|CLIENT|WORKING)\s+)?(?:RULES?|DECISION|CORRECTION|NOTE|FACT)\b(?:\s+update)?"
    r"(?:[^:\n]|:(?=\d)){0,90}:\s+", re.IGNORECASE)


def is_rule(e: Dict[str, Any]) -> bool:
    return e.get("type") == "rule" or "pinned" in (e.get("tags") or [])


def scope_of(e: Dict[str, Any]) -> str:
    s = str(e.get("scope") or "")
    if s in SCOPES:
        return s
    return "topic" if (e.get("files") or e.get("task")) else "always"


def short_text(e: Dict[str, Any], width: int = 170) -> str:
    """The rule itself, without its label, cut at a word boundary."""
    text = " ".join((e.get("description") or "").split())
    stripped = _LABEL.sub("", text, count=1)
    if len(stripped) >= 20:
        text = stripped
    if len(text) <= width:
        return text
    cut = text[:width].rsplit(" ", 1)[0]
    return (cut if len(cut) > width * 0.6 else text[:width]).rstrip(" ,;:") + "…"
