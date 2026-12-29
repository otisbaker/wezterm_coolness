#!/usr/bin/env python3
"""Lightweight per-pane status hook for Claude Code and Gemini CLI.

Writes atomic JSON state files under ~/.cache/wezterm-ai/<pane_id>.json so
WezTerm's tab bar and ai-monitor.py can read exact agent status without
fragile screen-text scraping.

States emitted:
  - working     : actively thinking or running tools
  - compacting  : context compaction / compression in progress
  - permission  : waiting for user permission / tool approval
  - question    : waiting for user answer (AskUserQuestion / elicitation)
  - error       : turn stopped with an error
  - idle        : ready / waiting for next user prompt
  (SessionEnd removes the pane state file.)

Usage:
  python3 /path/to/scripts/ai-hook.py --tool claude
  python3 /path/to/scripts/ai-hook.py --tool gemini
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

CACHE_DIR = Path.home() / ".cache" / "wezterm-ai"


def atomic_write(path: Path, data: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".json.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def trim(text: str, limit: int = 110) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1] + "…"


def extract_claude_question(payload: dict) -> str:
    tool_input = payload.get("tool_input") or {}
    if isinstance(tool_input, dict):
        questions = tool_input.get("questions")
        if isinstance(questions, list) and questions and isinstance(questions[0], dict):
            q = questions[0].get("question")
            if q:
                return trim(q)
        if tool_input.get("question"):
            return trim(tool_input["question"])
    return "Waiting for your answer"


def map_claude_event(payload: dict) -> tuple[str | None, str]:
    event = payload.get("hook_event_name") or payload.get("hookEventName") or ""
    tool_name = payload.get("tool_name") or ""

    if event == "SessionEnd":
        return "DELETE", ""
    if event == "SessionStart":
        return "idle", "Session started"
    if event == "UserPromptSubmit":
        return "working", "Thinking..."
    if event == "PreToolUse":
        if tool_name == "AskUserQuestion":
            return "question", extract_claude_question(payload)
        return "working", f"Running {tool_name}" if tool_name else "Working..."
    if event == "PostToolUse":
        return "working", f"Ran {tool_name}" if tool_name else "Working..."
    if event == "PostToolUseFailure":
        return "working", f"Tool failed: {tool_name}" if tool_name else "Tool failed"
    if event == "PermissionRequest":
        return "permission", f"Approve {tool_name}" if tool_name else "Permission required"
    if event == "PreCompact":
        return "compacting", "Compacting context..."
    if event == "Notification":
        ntype = str(payload.get("notification_type") or "").lower()
        msg = trim(payload.get("message") or "")
        if ntype == "permission_prompt":
            return "permission", msg or "Permission required"
        if ntype == "elicitation_dialog":
            return "question", msg or "Waiting for your answer"
        if ntype == "idle_prompt":
            return "idle", msg or "Waiting for input"
        return None, ""
    if event == "StopFailure":
        err = trim(payload.get("error") or payload.get("error_message") or "Stopped with error")
        return "error", err
    if event == "Stop":
        err = payload.get("error") or (
            payload.get("stop_reason") if str(payload.get("stop_reason") or "").lower() == "error" else ""
        )
        if err:
            return "error", trim(str(err))
        return "idle", "Waiting for input"

    return None, ""


def map_gemini_event(payload: dict) -> tuple[str | None, str]:
    event = payload.get("hook_event_name") or payload.get("hookEventName") or ""
    tool_name = payload.get("tool_name") or ""

    if event == "SessionEnd":
        return "DELETE", ""
    if event == "SessionStart":
        return "idle", "Session started"
    if event == "BeforeAgent":
        return "working", "Thinking..."
    if event == "BeforeTool":
        if tool_name in ("ask_user", "ask_question"):
            return "question", "Waiting for your answer"
        return "working", f"Running {tool_name}" if tool_name else "Working..."
    if event == "AfterTool":
        return "working", f"Ran {tool_name}" if tool_name else "Working..."
    if event == "PreCompress":
        return "compacting", "Compacting context..."
    if event == "Notification":
        ntype = str(payload.get("notification_type") or "").lower()
        msg = trim(payload.get("message") or "")
        if ntype == "toolpermission" or "permission" in ntype:
            return "permission", msg or "Permission required"
        if "error" in ntype:
            return "error", msg or "Error"
        return None, ""
    if event == "AfterAgent":
        err = payload.get("error") or ""
        if err:
            return "error", trim(str(err))
        return "idle", "Waiting for input"

    return None, ""


def main() -> None:
    parser = argparse.ArgumentParser(description="WezTerm per-pane AI hook handler")
    parser.add_argument("--tool", choices=("claude", "gemini"), required=True)
    args = parser.parse_args()

    pane_id = os.environ.get("WEZTERM_PANE", "").strip()
    if not pane_id:
        print("{}")
        return

    try:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        payload = {}

    if args.tool == "claude":
        state, detail = map_claude_event(payload)
    else:
        state, detail = map_gemini_event(payload)

    state_file = CACHE_DIR / f"{pane_id}.json"

    try:
        if state == "DELETE":
            state_file.unlink(missing_ok=True)
        elif state is not None:
            atomic_write(
                state_file,
                {
                    "tool": args.tool,
                    "state": state,
                    "detail": detail,
                    "event": payload.get("hook_event_name") or payload.get("hookEventName") or "",
                    "cwd": payload.get("cwd") or "",
                    "pane_id": pane_id,
                    "updated_at": time.time(),
                },
            )
    except Exception:
        pass

    print("{}")


if __name__ == "__main__":
    main()
