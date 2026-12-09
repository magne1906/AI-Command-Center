**English** · [Українська](README.uk.md)

# AI Command Center for Windows

A local Kanban board for running AI agents inside your project folders on Windows. The board does not upload tasks, keys, or paths anywhere: they stay in a local SQLite database. A model is contacted only where that agent is configured to go.

Default engines:

- **Antigravity** — the `agy` CLI, plus an optional bridge to `ConversationService`
- **Cursor** — `cursor-agent` / `cursor agent`, and opening the project in Cursor IDE
- **Local Qwen** — an OpenAI-compatible server (PolyStrata, LM Studio, Ollama, or your own URL) that can list files, edit them, search, show `git diff`, and run PowerShell
- **Claude Code** and **Codex CLI** — available when the matching binary is already on the machine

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

Double-clicking `start.bat` does the same thing. The board opens at `http://127.0.0.1:8765`. If that port is taken, the app picks the next free port and prints the address in the console.

Check that Windows can see Python:

```powershell
python --version
```

The version must be `Python 3.11` or newer. If the command is not found, close the terminal and open it again after installing Python. Run `python` and `pip` from the project folder, not from `System32`.

On the first open, the board asks which models to keep: Antigravity, Cursor, local Qwen (and the concrete model names if that server is already running), Claude Code, and Codex. Engines found on this computer start checked. A model you turn off disappears from filters and the agent list. Its cards and profiles stay and come back if you enable it again. Change the set later from settings, with **Change model set**.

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
- From a phone on the same network, open the LAN address. The board can show a QR code for that address and includes a PWA manifest.
- Cloudflare Quick Tunnel or ngrok can expose the board. A request from outside without the access key is rejected. The key is created locally and can be rotated.

## Agents and permissions

Built-in roles: architect, developer, code reviewer, SEO, marketer, web designer. Add your own in **Roles and agents**.

The permission mode is set on the card and on the agent:

| Mode | What is allowed |
|---|---|
| Read only | Inspect the project and write a result. File writes and commands are blocked. |
| Ask for approval | Before a file write or a command, the card moves to **Waiting for approval** and shows a diff. |
| Auto-edit files | File edits proceed. PowerShell still asks. |
| Full autopilot | The agent runs without pauses. |

Local Qwen can list files, read them, search code, show `git diff`, write, replace a snippet, and run PowerShell. It will not open a path outside the task's working folders.

## Hand-off

An architect in read-only mode studies the project and writes a brief. In **Brief and hand-off**, one action sends that brief to the assignee — Cursor, Qwen, or another agent on the card. The hand-off skill requires a goal, a file list, edge cases, and a check you can actually run.

## Skills

A skill is an instruction mixed into the agent and card prompt. Write your own text on the board, upload a `.md` file, or import a `SKILL.md` from a GitHub link (one file, a folder, or a repository).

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

The editor skill has these styles built in: **Wire** (`Лента`), **Reportage** (`Репортаж`), **Explainer** (`Разбор`), **Column** (`Колонка`), **How-to** (`Инструкция`), **Post** (`Пост`). In a task, write `Стиль: Лента` (or another name in parentheses). If that line is missing, the agent picks the nearest style and starts the answer with `Стиль: <name>`. Styles are not mixed.

## Git and Windows folders

**Git status and diff** shows the branch, the file list, and a highlighted unified diff for the active project.

From the board you can open the project folder in Cursor IDE, in the `agy` terminal, in PowerShell, and in File Explorer.

## Environment settings

Secrets are not hard-coded. An empty value means "find the binary on this machine" or "there is no key".

| Variable | Meaning |
|---|---|
| `AICC_HOST` | Server host, default `0.0.0.0` |
| `AICC_PORT` | Port, default `8765` |
| `LM_STUDIO_URL` | Base URL of the local model, default `http://127.0.0.1:8080/v1` |
| `LM_STUDIO_API_KEY` | Key for the local server, if it requires one |
| `QWEN_MODEL` | Model name, if the server does not report one |
| `AGY_BIN`, `CURSOR_AGENT_BIN`, `CURSOR_BIN`, `CLAUDE_BIN`, `CODEX_BIN`, `LMS_BIN` | Explicit path to a program |
| `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN` | Optional bridge to ConversationService |

## What stays out of git

`data/`, `.env` files, keys, and stray logs are not committed. The database holds your project paths, agent keys, and the remote-access key. Do not copy it into the repository or send it to anyone.

## License

GNU GPL v3. The text is in [LICENSE](LICENSE).
