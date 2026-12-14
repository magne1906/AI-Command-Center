**English** · [Українська](README.uk.md)

# AI Command Center for Windows

A local Kanban board for running AI agents inside your project folders on Windows. The board does not upload tasks, keys, or paths anywhere: they stay in a local SQLite database. A model is contacted only where that agent is configured to go.

Default engines:

- **Antigravity** — the `agy` CLI, plus an optional bridge to `ConversationService`
- **Cursor** — `cursor-agent` / `cursor agent`, and opening the project in Cursor IDE
- **Local Qwen** — an OpenAI-compatible server (PolyStrata, LM Studio, Ollama, or your own URL) that can list files, edit them, search, show `git diff`, and run PowerShell
- **OpenAI API / FreeLLMAPI** — any OpenAI-compatible chat endpoint, with its own URL and API key on the agent. The board sends `Authorization: Bearer`. A wrong key is HTTP 401, and a suspended or exhausted free tier is HTTP 429. Those are shown on the card as key or quota errors. HTTP 429 is retried with backoff. A refused connection is reported separately.
- **Claude Code** and **Codex CLI** — available when the matching binary is already on the machine
- **Custom CLI** — any terminal agent. The launch command can use `{prompt}`, `{model}`, and `{cwd}` (for example `aider --yes-always --message {prompt}`)

## Install on Windows

You need Windows 10 or 11 and Python 3.11 or newer. Administrator rights are not required.

1. Install Python from [python.org/downloads](https://www.python.org/downloads/windows/). In the installer, check **Add python.exe to PATH**.
2. Download the project.

With Git:

```powershell
git clone https://github.com/magne1906/AI-Command-Center.git
cd AI-Command-Center
```

Without Git: on the repository page choose **Code → Download ZIP**, unpack the archive, and open that folder.

3. Install dependencies and start the board from that folder:

```powershell
python -m pip install -r requirements.txt
python main.py --open
```

Double-click `start.bat` in that folder. It sets `AICC_SUPERVISED=1` and starts `python main.py --open`, which opens the browser once. The preferred port is `8765` (`AICC_PORT`, or `--port` when you pass one). `find_free_port` in `main.py` tries that port and then the next 24. The console prints the address that was actually bound, for example `AI Command Center … is running: http://127.0.0.1:8766`. When `8765` is already taken by another service, the board comes up on `8766`.

After an update the process exits with code 75. `start.bat` starts `python main.py` again in the same window and does not open a second tab; the page that is already open reconnects. Any other exit code ends the loop and waits for a key. A `start.bat` window that was already open before this launcher was installed still needs one manual start. The next update restarts by itself.

Check that Windows can see Python:

```powershell
python --version
```

The version must be `Python 3.11` or newer. If the command is not found, close the terminal and open it again after installing Python. Run `python` and `pip` from the project folder, not from `System32`.

On the first open, the board asks which models to keep: Antigravity, Cursor, local Qwen (and the concrete model names if that server is already running), OpenAI API / FreeLLMAPI, Claude Code, Codex, and Custom CLI. Engines found on this computer start checked. A model you turn off disappears from filters and the agent list. Its cards and profiles stay and come back if you enable it again. Change the set later from settings, with **Change model set**. OpenAI API and Custom CLI stay available after setup so a key or a command can be added later.

The board does not install the agent programs themselves. A checked engine works once its CLI or local server is already on the computer.

To test the board:

```powershell
python -m unittest discover -s tests -v
```

## What the board does

- Several projects, each with its own folder, color, and extra directories. The folder picker is the standard Windows dialog.
- Columns: backlog, to do, in progress, waiting for approval, in review, done.
- A card has a priority, an agent, working folders, and attached skills. A working folder can be the project root or a subfolder.
- A live WebSocket log of the run: what the agent reads, writes, and asks.
- Filter cards by engine.
- From a phone on the same network, open the LAN address and type the access key once. The QR code does not contain the key. Localhost does not ask for the key: the board sets a session cookie so a page from another site cannot call the API.
- Every other client, including Wi-Fi and Tailscale, must send the access key. WebSocket `/ws` uses the same rule. Settings has an explicit opt-in, **Trust devices on my LAN and Tailscale without the access key**, which turns that check off for private addresses only. Internet tunnels still require the key.
- Cloudflare Quick Tunnel or ngrok can expose the board. A request from outside without the access key is rejected. The key is created locally and can be rotated.

## Agents and permissions

Built-in roles: architect, developer, code reviewer, SEO, marketer, web designer. Add your own in **Roles and agents**.

The permission mode is set on the card and on the agent:

| Mode | What is allowed |
|---|---|
| Read only | Inspect the project and write a result. Qwen and OpenAI-compatible tools refuse writes and commands. Claude is started with `--permission-mode plan` and read tools only. Cursor is started with `--mode plan`. Codex uses `--sandbox read-only`. Antigravity uses `--sandbox`. A custom CLI has no shared read-only flag: the board labels it as not enforced and reverts file edits in the working folders after the run. Shell or network side effects from that CLI are not blocked. |
| Ask for approval | Qwen and OpenAI-compatible tools pause on each file edit or command and show a diff. CLI print mode cannot pause on each edit. The board snapshots the working folders, lets the CLI run, then asks you to keep or revert the diff. Reject restores the snapshot. |
| Auto-edit files | File edits proceed. PowerShell still asks. |
| Full autopilot | The agent runs without pauses. |

A Cursor run also passes `--trust` for the project folder you added, so print mode does not stop on the workspace trust prompt. That flag does not skip edit approvals. Antigravity has no such flag: the board records the same folder in Antigravity's trusted workspaces before launch. Codex and Claude Code still start without a trust flag. Codex warns when a project's own settings stay off, and Claude Code skips project permission rules until you accept its prompt once; the card explains either message.

If a run dies while a card sits in **Waiting for approval** (the board was restarted, or the engine failed), Stop or a new run clears that card so it can be retried. The error text stays on the card.

Local Qwen and OpenAI-compatible tools can list files, read them, search code, show `git diff`, write, replace a snippet, and run PowerShell. Reads and writes stay inside the task's working folders, plus the skills, roles, and rules library. They will not read `.env` files, `command_center.db`, or the board's `data/` directory.

Only one run that can edit or restore files holds a project folder at a time. The lock is the resolved project path, so two cards in that folder cannot overwrite each other or roll back each other's snapshot. Further runs wait in a FIFO queue and the card shows `In queue, #1`. They start on their own when the previous run finishes, fails, or is stopped. A paused run keeps the lock. Read-only runs may share the folder with other read-only runs. Each engine also has a concurrency cap in Settings: the local model (Qwen and any loopback OpenAI-compatible URL) defaults to 1, cloud engines default higher. The queue is stored in SQLite, so a board restart keeps the waiting cards and starts them when a slot is free. Stop on a queued card removes it from the queue.

A project can turn on **Give each run its own git worktree**. It stays off until you do. A write run then works on branch `aicc/<card>` under `.aicc/worktrees/` (or under the board data folder when that path would be too long on Windows). Several write runs in one git project can run at the same time, still limited per engine. When the run finishes, the card shows the diff against the current branch. **Merge into the working branch** merges it locally and stops if there are conflicts or uncommitted changes. **Discard the worktree** deletes the worktree and the branch. Folders that are not git repositories keep the shared folder and the snapshot.

**Run history** in the toolbar lists each run for the open project and a totals panel: run count, success rate, time, and tokens or cost when the engine reports them. The period filter is the last 7 days, the last 30 days, or all time. The same numbers can be grouped by project, engine, and model.

## Hand-off

An architect in read-only mode studies the project and writes a brief. In **Brief and hand-off**, one action sends that brief to the assignee — Cursor, Qwen, or another agent on the card. The hand-off skill requires a goal, a file list, edge cases, and a check you can actually run.

## Skills, roles, and rules

Skills, roles, and shared rules are files. SQLite only indexes them.

| Path | What it is |
|---|---|
| `skills/<id>/SKILL.md` | Built-in skill. YAML frontmatter has `name`, `description`, and `when-to-use`. The body is the instruction. |
| `roles/<id>/ROLE.md` | Built-in role (the agent profile: engine, permission, prompt). API keys are not written here. |
| `rules/shared.md` | Rules that apply to every agent. |
| `data/library/skills/`, `data/library/roles/`, `data/library/rules/` | Skills, roles, and rules you create, edit, or import. A file here with the same id overrides the built-in one. |

The agent prompt gets an index only: name, when to use it, and the file path. The agent opens the full file when the task needs it. Qwen and OpenAI-compatible engines, which cannot open those paths themselves, get a `load_skill(name)` tool that returns one file.

When you add a project or start a run, the board updates that project folder so other agents can find the same index:

- `AGENTS.md`, `CLAUDE.md`, and `GEMINI.md` get a block between `<!-- AICC:managed:start -->` and `<!-- AICC:managed:end -->`. Text outside that block is left as it is.
- `.cursor/rules/ai-command-center.mdc` is the board's own pointer. Other files in `.cursor/rules/` are not modified.

On startup the board copies real edits out of an older database into `data/library/` once, without overwriting a library file that is already there, then indexes the files again. Built-in text that was only translated in the interface is not treated as an edit. Importing a `.md` file or a GitHub `SKILL.md` writes a file under `data/library/skills/`.

A skill is no longer copied in full into every prompt. Write your own text on the board, upload a `.md` file, or import a `SKILL.md` from a GitHub link (one file, a folder, or a repository).

Included:

| Skill | What it is for |
|---|---|
| SEO audit and Schema.org markup | Title, headings, Open Graph, JSON-LD, robots, sitemap |
| Marketing, positioning, and CRO | Audience, offer, page structure, hypotheses |
| Copywriting and tone of voice | Interface and landing copy without stock phrases |
| Social packaging | Hook, cover, a set ready to publish |
| Web design, UI/UX, and mobile-first | Grid, accessibility, layout from 360px |
| Graphic design and composition | Frame hierarchy and a spec someone else can build |
| Image generation and prompts | Size, prompt layers, file, and alt text. A plan is not a finished image |
| Video editing and pacing | Edit sheet, cuts, titles, export |
| Voice-over and spoken script | Text for the ear, duration, track levels |
| Editor and fact-check | Genre, fact-check, anti-AI pass, and one style per text |
| Clean code and regression guard | A small change, then a check |
| QA and regression check | Scenarios, edge cases, a passed / failed report |
| Brief and hand-off | A brief that can be executed without guesswork |

The editor skill has these styles built in: **Wire**, **Reportage**, **Explainer**, **Column**, **How-to**, and **Post**. In a task, write `Style: Wire` (or another name from that list). If that line is missing, the agent picks the nearest style and starts the answer with `Style: <name>`. Styles are not mixed.

## Git and Windows folders

**Git status and diff** shows the branch, the file list, and a highlighted unified diff for the active project.

From the board you can open the project folder in Cursor IDE, in the `agy` terminal, in PowerShell, and in File Explorer.

## Environment settings

Secrets are not hard-coded. An empty value means "find the binary on this machine" or "there is no key".

| Variable | Meaning |
|---|---|
| `AICC_HOST` | Server host, default `0.0.0.0` |
| `AICC_PORT` | First port to try, default `8765`. If it is busy, `find_free_port` uses the next free port (`8766` when `8765` is taken). |
| `LM_STUDIO_URL` | Base URL of the local model, default `http://127.0.0.1:8080/v1` |
| `LM_STUDIO_API_KEY` | Key for the local server, if it requires one |
| `QWEN_MODEL` | Model name, if the server does not report one |
| `AGY_BIN`, `CURSOR_AGENT_BIN`, `CURSOR_BIN`, `CLAUDE_BIN`, `CODEX_BIN`, `LMS_BIN` | Explicit path to a program |
| `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN` | Optional bridge to ConversationService |

## Updates

Settings has **Updates**. The version comes from `app/version.py`. A git checkout also shows the short commit.

**Check automatically** is on by default. The board checks on startup and every 6 hours. You can change the interval.

**Install automatically** is off by default. A git checkout runs `git fetch` (that is the download) and then waits. Press **Install update** to fast-forward. If you turn **Install automatically** on, the board applies the update only when no agent is running.

A git checkout updates with `git fetch` and `git merge --ff-only` onto the configured branch (`main`). It refuses when tracked files have uncommitted changes, or when history has diverged. It does not stash, reset, or delete your commits. Untracked files are left alone. The checkout has to already be on that branch.

After a successful install the board exits with code 75. `start.bat` (the window you launched) starts it again on the same host and the port chosen the same way as the first start. The open page waits and reloads. A start that was not made from `start.bat` still uses a separate helper process.

A folder that is not a git checkout (a zip install) downloads the latest GitHub Release, or the zip of `main` if there is no release. For a private repository, put a GitHub token in Settings. Git checkouts use the git credentials already on the computer instead. Applying the zip replaces program files and leaves `data/` untouched (the database and `data/library`). The previous program files are copied to `data/updates/backup` so **Restore previous version** can put them back.

Nothing is installed while an agent run is in progress. If `requirements.txt` changed, the board runs `pip install -r requirements.txt` before it exits. The page then shows **Updated to …** with the commit subjects or the release notes.

## What stays out of git

`data/` (including `data/library/` and the database), `.env` files, keys, and stray logs are not committed. One-off scratch scripts named `_*` in the repo root are ignored too. The database holds your project paths, agent keys, and the remote-access key. Do not copy it into the repository or send it to anyone. After you pull this version, restart the board so the library migration runs. If old `_*` scratch files are still on disk, you can delete them locally. On a phone, open the QR code from Settings again so it picks up the access key.

## License

GNU GPL v3. The text is in [LICENSE](LICENSE).
