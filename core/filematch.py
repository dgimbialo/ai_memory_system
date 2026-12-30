"""Do two spellings of a path mean the same project file?

Entries name files the way an agent happened to write them: repo-relative,
absolute, partial ("MainFrame/CScView.cpp") or a bare name, with either slash
and sometimes a line number.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Set

_LINE = re.compile(r":\d+(?:[-:]\d+)?$")
_FILE_TOKEN = re.compile(r"[A-Za-z0-9_\-.+()\[\]Ѐ-ӿ]+\.[A-Za-z][A-Za-z0-9_+]{0,11}")


def norm(path: str) -> str:
    p = _LINE.sub("", str(path or "").strip().strip("\"'`")).replace("\\", "/").lower()
    if re.match(r"^/[a-z]/", p):          # Git Bash spelling of a drive
        p = p[1] + ":" + p[2:]
    while p.startswith("./"):
        p = p[2:]
    return p


def basename(path: str) -> str:
    return norm(path).rsplit("/", 1)[-1]


def is_absolute(p: str) -> bool:
    return p.startswith("/") or p[1:3] == ":/"


def same_file(entry_file: str, target: str, project_root: str = "") -> bool:
    """Does ``entry_file`` (as written in a memory) name ``target``?"""
    a, t = norm(entry_file), norm(target)
    if not a or not t:
        return False
    if a == t:
        return True
    if "/" not in a or "/" not in t:
        return basename(a) == basename(t)
    if not is_absolute(a):
        if t.endswith("/" + a):
            return True
        return not is_absolute(t) and a.endswith("/" + t)
    # an absolute path into another checkout (worktree, copy) of the project
    root = norm(project_root).rstrip("/")
    rel = t[len(root) + 1:] if root and t.startswith(root + "/") else ("" if is_absolute(t) else t)
    return "/" in rel and a.endswith("/" + rel)


def file_tokens(command: str) -> List[str]:
    """Base names of file-like tokens in a shell command, in order."""
    out: List[str] = []
    seen: Set[str] = set()
    for tok in _FILE_TOKEN.findall(command or ""):
        t = tok.lower().strip("()[]")
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def names_of(files: Iterable[str]) -> Set[str]:
    return {basename(f) for f in files if f}


def relative_label(path: str) -> str:
    return Path(str(path).replace("\\", "/")).name or str(path)
