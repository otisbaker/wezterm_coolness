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


def run_cmd(cmd: list[str], cwd: str | None = None, timeout: float = 1.5, combine_stderr: bool = False) -> str:
    try:
        return subprocess.check_output(
            cmd,
            cwd=cwd,
            text=True,
            stderr=subprocess.STDOUT if combine_stderr else subprocess.DEVNULL,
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


def has_any_glob(root: Path, cwd: Path, patterns: tuple[str, ...]) -> bool:
    for d in (cwd, root):
        for pat in patterns:
            try:
                if next(d.glob(pat), None) is not None:
                    return True
            except Exception:
                pass
    return False


def read_tool_versions(root: Path, cwd: Path, tool_names: tuple[str, ...]) -> str | None:
    """Read pinned version for a tool from .tool-versions (asdf / mise)."""
    for candidate in (cwd / ".tool-versions", root / ".tool-versions"):
        if candidate.is_file():
            try:
                for line in candidate.read_text(encoding="utf-8").splitlines():
                    line = line.split("#", 1)[0].strip()
                    if not line:
                        continue
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].lower() in tool_names:
                        m = re.search(r"(\d+(?:\.\d+){0,2})", parts[1])
                        if m:
                            return m.group(1)
            except Exception:
                pass
    return None


def _is_full_semver(ver: str | None) -> bool:
    return bool(ver and re.fullmatch(r"\d+\.\d+\.\d+", ver))


def _enrich_version(pinned: str | None, active: str | None) -> str | None:
    """Prefer full active X.Y.Z when pinned is only major or major.minor and matches."""
    if not pinned:
        return active
    if _is_full_semver(pinned) or not active:
        return pinned
    if active == pinned or active.startswith(pinned + "."):
        return active
    return pinned


def _read_first_version_file(
    root: Path,
    cwd: Path,
    filenames: tuple[str, ...],
    pattern: str = r"v?(\d+(?:\.\d+){0,2})",
) -> str | None:
    for name in filenames:
        for d in (cwd, root):
            candidate = d / name
            if candidate.is_file():
                try:
                    first = candidate.read_text(encoding="utf-8").strip().splitlines()[0].strip()
                    m = re.search(pattern, first)
                    if m:
                        return m.group(1)
                except Exception:
                    pass
    return None


def detect_python_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("python",))
    if (
        not tv
        and not has_any(
            root,
            cwd,
            ("pyproject.toml", "requirements.txt", "Pipfile", "setup.py", "setup.cfg", ".python-version", "manage.py"),
        )
        and not has_any_glob(root, cwd, ("*.py",))
    ):
        return None

    pinned: str | None = _read_first_version_file(root, cwd, (".python-version",), r"(\d+\.\d+(?:\.\d+)?)") or tv
    if not pinned:
        pyenv_ver = Path.home() / ".pyenv" / "version"
        if pyenv_ver.is_file():
            try:
                first = pyenv_ver.read_text(encoding="utf-8").strip().splitlines()[0].strip()
                m = re.search(r"(\d+\.\d+(?:\.\d+)?)", first)
                if m:
                    pinned = m.group(1)
            except Exception:
                pass
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["python3", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    active = m.group(1) if m else None
    return _enrich_version(pinned, active)


def _read_active_java_version() -> str | None:
    # Instant path: check SDKMAN current symlink without spawning JVM
    sdk_candidates = [
        Path("/opt/homebrew/opt/sdkman-cli/libexec/candidates/java/current"),
        Path.home() / ".sdkman" / "candidates" / "java" / "current",
    ]
    for link in sdk_candidates:
        if link.exists():
            try:
                target = os.path.basename(os.path.realpath(link))
                m = re.match(r"(\d+(?:\.\d+){0,2})", target)
                if m:
                    return m.group(1)
            except Exception:
                pass

    # Fallback: read $JAVA_HOME/release without spawning JVM
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        rel = Path(java_home) / "release"
        if rel.is_file():
            try:
                text = rel.read_text(encoding="utf-8")
                m = re.search(r'^JAVA_VERSION="(\d+(?:\.\d+){0,2})', text, re.MULTILINE)
                if m:
                    return m.group(1)
            except Exception:
                pass

    return None


def detect_java_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("java",))
    if (
        not tv
        and not has_any(
            root,
            cwd,
            ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", ".sdkmanrc", ".java-version"),
        )
        and not has_any_glob(root, cwd, ("*.java",))
    ):
        return None

    pinned: str | None = None
    # Fast path: .sdkmanrc or .java-version
    for candidate in (cwd / ".sdkmanrc", root / ".sdkmanrc"):
        if candidate.is_file():
            try:
                for line in candidate.read_text(encoding="utf-8").splitlines():
                    if line.strip().startswith("java="):
                        m = re.search(r"(\d+(?:\.\d+){0,2})", line.split("=", 1)[1])
                        if m:
                            pinned = m.group(1)
                            if _is_full_semver(pinned):
                                return pinned
                            break
            except Exception:
                pass
        if pinned:
            break

    if not pinned:
        pinned = _read_first_version_file(root, cwd, (".java-version",)) or tv
        if _is_full_semver(pinned):
            return pinned

    return _enrich_version(pinned, _read_active_java_version())


def detect_kotlin_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("kotlin",))
    has_kotlin_src = (
        (cwd / "src" / "main" / "kotlin").is_dir()
        or (root / "src" / "main" / "kotlin").is_dir()
        or has_any_glob(root, cwd, ("*.kt",))
    )
    if not tv and not has_kotlin_src and not has_any(root, cwd, (".kotlin-version",)):
        return None

    pinned = _read_first_version_file(root, cwd, (".kotlin-version",)) or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["kotlinc", "-version"], cwd=str(cwd), timeout=2.0, combine_stderr=True)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_scala_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("scala",))
    if (
        not tv
        and not has_any(root, cwd, ("build.sbt", "build.sc", ".scala-version"))
        and not has_any_glob(root, cwd, ("*.scala", "*.sbt"))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".scala-version",)) or tv
    if not pinned:
        for candidate in (cwd / "build.sbt", root / "build.sbt"):
            if candidate.is_file():
                try:
                    m = re.search(r'scalaVersion\s*:?=\s*"(\d+\.\d+(?:\.\d+)?)"', candidate.read_text(encoding="utf-8"))
                    if m:
                        pinned = m.group(1)
                        break
                except Exception:
                    pass
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["scala", "-version"], cwd=str(cwd), timeout=2.0, combine_stderr=True)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_bun_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("bun",))
    if not tv and not has_any(root, cwd, ("bun.lock", "bun.lockb", "bunfig.toml")):
        return None

    if _is_full_semver(tv):
        return tv
    out = run_cmd(["bun", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(tv, m.group(1) if m else None)


def detect_deno_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("deno",))
    if not tv and not has_any(root, cwd, ("deno.json", "deno.jsonc")):
        return None

    if _is_full_semver(tv):
        return tv
    out = run_cmd(["deno", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"deno\s+(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(tv, m.group(1) if m else None)


def detect_node_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("nodejs", "node"))
    if (
        not tv
        and not has_any(root, cwd, ("package.json", ".nvmrc", ".node-version", "tsconfig.json"))
        and not has_any_glob(root, cwd, ("*.js", "*.mjs", "*.cjs", "*.ts", "*.mts", "*.cts"))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".nvmrc", ".node-version")) or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["node", "-v"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"v?(\d+\.\d+(?:\.\d+)?)", out)
    active = m.group(1) if m else None
    return _enrich_version(pinned, active)


def detect_go_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("golang", "go"))
    if not tv and not has_any(root, cwd, ("go.mod",)) and not has_any_glob(root, cwd, ("*.go",)):
        return None

    pinned: str | None = None
    for candidate in (cwd / "go.mod", root / "go.mod"):
        if candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8")
                tc = re.search(r"^toolchain\s+go(\d+\.\d+(?:\.\d+)?)", text, re.MULTILINE)
                if tc and _is_full_semver(tc.group(1)):
                    return tc.group(1)
                m = re.search(r"^go\s+(\d+\.\d+(?:\.\d+)?)", text, re.MULTILINE)
                if m:
                    pinned = m.group(1)
                    if _is_full_semver(pinned):
                        return pinned
                    break
            except Exception:
                pass

    pinned = pinned or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["go", "version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"go(\d+\.\d+(?:\.\d+)?)", out)
    active = m.group(1) if m else None
    return _enrich_version(pinned, active)


def detect_rust_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("rust",))
    if not tv and not has_any(root, cwd, ("Cargo.toml",)) and not has_any_glob(root, cwd, ("*.rs",)):
        return None

    for candidate in (cwd / "rust-toolchain.toml", root / "rust-toolchain.toml", cwd / "rust-toolchain", root / "rust-toolchain"):
        if candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8")
                m = re.search(r"(\d+\.\d+\.\d+)", text)
                if m:
                    return m.group(1)
            except Exception:
                pass
    if _is_full_semver(tv):
        return tv

    out = run_cmd(["rustc", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(tv, m.group(1) if m else None)


def detect_ruby_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("ruby",))
    if (
        not tv
        and not has_any(root, cwd, ("Gemfile", ".ruby-version", "Rakefile", "config.ru"))
        and not has_any_glob(root, cwd, ("*.rb",))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".ruby-version",), r"(\d+\.\d+(?:\.\d+)?)") or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["ruby", "-v"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"ruby\s+(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_php_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("php",))
    if (
        not tv
        and not has_any(root, cwd, ("composer.json", ".php-version", "artisan"))
        and not has_any_glob(root, cwd, ("*.php",))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".php-version",), r"(\d+\.\d+(?:\.\d+)?)") or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["php", "-v"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"PHP\s+(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_swift_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("swift",))
    if (
        not tv
        and not has_any(root, cwd, ("Package.swift", ".swift-version"))
        and not has_any_glob(root, cwd, ("*.swift",))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".swift-version",), r"(\d+\.\d+(?:\.\d+)?)") or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["swift", "--version"], cwd=str(cwd), timeout=2.5, combine_stderr=True)
    m = re.search(r"Swift version\s+(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_dotnet_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("dotnet", "dotnet-core"))
    if not tv and not has_any(root, cwd, ("global.json",)) and not has_any_glob(root, cwd, ("*.csproj", "*.fsproj", "*.sln")):
        return None

    pinned: str | None = None
    for candidate in (cwd / "global.json", root / "global.json"):
        if candidate.is_file():
            try:
                g = json.loads(candidate.read_text(encoding="utf-8"))
                sdk_ver = (g.get("sdk") or {}).get("version")
                if sdk_ver:
                    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", str(sdk_ver))
                    if m:
                        pinned = m.group(1)
                        break
            except Exception:
                pass
    pinned = pinned or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["dotnet", "--version"], cwd=str(cwd), timeout=1.5)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_elixir_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("elixir",))
    if (
        not tv
        and not has_any(root, cwd, ("mix.exs", ".elixir-version"))
        and not has_any_glob(root, cwd, ("*.ex", "*.exs"))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".elixir-version",), r"(\d+\.\d+(?:\.\d+)?)") or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["elixir", "--version"], cwd=str(cwd), timeout=1.5)
    m = re.search(r"Elixir\s+(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_zig_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("zig",))
    if not tv and not has_any(root, cwd, ("build.zig", "build.zig.zon")) and not has_any_glob(root, cwd, ("*.zig",)):
        return None

    if _is_full_semver(tv):
        return tv
    out = run_cmd(["zig", "version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(tv, m.group(1) if m else None)


def detect_dart_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("dart", "flutter"))
    if not tv and not has_any(root, cwd, ("pubspec.yaml",)) and not has_any_glob(root, cwd, ("*.dart",)):
        return None

    if _is_full_semver(tv):
        return tv
    out = run_cmd(["dart", "--version"], cwd=str(cwd), timeout=1.5, combine_stderr=True)
    m = re.search(r"version:\s*(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(tv, m.group(1) if m else None)


def detect_lua_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("lua",))
    if (
        not tv
        and not has_any(root, cwd, (".lua-version", ".luacheckrc", ".stylua.toml", "stylua.toml", ".luarc.json"))
        and not has_any_glob(root, cwd, ("*.lua", "*.rockspec"))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".lua-version",), r"(\d+\.\d+(?:\.\d+)?)") or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["lua", "-v"], cwd=str(cwd), timeout=1.0, combine_stderr=True)
    if not out:
        out = run_cmd(["luajit", "-v"], cwd=str(cwd), timeout=1.0, combine_stderr=True)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    active = m.group(1) if m else None

    if not active and has_any(root, cwd, ("wezterm.lua",)):
        wez_lua = os.environ.get("WEZTERM_LUA_VERSION", "")
        wm = re.search(r"(\d+\.\d+(?:\.\d+)?)", wez_lua)
        active = wm.group(1) if wm else "5.4"
    elif not active and has_any(root, cwd, ("init.lua",)):
        nvim_out = run_cmd(["nvim", "--version"], cwd=str(cwd), timeout=1.0)
        nm = re.search(r"LuaJIT\s+(\d+\.\d+(?:\.\d+)?)", nvim_out)
        if nm:
            active = nm.group(1)

    return _enrich_version(pinned, active)


def detect_cpp_version(root: Path, cwd: Path) -> str | None:
    if (
        not has_any(root, cwd, ("CMakeLists.txt", "meson.build", "compile_commands.json", "conanfile.txt", "vcpkg.json"))
        and not has_any_glob(root, cwd, ("*.c", "*.cc", "*.cpp", "*.cxx", "*.h", "*.hpp"))
    ):
        return None

    out = run_cmd(["clang", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"version\s+(\d+\.\d+(?:\.\d+)?)", out)
    if m:
        return m.group(1)
    out = run_cmd(["gcc", "--version"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return m.group(1) if m else None


def detect_haskell_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("haskell", "ghc"))
    if (
        not tv
        and not has_any(root, cwd, ("stack.yaml", "cabal.project"))
        and not has_any_glob(root, cwd, ("*.cabal", "*.hs"))
    ):
        return None

    if _is_full_semver(tv):
        return tv
    out = run_cmd(["ghc", "--numeric-version"], cwd=str(cwd), timeout=1.5)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(tv, m.group(1) if m else None)


def detect_perl_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("perl",))
    if (
        not tv
        and not has_any(root, cwd, ("cpanfile", "Makefile.PL", "Build.PL", ".perl-version"))
        and not has_any_glob(root, cwd, ("*.pl", "*.pm"))
    ):
        return None

    pinned = _read_first_version_file(root, cwd, (".perl-version",), r"(\d+\.\d+(?:\.\d+)?)") or tv
    if _is_full_semver(pinned):
        return pinned

    out = run_cmd(["perl", "-e", "print $^V"], cwd=str(cwd), timeout=1.0)
    m = re.search(r"v?(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(pinned, m.group(1) if m else None)


def detect_julia_version(root: Path, cwd: Path) -> str | None:
    tv = read_tool_versions(root, cwd, ("julia",))
    has_julia_proj = has_any_glob(root, cwd, ("*.jl",))
    if not has_julia_proj:
        for d in (cwd, root):
            if (d / "Project.toml").is_file() and (d / "Manifest.toml").is_file():
                has_julia_proj = True
                break
    if not tv and not has_julia_proj:
        return None

    if _is_full_semver(tv):
        return tv
    out = run_cmd(["julia", "--version"], cwd=str(cwd), timeout=1.5)
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", out)
    return _enrich_version(tv, m.group(1) if m else None)


def probe_runtimes(cwd: str) -> list[dict]:
    if not cwd or not os.path.isdir(cwd):
        return []
    cwd_p = Path(cwd)
    root_p = find_project_root(cwd)
    runtimes: list[dict] = []

    checks = (
        ("python", "", detect_python_version),
        ("java", "", detect_java_version),
        ("kotlin", "", detect_kotlin_version),
        ("scala", "", detect_scala_version),
        ("bun", "", detect_bun_version),
        ("deno", "", detect_deno_version),
        ("node", "", detect_node_version),
        ("go", "", detect_go_version),
        ("rust", "󱘗", detect_rust_version),
        ("ruby", "", detect_ruby_version),
        ("php", "", detect_php_version),
        ("swift", "", detect_swift_version),
        ("dotnet", "", detect_dotnet_version),
        ("elixir", "", detect_elixir_version),
        ("zig", "", detect_zig_version),
        ("dart", "", detect_dart_version),
        ("lua", "", detect_lua_version),
        ("cpp", "", detect_cpp_version),
        ("haskell", "", detect_haskell_version),
        ("perl", "", detect_perl_version),
        ("julia", "", detect_julia_version),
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
