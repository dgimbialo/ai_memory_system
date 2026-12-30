"""The dashboard server: live log from the stores, entry actions, texts of the UI."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import server
from core.engine import MemoryEngine
from core.storage import Storage, tail_events

UI = Path(__file__).resolve().parent.parent / "ui"


def _entry(eid, **kw):
    return {"id": eid, "type": "note", "status": "active", "description": f"note {eid}", "files": [], "functions": [],
            "tags": [], "confidence": 0.6, "timestamp": "2026-12-01T10:00:00+00:00", **kw}


@pytest.fixture
def web(tmp_path, monkeypatch):
    """(call, folder of the project "shop") on a free port."""
    monkeypatch.setattr(server, "DATA_DIR", tmp_path)
    folder = tmp_path / "projects" / "shop"
    folder.mkdir(parents=True)
    httpd = server.DashboardServer(("127.0.0.1", 0), server.make_handler(None))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}/api/"

    def call(method, path, body=None):
        req = urllib.request.Request(base + path + ("&" if "?" in path else "?") + "project=shop", method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    call.base = base
    yield call, folder
    httpd.shutdown()
    httpd.server_close()


class TestTailEvents:
    def test_last_and_newer(self, tmp_path):
        st = Storage(tmp_path)
        for i in range(5):
            st.append_log("activity_log.json", {"timestamp": f"2026-12-01T10:00:0{i}", "action": "a", "n": i})
        last = tail_events(tmp_path, None, 2)
        assert [d["n"] for _, d in last] == [3, 4]
        assert [d["n"] for _, d in tail_events(tmp_path, last[0][0])] == [4]

    def test_never_creates_a_store(self, tmp_path):
        assert tail_events(tmp_path) == []
        assert list(tmp_path.iterdir()) == []


class TestLiveLog:
    def test_sources(self, web):
        call, folder = web
        st = Storage(folder)
        for a in ("mcp:memory_query", "inject_context", "add_memory"):
            st.append_log("activity_log.json", {"timestamp": "2026-12-01T10:00:00", "action": a, "affected": ["x"]})
        got = {e["action"]: e for e in call("GET", "log/entries") if e["source"] != "http"}
        assert {a: e["source"] for a, e in got.items()} == {
            "mcp:memory_query": "mcp", "inject_context": "hook", "add_memory": "memory"}
        assert got["add_memory"]["project"] == "shop" and got["add_memory"]["body"] == {"affected": ["x"]}

    def test_event_of_another_process_is_streamed(self, web, monkeypatch):
        call, folder = web
        st = Storage(folder)
        st.append_log("activity_log.json", {"timestamp": "t0", "action": "old"})
        real_sleep = time.sleep
        monkeypatch.setattr(server._time, "sleep", lambda s: real_sleep(min(s, 0.05)))
        with urllib.request.urlopen(call.base + "log/stream", timeout=10) as stream:
            assert stream.readline().startswith(b":")
            threading.Thread(target=server._follow_memory_events, args=(0.05,), daemon=True).start()
            real_sleep(0.6)
            st.append_log("activity_log.json", {"timestamp": "t1", "action": "mcp:memory_add"})
            for line in stream:
                if line.startswith(b"data:"):
                    e = json.loads(line[5:])
                    if e["source"] != "http":
                        break
        assert (e["action"], e["source"], e["project"]) == ("mcp:memory_add", "mcp", "shop")

    def test_many_tabs_can_connect_at_once(self):
        assert server.DashboardServer.request_queue_size >= 64


class TestActions:
    def test_pin_and_scope(self, web):
        call, folder = web
        Storage(folder).write("memory.json", [_entry("aaaa00000001", type="rule", tags=["archived"])])
        call("PATCH", "entry/aaaa00000001", {"pinned": True, "scope": "topic"})
        e = call("GET", "entry/aaaa00000001")
        assert e["scope"] == "topic" and e["tags"] == ["pinned"]
        call("PATCH", "entry/aaaa00000001", {"pinned": False})
        assert call("GET", "entry/aaaa00000001")["tags"] == []

    def test_kept_side_of_a_conflict_is_active_again(self, web):
        call, folder = web
        st = Storage(folder)
        st.write("memory.json", [_entry("aaaa00000001", status="conflict"), _entry("bbbb00000002", status="conflict")])
        st.write("conflicts.json", [{"id": "c1", "entry_a": "aaaa00000001", "entry_b": "bbbb00000002", "reason": "r"}])
        call("POST", "conflicts/c1/resolve", {"action": "supersede_b"})
        assert call("GET", "entry/aaaa00000001")["status"] == "active"
        assert call("GET", "entry/bbbb00000002")["status"] == "superseded"
        assert call("GET", "conflicts") == []

    def test_badge_counts_what_the_page_shows(self, web):
        call, folder = web
        st = Storage(folder)
        st.write("memory.json", [_entry("aaaa00000001", status="conflict"), _entry("bbbb00000002", status="superseded")])
        st.write("conflicts.json", [{"id": "c1", "entry_a": "aaaa00000001", "entry_b": "bbbb00000002", "reason": "r"}])
        assert call("GET", "stats")["open_conflicts"] == len(call("GET", "conflicts")) == 0

    def test_settings_without_effect_are_gone(self, web):
        with pytest.raises(urllib.error.HTTPError) as err:
            web[0]("GET", "settings")
        assert err.value.code == 404


def test_decay_floor_is_the_same_everywhere():
    import inspect
    from core.decay import MIN_CONFIDENCE
    assert inspect.signature(MemoryEngine.decay).parameters["min_confidence"].default == MIN_CONFIDENCE


class TestUi:
    def _texts(self):
        src = (UI / "translations.js").read_text(encoding="utf-8")
        en, uk = src.split("\n  uk: {")
        keys = lambda s: re.findall(r"^    '([^']+)':", s, re.M)  # noqa: E731
        return keys(en), keys(uk)

    def test_both_languages_have_every_text(self):
        en, uk = self._texts()
        assert set(en) == set(uk)
        assert len(en) == len(set(en)) and len(uk) == len(set(uk))

    def test_every_used_text_exists(self):
        en = set(self._texts()[0])
        html = (UI / "index.html").read_text(encoding="utf-8")
        used = set(re.findall(r'data-i18n(?:-\w+)?="([^"]+)"', html))
        for f in UI.glob("*.js"):
            used |= set(re.findall(r"\btn?\('([\w.:]+)'", f.read_text(encoding="utf-8")))
        assert used - en == set()

    def test_every_script_exists(self):
        for f in UI.glob("*.js"):
            for name in re.findall(r"from '\./([\w.]+)'", f.read_text(encoding="utf-8")):
                assert (UI / name).exists(), f"{f.name} -> {name}"
