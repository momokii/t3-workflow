#!/usr/bin/env python3
"""Shared git workspace preflight used by watcher claim and board answer routes."""

from __future__ import annotations

import subprocess
from pathlib import Path


class WorkspaceError(RuntimeError):
    """The workspace state could not be read safely."""


def _run(args: list[str], cwd: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
    )


def preflight(path: str | Path) -> tuple[bool, str, str]:
    """Return (ok, reason, head_sha). Non-git paths keep legacy behavior."""
    raw = str(path or "").strip()
    if not raw or not Path(raw).is_dir():
        return True, "", ""
    try:
        inside = _run(["rev-parse", "--is-inside-work-tree"], raw)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"workspace check failed: {type(exc).__name__}", ""
    if inside.returncode != 0 or (inside.stdout or "").strip().lower() != "true":
        return True, "", ""
    try:
        status = _run(["status", "--porcelain=v1", "-uall"], raw)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"workspace status failed: {type(exc).__name__}", ""
    if status.returncode != 0:
        return False, "workspace status could not be read", ""
    text = (status.stdout or "") + (status.stderr or "")
    if text.strip():
        sample = ", ".join(line[3:].strip() for line in text.splitlines()[:3])
        return False, f"workspace dirty before claim ({sample})", ""
    try:
        head = _run(["rev-parse", "HEAD"], raw)
    except (OSError, subprocess.TimeoutExpired):
        return True, "", ""
    return True, "", (head.stdout or "").strip() if head.returncode == 0 else ""


def changed_paths(path: str | Path) -> list[str]:
    """Paths currently changed in the workspace, parsed from NUL-delimited status."""
    try:
        proc = _run(["status", "--porcelain=v1", "-z", "-uall"], str(path))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorkspaceError(f"cannot inspect workspace status before staging: {exc}") from exc
    if proc.returncode != 0:
        raise WorkspaceError("cannot inspect workspace status before staging")
    parts = (proc.stdout or "").split("\0")
    paths: list[str] = []
    index = 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if len(entry) < 4:
            continue
        state = entry[:2]
        current = entry[3:]
        if current:
            paths.append(current)
        if state[:1] in ("R", "C") and index < len(parts):
            old = parts[index]
            index += 1
            if old:
                paths.append(old)
    return list(dict.fromkeys(paths))
