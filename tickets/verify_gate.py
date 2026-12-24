#!/usr/bin/env python3
"""Host verification gate: one repo-owned command on the reviewed tree.

Pure stdlib helpers so the watcher can run the gate with an injected runner and a
fingerprint callback in hermetic tests. The gate never manufactures PASS: PASS needs a
repo-owned command, exit code 0 and identical before/after workspace fingerprints anchored
to the reviewer baseline.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from typing import Callable

import policy
from textutil import strip_control

DEFAULT_TIMEOUT_SECONDS = 1800
MAX_OUTPUT_CHARS = 4000
MAX_OUTPUT_LINES = 40


@dataclass(frozen=True)
class HostVerification:
    result: str
    detail: str
    command: str
    exit_code: int
    duration_ms: int
    output: str
    baseline: str


def command_eligibility(ticket: dict) -> tuple[str, str]:
    """Return (sanitized repo-owned command, reason); empty command means BLOCKED."""
    raw = str(ticket.get("test_cmd") or "").strip()
    if not raw:
        return "", "no repo-owned verification command: no repo-owned test_cmd"
    owned, reason = policy.repo_owned_test_command(ticket)
    if not owned:
        return "", f"no repo-owned verification command: {reason}"
    command = strip_control(raw).strip()
    if not command:
        return "", "no repo-owned verification command: command is empty after sanitizing"
    return command, ""


def classify_host_result(returncode: int | None, before: str, after: str,
                         baseline: str) -> str:
    """PASS/FAIL only on the reviewed tree; missing/moved tree or no exit is BLOCKED."""
    if not baseline or before != baseline or after != baseline or returncode is None:
        return "BLOCKED"
    return "PASS" if returncode == 0 else "FAIL"


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def _combine(stdout, stderr) -> str:
    out = _as_text(stdout)
    err = _as_text(stderr)
    if out and err:
        return out + "\n" + err
    return out or err


def sanitized_tail(text: str) -> str:
    """Strip ANSI/control bytes and keep the last bounded lines/characters."""
    clean = strip_control(text or "").strip()
    if not clean:
        return ""
    tail = "\n".join(clean.splitlines()[-MAX_OUTPUT_LINES:])
    if len(tail) > MAX_OUTPUT_CHARS:
        tail = tail[-MAX_OUTPUT_CHARS:]
    return tail


def host_verify(ticket: dict, project_dir: str,
                fingerprint: Callable[[str], str], *,
                runner=subprocess.run,
                timeout: int = DEFAULT_TIMEOUT_SECONDS) -> HostVerification:
    """Run one host verification command on the reviewed tree.

    The fingerprint is checked before and after the command. Any inability to verify is
    BLOCKED; a non-zero command exit on the unchanged reviewed tree is FAIL.
    """
    baseline = str(ticket.get("verify_baseline") or "").strip()
    command, reason = command_eligibility(ticket)
    if not command:
        return HostVerification("BLOCKED", reason, "", -1, -1, "", baseline)
    if not baseline:
        return HostVerification(
            "BLOCKED", "reviewer tree baseline is missing (tree changed since review)",
            command, -1, -1, "", "",
        )
    try:
        before = str(fingerprint(project_dir) or "")
    except OSError as exc:
        return HostVerification(
            "BLOCKED", f"tree could not be inspected before verification: {type(exc).__name__}: {exc}",
            command, -1, -1, "", baseline,
        )
    if before != baseline:
        return HostVerification(
            "BLOCKED", "tree changed since review", command, -1, -1, "", baseline,
        )

    started = time.monotonic()
    try:
        proc = runner(
            command, shell=True, cwd=project_dir, capture_output=True, text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        output = sanitized_tail(_combine(getattr(exc, "output", ""), getattr(exc, "stderr", "")))
        return HostVerification(
            "BLOCKED", f"verification timed out after {int(timeout)}s",
            command, -1, elapsed, output, baseline,
        )
    except OSError as exc:
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        return HostVerification(
            "BLOCKED", f"verification could not start: {type(exc).__name__}: {exc}",
            command, -1, elapsed, "", baseline,
        )

    duration_ms = max(0, int((time.monotonic() - started) * 1000))
    output = sanitized_tail(_combine(proc.stdout, proc.stderr))
    returncode = int(proc.returncode)
    try:
        after = str(fingerprint(project_dir) or "")
    except OSError as exc:
        return HostVerification(
            "BLOCKED", f"tree could not be checked after verification: {type(exc).__name__}: {exc}",
            command, returncode, duration_ms, output, baseline,
        )
    result = classify_host_result(returncode, before, after, baseline)
    if result == "PASS":
        detail = f"host verification passed: exit 0 ({duration_ms} ms)"
    elif result == "FAIL":
        detail = f"host verification failed: exit {returncode} ({duration_ms} ms)"
    else:
        detail = "tree changed during verification"
    return HostVerification(
        result, detail, command, returncode, duration_ms, output, baseline,
    )
