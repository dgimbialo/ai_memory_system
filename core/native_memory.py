"""Import Claude Code's own auto memory into the project store.

Claude Code keeps notes of its own in ``~/.claude/projects/<folder>/memory/``:
one Markdown file per fact plus an index that is loaded into every session (101
files and a 17 KB index in one audited project). Two memories mean each knows
half of the story, and the other IDEs see only this one.

The import is one-way and repeatable: a new note becomes an entry, a changed
note updates its entry, a deleted note retires it, a note the store already
knows is linked instead of copied. The native files are never touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .engine import NATIVE_TAG as TAG

KV = "native_import"
COVERED_SIM = 0.86
_TYPES = {"feedback": "rule", "user": "note", "project": "note", "reference": "note"}
_FILE = re.compile(r"\b[\w\-./\\]*[\w\-]+\.(?:cpp|cxx|cc|c|hpp|hxx|h|py|js|ts|tsx|jsx|mjs|css|qss|scss|html|ui|qrc|"
                   r"cs|java|kt|rs|go|rb|php|sql|ps1|sh|bat|cmake|vcxproj|iss|ino|kicad_sch|kicad_pcb)\b")


def folder_for(project_path: Path, home: Optional[Path] = None) -> Optional[Path]:
    """The auto-memory folder Claude Code uses for a project, when it exists."""
    base = (home or Path(os.path.expanduser("~"))) / ".claude" / "projects"
    want = re.sub(r"[^A-Za-z0-9]", "-", str(project_path)).lower()
    try:
        for d in base.iterdir():
            if d.name.lower() == want and (d / "memory").is_dir():
                return d / "memory"
    except OSError:
        pass
    return None


def parse(text: str) -> Dict[str, str]:
    """name / description / type / body of one note (tolerant front matter)."""
    out = {"name": "", "description": "", "type": "", "body": text.strip(), "modified": ""}
    m = re.match(r"\s*---\s*\n(.*?)\n---\s*\n?(.*)", text, re.DOTALL)
    if not m:
        return out
    out["body"] = m.group(2).strip()
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        k, v = k.strip(), v.strip()
        if sep and k in out and k != "body" and v:
            if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[k] = v
    return out


def to_payload(name: str, note: Dict[str, str]) -> Dict[str, Any]:
    body = note["body"]
    files: List[str] = []
    for f in _FILE.findall(body):
        f = f.replace("\\", "/").lstrip("./")
        if f not in files:
            files.append(f)
    typ = _TYPES.get(note["type"], "note")
    payload: Dict[str, Any] = {
        "type": typ,
        "description": (note["description"] or note["name"] or name)[:400],
        "fix": body[:6000],
        "files": files[:8],
        "tags": [TAG, f"native:{name}"] + (["durable"] if typ == "note" else []),
    }
    if typ == "rule":
        payload["scope"] = "topic"   # Claude loads its own index; do not repeat it at session start
    return payload


def sync(engine: Any, folder: Path, dry_run: bool = False) -> Dict[str, Any]:
    from .models import MemoryEntry
    st = engine.storage
    try:
        state = json.loads(st.meta_get(KV) or "{}")
    except ValueError:
        state = {}
    result: Dict[str, Any] = {"folder": str(folder), "added": [], "updated": [], "covered": [],
                              "retired": [], "unchanged": 0, "dry_run": dry_run}
    notes = {p.stem: p for p in sorted(folder.glob("*.md")) if p.name.upper() != "MEMORY.MD"}
    existing: Optional[List[MemoryEntry]] = None
    for name, path in notes.items():
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
        old = state.get(name) or {}
        if old.get("hash") == digest:
            result["unchanged"] += 1
            continue
        note = parse(text)
        if not (note["description"] or note["body"]):
            continue
        payload = to_payload(name, note)
        if old.get("id") and not old.get("covered"):
            if not dry_run and engine.update_fields(old["id"], {
                    k: payload[k] for k in ("description", "fix", "files")}):
                state[name] = {"hash": digest, "id": old["id"]}
            result["updated"].append(name)
            continue
        if existing is None:
            existing = [MemoryEntry.from_dict(e) for e in engine._read_memory()
                        if e.get("status") in ("active", "conflict")
                        and "session-summary" not in (e.get("tags") or [])]
        best = engine.most_similar(MemoryEntry.from_dict(payload), existing)
        if best and best[1] >= COVERED_SIM:
            result["covered"].append(f"{name} = {best[0][:8]} ({best[1]:.2f})")
            state[name] = {"hash": digest, "id": best[0], "covered": True}
            continue
        result["added"].append(name)
        if not dry_run:
            r = engine.add_memory(payload, detect_conflicts=False)
            state[name] = {"hash": digest, "id": r["entry"]["id"]}
    for name in [n for n in state if n not in notes]:
        rec = state.pop(name)
        if rec.get("covered"):
            continue
        result["retired"].append(name)
        if not dry_run:
            try:
                engine.update_status(rec["id"], "superseded", reason="native note deleted")
            except (KeyError, ValueError):
                pass
    if not dry_run:
        st.meta_set(KV, json.dumps(state, ensure_ascii=False))
        if result["added"] or result["updated"] or result["retired"]:
            engine._log("import_native", [], "native memory: {} added, {} updated, {} covered, {} retired".format(
                len(result["added"]), len(result["updated"]), len(result["covered"]), len(result["retired"])))
    return result
