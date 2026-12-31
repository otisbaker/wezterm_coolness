#!/usr/bin/env python3
"""Interactive live monitor for running Antigravity CLI sessions.

Combines live process + WezTerm pane discovery with Antigravity lifecycle hook
states (~/.cache/agy-sessions/*.json) in a Catppuccin Frappe TUI.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import termios
import time
import tty
from pathlib import Path
from urllib.parse import unquote, urlparse

CACHE_DIR = Path.home() / ".cache" / "agy-sessions"
AI_HOOK_CACHE_DIR = Path.home() / ".cache" / "wezterm-ai"
SUMMARY_FILE = CACHE_DIR / "_summary.json"
WEZTERM_BIN = shutil.which("wezterm") or "/opt/homebrew/bin/wezterm"

# Catppuccin Frappe ANSI 24-bit helpers
def fg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"\033[38;2;{r};{g};{b}m"


def bg(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"\033[48;2;{r};{g};{b}m"


RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

C_TEXT = fg("#c6d0f5")
C_SUB1 = fg("#b5bfe2")
C_SUB0 = fg("#a5adce")
C_OVER0 = fg("#737994")
C_SURF2 = fg("#626880")
C_MAUVE = fg("#ca9ee6")
C_BLUE = fg("#8caaee")
C_LAV = fg("#babbf1")
C_SAPPHIRE = fg("#85c1dc")
C_GREEN = fg("#a6d189")
C_PEACH = fg("#ef9f76")
C_YELLOW = fg("#e5c890")
C_RED = fg("#e78284")
BG_SEL = bg("#414559")
BG_HDR = bg("#292c3c")

SPINNER = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]


def parse_file_uri(uri: str) -> str:
    if not uri:
        return ""
    if uri.startswith("file://"):
        parsed = urlparse(uri)
        return unquote(parsed.path)
    return uri


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


DIRECT_AI_TOOLS = {
    "antigravity": "antigravity",
    "agy": "antigravity",
    "antigravity-cli": "antigravity",
    "claude": "claude",
    "opencode": "opencode",
    "oc": "opencode",
    ".opencode": "opencode",
    "gemini": "gemini",
}

RUNTIME_COMMS = {"node", "bun", "deno", "python", "python3", "env"}


def normalize_tty(tty_val: str | None) -> str:
    """Normalize TTY names from ps ('ttys000' / 's000') and wezterm ('/dev/ttys000')."""
    if not tty_val:
        return ""
    t = tty_val.strip()
    if not t or t in ("?", "??"):
        return ""
    if t.startswith("/dev/"):
        t = t[5:]
    if re.fullmatch(r"s\d+", t):
        t = "tty" + t
    return t


def normalize_tool_from_token(token: str) -> str | None:
    t = token.strip().lower()
    if not t:
        return None
    base = os.path.basename(t)
    if base in DIRECT_AI_TOOLS:
        return DIRECT_AI_TOOLS[base]
    if re.match(r"^claude[_-]\d", base):
        return "claude"
    if "@anthropic-ai/claude-code" in t or "/claude/versions/" in t or "/claudecode/versions/" in t:
        return "claude"
    if "@google/gemini-cli" in t:
        return "gemini"
    if "/antigravity-cli/" in t:
        return "antigravity"
    return None


def get_running_ai_processes() -> dict[int, dict]:
    """Return {pid: {pid, ppid, tty, etime, args, cwd, tool}} for running AI tool processes."""
    procs: dict[int, dict] = {}
    try:
        out = subprocess.check_output(
            ["ps", "-axo", "pid=,ppid=,tty=,etime=,comm=,args="],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
    except Exception:
        return procs

    for line in out.splitlines():
        parts = line.strip().split(None, 5)
        if len(parts) < 6:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        tty_name, etime, comm, args = normalize_tty(parts[2]), parts[3], parts[4], parts[5]
        comm_base = os.path.basename(comm).lower()
        args_low = args.lower()

        # Skip helper daemons, desktop app bundles, shells, and our own scripts
        if comm_base in ("bash", "sh", "zsh", "fish"):
            continue
        if any(
            skip in args_low
            for skip in (
                ".app/contents",
                "language_server",
                "ai-monitor",
                "agy-hook",
                "status-probe",
                "grep ",
                "ps -axo",
            )
        ):
            continue

        # Detect AI tool strictly from comm or runtime entry-point script (not arbitrary args/paths)
        tool = DIRECT_AI_TOOLS.get(comm_base)
        if not tool:
            tool = normalize_tool_from_token(comm)
        if not tool:
            argv = args.split()
            is_semver = bool(re.match(r"^\d+\.\d+", comm_base))
            if is_semver and argv:
                tool = normalize_tool_from_token(argv[0])
            elif comm_base in RUNTIME_COMMS and len(argv) >= 2:
                # Inspect argv[1] (or argv[2] when invoked via env) as the script path
                candidates = argv[1:3] if comm_base == "env" else argv[1:2]
                for cand in candidates:
                    if cand.startswith("-"):
                        continue
                    tool = normalize_tool_from_token(cand)
                    if tool:
                        break

        if not tool:
            continue

        procs[pid] = {
            "pid": pid,
            "ppid": ppid,
            "tty": tty_name,
            "etime": etime,
            "args": args,
            "cwd": "",
            "tool": tool,
        }

    if procs:
        pid_list = ",".join(str(p) for p in procs)
        try:
            lsof_out = subprocess.check_output(
                ["lsof", "-a", "-p", pid_list, "-d", "cwd", "-Fn"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
            )
            cur_pid = None
            for line in lsof_out.splitlines():
                if line.startswith("p"):
                    try:
                        cur_pid = int(line[1:])
                    except ValueError:
                        cur_pid = None
                elif line.startswith("n") and cur_pid in procs:
                    procs[cur_pid]["cwd"] = line[1:]
        except Exception:
            pass

    return procs


APPROVAL_MARKERS = (
    "do you want to proceed?",
    "do you want to create",
    "do you want to make this edit",
    "do you want to run",
    "yes, accept this change",
    "yes, and always allow",
    "yes, and don't ask again",
    "no, and always deny",
    "no, and tell ",
    "allow once",
    "allow always",
    "allow for this session",
    "permission required",
    "waiting for user confirmation",
    "action required",
    "no, suggest changes",
    "nothing has been written to your file yet.",
    "yes, allow",
    "always allow",
    "run outside sandbox",
)

QUESTION_UI_MARKERS = (
    "answer question",
    "type your own",
    "type your answer",
    "type something.",
    "chat about this",
    "custom answer",
    "enter to submit",
    "enter to select",
    "space to toggle",
    "select an option",
    "other (type",
)

ACTIVE_MARKERS = (
    "esc to cancel",
    "esc to interrupt",
    "esc interrupt",
    "esc again to interrupt",
    "ctrl+c to interrupt",
    "ctrl+c to cancel",
)


SIGN_OFF_RE = re.compile(
    r"\b(anything else|how (?:can|may) i help|let me know|need anything|other questions|what would you like to (?:work on|do next))\b",
    re.IGNORECASE,
)


def has_braille_spinner(text: str) -> bool:
    return any(0x2801 <= ord(ch) <= 0x28FF for ch in text)


def has_claude_spinner(text: str) -> bool:
    if not text:
        return False
    return (
        has_braille_spinner(text)
        or "●●" in text
        or ("●" in text and any(ch in text for ch in ("○", "◌", "·")))
    )


def is_hrule_line(s: str) -> bool:
    return "────────" in s or "━━━━━━━━" in s or "════════" in s


def is_prompt_input_line(s: str) -> bool:
    if s.startswith((">", "❯")):
        return True
    if s.startswith(("│", "┃")):
        inner = s[1:].lstrip()
        if inner.startswith((">", "❯")):
            return True
    return False


def find_prompt_box_top_rule(lines: list[str]) -> int | None:
    """Return index of top horizontal rule of a normal prompt box (agy/claude/gemini), or None if replaced by a modal."""
    n = len(lines)
    bottom_rule = None
    for i in range(n - 1, max(-1, n - 5), -1):
        s = lines[i].strip()
        if is_hrule_line(s):
            bottom_rule = i
            break
    if bottom_rule is None or bottom_rule < 2:
        return None
    saw_prompt = False
    for i in range(bottom_rule - 1, max(-1, bottom_rule - 9), -1):
        s = lines[i].strip()
        if is_hrule_line(s):
            return i if saw_prompt else None
        if is_prompt_input_line(s):
            saw_prompt = True
    return None


def inspect_opencode_screen(non_empty: list[str]) -> tuple[str | None, str, str]:
    bottom_low = "\n".join(non_empty[-5:]).lower()
    tail_low = "\n".join(non_empty[-14:]).lower()

    if (
        "permission required" in tail_low
        or "do you want to proceed?" in tail_low
        or "run outside sandbox" in tail_low
        or (
            ("allow once" in tail_low or "allow always" in tail_low)
            and any(k in tail_low for k in ("reject", "deny"))
        )
        or (
            ("allow once" in tail_low or "allow always" in tail_low)
            and any(k in bottom_low for k in ("enter", "esc"))
        )
    ):
        return "waiting", "approval", "Waiting for your approval"

    if any(m in tail_low for m in QUESTION_UI_MARKERS):
        return "waiting", "answer", "Waiting for your answer"

    if (
        any(m in bottom_low for m in ACTIVE_MARKERS)
        or any(k in bottom_low for k in ("generating...", "compacting...", "thinking...", "working...", "reasoning..."))
        or has_braille_spinner(bottom_low)
    ):
        return "active", "", ""

    return "not_active", "", ""


def inspect_pane_screen(
    pane_id: str | None,
    tool: str | None = None,
    pane_title: str = "",
) -> tuple[str | None, str, str]:
    """Inspect live WezTerm pane text & title across Antigravity, Claude, OpenCode & Gemini."""
    if not pane_id or not os.path.exists(WEZTERM_BIN):
        return None, "", ""
    try:
        text = subprocess.check_output(
            [WEZTERM_BIN, "cli", "get-text", "--pane-id", str(pane_id)],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.0,
        )
    except Exception:
        return None, "", ""

    non_empty = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    if not non_empty:
        if tool == "gemini":
            if "✋" in pane_title:
                return "waiting", "approval", "Waiting for your approval"
            if "✦" in pane_title:
                return "active", "", ""
            if "◇" in pane_title:
                return "not_active", "", ""
        elif tool == "claude" and has_claude_spinner(pane_title):
            return "active", "", ""
        return None, "", ""

    if tool == "opencode":
        return inspect_opencode_screen(non_empty)

    footer_low = "\n".join(non_empty[-3:]).lower()
    top_rule = find_prompt_box_top_rule(non_empty)

    # Case 1: Normal prompt box was replaced by an approval or question overlay
    if top_rule is None:
        tail_low = "\n".join(non_empty[-14:]).lower()
        bottom_low = "\n".join(non_empty[-5:]).lower()
        for m in APPROVAL_MARKERS:
            if m in tail_low:
                return "waiting", "approval", "Waiting for your approval"
        for m in QUESTION_UI_MARKERS:
            if m in tail_low:
                return "waiting", "answer", "Waiting for your answer"
        if "1." in tail_low and "2." in tail_low:
            if any(k in tail_low for k in ("allow", "deny", "approve", "reject", "proceed", "sandbox")):
                return "waiting", "approval", "Waiting for your approval"
            return "waiting", "answer", "Waiting for your answer"
        if any(k in footer_low for k in ("enter to", "to select", "to confirm", "to submit", "y/n")):
            if any(k in tail_low for k in ("allow", "deny", "approve", "reject", "proceed")):
                return "waiting", "approval", "Waiting for your approval"
            return "waiting", "answer", "Waiting for your answer"
        if tool == "gemini" and "✋" in pane_title:
            return "waiting", "approval", "Waiting for your approval"
        if any(m in bottom_low for m in ACTIVE_MARKERS):
            return "active", "", ""
        if (tool == "gemini" and "✦" in pane_title) or (tool == "claude" and has_claude_spinner(pane_title)):
            return "active", "", ""
        if (tool == "gemini" and "◇" in pane_title) or "? for shortcuts" in footer_low:
            return "not_active", "", ""
        return None, "", ""

    # Case 2: Normal prompt box IS present (never false-trigger on old chat history above it)
    above_lines = non_empty[max(0, top_rule - 3) : top_rule]
    status_zone_low = "\n".join([footer_low, *(ln.lower() for ln in above_lines)])

    if any(m in status_zone_low for m in ACTIVE_MARKERS):
        return "active", "", ""
    if tool == "gemini":
        if "✋" in pane_title:
            return "waiting", "approval", "Waiting for your approval"
        if "✦" in pane_title:
            return "active", "", ""
    elif tool == "claude" and has_claude_spinner(pane_title):
        return "active", "", ""

    if top_rule > 0:
        for i in range(top_rule - 1, max(-1, top_rule - 4), -1):
            s = non_empty[i].strip()
            if not s or s.startswith(("┃", "│", ">", "●", "○", "▄", "▀", "❯", "", "╭", "╰", "─")):
                continue
            if s.endswith("?") or re.search(r"\?\s*[\)\]]*$", s):
                if not SIGN_OFF_RE.search(s):
                    return "waiting", "answer", s[:100]
            break

    return "not_active", "", ""


def get_wezterm_panes() -> list[dict]:
    if not os.path.exists(WEZTERM_BIN):
        return []
    try:
        out = subprocess.check_output(
            [WEZTERM_BIN, "cli", "list", "--format", "json"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
        panes = json.loads(out)
        for p in panes:
            p["cwd_path"] = parse_file_uri(p.get("cwd", ""))
        return panes
    except Exception:
        return []


def load_hook_states() -> list[dict]:
    if not CACHE_DIR.exists():
        return []
    states = []
    for f in CACHE_DIR.glob("*.json"):
        if f.name.startswith("_") or ".tmp." in f.name:
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            data["_file"] = str(f)
            states.append(data)
        except Exception:
            continue
    return states


def read_pane_hook_state(pane_id: str | None, tool: str) -> tuple[str, str, str] | None:
    """Read per-pane hook state (~/.cache/wezterm-ai/<pane_id>.json) for Claude/Gemini."""
    if not pane_id or tool not in ("claude", "gemini"):
        return None
    f = AI_HOOK_CACHE_DIR / f"{pane_id}.json"
    if not f.is_file():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict) or data.get("tool") != tool:
        return None
    updated_at = float(data.get("updated_at") or 0)
    if updated_at and (time.time() - updated_at) > 3600:
        return None

    raw_state = str(data.get("state") or "").lower()
    detail = str(data.get("detail") or "")
    if raw_state == "permission":
        return "waiting", "approval", detail or "Needs approval"
    if raw_state == "question":
        return "waiting", "answer", detail or "Needs your answer"
    if raw_state == "error":
        return "error", "", detail or "Stopped with error"
    if raw_state == "compacting":
        return "compacting", "", detail or "Compacting context..."
    if raw_state == "working":
        return "working", "", detail or "Working..."
    if raw_state == "idle":
        return "idle", "", detail or "Waiting for input"
    return None


def format_age(ts: float | None, fallback: str = "") -> str:
    if not ts:
        return fallback
    delta = max(0, int(time.time() - ts))
    if delta < 60:
        return f"{delta}s"
    if delta < 3600:
        return f"{delta // 60}m"
    return f"{delta // 3600}h{(delta % 3600) // 60}m"


def detect_pane_title_tool(title: str) -> str | None:
    low = (title or "").lower().strip()
    if not low:
        return None
    if low == "antigravity" or "antigravity" in low or low == "agy":
        return "antigravity"
    if "opencode" in low or re.match(r"^oc\s*\|", low):
        return "opencode"
    if "claude" in low or "✳" in title or has_claude_spinner(title):
        return "claude"
    if "gemini" in low or any(g in title for g in ("◇", "✦", "✋")):
        return "gemini"
    return None


def collect_sessions() -> list[dict]:
    procs = get_running_ai_processes()
    panes = get_wezterm_panes()
    hook_states = load_hook_states()

    pane_by_id = {str(p.get("pane_id")): p for p in panes}
    pane_by_tty: dict[str, dict] = {}
    # Map (tool, cwd) and cwd -> list of wezterm panes running AI tools
    ai_panes_by_tool_cwd: dict[tuple[str, str], list[dict]] = {}
    ai_panes_by_cwd: dict[str, list[dict]] = {}
    for p in panes:
        ptty = normalize_tty(p.get("tty_name"))
        if ptty:
            pane_by_tty[ptty] = p
        raw_title = p.get("title") or ""
        cwd_p = p.get("cwd_path", "").rstrip("/")
        ptool = detect_pane_title_tool(raw_title)
        if cwd_p and ptool:
            ai_panes_by_tool_cwd.setdefault((ptool, cwd_p), []).append(p)
            ai_panes_by_cwd.setdefault(cwd_p, []).append(p)

    # Map tab_id -> 1-based tab index per window
    tab_order: dict[tuple, int] = {}
    seen_tabs_per_win: dict[int, list[int]] = {}
    for p in panes:
        wid = p.get("window_id", 0)
        tid = p.get("tab_id", 0)
        lst = seen_tabs_per_win.setdefault(wid, [])
        if tid not in lst:
            lst.append(tid)
        tab_order[(wid, tid)] = lst.index(tid) + 1

    matched_pids: set[int] = set()
    used_pane_ids: set[str] = set()
    sessions: list[dict] = []
    now = time.time()

    def pick_pane_for(tool: str, cwd_str: str, tty: str = "") -> dict | None:
        if tty and tty in pane_by_tty:
            cand = pane_by_tty[tty]
            if str(cand.get("pane_id")) not in used_pane_ids:
                return cand
        key_cwd = (cwd_str or "").rstrip("/")
        if not key_cwd:
            return None
        for cand in ai_panes_by_tool_cwd.get((tool, key_cwd), []):
            cid = str(cand.get("pane_id"))
            if cid not in used_pane_ids:
                return cand
        for cand in ai_panes_by_cwd.get(key_cwd, []):
            cid = str(cand.get("pane_id"))
            if cid not in used_pane_ids:
                return cand
        return None

    # Sort hook states newest first so active conversation wins if a PID had multiple
    hook_states.sort(key=lambda s: float(s.get("updated_at") or 0), reverse=True)

    for st in hook_states:
        pid = st.get("pid")
        pane_id = str(st.get("wezterm_pane")) if st.get("wezterm_pane") is not None else None
        alive = False

        if pid and pid in procs and procs[pid]["tool"] == "antigravity":
            alive = True
            matched_pids.add(pid)
        elif pid and pid_alive(pid) and (pid not in procs or procs[pid]["tool"] == "antigravity"):
            alive = True
            matched_pids.add(pid)
        elif pane_id and pane_id in pane_by_id:
            # Only match unmatched Antigravity processes sharing this pane's cwd
            p_cwd = pane_by_id[pane_id].get("cwd_path", "").rstrip("/")
            for cand_pid, pinfo in procs.items():
                if (
                    cand_pid not in matched_pids
                    and pinfo["tool"] == "antigravity"
                    and pinfo["cwd"]
                    and pinfo["cwd"].rstrip("/") == p_cwd
                ):
                    pid = cand_pid
                    matched_pids.add(cand_pid)
                    alive = True
                    break

        # Skip dead sessions older than 10 minutes
        updated_at = float(st.get("updated_at") or 0)
        if not alive and (now - updated_at) > 600:
            continue

        cwd = st.get("cwd") or (procs[pid]["cwd"] if pid in procs else "")
        project = st.get("project") or (Path(cwd).name if cwd else "unknown")

        # Guard against recycled WezTerm pane IDs: verify cached pane_id still belongs to Antigravity
        pane_info = pane_by_id.get(pane_id) if pane_id else None
        if pane_info:
            ptool = detect_pane_title_tool(pane_info.get("title") or "")
            pcwd = (pane_info.get("cwd_path") or "").rstrip("/")
            if ptool != "antigravity" and (not cwd or pcwd != cwd.rstrip("/")):
                pane_info = None
                pane_id = None
            elif ptool and ptool != "antigravity":
                pane_info = None
                pane_id = None

        if not pane_info:
            proc_tty = procs[pid].get("tty", "") if pid in procs else ""
            pane_info = pick_pane_for("antigravity", cwd, proc_tty)
            pane_id = str(pane_info.get("pane_id")) if pane_info else None

        if pane_id and alive:
            used_pane_ids.add(pane_id)

        tab_num = None
        workspace = ""
        pane_title = ""
        if pane_info:
            tab_num = tab_order.get((pane_info.get("window_id", 0), pane_info.get("tab_id", 0)))
            workspace = pane_info.get("workspace") or ""
            pane_title = pane_info.get("title") or ""

        status = st.get("status", "ready") if alive else "exited"
        detail = st.get("detail", "") if alive else "Session ended"
        waiting_q = st.get("waiting_question", "") if alive else ""
        waiting_reason = "answer" if status == "waiting" else ""

        # Live WezTerm pane text check (catches approvals, ask_question, conversational ? immediately)
        if alive and pane_id:
            scr_st, scr_reason, scr_snip = inspect_pane_screen(pane_id, "antigravity", pane_title)
            if scr_st == "waiting":
                status = "waiting"
                waiting_reason = scr_reason or "answer"
                detail = "Needs approval" if waiting_reason == "approval" else "Needs your answer"
                if scr_snip:
                    waiting_q = scr_snip
            elif scr_st == "active" and status not in ("thinking", "working"):
                status = "thinking"
                waiting_reason = ""
                detail = "Working..."
            elif scr_st == "not_active" and status in ("thinking", "working", "waiting"):
                status = "idle"
                waiting_reason = ""
                detail = "Waiting for input"
                waiting_q = ""

        sessions.append(
            {
                "id": st.get("conversation_id", str(pid)),
                "pid": pid,
                "alive": alive,
                "tool": "antigravity",
                "project": project,
                "cwd": cwd,
                "status": status,
                "waiting_reason": waiting_reason,
                "detail": detail,
                "last_prompt": waiting_q or st.get("last_prompt", ""),
                "model": st.get("model", ""),
                "updated_at": updated_at,
                "turn_started_at": st.get("turn_started_at"),
                "pane_id": pane_id,
                "tab_num": tab_num,
                "workspace": workspace,
                "etime": procs[pid]["etime"] if pid in procs else "",
                "file": st.get("_file"),
            }
        )

    # Add any live AI processes that haven't triggered a hook yet (Claude, OpenCode, Gemini, or fresh agy)
    for pid, pinfo in procs.items():
        if pid in matched_pids:
            continue
        tool = pinfo["tool"]
        cwd = pinfo.get("cwd") or ""
        project = Path(cwd).name if cwd else f"pid:{pid}"
        pane_info = pick_pane_for(tool, cwd, pinfo.get("tty", ""))
        pane_id = str(pane_info.get("pane_id")) if pane_info else None
        if pane_id:
            used_pane_ids.add(pane_id)
        tab_num = (
            tab_order.get((pane_info.get("window_id", 0), pane_info.get("tab_id", 0)))
            if pane_info
            else None
        )
        workspace = pane_info.get("workspace", "") if pane_info else ""
        pane_title = pane_info.get("title", "") if pane_info else ""

        # Prefer explicit per-pane hook state (Claude / Gemini), falling back to screen inspection
        st_init = "ready"
        reason_init = ""
        det_init = f"Up {pinfo['etime']}"
        snip_init = ""
        hook_res = read_pane_hook_state(pane_id, tool)
        if hook_res is not None:
            st_init, reason_init, det_init = hook_res
            if st_init == "waiting":
                snip_init = det_init
                # Claude Code sends no event on approval/answer; cross-check the live screen
                # so waiting clears immediately once the dialog is gone.
                if pane_id:
                    scr_st, scr_reason, scr_snip = inspect_pane_screen(pane_id, tool, pane_title)
                    if scr_st == "active":
                        st_init = "working"
                        reason_init = ""
                        det_init = "Working..."
                        snip_init = ""
                    elif scr_st == "not_active":
                        st_init = "idle"
                        reason_init = ""
                        det_init = "Waiting for input"
                        snip_init = ""
                    elif scr_st == "waiting":
                        if scr_reason:
                            reason_init = scr_reason
                        if scr_snip:
                            snip_init = scr_snip
        elif pane_id:
            scr_st, scr_reason, scr_snip = inspect_pane_screen(pane_id, tool, pane_title)
            if scr_st == "waiting":
                st_init = "waiting"
                reason_init = scr_reason or "answer"
                det_init = "Needs approval" if reason_init == "approval" else "Needs your answer"
                snip_init = scr_snip
            elif scr_st == "active":
                st_init = "thinking"
                det_init = "Working..."
            elif scr_st == "not_active":
                st_init = "idle"
                det_init = "Waiting for input"

        sessions.append(
            {
                "id": f"pid-{pid}",
                "pid": pid,
                "alive": True,
                "tool": tool,
                "project": project,
                "cwd": cwd,
                "status": st_init,
                "waiting_reason": reason_init,
                "detail": det_init,
                "last_prompt": snip_init,
                "model": "",
                "updated_at": now,
                "turn_started_at": None,
                "pane_id": pane_id,
                "tab_num": tab_num,
                "workspace": workspace,
                "etime": pinfo["etime"],
                "file": None,
            }
        )

    # Order: waiting/error first (needs your attention!), then active, then idle/ready, then exited
    priority = {
        "error": 0,
        "waiting": 1,
        "thinking": 2,
        "working": 3,
        "compacting": 3,
        "idle": 4,
        "ready": 5,
        "exited": 6,
    }
    sessions.sort(key=lambda s: (priority.get(s["status"], 9), -(s["updated_at"] or 0)))

    # Write lightweight summary (tagged with by_pane_tool so wezterm.lua never cross-contaminates tools)
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        alive_list = [s for s in sessions if s["alive"]]
        active_list = [s for s in alive_list if s["status"] in ("thinking", "working", "compacting")]
        waiting_list = [s for s in alive_list if s["status"] == "waiting"]
        error_list = [s for s in alive_list if s["status"] == "error"]
        idle_list = [s for s in alive_list if s["status"] in ("idle", "ready")]

        by_pane: dict[str, str] = {}
        by_pane_tool: dict[str, str] = {}
        by_cwd: dict[str, str] = {}
        for s in alive_list:
            st = s["status"]
            t = s.get("tool") or "antigravity"
            if s.get("pane_id"):
                pk = str(s["pane_id"])
                if pk not in by_pane or priority.get(st, 9) < priority.get(by_pane[pk], 9):
                    by_pane[pk] = st
                    by_pane_tool[pk] = t
            # Keep by_cwd strictly Antigravity-only so agy hook lookup never mixes with other tools
            if s.get("cwd") and t == "antigravity":
                ck = s["cwd"]
                if ck not in by_cwd or priority.get(st, 9) < priority.get(by_cwd[ck], 9):
                    by_cwd[ck] = st

        summary = {
            "total": len(alive_list),
            "working": len(active_list),
            "waiting": len(waiting_list),
            "approval": sum(1 for s in waiting_list if s.get("waiting_reason") == "approval"),
            "answer": sum(1 for s in waiting_list if s.get("waiting_reason") != "approval"),
            "idle": len(idle_list),
            "error": len(error_list),
            "active_project": active_list[0]["project"] if active_list else None,
            "active_status": active_list[0]["status"] if active_list else None,
            "waiting_project": waiting_list[0]["project"] if waiting_list else None,
            "waiting_reason": waiting_list[0].get("waiting_reason") if waiting_list else None,
            "error_project": error_list[0]["project"] if error_list else None,
            "idle_project": idle_list[0]["project"] if idle_list else None,
            "idle_status": idle_list[0]["status"] if idle_list else None,
            "by_pane": by_pane,
            "by_pane_tool": by_pane_tool,
            "by_cwd": by_cwd,
            "updated_at": now,
        }
        tmp = SUMMARY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(summary), encoding="utf-8")
        os.replace(tmp, SUMMARY_FILE)
    except Exception:
        pass

    return sessions


def truncate(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "…"


def render(sessions: list[dict], selected: int, tick: int, once: bool = False) -> str:
    cols, rows = shutil.get_terminal_size(fallback=(60, 14))
    spin = SPINNER[tick % len(SPINNER)]

    alive = [s for s in sessions if s["alive"]]
    n_err = sum(1 for s in alive if s["status"] == "error")
    n_app = sum(1 for s in alive if s["status"] == "waiting" and s.get("waiting_reason") == "approval")
    n_ans = sum(1 for s in alive if s["status"] == "waiting" and s.get("waiting_reason") != "approval")
    n_work = sum(1 for s in alive if s["status"] in ("thinking", "working", "compacting"))
    n_idle = sum(1 for s in alive if s["status"] in ("idle", "ready"))

    lines: list[str] = []

    # Header (same priority order, icons, colors, and terms as WezTerm pills)
    counts = []
    if n_err:
        counts.append(f"{C_RED}{BOLD}✗ {n_err} error{RESET}")
    if n_app:
        counts.append(f"{C_YELLOW}{BOLD}󰂞 {n_app} approval{RESET}")
    if n_ans:
        counts.append(f"{C_YELLOW}{BOLD}󰂞 {n_ans} answer{RESET}")
    if n_work:
        counts.append(f"{C_PEACH}{spin} {n_work} working{RESET}")
    if n_idle or not counts:
        counts.append(f"{C_GREEN}✓ {n_idle} idle{RESET}")
    badge_str = f" {C_OVER0}·{RESET} ".join(counts)
    header_left = f"{BOLD}{C_MAUVE} 󰚩 AI SESSIONS{RESET}"
    lines.append(f"{BG_HDR}{header_left}  {badge_str}\033[K{RESET}")
    lines.append(f"{C_SURF2}{'─' * cols}{RESET}")

    body_rows = max(1, rows - 3)

    if not sessions:
        lines.append("")
        lines.append(f"  {C_OVER0}No running AI sessions{RESET}")
        lines.append(
            f"  {C_SUB0}Press {C_LAV}Cmd+Shift+A{C_SUB0} then {C_LAV}a{C_SUB0} (Antigravity) · {C_LAV}c{C_SUB0} (Claude) · {C_LAV}o{C_SUB0} (OpenCode){RESET}"
        )
    else:
        two_line = body_rows >= len(sessions) * 2 and cols >= 38
        row_h = 2 if two_line else 1
        max_items = max(1, body_rows // row_h)

        # Keep selected in view
        start = 0
        if selected >= max_items:
            start = selected - max_items + 1
        visible = sessions[start : start + max_items]

        for idx, s in enumerate(visible, start=start):
            is_sel = (idx == selected) and not once
            row_bg = BG_SEL if is_sel else ""
            status = s["status"]

            if status == "waiting":
                reason = s.get("waiting_reason") or "waiting"
                icon, st_col = "󰂞", C_YELLOW
                label = "APPROVAL" if reason == "approval" else "ANSWER"
            elif status == "thinking":
                icon, st_col, label = spin, C_PEACH, "THINKING"
            elif status == "working":
                icon, st_col, label = spin, C_PEACH, "WORKING"
            elif status == "compacting":
                icon, st_col, label = spin, C_PEACH, "COMPACTING"
            elif status == "error":
                icon, st_col, label = "✗", C_RED, "ERROR"
            elif status == "idle":
                icon, st_col, label = "✓", C_GREEN, "IDLE"
            elif status == "ready":
                icon, st_col, label = "○", C_GREEN, "READY"
            else:
                icon, st_col, label = "·", C_OVER0, "ENDED"

            age_ts = s["turn_started_at"] if status in ("thinking", "working", "compacting") else s["updated_at"]
            age = format_age(age_ts, s.get("etime", ""))
            tab_tag = f" T{s['tab_num']}" if s.get("tab_num") else ""
            tool_icon = {"antigravity": "󰚩", "claude": "🧠", "opencode": "🤖", "gemini": "✦"}.get(s.get("tool", ""), "💬")
            tool_icon_w = 2 if s.get("tool") in ("claude", "opencode") else 1

            proj_max = max(10, min(20, cols // 3))
            proj = truncate(s["project"], proj_max)
            detail = s["detail"] or ""
            # Compute remaining width for detail
            prefix_len = 2 + 2 + len(proj) + len(tab_tag) + 2 + len(label) + 2 + len(age) + 1 + tool_icon_w + 1
            detail_w = max(0, cols - prefix_len)
            detail_str = truncate(detail, detail_w) if detail_w >= 6 else ""

            pointer = f"{C_MAUVE}▸" if is_sel else " "
            line1 = (
                f"{row_bg}{pointer}{st_col}{icon}{RESET}{row_bg} {tool_icon} "
                f"{BOLD}{C_TEXT if s['alive'] else C_OVER0}{proj}{RESET}{row_bg}"
                f"{C_OVER0}{tab_tag}{RESET}{row_bg}  "
                f"{st_col}{BOLD}{label}{RESET}{row_bg}"
            )
            if detail_str:
                line1 += f" {C_SUB0}{detail_str}{RESET}{row_bg}"
            if age:
                line1 += f" {C_OVER0}{age}{RESET}{row_bg}"
            lines.append(f"{line1}\033[K{RESET}")

            if two_line:
                sub = s["last_prompt"] or s["cwd"] or ""
                sub_trunc = truncate(sub, max(0, cols - 4))
                lines.append(f"{row_bg}   {C_OVER0}{sub_trunc}\033[K{RESET}")

    # Pad remaining lines to clear stale output
    while len(lines) < rows - 1:
        lines.append("\033[K")

    # Footer
    footer = f"{C_OVER0} ↑↓ select · ⏎ jump · c clear · r refresh · q quit{RESET}"
    lines.append(f"{BG_HDR}{truncate(footer, cols + 20)}\033[K{RESET}")

    return "\033[H" + "\n".join(lines[:rows])


def clear_ended_sessions() -> None:
    if CACHE_DIR.exists():
        procs = get_running_ai_processes()
        for f in CACHE_DIR.glob("*.json"):
            if f.name.startswith("_"):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                pid = data.get("pid")
                if not (pid and (pid in procs or pid_alive(pid))):
                    f.unlink(missing_ok=True)
            except Exception:
                f.unlink(missing_ok=True)

    if AI_HOOK_CACHE_DIR.exists():
        live_panes = {str(p.get("pane_id")) for p in get_wezterm_panes()}
        for f in AI_HOOK_CACHE_DIR.glob("*.json"):
            if ".tmp." in f.name:
                continue
            if f.stem not in live_panes:
                f.unlink(missing_ok=True)


def jump_to_pane(session: dict) -> None:
    pane_id = session.get("pane_id")
    if not pane_id or not os.path.exists(WEZTERM_BIN):
        return
    try:
        subprocess.run(
            [WEZTERM_BIN, "cli", "activate-pane", "--pane-id", str(pane_id)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
        )
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Live Antigravity session dashboard")
    parser.add_argument("--once", action="store_true", help="Render once and exit")
    args = parser.parse_args()

    if args.once:
        sessions = collect_sessions()
        print(render(sessions, 0, 0, once=True))
        return

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    running = True

    def handle_sig(_signum, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    try:
        tty.setcbreak(fd)
        sys.stdout.write("\033[?1049h\033[?25l\033[2J")
        sys.stdout.flush()

        sessions = collect_sessions()
        last_poll = time.time()
        script_path = os.path.abspath(__file__)
        try:
            script_mtime = os.path.getmtime(script_path)
        except OSError:
            script_mtime = 0.0
        selected = 0
        tick = 0
        last_frame = ""

        while running:
            now = time.time()
            # Auto-reload when ai-monitor.py is updated on disk
            try:
                if script_mtime and os.path.getmtime(script_path) != script_mtime:
                    termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                    sys.stdout.write("\033[?25h\033[?1049l")
                    sys.stdout.flush()
                    os.execv(sys.executable, [sys.executable, *sys.argv])
            except OSError:
                pass

            if now - last_poll >= 0.6:
                sessions = collect_sessions()
                last_poll = now
                if sessions:
                    selected = max(0, min(selected, len(sessions) - 1))
                else:
                    selected = 0

            has_active = any(
                s["alive"] and s["status"] in ("thinking", "working", "compacting")
                for s in sessions
            )
            frame = render(sessions, selected, tick)
            if frame != last_frame:
                sys.stdout.write(frame)
                sys.stdout.flush()
                last_frame = frame
            if has_active:
                tick += 1

            timeout = 0.25 if has_active else 0.6
            try:
                rlist, _, _ = select.select([sys.stdin], [], [], timeout)
            except InterruptedError:
                rlist = []
            if rlist:
                ch = os.read(fd, 8)
                if ch in (b"q", b"Q", b"\x03"):
                    break
                elif ch in (b"j", b"\x1b[B"):
                    if sessions:
                        selected = (selected + 1) % len(sessions)
                elif ch in (b"k", b"\x1b[A"):
                    if sessions:
                        selected = (selected - 1) % len(sessions)
                elif ch in (b"\r", b"\n"):
                    if sessions and 0 <= selected < len(sessions):
                        jump_to_pane(sessions[selected])
                elif ch in (b"r", b"R"):
                    sessions = collect_sessions()
                    last_poll = time.time()
                elif ch in (b"c", b"C"):
                    clear_ended_sessions()
                    sessions = collect_sessions()
                    last_poll = time.time()
                    selected = 0
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        sys.stdout.write("\033[?25h\033[?1049l")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
