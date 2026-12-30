"""Does the code an entry talks about still exist?

The verdict is computed in the background (daemon) and kept beside the store
(kv ``verify``), never written into the entries, so it refreshes by itself when
a file comes back or a branch is switched.

* ``gone``    - every file of the entry was deleted from the project: the entry
  is no longer volunteered by the hooks (rules always are) and is marked in
  search results.
* ``changed`` - the files exist but none of the functions named in the entry is
  found in the code any more: only a mark, the knowledge may still hold.

A file counts as deleted only when git history shows its deletion and neither
the working tree nor a recent local branch has a file of that name. A name git
never knew (another repository, a build product, a typo) proves nothing.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

from .filematch import basename, is_absolute, norm

KV = "verify"
_BRANCHES = 8
_IDENT = re.compile(r"^[A-Za-z_~][A-Za-z0-9_]{3,}$")


def _git(root: Path, args: Sequence[str], timeout: float) -> Optional[str]:
    kwargs: dict = dict(capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=timeout)
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # no console window
    try:
        r = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", *args], **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None
    # git grep exits 1 when nothing matched: that is an answer, not a failure
    return r.stdout if r.returncode == 0 or (args[0] == "grep" and r.returncode == 1) else None


def ident(fn: str) -> str:
    """'CScView::OnDraw(CDC*)' -> 'OnDraw'; '' when it is not a plain name."""
    base = re.split(r"[(<\s]", str(fn or "").strip(), maxsplit=1)[0]
    base = re.split(r"::|\.|->|/", base)[-1]
    return base if _IDENT.match(base) else ""


def missing_functions(entry: Dict[str, Any], text: str) -> List[str]:
    """Functions of the entry absent from ``text``; [] unless ALL are absent."""
    names = [n for n in (ident(f) for f in entry.get("functions") or []) if n]
    if not names or any(n in text for n in names):
        return []
    return names


def scan(root: Path, entries: Sequence[Dict[str, Any]], timeout: float = 90.0) -> Optional[Dict[str, Any]]:
    """Check live entries against the git project at ``root`` (None: no git)."""
    listed = _git(root, ["ls-files", "-c", "-o", "--exclude-standard"], timeout)
    if listed is None:
        return None
    tree: Dict[str, List[str]] = {}
    for line in listed.splitlines():
        if (root / line).exists():         # -c also lists files deleted but not committed
            tree.setdefault(basename(line), []).append(line)

    live = [e for e in entries if e.get("status") in ("active", "conflict") and e.get("files")]

    def present(f: str) -> bool:
        n = norm(f)
        if basename(n) in tree:
            return True
        try:
            return Path(n).exists() if is_absolute(n) else (root / n).exists()
        except OSError:
            return True

    suspects: Set[str] = {basename(f) for e in live for f in e["files"] if not present(f)}
    deleted: Set[str] = set()
    if suspects:
        log = _git(root, ["log", "--all", "--no-renames", "--diff-filter=D", "--name-only", "--format="],
                   timeout)
        deleted = {basename(l) for l in (log or "").splitlines() if l.strip()} & suspects
        if deleted:
            refs = _git(root, ["for-each-ref", "--sort=-committerdate", f"--count={_BRANCHES}",
                               "--format=%(refname:short)", "refs/heads"], 20) or ""
            for br in refs.split():
                names = _git(root, ["ls-tree", "-r", "--name-only", br], 30) or ""
                deleted -= {basename(l) for l in names.splitlines()}

    gone: Dict[str, List[str]] = {}
    for e in live:
        files = [f for f in e["files"] if f]
        if files and all(not present(f) and basename(f) in deleted for f in files):
            gone[e["id"]] = [basename(f) for f in files][:4]

    # Functions: first in the entry's own files, then anywhere in the project.
    texts: Dict[str, str] = {}

    def text_of(name: str) -> str:
        if name not in texts:
            buf = []
            for rel in tree.get(name, [])[:4]:
                try:
                    p = root / rel
                    if p.stat().st_size < 6_000_000:
                        buf.append(p.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    pass
            texts[name] = "\n".join(buf)
        return texts[name]

    here = (_git(root, ["rev-parse", "--abbrev-ref", "HEAD"], 10) or "").strip()
    maybe: Dict[str, List[str]] = {}
    for e in live:
        if e["id"] in gone or not e.get("functions"):
            continue
        if e.get("branch") and e["branch"] not in (here, "main", "master"):
            continue                       # that code may live on its own branch
        text = "\n".join(text_of(basename(f)) for f in e["files"])
        if text:
            miss = missing_functions(e, text)
            if miss:
                maybe[e["id"]] = miss
    found: Set[str] = set()
    names = sorted({n for v in maybe.values() for n in v})
    # only files of the kinds the entries are about: test data can be huge
    kinds = sorted({"*." + basename(f).rsplit(".", 1)[-1] for e in live if e["id"] in maybe
                    for f in e["files"] if "." in basename(f)})
    for i in range(0, len(names), 80):
        chunk = names[i:i + 80]
        out = _git(root, ["grep", "-h", "-o", "-w", "-F", "--untracked"]
                   + [x for n in chunk for x in ("-e", n)] + ["--", *kinds], timeout)
        found |= set(chunk) if out is None else set(out.split())
    changed = {i: v[:4] for i, v in maybe.items() if not (set(v) & found)}
    return {"at": datetime.now(timezone.utc).isoformat(), "checked": len(live),
            "gone": gone, "changed": changed}


def run(storage: Any, slug: str, root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Scan one store against its project folder and keep the verdict."""
    if root is None:
        from .gitinfo import project_path
        root = project_path(slug)
    if root is None:
        return None
    entries = storage.read("memory.json", [])
    result = scan(Path(root), entries if isinstance(entries, list) else [])
    if result is not None:
        storage.meta_set(KV, json.dumps(result, ensure_ascii=False))
    return result


def load(storage: Any) -> Dict[str, Any]:
    try:
        data = json.loads(storage.meta_get(KV) or "{}")
        return data if isinstance(data, dict) else {}
    except (ValueError, AttributeError):
        return {}


def mark(verdict: Dict[str, Any], entry_id: str) -> str:
    """Text to append to a search result; '' when nothing is wrong."""
    g = (verdict.get("gone") or {}).get(entry_id)
    if g:
        return f"⚠ file deleted since: {', '.join(g)}"
    c = (verdict.get("changed") or {}).get(entry_id)
    if c:
        return f"⚠ not in the code any more: {', '.join(c)}"
    return ""
