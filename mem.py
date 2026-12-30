#!/usr/bin/env python3
"""Universal memory CLI wrapper for Claude Code slash commands.

All /mem* slash commands delegate here. The wrapper resolves the project slug
from the current working directory so no --project flag is required in the
slash command invocation.

Usage (called by slash commands, not directly):
    python mem.py query "grace note pairing"
    python mem.py add bug_fix "fix desc" [--fix "..."] [--files "a.cpp,b.cpp"]
    python mem.py recent [--n 10]
    python mem.py conflicts
    python mem.py stats
    python mem.py session
    python mem.py list [--type bug_fix] [--status active]
    python mem.py confirm <id>
    python mem.py reject <id>
    python mem.py decay [--apply]
    python mem.py dedup [--apply]
    python mem.py recompute [--apply]
    python mem.py lint
    python mem.py wiki
    python mem.py ui [--port 5001]
    python mem.py get <id> [<id> ...]
    python mem.py handoff --goal "..." --state "..." --next "..." --next "..."
    python mem.py scope always|topic <id> [<id> ...]
    python mem.py usefulness [--days 30]
    python mem.py verify
    python mem.py import-native [--dry-run]

Project resolution order (same as mcp_server.py):
  1. $AI_MEMORY_PROJECT env (explicit override)
  2. $AI_MEMORY_DATA_DIR env (absolute data path)
  3. cwd name slug matched against data/projects/
  4. parent dirs (up to 3 levels) name slug
  5. default store
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
if not VENV_PY.exists():
    VENV_PY = ROOT / ".venv" / "bin" / "python"
PYTHON = str(VENV_PY) if VENV_PY.exists() else sys.executable
RUN = str(ROOT / "run.py")

# Force UTF-8 on Windows
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")  # type: ignore
    except (AttributeError, ValueError):
        pass


# ── project resolution ────────────────────────────────────────────────────────

def _slug(name: str) -> str:
    return name.strip().lower().replace(" ", "_") or "default"


def _resolve_project() -> Optional[str]:
    """Return a project slug that run.py understands, or None (shared store).

    Delegates to core.project_resolve so slash commands and the MCP server
    always agree. The old version walked up to the drive root, whose empty
    name slugified to "default" - every unconnected folder on that drive then
    shared one store (17 entries of three projects ended up mixed there).
    """
    explicit = os.environ.get("AI_MEMORY_PROJECT")
    if explicit and _slug(explicit) != "default":
        return explicit
    if os.environ.get("AI_MEMORY_DATA_DIR"):
        return None  # engine uses env directly; don't pass --project
    try:
        sys.path.insert(0, str(ROOT))
        from core.project_resolve import resolve
        return resolve(Path.cwd(), allow_plain_dir=True)
    except Exception:
        return None


def _base_cmd(project: Optional[str] = None) -> List[str]:
    cmd = [PYTHON, RUN]
    p = project if project is not None else _resolve_project()
    if p:
        cmd += ["--project", p]
    return cmd


def _run(args: List[str], project: Optional[str] = None) -> int:
    cmd = _base_cmd(project) + args
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    result = subprocess.run(cmd, text=True, encoding="utf-8", env=env)
    return result.returncode


def _run_json(args: List[str], project: Optional[str] = None):
    cmd = _base_cmd(project) + args
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    if r.returncode != 0:
        print(r.stderr or r.stdout, file=sys.stderr)
        return None
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        print(r.stdout)
        return None


# ── formatters ────────────────────────────────────────────────────────────────

def _fmt_query(results) -> None:
    if not results:
        print("No matching memories found.")
        return
    for r in results:
        unstable = "  ⚠ UNSTABLE" if "unstable" in r.get("tags", []) else ""
        conf = r.get("score", 0)
        print(f"[{r.get('id','?')[:8]}] ({r.get('type')}, score={conf:.2f}){unstable}")
        print(f"  {r.get('description','')}")
        if r.get("fix_summary"):
            print(f"  fix: {r['fix_summary'][:200]}")
        if r.get("files"):
            print(f"  files: {', '.join(r['files'])}")
        tags = [t for t in r.get("tags", []) if not t.startswith("project:")]
        if tags:
            print(f"  tags: {', '.join(tags)}")
        print()


def _fmt_entry(e: dict) -> None:
    conf = e.get("confidence", 0)
    unstable = "  ⚠ UNSTABLE" if "unstable" in e.get("tags", []) else ""
    print(f"[{e.get('id','?')[:8]}] ({e.get('type')}, conf={conf:.2f}, {e.get('status')}){unstable}")
    print(f"  {e.get('description','')}")
    if e.get("files"):
        print(f"  files: {', '.join(e.get('files', []))}")


# ── sub-commands ──────────────────────────────────────────────────────────────

def cmd_query(args):
    q = " ".join(args.query) if args.query else ""
    if not q:
        print("Usage: /memq <your question or context>"); return 1
    d = _run_json(["query_memory", q, "--top-k", str(args.n), "--format", "concise"])
    if d is not None:
        _fmt_query(d)
    return 0


def cmd_add(args):
    extra = []
    if args.fix:      extra += ["--fix", args.fix]
    if args.cause:    extra += ["--cause", args.cause]
    if args.files:    extra += ["--files"] + args.files.split(",")
    if args.functions: extra += ["--functions"] + args.functions.split(",")
    if args.tags:     extra += ["--tags"] + args.tags.split(",")
    if args.supersedes: extra += ["--supersedes"] + args.supersedes.split(",")
    if args.task:     extra += ["--task", args.task]
    if args.tried:    extra += ["--tried"] + args.tried
    if args.scope:    extra += ["--scope", args.scope]
    if args.failed:
        tags = args.tags.split(",") if args.tags else []
        if args.tags:
            del extra[extra.index("--tags"):extra.index("--tags") + 1 + len(tags)]
        extra += ["--tags"] + tags + ["failed-attempt"]
    r = _run_json(["add_memory", "--type", args.type,
                   "--description", " ".join(args.description)] + extra)
    if r:
        e = r.get("entry", {})
        print(f"✅ Saved [{e.get('id','?')[:8]}] ({e.get('type')}) — {e.get('description','')[:80]}")
        if r.get("revert_warning"):
            print("⚠  " + r["revert_warning"].get("message", "Revert pattern detected"))
    return 0


def cmd_recent(args):
    entries = _run_json(["list_memory"])
    if entries:
        active = [e for e in entries if e.get("status") == "active"]
        active.sort(key=lambda e: e.get("timestamp", ""), reverse=True)
        for e in active[:args.n]:
            _fmt_entry(e)
    return 0


def cmd_conflicts(args):
    return _run(["list_conflicts"])


def cmd_stats(args):
    return _run(["state"])


def cmd_session(args):
    from datetime import datetime
    text = args.context or f"Session {datetime.now():%Y-%m-%d %H:%M}"
    r = _run_json(["session_summary", "--description", text])
    if r:
        e = r.get("entry", {})
        print(f"✅ Session summary [{e.get('id', '?')[:8]}] saved: {e.get('description', '')[:160]}")
    return 0 if r else 1


def cmd_get(args):
    entries = _run_json(["list_memory"]) or []
    for ref in args.ids:
        hits = [e for e in entries if e.get("id", "").startswith(ref)]
        if len(hits) != 1:
            print(f"[{ref}] {'ambiguous' if hits else 'not found'}\n"); continue
        e = hits[0]
        _fmt_entry(e)
        for label, key in (("cause", "cause"), ("fix", "fix"), ("task", "task"), ("branch", "branch")):
            if e.get(key):
                print(f"  {label}: {e[key]}")
        for label, key in (("did not work", "tried"), ("decisions", "decisions")):
            for item in e.get(key) or []:
                print(f"  {label}: {item}")
        print()
    return 0


def cmd_handoff(args):
    extra = ["--goal", args.goal, "--state", args.state or "", "--task", args.task or ""]
    for flag, items in (("--next", args.next), ("--decision", args.decision), ("--failed", args.failed)):
        for i in items or []:
            extra += [flag, i]
    if args.files:
        extra += ["--files"] + args.files.split(",")
    r = _run_json(["handoff"] + extra)
    if r:
        print(f"✅ Hand-off [{r['entry']['id'][:8]}] saved: shown in full at the next session start"
              + (f" (replaced {len(r['replaced'])} older)" if r.get("replaced") else ""))
    return 0 if r else 1


def cmd_scope(args):
    r = _run_json(["scope", args.scope] + args.ids)
    for x in r or []:
        print(f"📌 [{x['id'][:8]}] scope={x['scope']}")
    return 0 if r else 1


_CHANNEL_NAMES = {"session": "session start", "prompt": "with a prompt", "file": "with a file",
                  "query": "memory_query", "get": "memory_get"}


def cmd_usefulness(args):
    r = _run_json(["usefulness", "--days", str(args.days)])
    if not r:
        return 1
    print(f"Memory usefulness, last {r['days']} days")
    print(f"  {'channel':<15}{'times':>7}{'shown':>8}{'used':>7}{'same file':>11}{'useful':>9}{'~tokens':>10}")
    for c in r["channels"]:
        useful = f"{c['used_share'] * 100:.0f}%" if c["channel"] != "get" else "-"
        print(f"  {_CHANNEL_NAMES[c['channel']]:<15}{c['times']:>7}{c['shown']:>8}{c['used']:>7}"
              f"{c['touched']:>11}{useful:>9}{c['tokens']:>10}")
    print(f"  useful overall: {r['useful_share'] * 100:.0f}%   tokens: ~{r['tokens']}   "
          f"live entries surfaced: {r['live_surfaced']} of {r['live']}")
    print(f"  recorded failures: {r['failed_attempts']}   knowledge cards: {r['cards']}   rejected: {r['rejected']}")
    if r["noise"]:
        print("  shown often, never used:")
        for x in r["noise"][:5]:
            print(f"    [{x['id']}] {x['shown']}x {x['description'][:100]}")
    return 0


def cmd_verify(args):
    r = _run_json(["verify"])
    if not r or r.get("error"):
        print((r or {}).get("error", "failed")); return 1
    print(f"Checked {r['checked']} entries against the project: {len(r['gone'])} talk about deleted files "
          f"(hidden from the hooks), {len(r['changed'])} name functions that are not in the code now.")
    for label, group in (("deleted", r["gone"]), ("not found", r["changed"])):
        for i, names in list(group.items())[:15]:
            print(f"  [{i[:8]}] {label}: {', '.join(names)}")
    return 0


def cmd_import_native(args):
    r = _run_json(["import_native"] + (["--dry-run"] if args.dry_run else []))
    if not r or r.get("error"):
        print((r or {}).get("error", "failed")); return 1
    print(f"Native Claude memory {r['folder']}" + ("  (dry run)" if r["dry_run"] else ""))
    print(f"  added {len(r['added'])}, updated {len(r['updated'])}, already known {len(r['covered'])}, "
          f"retired {len(r['retired'])}, unchanged {r['unchanged']}")
    for c in r["covered"]:
        print(f"    known: {c}")
    return 0


def cmd_list(args):
    extra = []
    if args.type:   extra += ["--type", args.type]
    if args.status: extra += ["--status", args.status]
    if args.file:   extra += ["--file", args.file]
    return _run(["list_memory"] + extra)


def cmd_confirm(args):
    r = _run_json(["reinforce", args.id])
    if r:
        print(f"✅ Reinforced [{args.id[:8]}]: conf {r['old']} → {r['new']} (used {r['usage_count']}×)")
    return 0


def cmd_reject(args):
    r = _run_json(["weaken", args.id])
    if r:
        print(f"↓ Weakened [{args.id[:8]}]: conf {r['old']} → {r['new']}")
    return 0


def cmd_decay(args):
    flags = ["--apply"] if args.apply else ["--dry-run"]
    return _run(["decay"] + flags)


def cmd_dedup(args):
    flags = ["--apply"] if args.apply else ["--dry-run"]
    return _run(["deduplicate"] + flags)


def cmd_recompute(args):
    flags = ["--apply"] if args.apply else ["--dry-run"]
    return _run(["recompute_unstable"] + flags)


def cmd_lint(args):
    return _run(["lint"])


def cmd_wiki(args):
    return _run(["render_wiki"])


def _port_in_use(port: int) -> bool:
    """True if something is already listening on 127.0.0.1:<port>."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def cmd_task(args):
    items = _run_json(["task", args.task])
    if not items:
        print(f"No memories mention task {args.task}."); return 0
    print(f"Task {args.task}: {len(items)} entries, oldest first")
    for e in items:
        br = f" @{e['branch']}" if e.get("branch") else ""
        print(f"  {(e.get('timestamp') or '')[:10]} [{(e.get('id') or '?')[:8]}] "
              f"({e.get('type')}, {e.get('status')}){br} {(e.get('description') or '')[:150]}")
    return 0


def cmd_pin(args):
    r = _run_json(["pin", args.id] + (["--unpin"] if args.unpin else []))
    if r:
        print(f"📌 [{r['id'][:8]}] {'pinned' if r['pinned'] else 'unpinned'}")
    return 0


def cmd_supersede(args):
    r = _run_json(["supersede", args.old, args.new])
    if r:
        print(f"↪ [{r['old'][:8]}] is now superseded by [{r['new'][:8]}]")
    return 0


def cmd_consolidate(args):
    clusters = _run_json(["consolidation_candidates", "--min-entries", str(args.min)]
                         + (["--file", args.file] if args.file else []))
    if not clusters:
        print("Nothing to consolidate: no file has enough un-carded entries."); return 0
    for c in clusters:
        print(f"\n## {c['surface']}  ({c['count']} entries)")
        for e in c["entries"]:
            print(f"- [{e['id'][:8]}] {e['timestamp']} ({e['type']}) {e['description'][:150]}")
            if e.get("fix"):
                print(f"    fix: {e['fix'][:220]}")
        print("  ids: " + ",".join(e["id"][:8] for e in c["entries"]))
    return 0


def cmd_move(args):
    return _run(["move_entries"] + args.ids + ["--to", args.to])


def cmd_snapshot(args):
    return _run(["snapshot"])


def cmd_ui(args):
    """Start the local web dashboard and open it in a browser."""
    import time
    port = args.port
    p = str(port)
    url = f"http://127.0.0.1:{p}"

    # Single-instance guard: don't spawn a duplicate server. Repeated /memui
    # calls used to pile up multiple processes all bound to the same port,
    # which routed requests nondeterministically and looked like crashes.
    if _port_in_use(port):
        print(f"Dashboard already running on {url} — opening browser.")
        webbrowser.open(url)
        return 0

    proj = _resolve_project()
    server_args = [PYTHON, str(ROOT / "server.py"), "--port", p, "--no-browser"]
    if proj:
        server_args += ["--project", proj]
    print(f"Starting memory dashboard on {url} …")
    proc = subprocess.Popen(server_args)

    # Wait until it actually accepts connections (up to ~5s) before opening
    # the browser, so the first page load doesn't race the bind.
    for _ in range(25):
        if _port_in_use(port):
            break
        time.sleep(0.2)
    webbrowser.open(url)
    print("Press Ctrl+C to stop the server.")
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
    return 0


# ── parser ────────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mem", add_help=True)
    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("query", help="Semantic search")
    q.add_argument("query", nargs="*")
    q.add_argument("--n", type=int, default=8)
    q.set_defaults(func=cmd_query)

    a = sub.add_parser("add", help="Add a memory entry")
    a.add_argument("type", choices=["bug_fix","feature","decision","note","rule"])
    a.add_argument("--supersedes", default=None, help="comma-separated ids this entry replaces")
    a.add_argument("--task", default=None, help="ticket reference, e.g. #1145")
    a.add_argument("description", nargs="+")
    a.add_argument("--fix", default=None)
    a.add_argument("--cause", default=None)
    a.add_argument("--files", default=None, help="comma-separated")
    a.add_argument("--functions", default=None, help="comma-separated")
    a.add_argument("--tags", default=None, help="comma-separated")
    a.add_argument("--tried", action="append", default=[], help="what did not work (repeatable)")
    a.add_argument("--failed", action="store_true", help="the whole entry is a failed attempt")
    a.add_argument("--scope", default="", choices=["", "always", "topic"], help="when a rule is shown")
    a.set_defaults(func=cmd_add)

    r = sub.add_parser("recent", help="Recent entries")
    r.add_argument("--n", type=int, default=12)
    r.set_defaults(func=cmd_recent)

    sub.add_parser("conflicts", help="List unresolved conflicts").set_defaults(func=cmd_conflicts)
    sub.add_parser("stats", help="Store stats / health").set_defaults(func=cmd_stats)

    ss = sub.add_parser("session", help="Create a session summary entry")
    ss.add_argument("--context", default=None)
    ss.set_defaults(func=cmd_session)

    ls = sub.add_parser("list", help="List / filter entries")
    ls.add_argument("--type", default=None)
    ls.add_argument("--status", default=None)
    ls.add_argument("--file", default=None)
    ls.set_defaults(func=cmd_list)

    cf = sub.add_parser("confirm", help="Confirm (reinforce) a memory")
    cf.add_argument("id")
    cf.set_defaults(func=cmd_confirm)

    rj = sub.add_parser("reject", help="Reject (weaken) a memory")
    rj.add_argument("id")
    rj.set_defaults(func=cmd_reject)

    dc = sub.add_parser("decay", help="Apply confidence decay")
    dc.add_argument("--apply", action="store_true")
    dc.set_defaults(func=cmd_decay)

    dd = sub.add_parser("dedup", help="Find/merge duplicates")
    dd.add_argument("--apply", action="store_true")
    dd.set_defaults(func=cmd_dedup)

    rc = sub.add_parser("recompute", help="Re-evaluate unstable tags")
    rc.add_argument("--apply", action="store_true")
    rc.set_defaults(func=cmd_recompute)

    sub.add_parser("lint", help="Health-check the store").set_defaults(func=cmd_lint)
    sub.add_parser("wiki", help="Render markdown wiki").set_defaults(func=cmd_wiki)

    tk = sub.add_parser("task", help="Timeline of a task/ticket")
    tk.add_argument("task")
    tk.set_defaults(func=cmd_task)

    pn = sub.add_parser("pin", help="Pin an entry (always injected, never decays)")
    pn.add_argument("id"); pn.add_argument("--unpin", action="store_true")
    pn.set_defaults(func=cmd_pin)

    sp = sub.add_parser("supersede", help="Mark OLD as replaced by NEW")
    sp.add_argument("old"); sp.add_argument("new")
    sp.set_defaults(func=cmd_supersede)

    cs = sub.add_parser("consolidate", help="Clusters ready for a knowledge card")
    cs.add_argument("--min", type=int, default=8)
    cs.add_argument("--file", default="")
    cs.set_defaults(func=cmd_consolidate)

    mv = sub.add_parser("move", help="Move entries to another project store")
    mv.add_argument("ids", nargs="+"); mv.add_argument("--to", required=True)
    mv.set_defaults(func=cmd_move)

    sub.add_parser("snapshot", help="Snapshot the store now").set_defaults(func=cmd_snapshot)

    gt = sub.add_parser("get", help="Full entries by id")
    gt.add_argument("ids", nargs="+")
    gt.set_defaults(func=cmd_get)

    ho = sub.add_parser("handoff", help="Save unfinished work for the next session")
    ho.add_argument("--goal", required=True); ho.add_argument("--state", default="")
    ho.add_argument("--next", action="append", default=[]); ho.add_argument("--decision", action="append", default=[])
    ho.add_argument("--failed", action="append", default=[]); ho.add_argument("--files", default="")
    ho.add_argument("--task", default="")
    ho.set_defaults(func=cmd_handoff)

    sc = sub.add_parser("scope", help="When rules are shown")
    sc.add_argument("scope", choices=["always", "topic"]); sc.add_argument("ids", nargs="+")
    sc.set_defaults(func=cmd_scope)

    uf = sub.add_parser("usefulness", help="What memory was shown and used")
    uf.add_argument("--days", type=int, default=30)
    uf.set_defaults(func=cmd_usefulness)

    sub.add_parser("verify", help="Entries about code that no longer exists").set_defaults(func=cmd_verify)

    im = sub.add_parser("import-native", help="Import Claude Code's own auto memory")
    im.add_argument("--dry-run", dest="dry_run", action="store_true")
    im.set_defaults(func=cmd_import_native)

    ui = sub.add_parser("ui", help="Start web dashboard")
    ui.add_argument("--port", type=int, default=5001)
    ui.set_defaults(func=cmd_ui)

    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
