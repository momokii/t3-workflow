#!/usr/bin/env python3
"""Watcher: dev stage and test stage, one step at a time.

Release stage `review`         → branch `ticket/T-xxxx-…`, commit, push to origin
                                → `done` (+ report); never pushes the base branch
Test stage  `testing`          → run the ticket's test command → proof
                                → `review` when exit code is 0
                                → `in-progress` with the failure note otherwise
Dev stage   `ready`            → claim → `t3 thread start` → `in-progress` (+ thread id)

The order matters: a ticket waiting in `testing` is handled before a new ticket is
started, so the loop drains work instead of piling up threads.

    python3 watcher.py --once --dry-run
    python3 watcher.py --once            # one step
    python3 watcher.py --loop            # keep running, interval from config

Model selection is never invented here: the profile comes from the ticket or from
`defaults.profile`, and both live in the config the human owns. A ticket marked
`requires_approval` waits for an approval decision recorded in the store.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "tickets"))

from catalog import CatalogError, load_catalog, resolve_ticket  # noqa: E402
from outcomes import (  # noqa: E402
    OutcomeCaptureError,
    capture_thread_outcomes,
    git_change_set,
    parse_name_status,
)
import evidence  # noqa: E402
import policy  # noqa: E402
import verify_gate  # noqa: E402
import github_merge  # noqa: E402
import prod_release  # noqa: E402
import workspace  # noqa: E402
import next_step as next_step_lib  # noqa: E402
from textutil import strip_control  # noqa: E402
from github import GhAdapter, GitHubError  # noqa: E402
from store import (  # noqa: E402
    CONFIG_PATH,
    DB_PATH,
    TicketError,
    TicketStore,
    load_config,
    resolve_profile,
)

T3_DB = Path.home() / ".t3/userdata/statev2.sqlite"
HEARTBEAT_NAME = "watcher.json"
TEST_TIMEOUT = 1800


def write_heartbeat(db_path: Path | str, interval: int, status: str, message: str) -> None:
    """A small file the board can read to say when the watcher last looked."""
    path = Path(db_path).with_name(HEARTBEAT_NAME)
    payload = {
        "at": datetime.now(timezone.utc).isoformat(),
        "interval": int(interval),
        "status": status,
        "message": message[:300],
        "pid": os.getpid(),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass  # a heartbeat is never allowed to stop the loop


def project_path(project: str, t3_db: Path | str | None = None) -> str:
    """A ticket may name a project by title or by absolute path.

    An omitted/blank configured dbPath falls back to the default T3 database; `None` is
    what an older config without `t3.dbPath` supplies.
    """
    if project.startswith("/"):
        return project
    db = Path(t3_db) if t3_db else T3_DB
    if not db.exists():
        raise TicketError(f"project '{project}' is not an absolute path and the T3 database is missing")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    try:
        rows = con.execute(
            "select workspace_root from projection_projects where deleted_at is null and lower(title)=lower(?)",
            (project,),
        ).fetchall()
    finally:
        con.close()
    if not rows:
        raise TicketError(f"project '{project}' is not in T3 (use the exact title or an absolute path)")
    if len(rows) > 1:
        raise TicketError(f"project '{project}' is ambiguous ({len(rows)} candidates)")
    return rows[0][0]


def build_prompt(ticket: dict) -> str:
    parts = [ticket["title"], "", ticket["body"] or "(no description)"]
    attachments = ticket.get("attachments") or ([ticket["attachment_path"]] if ticket.get("attachment_path") else [])
    for path in attachments:
        parts += ["", f"Attachment (read it from this path when needed): {path}"]
    if ticket["test_cmd"]:
        parts += ["", "Test command that must pass:", ticket["test_cmd"]]
    parts += [
        "",
        "Before planning, check which skills are available to you (for example skill files under",
        "~/.agents/skills/*/SKILL.md, or the skill list of your harness). Read the relevant skill",
        "file before relying on it, use only installed skills, and name the ones you used. If none",
        "fits, say so instead of inventing one. For external facts use project files and official",
        "documentation only; do not invent APIs, commands or links.",
        "",
        f"Ticket: {ticket['id']} · project: {ticket['project']}",
        "Finish this ticket and report the result. The watcher owns the ticket status; "
        "you do not need to move it.",
    ]
    return "\n".join(parts).strip()


def thread_status(config: dict, thread_id: str, runner=None) -> str:
    """Thread status as T3 reports it: running, completed, failed, …"""
    cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
    try:
        proc = (runner or subprocess.run)(
            [cli, "thread", "show", thread_id, "--json", "--messages", "1"],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    if proc.returncode != 0:
        return "unknown"
    try:
        return str((json.loads(proc.stdout).get("thread") or {}).get("status") or "unknown")
    except json.JSONDecodeError:
        return "unknown"


def sync_threads(store: TicketStore, config: dict, runner=None) -> list[str]:
    """Move tickets whose thread already stopped to testing or blocked.

    This is what makes thread adoption real: the work happens in the same thread and
    the watcher advances the ticket from the thread's status, not from a guess.
    """
    runner = runner or subprocess.run
    notes: list[str] = []
    limit = retry_settings(config)["maxThreadAttempts"]
    for ticket in store.list("in-progress"):
        thread_id = ticket.get("thread_id")
        if not thread_id:
            continue
        data = thread_show(config, thread_id, messages=1, runner=runner)
        anchor = data.get("thread") or {}
        status = str(anchor.get("status") or "")
        if not status and thread_alive(config, thread_id, runner=runner) is False:
            store.move(
                ticket["id"], "blocked",
                f"thread {thread_id} no longer exists in T3; the ticket and its report are kept",
            )
            notes.append(f"{ticket['id']} → blocked (thread deleted in T3)")
            continue
        latest = str(anchor.get("latestRunId") or "")
        if status in ("completed", "idle"):
            # The status probe is cheap; the full read and its evidence live in one function.
            try:
                capture_thread_outcomes(store, config, ticket["id"], thread_id, runner=runner)
            except OutcomeCaptureError as exc:
                attempts = int(ticket.get("dev_attempts") or 0) + 1
                store.set_attempts(ticket["id"], dev=attempts)
                store.record_event_once(
                    ticket["id"], "dev-outcome-error",
                    f"{exc}; outcome not updated",
                )
                if attempts >= limit:
                    store.move(
                        ticket["id"], "blocked",
                        f"outcome capture: {exc} ({attempts}/{limit} attempts)"[:200],
                    )
                    notes.append(f"{ticket['id']}: outcome capture failed ({attempts}/{limit}) → blocked")
                else:
                    notes.append(
                        f"{ticket['id']}: outcome capture failed, retry {attempts}/{limit}; not testing"
                    )
                continue
            baseline = str(ticket.get("dev_run_id") or "")
            if baseline and (not latest or latest == baseline):
                # Findings were just sent; this is still the run that failed. Wait for the
                # thread to start its next turn instead of testing the same code again.
                notes.append(f"{ticket['id']}: waiting for the dev thread to resume")
                continue
            store.reset_attempts(ticket["id"])
            store.move(ticket["id"], "testing", f"thread finished ({status})")
            notes.append(f"{ticket['id']} → testing (thread {status})")
        elif status in ("failed", "cancelled", "interrupted", "rolled_back"):
            failure = thread_failure(thread_id)
            if failure.get("permanent"):
                if is_quota_failure(failure):
                    notes.append(schedule_quota_retry(store, ticket, failure, config))
                    continue
                detail = failure.get("message") or failure.get("class") or status
                store.move(ticket["id"], "blocked", f"thread {status}: {detail}"[:200])
                notes.append(f"{ticket['id']} → blocked (permanent: {detail[:60]})")
                continue
            reason = f"thread {status}"
            if failure.get("message"):
                reason += f": {failure['message'][:80]}"
            notes.append(retry_or_block(
                store, ticket, reason, counter="dev_attempts", limit=limit, stage="thread",
            ))
    return notes


def approval_gate(store: TicketStore, ticket: dict) -> str | None:
    """Return None when the ticket may proceed, else a message explaining the wait."""
    if not ticket.get("requires_approval"):
        return None
    state = store.approval_state(ticket["id"])
    if state == "approved":
        return None
    if state == "pending":
        return f"{ticket['id']} is waiting for approval"
    if state == "rejected":
        store.move(ticket["id"], "blocked", "approval rejected")
        return f"{ticket['id']} was rejected → blocked"
    approval = store.request_approval(ticket["id"], f"Start ticket {ticket['id']}: {ticket['title']}")
    return f"{ticket['id']} needs approval (approval #{approval['approval_id']})"


# ------------------------------------------------------------- retry policy

RETRY_DEFAULTS = {
    "maxThreadAttempts": 3,
    "maxTestAttempts": 3,
    "maxQuotaAttempts": 3,
    "quotaBackoffMinutes": 60,
}


# Failure classes that a retry cannot fix. Measured from T3's own error item; the message is
# matched as a fallback because the class is generic (`provider_error`) for most of them.
PERMANENT_FAILURES = (
    "usage limit", "usage_limit", "usagelimit", "context length", "input token count",
    "model not found", "no longer available", "does not work with this t3",
)


def thread_failure(thread_id: str, t3_db: Path | None = None) -> dict:
    """The last run's failure item for a thread, from T3's database (read-only).

    `t3 thread show --json` reports *that* a run failed but not why; the cause lives in the
    error turn item (`failure.class/message`, `retry.attempt`). This reads it defensively:
    any read problem returns {} and the caller keeps its safe default.
    """
    db = Path(t3_db or T3_DB)
    if not db.exists():
        return {}
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            row = con.execute(
                "select r.status,"
                " json_extract(i.payload_json,'$.failure.class') as failure_class,"
                " json_extract(i.payload_json,'$.failure.message') as message,"
                " json_extract(i.payload_json,'$.retry.attempt') as attempt,"
                " json_extract(i.payload_json,'$.retry.maxAttempts') as max_attempts"
                " from orchestration_v2_projection_runs r"
                " left join orchestration_v2_projection_turn_items i"
                "   on i.run_id = r.run_id and i.type = 'error' and i.status = 'failed'"
                "  and json_extract(i.payload_json,'$.nodeId') = json_extract(r.payload_json,'$.rootNodeId')"
                " where r.thread_id = ? order by r.ordinal desc limit 1",
                (thread_id,),
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return {}
    if row is None:
        return {}
    message = str(row["message"] or "")
    failure_class = str(row["failure_class"] or "")
    lowered = message.lower()
    permanent = failure_class == "usage_limit" or any(marker in lowered for marker in PERMANENT_FAILURES)
    return {
        "status": str(row["status"] or ""),
        "class": failure_class,
        "message": message[:300],
        "attempt": row["attempt"],
        "max_attempts": row["max_attempts"],
        "permanent": permanent,
    }


def retry_settings(config: dict) -> dict:
    settings = dict(RETRY_DEFAULTS)
    settings.update(config.get("retry") or {})
    return settings


QUOTA_MARKERS = ("usage limit", "usage_limit", "usagelimit")


def is_quota_failure(failure: dict) -> bool:
    message = f"{failure.get('class') or ''} {failure.get('message') or ''}".lower()
    return any(marker in message for marker in QUOTA_MARKERS)


def schedule_quota_retry(store: TicketStore, ticket: dict, failure: dict, config: dict) -> str:
    """Block a quota failure with a time to try again, bounded like every other retry.

    T3 never reports a reset time (`resetAt` is empty for every measured error), so this is
    a bounded backoff, not a prediction: after `maxQuotaAttempts` windows the ticket waits
    for a person instead of hammering a quota that may take days to return.
    """
    settings = retry_settings(config)
    attempts = int(ticket.get("quota_attempts") or 0) + 1
    limit = max(1, int(settings["maxQuotaAttempts"]))
    message = (failure.get("message") or failure.get("class") or "usage limit")[:120]
    if attempts > limit:
        store.move(
            ticket["id"], "blocked",
            f"thread failed: {message} (quota retries {limit} exhausted)",
        )
        return f"{ticket['id']} → blocked (quota retries exhausted)"
    when = (
        datetime.now(timezone.utc)
        + timedelta(minutes=max(1, int(settings["quotaBackoffMinutes"])))
    ).isoformat()
    store.schedule_retry(ticket["id"], when, attempts)
    store.move(
        ticket["id"], "blocked",
        f"usage limit: {message} (retry {attempts}/{limit} at {when[:16]}Z)",
    )
    return f"{ticket['id']} → blocked (usage limit, retry {attempts}/{limit} at {when[:16]})"


def release_due_retries(store: TicketStore, config: dict, at: str | None = None) -> list[str]:
    """Put blocked tickets whose quota window has passed back into the queue."""
    moment = at or datetime.now(timezone.utc).isoformat()
    notes = []
    for ticket in store.due_retries(moment):
        store.clear_retry(ticket["id"])
        store.move(ticket["id"], "ready", f"retry after quota window ({ticket.get('quota_attempts') or 1})")
        notes.append(f"{ticket['id']} → ready (quota window passed)")
    return notes


def retry_or_block(store: TicketStore, ticket: dict, reason: str, *, counter: str,
                   limit: int, stage: str) -> str:
    """Give a failed ticket another turn while its budget lasts; then block it.

    Only failures that can plausibly succeed on a retry go through here (a T3 call that
    failed, a thread that died). A rejection from review, a missing model or a missing
    remote must not loop, and they never call this.
    """
    attempts = int(ticket.get(counter) or 0) + 1
    limit = max(1, int(limit))
    if counter == "dev_attempts":
        store.set_attempts(ticket["id"], dev=attempts)
    else:
        store.set_attempts(ticket["id"], test=attempts)
    if attempts >= limit:
        store.move(ticket["id"], "blocked", f"{stage}: {reason} ({attempts}/{limit} attempts)")
        return f"{ticket['id']}: {stage} failed ({attempts}/{limit}) → blocked"
    store.record_event(ticket["id"], "retry", f"{stage}: {reason} · attempt {attempts}/{limit}")
    store.move(ticket["id"], "ready", f"{stage}: {reason}; retry {attempts}/{limit}")
    return f"{ticket['id']}: {stage} failed, retry {attempts}/{limit} → ready"


def send_dev_text(store: TicketStore, ticket: dict, config: dict, text: str,
                  runner=subprocess.run) -> tuple[bool, str]:
    """Send into the ticket's dev thread and remember the run the thread was on.

    The remembered run is the resume anchor: `sync_threads()` refuses to move the ticket to
    `testing` until the thread has actually started a new run, so a failing test cannot be
    re-tested against the code that just failed.
    """
    dev = (ticket.get("thread_id") or "").strip()
    if not dev:
        return False, "no dev thread"
    data = thread_show(config, dev, messages=1, runner=runner)
    baseline = str((data.get("thread") or {}).get("latestRunId") or "")
    cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
    try:
        proc = runner([cli, "thread", "send", dev, "-", "--json"],
                      input=text, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"send failed: {type(exc).__name__}"
    if proc.returncode != 0:
        return False, f"send failed (rc={proc.returncode}): {(proc.stderr or proc.stdout or '')[:200]}"
    if baseline:
        store.set_dev_run(ticket["id"], baseline)
    store.record_event(ticket["id"], "continued", f"thread {dev}")
    return True, ""


# ---------------------------------------------------------------- dev stage


def _workspace_preflight(path: str) -> tuple[bool, str, str]:
    return workspace.preflight(path)


def _staged_workspace_paths(path: str) -> list[str]:
    try:
        return workspace.changed_paths(path)
    except workspace.WorkspaceError as exc:
        raise TicketError(str(exc)) from exc


def run_once(
    store: TicketStore,
    config: dict,
    t3_cli: str,
    dry_run: bool,
    worker: str = "watcher",
    runner=subprocess.run,
) -> str:
    ticket = store.next_ready()
    if ticket is None:
        return "no ticket is ready"
    gate = approval_gate(store, ticket)
    if gate:
        return gate
    prompt = build_prompt(ticket)
    try:
        selection = resolve_ticket(ticket, config)
    except CatalogError as exc:
        if not dry_run:
            # Head-of-line protection: an unselectable ticket must not be picked forever.
            store.move(ticket["id"], "blocked", f"model selection: {str(exc)[:180]}")
        raise TicketError(str(exc)) from exc
    source = selection["source"]
    if source == "ticket":
        label = "ticket choice"
    elif source.startswith("profile:"):
        label = f"preset {source.split(':', 1)[1]}"
    else:
        label = f"default {source.split(':', 1)[1]}"
    profile = {"name": label, "provider": selection["provider"], "model": selection["model"]}
    if dry_run:
        if ticket.get("thread_id"):
            return (
                f"[dry-run] {ticket['id']} · continue thread {ticket['thread_id']} "
                f"(profile {profile['name']})"
            )
        preview = [
            t3_cli, "thread", "start", project_path(ticket["project"]), "-",
            "--title", f"{ticket['id']} · {ticket['title'][:60]}", "--provider", profile["provider"],
            "--model", profile["model"], "--json",
        ]
        return (
            f"[dry-run] {ticket['id']} · profile {profile['name']} "
            f"({profile['provider']} / {profile['model']})\n"
            f"  {' '.join(preview[:5])} …\n"
            f"  prompt: {prompt.splitlines()[0][:70]}"
        )

    workspace_ok, workspace_reason, head_sha = _workspace_preflight(
        project_path(ticket["project"], (config.get("t3") or {}).get("dbPath"))
    )
    if not workspace_ok:
        if dry_run:
            return f"[dry-run] {ticket['id']} · {workspace_reason}"
        store.move(ticket["id"], "blocked", workspace_reason[:200])
        return f"{ticket['id']}: {workspace_reason} → blocked"

    store.claim(ticket["id"], worker, start_sha=head_sha)

    if ticket.get("thread_id"):
        # The ticket carries a thread: continue it, never start a second one.
        command = [t3_cli, "thread", "send", ticket["thread_id"], "-", "--json"]
        try:
            proc = runner(command, input=prompt, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TicketError(retry_or_block(
                store, ticket, f"thread send {type(exc).__name__}", counter="dev_attempts",
                limit=retry_settings(config)["maxThreadAttempts"], stage="continue",
            )) from exc
        if proc.returncode != 0:
            raise TicketError(retry_or_block(
                store, ticket, f"thread send rc={proc.returncode}", counter="dev_attempts",
                limit=retry_settings(config)["maxThreadAttempts"], stage="continue",
            ))
        store.reset_attempts(ticket["id"])
        store.record_event(ticket["id"], "continued", f"thread {ticket['thread_id']}")
        return f"{ticket['id']} → continuing thread {ticket['thread_id']} (profile {profile['name']})"

    command = [t3_cli, "thread", "start", project_path(ticket["project"]), "-",
               "--title", f"{ticket['id']} · {ticket['title'][:60]}",
               "--provider", profile["provider"], "--model", profile["model"], "--json"]
    try:
        proc = runner(command, input=prompt, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TicketError(retry_or_block(
            store, ticket, f"t3 {type(exc).__name__}", counter="dev_attempts",
            limit=retry_settings(config)["maxThreadAttempts"], stage="start",
        )) from exc
    if proc.returncode != 0:
        raise TicketError(retry_or_block(
            store, ticket, f"t3 rc={proc.returncode}", counter="dev_attempts",
            limit=retry_settings(config)["maxThreadAttempts"], stage="start",
        ))
    try:
        thread_id = json.loads(proc.stdout)["threadId"]
    except (json.JSONDecodeError, KeyError) as exc:
        raise TicketError(retry_or_block(
            store, ticket, "t3 output has no threadId", counter="dev_attempts",
            limit=retry_settings(config)["maxThreadAttempts"], stage="start",
        )) from exc
    store.reset_attempts(ticket["id"])
    store.attach_thread(ticket["id"], thread_id)
    return f"{ticket['id']} → thread {thread_id} (profile {profile['name']})"


# ---------------------------------------------------------------- release stage


def _git(args: list[str], cwd: str, timeout: int = 180) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def _slug(text: str, limit: int = 40) -> str:
    out = "".join(ch.lower() if ch.isalnum() else "-" for ch in text)
    while "--" in out:
        out = out.replace("--", "-")
    return out.strip("-")[:limit] or "ticket"


def compare_url(remote_url: str, base: str, branch: str) -> str:
    """Build a 'create PR' link from the remote URL, without gh or a token."""
    url = remote_url.strip()
    if url.startswith("git@"):  # git@github.com:owner/repo.git
        host, _, path = url[4:].partition(":")
        url = f"https://{host}/{path}"
    if url.endswith(".git"):
        url = url[:-4]
    if not url.startswith("http"):
        return ""
    return f"{url}/compare/{base}...{branch}?expand=1"


def _record_release_metrics(store: TicketStore, ticket_id: str) -> None:
    """Wall-clock and attempt counters derived from timestamps/columns; no invented cost."""
    ticket = store.get(ticket_id)
    stamp = ticket.get("claimed_at") or ticket.get("created_at") or ""
    wall = ""
    try:
        started = datetime.fromisoformat(stamp)
        wall = f"wall_seconds={max(0, int((datetime.now(timezone.utc) - started).total_seconds()))}"
    except (TypeError, ValueError):
        pass
    detail = " ".join(part for part in (
        wall,
        f"dev_attempts={int(ticket.get('dev_attempts') or 0)}",
        f"test_attempts={int(ticket.get('test_attempts') or 0)}",
        f"eval={ticket.get('eval_result') or 'none'}",
    ) if part)
    store.record_event(ticket_id, "metrics", detail)


def release(store: TicketStore, ticket: dict, config: dict, adapter=None,
            github_runner=subprocess.run) -> str:
    """Push the ticket's work on its own branch, then finish the ticket.

    Policy (human decision): pushes happen automatically, but never to the base
    branch. The branch name carries the ticket id so a reviewer can trace a push
    back to the ticket, and the report records the branch and compare URL.
    """
    ticket = store.get(ticket["id"])
    cfg = config.get("release") or {}
    if not cfg.get("enabled"):
        raise TicketError("release is disabled (release.enabled=false in config)")
    mode = cfg.get("mode", "branch")
    if mode != "branch":
        raise TicketError(f"release.mode '{mode}' is not supported yet (only 'branch')")
    proof = (ticket.get("proof") or "").strip()
    if not proof.startswith("[PASS]"):
        raise TicketError(
            f"{ticket['id']} has no passing test evidence — run the test first, or move it by hand"
        )
    verification_result = str(ticket.get("verify_result") or "").strip().upper()
    if verification_result in ("FAIL", "BLOCKED"):
        raise TicketError(
            f"{ticket['id']} verification result is {verification_result} — release refused"
        )
    path = project_path(ticket["project"])
    start_sha = str(ticket.get("start_sha") or "").strip()
    if start_sha:
        code, head = _git(["rev-parse", "HEAD"], path)
        if code != 0 or head.strip() != start_sha:
            raise TicketError(
                f"workspace HEAD moved since claim ({head.strip()[:12] or 'unknown'} != {start_sha[:12]}); "
                "refusing to attribute changes to this ticket"
            )
    remote = cfg.get("remote", "origin")
    code, _ = _git(["remote", "get-url", remote], path)
    if code != 0:
        raise TicketError(f"repository {path} has no remote '{remote}' — cannot push")

    code, status = _git(["status", "--porcelain"], path)
    if code != 0:
        raise TicketError(f"git status failed in {path}")
    if not status.strip():
        current = store.get(ticket["id"])
        if not current.get("change_recorded"):
            store.set_release_changes(ticket["id"], "", [], "")
        current = store.get(ticket["id"])
        if (policy.eval_required(store.changed_files(current), config)
                and str(current.get("eval_result") or "").strip().upper() != "PASS"):
            raise TicketError(
                f"{ticket['id']} has a skill/rule/feature-map change without a passing eval"
            )
        _record_release_metrics(store, ticket["id"])
        store.move(ticket["id"], "done", "release: nothing to push")
        return f"{ticket['id']}: no changes — ticket finished directly"

    branch = f"ticket/{ticket['id'].lower()}-{_slug(ticket['title'])}"
    code, current = _git(["rev-parse", "--abbrev-ref", "HEAD"], path)
    if current != branch:
        code, out = _git(["checkout", "-b", branch], path)
        if code != 0:
            code, out = _git(["checkout", branch], path)
            if code != 0:
                raise TicketError(f"cannot switch to branch {branch}: {out[:200]}")

    changed_paths = _staged_workspace_paths(path)
    if changed_paths:
        code, out = _git(["add", "-A", "--", *changed_paths], path)
        if code != 0:
            raise TicketError(f"staging failed: {out[:200]}")
    code, staged = _git(["diff", "--cached", "--name-status"], path)
    if code != 0:
        raise TicketError("cannot inspect the staged change set")
    staged_files = parse_name_status(staged)
    if (policy.eval_required(staged_files, config)
            and str(ticket.get("eval_result") or "").strip().upper() != "PASS"):
        raise TicketError(
            f"{ticket['id']} changes a skill/rule/prompt/feature map and has no passing eval; "
            "record it with tickets/cli.py eval-result"
        )
    message = f"feat({ticket['id'].lower()}): {ticket['title']}"
    code, out = _git(["commit", "-m", message], path)
    if code != 0 and "nothing to commit" not in out:
        raise TicketError(f"commit failed: {out[:200]}")

    code, out = _git(["push", "-u", remote, branch], path)
    if code != 0:
        raise TicketError(f"push failed: {out[:300]}")

    _, remote_url = _git(["remote", "get-url", remote], path)
    base = (config.get("release") or {}).get("baseBranch") or "main"
    link = compare_url(remote_url, base, branch)
    change_base = start_sha or base
    if start_sha:
        code, _ = _git(["merge-base", "--is-ancestor", start_sha, "HEAD"], path)
        if code != 0:
            raise TicketError("recorded start SHA is not an ancestor of the release commit")
    commit_sha, files, stat = git_change_set(path, "HEAD", change_base)
    if commit_sha:
        store.set_release_changes(ticket["id"], commit_sha, files, stat)
    body_path = store.write_pr_body(ticket["id"], branch, remote_url, compare_url=link)
    store.set_branch(ticket["id"], branch, pr_url=link)
    pr_cfg = (config.get("release") or {}).get("pullRequest") or {}
    auto_cfg = (config.get("release") or {}).get("autoMerge") or {}
    pr_enabled = bool(pr_cfg.get("enabled", False))
    auto_enabled = bool(auto_cfg.get("enabled", False))
    adapter = adapter or GhAdapter(runner=github_runner)
    if pr_enabled:
        try:
            created = adapter.create_pull_request(
                path, branch, base, f"{ticket['id']} · {ticket['title']}",
                body_path,
            )
        except GitHubError as exc:
            raise TicketError(f"pull request failed: {str(exc)[:240]}") from exc
        store.set_pull_request(ticket["id"], created["url"], created.get("number") or 0)
    ticket = store.get(ticket["id"])
    if auto_enabled:
        decision = policy.auto_merge_decision(
            ticket, store.changed_files(ticket), config, store.events(ticket["id"]),
        )
        if not pr_enabled:
            store.set_auto_merge(ticket["id"], "skipped", "pullRequest.enabled is false")
        elif decision.allowed:
            reference = ticket.get("pull_request_number") or ticket.get("pull_request_url")
            try:
                adapter.enable_auto_merge(
                    path, reference, method=(auto_cfg.get("method") or "squash"),
                )
            except GitHubError as exc:
                raise TicketError(f"auto-merge request failed: {str(exc)[:240]}") from exc
            store.set_auto_merge(ticket["id"], "requested",
                                 "GitHub auto-merge requested after required checks")
        else:
            store.set_auto_merge(ticket["id"], "skipped", "; ".join(decision.reasons)[:1000])
    _record_release_metrics(store, ticket["id"])
    store.move(ticket["id"], "done", f"release: pushed {branch} to {remote}")
    suffix = f" · PR: {link}" if link else ""
    if ticket.get("pull_request_url"):
        suffix += f" · PR URL: {ticket['pull_request_url']}"
    if body_path:
        suffix += f" · body: {body_path}"
    return f"{ticket['id']}: pushed branch {branch} to {remote}{suffix}"


# ---------------------------------------------------- merge / deploy stage


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _merge_timeout_exceeded(started: str, timeout_minutes: int, now: datetime | None = None) -> bool:
    if not started:
        return False
    try:
        stamp = datetime.fromisoformat(started)
    except (TypeError, ValueError):
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return (current - stamp).total_seconds() > max(1, int(timeout_minutes)) * 60


def poll_merges(store: TicketStore, config: dict, adapter, *, runner=subprocess.run,
                now_fn=None) -> list[str]:
    """Observe open PRs owned by done tickets and persist the observed merge state.

    GitHub's own merge is the only source of truth: a requested auto-merge is never
    treated as merged. Failed/conflicting PRs stay `done` and send bounded feedback to
    the dev thread; observation failures retry up to mergePoll.maxErrors.
    """
    settings = github_merge.merge_poll_settings(config)
    if not settings["enabled"]:
        return []
    notes: list[str] = []
    now = now_fn() if now_fn is not None else datetime.now(timezone.utc)
    stamp = now.isoformat()
    for ticket in store.list("done"):
        if not str(ticket.get("pull_request_url") or "").strip():
            continue
        if str(ticket.get("merge_state") or "") not in ("", "pending"):
            continue
        ticket_id = ticket["id"]
        reference = ticket.get("pull_request_number") or ticket.get("pull_request_url")
        started = str(ticket.get("merge_poll_started_at") or "") or stamp
        attempts = int(ticket.get("merge_poll_attempts") or 0)
        errors = int(ticket.get("merge_poll_errors") or 0)
        if (attempts >= settings["maxAttempts"]
                or _merge_timeout_exceeded(started, settings["timeoutMinutes"], now)):
            detail = f"merge polling stopped after {attempts} attempts"
            store.record_merge_observation(
                ticket_id, state="blocked", detail=detail, attempts=attempts,
                started_at=started, checked_at=stamp, errors=errors,
            )
            notes.append(f"{ticket_id}: merge blocked ({detail})")
            continue
        attempts += 1
        try:
            observation = adapter.view_pull_request(project_path(ticket["project"]), reference)
        except (GitHubError, OSError) as exc:
            detail = f"merge observation failed: {strip_control(str(exc))[:400]}"
            errors += 1
            if (errors >= settings["maxErrors"] or attempts >= settings["maxAttempts"]
                    or _merge_timeout_exceeded(started, settings["timeoutMinutes"], now)):
                store.record_merge_observation(
                    ticket_id, state="blocked", detail=detail, attempts=attempts,
                    started_at=started, checked_at=stamp, errors=errors,
                )
                notes.append(f"{ticket_id}: merge blocked ({detail[:120]})")
            else:
                store.record_merge_observation(
                    ticket_id, state="pending", detail=detail, attempts=attempts,
                    started_at=started, checked_at=stamp, errors=errors,
                )
                notes.append(f"{ticket_id}: merge observation error {errors}/{settings['maxErrors']}")
            continue
        state, detail, checks = github_merge.classify_observation(observation)
        summary = github_merge.checks_summary(checks)
        if state == "pending" and (
            attempts >= settings["maxAttempts"]
            or _merge_timeout_exceeded(started, settings["timeoutMinutes"], now)
        ):
            state = "blocked"
            detail = f"merge polling timed out after {attempts} attempts: {detail}"
        if state == "pending":
            store.record_merge_observation(
                ticket_id, state="pending", detail=detail, checks=summary, attempts=attempts,
                started_at=started, checked_at=stamp, errors=0,
            )
            notes.append(f"{ticket_id}: merge pending ({detail[:120]})")
            continue
        if state == "merged":
            merge_commit = str(observation.get("merge_commit") or "")
            merged_at = str(observation.get("merged_at") or "") or stamp
            if not merge_commit:
                detail = f"{detail}; GitHub reported no merge commit"
            store.record_merge_observation(
                ticket_id, state="merged", detail=detail, checks=summary,
                merged_at=merged_at, merge_commit=merge_commit, attempts=attempts,
                started_at=started, checked_at=stamp, errors=0,
            )
            notes.append(f"{ticket_id}: merged {merge_commit[:12] or '(no commit reported)'}")
            continue
        if state in ("checks_failed", "conflict"):
            current = store.get(ticket_id)
            sent, note = send_dev_text(
                store, current, config,
                github_merge.feedback_message(current, observation, state, detail, checks),
                runner=runner,
            )
            feedback = "dev feedback sent" if sent else f"dev feedback not sent ({strip_control(note)[:120]})"
            detail = f"{detail}; {feedback}"
        store.record_merge_observation(
            ticket_id, state=state, detail=detail, checks=summary, attempts=attempts,
            started_at=started, checked_at=stamp, errors=0,
        )
        notes.append(f"{ticket_id}: merge {state} ({detail[:120]})")
    return notes


def process_deployments(store: TicketStore, config: dict, *, runner=subprocess.run,
                        now_fn=None) -> list[str]:
    """Run opt-in post-merge deploy once for each observed merge."""
    if not bool((config.get("deploy") or {}).get("enabled", False)):
        return []
    notes: list[str] = []
    for ticket in store.list("done"):
        if str(ticket.get("merge_state") or "") != "merged":
            continue
        state = str(ticket.get("deploy_state") or "")
        if state in ("deployed", "failed", "rolled_back", "blocked"):
            continue
        ticket_id = ticket["id"]
        stamp = (now_fn() if now_fn is not None else datetime.now(timezone.utc)).isoformat()
        if state == "running":
            detail = "deploy was interrupted while running; not retried automatically"
            store.record_deploy_state(
                ticket_id, state="failed", detail=detail, finished_at=stamp, exit_code=-1,
            )
            notes.append(f"{ticket_id}: deploy failed ({detail})")
            continue
        decision = prod_release.deploy_decision(
            ticket, store.changed_files(ticket), config, store.events(ticket_id),
        )
        attempts = int(ticket.get("deploy_attempts") or 0) + 1
        started = stamp
        merge_commit = str(ticket.get("merge_commit") or "")
        if not decision.allowed:
            detail = "; ".join(decision.reasons)[:1000]
            store.record_deploy_state(
                ticket_id, state="blocked", detail=detail,
                command="", output="", commit=merge_commit,
                started_at=started, finished_at=stamp, exit_code=-1, attempts=attempts,
            )
            notes.append(f"{ticket_id}: deploy blocked ({detail[:120]})")
            continue
        try:
            path = project_path(ticket["project"])
        except TicketError as exc:
            detail = f"project path unavailable: {strip_control(str(exc))[:400]}"
            store.record_deploy_state(
                ticket_id, state="blocked", detail=detail,
                command="", output="", commit=merge_commit,
                started_at=started, finished_at=stamp, exit_code=-1, attempts=attempts,
            )
            notes.append(f"{ticket_id}: deploy blocked ({detail[:120]})")
            continue
        store.record_deploy_state(
            ticket_id, state="running", detail="deploy running",
            command=decision.command, output="", commit=merge_commit,
            started_at=started, finished_at="", exit_code=-1, attempts=attempts,
        )
        result = prod_release.execute_deploy(decision, path, runner=runner)
        finished = (now_fn() if now_fn is not None else datetime.now(timezone.utc)).isoformat()
        store.record_deploy_state(
            ticket_id, state=result.state, detail=result.detail,
            command=decision.command, output=result.output,
            commit=str(ticket.get("merge_commit") or ""), started_at=started,
            finished_at=finished, exit_code=result.exit_code, attempts=attempts,
        )
        notes.append(f"{ticket_id}: deploy {result.state} ({result.detail[:120]})")
    return notes


# -------------------------------------------------------- verification stage

VERIFICATION_DEFAULTS = {
    "enabled": True,
    "profile": "",
    "maxAttempts": 2,
    "timeoutMinutes": 20,
    "maxDiffBytes": 60000,
    "maxInfraAttempts": 2,
}
VERDICT_RE = re.compile(r"^VERDICT:\s*(ACCEPT|REJECT)$", re.IGNORECASE)
VERDICT_TOKEN = re.compile(r"^[*_`\s]*VERDICT:\s*(ACCEPT|REJECT)[*_`\s]*[.!]?$", re.IGNORECASE)
LIST_MARKER = re.compile(r"^(?:[-*+]>?\s+|\d+[.)]\s+)")


def verification_settings(config: dict) -> dict:
    settings = dict(VERIFICATION_DEFAULTS)
    settings.update(config.get("verification") or {})
    return settings


def _untracked_digest(target: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        if target.is_symlink():
            digest.update(os.readlink(target).encode("utf-8", "surrogateescape"))
        elif target.is_file():
            with target.open("rb") as handle:
                for chunk in iter(lambda: handle.read(65536), b""):
                    digest.update(chunk)
        else:
            digest.update(b"<non-file>")
        return digest.hexdigest()
    except OSError:
        return None


def project_fingerprint(path: str) -> str:
    """Identity of the reviewed tree: HEAD, status, tracked diff and untracked content.

    Verification runs in the project folder, so the reviewer and host gate must anchor to
    the exact content the release stage will commit. Any git failure or unreadable untracked
    file returns "", which fails closed in the review/host gate instead of a stable fake hash.
    """
    code, head = _git(["rev-parse", "HEAD"], path)
    code_status, status = _git(["status", "--porcelain=v1", "-uall"], path)
    code_diff, diff = _git(["diff", "--binary", "HEAD"], path)
    code_untracked, untracked = _git(["ls-files", "--others", "--exclude-standard"], path)
    if any(code != 0 for code in (code, code_status, code_diff, code_untracked)):
        return ""
    entries: list[str] = []
    for relative in sorted(line for line in untracked.splitlines() if line):
        digest = _untracked_digest(Path(path) / relative)
        if digest is None:
            return ""
        entries.append(f"{relative}\0{digest}")
    payload = "\n".join((
        head, status, diff, "\n".join(entries),
    ))
    return hashlib.sha256(payload.encode()).hexdigest()


def _capped(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… truncated ({len(text) - limit} more characters)"


def build_verifier_prompt(ticket: dict, status: str, diff: str, max_diff: int) -> str:
    """Everything the reviewer needs, and nothing a model had to summarise first."""
    parts = [
        f"You are reviewing another agent's work on ticket {ticket['id']}. You are the reviewer:",
        "do not edit files and do not run commands that write. Judge the change, not the author.",
        "",
        f"Title: {ticket['title']}",
        "",
        "Ticket context:",
        ticket["body"] or "(none given)",
    ]
    if ticket["test_cmd"]:
        parts += ["", f"Test command: {ticket['test_cmd']}"]
    if ticket.get("proof"):
        parts += ["", "Recorded test result, produced by the host after the agent finished:", ticket["proof"]]
    else:
        parts += ["", "Recorded test result: none"]
    parts += [
        "",
        "Working tree, `git status --porcelain=v1 -uall`:",
        status.strip() or "(clean)",
        "",
        "Diff against HEAD, `git diff HEAD`:",
        _capped(diff, int(max_diff)) or "(empty)",
        "",
        "Before reviewing, check which skills are available to you, read the relevant skill file,",
        "and use only installed skills that fit the project and the change; name them or say none fits.",
        "Use project files and official documentation for external facts; do not invent commands or links.",
        "Decide whether this change satisfies the ticket and its recorded test evidence.",
        "Give concise findings with file:line when something is wrong.",
        "End your reply with exactly one line, nothing after it:",
        "VERDICT: ACCEPT",
        "or",
        "VERDICT: REJECT",
    ]
    return "\n".join(parts).strip()


def parse_verdict(text: str) -> tuple[str, str]:
    """The verdict is the last line that *is* the token; everything else is findings.

    Models decorate: `**VERDICT: ACCEPT**`, a list marker, a trailing period, or a house-style
    line appended after the verdict (measured on real threads: 17 % emphasis, 3 % a trailing
    `Skills:` line). Stripping those is not the same as guessing: a line still has to consist
    of the token and nothing else, and two contradicting verdict lines are refused.
    """
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    tokens: list[tuple[int, str]] = []
    for position, line in enumerate(lines):
        bare = LIST_MARKER.sub("", line).strip()
        match = VERDICT_TOKEN.match(bare)
        if match:
            tokens.append((position, match.group(1).upper()))
    if not tokens:
        return "", ""
    if len({verdict for _, verdict in tokens}) > 1:
        return "", ""  # contradictory: refuse rather than pick one
    position, verdict = tokens[-1]
    # Findings are what the reviewer wrote before the token; a house-style line after it
    # (`Skills: …`) is not part of the verdict.
    findings = "\n".join(lines[:position]).strip()
    return verdict, findings


def thread_show(config: dict, thread_id: str, messages: int = 5, runner=subprocess.run) -> dict:
    runner = runner or subprocess.run
    cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
    try:
        proc = runner(
            [cli, "thread", "show", thread_id, "--json", "--messages", str(messages)],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}


def thread_alive(config: dict, thread_id: str, runner=None) -> bool | None:
    """True when T3 still has the thread, False when it is gone, None when unknown.

    Deleting a thread in T3 does not touch this repository, so the watcher has to notice:
    a ticket pointing at a deleted thread used to wait until its budget ran out. The CLI
    says "no longer available" (measured), and only that answer counts as gone.
    """
    runner = runner or subprocess.run
    cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
    try:
        proc = runner(
            [cli, "thread", "show", thread_id, "--json", "--messages", "1"],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode == 0:
        return True
    message = ((proc.stderr or "") + (proc.stdout or "")).lower()
    if "no longer available" in message or "not found" in message or "does not exist" in message:
        return False
    return None


def verifier_reply(data: dict, run_id: str = "") -> str:
    """The last assistant message of the verified run, not merely the last message.

    A thread can hold several runs, and one run several assistant messages. `thread show`
    gives each message its `role` and `runId`, so the reply that counts is chosen by run,
    never by position alone.
    """
    items = data.get("messages") or data.get("items") or []
    candidates = [
        item for item in items
        if (item.get("role") or "").lower() == "assistant" and (item.get("text") or "").strip()
    ]
    if run_id:
        matched = [item for item in candidates if str(item.get("runId") or "") == run_id]
        if matched:
            candidates = matched
        else:
            candidates = []  # no message of the verified run: nothing to judge
    for item in reversed(candidates):
        return (item.get("text") or "").strip()
    return ""


def _verify_timed_out(ticket: dict, minutes: int) -> bool:
    stamp = ticket.get("verify_started_at") or ""
    if not stamp:
        return False
    try:
        started = datetime.fromisoformat(stamp)
    except ValueError:
        return False
    return (datetime.now(timezone.utc) - started).total_seconds() > max(1, int(minutes)) * 60


def start_verification(store: TicketStore, ticket: dict, config: dict, t3_cli: str, settings: dict,
                       runner=subprocess.run) -> str:
    # The owner's default is a reviewer that is a fresh context but the same harness and
    # model; `verification.profile` can name another preset when that changes.
    if settings.get("profile"):
        selection = resolve_profile(config, settings["profile"])
    elif ticket.get("provider") and ticket.get("model"):
        try:
            selection = resolve_ticket(ticket, config)  # validate an explicit pair
        except CatalogError as exc:
            raise TicketError(str(exc)) from exc
    else:
        selection = resolve_profile(config, ticket.get("model_profile"))
    path = project_path(ticket["project"])
    _, status = _git(["status", "--porcelain=v1", "-uall"], path)
    _, diff = _git(["diff", "HEAD"], path)
    prompt = build_verifier_prompt(ticket, status, diff, settings["maxDiffBytes"])
    baseline = project_fingerprint(path)
    command = [
        t3_cli, "thread", "start", path, "-",
        "--title", f"{ticket['id']} · review · {ticket['title'][:50]}",
        "--provider", selection["provider"], "--model", selection["model"], "--json",
    ]
    try:
        proc = runner(command, input=prompt, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        store.move(ticket["id"], "blocked", f"review start failed: {type(exc).__name__}")
        raise TicketError(f"failed to start the reviewer: {exc}") from exc
    if proc.returncode != 0:
        store.move(ticket["id"], "blocked", f"review start rc={proc.returncode}")
        raise TicketError(
            f"reviewer start failed (rc={proc.returncode}): {(proc.stderr or proc.stdout or '')[:300]}"
        )
    try:
        payload = json.loads(proc.stdout)
        thread_id = payload["threadId"]
    except (json.JSONDecodeError, KeyError) as exc:
        store.move(ticket["id"], "blocked", "review start output is not JSON")
        raise TicketError(f"reviewer output has no threadId: {(proc.stdout or '')[:200]}") from exc
    updated = store.attach_verifier(
        ticket["id"], thread_id, str(payload.get("runId") or ""),
        selection["provider"], selection["model"], baseline,
    )
    return (
        f"{ticket['id']}: review started (attempt {updated['verify_attempt']}, "
        f"{selection['provider']}/{selection['model']})"
    )


def _review_infra_failure(store: TicketStore, ticket: dict, config: dict, thread_id: str,
                          status: str, detail: str, settings: dict) -> str:
    """Bounded retry for reviewer transport failure, then block with the real cause."""
    failure = thread_failure(thread_id, (config.get("t3") or {}).get("dbPath"))
    if failure and (failure.get("class") or failure.get("message")):
        detail = f"{failure.get('class') or status}: {failure.get('message') or status}"
    detail = strip_control(detail)[:300] or status
    attempts = int(ticket.get("verify_infra_attempts") or 0) + 1
    store.set_verify_infra_attempts(ticket["id"], attempts)
    max_infra = max(0, int(settings.get("maxInfraAttempts", 2) or 0))
    max_attempts = max(1, int(settings.get("maxAttempts", 2) or 2))
    attempt = int(ticket.get("verify_attempt") or 0)
    permanent = bool(failure.get("permanent"))
    if not permanent and attempts < max_infra and attempt < max_attempts:
        store.record_verdict(ticket["id"], "FAILED", detail)
        store.clear_verifier(ticket["id"])
        return (
            f"{ticket['id']}: reviewer infrastructure failure, retry "
            f"{attempts}/{max_infra} ({detail[:100]})"
        )
    store.record_verdict(ticket["id"], "FAILED", detail)
    store.move(
        ticket["id"], "blocked",
        f"review: reviewer infrastructure failure ({attempts}/{max_infra}): {detail[:140]}",
    )
    return f"{ticket['id']}: reviewer infrastructure failure → blocked ({detail[:100]})"


def verification_step(store: TicketStore, ticket: dict, config: dict, t3_cli: str,
                      runner=subprocess.run) -> str | None:
    """Advance review. Returns a message when it handled the ticket, None when release may run."""
    settings = verification_settings(config)
    if not settings["enabled"]:
        return None
    ticket_id = ticket["id"]
    thread_id = (ticket.get("verify_thread_id") or "").strip()
    attempt = int(ticket.get("verify_attempt") or 0)
    max_attempts = max(1, int(settings["maxAttempts"]))

    if not thread_id:
        if attempt >= max_attempts:
            store.move(ticket_id, "blocked", f"review: {attempt} attempts used, no verdict")
            return f"{ticket_id}: review attempts exhausted → blocked"
        return start_verification(store, ticket, config, t3_cli, settings, runner=runner)

    if _verify_timed_out(ticket, int(settings["timeoutMinutes"])):
        return _review_infra_failure(
            store, ticket, config, thread_id, "timeout",
            f"no verdict within {settings['timeoutMinutes']} minutes", settings,
        )

    # One `thread show` answers status, run anchors and text, so the three cannot disagree.
    data = thread_show(config, thread_id, messages=10, runner=runner)
    anchor = data.get("thread") or {}
    status = str(anchor.get("status") or "")
    if not status:
        if thread_alive(config, thread_id, runner=runner) is False:
            store.record_verdict(ticket_id, "FAILED", "the review thread was deleted in T3")
            store.move(ticket_id, "blocked", "review: the reviewer thread no longer exists in T3")
            return f"{ticket_id}: reviewer thread deleted → blocked"
        return f"{ticket_id}: waiting for the reviewer (thread not readable yet)"
    if status in ("preparing", "queued", "starting", "running"):
        return f"{ticket_id}: waiting for the reviewer ({status})"
    if status == "waiting":
        store.record_verdict(ticket_id, "FAILED", "the reviewer asked a question and needs an answer in T3")
        store.move(ticket_id, "blocked", "review: reviewer is waiting for an answer")
        return f"{ticket_id}: reviewer needs input → blocked"
    if status in ("failed", "cancelled", "interrupted", "rolled_back"):
        return _review_infra_failure(
            store, ticket, config, thread_id, status, f"review thread status: {status}", settings,
        )
    if status not in ("completed", "idle"):
        # A status this code has never seen fails closed with its own note, instead of
        # falling through to "no verdict line".
        store.record_verdict(ticket_id, "FAILED", f"unexpected review thread status: {status}")
        store.move(ticket_id, "blocked", f"review: unexpected reviewer status {status}")
        return f"{ticket_id}: unexpected reviewer status {status} → blocked"

    run_id = str(ticket.get("verify_run_id") or "")
    latest_run = str(anchor.get("latestRunId") or "")
    run_count = anchor.get("runCount")
    if run_id and latest_run and latest_run != run_id:
        store.record_verdict(
            ticket_id, "FAILED", f"the verdict belongs to run {run_id}, not {latest_run}"
        )
        store.move(ticket_id, "blocked", "review: reviewer moved past the verified run")
        return f"{ticket_id}: stale review run → blocked"
    if not run_id and latest_run:
        store.attach_verify_run(ticket_id, latest_run)  # the launch reported no run id
        run_id = latest_run
    if isinstance(run_count, int) and run_count > 1:
        store.record_verdict(
            ticket_id, "FAILED", f"the reviewer thread ran {run_count} times; the review is not fresh"
        )
        store.move(ticket_id, "blocked", "review: reviewer had more than one run")
        return f"{ticket_id}: reviewer had {run_count} runs → blocked"

    path = project_path(ticket["project"])
    if ticket.get("verify_baseline") and project_fingerprint(path) != ticket["verify_baseline"]:
        store.record_verdict(ticket_id, "FAILED", "the project changed while the reviewer was reading it")
        store.move(ticket_id, "blocked", "review: project changed during verification")
        return f"{ticket_id}: project changed during review → blocked"

    verdict, findings = parse_verdict(verifier_reply(data, run_id))
    if verdict == "ACCEPT":
        store.record_verdict(ticket_id, "ACCEPT", findings)
        return None  # release may proceed; it is still the only path to `done`
    if verdict == "REJECT":
        store.record_verdict(ticket_id, "REJECT", findings or "no findings given")
        dev_thread = (ticket.get("thread_id") or "").strip()
        if attempt < max_attempts and dev_thread:
            message = (
                f"Your work on {ticket_id} was rejected by an independent review "
                f"(attempt {attempt}/{max_attempts}).\n\n{findings or '(no findings given)'}\n\n"
                "Address the findings in this thread."
            )
            sent, note = send_dev_text(store, ticket, config, message, runner=runner)
            if not sent:
                store.move(ticket_id, "blocked", f"review rejected; findings could not be sent: {note}")
                return f"{ticket_id}: findings could not be sent → blocked"
            store.clear_verifier(ticket_id)
            store.move(
                ticket_id, "in-progress",
                f"review rejected (attempt {attempt}/{max_attempts}): {(findings or 'no findings')[:160]}",
            )
            return f"{ticket_id}: rejected → in-progress with findings"
        store.move(
            ticket_id, "blocked",
            f"review rejected ({attempt}/{max_attempts}): {(findings or 'no findings')[:160]}",
        )
        return f"{ticket_id}: rejected → blocked"
    store.record_verdict(ticket_id, "FAILED", "the reviewer did not end with a VERDICT line")
    store.move(ticket_id, "blocked", "review: no verdict line in the reply")
    return f"{ticket_id}: no verdict → blocked"


def _has_host_pass(ticket: dict) -> bool:
    baseline = str(ticket.get("verify_baseline") or "").strip()
    return bool(
        baseline
        and str(ticket.get("verify_result") or "").strip().upper() == "PASS"
        and str(ticket.get("verify_result_source") or "").strip().lower() == "host"
        and str(ticket.get("verify_result_baseline") or "").strip() == baseline
        and str(ticket.get("verify_verdict") or "").strip().upper() == "ACCEPT"
        and str(ticket.get("verify_run_id") or "").strip()
    )


def host_verification_gate(store: TicketStore, ticket: dict, config: dict,
                           runner=subprocess.run) -> str | None:
    """Run one host verification pass after reviewer ACCEPT, before release.

    Returns None only when an anchored host PASS is recorded and the reviewed tree still
    matches; otherwise returns a message and leaves the ticket blocked or bounced to dev.
    """
    settings = verification_settings(config)
    if not settings["enabled"]:
        return None
    ticket = store.get(ticket["id"])
    baseline = str(ticket.get("verify_baseline") or "").strip()
    if _has_host_pass(ticket):
        try:
            current = project_fingerprint(project_path(ticket["project"]))
        except TicketError:
            current = ""
        if current == baseline:
            return None
    verdict = str(ticket.get("verify_verdict") or "").strip().upper()
    run_id = str(ticket.get("verify_run_id") or "").strip()
    if verdict != "ACCEPT" or not run_id:
        command, _ = verify_gate.command_eligibility(ticket)
        outcome = verify_gate.HostVerification(
            "BLOCKED",
            "reviewer ACCEPT anchored to a run and reviewed tree is required for host verification",
            command, -1, -1, "", baseline,
        )
    else:
        try:
            path = project_path(ticket["project"])
        except TicketError as exc:
            command, _ = verify_gate.command_eligibility(ticket)
            outcome = verify_gate.HostVerification(
                "BLOCKED", f"verification could not resolve project path: {str(exc)[:160]}",
                command, -1, -1, "", baseline,
            )
        else:
            outcome = verify_gate.host_verify(
                ticket, path, project_fingerprint, runner=runner, timeout=TEST_TIMEOUT,
            )
    store.record_host_verification(
        ticket["id"], outcome.result, detail=outcome.detail, baseline=outcome.baseline,
        command=outcome.command, exit_code=outcome.exit_code,
        duration_ms=outcome.duration_ms, output=outcome.output,
    )
    if outcome.result == "PASS":
        return None
    if outcome.result == "BLOCKED":
        reason = f"host verification BLOCKED: {outcome.detail}"
        store.move(ticket["id"], "blocked", reason)
        return f"{ticket['id']}: {reason[:180]} → blocked"

    retry = retry_settings(config)
    limit = max(1, int(retry["maxTestAttempts"]))
    attempts = int(ticket.get("verify_gate_attempts") or 0) + 1
    store.set_attempts(ticket["id"], verify_gate=attempts)
    if attempts >= limit:
        reason = f"host verification failed ({attempts}/{limit} attempts); see evidence"
        store.move(ticket["id"], "blocked", reason)
        return f"{ticket['id']}: host verification failed ({attempts}/{limit}) → blocked"
    output = outcome.output or "(no output)"
    message = (
        f"Your work on {ticket['id']} failed host verification ({outcome.detail}, attempt {attempts}/{limit})."
        f"\n\n{output[:3000]}\n\n"
        "Fix the cause in this thread; after it finishes the host test, review and verification run again."
    )
    sent, note = send_dev_text(store, ticket, config, message, runner=runner)
    if not sent:
        store.move(
            ticket["id"], "blocked",
            f"host verification failed; findings could not be sent: {note}",
        )
        return f"{ticket['id']}: host verification failed, could not reach the dev thread → blocked"
    store.clear_verifier(ticket["id"])
    store.move(
        ticket["id"], "in-progress",
        f"host verification failed; findings sent, retry {attempts}/{limit}",
    )
    return f"{ticket['id']}: host verification failed, findings sent → in-progress ({attempts}/{limit})"


# ---------------------------------------------------------------- test stage

TEST_COMMAND_LINE = re.compile(r"(?im)^\s*TEST COMMAND:\s*(.+?)\s*$")


def parse_test_command(text: str) -> str:
    """Take only the explicit command line, never free-form prose or a code fence."""
    matches = TEST_COMMAND_LINE.findall(text or "")
    if not matches:
        return ""
    command = matches[-1].strip().strip("`").strip()
    return command if command and "\n" not in command else ""


def discover_test_command(store: TicketStore, ticket: dict, config: dict,
                          runner=subprocess.run) -> str:
    """Ask the dev thread for one repeatable command, then let the host run it.

    The model may add tests and iterate inside the thread. The host never trusts its claim:
    the reported command is run by `run_test()` and its exit code is still the proof.
    """
    thread_id = (ticket.get("thread_id") or "").strip()
    if not thread_id:
        store.move(ticket["id"], "blocked", "test discovery: ticket has no dev thread")
        return f"{ticket['id']}: no dev thread for automatic test discovery → blocked"

    state = int(ticket.get("test_discovery") or 0)
    if state >= 2:
        state = 0
        store.set_test_discovery(ticket["id"], 0)
    if state == 0:
        prompt = "\n".join([
            f"The host needs a repeatable test command for ticket {ticket['id']}.",
            "",
            f"Title: {ticket['title']}",
            ticket.get("body") or "(no further context)",
            "",
            "Inspect this repository and the work already done. Add or update tests when they are",
            "missing, and run them yourself until the important behavior is covered. Then choose",
            "one shell command that re-runs those tests in this project folder.",
            "",
            "End your reply with exactly this line, with nothing after it:",
            "TEST COMMAND: <one command, no line break>",
            "",
            "The host will run that command independently and use its exit code. Do not claim a",
            "pass or write the result here.",
            "",
            "Before planning, check the available skills, read the relevant skill file, and use only",
            "installed skills that fit; name them, or say that none fits. Use project files and official",
            "documentation for external facts; do not invent commands or links.",
        ])
        sent, note = send_dev_text(store, ticket, config, prompt, runner=runner)
        if not sent:
            store.move(ticket["id"], "blocked", f"test discovery: {note}")
            return f"{ticket['id']}: test discovery could not reach the dev thread → blocked"
        store.set_test_discovery(ticket["id"], 1)
        return f"{ticket['id']}: asked the dev thread for a test command"

    try:
        waited = (datetime.now(timezone.utc) - datetime.fromisoformat(ticket.get("updated_at") or "")).total_seconds() / 60
    except ValueError:
        waited = 0
    limit = int((config.get("limits") or {}).get("maxTestDiscoveryMinutes", 30) or 0)
    if limit > 0 and waited > limit:
        store.move(ticket["id"], "blocked", f"test discovery: no command after {waited:.0f} min")
        return f"{ticket['id']}: test discovery timed out → blocked"

    data = thread_show(config, thread_id, messages=8, runner=runner)
    thread = data.get("thread") or {}
    status = str(thread.get("status") or "").lower()
    latest_run = str(thread.get("latestRunId") or "")
    baseline = str(ticket.get("dev_run_id") or "")
    if status in ("running", "queued", "preparing", "starting") or (baseline and latest_run == baseline):
        return f"{ticket['id']}: waiting for the dev thread to finish test discovery"
    reply = verifier_reply(data)
    command = parse_test_command(reply)
    if not command:
        store.move(ticket["id"], "blocked", "test discovery: no TEST COMMAND line in the reply")
        return f"{ticket['id']}: no TEST COMMAND line → blocked"
    store.set_test_discovery(ticket["id"], 2, command)
    return f"{ticket['id']}: test command selected; the host will run it next"


def run_test(store: TicketStore, ticket: dict, config: dict | None = None,
             runner=subprocess.run) -> str:
    """Run the ticket's test command and turn the exit code into a status move.

    A failing test is not a dead end: the tail goes back into the dev thread and the ticket
    returns to `in-progress`, bounded by `retry.maxTestAttempts`. An empty test command starts
    automatic discovery: the dev thread returns one TEST COMMAND line and the host runs it.
    """
    config = config or {}
    settings = retry_settings(config)
    limit = max(1, int(settings["maxTestAttempts"]))
    command = (ticket.get("test_cmd") or "").strip()
    if not command:
        return discover_test_command(store, ticket, config, runner=runner)

    def fail(reason: str, output: str) -> str:
        attempts = int(ticket.get("test_attempts") or 0) + 1
        store.set_attempts(ticket["id"], test=attempts)
        if attempts >= limit:
            store.move(ticket["id"], "blocked", f"{reason} ({attempts}/{limit} attempts); see proof")
            return f"{ticket['id']}: {reason} ({attempts}/{limit}) → blocked"
        message = (
            f"Your work on {ticket['id']} failed its test ({reason}, attempt {attempts}/{limit}).\n\n"
            f"{output[:3000] or '(no output)'}\n\n"
            "Fix the cause in this thread; the test runs again when it finishes."
        )
        sent, note = send_dev_text(store, ticket, config, message, runner=runner)
        if not sent:
            store.move(ticket["id"], "blocked", f"{reason}; findings could not be sent: {note}")
            return f"{ticket['id']}: {reason}, could not reach the dev thread → blocked"
        store.move(ticket["id"], "in-progress", f"{reason}; findings sent, retry {attempts}/{limit}")
        return f"{ticket['id']}: {reason}, findings sent → in-progress ({attempts}/{limit})"

    cwd = project_path(ticket["project"])
    try:
        proc = runner(
            command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=TEST_TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        output = f"{type(exc).__name__}: {exc}"
        store.attach_proof(ticket["id"], False, output)
        return fail(f"test {type(exc).__name__}", output)

    output = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    tail = "\n".join(output.splitlines()[-40:])
    ok = proc.returncode == 0
    store.attach_proof(ticket["id"], ok, tail or "(no output)")
    if ok:
        store.reset_attempts(ticket["id"])
        store.move(ticket["id"], "review", "test passed")
        return f"{ticket['id']}: test passed (rc=0) → review"
    return fail(f"test failed (rc={proc.returncode})", tail)


# ------------------------------------------------------------ next steps

def _next_step_artifacts(store: TicketStore, ns: dict, ticket: dict) -> dict:
    try:
        report_path, evidence_path = next_step_lib.write_artifacts(store, ns, ticket)
        return store.update_next_step(
            ns["next_step_id"], report_path=report_path, evidence_path=evidence_path,
        )
    except (OSError, TicketError, ValueError):
        return ns


def _block_next_step(store: TicketStore, ns: dict, reason: str, ticket: dict, **fields) -> str:
    payload = dict(fields)
    payload.update(state="blocked", note=strip_control(reason)[:1000])
    updated = store.update_next_step(
        ns["next_step_id"], event="next-step-blocked",
        event_detail=f"#{ns['next_step_id']} {ns['kind']}: {payload['note'][:200]}",
        **payload,
    )
    updated = _next_step_artifacts(store, updated, ticket)
    return f"{ns['ticket_id']}: next step #{ns['next_step_id']} {ns['kind']} → blocked ({updated.get('note', '')[:160]})"


def _next_step_selection(ticket: dict, config: dict, for_review: bool = False) -> dict:
    if for_review:
        settings = verification_settings(config)
        profile = settings.get("profile")
        if profile:
            return resolve_profile(config, profile)
    if ticket.get("provider") and ticket.get("model"):
        return resolve_ticket(ticket, config)
    return resolve_profile(config, ticket.get("model_profile") or "")


def _next_step_thread_wait(store: TicketStore, ns: dict, ticket: dict, config: dict,
                           thread_id: str, runner, phase: str) -> str | None:
    """Return None when the thread is completed/idle, else a waiting/blocked message."""
    data = thread_show(config, thread_id, messages=1, runner=runner)
    anchor = data.get("thread") or {}
    status = str(anchor.get("status") or "")
    if status in ("preparing", "queued", "starting", "running"):
        return f"{ns['ticket_id']}: next step #{ns['next_step_id']} {phase} waiting ({status})"
    if status == "waiting":
        return _block_next_step(store, ns, f"{phase} agent asked a question; answer is required", ticket)
    if status in ("failed", "cancelled", "interrupted", "rolled_back"):
        detail = strip_control(str(anchor.get("error") or status))[:200]
        return _block_next_step(store, ns, f"{phase} thread {status}: {detail}", ticket)
    if status not in ("completed", "idle"):
        if not status and thread_alive(config, thread_id, runner=runner) is False:
            return _block_next_step(store, ns, f"{phase} thread no longer exists in T3", ticket)
        return f"{ns['ticket_id']}: next step #{ns['next_step_id']} {phase} waiting (thread not readable yet)"
    return None


def _process_reapply(store: TicketStore, ns: dict, parent: dict, config: dict) -> str:
    if ns["state"] != "queued":
        return _block_next_step(store, ns, f"reapply cannot advance from state {ns['state']}", parent)
    project_dir = project_path(parent["project"], (config.get("t3") or {}).get("dbPath"))
    ok, reason, _ = _workspace_preflight(project_dir)
    if not ok:
        return _block_next_step(store, ns, reason, parent)
    computed = next_step_lib.compute_candidates(parent, config, project_dir)
    matches = [c for c in computed.get("candidates", []) if c.get("kind") == "reapply"]
    if not matches:
        why = "; ".join(computed.get("reasons") or ["reapply is no longer valid"])
        return _block_next_step(store, ns, f"reapply is no longer valid: {why}", parent)
    cand = matches[0]
    if ns.get("base_sha") and cand.get("base_sha") != ns["base_sha"]:
        return _block_next_step(
            store, ns,
            f"base moved since the owner confirmed (expected {ns['base_sha'][:12]}, now {cand.get('base_sha', '')[:12]})",
            parent,
        )
    body = next_step_lib.reapply_body(
        parent, cand, parent.get("report_path") or "", parent.get("evidence_path") or "",
    )
    try:
        child = store.add(
            next_step_lib.reapply_title(parent), parent["project"], body=body,
            model_profile=parent.get("model_profile") or "",
            test_cmd=parent.get("test_cmd") or "",
            priority=int(parent.get("priority") or 3), status="ready",
            requires_approval=bool(parent.get("requires_approval")),
            provider=parent.get("provider") or "", model=parent.get("model") or "",
            risk_tier=parent.get("risk_tier") or "",
            trust_level=parent.get("trust_level") or "",
        )
    except TicketError as exc:
        return _block_next_step(store, ns, f"could not create follow-up ticket: {exc}", parent)
    updated = store.update_next_step(
        ns["next_step_id"], state="done", followup_ticket_id=child["id"],
        base_branch=cand["base_branch"], base_sha=cand["base_sha"],
        source_branch=cand["source_branch"], source_sha=cand["source_sha"],
        note=f"follow-up {child['id']} created ready on {cand['base_branch']} {cand['base_sha'][:12]}",
        event="next-step-created",
        event_detail=f"#{ns['next_step_id']} reapply follow-up {child['id']} ready",
    )
    updated = _next_step_artifacts(store, updated, parent)
    store.record_event(child["id"], "next-step-parent",
                       f"{parent['id']} next step #{ns['next_step_id']}")
    return (f"{parent['id']}: next step #{ns['next_step_id']} reapply → follow-up "
            f"{child['id']} ready")


def _start_integration_review(store: TicketStore, ns: dict, parent: dict, config: dict,
                              t3_cli: str, worktree: str, runner) -> str:
    settings = verification_settings(config)
    try:
        selection = _next_step_selection(parent, config, for_review=True)
    except (TicketError, CatalogError) as exc:
        return _block_next_step(store, ns, f"review model selection: {exc}", parent)
    diff = next_step_lib.integration_diff(worktree, ns["base_sha"])
    prompt = next_step_lib.integration_review_prompt(
        parent, ns, diff, int(settings.get("maxDiffBytes", 60000) or 60000),
    )
    baseline = project_fingerprint(worktree)
    attempt = int(ns.get("verify_attempt") or 0) + 1
    command = [
        t3_cli, "thread", "start", worktree, "-",
        "--title", f"{parent['id']} · next step · review",
        "--provider", selection["provider"], "--model", selection["model"], "--json",
    ]
    try:
        proc = runner(command, input=prompt, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _block_next_step(store, ns, f"review start failed: {type(exc).__name__}: {exc}", parent)
    if proc.returncode != 0:
        detail = ((proc.stderr or proc.stdout or "").strip().splitlines() or ["review start failed"])[0]
        return _block_next_step(store, ns, f"review start failed: {detail[:200]}", parent)
    try:
        payload = json.loads(proc.stdout)
        verify_thread = str(payload["threadId"])
        run_id = str(payload.get("runId") or "")
    except (json.JSONDecodeError, KeyError):
        return _block_next_step(store, ns, "review start output has no threadId", parent)
    updated = store.update_next_step(
        ns["next_step_id"], state="review", verify_thread_id=verify_thread,
        verify_run_id=run_id, verify_attempt=attempt, verify_baseline=baseline,
        verify_started_at=next_step_lib.now(), note="independent review started",
        event="next-step-review",
        event_detail=f"#{ns['next_step_id']} review attempt {attempt}",
    )
    updated = _next_step_artifacts(store, updated, parent)
    return f"{parent['id']}: next step #{ns['next_step_id']} review started (attempt {attempt})"


def _finalize_integration(store: TicketStore, ns: dict, parent: dict, config: dict,
                          project_dir: str, worktree: str, adapter=None) -> str:
    base = ns["base_branch"] or next_step_lib.base_branch(config)
    base_sha = ns["base_sha"]
    current = next_step_lib.branch_tip(project_dir, base)
    if current != base_sha:
        return _block_next_step(
            store, ns,
            f"base {base} moved before finalization ({current[:12] or 'unknown'} != {base_sha[:12]})",
            parent,
        )
    remote = str((config.get("release") or {}).get("remote") or "origin")
    code, out = next_step_lib.git(["rev-parse", "HEAD"], worktree)
    if code != 0 or not out.strip():
        return _block_next_step(store, ns, "integration worktree has no result commit", parent)
    result_sha = out.splitlines()[0].strip()
    if next_step_lib.pr_path_available(config):
        branch = f"next-step/{parent['id'].lower()}-{ns['next_step_id']}"
        code, out = next_step_lib.git(["push", remote, f"HEAD:refs/heads/{branch}"], worktree)
        if code != 0:
            return _block_next_step(store, ns, f"integration branch push failed: {out[:200]}", parent)
        reports_dir = Path(os.environ.get("T3_REPORTS_DIR", str(next_step_lib.REPORTS_DIR)))
        reports_dir.mkdir(parents=True, exist_ok=True)
        body_file = reports_dir / f"{parent['id']}.next-step-{ns['next_step_id']}.pr.md"
        body_file.write_text(
            f"Owner-confirmed integration of `{ns['source_branch']}` ({ns['source_sha']}) "
            f"into `{base}` at `{base_sha}`.\n",
            encoding="utf-8",
        )
        gh = adapter or GhAdapter()
        try:
            created = gh.create_pull_request(
                worktree, branch, base, f"{parent['id']} · next step · integrate", str(body_file),
            )
        except GitHubError as exc:
            return _block_next_step(store, ns, f"integration PR failed: {exc}", parent, result_sha=result_sha)
        auto = bool(((config.get("release") or {}).get("autoMerge") or {}).get("enabled", False))
        if auto:
            try:
                gh.enable_auto_merge(worktree, created["number"] or created["url"])
            except GitHubError as exc:
                return _block_next_step(
                    store, ns, f"auto-merge request failed: {exc}", parent,
                    result_sha=result_sha, pr_url=created["url"],
                )
        updated = store.update_next_step(
            ns["next_step_id"], state="done", result_sha=result_sha, pr_url=created["url"],
            note=f"PR created {created['url']} for {base}; merge observed by GitHub checks",
            event="next-step-done",
            event_detail=f"#{ns['next_step_id']} integrate PR {created['url']}",
        )
        updated = _next_step_artifacts(store, updated, parent)
        next_step_lib.remove_worktree(project_dir, Path(worktree))
        return f"{parent['id']}: next step #{ns['next_step_id']} integrate PR created {created['url']}"
    if not next_step_lib.direct_base_push_enabled(config):
        return _block_next_step(
            store, ns,
            "integration path is unavailable (PR/auto-merge not configured and nextStep.directBasePush is false)",
            parent,
        )
    expected = next_step_lib.confirmation_phrase(parent["id"], base)
    if (ns.get("confirmation") or "") != expected:
        return _block_next_step(store, ns, "typed owner confirmation did not match this ticket/base", parent)
    code, out = next_step_lib.git(["push", remote, f"HEAD:refs/heads/{base}"], worktree)
    if code != 0:
        return _block_next_step(store, ns, f"base push failed: {out[:200]}", parent)
    local_note = "; local checkout left untouched"
    ok, _, _ = _workspace_preflight(project_dir)
    code_branch, current_branch = next_step_lib.git(["rev-parse", "--abbrev-ref", "HEAD"], project_dir)
    if ok and code_branch == 0 and current_branch.strip() == base:
        code_ff, out_ff = next_step_lib.git(["merge", "--ff-only", result_sha], project_dir)
        local_note = "; local base fast-forwarded" if code_ff == 0 else f"; local base not updated: {out_ff[:80]}"
    updated = store.update_next_step(
        ns["next_step_id"], state="done", result_sha=result_sha,
        note=f"integrated {result_sha[:12]} into {base} via confirmed owner direct push{local_note}",
        event="next-step-done",
        event_detail=f"#{ns['next_step_id']} integrate {result_sha[:12]} into {base}",
    )
    updated = _next_step_artifacts(store, updated, parent)
    next_step_lib.remove_worktree(project_dir, Path(worktree))
    return f"{parent['id']}: next step #{ns['next_step_id']} integrated {result_sha[:12]} into {base}"


def _process_integrate(store: TicketStore, ns: dict, parent: dict, config: dict,
                       t3_cli: str, runner) -> str:
    ticket_id = ns["ticket_id"]
    project_dir = project_path(parent["project"], (config.get("t3") or {}).get("dbPath"))
    base = ns["base_branch"] or next_step_lib.base_branch(config)
    if ns["state"] == "queued":
        if not (next_step_lib.direct_base_push_enabled(config)
                or next_step_lib.pr_path_available(config)):
            return _block_next_step(
                store, ns,
                "integration path is unavailable (PR/auto-merge not configured and nextStep.directBasePush is false)",
                parent,
            )
        expected = next_step_lib.confirmation_phrase(ticket_id, base)
        if (ns.get("confirmation") or "") != expected:
            return _block_next_step(store, ns, "typed owner confirmation did not match this ticket/base", parent)
        computed = next_step_lib.compute_candidates(parent, config, project_dir)
        matches = [c for c in computed.get("candidates", []) if c.get("kind") == "integrate"]
        if not matches:
            why = "; ".join(computed.get("reasons") or ["integrate is no longer valid"])
            return _block_next_step(store, ns, f"integrate is no longer valid: {why}", parent)
        cand = matches[0]
        if cand.get("base_sha") != ns.get("base_sha") or cand.get("source_sha") != ns.get("source_sha"):
            return _block_next_step(
                store, ns,
                "branch or base moved since the owner confirmed the preview; reopen Next step",
                parent,
            )
        worktree = next_step_lib.worktree_path(store.path, ticket_id, ns["next_step_id"])
        ok, detail = next_step_lib.create_worktree(project_dir, ns["base_sha"], worktree)
        if not ok:
            return _block_next_step(store, ns, f"could not create temporary worktree: {detail}", parent)
        try:
            selection = _next_step_selection(parent, config)
        except (TicketError, CatalogError) as exc:
            return _block_next_step(store, ns, f"integration model selection: {exc}", parent,
                                    worktree_path=str(worktree))
        prompt = next_step_lib.integration_prompt(parent, ns, str(worktree))
        command = [
            t3_cli, "thread", "start", str(worktree), "-",
            "--title", f"{ticket_id} · next step · integrate",
            "--provider", selection["provider"], "--model", selection["model"], "--json",
        ]
        try:
            proc = runner(command, input=prompt, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return _block_next_step(
                store, ns, f"integration agent start failed: {type(exc).__name__}: {exc}",
                parent, worktree_path=str(worktree),
            )
        if proc.returncode != 0:
            detail = ((proc.stderr or proc.stdout or "").strip().splitlines() or ["start failed"])[0]
            return _block_next_step(
                store, ns, f"integration agent start failed: {detail[:200]}", parent,
                worktree_path=str(worktree),
            )
        try:
            payload = json.loads(proc.stdout)
            thread_id = str(payload["threadId"])
            run_id = str(payload.get("runId") or "")
        except (json.JSONDecodeError, KeyError):
            return _block_next_step(
                store, ns, "integration agent start output has no threadId", parent,
                worktree_path=str(worktree),
            )
        updated = store.update_next_step(
            ns["next_step_id"], state="in-progress", thread_id=thread_id,
            worktree_path=str(worktree), dev_run_id=run_id, note="integration agent started",
            event="next-step-started",
            event_detail=f"#{ns['next_step_id']} integrate agent thread {thread_id}",
        )
        updated = _next_step_artifacts(store, updated, parent)
        return f"{ticket_id}: next step #{ns['next_step_id']} integrate agent started ({thread_id})"
    if ns["state"] == "in-progress":
        waiting = _next_step_thread_wait(store, ns, parent, config, ns["thread_id"], runner, "integration")
        if waiting is not None:
            return waiting
        worktree = ns["worktree_path"]
        if not worktree or not Path(worktree).is_dir():
            return _block_next_step(store, ns, "integration worktree is missing", parent)
        code, head_out = next_step_lib.git(["rev-parse", "HEAD"], worktree)
        head = head_out.splitlines()[0].strip() if code == 0 and head_out else ""
        if (not head
                or not next_step_lib._is_ancestor(worktree, ns["source_sha"], head)
                or not next_step_lib._is_ancestor(worktree, ns["base_sha"], head)):
            return _block_next_step(
                store, ns,
                f"agent finished without integrating source commit {ns['source_sha'][:12]} (HEAD {head[:12] or 'unknown'})",
                parent,
            )
        ok, output = next_step_lib.integration_test_worktree(
            worktree, parent.get("test_cmd") or "", runner=runner, timeout=TEST_TIMEOUT,
        )
        stamp = next_step_lib.now()
        proof = f"[{'PASS' if ok else 'FAIL'}] {stamp}\n{output}"
        if not ok:
            attempts = int(ns.get("test_attempts") or 0) + 1
            limit = max(1, int(retry_settings(config)["maxTestAttempts"]))
            if attempts < limit and ns.get("thread_id"):
                message = (
                    f"Integration test failed (attempt {attempts}/{limit}).\n\n{output[:3000]}\n\n"
                    "Fix the integration inside this worktree; the host runs the test again."
                )
                try:
                    proc = runner([t3_cli, "thread", "send", ns["thread_id"], "-", "--json"],
                                  input=message, capture_output=True, text=True, timeout=300)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    return _block_next_step(store, ns, f"test failed and findings could not be sent: {exc}",
                                            parent, proof=proof, test_attempts=attempts)
                if proc.returncode != 0:
                    return _block_next_step(store, ns, "test failed and findings could not be sent",
                                            parent, proof=proof, test_attempts=attempts)
                updated = store.update_next_step(
                    ns["next_step_id"], state="in-progress", test_attempts=attempts, proof=proof,
                    note=f"test failed ({attempts}/{limit}); findings sent to integration thread",
                    event="next-step-test",
                    event_detail=f"#{ns['next_step_id']} test failed {attempts}/{limit}",
                )
                return f"{ticket_id}: next step #{ns['next_step_id']} integration test failed, findings sent"
            return _block_next_step(
                store, ns, f"integration test failed ({attempts}/{limit} attempts); see proof",
                parent, proof=proof, test_attempts=attempts,
            )
        updated = store.update_next_step(
            ns["next_step_id"], proof=proof,
            test_attempts=int(ns.get("test_attempts") or 0),
        )
        return _start_integration_review(store, updated, parent, config, t3_cli, worktree, runner)
    if ns["state"] == "review":
        settings = verification_settings(config)
        started = str(ns.get("verify_started_at") or ns.get("updated_at") or "")
        try:
            elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(started)).total_seconds() / 60
        except (TypeError, ValueError):
            elapsed = 0.0
        if elapsed > max(1, int(settings.get("timeoutMinutes", 20))):
            return _block_next_step(store, ns, f"review exceeded {settings.get('timeoutMinutes', 20)} minutes", parent)
        waiting = _next_step_thread_wait(store, ns, parent, config, ns["verify_thread_id"], runner, "review")
        if waiting is not None:
            return waiting
        worktree = ns["worktree_path"]
        if not worktree or not Path(worktree).is_dir():
            return _block_next_step(store, ns, "integration worktree is missing during review", parent)
        data = thread_show(config, ns["verify_thread_id"], messages=10, runner=runner)
        anchor = data.get("thread") or {}
        latest_run = str(anchor.get("latestRunId") or "")
        run_id = str(ns.get("verify_run_id") or "")
        run_count = anchor.get("runCount")
        if run_id and latest_run and latest_run != run_id:
            return _block_next_step(store, ns, "review verdict belongs to a different run", parent)
        if isinstance(run_count, int) and run_count > 1:
            return _block_next_step(store, ns, "reviewer ran more than once; review is not fresh", parent)
        baseline = str(ns.get("verify_baseline") or "")
        if baseline and project_fingerprint(worktree) != baseline:
            return _block_next_step(store, ns, "integration worktree changed while the reviewer was reading it", parent)
        verdict, findings = parse_verdict(verifier_reply(data, run_id))
        if verdict != "ACCEPT":
            reason = findings or ("review rejected" if verdict == "REJECT" else "the reviewer did not end with a VERDICT line")
            return _block_next_step(store, ns, f"integration review {verdict or 'missing'}: {reason[:300]}", parent,
                                    verify_verdict=verdict or "FAILED")
        updated = store.update_next_step(
            ns["next_step_id"], verify_verdict="ACCEPT", note="independent review accepted",
            event="next-step-accept", event_detail=f"#{ns['next_step_id']} review ACCEPT",
        )
        return _finalize_integration(store, updated, parent, config,
                                     project_path(parent["project"], (config.get("t3") or {}).get("dbPath")),
                                     worktree)
    return _block_next_step(store, ns, f"integrate cannot advance from state {ns['state']}", parent)


def process_next_step(store: TicketStore, config: dict, t3_cli: str, dry_run: bool = False,
                      runner=subprocess.run) -> str | None:
    active = store.list_next_steps(active=True)
    ns = active[0] if active else store.next_queued_next_step()
    if ns is None:
        return None
    ticket = store.get(ns["ticket_id"])
    if dry_run:
        return f"[dry-run] next step #{ns['next_step_id']} {ns['kind']} for {ns['ticket_id']} ({ns['state']})"
    try:
        if ns["kind"] == "reapply":
            return _process_reapply(store, ns, ticket, config)
        if ns["kind"] == "integrate":
            return _process_integrate(store, ns, ticket, config, t3_cli, runner)
        return _block_next_step(store, ns, f"unknown next step kind {ns['kind']}", ticket)
    except TicketError as exc:
        return _block_next_step(store, ns, f"{type(exc).__name__}: {exc}", ticket)


def active_tickets(store: TicketStore) -> list[dict]:
    return store.list("in-progress")


def enforce_budget(store: TicketStore, config: dict) -> list[str]:
    """Flag tickets that overran their time budget so they do not hang forever.

    The budget is deliberately coarse: one minute figure in config, not a token meter,
    because the watcher never sees provider cost. Its purpose is to break a stuck loop,
    not to bill usage.
    """
    limit = int((config.get("limits") or {}).get("maxInProgressMinutes", 0) or 0)
    if limit <= 0:
        return []
    notes = []
    for ticket in active_tickets(store):
        stamp = ticket.get("claimed_at") or ticket.get("updated_at")
        if not stamp:
            continue
        try:
            started = datetime.fromisoformat(stamp)
        except ValueError:
            continue
        minutes = (datetime.now(timezone.utc) - started).total_seconds() / 60
        if minutes > limit:
            store.move(
                ticket["id"], "blocked",
                f"time budget: {minutes:.0f} min > {limit} min",
            )
            notes.append(f"{ticket['id']} exceeded its budget ({minutes:.0f} min) → blocked")
    return notes


def next_review(store: TicketStore) -> dict | None:
    rows = [ticket for ticket in store.list("review")]
    return rows[0] if rows else None


def next_testing(store: TicketStore) -> dict | None:
    rows = [ticket for ticket in store.list("testing")]
    return rows[0] if rows else None


def step(store: TicketStore, config: dict, t3_cli: str, dry_run: bool, worker: str = "watcher",
         runner=subprocess.run, github_adapter=None) -> str:
    """One unit of work: observe merges/deploys, drain `testing`, then start new work."""
    maintenance: list[str] = []
    if not dry_run:
        for note in release_due_retries(store, config):
            print(note, flush=True)
        for note in sync_threads(store, config):
            print(note, flush=True)
        if github_adapter is None:
            github_adapter = GhAdapter()
        for note in poll_merges(store, config, github_adapter, runner=runner):
            print(note, flush=True)
            maintenance.append(note)
        for note in process_deployments(store, config, runner=runner):
            print(note, flush=True)
            maintenance.append(note)

    for note in enforce_budget(store, config):
        print(note, flush=True)

    def out(message: str) -> str:
        return "\n".join(maintenance + [message]) if maintenance else message

    review = next_review(store)
    if review is not None:
        settings = verification_settings(config)
        if dry_run:
            if settings["enabled"] and not (review.get("verify_verdict") or ""):
                return (
                    f"[dry-run] {review['id']} · start a review thread "
                    f"(attempt {int(review.get('verify_attempt') or 0) + 1}/{settings['maxAttempts']}), "
                    "then release on ACCEPT"
                )
            if settings["enabled"] and not _has_host_pass(review):
                return out(
                    f"[dry-run] {review['id']} · host verification: run repo-owned test_cmd, "
                    "then release if it passes"
                )
            return out(f"[dry-run] {review['id']} · release: push branch and finish the ticket")
        handled = verification_step(store, review, config, t3_cli, runner=runner)
        if handled is not None:
            return out(handled)
        if settings["enabled"]:
            handled = host_verification_gate(store, review, config, runner=runner)
            if handled is not None:
                return out(handled)
        try:
            return out(release(store, review, config, adapter=github_adapter))
        except TicketError as exc:
            # A release that can never succeed (no remote, unsupported mode, failed push)
            # must not be retried by the queue forever.
            if store.get(review["id"])["status"] == "review":
                store.move(review["id"], "blocked", f"release: {str(exc)[:180]}")
            raise

    testing = next_testing(store)
    if testing is not None:
        if dry_run:
            if testing["test_cmd"]:
                return out(f"[dry-run] {testing['id']} · run test: {testing['test_cmd']}")
            return out(f"[dry-run] {testing['id']} · discover a test command from the dev thread")
        try:
            return out(run_test(store, testing, config, runner=runner))
        except TicketError as exc:
            if store.get(testing["id"])["status"] == "testing":
                store.move(testing["id"], "blocked", f"test: {str(exc)[:180]}")
            raise
    limit = int((config.get("watcher") or {}).get("maxConcurrent", 1) or 1)
    ticket_stages_active = bool(
        store.list("in-progress") or store.list("testing") or store.list("review")
    )
    if not ticket_stages_active:
        next_step_message = process_next_step(store, config, t3_cli, dry_run=dry_run, runner=runner)
        if next_step_message is not None:
            return out(next_step_message)
    elif store.list_next_steps(active=True) or store.next_queued_next_step():
        return out("next step is active/queued; active ticket stages continue and new work waits")
    active = active_tickets(store)
    if len(active) >= limit:
        return out(f"{len(active)} in-progress tickets (limit {limit}) — new tickets wait")
    return out(run_once(store, config, t3_cli, dry_run, worker, runner=runner))


def loop(store_factory, config: dict, t3_cli: str, interval: int, worker: str,
         db_path: Path | None = None) -> None:
    print(f"watcher started (interval {interval}s)", flush=True)
    while True:
        if not (config.get("watcher") or {}).get("enabled", True):
            if db_path:
                write_heartbeat(db_path, interval, "paused", "watcher.enabled=false")
            print("watcher paused by config (watcher.enabled=false)", flush=True)
            time.sleep(max(60, interval))
            continue
        store = store_factory()
        if db_path:
            # A step may legitimately take up to TEST_TIMEOUT, so say "checking" before it runs;
            # otherwise a healthy watcher looks stale while it is working.
            write_heartbeat(db_path, interval, "checking", "one step in progress")
        try:
            message = step(store, config, t3_cli, dry_run=False, worker=worker)
            status = "ok"
        except TicketError as exc:
            message = f"error: {exc}"
            status = "error"
        finally:
            heartbeat_path = store.path if db_path is None else db_path
            store.close()
        write_heartbeat(heartbeat_path, interval, status, message)
        print(f"{time.strftime('%H:%M:%S')} {message}", flush=True)
        time.sleep(interval)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run one step then exit")
    parser.add_argument("--loop", action="store_true", help="keep running at the configured interval")
    parser.add_argument("--dry-run", action="store_true", help="print the plan, change nothing")
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--config", default=str(CONFIG_PATH))
    parser.add_argument("--worker", default="watcher")
    parser.add_argument("--interval", type=int, default=0, help="seconds between steps (default from config)")
    args = parser.parse_args()

    config = load_config(Path(args.config))
    t3_cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
    interval = args.interval or int((config.get("watcher") or {}).get("intervalSeconds", 120))

    def factory() -> TicketStore:
        return TicketStore(Path(args.db), Path(args.config))

    store = factory()
    try:
        if args.loop:
            store.close()
            loop(factory, config, t3_cli, interval, args.worker, db_path=Path(args.db))
            return 0
        if args.once:
            write_heartbeat(Path(args.db), interval, "checking", "one step in progress")
            message = step(store, config, t3_cli, args.dry_run, args.worker)
            write_heartbeat(Path(args.db), interval, "ok", message)
            print(message)
        else:
            print("use --once or --loop")
    except TicketError as exc:
        print(f"rejected: {exc}", file=sys.stderr)
        return 2
    finally:
        if store:
            try:
                store.close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
