"""Is what the memory shows worth its tokens?

Every channel that puts memory into an agent's context logs one event with the
ids shown (``affected``) and the size (``chars``). An entry counts as

* used    - opened with memory_get, confirmed, or corrected (superseded) within
            a day after it was shown;
* touched - reinforced automatically because the same file or function was
            edited in that session (weaker evidence).
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

CHARS_PER_TOKEN = 4.0          # rough; Cyrillic text costs more
WINDOW = timedelta(hours=24)
CHANNELS = (                   # action in the event log -> channel
    ("inject_context", "session"),
    ("inject_prompt_recall", "prompt"),
    ("inject_file_recall", "file"),
    ("mcp:memory_query", "query"),
    ("mcp:memory_get", "get"),
)


def _dt(s: str) -> datetime:
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return datetime.min.replace(tzinfo=timezone.utc)


def report(storage: Any, days: int = 30) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).isoformat()
    actions = [a for a, _ in CHANNELS] + ["reinforce", "weaken", "supersede", "mcp:memory_add"]
    events = storage.events_since(since, actions)
    entries = storage.read("memory.json", [])
    by_id = {e.get("id"): e for e in entries if isinstance(e, dict)}

    used: Dict[str, List[datetime]] = {}
    touched: Dict[str, List[datetime]] = {}
    rejected = adds = 0
    for ev in events:
        act, ids, ts = ev.get("action"), ev.get("affected") or [], _dt(ev.get("timestamp") or "")
        if act == "mcp:memory_get":
            bucket, hit = used, ids
        elif act == "supersede":
            bucket, hit = used, ids[1:]
        elif act == "reinforce":
            bucket, hit = (touched if str(ev.get("reason") or "").startswith("auto:") else used), ids
        else:
            rejected += act == "weaken"
            adds += act == "mcp:memory_add"
            continue
        for i in hit:
            bucket.setdefault(i, []).append(ts)

    def after(bucket: Dict[str, List[datetime]], i: str, t: datetime) -> bool:
        times = bucket.get(i)
        if not times:
            return False
        k = bisect_right(times, t)
        return k < len(times) and times[k] - t <= WINDOW

    chan = {name: {"channel": name, "times": 0, "shown": 0, "used": 0, "touched": 0,
                   "chars": 0, "measured": 0, "_ids": set()} for _, name in CHANNELS}
    per_entry: Dict[str, List[int]] = {}
    for ev in events:
        name = dict(CHANNELS).get(ev.get("action"))
        if not name:
            continue
        c, ts = chan[name], _dt(ev.get("timestamp") or "")
        c["times"] += 1
        if ev.get("chars"):
            c["chars"] += int(ev["chars"])
            c["measured"] += 1
        for i in ev.get("affected") or []:
            c["shown"] += 1
            c["_ids"].add(i)
            u = name != "get" and after(used, i, ts)
            w = not u and after(touched, i, ts)
            c["used"] += u
            c["touched"] += w
            if name != "get":
                p = per_entry.setdefault(i, [0, 0])
                p[0] += 1
                p[1] += u or w

    out = []
    for _, name in CHANNELS:
        c = chan[name]
        c["distinct"] = len(c.pop("_ids"))
        c["avg_chars"] = round(c["chars"] / c["measured"]) if c["measured"] else 0
        c["tokens"] = round(c["chars"] / CHARS_PER_TOKEN)
        c["used_share"] = round((c["used"] + c["touched"]) / c["shown"], 3) if c["shown"] else 0.0
        out.append(c)

    live = [e for e in entries if e.get("status") in ("active", "conflict")
            and "archived" not in (e.get("tags") or []) and "session-summary" not in (e.get("tags") or [])]

    def row(i: str) -> Dict[str, Any]:
        e = by_id.get(i) or {}
        return {"id": i[:8], "type": e.get("type"), "shown": per_entry[i][0], "used": per_entry[i][1],
                "description": (e.get("description") or "")[:120]}

    live_ids = {e.get("id") for e in live}
    known = [i for i in per_entry if i in live_ids]
    best = sorted((i for i in known if per_entry[i][1]), key=lambda i: (-per_entry[i][1], per_entry[i][0]))
    noise = sorted((i for i in known if per_entry[i][0] >= 5 and not per_entry[i][1]
                    and not by_id[i].get("type") == "rule"), key=lambda i: -per_entry[i][0])
    shown = sum(c["shown"] for c in out if c["channel"] != "get")
    useful = sum(c["used"] + c["touched"] for c in out if c["channel"] != "get")
    return {
        "days": days, "channels": out,
        "tokens": sum(c["tokens"] for c in out),
        "shown": shown, "useful": useful,
        "useful_share": round(useful / shown, 3) if shown else 0.0,
        "adds": adds, "rejected": rejected,
        "live": len(live), "live_surfaced": len(known),
        "failed_attempts": sum(1 for e in live if "failed-attempt" in (e.get("tags") or []) or e.get("tried")),
        "cards": sum(1 for e in live if "card" in (e.get("tags") or [])),
        "best": [row(i) for i in best[:8]], "noise": [row(i) for i in noise[:8]],
    }
