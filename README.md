# Horizon

A personal productivity desktop app for Windows, built with Python and PySide6 (Qt).  
Manage notes, tasks, projects, deliverables, and calendar — all in one place, stored locally in SQLite.

---

## Features

- **Notes** — Rich Markdown editor with live preview, version history, tags, and folder organization
- **Tasks** — Kanban-style task management with subtasks, priorities, buckets, and states
- **Projects** — Group notes, tasks, folders, and deliverables per project
- **Deliverables** — Track work outputs with templates and state lifecycle
- **Tags** — Auto-extracted `#hashtags` from note/task body, searchable globally
- **Full-text search** — FTS5-powered search across notes, tasks, and projects
- **Calendar** — Outlook calendar integration (reads meetings via `win32com`), with day-by-day navigation;
  drag a task from a board onto the timeline to schedule it (30 min slot, snapped to the quarter hour);
  drag its bottom edge or use right-click > Durée to change its duration
- **Outlook sync** — a task scheduled on the calendar also creates an Outlook appointment (task title,
  or marked private so people you share your calendar with don't see the subject), kept in step when the
  task is moved, resized or removed; choice in Settings, or per task with right-click
- **Drag a note out** — drag a note from the Notes list or a project's tree into any other application
  (AI prompt, OneNote, Outlook / Copilot…) to drop its Markdown; hold Shift to drop a `.md` file instead;
  right-click > « Copier en Markdown » does the same through the clipboard
- **Layout** — Project bar on the left, top or bottom, or hidden; projects, calendar and notes/tasks
  windows can each be shown or hidden; resizable panels, sizes remembered per bar position
- **Main menu (☰)** — Settings (windows, layout, theme, text size), keyboard shortcuts help, and
  Version (running version, checks GitHub Releases for a newer one)
- **Themes** — Light (`terminal.json`), dark (`dark.json`) or automatic (follows the Windows app mode),
  defined as JSON in `src/horizon/themes/`; changing it offers to restart Horizon to apply it
- **Keyboard shortcuts** — `Ctrl+1`…`Ctrl+7` views, `Ctrl+Shift+F` search, `Ctrl+Shift+N` / `Ctrl+Shift+T`
  new note / task, `Ctrl+Shift+P` / `A` / `W` toggle projects / calendar / notes-tasks,
  `Ctrl+Alt+=` / `-` / `0` text size, `Ctrl+,` settings, `F1` all shortcuts (see `src/horizon/shortcuts.py`)
- **HTTP API** — Local REST API for external integrations (port stored in `~/.horizon/api.port`)
- **MCP server** — Model Context Protocol server for AI agent integration

---

## Requirements

- Python 3.11+
- Windows (required for `pywin32` hotkeys and Outlook calendar integration)

---

## Setup

```powershell
# 1. Clone the repo
git clone https://github.com/Wawawum/Horizon.git
cd Horizon

# 2. Create and activate a virtual environment
python -m venv venv
.\venv\Scripts\Activate.ps1

# 3. Install in editable mode
pip install -e .
```

Installing (editable or not) also downloads the embedded draw.io editor (~47 MB, not versioned,
needed by the Diagrams module) through `hatch_build.py`, which runs `tools/fetch_drawio.py`.

The SQLite database is created automatically on first launch at `~/.horizon/horizon.db`.  
No manual schema initialization is needed.

---

## Running

```powershell
# Launch the desktop app
horizon

# Or, equivalently
python -m horizon
```

On Windows you can also double-click [`Lancer-Horizon.bat`](Lancer-Horizon.bat) at the repo root.
It launches the app without a console using the repo's `.venv`; on first run it creates that
virtual environment and installs Horizon in editable mode (it reinstalls if `.venv` points at
another checkout), and it fetches draw.io when it is missing or outdated.

Only one instance of Horizon can run at a time: a second launch shows a warning and exits.

The local HTTP API starts automatically alongside the app (default port in `~/.horizon/api.port`).

To run the MCP server separately (for AI agent integration):

```powershell
horizon-mcp
```

---

## Building a Windows executable

Every push to `main` and every pull request triggers
[`.github/workflows/build.yml`](.github/workflows/build.yml), which freezes the app with
PyInstaller on a Windows runner and uploads `Horizon-<version>-win64.zip` as a workflow
artifact. Tagging a commit `v*` additionally attaches that zip to a GitHub Release.

To reproduce the build locally:

```powershell
pip install . -r requirements-build.txt
python tools/make_icon.py          # optional, produces build/horizon.ico
pyinstaller --noconfirm horizon.spec
.\dist\Horizon\Horizon.exe
```

The build is `--onedir`, not `--onefile`: the app loads its resources into a
`QWebEngineView` through `file://` URLs, which onefile re-extracts to a temp directory on
every launch. Expect roughly 570 MB unpacked (~210 MB zipped), most of it QtWebEngine.

Dependencies are constrained at two levels: [`pyproject.toml`](pyproject.toml) carries
version bounds so a fresh `pip install -e .` cannot pull an incompatible release (mcp 2.x
dropped the low-level API `mcp_server.py` uses), while
[`requirements-build.txt`](requirements-build.txt) pins exact versions so two builds of the
same commit produce the same executable. Bump a version there, let CI pass, and launch the
resulting exe before merging.

Resources resolved at runtime via `Path(__file__).parent` must be declared in
[`horizon.spec`](horizon.spec) — if you add a directory next to the Python modules that is
read from disk (rather than through the Qt resource system in `resources.qrc`), add it to
`datas` there too.

### Updates

A few seconds after startup, Horizon asks the GitHub API for the latest
[Release](https://github.com/Wawawum/Horizon/releases/latest). When it is newer than the
running version, a dialog offers to install it: the executable downloads
`Horizon-<version>-win64.zip`, checks its SHA-256 against the release, extracts it next to
the install folder, then quits; a detached PowerShell script swaps the folders and relaunches
Horizon. The database and preferences live in `~/.horizon/`, outside the replaced folder.
Run from source, Horizon only points to the release — update the repository with git.

The running version comes from `src/horizon/VERSION`, written by CI from the tag before
PyInstaller runs, so the updater depends on the asset name `Horizon-<version>-win64.zip`.
Each step is logged to `~/.horizon/updates/update.log`.

---

## Architecture

```
UI Layer          │  src/horizon/widgets/   — PySide6 QWidget components
Data Layer        │  src/horizon/*.py       — Dataclasses + Repositories (SQLite)
Infrastructure    │  api_server.py          — HTTP REST API (stdlib http.server)
                  │  mcp_server.py          — MCP server
                  │  database.py            — SQLite connection + DDL + migrations
```

Data flow: **User action → Qt Signal → Widget → Repository → SQLite**

---

## Project Structure

```
src/horizon/
├── app.py                   # MainWindow — top-level orchestration
├── database.py              # Database class, DDL, migrations
├── api_server.py            # Local HTTP REST API
├── mcp_server.py            # MCP server entry point
├── preferences.py           # User preferences (JSON)
├── <entity>.py              # Dataclass + Repository per entity
│   (note, task, project, deliverable, tag, folder, image, search…)
├── widgets/
│   ├── __init__.py          # Public widget exports
│   ├── notes.py             # NotesListWidget, NoteDetailWidget
│   ├── project.py           # ProjectListWidget, ProjectDetailWidget
│   ├── deliverables.py      # Deliverable widgets
│   ├── calendar.py          # CalendarMeeting widget
│   └── …
├── themes/                  # terminal.json — the theme palette
└── resources/               # Bundled JS/CSS (highlight.js, mermaid)
```

---

## Contributing

See [AGENTS.md](AGENTS.md) for coding conventions, architecture patterns, and step-by-step guides for adding new features — written for both human contributors and AI coding agents.

---

## License

Horizon is released under the [MIT License](LICENSE).

Bundled third-party resources (JetBrains Mono, highlight.js, Mermaid, CodeMirror) keep their
own licenses — see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
