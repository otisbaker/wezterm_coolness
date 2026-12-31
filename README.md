# WezTerm Configuration & AI Engineering Cockpit

A macOS WezTerm setup themed in **Catppuccin Frappé** with frosted transparency, a pill-styled bottom tab & telemetry bar, an iTerm2-friendly keymap that preserves WezTerm's defaults, a zero-subprocess fuzzy `~/dev` workspace switcher, clickable `file:line` editor links, and real-time status tracking across **Antigravity CLI (`agy`)**, **Claude Code (`claude`)**, **OpenCode (`opencode`)**, and **Gemini CLI (`gemini`)**.

---

## Architecture & File Map

Works from any WezTerm config directory (`wezterm.config_dir` is used to locate helper scripts—no hard-coded `~/.config/wezterm` or `/opt/homebrew/bin/lazygit` paths required):

| File | Role |
| --- | --- |
| `wezterm.lua` | Main WezTerm configuration: visuals, pill tab bar, dual bottom status bars, live & hook-driven AI status tracking, unified 3-pane cockpit launcher, fuzzy project switcher, `file:line` `$EDITOR` link handler, quick-select patterns, and keybindings. |
| `scripts/ai-hook.py` | Lightweight per-pane lifecycle hook handler for **Claude Code** (`--tool claude`) and **Gemini CLI** (`--tool gemini`). Writes atomic per-pane JSON files under `~/.cache/wezterm-ai/<pane_id>.json`. |
| `scripts/agy-hook.py` | **Antigravity CLI** lifecycle hook handler (`SessionStart`, `PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`). Writes per-session JSON and `_summary.json` under `~/.cache/agy-sessions/` and sends macOS notifications when unfocused. |
| `scripts/ai-monitor.py` | Interactive Catppuccin Frappé TUI dashboard for live Antigravity, Claude Code, OpenCode, and Gemini sessions. Combines `ps`/`lsof`, `wezterm cli`, and hook cache files; lets you jump straight to any session's pane. |
| `scripts/status-probe.py` | Non-blocking background telemetry probe writing per-window atomic JSON (`~/.cache/wezterm-status/state-win-<id>.json`) and a shared port cache (`ports.json`). Collects lock-safe git status (`--no-optional-locks`), listening local dev ports, and contextual runtime versions. |

> All helper scripts use Python 3's standard library only (no third-party packages required).

---

## Keyboard Shortcuts

### AI Cockpit & Monitor Menu (`Cmd+Shift+A`)

Press `Cmd+Shift+A` to enter the one-shot `COCKPIT` key table (shown as a peach `󰌌 COCKPIT` pill in the bottom-left bar; times out after 2s or press `Esc` to cancel), then press:

| Sequence | Action | Details |
| --- | --- | --- |
| `Cmd+Shift+A` → `a` | Launch **Antigravity** Cockpit | 3-pane tab: `agy` (left 60%), `lazygit` or shell (top-right 40%×65%), `ai-monitor.py` (bottom-right 40%×35%). |
| `Cmd+Shift+A` → `c` | Launch **Claude Code** Cockpit | Same 3-pane layout running `claude` on the left. |
| `Cmd+Shift+A` → `o` | Launch **OpenCode** Cockpit | Same 3-pane layout running `opencode` on the left. |
| `Cmd+Shift+A` → `m` | Open standalone AI Monitor | Opens `ai-monitor.py` in a 30% bottom split. |
| `Cmd+Shift+W` | Close cockpit tab / close tab | On a cockpit tab created by the launcher: closes the whole tab immediately (no prompt). On any other tab: closes the tab with confirmation. |
| `Shift+Enter` | Insert newline (`\x1b\r`) | Useful for multi-line prompts inside AI CLIs. |

> WezTerm's built-in `Ctrl+W` (passed through to shells/prompts), `Ctrl+Shift+C` (Copy), `Ctrl+Shift+P` (Command Palette), `Ctrl+Shift+K` (Clear Scrollback), `Ctrl+Shift+L` (Debug Overlay), and `Ctrl+Shift+M` (Hide) are preserved unmodified.

### Workspaces, Navigation & Panes

| Shortcut | Action | Details |
| --- | --- | --- |
| `Cmd+Shift+P` | Fuzzy Project & Workspace Switcher | Jump to any active workspace or spawn a named workspace for any folder in `~/dev`. |
| `Cmd+T` / `Ctrl+Shift+T` / `+` | Open new tab in `~` | Always starts new tabs in your home directory instead of inheriting the current pane's CWD. |
| `Cmd+D` | Split pane side-by-side (horizontal) | iTerm2-style split in current domain. |
| `Cmd+Shift+D` | Split pane top/bottom (vertical) | iTerm2-style split in current domain. |
| `Cmd+W` | Close current pane | Closes only the active pane, with confirmation. |
| `Cmd+Shift+Z` | Toggle pane zoom | Displays a `ZOOM` indicator in the status bar and tab. |
| `Cmd+Opt+←/↓/↑/→` | Focus adjacent pane | Directional pane navigation. |
| `Cmd+Opt+Shift+←/→` | Resize pane horizontally | Adjusts width by 5 columns. |
| `Cmd+Opt+Shift+↑/↓` | Resize pane vertically | Adjusts height by 3 rows. |

### Editing, Selection & Terminal Utilities

| Shortcut | Action | Details |
| --- | --- | --- |
| `Ctrl+Shift+Space` | Quick Select | Copy git commit hashes (7–40 hex chars), file paths with optional `:line:col`, or UUIDs in two keystrokes. |
| `Cmd+K` | Clear scrollback & viewport | Standard macOS clear. |
| `Cmd+Click` on `file:line` | Open file at line in `$EDITOR` | Resolves relative paths against the pane's CWD (or git root) and opens `$EDITOR +line <file>` (supports `nvim`/`vim`/`hx` in a new tab and `code`/`cursor`/`zed`/`subl` directly). |
| Left `Option` | Acts as `Alt` / `Meta` | Enables word movement/deletion (`Opt+B`, `Opt+F`, `Opt+Backspace`). Right `Option` keeps macOS composed characters. |

### Inside the `ai-monitor.py` Dashboard

| Key | Action |
| --- | --- |
| `↑` / `k` and `↓` / `j` | Move selection up / down |
| `Enter` | Jump directly to the selected session's WezTerm pane (`wezterm cli activate-pane`) |
| `c` | Clear ended/stale session files from `~/.cache/agy-sessions/` and `~/.cache/wezterm-ai/` |
| `r` | Force immediate refresh |
| `q` / `Ctrl+C` | Quit monitor (drops into a login `zsh`) |

---

## How Each Feature Works

### 1. 3-Pane AI Engineering Cockpit (`Cmd+Shift+A` → `a` / `c` / `o`)

Transforms the active tab into a 3-pane workspace rooted at the current pane's working directory:

```text
┌────────────────────────────────────┬──────────────────────────┐
│                                    │  lazygit (if git repo)   │
│                                    │  or plain shell          │
│     agy / claude / opencode        │  (40% W × 65% H)         │
│            (60% W)                 ├──────────────────────────┤
│                                    │  ai-monitor.py          │
│                                    │  (live session TUI)      │
│                                    │  (40% W × 35% H)         │
└────────────────────────────────────┴──────────────────────────┘
```

- **Safe shell-only launch**: Only wipes scrollback and sends the launch command (`agy`, `claude`, or `opencode`) if the left pane is sitting at an interactive shell (`zsh`, `bash`, `fish`, `sh`), so triggering it from inside `nvim` or another running program never types into it.
- **Smart git detection**: Runs `git rev-parse --is-inside-work-tree` to decide whether the top-right pane opens `lazygit` (resolved via `PATH` configured in `config.set_environment_variables`) or a plain shell. Exiting `lazygit` or `ai-monitor.py` drops into a login `zsh`.
- **Safe teardown (`Cmd+Shift+W`)**: Only tabs explicitly marked in `wezterm.GLOBAL` by the cockpit launcher close without confirmation on `Cmd+Shift+W`. Stale markers for closed tabs are automatically pruned during status updates.

### 2. Multi-AI Real-Time Status Tracking (Antigravity, Claude Code, OpenCode, Gemini CLI)

Supported AI CLIs and their icons:

| Tool | Icon | Detection & Status Source |
| --- | --- | --- |
| **Antigravity (`agy`)** | `󰚩` | `agy-hook.py` (`~/.cache/agy-sessions/`) + live pane inspection |
| **Claude Code (`claude`)** | `🧠` | `ai-hook.py --tool claude` (`~/.cache/wezterm-ai/<pane_id>.json`), with live pane inspection fallback |
| **OpenCode (`opencode`)** | `🤖` | Live pane inspection (permission/question overlays, status strip spinners) |
| **Gemini CLI (`gemini`)** | `✦` | `ai-hook.py --tool gemini` (`~/.cache/wezterm-ai/<pane_id>.json`), with live pane/title inspection fallback |

#### Unified AI Status Colors (Tabs, Left Status Pill & Monitor)

Statuses are prioritized from most urgent to least urgent so multi-pane tabs and the global pill always surface what needs attention first:

| Priority | Status | Color | Icon | Meaning |
| --- | --- | --- | --- | --- |
| 1 | `error` | Red (`#e78284`) | `✗` | Session stopped with an error |
| 2 | `waiting` | Yellow (`#e5c890`) | `󰂞` | Needs your **approval** (permission/sandbox prompt) or **answer** (question) |
| 3 | `thinking` / `working` / `compacting` | Peach (`#ef9f76`) | Tool icon / spinner | Actively generating, running tools, or compacting context |
| 4 | `idle` / `ready` | Green (`#a6d189`) | Tool icon / `✓` / `○` | Ready for your next prompt |
| — | Non-AI tab | Blue (`#8caaee`, active) / Surface (`#414559`, inactive) | Process icon | Standard shell/tool tab (`nvim`, `lazygit`, `python`, `node`, `go`, `rust`, `docker`, `ssh`) |

> `ai-monitor.py` watches its own file modification timestamp and auto-reloads seamlessly via `os.execv` when edited on disk.

### 3. Bottom Pill Tab Bar & Dual Status Bars

The tab bar sits at the bottom (`tab_bar_at_bottom = true`, `use_fancy_tab_bar = false`) and updates every `1000ms` (with cross-window throttling so AI pane inspection runs at most once per tick across all windows, and `format-tab-title` reads only cached in-memory state):

```text
[ Workspace ] [ AI Status ] [ Mode ] [ ZOOM ]   (1 tab) (2 tab) (+)   [ Ports ] [ Runtimes ] [ CWD ] [ Git ] [ Battery ] [ Clock ]
```

- **Left Status**:
  - **Workspace pill** (mauve): Shown whenever you are in a workspace other than `default`.
  - **AI Status pill**: Live summary across all running AI panes (e.g., `my-app: approval`, `1 approval · 2 working`, `my-app: compacting`, `2 idle`).
  - **Key Table pill** (peach): Shown when a WezTerm key table/mode is active (e.g., `󰌌 COCKPIT`).
  - **Zoom pill** (yellow): Shown when a pane in the active tab is zoomed.
- **Right Status (powered by `status-probe.py`)**:
  - Keyed per window (`state-win-<id>.json`) so multiple windows in different directories never clobber each other or thrash the probe; `git status` runs with `--no-optional-locks` to avoid contending on `.git/index.lock`.
  - **Listening Dev Ports** (teal, shared 5s cache in `ports.json`): Up to 3 listening dev TCP ports (`+N` if more).
  - **Contextual Runtime Versions** (full `X.Y.Z` versions, up to 2 per project, cached 25s per CWD): Python, Java (SDKMAN / `$JAVA_HOME` without spawning a JVM), Kotlin, Scala, Bun, Deno, Node, Go, Rust, Ruby, PHP, Swift, .NET, Elixir, Zig, Dart, Lua, C/C++, Haskell, Perl, and Julia (including `.tool-versions` for `asdf`/`mise`).
  - **Current Directory** (blue): Active pane working directory with `~` home abbreviation and middle truncation.
  - **Git Status** (mauve when clean, peach when dirty): Branch name (or short SHA when detached), dirty file count (`*N`), and ahead/behind counts (`↑N`, `↓N`).
  - **Battery & Clock**: Color-coded battery percentage and 24-hour local + UTC clock (`HH:MM · HH:MM UTC`).

### 4. Fuzzy Project & Workspace Switcher (`Cmd+Shift+P`)

Opens WezTerm's fuzzy `InputSelector` populated with all active workspaces plus every non-hidden folder inside `~/dev` discovered via `wezterm.glob` (no subprocesses). Selecting a `~/dev/<project>` folder switches to or spawns a named workspace rooted at that directory.

### 5. Clickable `file:line` Links

Any `path/to/file.ext:42` (or `path/to/file.ext:42:10`) in terminal output becomes an `edit:` link handled by `wezterm.on("open-uri")`:
- Resolves relative paths against the active pane's working directory (falling back to the git repo root if needed).
- Opens GUI editors (`code`, `cursor`, `zed`, `subl`) directly in the background, or launches terminal editors (`$EDITOR`, defaulting to `nvim`, with `+line` or `file:line` for `hx`/`helix`) in a new tab.

---

## Installation

### 1. Install Dependencies (macOS / Homebrew)

```bash
brew install --cask wezterm font-jetbrains-mono-nerd-font
brew install lazygit
```

Ensure `python3`, `git`, and whichever AI CLIs you use (`agy`, `claude`, `opencode`, `gemini`) are available on your `PATH`.

### 2. Install the WezTerm Config

`wezterm.lua` resolves scripts relative to `wezterm.config_dir`, so it works whether you symlink, copy, or point `WEZTERM_CONFIG_FILE` directly at this checkout.

**Option A — Symlink this repository (recommended):**

```bash
[ -e ~/.config/wezterm ] && mv ~/.config/wezterm ~/.config/wezterm.bak
mkdir -p ~/.config
ln -s "$(pwd)" ~/.config/wezterm
chmod +x ~/.config/wezterm/scripts/*.py
```

**Option B — Copy files directly:**

```bash
mkdir -p ~/.config/wezterm/scripts
cp wezterm.lua ~/.config/wezterm/wezterm.lua
cp scripts/*.py ~/.config/wezterm/scripts/
chmod +x ~/.config/wezterm/scripts/*.py
```

WezTerm reloads `wezterm.lua` automatically on save (or press `Cmd+R`).

### 3. Connect AI Lifecycle Hooks (Optional, Recommended)

Even without hooks, live pane inspection detects approvals, questions, active turns, and idle states automatically. Configuring hooks makes status detection instant and immune to UI wording changes.

*(Replace `~/.config/wezterm/scripts` below with your checkout path if installed elsewhere.)*

#### Claude Code (`~/.claude/settings.json`)

```json
{
  "hooks": {
    "SessionStart": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "UserPromptSubmit": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "PreToolUse": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "PostToolUse": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "PostToolUseFailure": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "PermissionRequest": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "Notification": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "PreCompact": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "Stop": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ],
    "SessionEnd": [
      { "matcher": "", "hooks": [{ "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool claude" }] }
    ]
  }
}
```

#### Gemini CLI (`~/.gemini/settings.json`)

```json
{
  "hooks": {
    "SessionStart": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ],
    "BeforeAgent": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ],
    "BeforeTool": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ],
    "AfterTool": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ],
    "Notification": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ],
    "PreCompress": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ],
    "AfterAgent": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ],
    "SessionEnd": [
      { "matcher": "*", "hooks": [{ "name": "wezterm-status", "type": "command", "command": "python3 ~/.config/wezterm/scripts/ai-hook.py --tool gemini" }] }
    ]
  }
}
```

#### Antigravity CLI (`~/.gemini/config/hooks.json`)

```json
{
  "wezterm-status": {
    "SessionStart": [
      { "type": "command", "command": "python3 ~/.config/wezterm/scripts/agy-hook.py", "timeout": 5 }
    ],
    "PreInvocation": [
      { "type": "command", "command": "python3 ~/.config/wezterm/scripts/agy-hook.py", "timeout": 5 }
    ],
    "PreToolUse": [
      {
        "matcher": "ask_question",
        "hooks": [
          { "type": "command", "command": "python3 ~/.config/wezterm/scripts/agy-hook.py", "timeout": 5 }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "*",
        "hooks": [
          { "type": "command", "command": "python3 ~/.config/wezterm/scripts/agy-hook.py", "timeout": 5 }
        ]
      }
    ],
    "Stop": [
      { "type": "command", "command": "python3 ~/.config/wezterm/scripts/agy-hook.py", "timeout": 5 }
    ]
  }
}
```

---

## Requirements & Assumptions

- **OS**: macOS (uses `macos_window_background_blur`, `osascript` notifications in `agy-hook.py`, `/usr/sbin/lsof`, and Homebrew `PATH` defaults under `/opt/homebrew/bin` and `/usr/local/bin`).
- **Font**: `JetBrainsMono Nerd Font` installed for Nerd Font icons and ligatures.
- **Tools**: `python3`, `git`, `lazygit`, and any of `agy`, `claude`, `opencode`, `gemini`.
- **Workspace root**: Project switcher scans `~/dev` (`DEV_DIR` in `wezterm.lua`).
