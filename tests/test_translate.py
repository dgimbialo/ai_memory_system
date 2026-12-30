"""Entry texts in Ukrainian: made once by the agent, kept, never written into the entries."""
from __future__ import annotations

import json
import subprocess
import threading
import time
import urllib.error

import pytest

from core import translate
from core.storage import Storage
from core.translate import TranslateError, Translator, entry_view, needs_translation
from tests.test_dashboard import _entry, web  # noqa: F401


class FakeAgent:
    def __init__(self, skip=(), delay=0.0):
        self.calls, self.skip, self.delay = [], list(skip), delay

    def __call__(self, texts, lang):
        self.calls.append(list(texts))
        time.sleep(self.delay)
        out = []
        for t in texts:
            if t in self.skip:
                self.skip.remove(t)
                out.append(None)
            else:
                out.append("UK " + t)
        return out


def test_what_needs_a_translation():
    assert needs_translation("Login crashes on empty password")
    assert not needs_translation("Вхід падає, якщо пароль порожній, файл auth.py")
    assert not needs_translation("42 / 17")


class TestTranslator:
    def test_every_text_is_translated_once(self, tmp_path):
        agent = FakeAgent()
        tr = Translator(tmp_path / "t.db", agent)
        assert tr.known(["first text"], "uk") == {}
        assert not (tmp_path / "t.db").exists()
        assert tr.translate(["first text", "first text", "", "вже українською"], "uk") == {
            "first text": "UK first text", "вже українською": "вже українською"}
        assert Translator(tmp_path / "t.db", agent).translate(["first text"], "uk") == {"first text": "UK first text"}
        assert agent.calls == [["first text"]]

    def test_long_input_is_split(self, tmp_path):
        agent = FakeAgent()
        texts = [f"text {i} " + "x" * 1400 for i in range(5)]
        assert len(Translator(tmp_path / "t.db", agent).translate(texts, "uk")) == 5
        assert sorted(map(len, agent.calls)) == [1, 2, 2]

    def test_skipped_text_gets_a_second_try_then_an_error(self, tmp_path):
        assert Translator(tmp_path / "a.db", FakeAgent(["two two"])).translate(["one one", "two two"], "uk")["two two"] == "UK two two"
        tr = Translator(tmp_path / "b.db", FakeAgent(["two two"] * 2))
        with pytest.raises(TranslateError):
            tr.translate(["one one", "two two"], "uk")
        assert tr.known(["one one", "two two"], "uk") == {"one one": "UK one one"}     # the good part is kept
        assert tr.translate(["two two"], "uk") == {"two two": "UK two two"}            # and nothing is stuck

    def test_two_pages_at_once_ask_once(self, tmp_path):
        agent, got = FakeAgent(delay=0.3), []
        tr = Translator(tmp_path / "t.db", agent)
        jobs = [threading.Thread(target=lambda: got.append(tr.translate(["same text"], "uk"))) for _ in range(3)]
        [j.start() for j in jobs]
        [j.join() for j in jobs]
        assert len(agent.calls) == 1 and got == [{"same text": "UK same text"}] * 3


class TestAgentCall:
    def _run(self, monkeypatch, stdout, seen=None):
        def run(cmd, **kw):
            if seen is not None:
                seen.update(kw, cmd=cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout, "")
        monkeypatch.setattr(translate, "find_agent", lambda: "claude")
        monkeypatch.setattr(translate.subprocess, "run", run)

    def test_answer_and_isolation(self, monkeypatch):
        monkeypatch.setenv("CLAUDECODE", "1")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "x")
        seen = {}
        self._run(monkeypatch, json.dumps({"result": '<t id="1">шлях C:\\Qt "так" \u2014 добре</t>\n<t id="2"></t>'}), seen)
        assert translate.ask_agent(["path C:\\Qt", "second"], "uk") == ['шлях C:\\Qt "так" - добре', None]
        assert not [k for k in seen["env"] if k.startswith("CLAUDE")] and seen["env"]["AI_MEMORY_DISABLE"] == "1"
        assert seen["cmd"][seen["cmd"].index("--tools") + 1] == ""

    def test_cut_answer_is_refused(self, monkeypatch):
        self._run(monkeypatch, json.dumps({"result": '<t id="1">коротко</t>'}))
        assert translate.ask_agent(["a long text " * 20], "uk") == [None]

    def test_errors(self, monkeypatch):
        self._run(monkeypatch, json.dumps({"is_error": True, "result": "Not logged in"}))
        with pytest.raises(TranslateError, match="Not logged in"):
            translate.ask_agent(["text"], "uk")
        monkeypatch.setattr(translate, "find_agent", lambda: None)
        with pytest.raises(TranslateError, match="no_agent"):
            translate.ask_agent(["text"], "uk")


def test_view_of_an_entry():
    e = _entry("a", description="one one", fix="two two", tried=["three three"])
    assert entry_view(e, {}) is None
    part = entry_view(e, {"one one": "раз"})
    assert part["description"] == "раз" and "fix" not in part and not part["complete"]
    full = entry_view(e, {"one one": "раз", "two two": "два", "three three": "три"})
    assert full["complete"] and full["tried"] == ["три"] and not full["same"]
    assert entry_view(_entry("b", description="вже"), {"вже": "вже"})["same"]


def test_api(web, monkeypatch):  # noqa: F811
    call, folder = web
    Storage(folder).write("memory.json", [_entry("aaaa00000001", description="Login crashes", fix="Check added")])
    agent = FakeAgent()
    monkeypatch.setattr(translate.Translator.__init__, "__defaults__", (agent,))
    assert call("GET", "translations?lang=uk") == {}
    got = call("POST", "translate", {"ids": ["aaaa00000001"], "lang": "uk"})
    assert got["aaaa00000001"]["description"] == "UK Login crashes" and got["aaaa00000001"]["complete"]
    assert call("GET", "translations?lang=uk") == got and len(agent.calls) == 1
    assert call("GET", "entry/aaaa00000001")["description"] == "Login crashes"
    for bad in ({"ids": [], "lang": "uk"}, {"ids": ["x"], "lang": "xx"}, {"ids": "x", "lang": "uk"}):
        with pytest.raises(urllib.error.HTTPError) as err:
            call("POST", "translate", bad)
        assert err.value.code == 400

    def broken(texts, lang):
        raise TranslateError("no_agent")
    monkeypatch.setattr(translate.Translator.__init__, "__defaults__", (broken,))
    Storage(folder).write("memory.json", [_entry("bbbb00000002", description="Another text")])
    with pytest.raises(urllib.error.HTTPError) as err:
        call("POST", "translate", {"ids": ["bbbb00000002"], "lang": "uk"})
    assert err.value.code == 503 and json.loads(err.value.read())["error"] == "no_agent"
