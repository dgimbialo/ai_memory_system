"""PreToolUse hook - what does the project memory know about this file?

Runs before Read / Edit / Write (and shell commands that name a known file) and
adds at most three short entries about that file next to the tool result. In
the audited transcripts 38 of 40 first edits of files with stored memories
happened without the agent having seen any of them.

It must stay cheap and silent: no model is loaded, each file is looked up once
per session (an Edit may add entries about the very function being changed),
nothing is printed when there is nothing worth showing, exit code always 0.

Input  (stdin): Claude Code hook JSON (tool_name, tool_input, session_id, ...)
Output (stdout): {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                  "additionalContext": "..."}} without a permission decision.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DATA_DIR = ROOT / "data"

FILE_TOOLS = {"Read": "file_path", "Edit": "file_path", "Write": "file_path",
              "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
SHELL_TOOLS = {"Bash", "PowerShell"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# the matcher connect.py writes for the hook
MATCHER = "|".join([*FILE_TOOLS, *sorted(SHELL_TOOLS)])

MAX_ENTRIES = 3
MAX_CHARS = 1000
MAX_FILES = 2                  # files looked up for one shell command
MAX_PER_SESSION = 60           # files per session; a runaway loop goes silent
MIN_SCORE = 2.0
HOT_FILE = 10                  # more entries than this: the current prompt decides
KV_PROMPT_RANK = "prompt_rank"  # {session: [ids by relevance to the last prompt]}


def _targets(tool: str, tool_input: Dict[str, Any], known: Set[str]) -> List[str]:
    from core.filematch import basename, file_tokens
    if tool in FILE_TOOLS:
        p = str(tool_input.get(FILE_TOOLS[tool]) or "")
        return [p] if p and basename(p) in known else []
    if tool in SHELL_TOOLS:
        return [t for t in file_tokens(str(tool_input.get("command") or "")) if t in known][:MAX_FILES]
    return []


def _edit_text(tool_input: Dict[str, Any]) -> str:
    parts = [str(tool_input.get(k) or "") for k in ("old_string", "new_string", "new_source")]
    for ed in tool_input.get("edits") or []:
        if isinstance(ed, dict):
            parts += [str(ed.get("old_string") or ""), str(ed.get("new_string") or "")]
    return "\n".join(parts)[:60_000]


def _score(e: Dict[str, Any], ranks: Dict[str, int], edit_text: str, file_text: str,
           newest: str, hot: bool = False) -> Tuple[float, bool, List[str]]:
    """(score, names an edited function, functions missing from the file)."""
    from core.verify import ident, missing_functions
    tags = e.get("tags") or []
    s = 0.0
    if "card" in tags:
        s += 6
    pos = ranks.get(e.get("id") or "")
    if e.get("type") == "rule" or "pinned" in tags:
        s += 1.5 if hot and pos is None else 4
    if "failed-attempt" in tags or e.get("tried"):
        s += 2.5
    if e.get("type") == "decision" or "durable" in tags:
        s += 1.5
    if "unstable" in tags:
        s += 1
    n = len(e.get("files") or [])
    s += 1.5 if n == 1 else 0.7 if n <= 3 else -1.5 if n > 10 else 0
    if pos is not None:
        s += 5 * (1 - pos / max(len(ranks), 1))
    elif hot:
        s -= 1.5
    s += 2 * float(e.get("confidence") or 0)
    if (e.get("timestamp") or "")[:7] == newest[:7]:
        s += 0.7
    names = {i for i in (ident(f) for f in e.get("functions") or []) if i}
    hit = bool(edit_text and any(i in edit_text for i in names))
    if hit:
        s += 5
    gone = missing_functions(e, file_text) if file_text and n == 1 else []
    if gone:
        s -= 3
    return s, hit, gone


def _read_text(path: str) -> str:
    try:
        p = Path(path)
        return p.read_text(encoding="utf-8", errors="replace") if p.stat().st_size < 3_000_000 else ""
    except OSError:
        return ""


def pick(entries: Sequence[Dict[str, Any]], target: str, seen: Set[str], ranks: Dict[str, int],
         edit_text: str = "", only_functions: bool = False, root: str = "",
         hidden: Optional[Set[str]] = None) -> Tuple[List[Tuple[Dict[str, Any], List[str]]], int]:
    """Best entries about ``target`` as (entry, missing functions) + how many exist."""
    from core.filematch import same_file
    about = []
    for e in entries:
        tags = e.get("tags") or []
        if e.get("status") not in ("active", "conflict") or "archived" in tags or "session-summary" in tags:
            continue
        if "rejected" in tags or e.get("id") in (hidden or ()):
            continue
        if any(same_file(f, target, root) for f in e.get("files") or []):
            about.append(e)
    if not about:
        return [], 0
    newest = max(e.get("timestamp") or "" for e in about)
    text = _read_text(target)
    hot = bool(ranks) and len(about) > HOT_FILE
    least = MIN_SCORE * 2 if hot else MIN_SCORE
    scored = []
    for e in about:
        if e.get("id") in seen:
            continue
        s, hit, gone = _score(e, ranks, edit_text, text, newest, hot)
        if "carded" in (e.get("tags") or []) and not hit:
            continue                      # its card says it shorter
        if only_functions and not hit:
            continue
        if s >= least:
            scored.append((s, e.get("timestamp") or "", e, gone))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [(e, gone) for _, _, e, gone in scored[:MAX_ENTRIES]], len(about)


def render(target: str, picked: Sequence[Tuple[Dict[str, Any], List[str]]], total: int) -> str:
    from core.filematch import relative_label
    from core.rules import is_rule, short_text
    lines = [f"Project memory about {relative_label(target)} ({len(picked)} of {total}; "
             "memory_get <id> for details):"]
    size = len(lines[0])
    for n, (e, gone) in enumerate(picked):
        tags = e.get("tags") or []
        kind = "CARD" if "card" in tags else "RULE" if is_rule(e) else str(e.get("type"))
        marks = (" ⚠UNSTABLE" if "unstable" in tags else "") + \
                (" ✗TRIED, DID NOT WORK" if "failed-attempt" in tags else "") + \
                (f" (not in this file now: {', '.join(gone[:3])})" if gone else "")
        width = 260 if kind in ("CARD", "RULE") else 190
        block = [f"- [{(e.get('id') or '?')[:8]}] ({kind}, {(e.get('timestamp') or '')[:10]}){marks} "
                 + short_text(e, width)]
        fix = " ".join((e.get("fix") or "").split())
        if fix and (kind == "CARD" or n == 0):
            w = 500 if kind == "CARD" else 170
            block.append("    " + (fix[:w].rstrip() + "…" if len(fix) > w else fix))
        if e.get("tried"):
            block.append("    did not work: " + "; ".join(map(str, e["tried"]))[:200])
        cost = sum(len(b) + 1 for b in block)
        if n and size + cost > MAX_CHARS:
            break
        lines += block
        size += cost
    return "\n".join(lines)


def _known_names(entries: Sequence[Dict[str, Any]]) -> Set[str]:
    from core.filematch import basename
    out: Set[str] = set()
    for e in entries:
        for f in e.get("files") or []:
            out.add(basename(f))
    out.discard("")
    return out


def recall_for_tool(data_dir: Path, data: Dict[str, Any], root: str = "") -> str:
    """Text for one tool call ('' = stay silent)."""
    from core.storage import Storage, has_store
    tool = str(data.get("tool_name") or "")
    tool_input = data.get("tool_input") or {}
    if not isinstance(tool_input, dict) or not has_store(data_dir):
        return ""
    if tool in SHELL_TOOLS and "." not in str(tool_input.get("command") or ""):
        return ""
    from core.filematch import basename, norm
    from core.verify import load as load_verdict
    # a subagent has a context of its own: what its parent saw does not count
    session = str(data.get("session_id") or "")
    if session and data.get("agent_id"):
        session += ":" + str(data["agent_id"])
    st = Storage(data_dir)
    seen = st.seen_in_session(session)
    if sum(1 for s in seen if s.startswith("file:")) >= MAX_PER_SESSION:
        return ""
    editing = tool in EDIT_TOOLS
    if tool in FILE_TOOLS:       # the usual case, a file seen before, ends here
        key = basename(str(tool_input.get(FILE_TOOLS[tool]) or ""))
        if not key or f"file:{key}" in seen and (not editing or f"edit:{key}" in seen):
            return ""
    entries = st.read("memory.json", [])
    targets = _targets(tool, tool_input, _known_names(entries))
    if not targets:
        return ""
    try:
        ranks = (json.loads(st.meta_get(KV_PROMPT_RANK) or "{}")).get(str(data.get("session_id") or ""), [])
    except ValueError:
        ranks = []
    ranks = {i: n for n, i in enumerate(ranks)}
    hidden = set(load_verdict(st).get("gone") or {})
    texts, ids, marks = [], [], []
    for t in targets:
        key = norm(t).rsplit("/", 1)[-1]
        first = f"file:{key}" not in seen
        if not first and not (editing and f"edit:{key}" not in seen):
            continue
        marks += [f"file:{key}"] + ([f"edit:{key}"] if editing else [])
        got, total = pick(entries, t, seen | set(ids), ranks, _edit_text(tool_input) if editing else "",
                          only_functions=not first, root=root, hidden=hidden)
        if got:
            texts.append(render(t, got, total))
            ids += [e.get("id") or "" for e, _ in got]
    text = "\n".join(texts)
    if marks:
        st.mark_seen(session, marks + ids)
    if text:
        st.append_log("activity_log.json", {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "inject_file_recall",
            "affected": ids, "chars": len(text), "session": session,
            "reason": "{} {}: {} entr(ies)".format(
                tool, ", ".join(norm(t).rsplit("/", 1)[-1] for t in targets), len(ids)),
        })
    return text


def main() -> None:
    from core.hook_gate import skip_reason
    if skip_reason():
        return
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass
    argv = sys.argv[1:]
    project = argv[argv.index("--project") + 1] if "--project" in argv[:-1] else ""
    data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    if not project or not isinstance(data, dict):
        return
    slug = project.strip().lower().replace(" ", "_")
    import os
    root = os.environ.get("CLAUDE_PROJECT_DIR") or str(data.get("cwd") or "")
    text = recall_for_tool(DATA_DIR / "projects" / slug, data, root)
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                 "additionalContext": text}}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    finally:
        try:
            sys.stdout.flush()
        except Exception:
            pass
        sys.exit(0)
