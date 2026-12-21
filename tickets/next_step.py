#!/usr/bin/env python3
"""Candidate computation and text helpers for the owner-triggered Next step action.

Everything the board previews comes from the real ticket row, report/evidence paths and
the project's git state. No fabricated branches, commits or sample tickets are produced
here. Execution is owned by watcher.py; this module is read-only except for the explicit
worktree/artifact helpers called during an approved run.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import workspace
from textutil import strip_control

T3_DB = Path.home() / ".t3/userdata/statev2.sqlite"
HOME = Path.home()
REPORTS_DIR = HOME / ".local/state/t3-workflow/reports"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def git(args: list[str], cwd: str | Path, timeout: int = 60) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def base_branch(config: dict) -> str:
    return str((config.get("release") or {}).get("baseBranch") or "main").strip() or "main"


def direct_base_push_enabled(config: dict) -> bool:
    return bool((config.get("nextStep") or {}).get("directBasePush", False))


def gh_available() -> bool:
    return shutil.which("gh") is not None


def pr_path_available(config: dict) -> bool:
    """PR integration needs the release PR switch and an installed gh."""
    release = config.get("release") or {}
    return bool((release.get("pullRequest") or {}).get("enabled", False)) and gh_available()


def resolve_project_dir(project: str, t3_db_path: Path | str | None = None) -> str:
    """Resolve a ticket project title to its workspace root without mutating T3."""
    raw = str(project or "").strip()
    if not raw:
        return ""
    if raw.startswith("/"):
        return raw
    db = Path(t3_db_path) if t3_db_path else T3_DB
    if not db.exists():
        return ""
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            rows = con.execute(
                "select workspace_root from projection_projects"
                " where deleted_at is null and lower(title)=lower(?)",
                (raw,),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return ""
    return str(rows[0][0]) if len(rows) == 1 else ""


def resolve_ref(project_dir: str, ref: str) -> str:
    for candidate in (f"refs/heads/{ref}", f"refs/remotes/origin/{ref}", ref):
        code, out = git(["rev-parse", "--verify", f"{candidate}^{{commit}}"], project_dir)
        if code == 0 and out:
            return out.splitlines()[0].strip()
    return ""


def branch_tip(project_dir: str, base_branch_name: str) -> str:
    return resolve_ref(project_dir, base_branch_name)


def _count_between(project_dir: str, left: str, right: str) -> int:
    code, out = git(["rev-list", "--count", f"{left}..{right}"], project_dir)
    if code != 0:
        return 0
    try:
        return int(out.strip())
    except ValueError:
        return 0


def _is_ancestor(project_dir: str, ancestor: str, descendant: str) -> bool:
    code, _ = git(["merge-base", "--is-ancestor", ancestor, descendant], project_dir)
    return code == 0


def confirmation_phrase(ticket_id: str, base: str) -> str:
    return f"merge {ticket_id} into {base}"


def _commit_matches_ticket(source_sha: str, recorded: str) -> bool:
    recorded = str(recorded or "").strip()
    if not recorded:
        return False
    return source_sha == recorded or source_sha.startswith(recorded)


def compute_candidates(ticket: dict, config: dict, project_dir: str) -> dict:
    """Compute real next-step candidates and honest reasons from current state."""
    result: dict = {"candidates": [], "reasons": []}
    reasons: list[str] = result["reasons"]
    if (ticket.get("status") or "") != "done":
        reasons.append(f"ticket is {ticket.get('status') or 'unknown'}; Next step is for done tickets")
        return result
    branch = str(ticket.get("branch") or "").strip()
    recorded_commit = str(ticket.get("commit_sha") or "").strip()
    if not branch or not recorded_commit:
        reasons.append("ticket has no recorded branch/commit_sha from a release")
        return result
    project_dir = str(project_dir or "").strip()
    if not project_dir:
        reasons.append("ticket project is not registered in T3")
        return result
    if not Path(project_dir).is_dir():
        reasons.append(f"project directory is missing: {project_dir}")
        return result
    code, out = git(["rev-parse", "--is-inside-work-tree"], project_dir)
    if code != 0 or out.strip().lower() != "true":
        reasons.append("project folder is not a git repository")
        return result
    ok, reason, _ = workspace.preflight(project_dir)
    if not ok:
        reasons.append(reason or "workspace is not clean")
        return result
    remote = str((config.get("release") or {}).get("remote") or "origin")
    code, _ = git(["remote", "get-url", remote], project_dir)
    if code != 0:
        reasons.append(f"repository has no remote '{remote}'")
        return result
    base = base_branch(config)
    base_sha = resolve_ref(project_dir, base)
    if not base_sha:
        reasons.append(f"base branch '{base}' was not found")
        return result
    source_sha = resolve_ref(project_dir, branch)
    if not source_sha:
        reasons.append(f"recorded branch '{branch}' was not found")
        return result
    if _is_ancestor(project_dir, source_sha, base_sha):
        reasons.append(f"branch '{branch}' is already integrated into '{base}'")
        return result

    base_is_ancestor = _is_ancestor(project_dir, base_sha, source_sha)
    ahead = _count_between(project_dir, base_sha, source_sha) if base_is_ancestor else 0
    matches_ticket_commit = _commit_matches_ticket(source_sha, recorded_commit)
    clean_single = base_is_ancestor and ahead == 1 and matches_ticket_commit
    if clean_single:
        if direct_base_push_enabled(config):
            path = "direct"
        elif pr_path_available(config):
            path = "pr"
        else:
            reasons.append(
                "clean branch is ready to integrate, but PR/auto-merge is not configured and "
                "nextStep.directBasePush is false"
            )
            return result
        result["candidates"].append({
            "kind": "integrate",
            "label": f"Merge {branch} into {base}",
            "reason": (
                f"branch is one ticket commit ahead of {base}; the real base is {base_sha[:12]}, "
                f"branch is {source_sha[:12]}, and integration will use {path}"
            ),
            "base_branch": base,
            "base_sha": base_sha,
            "source_branch": branch,
            "source_sha": source_sha,
            "commit_sha": recorded_commit,
            "commits_ahead": ahead,
            "integration_path": path,
            "requires_confirmation": True,
            "confirmation_phrase": confirmation_phrase(ticket["id"], base),
        })
        return result

    if not base_is_ancestor:
        reason_text = f"branch '{branch}' is not based on the current '{base}' history"
    elif ahead != 1:
        reason_text = f"branch '{branch}' has {ahead} commits not on '{base}' (stacked or extra history)"
    else:
        reason_text = "branch tip does not match the ticket's recorded commit_sha"
    result["candidates"].append({
        "kind": "reapply",
        "label": "Reapply on clean base",
        "reason": (
            f"{reason_text}; a linked follow-up ticket will reproduce the ticket's intended "
            f"changes on {base} at {base_sha[:12]} using the real report and source branch"
        ),
        "base_branch": base,
        "base_sha": base_sha,
        "source_branch": branch,
        "source_sha": source_sha,
        "commit_sha": recorded_commit,
        "commits_ahead": ahead,
        "integration_path": "",
        "requires_confirmation": False,
        "confirmation_phrase": "",
    })
    return result


def preview_payload(ticket: dict, config: dict, project_dir: str, active: dict | None = None,
                    latest: dict | None = None) -> dict:
    if active:
        computed = compute_candidates(ticket, config, project_dir)
        return {
            "ticket_id": ticket["id"],
            "candidates": [],
            "reasons": [f"next step #{active['next_step_id']} is already {active['state']}"],
            "computed_reasons": computed.get("reasons", []),
            "active": active,
            "latest": latest or active,
            "directBasePush": direct_base_push_enabled(config),
        }
    if latest and latest.get("state") == "done":
        follow = str(latest.get("followup_ticket_id") or "").strip()
        if latest.get("kind") == "reapply" and follow:
            message = (
                f"follow-up {follow} was already created by next step "
                f"#{latest['next_step_id']} on {latest.get('base_branch') or base_branch(config)} "
                f"{str(latest.get('base_sha') or '')[:12]}"
            )
        elif latest.get("kind") == "integrate":
            message = (
                f"next step #{latest['next_step_id']} already integrated "
                f"{str(latest.get('result_sha') or '').splitlines()[0][:12]} "
                f"into {latest.get('base_branch') or base_branch(config)}"
            )
        else:
            message = f"next step #{latest['next_step_id']} is already done"
        return {
            "ticket_id": ticket["id"],
            "candidates": [],
            "reasons": [message],
            "computed_reasons": [],
            "active": None,
            "latest": latest,
            "directBasePush": direct_base_push_enabled(config),
        }
    computed = compute_candidates(ticket, config, project_dir)
    return {
        "ticket_id": ticket["id"],
        "candidates": computed.get("candidates", []),
        "reasons": computed.get("reasons", []),
        "computed_reasons": [],
        "active": None,
        "latest": latest,
        "directBasePush": direct_base_push_enabled(config),
    }


def reapply_title(parent: dict) -> str:
    return f"Reapply {parent['id']}: {parent['title']}"[:200]


def reapply_body(parent: dict, candidate: dict, report_path: str = "", evidence_path: str = "") -> str:
    test_cmd = str(parent.get("test_cmd") or "").strip() or "(none recorded)"
    original = strip_control(parent.get("body") or "(no description)")
    lines = [
        f"Owner-confirmed Next step (reapply) created from {parent['id']}.",
        "",
        f"Original ticket: {parent['id']} · {parent['title']}",
        f"Original report: {report_path or '(no report path recorded)'}",
        f"Original evidence: {evidence_path or '(no evidence path recorded)'}",
        f"Source branch: {candidate.get('source_branch') or '-'}",
        f"Source commit: {candidate.get('source_sha') or '-'}",
        f"Clean base: {candidate.get('base_branch') or 'main'} at {candidate.get('base_sha') or '-'}",
        "",
        "Requirements:",
        "- Start from the current clean base recorded above. Do not reset, checkout, or force-move",
        "  history, and do not bundle unrelated commits from the source branch.",
        "- Reproduce only the parent ticket's intended changes; compare the original report and",
        "  source branch before editing and explain any intentionally omitted change.",
        f"- Keep the repo-owned test command green: {test_cmd}",
        "- Report exactly what changed and what was intentionally not included.",
        "",
        "Original description:",
        original,
        "",
    ]
    return "\n".join(lines).rstrip() + "\n"


def integration_prompt(parent: dict, next_step: dict, worktree: str) -> str:
    test_cmd = str(parent.get("test_cmd") or "").strip() or "(none recorded)"
    lines = [
        f"Owner-confirmed Next step (integrate) for {parent['id']} · {parent['title']}.",
        "",
        f"Work only inside the clean temporary worktree at: {worktree}",
        f"Target base: {next_step.get('base_branch')} at {next_step.get('base_sha')}",
        f"Source branch: {next_step.get('source_branch')} at {next_step.get('source_sha')}",
        f"Ticket report: {parent.get('report_path') or '(none recorded)'}",
        f"Ticket evidence: {parent.get('evidence_path') or '(none recorded)'}",
        "",
        "Task:",
        "- Merge the source branch into the current worktree without force-pushing or rewriting",
        "  history. Resolve only merge conflicts that belong to this integration.",
        "- Do not push, do not touch the original project checkout, and do not reset or discard",
        "  unrelated work.",
        "- Leave the resulting integration commit in this worktree; the host will run the test",
        "  command and an independent reviewer before finalization.",
        f"- Host test command that must pass: {test_cmd}",
        "- Reply with the resulting commit SHA, a concise diff summary, and any unresolved risk.",
        "",
        "Original ticket description:",
        strip_control(parent.get("body") or "(no description)"),
        "",
    ]
    return "\n".join(lines).rstrip() + "\n"


def integration_review_prompt(parent: dict, next_step: dict, diff: str, max_diff: int = 60000) -> str:
    limited = diff
    if len(limited) > max_diff:
        limited = limited[:max_diff] + f"\n… truncated ({len(diff) - max_diff} more characters)"
    return "\n".join([
        f"Independent review of the owner-confirmed integration for {parent['id']} · {parent['title']}",
        f"Base: {next_step.get('base_branch')} {next_step.get('base_sha')}",
        f"Source: {next_step.get('source_branch')} {next_step.get('source_sha')}",
        f"Ticket report/evidence: {parent.get('report_path') or '-'} / {parent.get('evidence_path') or '-'}",
        "",
        "Review the real merge result for correctness, scope and test proof. Do not edit files.",
        "End with a single final line exactly `VERDICT: ACCEPT` or `VERDICT: REJECT`.",
        "",
        "Diff against the recorded base:",
        limited or "(no diff output)",
    ]).strip() + "\n"


def integration_test_worktree(worktree: str, test_cmd: str, runner=subprocess.run, timeout: int = 1800):
    """Run the repo-owned test command in the integration worktree (exit-code proof)."""
    if not str(test_cmd or "").strip():
        return False, "the parent ticket has no repo-owned test command"
    try:
        proc = runner(
            test_cmd, shell=True, cwd=worktree, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    output = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    return proc.returncode == 0, "\n".join(output.splitlines()[-40:]) or "(no output)"


def integration_diff(worktree: str, base_sha: str) -> str:
    code, out = git(["diff", base_sha, "HEAD", "--stat"], worktree)
    stat = out if code == 0 else ""
    code, out = git(["diff", base_sha, "HEAD"], worktree)
    body = out if code == 0 else ""
    return (stat + "\n\n" + body).strip()


def worktree_path(store_path: Path | str, ticket_id: str, next_step_id: int) -> Path:
    root = Path(store_path).parent / "next-step-worktrees"
    return root / f"{ticket_id.lower()}-{next_step_id}"


def create_worktree(project_dir: str, base_sha: str, path: Path) -> tuple[bool, str]:
    if path.exists():
        return False, f"temporary worktree path already exists: {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    code, out = git(["worktree", "add", "--detach", str(path), base_sha], project_dir)
    return (code == 0, out or ("worktree ready" if code == 0 else "worktree add failed"))


def remove_worktree(project_dir: str, path: Path) -> None:
    if not path.exists():
        return
    git(["worktree", "remove", str(path)], project_dir)
    if path.exists():
        git(["worktree", "prune"], project_dir)


def write_artifacts(store, next_step: dict, ticket: dict) -> tuple[str, str]:
    """Write a real next-step report and structured evidence JSON; return their paths."""
    reports_dir = Path(os.environ.get("T3_REPORTS_DIR", str(REPORTS_DIR)))
    evidence_dir = Path(os.environ.get(
        "T3_EVIDENCE_DIR",
        str(reports_dir.parent / "evidence"),
    ))
    reports_dir.mkdir(parents=True, exist_ok=True)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{ticket['id']}.next-step-{next_step['next_step_id']}"
    report_path = reports_dir / f"{stem}.md"
    evidence_path = evidence_dir / f"{stem}.json"

    lines = [
        f"# {ticket['id']} · Next step #{next_step['next_step_id']} · {next_step['kind']}",
        "",
        f"- **State**: `{next_step['state']}`",
        f"- **Parent ticket**: `{ticket['id']}` · {ticket['title']}",
        f"- **Base**: `{next_step.get('base_branch')}` at `{next_step.get('base_sha')}`",
        f"- **Source**: `{next_step.get('source_branch')}` at `{next_step.get('source_sha')}`",
        f"- **Follow-up ticket**: `{next_step.get('followup_ticket_id') or ''}`",
        f"- **Thread**: `{next_step.get('thread_id') or ''}`",
        f"- **Reviewer thread**: `{next_step.get('verify_thread_id') or ''}`",
        f"- **Verification**: `{next_step.get('verify_verdict') or 'not recorded'}`",
        f"- **Note**: {next_step.get('note') or ''}",
        "",
        "## Test proof",
        "",
        "```text",
        (next_step.get("proof") or "(not run)")[:4000],
        "```",
        "",
        "## Decision",
        "",
        (next_step.get("confirmation") or "(owner clicked confirm)")[:500],
        "",
    ]
    report_path.write_text("\n".join(lines), encoding="utf-8")
    manifest = {
        "schema": "t3-next-step-evidence-v1",
        "ticket": ticket["id"],
        "next_step_id": next_step["next_step_id"],
        "kind": next_step["kind"],
        "state": next_step["state"],
        "base_branch": next_step.get("base_branch") or "",
        "base_sha": next_step.get("base_sha") or "",
        "source_branch": next_step.get("source_branch") or "",
        "source_sha": next_step.get("source_sha") or "",
        "followup_ticket_id": next_step.get("followup_ticket_id") or "",
        "thread_id": next_step.get("thread_id") or "",
        "verify_thread_id": next_step.get("verify_thread_id") or "",
        "verify_run_id": next_step.get("verify_run_id") or "",
        "verify_verdict": next_step.get("verify_verdict") or "",
        "proof": next_step.get("proof") or "",
        "note": next_step.get("note") or "",
        "confirmation": next_step.get("confirmation") or "",
        "report_path": str(report_path),
        "generated_at": now(),
    }
    evidence_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return str(report_path), str(evidence_path)
