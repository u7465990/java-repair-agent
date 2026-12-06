"""Stdio MCP server exposing Java repository tools to editors and agents."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("java-agent")

SKIP_DIRS = {".git", ".gradle", "build", "out", "node_modules", "target"}
MAX_BYTES = 2_000_000
FAILURE_HINT = re.compile(r"(Tests run:.*Failures: [1-9]|BUILD FAILURE|FAILED|error:)", re.I)


def _root() -> Path:
    return Path(os.getenv("JAVA_AGENT_MCP_ROOT", ".")).resolve()


def _resolve(path: str) -> Path:
    root = _root()
    candidate = Path(path).resolve() if os.path.isabs(path) else (root / path).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError(f"path escapes repository root: {path}")
    return candidate


def _iter_files(base: Path):
    for current, dirs, files in os.walk(base):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
        for name in files:
            yield Path(current) / name


@mcp.tool()
def read_file(path: str, start: int = 1, end: int = 200) -> str:
    """Read a text file with line numbers. Path is relative to the repository root."""
    target = _resolve(path)
    if not target.is_file():
        return f"ERROR: not a file: {path}"
    if target.stat().st_size > MAX_BYTES:
        return f"ERROR: file too large: {path}"
    if start < 1 or end < start:
        return "ERROR: invalid line range"
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    end = min(end, len(lines))
    return "\n".join(f"{number:>6}\t{lines[number - 1]}" for number in range(start, end + 1))


@mcp.tool()
def list_files(pattern: str = "**/*.java", limit: int = 200) -> str:
    """List files matching a glob pattern, relative to the repository root."""
    root = _root()
    matches = []
    for path in root.glob(pattern):
        if path.is_file() and not any(part in SKIP_DIRS for part in path.parts):
            matches.append(path.relative_to(root).as_posix())
            if len(matches) >= max(1, min(limit, 500)):
                break
    return "\n".join(sorted(matches)) if matches else "(no matches)"


@mcp.tool()
def search_code(pattern: str, path: str = ".", max_hits: int = 80) -> str:
    """Search file contents with a Python regular expression."""
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        return f"ERROR: invalid pattern: {exc}"
    base = _resolve(path)
    hits = []
    for file_path in _iter_files(base):
        if file_path.suffix not in {".java", ".xml", ".properties", ".gradle", ".kts", ".txt"}:
            continue
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                relative = file_path.relative_to(_root()).as_posix()
                hits.append(f"{relative}:{number}: {line.strip()[:200]}")
                if len(hits) >= max(1, min(max_hits, 200)):
                    return "\n".join(hits)
    return "\n".join(hits) if hits else "(no matches)"


@mcp.tool()
def git_diff() -> str:
    """Show the uncommitted diff of the repository."""
    result = subprocess.run(
        ["git", "-C", str(_root()), "--no-pager", "diff", "--no-color"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        return f"ERROR: {result.stderr.strip()[:1000]}"
    return result.stdout[-8000:] or "(no changes)"


def _test_command(root: Path) -> list[str] | None:
    if os.name == "nt":
        if (root / "mvnw.cmd").exists():
            return [str(root / "mvnw.cmd"), "-q", "test"]
        if (root / "gradlew.bat").exists():
            return [str(root / "gradlew.bat"), "test"]
    else:
        if (root / "mvnw").exists():
            return [str(root / "mvnw"), "-q", "test"]
        if (root / "gradlew").exists():
            return [str(root / "gradlew"), "test"]
    if (root / "pom.xml").exists():
        return ["mvn", "-q", "test"]
    if (root / "build.gradle").exists() or (root / "build.gradle.kts").exists():
        return ["gradle", "test"]
    return None


@mcp.tool()
def run_tests(timeout_seconds: int = 900) -> str:
    """Run the repository's Maven or Gradle test suite and summarise failures."""
    root = _root()
    command = _test_command(root)
    if command is None:
        return "ERROR: no pom.xml or build.gradle found"
    try:
        result = subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError:
        return f"ERROR: build tool not found: {command[0]}"
    except subprocess.TimeoutExpired:
        return f"ERROR: tests timed out after {timeout_seconds}s"
    output = (result.stdout + result.stderr).strip()
    hints = [line for line in output.splitlines() if FAILURE_HINT.search(line)]
    summary = "\n".join(hints[:20]) or "(no failure lines detected)"
    return f"exit_code={result.returncode}\n{summary}\n--- tail ---\n{output[-4000:]}"


def main() -> None:
    """Run the MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
