#!/usr/bin/env python3
"""Antigravity lifecycle hook handler for WezTerm session tracking & notifications.

Tracks live session states (ready, thinking, working, waiting, idle, error),
detects when an agent is waiting on the user for an answer (via ask_question
or assistant questions in transcript.jsonl), writes per-session + summary JSON
under ~/.cache/agy-sessions/, and sends macOS notifications when unfocused.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

CACHE_DIR = Path.home() / ".cache" / "agy-sessions"

SIGN_OFF_PATTERNS = (
    re.compile(r"\b(anything else|how (?:can|may) i help|let me know|need anything|other questions|what would you like to (?:work on|do next))\b", re.IGNORECASE),
)


def is_real_question(text: str) -> bool:
    s = re.sub(r"[*_`#>\[\]]", "", text).strip()
    if not s or not re.search(r"\?\s*[\"'`)\]]*$", s):
        return False
    for pat in SIGN_OFF_PATTERNS:
        if pat.search(s):
            return False
    return True


def find_agy_pid() -> int | None:
    """Walk parent PIDs to locate the owning agy/antigravity CLI process."""
    pid = os.getpid()
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        try:
            out = subprocess.check_output(
                ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except Exception:
            break
        if not out:
            break
        parts = out.split(None, 1)
        if len(parts) < 2:
            break
        ppid = int(parts[0])
        comm = parts[1].strip()
        base = os.path.basename(comm).lower()
        if base in ("agy", "antigravity", "antigravity-cli"):
            return pid
        pid = ppid
    return None


def short_project(cwd: str) -> str:
    if not cwd:
        return "unknown"
    p = Path(cwd)
    return p.name or str(p)


def is_wezterm_pane_focused(pane_id: str | None) -> bool:
    """Return True if WezTerm is frontmost and this pane is currently focused."""
    if not pane_id:
        return False
    try:
        front = subprocess.check_output(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get name of first application process whose frontmost is true',
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).strip().lower()
        if "wezterm" not in front:
            return False
    except Exception:
        return False

    wezterm_bin = shutil.which("wezterm") or "/opt/homebrew/bin/wezterm"
    try:
        raw = subprocess.check_output(
            [wezterm_bin, "cli", "list", "--format", "json"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        )
        panes = json.loads(raw)
        for p in panes:
            if str(p.get("pane_id")) == str(pane_id):
                return bool(p.get("is_active"))
    except Exception:
        pass
    return False


def send_notification(title: str, subtitle: str, message: str) -> None:
    """Send a macOS notification without blocking the hook."""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    script = (
        f'display notification "{esc(message)}" '
        f'with title "{esc(title)}" '
        f'subtitle "{esc(subtitle)}" '
        f'sound name "Glass"'
    )
    try:
        subprocess.Popen(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def detect_question_in_transcript(transcript_path: str | None) -> tuple[bool, str]:
    """Read tail of transcript.jsonl (preferring compact sibling) and detect if last reply asks a question."""
    if not transcript_path:
        return False, ""
    p = Path(transcript_path)
    # Prefer the compact sibling transcript.jsonl over transcript_full.jsonl
    compact = p.with_name("transcript.jsonl")
    if compact.is_file():
        p = compact
    if not p.is_file():
        return False, ""
    try:
        size = p.stat().st_size
        with p.open("rb") as f:
            if size > 131072:
                f.seek(size - 131072)
            chunk = f.read().decode("utf-8", errors="ignore")
    except Exception:
        return False, ""

    lines = chunk.splitlines()
    for line in reversed(lines):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if entry.get("source") == "MODEL" and entry.get("type") == "PLANNER_RESPONSE":
            content = (entry.get("content") or "").strip()
            if not content:
                # Check if it called ask_question
                for tc in entry.get("tool_calls") or []:
                    if tc.get("name") == "ask_question":
                        return True, "Waiting for your answer"
                continue
            # Inspect the last 2 non-empty lines (ignore trailing code fences)
            non_empty = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.strip().startswith("```")]
            tail_lines = non_empty[-2:] if non_empty else []
            for candidate in reversed(tail_lines):
                if is_real_question(candidate):
                    snippet = re.sub(r"[*_`#>\[\]]", "", candidate).strip()
                    return True, snippet[:110]
            return False, ""
    return False, ""


def atomic_write(path: Path, data: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".json.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def refresh_summary(now: float) -> None:
    """Update _summary.json for WezTerm's tab colors and left AI status pill."""
    try:
        total = working = waiting = idle = error = 0
        active_sessions = []
        waiting_sessions = []
        error_sessions = []
        idle_sessions = []
        by_pane: dict[str, str] = {}
        by_cwd: dict[str, str] = {}
        prio = {"error": 0, "waiting": 1, "thinking": 2, "working": 3, "idle": 4, "ready": 5}

        for f in CACHE_DIR.glob("*.json"):
            if f.name.startswith("_") or ".tmp." in f.name:
                continue
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            pid = d.get("pid")
            alive = False
            if pid and isinstance(pid, int) and pid > 1:
                try:
                    os.kill(pid, 0)
                    alive = True
                except PermissionError:
                    alive = True
                except Exception:
                    alive = False
            if not alive:
                continue

            total += 1
            st = d.get("status", "ready")
            proj = d.get("project") or "session"
            upd = float(d.get("updated_at") or 0)
            pane_id = d.get("wezterm_pane")
            cwd = d.get("cwd")

            if pane_id is not None:
                pk = str(pane_id)
                if pk not in by_pane or prio.get(st, 9) < prio.get(by_pane[pk], 9):
                    by_pane[pk] = st
            if cwd:
                if cwd not in by_cwd or prio.get(st, 9) < prio.get(by_cwd[cwd], 9):
                    by_cwd[cwd] = st

            if st == "error":
                error += 1
                error_sessions.append((upd, proj, st))
            elif st == "waiting":
                waiting += 1
                waiting_sessions.append((upd, proj, st))
            elif st in ("thinking", "working"):
                working += 1
                active_sessions.append((upd, proj, st))
            else:
                idle += 1
                idle_sessions.append((upd, proj, st))

        active_sessions.sort(reverse=True)
        waiting_sessions.sort(reverse=True)
        error_sessions.sort(reverse=True)
        idle_sessions.sort(reverse=True)

        atomic_write(
            CACHE_DIR / "_summary.json",
            {
                "total": total,
                "working": working,
                "waiting": waiting,
                "approval": 0,
                "answer": waiting,
                "idle": idle,
                "error": error,
                "active_project": active_sessions[0][1] if active_sessions else None,
                "active_status": active_sessions[0][2] if active_sessions else None,
                "waiting_project": waiting_sessions[0][1] if waiting_sessions else None,
                "waiting_reason": "answer" if waiting_sessions else None,
                "error_project": error_sessions[0][1] if error_sessions else None,
                "idle_project": idle_sessions[0][1] if idle_sessions else None,
                "idle_status": idle_sessions[0][2] if idle_sessions else None,
                "by_pane": by_pane,
                "by_cwd": by_cwd,
                "updated_at": now,
            },
        )
    except Exception:
        pass


def main() -> None:
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except Exception:
        payload = {}

    event = payload.get("hookEventName", "")
    conv_id = payload.get("conversationId") or f"pid-{find_agy_pid() or os.getppid()}"
    cwd = payload.get("cwd") or (payload.get("workspacePaths") or [""])[0]
    transcript_path = payload.get("transcriptPath") or ""
    model = payload.get("modelName") or ""
    last_input = (payload.get("lastUserInput") or "").strip().replace("\n", " ")
    if len(last_input) > 120:
        last_input = last_input[:117] + "..."

    now = time.time()
    state_file = CACHE_DIR / f"{conv_id}.json"

    state: dict = {}
    if state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    agy_pid = find_agy_pid() or state.get("pid")
    pane_id = os.environ.get("WEZTERM_PANE") or state.get("wezterm_pane")

    state["conversation_id"] = conv_id
    if cwd:
        state["cwd"] = cwd
        state["project"] = short_project(cwd)
    if transcript_path:
        state["transcript_path"] = transcript_path
    if model:
        state["model"] = model
    if last_input:
        state["last_prompt"] = last_input
    if agy_pid:
        state["pid"] = agy_pid
    if pane_id:
        state["wezterm_pane"] = str(pane_id)

    state.setdefault("started_at", now)
    state["updated_at"] = now
    state["last_event"] = event

    if event == "SessionStart":
        state["status"] = "ready"
        state["detail"] = "Session started"
        state.pop("waiting_question", None)
    elif event == "PreInvocation":
        inv_num = payload.get("invocationNum", 0)
        if inv_num == 0 or "turn_started_at" not in state:
            state["turn_started_at"] = now
        state["status"] = "thinking"
        state["detail"] = f"Thinking (step {inv_num + 1})"
        state.pop("waiting_question", None)
    elif event == "PreToolUse":
        tool_call = payload.get("toolCall") or {}
        tool_name = tool_call.get("name") or ""
        if tool_name == "ask_question":
            args = tool_call.get("args") or {}
            qs = args.get("questions") or []
            q_text = ""
            if isinstance(qs, list) and qs and isinstance(qs[0], dict):
                q_text = (qs[0].get("question") or "").strip()
            state["status"] = "waiting"
            state["detail"] = "Needs your answer"
            if q_text:
                state["waiting_question"] = q_text[:110]
            if not is_wezterm_pane_focused(pane_id):
                proj = state.get("project", "Antigravity")
                send_notification(
                    "Antigravity Needs Your Answer",
                    proj,
                    q_text or "Waiting for your response",
                )
    elif event == "PostToolUse":
        tool_call = payload.get("toolCall") or {}
        tool_name = tool_call.get("name") or "tool"
        err = payload.get("error") or ""
        state["last_tool"] = tool_name
        state.pop("waiting_question", None)
        if err:
            state["status"] = "working"
            state["detail"] = f"Tool error: {tool_name}"
        else:
            state["status"] = "working"
            state["detail"] = f"Ran {tool_name}"
    elif event == "Stop":
        reason = payload.get("terminationReason") or "NO_TOOL_CALL"
        err = payload.get("error") or ""
        fully_idle = payload.get("fullyIdle", True)
        turn_start = state.get("turn_started_at", now)
        duration = max(0.0, now - float(turn_start))
        state["last_turn_duration"] = round(duration, 1)
        state["stopped_at"] = now

        if reason == "ERROR" or err:
            state["status"] = "error"
            state["detail"] = err[:80] if err else "Stopped with error"
        elif reason == "USER_CANCELED":
            state["status"] = "idle"
            state["detail"] = "Canceled"
        elif not fully_idle:
            state["status"] = "working"
            state["detail"] = "Background tasks running"
        else:
            asks_q, q_snippet = detect_question_in_transcript(state.get("transcript_path"))
            if asks_q:
                state["status"] = "waiting"
                state["detail"] = "Needs your answer"
                if q_snippet:
                    state["waiting_question"] = q_snippet
            else:
                state["status"] = "idle"
                state["detail"] = f"Done ({int(duration)}s)" if duration >= 1 else "Waiting for input"
                state.pop("waiting_question", None)

        # Notify on macOS when waiting for an answer, errored, or finished a long turn unfocused
        focused = is_wezterm_pane_focused(pane_id)
        if not focused:
            proj = state.get("project", "Antigravity")
            if state["status"] == "error":
                send_notification("Antigravity Error", proj, state["detail"])
            elif state["status"] == "waiting":
                msg = state.get("waiting_question") or "Waiting for your answer"
                send_notification("Antigravity Needs Your Answer", proj, msg)
            elif reason == "NO_TOOL_CALL" and fully_idle and duration >= 5.0:
                snippet = state.get("last_prompt") or "Ready for your next prompt"
                send_notification("Antigravity Finished", f"{proj} ({int(duration)}s)", snippet)

    atomic_write(state_file, state)
    refresh_summary(now)

    # Emit valid protojson for the hook event
    if event == "Stop":
        print(json.dumps({"decision": "stop"}))
    elif event == "PreToolUse":
        print(json.dumps({"decision": "allow"}))
    else:
        print("{}")


if __name__ == "__main__":
    main()
