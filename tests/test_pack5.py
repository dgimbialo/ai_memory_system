"""Pack 5 (audit #5): memory per file, rules by topic, silent headless runs,
hand-off, index-first search, verification, cards, failures, native import,
usefulness."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import connect
import mcp_server
from core import file_recall, handoff, hook_gate, native_memory, rules, usefulness, verify
from core.context_injector import _build_summary, _card_chore, _handoff_lines
from core.engine import MemoryEngine
from core.filematch import file_tokens, norm, same_file
from core.recall import recall_for_prompt, select
from core.storage import Storage

ROOT = Path(__file__).resolve().parent.parent


def _entry(i, **kw):
    e = {"id": f"id{i:010d}", "type": "note", "status": "active", "description": f"note number {i}",
         "files": [], "functions": [], "tags": [], "confidence": 0.6,
         "timestamp": (datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=i)).isoformat()}
    e.update(kw)
    return e


def _store(tmp_path, entries):
    st = Storage(tmp_path)
    st.write("memory.json", entries)
    return st


@pytest.fixture
def mcp(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "_ENGINE", MemoryEngine(tmp_path))
    monkeypatch.setattr(mcp_server, "_SESSION_RECALLS", {})
    monkeypatch.setattr(mcp_server, "_TIPS_GIVEN", set())
    mcp_server._AFFECTED.clear()
    return mcp_server


# ── 3. headless runs ──────────────────────────────────────────────────────────

class TestHookGate:
    @pytest.mark.parametrize("env,reason", [
        ({}, ""), ({"CLAUDE_CODE_ENTRYPOINT": "cli"}, ""),
        ({"CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}, ""),
        ({"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, "headless"),
        ({"CLAUDE_CODE_ENTRYPOINT": "sdk-py"}, "headless"),
        ({"CLAUDE_CODE_ENTRYPOINT": "sdk-cli", "AI_MEMORY_HEADLESS": "1"}, ""),
        ({"CLAUDE_CODE_ENTRYPOINT": "cli", "AI_MEMORY_DISABLE": "1"}, "disabled"),
    ])
    def test_reason(self, env, reason):
        assert hook_gate.skip_reason(env) == reason

    @pytest.mark.parametrize("hook", ["context_injector", "prompt_recall", "file_recall", "session_end"])
    def test_every_hook_is_silent_when_headless(self, hook):
        import os
        r = subprocess.run([sys.executable, str(ROOT / "core" / f"{hook}.py"), "--project", "no_such_project"],
                           input=b'{"prompt": "x", "source": "startup"}', capture_output=True, timeout=30,
                           env={**os.environ, "CLAUDE_CODE_ENTRYPOINT": "sdk-cli"})
        assert (r.returncode, r.stdout) == (0, b"")


# ── paths ─────────────────────────────────────────────────────────────────────

class TestFileMatch:
    @pytest.mark.parametrize("entry,target,ok", [
        ("core/recall.py", r"D:\proj\core\recall.py", True),
        ("recall.py", r"D:\proj\core\recall.py", True),
        (r"D:\proj\core\recall.py:120", "d:/proj/core/recall.py", True),
        ("/d/proj/core/recall.py", r"D:\proj\core\recall.py", True),
        (r"E:\copy\core\recall.py", r"D:\proj\core\recall.py", True),
        ("other/recall.py", r"D:\proj\core\recall.py", False),
        ("core/recall.pyc", r"D:\proj\core\recall.py", False),
        ("recall.py", "xrecall.py", False),
        (r"E:\copy\tools\main.py", r"D:\proj\main.py", False),
    ])
    def test_same_file(self, entry, target, ok):
        assert same_file(entry, target, r"D:\proj") is ok

    def test_norm_and_tokens(self):
        assert norm("./A\\B.cpp:12-40") == "a/b.cpp"
        assert file_tokens('grep -n x "src/A.cpp" && cat B.h | head') == ["a.cpp", "b.h"]


# ── 1. memory per file ────────────────────────────────────────────────────────

class TestFileRecall:
    def _call(self, tmp_path, tool="Read", session="s1", **inp):
        extra = {k: inp.pop(k) for k in ("agent_id",) if k in inp}
        return file_recall.recall_for_tool(tmp_path, {
            "tool_name": tool, "tool_input": inp, "session_id": session, **extra}, r"D:\proj")

    def test_once_per_session_and_logged(self, tmp_path):
        st = _store(tmp_path, [_entry(1, files=["core/a.py"], description="a.py must keep its lock"),
                               _entry(2, files=["core/b.py"])])
        text = self._call(tmp_path, file_path=r"D:\proj\core\a.py")
        assert "must keep its lock" in text and "note number 2" not in text
        assert self._call(tmp_path, file_path=r"D:\proj\core\a.py") == ""
        assert self._call(tmp_path, session="s2", file_path=r"D:\proj\core\a.py")
        assert self._call(tmp_path, agent_id="sub", file_path=r"D:\proj\core\a.py")   # own context
        ev = st.events_since("", ["inject_file_recall"])
        assert len(ev) == 3 and ev[0]["chars"] == len(text) and ev[0]["affected"] == ["id0000000001"]

    def test_silent_for_unknown_files_and_empty_store(self, tmp_path):
        assert self._call(tmp_path / "none", file_path="x.py") == ""
        assert not (tmp_path / "none").exists()
        _store(tmp_path, [_entry(1, files=["a.py"])])
        assert self._call(tmp_path, file_path="zzz.py") == ""
        assert self._call(tmp_path, tool="Bash", command="ls -la") == ""
        assert self._call(tmp_path, tool="WebFetch", url="http://a.py") == ""

    def test_shell_command_names_a_file(self, tmp_path):
        _store(tmp_path, [_entry(1, files=["src/a.py"], description="the a module")])
        assert "the a module" in self._call(tmp_path, tool="Bash", command="sed -n 1,20p src/a.py")

    def test_order_limit_and_marks(self, tmp_path):
        es = [_entry(i, files=["a.py"]) for i in range(1, 7)]
        es += [_entry(10, files=["a.py"], type="rule", description="USER RULE (2026-12-01): never sort here"),
               _entry(11, files=["a.py"], tags=["card"], description="CARD a.py", fix="how it works now"),
               _entry(12, files=["a.py"], tags=["failed-attempt"], description="caching by path"),
               _entry(13, files=["a.py"], status="superseded", description="old truth"),
               _entry(14, files=["a.py"], tags=["archived"], description="archived thing")]
        _store(tmp_path, es)
        lines = self._call(tmp_path, file_path="a.py").splitlines()
        assert "(3 of 9;" in lines[0]
        assert "(CARD," in lines[1] and "how it works now" in lines[2]
        assert "(RULE," in lines[3] and lines[3].endswith("never sort here")
        assert "TRIED, DID NOT WORK" in lines[4]

    def test_edit_adds_the_edited_function_only(self, tmp_path):
        es = [_entry(i, files=["a.py"], type="decision") for i in range(1, 5)]
        es.append(_entry(9, files=["a.py"], functions=["Foo::pairNotes"], description="pairing", confidence=0.2))
        _store(tmp_path, es)
        assert "pairing" not in self._call(tmp_path, file_path="a.py")
        second = self._call(tmp_path, tool="Edit", file_path="a.py", old_string="pairNotes(x)", new_string="y")
        assert "pairing" in second and "(1 of 5;" in second

    def test_hot_file_follows_the_prompt(self, tmp_path):
        es = [_entry(i, files=["a.py"], type="decision") for i in range(1, 30)]
        es[4]["description"] = "quantize grace notes before pairing"
        _store(tmp_path, es)
        recall_for_prompt(tmp_path, None, "fix quantize of grace notes pairing", "other")
        st = Storage(tmp_path)
        assert json.loads(st.meta_get("prompt_rank"))["other"][0] == es[4]["id"]
        first = self._call(tmp_path, session="other", file_path="a.py")
        assert first == "" or "quantize" in first.splitlines()[1]

    def test_missing_function_is_reported(self, tmp_path):
        f = tmp_path / "live.py"
        f.write_text("def kept(): pass\n", encoding="utf-8")
        _store(tmp_path / "s", [_entry(1, files=["live.py"], functions=["goneFunc"], type="rule"),
                                _entry(2, files=["live.py"], functions=["kept"], type="rule")])
        text = self._call(tmp_path / "s", file_path=str(f))
        assert text.count("not in this file now: goneFunc") == 1

    def test_hook_process_prints_protocol_json(self, tmp_path):
        r = subprocess.run([sys.executable, str(ROOT / "core" / "file_recall.py"), "--project", "no_such_project"],
                           input=b"not json", capture_output=True, timeout=30)
        assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")


# ── 2. rules by topic ─────────────────────────────────────────────────────────

class TestRuleScope:
    def test_pinning_takes_an_entry_out_of_the_archive(self, tmp_path):
        eng = MemoryEngine(tmp_path / "s")
        eid = eng.add_memory({"type": "note", "description": "answer in Ukrainian", "tags": ["archived"]})["entry"]["id"]
        assert "### Rules" not in _build_summary(eng.list_memory(), [], "p")
        eng.set_pinned(eid)
        assert "answer in Ukrainian" in _build_summary(eng.list_memory(), [], "p").split("### Rules")[1]

    def test_scope_is_derived_or_stored(self):
        assert rules.scope_of({"type": "rule"}) == "always"
        assert rules.scope_of({"type": "rule", "files": ["a.py"]}) == "topic"
        assert rules.scope_of({"type": "rule", "files": ["a.py"], "scope": "always"}) == "always"

    @pytest.mark.parametrize("text,short", [
        ("USER RULE (2026-12-04, angry, repeated many times): always say what is running", "always say what is running"),
        ("USER RULE 2026-12-05 ~00:40: weekly limit is seventy percent", "weekly limit is seventy percent"),
        ("Never touch the palette: it is closed for good now", "Never touch the palette: it is closed for good now"),
        ("RULE: short", "RULE: short"),
    ])
    def test_short_text_drops_the_label(self, text, short):
        assert rules.short_text({"description": text}) == short

    def _many(self):
        return ([_entry(i, type="rule", description=f"general habit {i}") for i in range(5)]
                + [_entry(100 + i, type="rule", files=["w.cpp"], description=f"window detail {i}") for i in range(30)])

    def test_session_start_shows_general_rules_only(self):
        text = _build_summary(self._many(), [], "p")
        assert text.count("general habit") == 5 and "window detail" not in text
        assert "30 more rules cover single topics" in text

    def test_small_store_shows_all_rules(self):
        es = [_entry(1, type="rule", files=["w.cpp"], description="window detail")]
        assert "window detail" in _build_summary(es, [], "p")
        es[0]["scope"] = "topic"
        assert "window detail" not in _build_summary(es, [], "p")

    def test_topic_rule_comes_with_the_prompt(self):
        es = self._many() + [_entry(500, type="rule", files=["z.cpp"], description="metronome tempo dialog stays narrow")]
        es += [_entry(600 + i, description=f"metronome tempo dialog history {i}") for i in range(4)]
        picked = select(es, "change the metronome tempo dialog", semantic=False)
        shown = [e["id"] for e in picked["strong"] + picked["rules"]]
        assert "id0000000500" in shown

    def test_add_and_set_scope(self, tmp_path, mcp):
        out = mcp._tool_memory_add({"type": "rule", "description": "keep it narrow", "files": ["a.cpp"]})
        assert "Topic rule" in out
        eid = mcp._engine().list_memory()[0]["id"]
        assert "scope=always" in mcp._tool_memory_pin({"id": eid[:8], "scope": "always"})
        assert mcp._engine().list_memory()[0]["scope"] == "always"
        with pytest.raises(ValueError):
            mcp._engine().set_scope(eid, "sometimes")


# ── 4. hand-off ───────────────────────────────────────────────────────────────

class TestHandoff:
    def test_full_once_then_one_line(self, tmp_path):
        eng = MemoryEngine(tmp_path)
        eng.save_handoff(goal="port the importer", state="reader done", next_steps=["write tests", "run them"],
                         decisions=["keep the old API"], failed=["regex parsing"], files=["imp.py"])
        entries = eng.list_memory()
        lines, ids = _handoff_lines(eng.storage, entries, "new")
        text = "\n".join(lines)
        for part in ("port the importer", "reader done", "1. write tests", "2. run them", "keep the old API", "regex parsing"):
            assert part in text
        assert ids == [entries[0]["id"]]
        assert len(_handoff_lines(eng.storage, entries, "new")[0]) > 1     # the same session again (compact)
        assert len(_handoff_lines(eng.storage, entries, "third")[0]) == 1

    def test_newer_replaces_same_stream_only(self, tmp_path):
        eng = MemoryEngine(tmp_path)
        a = eng.save_handoff(goal="one", state="s", task="#11")["entry"]["id"]
        b = eng.save_handoff(goal="two", state="s", task="#22")
        c = eng.save_handoff(goal="one again", state="s", task="#11")
        assert b["replaced"] == [] and c["replaced"] == [a]
        assert [e["description"] for e in handoff.live_notes(eng.list_memory())] == ["HANDOFF: one again", "HANDOFF: two"]

    def test_is_on_top_of_the_injection_and_out_of_prompt_recall(self, tmp_path):
        eng = MemoryEngine(tmp_path)
        eng.save_handoff(goal="port the importer module", state="reader done", next_steps=["x"])
        lines, _ = _handoff_lines(eng.storage, eng.list_memory(), "s")
        text = _build_summary(eng.list_memory(), [], "p", handoffs=lines)
        assert text.index("Hand-off") < text.index("### Stats")
        assert not select(eng.list_memory(), "port the importer module", semantic=False)["strong"]

    def test_goal_required_and_bounded(self, tmp_path):
        with pytest.raises(ValueError):
            MemoryEngine(tmp_path).save_handoff(goal=" ")
        long = {"id": "x" * 12, "description": "HANDOFF: g", "cause": "s" * 9000, "timestamp": ""}
        assert sum(len(l) + 1 for l in handoff.render(long, True)) <= handoff.MAX_CHARS + 120

    def test_context_nudge_once_per_threshold(self, tmp_path):
        st = Storage(tmp_path / "s")
        tr = tmp_path / "t.jsonl"

        def turn(n, side=False):
            return json.dumps({"type": "assistant", "isSidechain": side, "message": {
                "usage": {"input_tokens": 2, "cache_read_input_tokens": n, "cache_creation_input_tokens": 0}}}) + "\n"
        tr.write_text(turn(100_000), encoding="utf-8")
        assert handoff.nudge(st, "a", str(tr)) == ""
        tr.write_text(turn(350_000) + turn(5, side=True) + "{broken\n", encoding="utf-8")
        assert "350k" in handoff.nudge(st, "a", str(tr))
        assert handoff.nudge(st, "a", str(tr)) == ""
        tr.write_text(turn(640_000), encoding="utf-8")
        assert "640k" in handoff.nudge(st, "a", str(tr)) and handoff.nudge(st, "a", str(tr)) == ""
        assert handoff.nudge(st, "a", str(tmp_path / "none")) == ""


# ── 5 + 8. index first, details later; failures ───────────────────────────────

class TestMcpTools:
    def _fill(self, mcp):
        for i in range(8):
            mcp._engine().add_memory({"type": "note", "description": f"parser of the score file part {i} " + "word " * 120,
                                      "fix": "detail " * 60, "files": ["p.cpp"], "tags": [f"step:{i}"]},
                                     detect_conflicts=False)

    def test_query_is_an_index_and_full_on_request(self, mcp):
        self._fill(mcp)
        short = mcp._tool_memory_query({"query": "parser of the score file"})
        full = mcp._tool_memory_query({"query": "parser of the score file", "detail": "full"})
        assert short.count("•") == full.count("•") == 6
        assert len(short) < 2700 < len(full)
        assert len(mcp._AFFECTED) == 12

    def test_get_prints_everything(self, mcp):
        mcp._tool_memory_add({"type": "bug_fix", "description": "crash on open", "cause": "null part", "fix": "guard " * 90,
                              "tried": ["resetting the cache: no effect"], "files": ["a.cpp"]})
        e = mcp._engine().list_memory()[0]
        text = mcp._tool_memory_get({"ids": [e["id"][:8], "ffffffff"]})
        for part in ("crash on open", "null part", "resetting the cache: no effect", "a.cpp", "[ffffffff] not found"):
            assert part in text
        assert text.count("guard") == 90
        assert mcp._AFFECTED == [e["id"]]
        assert mcp._tool_memory_get({}).startswith("Error")

    def test_failed_attempt_is_tagged_and_shown(self, mcp):
        mcp._tool_memory_add({"type": "note", "description": "render through OpenGL widget", "failed": True})
        e = mcp._engine().list_memory()[0]
        assert "failed-attempt" in e["tags"]
        assert "DID NOT WORK" in mcp._tool_memory_query({"query": "render through OpenGL widget"})

    def test_asks_for_failures_once(self, mcp):
        first = mcp._tool_memory_add({"type": "bug_fix", "description": "first thing", "cause": "c", "fix": "f"})
        second = mcp._tool_memory_add({"type": "bug_fix", "description": "unrelated second", "cause": "c", "fix": "f"})
        assert "did not work" in first and "did not work" not in second

    def test_every_tool_is_described_and_dispatched(self):
        assert {t["name"] for t in mcp_server.TOOLS} == set(mcp_server._DISPATCH)

    def test_call_is_logged_with_ids_and_size(self, mcp, monkeypatch):
        self._fill(mcp)
        sent = []
        monkeypatch.setattr(mcp, "_send", sent.append)
        mcp._handle({"id": 1, "method": "tools/call", "params": {
            "name": "memory_query", "arguments": {"query": "parser of the score file"}}})
        ev = mcp._engine().storage.events_since("", ["mcp:memory_query"])[-1]
        assert len(ev["affected"]) == 6 and ev["chars"] == len(sent[0]["result"]["content"][0]["text"])


# ── 6. verification ───────────────────────────────────────────────────────────

class TestVerify:
    @pytest.fixture
    def repo(self, tmp_path):
        r = tmp_path / "repo"
        r.mkdir()

        def git(*a):
            subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                           check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        (r / "kept.py").write_text("def alive(): pass\n")
        (r / "moved.py").write_text("x")
        (r / "dead.py").write_text("x")
        (r / "side.py").write_text("x")
        git("add", "."); git("commit", "-qm", "1")
        git("branch", "other")
        (r / "sub").mkdir()
        git("mv", "moved.py", "sub/moved.py")
        git("rm", "-q", "dead.py", "side.py"); git("commit", "-qm", "2")
        git("checkout", "-q", "other"); git("rm", "-q", "dead.py"); git("commit", "-qm", "3")
        git("checkout", "-q", "main")
        return r

    def test_only_really_deleted_files_count(self, repo):
        es = [_entry(1, files=["dead.py"]), _entry(2, files=["dead.py", "kept.py"]), _entry(3, files=["moved.py"]),
              _entry(4, files=["side.py"]), _entry(5, files=["never_in_git.py"]),
              _entry(6, files=["kept.py"], functions=["vanishedFn"]),
              _entry(7, files=["kept.py"], functions=["Mod::alive", "vanishedFn"]),
              _entry(8, files=["kept.py"], functions=["branchFn"], branch="other")]
        r = verify.scan(repo, es)
        assert list(r["gone"]) == ["id0000000001"] and r["changed"] == {"id0000000006": ["vanishedFn"]}

    def test_no_git_no_verdict(self, tmp_path):
        assert verify.scan(tmp_path, [_entry(1, files=["a.py"])]) is None

    def test_gone_entries_are_not_volunteered(self, repo, tmp_path):
        es = [_entry(1, files=["dead.py"], description="quantize grace ordering bug"),
              _entry(2, files=["dead.py"], type="rule", description="quantize grace ordering rule")]
        st = _store(tmp_path / "s", es)
        assert len(verify.run(st, "x", repo)["gone"]) == 2
        text = recall_for_prompt(tmp_path / "s", None, "quantize grace ordering", "s")
        assert "ordering rule" in text and "ordering bug" not in text
        assert "file deleted" in verify.mark(verify.load(st), es[0]["id"])
        hidden = set(verify.load(st)["gone"])
        assert "ordering bug" not in _build_summary(es, [], "p", hidden=hidden)


# ── 7. knowledge cards ────────────────────────────────────────────────────────

class TestCards:
    def _engine(self, tmp_path, n=14):
        eng = MemoryEngine(tmp_path)
        eng.storage.write("memory.json", [_entry(i, files=["hot.cpp"]) for i in range(n)]
                          + [_entry(100, files=["cold.cpp"])])
        return eng

    def test_due_and_single_file_cluster(self, tmp_path):
        eng = self._engine(tmp_path)
        assert eng.card_due() == {"file": "hot.cpp", "count": 14}
        assert eng.card_due(["cold.cpp"]) is None
        got = eng.consolidation_candidates(file=r"D:\x\hot.cpp")
        assert [c["surface"] for c in got] == ["hot.cpp"] and got[0]["existing_cards"] == []
        assert eng.consolidation_candidates(file="cold.cpp") == []

    def test_large_cluster_is_split(self, tmp_path):
        c = self._engine(tmp_path, n=60).consolidation_candidates()[0]
        assert c["count"] == 60 and len(c["entries"]) == 40 and c["entries"][-1]["id"] == "id0000000059"

    def test_chore_once_a_day(self, tmp_path):
        eng = self._engine(tmp_path)
        first = _card_chore(eng.storage, eng.list_memory())
        assert "hot.cpp has 14" in first and _card_chore(eng.storage, eng.list_memory()) == ""

    def test_card_hides_its_sources_from_the_hooks(self, tmp_path, mcp):
        eng = mcp._engine()
        eng.storage.write("memory.json", [_entry(i, files=["hot.cpp"], description=f"tuplet spacing {i}") for i in range(9)])
        listing = mcp._tool_memory_consolidate({"file": "hot.cpp"})
        assert "ids: id000000" in listing
        ids = [e["id"] for e in eng.list_memory()]
        mcp._tool_memory_add({"type": "note", "description": "CARD hot.cpp: tuplet spacing", "fix": "it works so",
                              "files": ["hot.cpp"], "summarizes": ids})
        text = recall_for_prompt(tmp_path, None, "tuplet spacing problem", "s")
        assert text.count("tuplet spacing") == 1 and "CARD hot.cpp" in text
        assert eng.card_due(["hot.cpp"], min_entries=1) is None

    def test_add_suggests_a_card_once(self, mcp):
        mcp._engine().storage.write("memory.json", [_entry(i, files=["hot.cpp"]) for i in range(13)])
        a = mcp._tool_memory_add({"type": "note", "description": "alpha", "files": ["hot.cpp"]})
        b = mcp._tool_memory_add({"type": "note", "description": "beta", "files": ["hot.cpp"]})
        assert "memory_consolidate" in a and "memory_consolidate" not in b


# ── 9. native memory ──────────────────────────────────────────────────────────

NOTE = """---
name: build-by-user
description: "{d}"
metadata:
  node_type: memory
  type: {t}
---

Body about ScoreModel.cpp:12253 and MainFrame/MainWindow.cpp.
"""


class TestNativeImport:
    def test_folder_name(self, tmp_path):
        d = tmp_path / ".claude" / "projects" / "D--WORK-PROJECTS-my-app-x" / "memory"
        d.mkdir(parents=True)
        assert native_memory.folder_for(Path(r"D:\WORK_PROJECTS\my_app.x"), home=tmp_path) == d
        assert native_memory.folder_for(Path(r"D:\other"), home=tmp_path) is None

    def test_copies_are_not_conflicts(self, tmp_path):
        eng = MemoryEngine(tmp_path / "s")
        text = "the score export loses the grace note stem direction"
        eng.add_memory({"type": "bug_fix", "description": text}, detect_conflicts=False)
        eng.add_memory({"type": "bug_fix", "description": text + " again", "tags": ["native-memory"]},
                       detect_conflicts=False)
        assert eng.detect_conflicts() == [] and eng.list_conflicts() == []

    def test_import_update_retire(self, tmp_path):
        src = tmp_path / "memory"
        src.mkdir()
        (src / "MEMORY.md").write_text("- index", encoding="utf-8")
        (src / "a.md").write_text(NOTE.format(d="the user builds in Visual Studio", t="feedback"), encoding="utf-8")
        (src / "b.md").write_text(NOTE.format(d="staff id equals part id", t="project"), encoding="utf-8")
        eng = MemoryEngine(tmp_path / "s")
        assert native_memory.sync(eng, src, dry_run=True)["added"] == ["a", "b"] and eng.list_memory() == []
        assert native_memory.sync(eng, src)["added"] == ["a", "b"]
        by = {e["description"]: e for e in eng.list_memory()}
        rule = by["the user builds in Visual Studio"]
        assert rule["type"] == "rule" and rules.scope_of(rule) == "topic"
        assert rule["files"] == ["ScoreModel.cpp", "MainFrame/MainWindow.cpp"]
        assert native_memory.sync(eng, src)["unchanged"] == 2
        (src / "a.md").write_text(NOTE.format(d="the user builds and signs", t="feedback"), encoding="utf-8")
        (src / "b.md").unlink()
        r = native_memory.sync(eng, src)
        assert r["updated"] == ["a"] and r["retired"] == ["b"]
        state = {e["description"]: e["status"] for e in eng.list_memory()}
        assert state == {"the user builds and signs": "active", "staff id equals part id": "superseded"}

    def test_known_note_is_linked_not_copied(self, tmp_path):
        src = tmp_path / "memory"
        src.mkdir()
        (src / "a.md").write_text(NOTE.format(d="never push without the word of the user", t="feedback"), encoding="utf-8")
        eng = MemoryEngine(tmp_path / "s")
        eng.add_memory({"type": "rule", "description": "never push without the word of the user"})
        r = native_memory.sync(eng, src)
        assert len(r["covered"]) == 1 and len(eng.list_memory()) == 1
        assert native_memory.sync(eng, src)["unchanged"] == 1


# ── 10. usefulness ────────────────────────────────────────────────────────────

class TestUsefulness:
    def test_shown_used_touched(self, tmp_path):
        st = _store(tmp_path, [_entry(i) for i in range(1, 5)])
        t0 = datetime.now(timezone.utc) - timedelta(days=3)

        def ev(action, ids, hours, **kw):
            st.append_log("activity_log.json", {"timestamp": (t0 + timedelta(hours=hours)).isoformat(),
                                                "action": action, "affected": ids, "reason": "", **kw})
        a, b, c, d = (f"id{i:010d}" for i in range(1, 5))
        ev("inject_prompt_recall", [a, b, c, d], 0, chars=800)
        ev("mcp:memory_get", [a], 1, chars=400)
        ev("reinforce", [b], 2, reason="auto: recalled entry's file re-edited")
        ev("reinforce", [c], 30, reason="confirmed via MCP")          # more than a day later
        ev("inject_file_recall", [c], 29, chars=100)
        r = usefulness.report(st, days=30)
        ch = {x["channel"]: x for x in r["channels"]}
        assert (ch["prompt"]["shown"], ch["prompt"]["used"], ch["prompt"]["touched"]) == (4, 1, 1)
        assert ch["prompt"]["used_share"] == 0.5 and ch["prompt"]["tokens"] == 200
        assert (ch["file"]["shown"], ch["file"]["used"]) == (1, 1)
        assert r["useful_share"] == 0.6 and r["tokens"] == 325 and r["live_surfaced"] == 4

    def test_empty_store(self, tmp_path):
        r = usefulness.report(_store(tmp_path, []), 7)
        assert r["useful_share"] == 0 and r["tokens"] == 0


# ── connect.py ────────────────────────────────────────────────────────────────

class TestConnectHook:
    def test_file_hook_is_added_once_and_foreign_hooks_stay(self, tmp_path):
        p = tmp_path / ".claude" / "settings.json"
        p.parent.mkdir()
        mine = {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-check"}]}
        p.write_text(json.dumps({"hooks": {"PreToolUse": [mine]}, "model": "x"}), encoding="utf-8")
        for _ in range(2):
            connect._connect_claude_code(tmp_path, "py.exe", "proj")
        cfg = json.loads(p.read_text(encoding="utf-8"))
        groups = cfg["hooks"]["PreToolUse"]
        assert groups[0] == mine and len(groups) == 2 and cfg["model"] == "x"
        assert groups[1]["matcher"] == file_recall.MATCHER and "Edit" in groups[1]["matcher"]
        assert groups[1]["hooks"][0]["timeout"] == 5 and "file_recall.py" in groups[1]["hooks"][0]["command"]


class TestFallbackVectors:
    """663 hashing vectors once sat in the disk cache as if they were real."""

    def test_never_cached_and_old_ones_are_healed(self, tmp_path, monkeypatch):
        import sqlite3
        from array import array
        from core import embeddings as emb
        db = tmp_path / "e.db"
        monkeypatch.setenv("AI_MEMORY_EMBED_CACHE", str(db))
        emb.cache_clear()
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE emb (k TEXT PRIMARY KEY, v BLOB NOT NULL, ts INTEGER)")
        key = emb._key(emb.SIM_MODEL, "poisoned")
        con.execute("INSERT INTO emb VALUES (?,?,1)", (key, array("f", emb._hash_embed("poisoned")).tobytes()))
        con.commit()
        con.close()
        calls = []

        def model(name, texts):
            calls.append(list(texts))
            return [tuple([1.0] + [0.0] * 383) for _ in texts]
        monkeypatch.setattr(emb, "_encode_local", model)
        assert len(emb.embed("poisoned")) == 384 and calls == [["poisoned"]]
        monkeypatch.setattr(emb, "_encode_local", lambda n, t: None)      # the model is gone
        assert len(emb.embed("other text")) == 256
        assert emb.encode_real(emb.SIM_MODEL, ["x"]) is None
        con = sqlite3.connect(db)
        sizes = [r[0] for r in con.execute("SELECT length(v) FROM emb")]
        con.close()
        assert sizes == [384 * 4]
        monkeypatch.setattr(emb, "_encode_local", model)                  # and back again
        assert len(emb.embed("other text")) == 384
        emb.cache_clear()

    def test_remote_fallback_is_refused(self, monkeypatch):
        from core import daemon_client, embeddings as emb
        monkeypatch.setattr(daemon_client, "embed", lambda m, t: [emb._hash_embed(x) for x in t])
        assert emb._encode_remote(emb.SIM_MODEL, ["a"]) is None

    def test_mixed_vectors_use_the_lexical_leg(self, monkeypatch):
        from core import embeddings as emb, search
        search._INDEX.clear()
        monkeypatch.setattr(emb, "embed_passages", lambda ts: [(1.0,) * 384] + [(1.0,) * 256] * (len(ts) - 1))
        r = search.rank([_entry(1, description="grace notes"), _entry(2)], "grace notes")
        assert r[0]["sem"] == 0.0 and r[0]["relevance"] == 1.0
        search._INDEX.clear()


def test_compaction_shows_memory_again(tmp_path):
    st = _store(tmp_path, [_entry(1, files=["a.py"])])
    st.mark_seen("s", ["x", "file:a.py"])
    st.mark_seen("t", ["y"])
    st.clear_seen("s")
    assert st.seen_in_session("s") == set() and st.seen_in_session("t") == {"y"}
