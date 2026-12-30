"""When should the memory hooks stay silent?

* ``AI_MEMORY_DISABLE=1`` - explicit switch for one process tree.
* Headless runs (``claude -p`` and the Agent SDK) mark themselves with
  ``CLAUDE_CODE_ENTRYPOINT=sdk-...``; interactive sessions say ``cli``,
  ``claude-desktop``, ``claude-vscode``. An automated job neither reads nor
  writes project memory: one collector started ~56 of them a day and received
  2651 injections in 47 days with 0 writes (audit #5).
  ``AI_MEMORY_HEADLESS=1`` turns the hooks back on for a job that wants them.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional


def skip_reason(env: Optional[Mapping[str, str]] = None) -> str:
    """'' = run the hook; otherwise a short reason to stay silent."""
    env = os.environ if env is None else env
    if (env.get("AI_MEMORY_DISABLE") or "").strip().lower() in ("1", "true", "yes", "on"):
        return "disabled"
    if (env.get("AI_MEMORY_HEADLESS") or "").strip() == "1":
        return ""
    if (env.get("CLAUDE_CODE_ENTRYPOINT") or "").strip().lower().startswith("sdk-"):
        return "headless"
    return ""
