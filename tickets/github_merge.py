#!/usr/bin/env python3
"""Pure merge-observation helpers for the GitHub PR polling stage.

`gh pr view --json ...` returns a roll-up of check runs and status contexts plus the PR's
merged/closed/conflict state. These helpers normalize that shape, classify it without
guessing, and build bounded feedback for the ticket's dev thread.
"""

from __future__ import annotations

MERGE_POLL_DEFAULTS = {
    "enabled": True,
    "maxAttempts": 360,
    "timeoutMinutes": 720,
    "maxErrors": 3,
}
FINAL_MERGE_STATES = ("merged", "closed", "checks_failed", "conflict", "blocked")
FAILED_CONCLUSIONS = {
    "FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED",
    "STARTUP_FAILURE", "STALE",
}


def merge_poll_settings(config: dict) -> dict:
    settings = dict(MERGE_POLL_DEFAULTS)
    raw = (config.get("release") or {}).get("mergePoll") or {}
    if isinstance(raw, dict):
        settings.update(raw)
    for key, fallback in (("maxAttempts", 360), ("timeoutMinutes", 720), ("maxErrors", 3)):
        try:
            value = int(settings.get(key))
        except (TypeError, ValueError):
            value = fallback
        settings[key] = value if value > 0 else fallback
    settings["enabled"] = bool(settings.get("enabled", True))
    return settings


def _text(value) -> str:
    return str(value or "").strip()


def normalise_checks(rollup: list | tuple | None) -> list[dict]:
    """Normalize GitHub's statusCheckRollup variants into {name,status,conclusion}."""
    checks: list[dict] = []
    for item in rollup or []:
        if not isinstance(item, dict):
            continue
        if "context" in item and "name" not in item:
            name = _text(item.get("context")) or "status"
            state = _text(item.get("state")).upper() or "PENDING"
            status = "PENDING" if state in ("PENDING", "EXPECTED") else "COMPLETED"
            conclusion = "SUCCESS" if state == "SUCCESS" else (
                "FAILURE" if state in ("FAILURE", "ERROR") else state
            )
        else:
            name = _text(item.get("name")) or _text(item.get("context")) or "check"
            status = _text(item.get("status")).upper() or "QUEUED"
            conclusion = _text(item.get("conclusion")).upper()
        checks.append({
            "name": name[:120],
            "status": status,
            "conclusion": conclusion[:60],
            "workflow": _text(item.get("workflowName"))[:120],
        })
    return checks


def checks_summary(checks: list[dict]) -> str:
    return "; ".join(
        f"{item.get('name', '?')}: {item.get('conclusion') or item.get('status') or 'unknown'}"
        for item in checks
    )[:1000]


def failed_checks(checks: list[dict]) -> list[dict]:
    return [
        item for item in checks
        if item.get("conclusion") in FAILED_CONCLUSIONS or item.get("status") in ("FAILURE", "ERROR")
    ]


def classify_observation(observation: dict) -> tuple[str, str, list[dict]]:
    """Return (merge_state, detail, normalized checks) from a normalized PR view."""
    checks = observation.get("checks") or []
    state = _text(observation.get("state")).upper()
    if observation.get("merged") or state == "MERGED":
        commit = _text(observation.get("merge_commit"))[:40]
        detail = "PR merged" + (f" as {commit[:12]}" if commit else "")
        return "merged", detail, checks
    if state == "CLOSED":
        return "closed", "PR closed without merge", checks
    failed = failed_checks(checks)
    if failed:
        names = ", ".join(
            f"{item.get('name', '?')} ({item.get('conclusion') or item.get('status') or 'failed'})"
            for item in failed[:8]
        )
        return "checks_failed", f"required checks failed: {names[:600]}", checks
    mergeable = _text(observation.get("mergeable")).upper()
    merge_state_status = _text(observation.get("merge_state_status")).upper()
    if mergeable == "CONFLICTING" or merge_state_status == "DIRTY":
        return "conflict", "PR has merge conflicts", checks
    return "pending", f"PR open; merge state {merge_state_status or 'unknown'}"[:200], checks


def feedback_message(ticket: dict, observation: dict, state: str, detail: str,
                     checks: list[dict]) -> str:
    url = _text(observation.get("url")) or _text(ticket.get("pull_request_url")) or "(no PR URL)"
    lines = [
        f"Merge could not complete for {ticket.get('id', 'ticket')} ({state}).",
        "",
        detail or "No detail was reported by GitHub.",
    ]
    summary = checks_summary(checks)
    if summary:
        lines += ["", f"Checks: {summary}"]
    lines += [
        "",
        f"PR: {url}",
        "The ticket remains done; the merge was not observed.",
        "Fix the cause (for example a rebase/conflict resolution or a failing required check) "
        "and use the ticket's Next step/reapply path or open a fresh follow-up ticket.",
    ]
    return "\n".join(lines)
