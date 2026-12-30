#!/usr/bin/env python3
"""AI Memory System — local HTML dashboard server.

Usage:
    python server.py --project my_app [--port 5001] [--no-browser]

Serves the single-page UI from ui/ and exposes a JSON REST API at /api/*.
Pure Python stdlib — no external dependencies.
Binds to 127.0.0.1 only (localhost, no external access).

REST API:
    GET    /api/projects
    GET    /api/entries?project=X&type=&status=&q=&file=&tag=
    GET    /api/entry/<id>?project=X
    POST   /api/entry                        body: add_memory payload
    PATCH  /api/entry/<id>                   body: {status?, confidence?, tags?, pinned?, scope?, reason?}
    GET    /api/conflicts?project=X
    POST   /api/conflicts/<id>/resolve       body: {action, reason}
    GET    /api/stats?project=X
    GET    /api/file_summary?project=X&file=F
    GET    /api/graph?project=X
    GET    /api/suggest_links/<id>?project=X
    POST   /api/ops/decay                    body: {dry_run, half_life_days, min_confidence}
    POST   /api/ops/deduplicate              body: {dry_run, threshold}
    POST   /api/ops/render_wiki
    POST   /api/ops/lint
"""
from __future__ import annotations

import argparse
import os
import collections
import json
import queue as _queue
import sys
import threading
import time as _time
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path, PurePath
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# Force UTF-8 on Windows consoles (avoids cp1252 crash on → ✅ ⚠ etc.)
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

UI_DIR = ROOT / "ui"
DATA_DIR = ROOT / "data"

from core import nearness, translate  # noqa: E402
from core.decay import MIN_CONFIDENCE  # noqa: E402
from core.engine import MemoryEngine  # noqa: E402
from core.storage import has_store, store_entry_count, tail_events  # noqa: E402

CONTENT_TYPES: dict = {
    ".html": "text/html; charset=utf-8",
    ".js":   "application/javascript; charset=utf-8",
    ".css":  "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".ico":  "image/x-icon",
    ".png":  "image/png",
    ".svg":  "image/svg+xml",
    ".woff2": "font/woff2",
}

# ---------------------------------------------------------------------------
# Request audit log — ring buffer + SSE fan-out
# ---------------------------------------------------------------------------

import collections, time as _time  # noqa: E402  (stdlib, always available)

_LOG_MAXLEN = 500           # keep last 500 events in memory
_log_ring: collections.deque = collections.deque(maxlen=_LOG_MAXLEN)
_log_lock = threading.Lock()
_sse_clients: list = []      # list of (queue.Queue, client_id), one per open SSE connection
_sse_max_clients = 20        # max concurrent SSE connections to prevent resource exhaustion
_sse_client_counter = 0
_sse_client_lock = threading.Lock()

import itertools             # noqa: E402
import queue as _queue       # noqa: E402

_audit_seq = itertools.count(1)


def _audit(source: str, method: str, path: str, body: dict,
           status: int, duration_ms: float, project: str | None = None) -> None:
    """Append one event to the ring buffer and fan-out to SSE subscribers."""
    event = {
        "id":          f"http:{next(_audit_seq)}",
        "ts":          datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "source":      source,
        "method":      method,
        "path":        path,
        "project":     project or "",
        "body":        body,
        "status":      status,
        "duration_ms": round(duration_ms, 1),
    }
    with _log_lock:
        _log_ring.append(event)
    _fan_out(event)


def _fan_out(event: dict) -> None:
    """Send one event to every open Live Log."""
    data = json.dumps(event, ensure_ascii=False, default=str)
    # Fan-out to SSE clients with proper locking
    with _sse_client_lock:
        dead_ids = []
        for q, client_id in list(_sse_clients):
            try:
                q.put_nowait(data)
            except _queue.Full:
                dead_ids.append(client_id)  # queue full = client too slow, drop
            except Exception:
                dead_ids.append(client_id)

        # Clean up dead clients
        if dead_ids:
            _sse_clients[:] = [(q, cid) for q, cid in _sse_clients if cid not in dead_ids]


def _memory_event(project: str, seq: int, data: dict) -> dict:
    """One record of a project's activity log in the shape of the Live Log.

    MCP tools, hooks and CLI commands run in their own processes, so they never
    pass through this server: the activity log is where they all meet.
    """
    action = str(data.get("action") or "")
    source = "mcp" if action.startswith("mcp:") else "hook" if action.startswith("inject_") else "memory"
    return {
        "id":      f"{project}:{seq}",
        "ts":      data.get("timestamp") or "",
        "source":  source,
        "action":  action,
        "project": project,
        "body":    {k: v for k, v in data.items() if k not in ("timestamp", "action")},
    }


def _store_dirs() -> list:
    """(project, folder) of every store."""
    root = DATA_DIR / "projects"
    dirs = [(d.name, d) for d in sorted(root.iterdir()) if d.is_dir()] if root.exists() else []
    return [(n, d) for n, d in [("default", DATA_DIR)] + dirs if has_store(d)]


def _follow_memory_events(poll_s: float = 2.0) -> None:
    """While a Live Log is open, pass on what other processes write to the stores."""
    seen: dict = {}
    while True:
        _time.sleep(poll_s)
        with _sse_client_lock:
            watched = bool(_sse_clients)
        if not watched:
            seen.clear()
            continue
        try:
            for name, folder in _store_dirs():
                rows = tail_events(folder, seen.get(name), 200 if name in seen else 1)
                if name not in seen:        # first look: only remember the position
                    seen[name] = rows[-1][0] if rows else 0
                    continue
                for seq, data in rows:
                    seen[name] = seq
                    _fan_out(_memory_event(name, seq, data))
        except Exception:
            pass    # a busy store is read again on the next round


# ---------------------------------------------------------------------------
# Project helpers (mirror logic from run.py)
# ---------------------------------------------------------------------------

def _project_slug(project: str) -> str:
    slug = PurePath(project).name
    return slug.strip().lower().replace(" ", "_") or "default"


def _data_dir(project: str | None) -> Path:
    if project:
        p = Path(project)
        if p.is_absolute() and p.exists():
            return p
        return DATA_DIR / "projects" / _project_slug(project)
    return DATA_DIR


def _engine(project: str | None) -> MemoryEngine:
    return MemoryEngine(_data_dir(project))


def _list_projects() -> list:
    projects = []
    projects_dir = DATA_DIR / "projects"
    if projects_dir.exists():
        for d in sorted(projects_dir.iterdir()):
            if not d.is_dir():
                continue
            count = store_entry_count(d)
            # Hide empty stores (test artifacts, slug typos) from the dropdown —
            # they reappear automatically once they get their first entry.
            if count == 0:
                continue
            projects.append({"name": d.name, "entry_count": count})
    # Include default project if it has data
    count = store_entry_count(DATA_DIR)
    if count > 0:
        projects.insert(0, {"name": "default", "entry_count": count})
    return projects


# ---------------------------------------------------------------------------
# HTTP Handler
# ---------------------------------------------------------------------------

class MemoryHandler(BaseHTTPRequestHandler):
    default_project: str | None = None
    _lock = threading.Lock()

    def log_message(self, fmt, *args):  # suppress default access log
        pass

    def log_error(self, fmt, *args):  # don't dump tracebacks for dropped clients
        pass

    def handle(self):
        # Wrap the keep-alive request loop so a client that disconnects
        # mid-stream (browser tab closed, Tracking Prevention, reload) never
        # bubbles a ConnectionAbortedError traceback up to stderr.
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass

    # ── HTTP verbs ─────────────────────────────────────────────────────────

    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if path == "/api/health":
            self._daemon_health()
        elif path.startswith("/api/"):
            self._dispatch_api("GET", path, qs, {})
        else:
            self._serve_static(path)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        body = self._read_body()
        if path == "/api/embed":
            self._daemon_embed(body)
        elif path == "/api/recall":
            self._daemon_recall(body)
        elif path == "/api/shutdown":
            self._daemon_shutdown()
        else:
            self._dispatch_api("POST", path, qs, body)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        body = self._read_body()
        self._dispatch_api("PATCH", path, qs, body)

    # ── memory daemon endpoints (warm models, hybrid recall) ───────────────

    def _daemon_health(self):
        from core import embeddings, daemon_client
        self._json({"daemon": True, "api_version": daemon_client.API_VERSION,
                    "pid": os.getpid(), "models_loaded": embeddings.models_loaded()})

    def _daemon_embed(self, body: dict):
        from core import embeddings
        model = str(body.get("model") or "")
        texts = body.get("texts") or []
        if model not in (embeddings.SIM_MODEL, embeddings.RET_MODEL) or not isinstance(texts, list):
            self._error("unknown model or bad payload", 400)
            return
        with _EMBED_LOCK:
            vecs = embeddings.encode_real(model, [str(t) for t in texts[:512]])
        if vecs is None:
            self._error("the model is not available", 503)
            return
        self._json({"vectors": [list(v) for v in vecs]})

    def _daemon_recall(self, body: dict):
        """Hybrid per-prompt recall for the UserPromptSubmit hook."""
        t0 = _time.perf_counter()
        project = str(body.get("project") or "") or None
        text = ""
        try:
            from core.recall import recall_for_prompt
            from core.gitinfo import current as _git_current
            data_dir = _data_dir(project)
            branch = _git_current(_project_slug(project))[0] if project else ""
            with _EMBED_LOCK:
                text = recall_for_prompt(data_dir, project, str(body.get("prompt") or ""),
                                         str(body.get("session_id") or ""),
                                         semantic=True, current_branch=branch)
        except Exception:
            text = ""
        self._json({"text": text})
        _audit("http", "POST", "/api/recall",
               {"prompt": str(body.get("prompt") or "")[:160], "returned_chars": len(text)},
               200, (_time.perf_counter() - t0) * 1000, project)

    def _daemon_shutdown(self):
        self._json({"ok": True})
        threading.Timer(0.3, lambda: os._exit(0)).start()

    # ── router ─────────────────────────────────────────────────────────────

    def _dispatch_api(self, method: str, path: str, qs: dict, body: dict):
        _t0 = _time.perf_counter()
        _status_holder = [200]
        self._client_gone = False
        _orig_json = self._json  # patch to capture status

        def _tracked_json(data, status=200):
            _status_holder[0] = status
            _orig_json(data, status)

        self._json = _tracked_json  # type: ignore[method-assign]

        try:
            project = self._project(qs)
            seg = [s for s in path.split("/") if s]  # ['api', cmd, ...]

            # SSE stream endpoint — handle before the normal API routing
            if method == "GET" and path == "/api/log/stream":
                self._json = _orig_json  # restore before streaming
                self._sse_log_stream()
                _audit("http", method, path, {}, 200,
                       (_time.perf_counter() - _t0) * 1000, project)
                return

            # Log snapshot endpoint
            if method == "GET" and path == "/api/log/entries":
                with _log_lock:
                    snapshot = list(_log_ring)
                limit = max(1, min(int(self._qs1(qs, "limit", "200") or 200), 1000))
                name = _project_slug(project) if project else "default"
                past = [_memory_event(name, n, d) for n, d in tail_events(_data_dir(project), None, limit)]
                self._json(sorted(past + snapshot[-limit:], key=lambda e: e["ts"]))
                _audit("http", method, path, {}, _status_holder[0],
                       (_time.perf_counter() - _t0) * 1000, project)
                return

            if method == "GET":
                if path == "/api/projects":
                    self._json(_list_projects())
                elif path == "/api/entries":
                    self._api_entries(project, qs)
                elif len(seg) == 3 and seg[1] == "entry":
                    self._api_get_entry(seg[2], project)
                elif path == "/api/conflicts":
                    self._api_conflicts(project)
                elif path == "/api/stats":
                    self._api_stats(project)
                elif path == "/api/usefulness":
                    from core.usefulness import report
                    days = max(1, min(int(self._qs1(qs, "days", "30") or 30), 365))
                    self._json(report(_engine(project).storage, days))
                elif path == "/api/file_summary":
                    self._api_file_summary(project, self._qs1(qs, "file", ""))
                elif path == "/api/graph":
                    self._api_graph(project)
                elif path == "/api/translations":
                    self._api_translations(project, self._qs1(qs, "lang", ""))
                elif len(seg) == 3 and seg[1] == "suggest_links":
                    self._api_suggest_links(seg[2], project)
                else:
                    self._error("Not found", 404)

            elif method == "POST":
                if path == "/api/entry":
                    self._api_add_entry(project, body)
                elif len(seg) == 4 and seg[1] == "conflicts" and seg[3] == "resolve":
                    self._api_resolve_conflict(seg[2], project, body)
                elif path == "/api/translate":
                    self._api_translate(project, body)
                elif path == "/api/ops/decay":
                    self._api_op_decay(project, body)
                elif path == "/api/ops/deduplicate":
                    self._api_op_deduplicate(project, body)
                elif path == "/api/ops/render_wiki":
                    self._api_op_render_wiki(project)
                elif path == "/api/ops/lint":
                    self._api_op_lint(project)
                else:
                    self._error("Not found", 404)

            elif method == "PATCH":
                if len(seg) == 3 and seg[1] == "entry":
                    self._api_update_entry(seg[2], project, body)
                else:
                    self._error("Not found", 404)

        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self._client_gone = True  # client vanished; don't try to respond
        except Exception as exc:
            if not getattr(self, "_client_gone", False):
                self._error(f"Internal error: {exc}", 500)
        finally:
            self._json = _orig_json  # always restore
            _audit("http", method, path,
                   {k: v for k, v in body.items() if k != "password"} if body else {},
                   _status_holder[0],
                   (_time.perf_counter() - _t0) * 1000,
                   self._project(qs))

    # ── API handlers ────────────────────────────────────────────────────────

    def _api_entries(self, project, qs: dict):
        eng = _engine(project)
        memory = eng._read_memory()

        type_   = self._qs1(qs, "type", "")
        status  = self._qs1(qs, "status", "")
        q       = self._qs1(qs, "q", "").lower()
        file_   = self._qs1(qs, "file", "").lower()
        tag     = self._qs1(qs, "tag", "").lower()

        results = []
        for e in memory:
            if type_   and e.get("type")   != type_:    continue
            if status  and e.get("status") != status:   continue
            if file_   and not any(file_ in f.lower() for f in e.get("files") or []):
                continue
            if tag and not any(tag in t.lower() for t in e.get("tags") or []):
                continue
            if q:
                text = " ".join(filter(None, [
                    e.get("description", ""), e.get("cause", ""),
                    e.get("fix", ""), " ".join(e.get("decisions") or []),
                ])).lower()
                if q not in text:
                    continue
            results.append(e)

        results.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        self._json(results)

    def _api_get_entry(self, entry_id: str, project):
        eng = _engine(project)
        for e in eng._read_memory():
            if e.get("id") == entry_id:
                self._json(e)
                return
        self._error(f"Entry {entry_id!r} not found", 404)

    def _api_add_entry(self, project, body: dict):
        eng = _engine(project)
        with self._lock:
            result = eng.add_memory(body)
        self._json(result, 201)

    def _api_update_entry(self, entry_id: str, project, body: dict):
        eng = _engine(project)
        result: dict = {}
        with self._lock:
            if "status" in body:
                result["status_result"] = eng.update_status(
                    entry_id, body["status"], body.get("reason", ""))
            if "confidence" in body:
                result["confidence_result"] = eng.update_confidence(
                    entry_id, float(body["confidence"]), body.get("reason", ""))
            if "pinned" in body:
                result["pinned_result"] = eng.set_pinned(entry_id, bool(body["pinned"]))
            if "scope" in body:
                result["scope_result"] = eng.set_scope(entry_id, str(body["scope"]))
            if "tags" in body:
                memory = eng._read_memory()
                for e in memory:
                    if e.get("id") == entry_id:
                        e["tags"] = list(body["tags"])
                        eng.storage.write("memory.json", memory)
                        result["tags_result"] = {"updated": True, "tags": e["tags"]}
                        break
        self._json(result)

    def _api_conflicts(self, project):
        eng = _engine(project)
        self._json(eng.list_conflicts())

    def _api_resolve_conflict(self, conflict_id: str, project, body: dict):
        action = body.get("action", "")
        if action not in ("supersede_a", "supersede_b", "merge", "dismiss"):
            self._error("action must be supersede_a|supersede_b|merge|dismiss", 400)
            return
        eng = _engine(project)
        with self._lock:
            result = eng.resolve_conflict(conflict_id, action, body.get("reason", ""))
            eng.heal_orphaned_conflict_entries()   # the entry that stays becomes active again
        self._json(result)

    # Translations are asked for by entry id, never by text: a page of another
    # site that reaches this server cannot make the agent work on its own texts.
    def _api_translations(self, project, lang: str):
        if lang not in translate.LANGUAGES:
            self._error("Unknown language", 400)
            return
        entries = _engine(project)._read_memory()
        known = translate.Translator(DATA_DIR / "translations.db").known(
            (t for e in entries for t in translate.entry_texts(e)), lang)
        views = {e["id"]: translate.entry_view(e, known) for e in entries if e.get("id")}
        self._json({i: v for i, v in views.items() if v})

    def _api_translate(self, project, body: dict):
        lang, ids = body.get("lang"), body.get("ids")
        if lang not in translate.LANGUAGES or not isinstance(ids, list) or not 0 < len(ids) <= 10:
            self._error("lang and 1 to 10 ids expected", 400)
            return
        entries = [e for e in _engine(project)._read_memory() if e.get("id") in ids]
        try:
            known = translate.Translator(DATA_DIR / "translations.db").translate(
                (t for e in entries for t in translate.entry_texts(e)), lang)
        except translate.TranslateError as exc:
            self._error(str(exc), 503)
            return
        self._json({e["id"]: translate.entry_view(e, known) for e in entries})

    def _api_stats(self, project):
        eng = _engine(project)
        memory = eng._read_memory()

        by_type: dict = {}
        by_status: dict = {}
        total_conf = 0.0
        by_date: dict = {}
        file_counts: dict = {}
        tag_counts: dict = {}
        conf_buckets = [0] * 10  # 0.0–1.0 in tenths

        archived_count = 0
        for e in memory:
            t = e.get("type", "note")
            by_type[t] = by_type.get(t, 0) + 1
            s = e.get("status", "active")
            by_status[s] = by_status.get(s, 0) + 1
            # Archived entries (floor + long-unused) are excluded from the
            # confidence picture — they'd drag the averages into meaninglessness.
            if "archived" in (e.get("tags") or []):
                archived_count += 1
            else:
                conf = float(e.get("confidence") or 0.5)
                total_conf += conf
                conf_buckets[min(int(conf * 10), 9)] += 1
            date = (e.get("timestamp") or "")[:10]
            if date:
                by_date[date] = by_date.get(date, 0) + 1
            for f in e.get("files") or []:
                file_counts[f] = file_counts.get(f, 0) + 1
            for tag in e.get("tags") or []:
                if not tag.startswith("project:"):
                    tag_counts[tag] = tag_counts.get(tag, 0) + 1

        n = len(memory)
        n_scored = n - archived_count
        avg_conf = round(total_conf / n_scored, 3) if n_scored else 0.0

        today = datetime.now(timezone.utc).date()
        entries_per_day = [
            {
                "date":  (today - timedelta(days=i)).isoformat(),
                "count": by_date.get((today - timedelta(days=i)).isoformat(), 0),
            }
            for i in range(29, -1, -1)
        ]

        top_files = sorted(file_counts.items(), key=lambda x: -x[1])[:10]
        top_tags  = sorted(tag_counts.items(),  key=lambda x: -x[1])[:15]
        open_conflicts = len(eng.list_conflicts())     # the same pairs as on the Conflicts page
        linked = sum(
            1 for e in memory
            if (e.get("depends_on") or e.get("required_by"))
        )

        # Read/write ratio: is accumulated memory actually being recalled?
        # (Audit across all projects found 8 reads vs ~390 writes — a memory
        # that is only written is dead weight; this KPI keeps the loop honest.)
        reads = writes = 0
        try:
            log = eng.storage.read("activity_log.json", default=[])
            for a in (log if isinstance(log, list) else []):
                action = (a.get("action") or "").lower()
                # inject_context = the SessionStart hook read (primary channel)
                if "query" in action or "recent" in action or "inject" in action:
                    reads += 1
                elif action == "add_memory":
                    writes += 1
        except Exception:
            pass

        self._json({
            "total":                 n,
            "by_type":               by_type,
            "by_status":             by_status,
            "avg_confidence":        avg_conf,
            "open_conflicts":        open_conflicts,
            "entries_per_day":       entries_per_day,
            "top_files":             [{"file": f, "count": c} for f, c in top_files],
            "confidence_histogram":  conf_buckets,
            "top_tags":              [{"tag": t, "count": c} for t, c in top_tags],
            "linked_entries":        linked,
            "reads":                 reads,
            "writes":                writes,
            "archived":              archived_count,
        })

    def _api_file_summary(self, project, file_path: str):
        if not file_path:
            self._error("file parameter required", 400)
            return
        eng = _engine(project)
        result = eng.summarize_file(file_path)
        memory = eng._read_memory()
        entries = sorted(
            [e for e in memory if file_path in (e.get("files") or [])],
            key=lambda x: x.get("timestamp", ""),
            reverse=True,
        )
        self._json({**result, "entries": entries})

    def _api_graph(self, project):
        eng = _engine(project)
        memory = eng._read_memory()

        linked_ids: set = set()
        for e in memory:
            if e.get("depends_on") or e.get("required_by"):
                linked_ids.add(e.get("id", ""))
                for d in e.get("depends_on") or []:
                    linked_ids.add(d)
                for r in e.get("required_by") or []:
                    linked_ids.add(r)

        nodes = []
        edges = []
        for e in memory:
            eid = e.get("id", "")
            if eid in linked_ids or e.get("type") == "decision":
                nodes.append({
                    "id":         eid,
                    "label":      (e.get("description") or "")[:55],
                    "description": e.get("description") or "",
                    "type":       e.get("type", "note"),
                    "status":     e.get("status", "active"),
                    "confidence": float(e.get("confidence") or 0.5),
                    "files":      (e.get("files") or [])[:3],
                    "tags":       [t for t in (e.get("tags") or [])
                                   if not t.startswith("project:")],
                })
            for dep_id in (e.get("depends_on") or []):
                edges.append({"from": eid, "to": dep_id})

        self._json({"nodes": nodes, "edges": edges})

    def _api_suggest_links(self, entry_id: str, project):
        eng = _engine(project)
        try:
            suggestions = eng.suggest_links(entry_id)
            self._json(suggestions)
        except KeyError:
            self._error(f"Entry {entry_id!r} not found", 404)

    # ── Operations ──────────────────────────────────────────────────────────

    def _api_op_decay(self, project, body: dict):
        eng = _engine(project)
        with self._lock:
            result = eng.decay(
                dry_run=bool(body.get("dry_run", True)),
                half_life_days=float(body.get("half_life_days", 60)),
                min_confidence=float(body.get("min_confidence", MIN_CONFIDENCE)),
            )
        self._json(result)

    def _api_op_deduplicate(self, project, body: dict):
        eng = _engine(project)
        with self._lock:
            result = eng.deduplicate(
                dry_run=bool(body.get("dry_run", True)),
                threshold=float(body.get("threshold", 0.88)),
            )
        self._json(result)

    def _api_op_render_wiki(self, project):
        eng = _engine(project)
        with self._lock:
            result = eng.render_wiki_md()
        self._json(result)

    def _api_op_lint(self, project):
        from core.lint import Linter
        result = Linter(_data_dir(project)).run()
        self._json(result)

    # ── Static file serving ─────────────────────────────────────────────────

    def _sse_log_stream(self) -> None:
        """Server-Sent Events stream for the real-time log tab.

        Sends every new event; the past ones come from /api/log/entries.
        Stays open until the client disconnects (broken pipe).
        Each event is: ``data: <json>\\n\\n``.

        Multiple concurrent clients are supported with a max limit to prevent
        resource exhaustion.
        """
        global _sse_client_counter

        # Check if we're at capacity
        with _sse_client_lock:
            if len(_sse_clients) >= _sse_max_clients:
                self.send_response(503)  # Service Unavailable
                self.send_header("Content-Type", "text/plain")
                self.send_header("Retry-After", "30")
                self.end_headers()
                self.wfile.write(b"Too many concurrent log streams. Try again later.")
                return

            # Allocate a new client ID and queue
            _sse_client_counter += 1
            client_id = _sse_client_counter
            q: _queue.Queue = _queue.Queue(maxsize=200)
            _sse_clients.append((q, client_id))

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()

            # Stream live events
            while True:
                try:
                    data = q.get(timeout=25)  # increased timeout
                    self.wfile.write(("data: " + data + "\n\n").encode("utf-8", "replace"))
                    self.wfile.flush()
                except _queue.Empty:
                    # Keepalive comment to prevent proxy timeouts
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            pass  # Client disconnected
        finally:
            # Clean up this client
            with _sse_client_lock:
                _sse_clients[:] = [(q_, cid) for q_, cid in _sse_clients if cid != client_id]

    def _serve_static(self, path: str):
        if path in ("/", ""):
            path = "/index.html"
        rel = unquote(path).lstrip("/")
        target = (UI_DIR / rel).resolve()
        try:
            try:
                target.relative_to(UI_DIR.resolve())
            except ValueError:
                self.send_response(403)
                self.end_headers()
                return
            if not target.is_file():
                self.send_response(404)
                self.end_headers()
                return
            body = target.read_bytes()
            ct = CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self._client_gone = True

    # ── Helpers ─────────────────────────────────────────────────────────────

    def _project(self, qs: dict) -> str | None:
        return self._qs1(qs, "project", None) or self.__class__.default_project

    def _qs1(self, qs: dict, key: str, default):
        vals = qs.get(key)
        return vals[0] if vals else default

    def _json(self, data, status: int = 200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8", "replace")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            # Client closed the tab / aborted the request mid-response.
            # Nothing left to send to — drop quietly instead of a traceback.
            self._client_gone = True

    def _error(self, msg: str, status: int = 400):
        self._json({"error": msg}, status)

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length == 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8")
            # Half characters (a lone \udc8f) can be neither stored nor sent: one of
            # them in the log ring made the whole Live log fail.
            return json.loads(json.dumps(json.loads(raw), ensure_ascii=False)
                              .encode("utf-8", "replace"))
        except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
            return {}


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def make_handler(project: str | None):
    class BoundHandler(MemoryHandler):
        default_project = project
    return BoundHandler


class DashboardServer(ThreadingHTTPServer):
    # allow_reuse_address=False so a second launch fails fast on Windows instead
    # of silently co-binding to the same port (which routes requests
    # nondeterministically between processes — the classic "unstable server").
    allow_reuse_address = False
    daemon_threads = True
    # The default queue of 5 refuses connections when a few tabs load at once:
    # each one asks for a dozen files, and a missing script leaves a dead page.
    request_queue_size = 128


_EMBED_LOCK = threading.Lock()
_DAEMON_STATE = DATA_DIR / "daemon.json"
_MODEL_IDLE_UNLOAD_S = 30 * 60
_MAINTENANCE_EVERY_S = 6 * 3600


def _project_upkeep(eng: MemoryEngine, slug: str) -> None:
    """Keep a store in step with its project folder: which entries talk about
    deleted code, and which of Claude Code's own notes are new or changed."""
    from core import native_memory, verify
    from core.gitinfo import project_path
    root = project_path(slug)
    if root is None:
        return
    try:
        verify.run(eng.storage, slug, root)
    except Exception:
        pass
    try:
        folder = native_memory.folder_for(root)
        if folder is not None:
            with _EMBED_LOCK:
                native_memory.sync(eng, folder)
    except Exception:
        pass


def _start_daemon_services(port: int) -> None:
    """Background duties of the memory daemon. Every dashboard instance is
    also the daemon: it advertises itself, keeps the embedding models warm
    while they are in use, and runs store maintenance on a timer so upkeep no
    longer depends on somebody writing or querying."""
    import atexit
    from core import daemon_client, embeddings

    try:
        _DAEMON_STATE.write_text(json.dumps({
            "pid": os.getpid(), "port": port, "api_version": daemon_client.API_VERSION,
            "started": datetime.now(timezone.utc).isoformat(),
        }), encoding="utf-8")
        atexit.register(lambda: _DAEMON_STATE.unlink(missing_ok=True))
    except OSError:
        pass

    def _warm():
        try:
            with _EMBED_LOCK:
                embeddings.encode_raw(embeddings.RET_MODEL, ["warm up"])
                nearness._generic_centre()
                embeddings.encode_raw(embeddings.SIM_MODEL, ["warm up"])
        except Exception:
            pass

    def _housekeeping():
        last_maintenance = _time.time() - _MAINTENANCE_EVERY_S + 300  # first run after 5 min
        while True:
            _time.sleep(60)
            try:
                if embeddings.models_loaded() and embeddings.idle_seconds() > _MODEL_IDLE_UNLOAD_S:
                    with _EMBED_LOCK:
                        embeddings.unload_models()
                if _time.time() - last_maintenance >= _MAINTENANCE_EVERY_S:
                    last_maintenance = _time.time()
                    from core.storage import has_store
                    dirs = [DATA_DIR] + ([d for d in (DATA_DIR / "projects").iterdir() if d.is_dir()]
                                         if (DATA_DIR / "projects").exists() else [])
                    for d in dirs:
                        if has_store(d):
                            try:
                                eng = MemoryEngine(d)
                                eng.run_daily_maintenance()
                                _project_upkeep(eng, d.name)
                                with _EMBED_LOCK:
                                    eng.warm_embeddings()
                            except Exception:
                                pass
            except Exception:
                pass

    threading.Thread(target=_warm, daemon=True).start()
    threading.Thread(target=_housekeeping, daemon=True).start()


def main():
    parser = argparse.ArgumentParser(
        description="AI Memory System — local HTML dashboard server",
    )
    parser.add_argument("--project", "-p", default=None, metavar="NAME",
                        help="Default project (e.g. my_app)")
    parser.add_argument("--port", type=int, default=5001,
                        help="Listen port (default: 5001)")
    parser.add_argument("--no-browser", action="store_true",
                        help="Do not open browser automatically")
    parser.add_argument("--daemon", action="store_true",
                        help="Run as the background memory daemon (started by hooks)")
    args = parser.parse_args()

    url = f"http://localhost:{args.port}"

    # Single-instance guard: if the port is already taken, assume a dashboard is
    # already running and just point the user at it (don't spawn a duplicate).
    try:
        server = DashboardServer(("127.0.0.1", args.port), make_handler(args.project))
    except OSError as exc:
        # WinError 10048 / errno 98 / 48 — address already in use.
        print(f"  A dashboard is already running on {url} (port in use).")
        print(f"  Open {url} in your browser, or stop the other instance first.")
        if not args.no_browser:
            webbrowser.open(url)
        sys.exit(0)

    print(f"  AI Memory System  →  {url}")
    if args.project:
        print(f"  Default project   →  {args.project}")
    print("  Press Ctrl+C to stop.\n")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    _start_daemon_services(args.port)
    threading.Thread(target=_follow_memory_events, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
