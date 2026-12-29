#!/usr/bin/env python3
"""Fast, non-blocking dev status probe for WezTerm's bottom status bar.

Collects:
  1. Git branch, dirty count, ahead/behind for the active pane's CWD
  2. Listening local dev server ports (filtered to real dev servers)
  3. Contextual runtime versions (Python, Java, Node, Go, Rust) for the CWD

Writes atomic JSON to ~/.cache/wezterm-status/state.json.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

CACHE_DIR = Path.home() / ".cache" / "wezterm-status"
STATE_FILE = CACHE_DIR / "state.json"
PORTS_FILE = CACHE_DIR / "ports.json"

DEV_PROCESS_NAMES = {
    "node", "bun", "deno", "python", "python3", "uvicorn", "gunicorn",
    "ruby", "puma", "java", "go", "air", "cargo", "vite", "next",
    "esbuild", "webpack", "php", "beam.smp", "hugo", "flask", "rails",
    "streamlit", "gradio", "docker-pr", "com.docke", "orbstack",
    "postgres", "redis-ser", "mongod", "mysqld", "nginx", "caddy",
}

EXCLUDED_PROCESS_SUBSTRINGS = (
    "controlce", "rapportd", "airplay", "sharingd", "identitys",
    "wezterm", "antigrav", "language_", "spotify", "raycast",
    "figma", "slack", "chrome", "firefox", "safari", "cursor",
    "code", "electron", "dropbox", "1password", "mDNSRespo",
)

DEV_PORT_RANGES = (
    (3000, 3999),
    (4000, 4999),
    (5000, 5999),
    (8000, 8999),
    (9000, 9099),
)
EXTRA_DEV_PORTS = {1313, 6379, 5432, 27017, 3306}


def run_cmd(cmd: list[str], cwd: str | None = None, timeout: float = 1.5) -> str:
    try:
        return subprocess.check_output(
            cmd,
            cwd=cwd,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        ).strip()
    except Exception:
        return ""


def probe_git(cwd: str) -> dict | None:
    if not cwd or not os.path.isdir(cwd):
        return None
    out = run_cmd(
        ["/usr/bin/git", "--no-optional-locks", "-C", cwd, "status", "--porcelain=v2", "--branch"],
        timeout=1.5,
    )
    if not out:
        return None

    branch = ""
    oid = ""
    ahead = 0
    behind = 0
    dirty = 0

    for line in out.splitlines():
        if line.startswith("# branch.head "):
            branch = line[len("# branch.head "):].strip()
        elif line.startswith("# branch.oid "):
            oid = line[len("# branch.oid "):].strip()
        elif line.startswith("# branch.ab "):
            m = re.search(r"\+(\d+)\s+-(\d+)", line)
            if m:
                ahead = int(m.group(1))
                behind = int(m.group(2))
        elif line and not line.startswith("#"):
            dirty += 1

    if branch == "(detached)":
        branch = oid[:7] if oid else "detached"
    if not branch:
        return None

    return {
        "branch": branch,
        "dirty": dirty,
        "ahead": ahead,
        "behind": behind,
    }


def is_dev_port(port: int) -> bool:
    if port in EXTRA_DEV_PORTS:
        return True
    return any(lo <= port <= hi for lo, hi in DEV_PORT_RANGES)


def probe_dev_ports() -> list[int]:
    out = run_cmd(["/usr/sbin/lsof", "-nP", "-iTCP", "-sTCP:LISTEN"], timeout=1.5)
    if not out:
        return []

    ports: set[int] = set()
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 9:
            continue
        proc = parts[0].lower()
        if any(ex in proc for ex in EXCLUDED_PROCESS_SUBSTRINGS):
            continue

        # Address field is typically second-to-last (before "(LISTEN)")
        addr = parts[-2] if parts[-1] == "(LISTEN)" else parts[-1]
        m = re.search(r":(\d+)$", addr)
        if not m:
            continue
        port = int(m.group(1))
        if port < 1024:
            continue

        # Include if recognized dev process on a non-ephemeral port, or any dev port range
        if (proc in DEV_PROCESS_NAMES and port < 49152) or is_dev_port(port):
            ports.add(port)

    return sorted(ports)


def find_project_root(cwd: str) -> Path:
    p = Path(cwd)
    for parent in [p, *p.parents]:
        if (parent / ".git").exists():
            return parent
        if parent == Path.home() or parent == Path("/"):
            break
    return p


def has_any(root: Path, cwd: Path, names: tuple[str, ...]) -> bool:
    for d in (cwd, root):
        for n in names:
            if (d / n).exists():
                return True
    return False


def detect_python_version(root: Path, cwd: Path) -> str | None:
    if not has_any(
        root,
        cwd,
        ("pyproject.toml", "requirements.txt", "Pipfile", "setup.py", "setup.cfg", ".python-version", "manage.py"),
    ):
        return None

    # Fast path: check .python-version locally or in pyenv
    for candidate in (cwd / ".python-version", root / ".python-version", Path.home() / ".pyenv" / "version"):
        if candidate.is_file():
            try:
                ver = candidate.read_text(encoding="utf-8").strip().splitlines()[0].strip()
                m = re.search(r"(\d+\.\d+)", ver)
                if m:
                    return m.group(1)
            except Exception:
                pass

    out = run_cmd(["python3", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"(\d+\.\d+)", out)
    return m.group(1) if m else None


def detect_java_version(root: Path, cwd: Path) -> str | None:
    if not has_any(
        root,
        cwd,
        ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", ".sdkmanrc", ".java-version"),
    ):
        return None

    # Fast path: .sdkmanrc or .java-version
    for candidate in (cwd / ".sdkmanrc", root / ".sdkmanrc"):
        if candidate.is_file():
            try:
                for line in candidate.read_text(encoding="utf-8").splitlines():
                    if line.strip().startswith("java="):
                        m = re.search(r"(\d+)", line.split("=", 1)[1])
                        if m:
                            return m.group(1)
            except Exception:
                pass

    for candidate in (cwd / ".java-version", root / ".java-version"):
        if candidate.is_file():
            try:
                m = re.search(r"(\d+)", candidate.read_text(encoding="utf-8").strip())
                if m:
                    return m.group(1)
            except Exception:
                pass

    # Instant path: check SDKMAN current symlink without spawning JVM
    sdk_candidates = [
        Path("/opt/homebrew/opt/sdkman-cli/libexec/candidates/java/current"),
        Path.home() / ".sdkman" / "candidates" / "java" / "current",
    ]
    for link in sdk_candidates:
        if link.exists():
            try:
                target = os.path.basename(os.path.realpath(link))
                m = re.match(r"(\d+)", target)
                if m:
                    return m.group(1)
            except Exception:
                pass

    return None


def detect_node_version(root: Path, cwd: Path) -> str | None:
    if not has_any(root, cwd, ("package.json", ".nvmrc", ".node-version", "tsconfig.json")):
        return None
    for candidate in (cwd / ".nvmrc", root / ".nvmrc", cwd / ".node-version", root / ".node-version"):
        if candidate.is_file():
            try:
                m = re.search(r"(\d+)", candidate.read_text(encoding="utf-8").strip())
                if m:
                    return m.group(1)
            except Exception:
                pass
    out = run_cmd(["node", "-v"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"v?(\d+)", out)
    return m.group(1) if m else None


def detect_go_version(root: Path, cwd: Path) -> str | None:
    for candidate in (cwd / "go.mod", root / "go.mod"):
        if candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8")
                m = re.search(r"^go\s+(\d+\.\d+)", text, re.MULTILINE)
                if m:
                    return m.group(1)
            except Exception:
                pass
    return None


def detect_rust_version(root: Path, cwd: Path) -> str | None:
    if not has_any(root, cwd, ("Cargo.toml",)):
        return None
    out = run_cmd(["rustc", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"(\d+\.\d+)", out)
    return m.group(1) if m else None


def probe_runtimes(cwd: str) -> list[dict]:
    if not cwd or not os.path.isdir(cwd):
        return []
    cwd_p = Path(cwd)
    root_p = find_project_root(cwd)
    runtimes: list[dict] = []

    checks = (
        ("python", "", detect_python_version),
        ("java", "", detect_java_version),
        ("node", "", detect_node_version),
        ("go", "", detect_go_version),
        ("rust", "󱘗", detect_rust_version),
    )
    for name, icon, fn in checks:
        ver = fn(root_p, cwd_p)
        if ver:
            runtimes.append({"name": name, "icon": icon, "version": ver})
            if len(runtimes) >= 2:
                break
    return runtimes


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def read_json_file(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def main() -> None:
    cwd = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    state_file = Path(sys.argv[2]) if len(sys.argv) > 2 else STATE_FILE
    now = time.time()

    prev = read_json_file(state_file)
    ports_cache = read_json_file(PORTS_FILE)

    same_cwd = prev.get("cwd") == cwd

    # Refresh git every call; reuse global ports for 5s and per-cwd runtimes for 25s
    git_info = probe_git(cwd)

    if (now - float(ports_cache.get("ports_updated_at") or 0)) < 5.0 and "ports" in ports_cache:
        ports = ports_cache["ports"]
        ports_ts = ports_cache["ports_updated_at"]
    elif (now - float(prev.get("ports_updated_at") or 0)) < 5.0 and "ports" in prev:
        ports = prev["ports"]
        ports_ts = prev["ports_updated_at"]
    else:
        ports = probe_dev_ports()
        ports_ts = now
        atomic_write_json(PORTS_FILE, {"ports": ports, "ports_updated_at": ports_ts})

    if same_cwd and (now - float(prev.get("runtimes_updated_at") or 0)) < 25.0 and "runtimes" in prev:
        runtimes = prev["runtimes"]
        runtimes_ts = prev["runtimes_updated_at"]
    else:
        runtimes = probe_runtimes(cwd)
        runtimes_ts = now

    data = {
        "cwd": cwd,
        "git": git_info,
        "ports": ports,
        "runtimes": runtimes,
        "updated_at": now,
        "ports_updated_at": ports_ts,
        "runtimes_updated_at": runtimes_ts,
    }

    atomic_write_json(state_file, data)


if __name__ == "__main__":
    main()
