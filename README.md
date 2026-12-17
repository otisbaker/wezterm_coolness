# WezTerm Configuration & Antigravity Engineering Cockpit

A macOS WezTerm setup themed in **Catppuccin Frappé** with frosted transparency, a pill-styled bottom tab & telemetry bar, an iTerm2/Vim-friendly keymap, a fuzzy `~/dev` workspace switcher, and deep real-time integration with **Antigravity CLI (`agy`)**.

---

## Architecture & File Map

Installed into `~/.config/wezterm/`:

| File | Role |
| --- | --- |
| `wezterm.lua` | Main WezTerm configuration: visuals, pill tab bar, dual bottom status bars, live in-memory Antigravity pane inspection, 3-pane cockpit launcher, fuzzy project switcher, quick-select/hyperlink rules, and keybindings. |
| `scripts/agy-hook.py` | Antigravity CLI lifecycle hook handler (`SessionStart`, `PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`). Writes per-session JSON and `_summary.json` under `~/.cache/agy-sessions/` and sends macOS notifications when unfocused. |
| `scripts/agy-monitor.py` | Interactive Catppuccin Frappé TUI dashboard for live Antigravity sessions. Combines `ps`/`lsof`, `wezterm cli`, and hook cache files; lets you jump straight to any session's pane. |
| `scripts/status-probe.py` | Non-blocking background telemetry probe writing atomic JSON to `~/.cache/wezterm-status/state.json`. Collects git status, listening local dev ports, and contextual runtime versions. |

> All helper scripts use Python 3's standard library only (no third-party packages required).

---

## Keyboard Shortcuts

### Antigravity Cockpit & Monitor

| Shortcut | Action | Details |
| --- | --- | --- |
| `Ctrl+Shift+C` | Launch 3-pane Antigravity Cockpit | Splits current tab into `agy` (left 60%), `lazygit` or shell (top-right 40%×65%), and `agy-monitor.py` (bottom-right 40%×35%). |
| `Ctrl+Shift+M` | Open standalone Antigravity Monitor | Opens `agy-monitor.py` in a 30% bottom split. |
| `Ctrl+W` | Smart cockpit close / send `Ctrl+W` | On a cockpit tab: closes the entire tab immediately (no confirmation). On normal tabs: passes `Ctrl+W` through to the shell. |
| `Cmd+W` | Smart cockpit close / close pane | On a cockpit tab: closes the entire tab immediately (no confirmation). On normal tabs: closes the active pane (with confirmation). |
| `Shift+Enter` | Insert newline (`\x1b\r`) | Useful for multi-line prompts inside `agy`. |

### Workspaces, Navigation & Panes

| Shortcut | Action | Details |
| --- | --- | --- |
| `Ctrl+Shift+P` / `Cmd+Shift+P` | Fuzzy Project & Workspace Switcher | Jump to any active workspace or spawn a named workspace for any directory in `~/dev`. |
| `Cmd+T` / `Ctrl+Shift+T` / `+` | Open new tab in `~` | Always starts new tabs in your home directory instead of inheriting the current pane's CWD. |
| `Cmd+D` | Split pane side-by-side (horizontal) | iTerm2-style split in current domain. |
| `Cmd+Shift+D` | Split pane top/bottom (vertical) | iTerm2-style split in current domain. |
| `Cmd+Shift+Z` | Toggle pane zoom | Displays a `ZOOM` indicator in the status bar and tab. |
| `Cmd+Opt+←/↓/↑/→` | Focus adjacent pane | Directional pane navigation. |
| `Ctrl+Shift+H/J/K/L` | Focus adjacent pane (Vim keys) | Directional pane navigation (Left / Down / Up / Right). |
| `Cmd+Opt+Shift+←/→` | Resize pane horizontally | Adjusts width by 5 columns. |
| `Cmd+Opt+Shift+↑/↓` | Resize pane vertically | Adjusts height by 3 rows. |

### Editing, Selection & Terminal Utilities

| Shortcut | Action | Details |
| --- | --- | --- |
| `Ctrl+Shift+Space` | Quick Select | Copy git commit hashes (7–40 hex chars), file paths with optional `:line:col`, or UUIDs in two keystrokes. |
| `Cmd+K` | Clear scrollback & viewport | Standard macOS clear. |
| Left `Option` | Acts as `Alt` / `Meta` | Enables word movement/deletion (`Opt+B`, `Opt+F`, `Opt+Backspace`). Right `Option` keeps macOS composed characters. |

### Inside the `agy-monitor.py` Dashboard

| Key | Action |
| --- | --- |
| `↑` / `k` and `↓` / `j` | Move selection up / down |
| `Enter` | Jump directly to the selected session's WezTerm pane (`wezterm cli activate-pane`) |
| `c` | Clear ended/stale session files from `~/.cache/agy-sessions/` |
| `r` | Force immediate refresh |
| `q` / `Ctrl+C` | Quit monitor (drops into a login `zsh`) |

---

## How Each Feature Works

### 1. 3-Pane Antigravity Engineering Cockpit (`Ctrl+Shift+C`)

Pressing `Ctrl+Shift+C` transforms the active tab into a 3-pane workspace rooted at the current pane's working directory:

```text
┌────────────────────────────────────┬──────────────────────────┐
│                                    │  lazygit (if git repo)   │
│                                    │  or plain shell          │
│       agy (Antigravity CLI)        │  (40% W × 65% H)         │
│            (60% W)                 ├──────────────────────────┤
│                                    │  agy-monitor.py          │
│                                    │  (live session TUI)      │
│                                    │  (40% W × 35% H)         │
└────────────────────────────────────┴──────────────────────────┘
```

- **Clean launch**: If the left pane is sitting at an interactive shell (`zsh`, `bash`, `fish`, `sh`), WezTerm wipes scrollback/viewport and starts `agy`.
- **Smart git detection**: Runs `git rev-parse --is-inside-work-tree` to decide whether the top-right pane opens `/opt/homebrew/bin/lazygit` or a plain shell. Exiting `lazygit` or `agy-monitor.py` drops into a login `zsh` instead of closing the pane abruptly.
- **One-shot teardown**: The tab ID is recorded in `wezterm.GLOBAL` (surviving config reloads) and also matched heuristically by running processes (`agy`, `lazygit`, `agy-monitor`), allowing `Ctrl+W` or `Cmd+W` to close all 3 panes at once without a confirmation prompt.

### 2. Real-Time Antigravity Status Tracking & Notifications

Session state is tracked using a **two-layer hybrid system** so status transitions feel instant and never drift out of sync:

1. **Lifecycle Hooks (`agy-hook.py`)**
   - Receives JSON events on stdin from Antigravity CLI:
     - `SessionStart` → `ready`
     - `PreInvocation` → `thinking` (records turn start time & step count)
     - `PreToolUse` → detects `ask_question` tool calls → `waiting`
     - `PostToolUse` → `working` (tracks last tool and tool errors)
     - `Stop` → `error`, `idle`, `working` (if background tasks remain), or `waiting` if the last `PLANNER_RESPONSE` in `transcript.jsonl` ends with a real question (ignoring polite sign-offs like *"anything else?"* or *"let me know"*).
   - Writes per-conversation state to `~/.cache/agy-sessions/<conversationId>.json` and aggregates live PIDs into `_summary.json`.
   - **macOS Notifications**: When WezTerm is not frontmost or the session's pane is not active, sends an `osascript` notification (`Glass` sound) on `ask_question`, assistant questions at turn end, errors, or completed turns lasting ≥ 5 seconds.

2. **Live In-Memory Pane Inspection (`wezterm.lua` & `agy-monitor.py`)**
   - Every 500ms in `update-status` (and every 0.6s in `agy-monitor.py`), pane text is inspected directly (`mux_pane:get_lines_as_text()` / `wezterm cli get-text`).
   - Checks whether `agy`'s standard `──── / > / ────` input box is rendered:
     - **Overlay active (no input box)**: Matches approval phrases (`do you want to proceed?`, `yes, allow`, `run outside sandbox`, etc.), question UI phrases (`answer question`, `enter to submit`, numbered `1.`/`2.` menus), or modal footers → immediately marks the session `waiting` (`approval` vs `answer`).
     - **Footer contains `esc to cancel`**: Marks session actively `thinking`/`working`.
     - **Idle prompt box present**: Checks the last assistant line above the prompt box for a genuine question; otherwise clears any stale `working`/`waiting` state back to `idle`.

#### Unified AI Status Colors (Tabs, Left Status Pill & Monitor)

Statuses are prioritized in order from most urgent to least urgent so multi-pane tabs and the global pill always surface what needs attention first:

| Priority | Status | Color | Icon | Meaning |
| --- | --- | --- | --- | --- |
| 1 | `error` | Red (`#e78284`) | `✗` | Session stopped with an error |
| 2 | `waiting` | Yellow (`#e5c890`) | `󰂞` | Needs your **approval** (permission/sandbox prompt) or **answer** (question) |
| 3 | `thinking` / `working` | Peach (`#ef9f76`) | `󰚩` / spinner | Actively generating or running tools |
| 4 | `idle` / `ready` | Green (`#a6d189`) | `󰚩` / `✓` / `○` | Ready for your next prompt |
| — | Non-AI tab | Blue (`#8caaee`, active) / Surface (`#414559`, inactive) | Process icon | Standard shell/tool tab (`nvim`, `lazygit`, `python`, `node`, `go`, `rust`, `docker`, `ssh`) |

> `agy-monitor.py` also watches its own file modification timestamp and auto-reloads seamlessly via `os.execv` when edited on disk.

### 3. Bottom Pill Tab Bar & Dual Status Bars

The tab bar sits at the bottom (`tab_bar_at_bottom = true`, `use_fancy_tab_bar = false`) and updates every `500ms`:

```text
[ Workspace ] [ AI Status ] [ Mode ] [ ZOOM ]   (1 tab) (2 tab) (+)   [ Ports ] [ Runtimes ] [ CWD ] [ Git ] [ Battery ] [ Clock ]
```

- **Left Status**:
  - **Workspace pill** (mauve): Shown whenever you are in a workspace other than `default`.
  - **AI Status pill**: Live summary across all Antigravity panes (e.g., `my-app: approval`, `1 approval · 2 working`, `my-app: thinking`, `2 idle`).
  - **Key Table pill** (peach): Shown when a WezTerm key table/mode is active.
  - **Zoom pill** (yellow): Shown when a pane in the active tab is zoomed.
- **Right Status (powered by `status-probe.py`)**:
  - Spawned asynchronously in the background when CWD changes or every 4 seconds, keeping UI rendering completely non-blocking.
  - **Listening Dev Ports** (teal, cached 5s): Shows up to 3 listening TCP ports (`+N` if more). Uses `lsof -nP -iTCP -sTCP:LISTEN` filtered to dev processes (`node`, `bun`, `deno`, `python`, `uvicorn`, `java`, `go`, `cargo`, `vite`, `next`, `postgres`, `redis`, `docker`, etc.) or dev port ranges (`3000–3999`, `4000–4999`, `5000–5999`, `8000–8999`, `9000–9099`, plus `1313`, `3306`, `5432`, `6379`, `27017`), excluding system/GUI noise.
  - **Contextual Runtime Versions** (up to 2 per project, cached 25s per CWD): Checks CWD and git root for marker files and prefers fast file/symlink reads before invoking binaries:
    - **Python** (yellow): `pyproject.toml`, `requirements.txt`, `Pipfile`, `setup.py`/`cfg`, `.python-version`, `manage.py`
    - **Java** (red): `pom.xml`, `build.gradle(.kts)`, `settings.gradle(.kts)`, `.sdkmanrc`, `.java-version` (reads SDKMAN symlink without spawning a JVM)
    - **Node** (green): `package.json`, `.nvmrc`, `.node-version`, `tsconfig.json`
    - **Go** (sapphire): parses `go X.Y` from `go.mod`
    - **Rust** (peach): `Cargo.toml`
  - **Current Directory** (blue): Active pane working directory with `~` home abbreviation and smart middle truncation for deep paths.
  - **Git Status** (mauve when clean, peach when dirty): Branch name (or short SHA when detached), dirty file count (`*N`), and upstream ahead/behind counts (`↑N`, `↓N`).
  - **Battery**: Charging (sapphire), >50% (green), ≤50% (yellow), ≤20% (red).
  - **Clock**: 24-hour `HH:MM`.

### 4. Fuzzy Project & Workspace Switcher (`Ctrl+Shift+P` / `Cmd+Shift+P`)

Opens WezTerm's fuzzy `InputSelector` populated with:
1. All currently active WezTerm workspaces.
2. Every non-hidden directory inside `~/dev`.

Selecting an active workspace switches directly to it; selecting a `~/dev/<project>` folder switches to (or spawns) a workspace named `<project>` with its working directory set to that folder.

### 5. Visuals, Typography & Hyperlinks

- **Theme & Glass**: `Catppuccin Frappe`, `WebGpu` renderer (`120` max FPS, `60` animation FPS), `0.88` background opacity, `28` macOS background blur, dimmed inactive panes (`saturation = 0.88`, `brightness = 0.78`), `150×42` initial grid, `20,000` scrollback lines.
- **Font**: `JetBrainsMono Nerd Font` (`13.5pt`, `1.15` line height, `Light` FreeType target, ligatures `calt`/`clig`/`liga` enabled) with `Apple Color Emoji` fallback.
- **Cursor & Bell**: `BlinkingBar` (`550ms`), audible bell disabled, subtle cursor-color visual flash (`60ms` in / `100ms` out).
- **Hyperlinks**: Default URL rules plus clickable `path/to/file.ext:line` patterns (`file://$1`).

---

## Installation

### 1. Install Dependencies (macOS / Homebrew)

```bash
brew install --cask wezterm font-jetbrains-mono-nerd-font
brew install lazygit
```

Ensure `python3`, `git`, and Antigravity CLI (`agy`) are available on your `PATH`.

### 2. Install the WezTerm Config

**Option A — Symlink this repository (recommended)** so edits and `git pull` stay in sync automatically:

```bash
# Back up any existing config first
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

WezTerm automatically reloads `wezterm.lua` when saved (or press `Cmd+R` / restart WezTerm).

### 3. Connect Antigravity CLI Lifecycle Hooks (Optional, Recommended)

To enable hook-driven session tracking, turn duration stats, and unfocused macOS notifications, add the `wezterm-status` hook entry to `~/.gemini/config/hooks.json`:

```json
{
  "wezterm-status": {
    "SessionStart": [
      {
        "type": "command",
        "command": "python3 ~/.config/wezterm/scripts/agy-hook.py",
        "timeout": 5
      }
    ],
    "PreInvocation": [
      {
        "type": "command",
        "command": "python3 ~/.config/wezterm/scripts/agy-hook.py",
        "timeout": 5
      }
    ],
    "PreToolUse": [
      {
        "matcher": "ask_question",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.config/wezterm/scripts/agy-hook.py",
            "timeout": 5
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.config/wezterm/scripts/agy-hook.py",
            "timeout": 5
          }
        ]
      }
    ],
    "Stop": [
      {
        "type": "command",
        "command": "python3 ~/.config/wezterm/scripts/agy-hook.py",
        "timeout": 5
      }
    ]
  }
}
```

> Even without hooks configured, live in-memory WezTerm pane inspection still detects approvals, questions, active turns, and idle states automatically.

---

## Requirements & Assumptions

- **OS**: macOS (uses `macos_window_background_blur`, `osascript` notifications, `/usr/sbin/lsof`, and Homebrew paths under `/opt/homebrew/bin`).
- **WezTerm**: Installed via Homebrew (`/opt/homebrew/bin/wezterm`).
- **Font**: `JetBrainsMono Nerd Font` installed for Nerd Font icons and ligatures.
- **Tools**: `python3`, `git`, `lazygit` (`/opt/homebrew/bin/lazygit`), and `agy` (Antigravity CLI).
- **Workspace root**: Project switcher scans `~/dev` (`DEV_DIR` in `wezterm.lua` — edit line 35 if your projects live elsewhere).
