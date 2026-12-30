"""Hand-off: carry the state of unfinished work into a fresh session.

Every turn re-reads the whole context (158k-709k tokens per turn on average in
the audited sessions), so continuing in a new session with a one-page note is
far cheaper than going on in a full one. ``/memhandoff`` writes the note, the
next session start shows it in full once and as a single line afterwards.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

TAG = "handoff"
KV_USED = "handoff_used"
MAX_AGE_DAYS = 14
MAX_CHARS = 2400
# Context sizes (tokens) at which the agent is told once that a hand-off pays.
NUDGE_AT = (300_000, 600_000)


def build_payload(goal: str, state: str = "", next_steps: Optional[List[str]] = None,
                  decisions: Optional[List[str]] = None, failed: Optional[List[str]] = None,
                  files: Optional[List[str]] = None, task: str = "") -> Dict[str, Any]:
    goal = " ".join((goal or "").split())
    if not goal:
        raise ValueError("goal is required")
    steps = [s for s in (next_steps or []) if str(s).strip()]
    return {
        "type": "note",
        "description": f"HANDOFF: {goal}"[:300],
        "cause": (state or "").strip(),
        "fix": "\n".join(f"{i}. {str(s).strip()}" for i, s in enumerate(steps, 1)),
        "decisions": [str(d) for d in decisions or [] if str(d).strip()],
        "tried": [str(d) for d in failed or [] if str(d).strip()],
        "files": list(files or []),
        "task": task or "",
        "confidence": 0.75,
        "tags": ["session-summary", TAG],
    }


def live_notes(entries: List[Dict[str, Any]], now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=MAX_AGE_DAYS)).isoformat()
    notes = [e for e in entries if TAG in (e.get("tags") or []) and e.get("status") == "active"
             and (e.get("timestamp") or "") >= cutoff]
    notes.sort(key=lambda e: e.get("timestamp") or "", reverse=True)
    return notes


def used_map(storage: Any) -> Dict[str, str]:
    try:
        d = json.loads(storage.meta_get(KV_USED) or "{}")
        return d if isinstance(d, dict) else {}
    except (ValueError, AttributeError):
        return {}


def mark_used(storage: Any, entry_id: str, session_id: str) -> None:
    d = used_map(storage)
    d[entry_id] = session_id
    storage.meta_set(KV_USED, json.dumps(dict(list(d.items())[-20:])))


def render(e: Dict[str, Any], full: bool) -> List[str]:
    head = (e.get("description") or "").replace("HANDOFF: ", "", 1)
    when = (e.get("timestamp") or "")[:16].replace("T", " ")
    if not full:
        return [f"- [{e.get('id', '?')[:8]}] {when} {head[:140]} (memory_get for the note)"]
    out = [f"- [{e.get('id', '?')[:8]}] {when} UTC" + (f", branch {e['branch']}" if e.get("branch") else "")
           + (f", task {e['task']}" if e.get("task") else ""), f"  Goal: {head}"]
    if e.get("cause"):
        out.append(f"  State: {e['cause']}")
    if e.get("fix"):
        out.append("  Next:")
        out += [f"    {l}" for l in e["fix"].splitlines() if l.strip()]
    if e.get("decisions"):
        out.append("  Decided: " + "; ".join(e["decisions"]))
    if e.get("tried"):
        out.append("  Did not work: " + "; ".join(e["tried"]))
    if e.get("files"):
        out.append("  Files: " + ", ".join(e["files"][:15]))
    kept, size = [], 0
    for line in out:
        room = MAX_CHARS - size
        if room < 60:
            kept.append("    … (memory_get for the rest)")
            break
        kept.append(line if len(line) <= room else line[:room].rstrip() + "…")
        size += len(kept[-1]) + 1
    return kept


def context_tokens(transcript_path: str, tail: int = 600_000) -> int:
    """Context size of the last model turn, from the end of the transcript."""
    try:
        p = Path(transcript_path)
        with p.open("rb") as f:
            f.seek(max(0, p.stat().st_size - tail))
            lines = f.read().split(b"\n")
    except (OSError, ValueError):
        return 0
    for raw in reversed(lines):
        if b'"usage"' not in raw or b'"assistant"' not in raw:
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("isSidechain") or rec.get("type") != "assistant":
            continue
        u = (rec.get("message") or {}).get("usage") or {}
        total = sum(int(u.get(k) or 0) for k in
                    ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if total:
            return total
    return 0


def nudge(storage: Any, session_id: str, transcript_path: str) -> str:
    """One line for the agent the first time the context passes a threshold."""
    if not session_id or not transcript_path:
        return ""
    size = context_tokens(transcript_path)
    passed = [n for n in NUDGE_AT if size >= n]
    if not passed:
        return ""
    keys = [f"ctx:{n}" for n in passed]
    if keys[-1] in storage.seen_in_session(session_id):
        return ""
    storage.mark_seen(session_id, keys)
    return (f"(Context is about {size // 1000}k tokens and every turn re-reads all of it. At the next natural "
            "stopping point tell the user that `/memhandoff` and then a new session continues this work "
            "at a fraction of the cost.)")
