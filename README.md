# AI Memory System

A local, persistent memory for AI coding agents. It works with Claude Code, Cursor, VS Code and Visual Studio through one MCP server, adds hooks for Claude Code and GitHub Copilot Agent, and comes with a web dashboard.

It remembers decisions, bug fixes, rules and dead ends of a project and gives them back at the right moment: at the start of a session, together with a prompt, and right before a file is read or changed. The memory looks after itself: confidence decays with project activity, useful entries age slower, contradictions are reported, duplicates are merged, entries about deleted files stop being offered. Everything is stored on your computer.

[Українською](#українська)

![Overview page of the dashboard](docs/dashboard.png)

*All screenshots and sample outputs show a made-up demo project.*

## Contents

[Why](#why-does-this-exist) · [How it works](#how-it-works) · [Installation](#installation) · [Connect a project](#connect-a-project) · [What the agent sees](#what-the-agent-sees) · [Slash commands](#slash-commands-and-mcp-tools) · [Dashboard](#dashboard) · [CLI](#cli) · [Architecture](#architecture) · [Upkeep](#how-the-memory-looks-after-itself) · [Copilot](#vs-code-and-copilot-run_infrapy) · [Reference](#reference) · [Українська](#українська) · [License](#license)

## Why does this exist?

AI agents start every chat with a blank slate: no memory of earlier decisions, of bugs already fixed, or of why the code looks the way it does. So they break solutions that were carefully built in previous sessions.

| Problem | Solution |
|---|---|
| Every new chat forgets everything | A short summary of the project memory opens every new session |
| Agents break existing solutions | Before a file is changed, the agent sees what is known about it |
| The same dead end is tried again | Failed attempts are stored and shown as "did not work" |
| Git log only shows *what* changed | Entries keep *why* it changed and *what problem* it solved |
| Contradictions go unnoticed | New knowledge is compared with old, conflicts wait for a decision |
| A long chat gets slow and expensive | A hand-off note lets a fresh session continue |

## How it works

```
 Claude Code                             Cursor / VS Code / Visual Studio
 ───────────                             ────────────────────────────────
 SessionStart       summary, hand-off    MCP server (13 tools)
 UserPromptSubmit   recall per prompt    VS Code Copilot also: SessionStart
 PreToolUse         recall per file      and PostToolUse hooks
 SessionEnd         session digest
 MCP server (13 tools), /mem* commands
          │                                        │
          └───────────────────┬────────────────────┘
                              ▼
        MemoryEngine (core/engine.py): the only gateway for writes
        conflict check · auto tags · revert detection · decay · hygiene
                              ▼
        data/projects/<name>/memory.db     one SQLite file per project
                              ▲
        memory daemon + dashboard (server.py, http://localhost:5001)
        warm models · search · import and verification in the background
```

One installation serves all your projects. Each project has its own isolated store under `data/projects/<name>/`.

## Installation

Requires Python 3.10+. The core runs on the standard library alone.

```powershell
git clone https://github.com/dgimbialo/ai_memory_system.git D:\ai_memory_system
cd D:\ai_memory_system
python -m venv .venv
.venv\Scripts\Activate.ps1

# Recommended: real semantic search (without it a simple local fallback is used)
pip install -r requirements-optional.txt

python bootstrap.py
```

The two embedding models are downloaded once, on first use. After that they are loaded from the local cache.

## Connect a project

```powershell
cd C:\Path\To\Your\Project
python D:\ai_memory_system\connect.py
```

Then reload the IDE. More options:

| Command | Effect |
|---|---|
| `connect.py --ide claude --ide vs` | Only these IDEs (`claude`, `cursor`, `vscode`, `vs`); default: detect |
| `connect.py --all` | Refresh hooks and configs of every connected project, for example after an update |
| `connect.py --no-copilot` | Skip the VS Code Copilot files |
| `connect.py --no-git-exclude` | Do not touch `.git/info/exclude` |

It creates or updates these files. Existing content is merged, never overwritten:

| File | For |
|---|---|
| `.mcp.json` | Claude Code, Visual Studio 2022 (17.13+) and 2026 |
| `.claude/settings.json` | Claude Code hooks |
| `.cursor/mcp.json` | Cursor |
| `.vscode/mcp.json`, `.github/copilot-instructions.md` | VS Code, Copilot |
| `%APPDATA%\Microsoft\VisualStudio\globalMcpServers.json` | Visual Studio, all solutions |

**Local configs stay out of git.** They contain absolute paths of your machine, so `connect.py` adds them to `.git/info/exclude`, which is local to your clone. A file that git already tracks cannot be hidden this way: you get a warning with the `git rm --cached` command.

**Claude Code's own memory.** Its notes are imported automatically. To avoid two memories side by side, you can switch the built-in one off afterwards with `"autoMemoryEnabled": false` in the Claude Code settings.

## What the agent sees

### At the start of a session

A summary within 5000 characters: the hand-off note if there is one, rules, decisions, the most reliable entries, recent activity and open conflicts.

```
## Project Memory: demo_shop
### Rules (always apply)
- [b49a8108] commit messages are short and in English
- [62204afe] never run migrations against the production database without a backup
- (1 more rules cover single topics; they appear with the prompt or file they concern)
### Key Decisions & Durable Knowledge
- [459912e5] (decision, conf=0.95, active) Prices are stored in cents as integers, never as floats  → db/schema.sql, src/pricing.py
### High-Confidence Memories
- [183c767c] (bug_fix, conf=0.95, active) Order charged twice when the webhook is repeated  → src/payment.py
### Open Conflicts (1)
- 66f4ac08 ↔ 9f1de86b  sim=0.81  semantically opposite
```

### Together with a prompt

Up to three entries that share rare words with the prompt are shown in full, up to three more that are only similar in meaning as one line each, plus up to two rules on the topic. The prompt may be in another language than the entries. Nothing is repeated within a session.

### Before a file is read or changed

```
Project memory about payment.py (3 of 7; memory_get <id> for details):
- [4cd21797] (CARD, 2026-12-18) KNOWLEDGE CARD src/payment.py: status only from the webhook, webhook ids are stored, refunds are calculated per line
- [183c767c] (bug_fix, 2026-11-02) Order charged twice when the webhook is repeated
    did not work: lock in memory: useless with two workers; longer timeout: only made it rarer
- [292b8ad6] (feature, 2026-12-13) Refund from the admin page
```

Each file is looked up once per session. A later edit adds only entries about the function being changed. No model is loaded for this, a call takes about 0.1-0.2 s.

### When the agent searches

`memory_query` returns the best match in detail and the others as one line each. `memory_get` opens the ones that matter.

### Automated runs stay silent

The hooks do nothing in `claude -p` and Agent SDK runs. `AI_MEMORY_HEADLESS=1` turns them on for a job that wants them, `AI_MEMORY_DISABLE=1` turns them off anywhere.

## Slash commands and MCP tools

| Command | Purpose |
|---|---|
| `/mem <query>` | Search the project memory |
| `/memadd <type> <text>` | Save an entry: `bug_fix`, `feature`, `decision`, `note`, `rule`. Options: `--fix`, `--cause`, `--files`, `--tried "..."`, `--failed` |
| `/memrecent`, `/memlist` | Latest entries, filtered list |
| `/memconfirm <id>`, `/memreject <id>` | An entry proved right or wrong |
| `/memsupersede <old> <new>` | An entry is replaced by a newer one |
| `/mempin <id> [--unpin]` | Always show an entry, never let it decay |
| `/memtask <id>` | Timeline of one task or ticket |
| `/memhandoff` | Save unfinished work; a new session continues from it |
| `/memsession` | Save a session summary |
| `/memconsolidate` | Merge many entries about one file into a knowledge card |
| `/memconflicts` | Unresolved contradictions |
| `/memuse [--days N]` | What was shown, what was used, what it cost in tokens |
| `/memverify` | Entries about files or functions that no longer exist |
| `/memimport [--dry-run]` | Import Claude Code's own notes |
| `/memstats`, `/memlint` | Store summary, health check |
| `/memdecay`, `/memdedup`, `/memrecompute` | Upkeep by hand, dry run unless `--apply` |
| `/memwiki`, `/memui` | Render the Markdown wiki, open the dashboard |

The slash commands are personal Claude Code files in `~/.claude/commands/`. They call `mem.py` and are not part of this repository. Without them everything is available through the MCP tools and the CLI.

**13 MCP tools:** `memory_query`, `memory_get`, `memory_add`, `memory_recent`, `memory_confirm`, `memory_reject`, `memory_pin`, `memory_task`, `memory_handoff`, `memory_consolidate`, `memory_conflicts`, `memory_resolve`, `memory_stats`.

## Dashboard

```powershell
python server.py --project my_app
# opens http://localhost:5001

python server.py --project my_app --port 8080 --no-browser
```

The server listens on `127.0.0.1` only. English and Ukrainian can be switched in the header.

| Page | What it is for |
|---|---|
| **Overview** | Is everything in order, what needs your decision, how much the memory helped and what it cost, the latest entries, files and topics |
| **Entries** | One search field for texts, files and tags; the full entry opens on the right, where you can pin it, mark it right, wrong or outdated, and add tags |
| **Files** | What is known about each file |
| **Links** | Which entry builds on which |
| **Conflicts** | Both entries side by side: keep one, merge them, or say that they do not contradict |
| **Live log** | What the hooks gave the agent, what the agent asked for and what changed, as it happens. Filter, pause, save to a file |
| **Maintenance** | The daily upkeep by hand: check first, then apply |

**Turned out useful** on the overview means: the entry was opened, confirmed or corrected, or its file was edited, within a day after it was shown. The details at the bottom of the page split this by the place where the memory was shown, with the cost in tokens, and list the entries that are shown often and never used.

**Entries in Ukrainian.** Agents write entries in English. With the Ukrainian interface the entry you open and the conflicts you look at are translated by the AI agent itself: the server runs `claude -p` (Claude Code on your computer, without tools and project files). It takes a few seconds the first time; then the translation is kept in `data/translations.db`. The entry is not changed, and one click shows the original. `AI_MEMORY_TRANSLATE_MODEL` sets the model (default `haiku`).

**Entries**

![Entries](docs/entries.png)

**Conflicts**

![Conflicts](docs/conflicts.png)

**Links**

![Links](docs/graph.png)

**Files**

![Files](docs/files.png)

**Live log**

![Live log](docs/live-log.png)

**Maintenance**

![Maintenance](docs/maintenance.png)

### What leaves your computer

Memory entries are not sent anywhere by the system itself. The network is used for:

- the first download of the embedding models;
- the Links page of the dashboard, which loads the vis-network library from a CDN;
- the translation of entries in the Ukrainian interface: the text of the entry goes to Anthropic through your own Claude Code. With the English interface or "Show the original" nothing is sent.

What the agent reads from the memory becomes part of its conversation with the AI provider, like any other file it reads.

## CLI

```powershell
# Add an entry
python run.py --project my_app add_memory `
  --type bug_fix `
  --description "Login crashes on empty password" `
  --cause "Missing check before the bcrypt call" `
  --fix "Validation added in auth.py" `
  --files src/auth.py `
  --tried "catching the exception: hides other errors"

# Search
python run.py --project my_app query_memory "authentication bug"

# Resolve a conflict
python run.py --project my_app resolve_conflict --id <conflict_id> --action supersede_a --reason "B is correct"
```

Without `--project` the shared store in `data/` is used.

<details>
<summary>All <code>run.py</code> commands</summary>

| Command | Description |
|---|---|
| `add_memory` | Add an entry |
| `list_memory` | List entries (`--type`, `--status`, `--file`) |
| `query_memory` | Hybrid search (`--top-k`, `--file`, `--function`, `--format`) |
| `reinforce`, `weaken` | Raise or lower the confidence of an entry |
| `update_status`, `update_confidence` | Set them directly (logged) |
| `supersede` | Mark OLD as replaced by NEW |
| `pin` | Pin or unpin (`--unpin`) |
| `scope` | Show a rule `always` or with its `topic` |
| `task` | Timeline of one task or ticket |
| `handoff` | Save the state of unfinished work (`--goal`, `--state`, `--next`, `--decision`, `--failed`, `--files`) |
| `session_summary`, `auto_session_summary` | Summary by hand, digest as written by the SessionEnd hook |
| `consolidation_candidates` | Files with enough entries for a knowledge card |
| `usefulness` | What was shown, used and what it cost (`--days`) |
| `verify` | Entries about files or functions that no longer exist |
| `import_native` | Import Claude Code's own notes (`--dry-run`) |
| `detect_conflicts`, `list_conflicts` | Full scan, open conflicts |
| `resolve_conflict` | `--id`, `--action supersede_a\|supersede_b\|merge\|dismiss`, `--reason` |
| `triage_conflicts` | Dismiss stale conflicts (`--dry-run` / `--apply`) |
| `decay`, `decay_preview` | Apply or preview confidence decay |
| `deduplicate`, `find_duplicates` | Merge or list near-duplicates |
| `stabilize_unstable`, `recompute_unstable` | Clear or re-evaluate `unstable` tags |
| `add_link`, `remove_link`, `get_dependencies`, `suggest_links` | Links between entries |
| `check_stale` | Compare entries with a repository (`--repo-path`) |
| `summarize_file` | Summary of one file |
| `update_instructions` | Write learned patterns into copilot-instructions.md |
| `render_wiki` | Render the Markdown wiki |
| `move_entries` | Move entries into another project (`--to`) |
| `snapshot`, `export_json` | Copy of the store, export as JSON |
| `lint`, `state` | Health check, store summary |

</details>

## Architecture

**Storage.** One SQLite file per project (`memory.db`, WAL mode) with entries, conflicts, the event log and documents. A snapshot is taken once a day (14 are kept) and before any write that would delete a large share of a store. JSON stores of older versions are imported on first open.

**Memory daemon.** `server.py` is the dashboard and the background daemon, started by the hooks when needed. It keeps the models warm, answers per-prompt recall, and in the background encodes new entries, verifies entries against the code and imports Claude Code's notes. Without it the clients work on their own, only slower.

**Search.** Keyword search (BM25 over symbols, description and body) is combined with a multilingual model (`multilingual-e5-small`), so a Ukrainian prompt finds English entries. What all prompts and all entries of a project have in common is subtracted before they are compared: on 149 real prompts this gave a helpful hint to 64 instead of 35. The average prompt is learned per project; only numbers are kept, no text. A second model (`all-MiniLM-L6-v2`) is used for duplicates and conflicts. Vectors are cached in `data/embeddings.db`; fallback vectors are never stored there.

**Knowledge layer**

- **Rules** never decay. A rule is shown `always` (language, commits, safety) or with its `topic` (one window, file or task).
- **Corrections** replace old entries (`supersedes`), and the old ones are no longer recalled.
- **Knowledge cards** merge many entries about one file. The agent is reminded of an overdue card at most once a day at session start, and when it saves an entry about a file that has collected many. The sources stay searchable.
- **Failed attempts** are kept: `tried` for what did not work on the way, `failed` for an entry that is a dead end as a whole.
- **Hand-off** stores goal, state, next steps, decisions and dead ends. The next session shows it in full once. At 300k and 600k tokens of context the agent is told that a hand-off would pay.
- **Branch and commit** are stamped on every entry; recall flags knowledge from another branch.
- **Tasks** (`#123`, `AB-45`) are recognised in the text or set explicitly.

**Verification.** When git shows that all files of an entry were deleted, the hooks stop offering it. Functions that are no longer found are marked in search results. The entries themselves are not changed.

**Import of Claude Code's notes.** New notes are added, changed ones updated, deleted ones retired, already known ones linked. The original files are never touched, and copies are not treated as conflicts.

**Which project?** The registered project that contains the working directory, otherwise its git root.

## How the memory looks after itself

| Mechanism | What it does |
|---|---|
| Confidence at birth | decision `0.75`, bug_fix and feature `0.60`, note `0.45`, unless given |
| Decay | Half-life 60 days, 7 days of grace, floor `0.25`. Measured by project activity, so a paused project does not forget |
| Durable knowledge | Decisions age 4 times slower; durable knowledge has a floor of `0.45` |
| Reinforcement | Confirmed entries, and entries whose files were edited after recall, gain confidence and age slower |
| Conflicts | Checked on every new entry and in a full scan every 15 active entries; at most 3 per entry and 10 per scan. Stale ones are dismissed automatically |
| Revert detection | Code that is added and reverted again and again is tagged `unstable` |
| Daily hygiene | Near-identical entries about the same files are merged, old session summaries rolled up |
| Archive | Entries at the floor that nobody used for 30 days leave the summary but stay searchable |

## VS Code and Copilot (`run_infra.py`)

```powershell
# Scaffold instructions and hooks in a project
python run_infra.py setup C:\Projects\MyApp --language python --framework django

python run_infra.py scan                # read the Copilot debug logs once
python run_infra.py watch --interval 5  # keep reading them
python run_infra.py learn               # update the managed instructions
python run_infra.py daemon --projects C:\Projects\MyApp   # record edits made without an agent
python run_infra.py status
```

`setup` creates `.github/copilot-instructions.md`, `.github/hooks/memory.json` (SessionStart and PostToolUse), the `/record-memory` prompt and VS Code settings. In VS Code the PostToolUse hook saves an entry after every file the agent writes.

## Reference

<details>
<summary>Entry schema</summary>

```json
{
  "id":              "abc123def456",
  "type":            "bug_fix | feature | note | decision | rule",
  "description":     "string (required)",
  "cause":           "what triggered the change",
  "fix":             "what exactly changed and where",
  "tried":           ["what did not work, and why"],
  "decisions":       ["key decisions made"],
  "files":           ["relative/path/to/file.py"],
  "functions":       ["touched symbols; taken from the text when omitted"],
  "tags":            ["backend"],
  "task":            "AB-45",
  "scope":           "always | topic (rules only; empty = derived)",
  "status":          "active | resolved | superseded | conflict",
  "confidence":      0.9,
  "confidence_base": 0.9,
  "usage_count":     0,
  "last_used":       "",
  "timestamp":       "2026-05-18T10:00:00+00:00",
  "branch":          "main",
  "commit":          "abc1234",
  "supersedes":      ["replaced_entry_id"],
  "superseded_by":   "",
  "valid_to":        "",
  "summarizes":      ["entry_id behind a knowledge card"],
  "depends_on":      ["other_entry_id"],
  "required_by":     ["other_entry_id"],
  "conflicts_with":  ["other_entry_id"],
  "test_ids":        ["test_my_feature"]
}
```

Decay is always computed from `confidence_base`, never from an already decayed value.

</details>

<details>
<summary>Use from Python</summary>

```python
from core.engine import MemoryEngine

engine = MemoryEngine("data/projects/my_app")

result = engine.add_memory({
    "type":        "decision",
    "description": "Use PostgreSQL for the primary store",
    "fix":         "Driver and migrations added",
    "files":       ["db/migrations/0001.sql"],
})
entry_id = result["entry"]["id"]      # also: conflicts, created_links, suggested_links

engine.query_memory("database choice", top_k=5)
engine.reinforce(entry_id, reason="proved right")
engine.weaken(entry_id, reason="was misleading")
engine.resolve_conflict("<conflict_id>", action="supersede_a", reason="B is correct")
engine.decay(dry_run=True)
engine.deduplicate(dry_run=True, threshold=0.88)
```

</details>

<details>
<summary>Folder structure</summary>

```
ai_memory_system/
├── core/
│   ├── engine.py             # the only gateway for writes
│   ├── storage.py            # SQLite store, snapshots, import of old JSON stores
│   ├── models.py             # entry and conflict records
│   ├── search.py             # keyword + semantic ranking
│   ├── embeddings.py         # two models, disk cache
│   ├── context_injector.py   # hook: session start
│   ├── prompt_recall.py      # hook: recall per prompt (selection in recall.py)
│   ├── file_recall.py        # hook: recall per file (paths in filematch.py)
│   ├── session_end.py        # hook: session digest
│   ├── hook_handler.py       # VS Code hook: record after a write
│   ├── hook_gate.py          # keeps hooks silent in automated runs
│   ├── rules.py              # always / topic
│   ├── handoff.py            # note for the next session
│   ├── verify.py             # entries against the code
│   ├── native_memory.py      # import of Claude Code's notes
│   ├── translate.py          # entries in Ukrainian, by the agent
│   ├── nearness.py           # how close an entry is to a prompt
│   ├── usefulness.py         # what was shown and used
│   ├── conflict.py, conflict_resolver.py, revert_detector.py
│   ├── decay.py, deduplicator.py, updater.py, lint.py
│   ├── dependency_graph.py, summarizer.py, wiki_md.py
│   ├── daemon_client.py, project_resolve.py, gitinfo.py, git_inspector.py
│   └── vscode_infra.py, copilot_logger.py, learner.py, auto_memory.py, watcher.py
├── ui/                       # dashboard: plain HTML, CSS and JavaScript
├── docs/                     # screenshots, INTEGRATION.md
├── templates/                # Copilot instructions template
├── tests/                    # 284 tests: python -m pytest tests
├── data/                     # your memory; not in git
│   ├── connected_projects.json
│   ├── embeddings.db
│   ├── translations.db
│   └── projects/<name>/      # memory.db, .snapshots/, wiki/
├── mcp_server.py             # MCP server
├── server.py                 # dashboard and daemon
├── connect.py                # connects a project to the IDEs
├── run.py                    # CLI
├── mem.py                    # short CLI behind the /mem* commands
├── run_infra.py              # Copilot tools
└── bootstrap.py              # first-time setup
```

</details>

---

## Українська

Локальна постійна пам'ять для AI-агентів, які пишуть код. Працює з Claude Code, Cursor, VS Code і Visual Studio через один MCP-сервер, має хуки для Claude Code і GitHub Copilot Agent та веб-інтерфейс.

Система пам'ятає рішення, виправлення, правила і невдалі спроби та повертає їх у потрібний момент: на старті сесії, разом із запитом і перед читанням чи правкою файлу. Пам'ять доглядає за собою сама, і вся вона зберігається на вашому комп'ютері.

### Навіщо це потрібно?

| Проблема | Рішення |
|---|---|
| Кожен новий чат усе забуває | Нова сесія починається з короткого підсумку пам'яті проєкту |
| Агенти ламають готові рішення | Перед правкою файлу агент бачить, що про нього відомо |
| Та сама невдала спроба повторюється | Невдалі спроби зберігаються і показуються як «не спрацювало» |
| Git показує лише, *що* змінилося | Записи зберігають, *чому* змінилося і *яку проблему* це вирішило |
| Суперечності непомітні | Нове порівнюється зі старим, конфлікти чекають на рішення |
| Довгий чат повільний і дорогий | Передача роботи: нова сесія продовжує з того ж місця |

### Встановлення

Потрібен Python 3.10+.

```powershell
git clone https://github.com/dgimbialo/ai_memory_system.git D:\ai_memory_system
cd D:\ai_memory_system
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-optional.txt   # рекомендовано: пошук за змістом
python bootstrap.py
```

Підключити проєкт, після чого перезапустити IDE:

```powershell
cd C:\Path\To\Your\Project
python D:\ai_memory_system\connect.py

# Оновити хуки й налаштування всіх підключених проєктів
python D:\ai_memory_system\connect.py --all
```

Файли налаштувань містять шляхи вашого комп'ютера, тому `connect.py` сам додає їх у `.git/info/exclude`. Якщо git уже відстежує такий файл, з'явиться попередження з командою `git rm --cached`.

### Що бачить агент

- **На старті сесії**: підсумок до 5000 символів: передана робота, правила, рішення, найнадійніші записи, останні зміни, конфлікти.
- **Разом із запитом**: до 3 записів зі спільними рідкісними словами, до 3 близьких за змістом і до 2 правил за темою. Український запит знаходить англійські записи.
- **Перед читанням чи правкою файлу**: до 3 записів саме про цей файл, раз на сесію.
- **Під час пошуку**: `memory_query` дає короткий список, `memory_get` відкриває потрібне.
- **Автоматичні запуски** (`claude -p`) хуки не чіпають. `AI_MEMORY_HEADLESS=1` вмикає їх, `AI_MEMORY_DISABLE=1` вимикає будь-де.

### Основні команди

| Команда | Дія |
|---|---|
| `/mem <запит>` | Пошук у пам'яті |
| `/memadd <тип> <текст>` | Зберегти запис; `--tried` і `--failed` для того, що не спрацювало |
| `/memconfirm <id>`, `/memreject <id>` | Запис виявився правильним або хибним |
| `/mempin <id>` | Завжди показувати запис |
| `/memhandoff` | Передати незавершену роботу новій сесії |
| `/memconsolidate` | Звести багато записів про файл в одну картку |
| `/memuse` | Що показано, що використано, скільки це коштувало токенів |
| `/memverify` | Записи про файли чи функції, яких уже немає |
| `/memimport` | Імпортувати власні нотатки Claude Code |
| `/memui` | Відкрити веб-інтерфейс |

Повний список є в [таблиці вище](#slash-commands-and-mcp-tools). Команди `/mem*` лежать в особистій теці `~/.claude/commands/` і не входять до цього репозиторію. Без них усе доступно через 13 MCP-інструментів і `run.py`.

### Веб-інтерфейс

`python server.py --project my_app` відкриває http://localhost:5001. Мова перемикається вгорі праворуч. В українському інтерфейсі відкритий запис і суперечності перекладає сам AI-агент (Claude Code на вашому комп'ютері). Перший раз це триває кілька секунд, далі переклад береться з `data/translations.db`. Сам запис не змінюється, оригінал відкривається одним натисканням.

- **Огляд**: чи все гаразд, що потребує вашого рішення, наскільки пам'ять допомогла і скільки коштувала, останні записи, файли й теми
- **Записи**: один пошук у текстах, файлах і тегах; праворуч повний запис, який можна закріпити, позначити правильним, неправильним чи застарілим
- **Файли**: що відомо про кожен файл
- **Зв'язки**: який запис на чому ґрунтується
- **Суперечності**: два записи поруч; залишити один, об'єднати або сказати, що це не суперечність
- **Живий журнал**: що хуки передали агенту, що він сам шукав і що змінилося, у реальному часі
- **Обслуговування**: щоденний догляд вручну, спершу перевірка, потім застосування

### Як пам'ять доглядає за собою

- **Впевненість** залежить від типу запису і поступово спадає. Рахується активність проєкту, а не календар, тому під час паузи проєкт нічого не забуває.
- **Корисні записи** старіють повільніше, рішення старіють у 4 рази повільніше, правила не старіють.
- **Суперечності** знаходяться автоматично, застарілі закриваються самі, дублікати об'єднуються.
- **Записи про видалені файли** більше не пропонуються.
- **Нотатки Claude Code** імпортуються автоматично. Щоб не мати двох пам'ятей, вбудовану можна вимкнути: `"autoMemoryEnabled": false` у налаштуваннях Claude Code.

### Що виходить за межі комп'ютера

Сама система записи нікуди не надсилає. Мережа потрібна для першого завантаження моделей, для бібліотеки vis-network на сторінці «Зв'язки» і для перекладу записів в українському інтерфейсі: текст запису йде до Anthropic через ваш Claude Code. В англійському інтерфейсі або після «Показати оригінал» нічого не надсилається. Те, що агент читає з пам'яті, стає частиною його розмови з AI-провайдером.

---

## License

**[PolyForm Noncommercial License 1.0.0](LICENSE.md)** · Copyright (c) 2026 Taras Pavlyk

| Who and what for | Terms |
|---|---|
| Personal projects, study, research, hobby | ✅ Free |
| Schools, universities, charities, government institutions | ✅ Free |
| Changing and sharing it for noncommercial purposes | ✅ Allowed, together with the license and its `Required Notice` line |
| Any commercial use | ✉️ Only with the author's written permission: djimbialo@gmail.com |

This is a summary. The text in [LICENSE.md](LICENSE.md) is what applies.

### Ліцензія українською

| Хто і для чого | Умови |
|---|---|
| Особисті проєкти, навчання, дослідження, хобі | ✅ Безкоштовно |
| Школи, університети, благодійні й державні установи | ✅ Безкоштовно |
| Змінювати й передавати іншим для некомерційних цілей | ✅ Можна, разом із ліцензією та рядком `Required Notice` |
| Будь-яке комерційне використання | ✉️ Лише з письмовим дозволом автора: djimbialo@gmail.com |

Це короткий виклад. Діє текст у файлі [LICENSE.md](LICENSE.md).
