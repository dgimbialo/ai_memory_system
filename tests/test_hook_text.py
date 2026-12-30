"""Hooks read UTF-8 whatever the code page of Windows is; half characters break nothing."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.storage import Storage, tail_events
from tests.test_dashboard import web  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
PROMPT = "живий журнал не показує нові події"


@pytest.mark.parametrize("encoding", ["cp1252", "cp1251", "utf-8"])
def test_stdin_is_utf8(encoding):
    code = "from core.hook_gate import read_stdin; import json; print(ascii(json.loads(read_stdin())['prompt']))"
    env = {**os.environ, "PYTHONIOENCODING": encoding}
    run = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True,
                         input=json.dumps({"prompt": PROMPT}, ensure_ascii=False).encode("utf-8"))
    assert run.stdout.decode().strip() == ascii(PROMPT)


@pytest.mark.parametrize("name", ["prompt_recall", "context_injector", "file_recall", "hook_handler"])
def test_no_hook_reads_stdin_by_itself(name):
    source = (ROOT / "core" / f"{name}.py").read_text(encoding="utf-8")
    assert "read_stdin()" in source and "stdin.read()" not in source and "stdin.buffer" not in source


def test_half_character_does_not_break_the_store(tmp_path):
    Storage(tmp_path).append_log("activity_log.json", {"timestamp": "t", "action": "a", "reason": "x\udc8fy"})
    assert tail_events(tmp_path)[0][1]["reason"] == "x?y"


def test_half_character_does_not_break_the_live_log(web):  # noqa: F811
    call, _ = web
    call("POST", "ops/lint", {"note": "x\udc8fy \U0001f600"})
    bodies = [e["body"].get("note") for e in call("GET", "log/entries") if e["path"] == "/api/ops/lint"]
    assert bodies[-1] == "x?y \U0001f600"
