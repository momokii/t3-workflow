#!/usr/bin/env python3
"""Opt-in post-merge production release.

The release stage only pushes a ticket branch. After GitHub reports the PR merged, a
submitter may explicitly opt into a project-owned deploy command and mandatory verify
command; failures run an optional repo-owned rollback command. Nothing here pushes git,
runs unless deploy.enabled is true and the merged ticket passes risk/trust/evidence gates,
or treats missing verification as success.
"""

from __future__ import annotations

from dataclasses import dataclass
import subprocess
import time
from typing import Callable

import policy
from textutil import strip_control
from verify_gate import MAX_OUTPUT_CHARS, sanitized_tail

DEPLOY_DEFAULTS = {
    "enabled": False,
    "minTrust": "T3",
    "timeoutSeconds": 600,
    "verifyTimeoutSeconds": 600,
    "rollbackTimeoutSeconds": 600,
}
DEPLOY_STATES = ("running", "deployed", "failed", "rolled_back", "blocked")


@dataclass(frozen=True)
class DeployDecision:
    allowed: bool
    reasons: tuple[str, ...]
    command: str = ""
    verify_command: str = ""
    rollback_command: str = ""
    timeout_seconds: int = 600
    verify_timeout_seconds: int = 600
    rollback_timeout_seconds: int = 600


@dataclass(frozen=True)
class DeployResult:
    state: str
    detail: str
    exit_code: int
    output: str


def deploy_settings(config: dict) -> dict:
    settings = dict(DEPLOY_DEFAULTS)
    settings.update(config.get("deploy") or {})
    return settings


def project_deploy(config: dict, project: str) -> dict:
    entries = (config.get("deploy") or {}).get("projects") or {}
    value = entries.get(project)
    if value is None:
        lowered = str(project or "").lower()
        value = next(
            (item for key, item in entries.items() if str(key).lower() == lowered),
            None,
        )
    return dict(value or {})


def _positive_int(value, fallback: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return number if number > 0 else fallback


def _event_kinds(events: list[dict] | None) -> set[str]:
    return {str(event.get("kind") or "") for event in (events or [])}


def deploy_decision(ticket: dict, files: list[dict] | tuple | None, config: dict,
                    events: list[dict] | None = None) -> DeployDecision:
    settings = deploy_settings(config)
    entry = project_deploy(config, str(ticket.get("project") or ""))
    command = str(entry.get("deployCmd") or entry.get("deploy_cmd") or "").strip()
    verify = str(entry.get("verifyCmd") or entry.get("verify_cmd") or "").strip()
    rollback = str(entry.get("rollbackCmd") or entry.get("rollback_cmd") or "").strip()
    timeout = _positive_int(settings.get("timeoutSeconds"), 600)
    verify_timeout = _positive_int(settings.get("verifyTimeoutSeconds"), 600)
    rollback_timeout = _positive_int(settings.get("rollbackTimeoutSeconds"), 600)
    reasons: list[str] = []
    if not bool(settings.get("enabled", False)):
        reasons.append("deploy.enabled is false")
    risk = policy.effective_risk(ticket, files, config)
    trust = policy.effective_trust(ticket, config)
    if risk.tier == "high":
        reasons.append("high risk never deploys")
        reasons.extend(risk.reasons)
    else:
        try:
            minimum = policy.validate_trust_level(settings.get("minTrust") or "T3")
        except ValueError:
            minimum = "T3"
        if policy.TRUST_RANK[trust] < policy.TRUST_RANK[minimum]:
            reasons.append(f"deploy requires {minimum}+ (ticket trust {trust})")
    if not entry:
        reasons.append("project has no deploy configuration")
    if not command:
        reasons.append("deploy command is missing")
    if not verify:
        reasons.append("verify command is missing")
    if str(ticket.get("merge_state") or "").strip().lower() != "merged":
        reasons.append("pull request merge is not observed")
    if not str(ticket.get("merged_at") or "").strip() or not str(ticket.get("merge_commit") or "").strip():
        reasons.append("merge observation lacks mergedAt/merge commit")
    proof = str(ticket.get("proof") or "").strip()
    if not proof.startswith("[PASS]"):
        reasons.append("no [PASS] test proof")
    owned, owned_reason = policy.repo_owned_test_command(ticket)
    if not owned:
        reasons.append(owned_reason)
    verify_result = str(ticket.get("verify_result") or "").strip().upper()
    verify_source = str(ticket.get("verify_result_source") or "").strip().lower()
    verify_baseline = str(ticket.get("verify_result_baseline") or "").strip()
    reviewed_baseline = str(ticket.get("verify_baseline") or "").strip()
    if verify_result != "PASS":
        reasons.append(f"verification result is {verify_result or 'missing'}, not PASS")
    elif verify_source != "host":
        reasons.append(f"verification result source is {verify_source or 'missing'}, not host")
    elif not verify_baseline or verify_baseline != reviewed_baseline:
        reasons.append("verification result is not anchored to the reviewed tree")
    verdict = str(ticket.get("verify_verdict") or "").strip().upper()
    if verdict != "ACCEPT":
        reasons.append(f"reviewer verdict is {verdict or 'missing'}, not ACCEPT")
    if not str(ticket.get("verify_run_id") or "").strip():
        reasons.append("reviewer verdict is not anchored to a run")
    if not reviewed_baseline:
        reasons.append("reviewer verdict is not anchored to a tree")
    if ticket.get("requires_approval"):
        reasons.append("ticket requires human approval")
    if "forced" in _event_kinds(events):
        reasons.append("ticket has a forced human move")
    if policy.eval_required(files, config) and str(ticket.get("eval_result") or "").strip().upper() != "PASS":
        reasons.append("skill/rule/feature-map change requires a passing eval")
    return DeployDecision(
        not reasons,
        tuple(dict.fromkeys(reasons)),
        command, verify, rollback, timeout, verify_timeout, rollback_timeout,
    )


def _combine(texts: list[str]) -> str:
    clean = "\n".join(part for part in (sanitized_tail(text) for text in texts) if part)
    return clean[-MAX_OUTPUT_CHARS:]


def _output_text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value or "")


def _run_command(command: str, cwd: str, timeout: int, runner: Callable):
    started = time.monotonic()
    try:
        proc = runner(command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        raw = _output_text(getattr(exc, "output", "")) + "\n" + _output_text(getattr(exc, "stderr", ""))
        return False, -1, sanitized_tail(raw), f"timed out after {timeout}s ({elapsed} ms)", elapsed
    except OSError as exc:
        elapsed = max(0, int((time.monotonic() - started) * 1000))
        return False, -1, "", f"could not start: {type(exc).__name__}: {exc}", elapsed
    elapsed = max(0, int((time.monotonic() - started) * 1000))
    stderr = _output_text(getattr(proc, "stderr", ""))
    raw = _output_text(getattr(proc, "stdout", "")) + ("\n" + stderr if stderr else "")
    return proc.returncode == 0, int(proc.returncode), sanitized_tail(raw), f"exit {proc.returncode} ({elapsed} ms)", elapsed


def execute_deploy(decision: DeployDecision, cwd: str, *,
                   runner: Callable = subprocess.run) -> DeployResult:
    if not decision.allowed:
        return DeployResult("blocked", "; ".join(decision.reasons)[:1000], -1, "")
    outputs: list[str] = []

    def rollback(reason: str, exit_code: int) -> DeployResult:
        if not decision.rollback_command:
            return DeployResult("failed", f"{reason}; no rollback command configured", exit_code, _combine(outputs))
        ok, rcode, out, detail, _elapsed = _run_command(
            decision.rollback_command, cwd, decision.rollback_timeout_seconds, runner,
        )
        outputs.append(f"rollback:\n{out}" if out else "rollback: (no output)")
        if ok:
            return DeployResult("rolled_back", f"{reason}; rollback passed ({detail})", exit_code, _combine(outputs))
        return DeployResult(
            "failed", f"{reason}; rollback failed ({detail})", exit_code if exit_code >= 0 else rcode,
            _combine(outputs),
        )

    ok, code, out, detail, _elapsed = _run_command(
        decision.command, cwd, decision.timeout_seconds, runner,
    )
    outputs.append(f"deploy:\n{out}" if out else "deploy: (no output)")
    if not ok:
        return rollback(f"deploy failed ({detail})", code)
    ok, code, out, detail, _elapsed = _run_command(
        decision.verify_command, cwd, decision.verify_timeout_seconds, runner,
    )
    outputs.append(f"verify:\n{out}" if out else "verify: (no output)")
    if not ok:
        return rollback(f"deploy verification failed ({detail})", code)
    return DeployResult("deployed", f"deploy passed; verification passed ({detail})", 0, _combine(outputs))
