"""Per-prompt recall: pick the few memories worth showing for one user prompt.

Shared by the UserPromptSubmit hook (lexical-only fallback, no model) and the
daemon (hybrid, warm multilingual model).

Selection rules (calibrated on a real 419-entry store, audit #4):
* **strong** - at least two distinct rare query terms found in the entry
  (BM25). Chit-chat never clears this; identifiers and English topics do.
  Shown in full, up to 3.
* **related** - semantic-only neighbours, used when the prompt carries enough
  content (4+ terms) but shares no vocabulary with the store: Ukrainian prompts
  against English entries. Only above ``nearness.MIN_NEAR`` (small stores:
  ``MIN_SEM``), one line each.
* Nothing is repeated within a session, and a per-project rate limit stops an
  automated loop from re-reading the same memories all day (one project logged
  2898 recalls in a month, 1599 of them the identical result set).
* **task** - a prompt that names a task (``#1145``, ``SS-809``, a journal record
  ``P0003``) gets the entries filed under that task first, whatever words they
  share with it.
* Entries that were rejected (confidence under ``MIN_CONFIDENCE``, which decay
  alone never reaches) are not volunteered; a rule is, whatever its number.
  They stay searchable.
* **rules** - rules about one topic are not in the session start, so the ones
  that rank among the best matches of the whole store come along as one-liners.
* Entries covered by a knowledge card, and entries whose files were deleted from
  the project (core/verify.py), are left out; both stay searchable.
* Messages of the harness (background-task notifications, system reminders) are
  not prompts of the user: nothing is recalled for them. One long session
  showed licence and redesign memories against "task completed" notices.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_STRONG = 3
MAX_RELATED = 3
MIN_MATCHED = 2
# BM25 grows with log(store size) through the idf term, so the floor scales the
# same way: 1.0 x ln(1+N) is ~6.0 on the 419-entry store it was calibrated on
# (relevant prompts scored 10-19, chit-chat matched at most one term).
MIN_BM25_PER_LOG_N = 1.0
MIN_TERMS_FOR_SEMANTIC = 4
# Only for stores too small for core/nearness.py, which replaced this threshold:
# e5 cosine under which a semantic neighbour is only noise. Measured on 930
# entries with 16 Ukrainian prompts: topical ones scored 0.839-0.850 (one
# 0.827), generic ones ("commit and push", "go on") 0.80-0.829 (one 0.837).
MIN_SEM = 0.83
MAX_RULES = 2
RULE_POOL = 12                 # a rule must rank among this many best entries
RANK_KEPT = 80                 # ids kept for the file hook (core/file_recall.py)
MAX_CHARS = 1900
STORM_WINDOW_MIN = 10
STORM_MAX_EVENTS = 15
# Decay alone never takes an entry under 0.2 (a third of a two-year store sits at 0.2-0.3: old, not wrong);
# only memory_reject does. So the floor hides what was rejected, not what is merely old.
MIN_CONFIDENCE = 0.2
# "#1145", "SS-809", "P0003": a ticket, an issue key, a record of a journal
_TASK_ID = re.compile(r"(?<![\w-])(#\d{1,7}|[A-Za-z]{1,6}-\d{1,7}|[A-Z]{1,3}\d{3,6})(?![\w-])")
_HARNESS_MARKS = ("[SYSTEM NOTIFICATION", "<task-notification>", "<system-reminder>", "<local-command-")


def is_harness_message(prompt: str) -> bool:
    """True for what the harness sends on its own (not typed by the user)."""
    head = (prompt or "").lstrip()[:400]
    return any(head.startswith(m) for m in _HARNESS_MARKS) or "<task-notification>" in head


def task_ids(prompt: str) -> set:
    """Task references named in a prompt, lower-cased."""
    return {m.lower() for m in _TASK_ID.findall(prompt or "")}


def _line(e: Dict[str, Any], full: bool, current_branch: str = "") -> List[str]:
    tags = e.get("tags") or []
    marks = ""
    if "unstable" in tags:
        marks += " ⚠UNSTABLE"
    if "failed-attempt" in tags:
        marks += " ✗TRIED, DID NOT WORK"
    br = e.get("branch") or ""
    if br and current_branch and br != current_branch and br not in ("main", "master"):
        marks += f" [from branch {br}]"
    files = ", ".join(e.get("files") or [])[:60]
    out = [f"- [{(e.get('id') or '?')[:8]}] ({e.get('type')}, conf="
           f"{float(e.get('confidence') or 0):.2f}){marks} "
           f"{(e.get('description') or '')[:150]}" + (f"  → {files}" if files else "")]
    if full:
        fix = (e.get("fix") or "").strip()
        if fix:
            out.append(f"    fix: {fix[:170]}")
        if e.get("tried"):
            out.append("    did not work: " + "; ".join(map(str, e["tried"]))[:170])
    return out


def select(entries: List[Dict[str, Any]], prompt: str, semantic: bool,
           seen: Optional[set] = None, hidden: Optional[set] = None,
           centre: Any = None) -> Dict[str, List[Dict[str, Any]]]:
    """Return {'strong': [...], 'related': [...], 'rules': [...], 'order': [ids]}."""
    from .rules import is_rule
    from .search import rank, tokenize
    seen = seen or set()
    hidden = hidden or set()
    nothing: Dict[str, List[Any]] = {"strong": [], "related": [], "rules": [], "order": []}
    terms = list(dict.fromkeys(tokenize(prompt)))
    if len(terms) < 2 and not task_ids(prompt):
        return nothing
    live = []
    for e in entries:
        if e.get("status") not in ("active", "conflict"):
            continue
        tags = e.get("tags") or []
        if "archived" in tags or "session-summary" in tags or "carded" in tags:
            continue
        if e.get("id") in hidden and not is_rule(e):
            continue
        if e.get("type") != "rule" and float(e.get("confidence") or 0) < MIN_CONFIDENCE:
            continue
        live.append(e)
    if not live:
        return nothing
    # what is filed under a task the prompt names comes first, newest first
    wanted = task_ids(prompt)
    by_task = []
    if wanted:
        by_task = [e for e in live if str(e.get("task") or "").strip().lower() in wanted
                   and e.get("id") not in seen]
        by_task.sort(key=lambda e: e.get("timestamp") or "", reverse=True)
        by_task = by_task[:MAX_STRONG]
    r = rank(live, prompt, semantic=semantic)
    topical = semantic and len(terms) >= MIN_TERMS_FOR_SEMANTIC
    from . import nearness
    near = nearness.nearness(live, prompt, centre) if topical else None
    close, floor = (near, nearness.MIN_NEAR) if near else ([x["sem"] for x in r], MIN_SEM)
    order = sorted(range(len(live)),
                   key=lambda i: (r[i]["relevance"], live[i].get("timestamp") or ""), reverse=True)
    min_bm25 = MIN_BM25_PER_LOG_N * math.log(1 + len(live))
    strong, related = list(by_task), []
    for i in order:
        if live[i].get("id") in seen or live[i] in by_task:
            continue
        if r[i]["matched"] >= MIN_MATCHED and r[i]["bm25"] >= min_bm25:
            if len(strong) < MAX_STRONG:
                strong.append(live[i])
    if topical and len(strong) < MAX_RELATED:
        picked = {e.get("id") for e in strong}
        by_sem = sorted(range(len(live)), key=lambda i: close[i], reverse=True)
        for i in by_sem:
            if len(strong) + len(related) >= MAX_RELATED:
                break
            if close[i] < floor:
                break
            if live[i].get("id") in seen or live[i].get("id") in picked:
                continue
            related.append(live[i])
    # Rules get slots of their own: a lexical hit, or (with the semantic leg and
    # enough words to judge) a place among the best entries of the whole store.
    picked = {e.get("id") for e in strong + related}
    rules = []
    for pos, i in enumerate(order):
        e = live[i]
        if len(rules) >= MAX_RULES:
            break
        if not is_rule(e) or e.get("id") in seen or e.get("id") in picked:
            continue
        lexical = r[i]["matched"] >= MIN_MATCHED and r[i]["bm25"] >= min_bm25
        if lexical or (topical and pos < RULE_POOL and close[i] >= floor):
            rules.append(e)
    top = [live[i].get("id") for i in order[:RANK_KEPT] if r[i]["relevance"] > 0]
    return {"strong": strong, "related": related, "rules": rules, "order": top}


def _remember_order(st: Any, session_id: str, order: List[str]) -> None:
    """Keep this prompt's ranking: the file hook orders its entries by it, so a
    file with fifty memories shows the ones the current work is about."""
    if not session_id or not order:
        return
    try:
        d = json.loads(st.meta_get("prompt_rank") or "{}")
    except ValueError:
        d = {}
    d.pop(session_id, None)
    d[session_id] = order
    st.meta_set("prompt_rank", json.dumps(dict(list(d.items())[-20:])))


def recall_for_prompt(data_dir: Path, project: Optional[str], prompt: str,
                      session_id: str = "", semantic: bool = False,
                      current_branch: str = "") -> str:
    """Markdown block to append to the prompt context ('' = stay silent)."""
    from .storage import Storage, has_store
    if not prompt or is_harness_message(prompt) or not has_store(data_dir):
        return ""
    st = Storage(data_dir)
    now = datetime.now(timezone.utc)
    since = (now - timedelta(minutes=STORM_WINDOW_MIN)).isoformat()
    if st.count_events("inject_prompt_recall", since) >= STORM_MAX_EVENTS:
        return ""  # automated loop: stop feeding it
    entries = st.read("memory.json", [])
    if not isinstance(entries, list) or not entries:
        return ""
    from . import nearness
    from .rules import short_text
    from .search import tokenize
    from .verify import load as load_verdict
    topical = semantic and len(set(tokenize(prompt))) >= MIN_TERMS_FOR_SEMANTIC
    picked = select(entries, prompt, semantic, st.seen_in_session(session_id),
                    hidden=set(load_verdict(st).get("gone") or {}),
                    centre=nearness.prompt_centre(st) if topical else None)
    strong, related, rules = picked["strong"], picked["related"], picked["rules"]
    try:
        _remember_order(st, session_id, picked["order"])
        if topical:
            nearness.learn(st, prompt)
    except Exception:
        pass
    if not strong and not related and not rules:
        return ""
    lines = ["## Relevant project memory (auto-recall for this prompt)"]
    for e in strong:
        lines += _line(e, True, current_branch)
    if rules:
        lines.append("Rules on this topic:")
        lines += [f"- [{(e.get('id') or '?')[:8]}] {short_text(e)}" for e in rules]
    if related:
        lines.append("Possibly related (semantic match):")
        for e in related:
            lines += _line(e, False, current_branch)
    lines.append("(memory_get <id> = full entry; memory_confirm <id> if one proves right, memory_reject <id> if wrong)")
    out = "\n".join(lines)[:MAX_CHARS]
    ids = [e.get("id", "") for e in strong + rules + related]
    try:
        st.mark_seen(session_id, ids)
        st.append_log("activity_log.json", {
            "timestamp": now.isoformat(),
            "action": "inject_prompt_recall",
            "affected": ids, "chars": len(out), "session": session_id,
            "reason": "per-prompt recall: {} strong, {} related, {} rules ({})".format(
                len(strong), len(related), len(rules), "hybrid" if semantic else "lexical"),
        })
    except Exception:
        pass
    return out
