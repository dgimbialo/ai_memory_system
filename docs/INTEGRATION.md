# Connecting a project

One MCP server (`mcp_server.py`) serves every IDE that speaks MCP: Claude Code,
Cursor, VS Code (Copilot, Continue) and Visual Studio. Claude Code also gets
hooks that show memory without being asked. The [README](../README.md#connect-a-project)
has the short version; this page has the details.

## The one command

```powershell
cd C:\Path\To\Project
python D:\ai_memory_system\connect.py
```

or `python D:\ai_memory_system\connect.py C:\Path\To\Project` from anywhere.

It creates the store `data/projects/<slug>/`, finds out which IDEs you have,
adds the memory to their configs and hides these local files from git. Existing
settings are merged, and running it again is safe. It uses the `.venv` of this
repository, so semantic search works in every project. Reload the IDE afterwards.

## Options

```
python connect.py [path] [--ide claude|cursor|vscode|vs]... [--all]
                  [--no-copilot] [--no-git-exclude] [--json]
```

| Option | Effect |
|---|---|
| `--ide` | Only this IDE; can be repeated. Default: detect |
| `--all` | Refresh every project connected before, for example after an update |
| `--no-copilot` | Skip the VS Code Copilot files |
| `--no-git-exclude` | Do not touch `.git/info/exclude` |
| `--json` | Machine-readable result |

## Tools the agent gets

| Tool | Use |
|---|---|
| `memory_query`, `memory_get` | Search, then open an entry in full |
| `memory_recent`, `memory_task` | Latest entries, history of one task |
| `memory_add`, `memory_handoff` | Save an entry, save unfinished work for the next session |
| `memory_confirm`, `memory_reject`, `memory_pin` | An entry proved right or wrong, always show it |
| `memory_conflicts`, `memory_resolve` | Contradictions and their solution |
| `memory_consolidate`, `memory_stats` | Merge many entries about a file, state of the store |

## Which store is used

`connect.py` writes `AI_MEMORY_PROJECT=<slug>` into the config of each IDE, so
the right store is chosen without any action. `AI_MEMORY_DATA_DIR` points to a
folder directly and goes first. Without both, the name of the project folder decides.

## Check it by hand

```powershell
$env:AI_MEMORY_PROJECT = "my_app"
'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' | .venv\Scripts\python.exe mcp_server.py
```

The answer lists the 13 tools.
