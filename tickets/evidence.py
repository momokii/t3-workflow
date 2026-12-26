#!/usr/bin/env python3
"""Structured evidence bundle for a ticket's release.

The manifest is JSON so a report, a CI job or a human can read the same facts. Prosa
from the dev agent stays in Result; this file carries host proof, reviewer facts, eval,
changed files and artifact paths/hashes.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import policy
from textutil import strip_control

HOME = Path.home()
EVIDENCE_DIR = Path(os.environ.get("T3_EVIDENCE_DIR", HOME / ".local/state/t3-workflow/evidence"))


def evidence_dir() -> Path:
    if os.environ.get("T3_EVIDENCE_DIR"):
        return Path(os.environ["T3_EVIDENCE_DIR"])
    # A test pointing reports at a temp directory must also keep evidence there.
    if os.environ.get("T3_REPORTS_DIR"):
        return Path(os.environ["T3_REPORTS_DIR"]).parent / "evidence"
    return EVIDENCE_DIR


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: str | Path) -> str:
    """SHA-256 of a real file; an absent/unreadable path has no hash, never a fake one."""
    try:
        target = Path(path).expanduser()
        if not target.is_file():
            return ""
        digest = hashlib.sha256()
        with target.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return ""


def add_artifact(store, ticket_id: str, kind: str, path: str, produced_by: str = "host",
                 build_sha: str = "") -> dict:
    clean_kind = str(kind or "").strip().lower() or "artifact"
    clean_path = str(path or "").strip()
    if not clean_path:
        raise ValueError("artifact path is required")
    digest = sha256_file(clean_path)
    return store.add_evidence_artifact(
        ticket_id, clean_kind, clean_path, digest, produced_by=produced_by, build_sha=build_sha,
    )


def _optional_int(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _first_artifact(artifacts: list[dict], kind: str) -> dict | None:
    for item in artifacts:
        if item.get("kind") == kind:
            return {
                "kind": item["kind"],
                "path": item["path"],
                "sha256": item.get("sha256") or "",
                "produced_by": item.get("produced_by") or "",
                "build_sha": item.get("build_sha") or "",
            }
    return None


def build_manifest(store, ticket_id: str, config: dict) -> dict:
    ticket = store.get(ticket_id)
    artifacts = store.evidence_artifacts(ticket_id)
    files = store.changed_files(ticket)
    owned, owned_reason = policy.repo_owned_test_command(ticket)
    merge = {
        "state": ticket.get("merge_state") or "",
        "detail": strip_control(ticket.get("merge_detail") or ""),
        "checks": strip_control(ticket.get("merge_checks") or ""),
        "checked_at": ticket.get("merge_checked_at") or "",
        "merged_at": ticket.get("merged_at") or "",
        "commit": ticket.get("merge_commit") or "",
        "attempts": int(ticket.get("merge_poll_attempts") or 0),
        "errors": int(ticket.get("merge_poll_errors") or 0),
        "poll_started_at": ticket.get("merge_poll_started_at") or "",
    }
    deploy_exit = _optional_int(ticket.get("deploy_exit_code"))
    deploy = {
        "state": ticket.get("deploy_state") or "",
        "detail": strip_control(ticket.get("deploy_detail") or ""),
        "command": strip_control(ticket.get("deploy_command") or ""),
        "output": strip_control(ticket.get("deploy_output") or ""),
        "commit": ticket.get("deploy_commit") or "",
        "started_at": ticket.get("deploy_started_at") or "",
        "finished_at": ticket.get("deploy_finished_at") or "",
        "exit_code": deploy_exit,
        "attempts": int(ticket.get("deploy_attempts") or 0),
    }
    manifest = {
        "schema": 1,
        "generated_at": now(),
        "ticket": {
            "id": ticket["id"],
            "title": strip_control(ticket["title"]),
            "project": ticket["project"],
            "status": ticket["status"],
            "risk_tier": policy.effective_risk(ticket, files, config).tier,
            "risk_reasons": list(policy.effective_risk(ticket, files, config).reasons),
            "trust_level": policy.effective_trust(ticket, config),
        },
        "verify_command": {
            "command": ticket.get("test_cmd") or "",
            "repo_owned": owned,
            "reason": owned_reason,
            "discovery": int(ticket.get("test_discovery") or 0),
        },
        "test": {
            "proof": strip_control(ticket.get("proof") or ""),
            "passed": (ticket.get("proof") or "").strip().startswith("[PASS]"),
        },
        "commit": {
            "sha": ticket.get("commit_sha") or "",
            "start_sha": ticket.get("start_sha") or "",
            "branch": ticket.get("branch") or "",
            "compare_url": ticket.get("pr_url") or "",
            "changed_files": files,
            "stat": ticket.get("change_stat") or "",
            "change_recorded": bool(ticket.get("change_recorded")),
        },
        "verification": {
            "result": ticket.get("verify_result") or "",
            "detail": strip_control(ticket.get("verify_result_detail") or ""),
            "findings": strip_control(ticket.get("verify_findings") or ""),
            "infra_attempts": int(ticket.get("verify_infra_attempts") or 0),
            "reviewer_verdict": ticket.get("verify_verdict") or "",
            "reviewer_provider": ticket.get("verify_provider") or "",
            "reviewer_model": ticket.get("verify_model") or "",
            "reviewer_thread": ticket.get("verify_thread_id") or "",
            "reviewer_run": ticket.get("verify_run_id") or "",
            "tree_fingerprint": ticket.get("verify_baseline") or "",
            "attempt": int(ticket.get("verify_attempt") or 0),
            "source": ticket.get("verify_result_source") or "",
            "command": ticket.get("verify_result_command") or "",
            "exit_code": _optional_int(ticket.get("verify_result_exit_code")),
            "duration_ms": _optional_int(ticket.get("verify_result_duration_ms")),
            "output": strip_control(ticket.get("verify_result_output") or ""),
            "baseline": ticket.get("verify_result_baseline") or "",
            "recorded_at": ticket.get("verify_result_at") or "",
        },
        "merge": merge,
        "deploy": deploy,
        "eval": {
            "result": ticket.get("eval_result") or "",
            "report_path": ticket.get("eval_report_path") or "",
        },
        "artifacts": [
            {
                "kind": item["kind"],
                "path": item["path"],
                "sha256": item.get("sha256") or "",
                "produced_by": item.get("produced_by") or "",
                "build_sha": item.get("build_sha") or "",
            }
            for item in artifacts
        ],
        "feature_map": _first_artifact(artifacts, "feature-map"),
        "ci": _first_artifact(artifacts, "ci"),
        "quality_artifacts": [
            item for item in artifacts
            if item.get("kind") in ("scan", "sast", "dependency", "sbom", "perf", "a11y", "screenshot")
        ],
        "auto_merge": {
            "status": ticket.get("auto_merge_status") or "",
            "detail": ticket.get("auto_merge_detail") or "",
            "pull_request_url": ticket.get("pull_request_url") or "",
            "pull_request_number": int(ticket.get("pull_request_number") or 0),
        },
    }
    return manifest


def write_manifest(store, ticket_id: str, config: dict) -> str:
    manifest = build_manifest(store, ticket_id, config)
    target_dir = evidence_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{ticket_id}.json"
    text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)
    store.set_evidence_path(ticket_id, str(target))
    return str(target)


def load_manifest(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None
