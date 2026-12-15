#!/usr/bin/env python3
"""Read the final assistant text of every dev run from a T3 thread.

The report must show the research conclusion *and* later review fixes. Grouping by
`runId` is the invariant: a later run adds a row, it never replaces an earlier one.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

MAX_MESSAGES = 100


class OutcomeCaptureError(RuntimeError):
    """A thread could not be read, so the caller must not claim it had no outcome."""


def outcomes_from_thread(data: dict) -> list[dict]:
    """Return one `{run_id, ordinal, text}` row per run, in run/message order.

    Only assistant messages count. The last assistant message in a run is its outcome;
    a user message, a prompt echo or a reviewer message is never a dev outcome.
    """
    messages = data.get("messages") or data.get("items") or []
    groups: dict[str, dict] = {}
    order = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        if str(message.get("role") or "").lower() != "assistant":
            continue
        run_id = str(message.get("runId") or message.get("run_id") or "").strip()
        text = str(message.get("text") or "").strip()
        if not run_id or not text:
            continue
        if run_id not in groups:
            match = re.search(r":ordinal:(\d+)$", run_id)
            ordinal = int(match.group(1)) if match else order + 1
            order = max(order, ordinal)
            groups[run_id] = {"run_id": run_id, "ordinal": ordinal, "text": text}
        else:
            groups[run_id]["text"] = text
    return sorted(groups.values(), key=lambda item: item["ordinal"])


def capture_thread_outcomes(store, config: dict, ticket_id: str, thread_id: str,
                            runner=subprocess.run) -> list[dict]:
    """Fetch a thread, record every run outcome, and return the stored rows.

    A missing thread id keeps the stored rows. An unreadable/deleted thread raises
    `OutcomeCaptureError`, so its caller cannot mistake read failure for "no outcome".
    """
    if not thread_id:
        return store.dev_outcomes(ticket_id)
    cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
    try:
        proc = runner(
            [cli, "thread", "show", thread_id, "--json", "--messages", str(MAX_MESSAGES)],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OutcomeCaptureError(f"thread show failed: {type(exc).__name__}: {exc}") from exc
    if proc.returncode != 0:
        detail = ((proc.stderr or "") + (proc.stdout or "")).strip()[:200]
        raise OutcomeCaptureError(f"thread show failed (rc={proc.returncode}): {detail}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise OutcomeCaptureError("thread show returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise OutcomeCaptureError("thread show returned a non-object")
    messages = data.get("messages") or []
    if not messages:
        raise OutcomeCaptureError("thread show returned no messages")
    if len(messages) >= MAX_MESSAGES:
        store.record_event_once(
            ticket_id, "dev-outcome-truncated",
            f"thread read hit the {MAX_MESSAGES}-message cap; earlier runs may be incomplete",
        )
    outcomes = outcomes_from_thread(data)
    if not outcomes:
        raise OutcomeCaptureError("thread show returned no assistant outcome")
    return store.record_dev_outcomes(ticket_id, outcomes)


def parse_name_status(text: str) -> list[dict]:
    """Parse `git diff --name-status` rows; rename/copy rows expose both paths.

    `R100	old	new` and `C100	old	new` must be checked against protected/eval paths
    on both sides, not just the destination. One row per path keeps the existing
    `{status,path}` report shape.
    """
    rows: list[dict] = []
    for line in (text or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()
        paths = [part.strip() for part in parts[1:] if part.strip()]
        if not paths:
            continue
        if status[:1] in ("R", "C") and len(paths) >= 2:
            for path in paths:
                rows.append({"status": status, "path": path})
        else:
            rows.append({"status": status, "path": paths[0]})
    return rows


def git_change_set(project_dir: str | Path, ref: str = "HEAD", base: str = "main") -> tuple[str, list[dict], str]:
    """Return (commit_sha, name-status rows, diffstat) for a ref against the base.

    Used by both the release stage and the backfill command. A missing base is not a
    reason to invent a file list: return an empty set and let the report say so.
    """
    cwd = str(project_dir)
    def run(args: list[str]) -> tuple[int, str]:
        try:
            proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""
        return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()

    code, sha = run(["rev-parse", ref])
    if code != 0:
        return "", [], ""
    code, names = run(["diff", "--name-status", f"{base}...{ref}"])
    if code != 0:
        # A commit without a readable change set is not an empty change set.
        return "", [], ""
    files = parse_name_status(names)
    code, stat = run(["diff", "--stat", f"{base}...{ref}"])
    return sha.strip(), files, stat.strip() if code == 0 else ""
