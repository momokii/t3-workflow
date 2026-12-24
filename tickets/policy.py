#!/usr/bin/env python3
"""Risk tier, trust level and the auto-merge gate.

Pure policy helpers: callers pass a ticket dict, changed files and the loaded config, so
the matrix is testable without a database, network or T3 CLI. Nothing here pushes or merges.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path

RISK_TIERS = ("low", "medium", "high")
TRUST_LEVELS = ("T0", "T1", "T2", "T3", "T4")
VERIFICATION_RESULTS = ("PASS", "FAIL", "BLOCKED")

TRUST_RANK = {name: position for position, name in enumerate(TRUST_LEVELS)}

# Conservative defaults: security, infrastructure, pipeline and data paths are high risk even
# if a ticket was filed as low. An explicit config `risk.protectedPaths` list replaces this
# default; the default is deliberately broad and documented in docs/autonomy.md.
DEFAULT_PROTECTED_PATHS = (
    ".github/**",
    "Dockerfile",
    "docker-compose.yml",
    "deploy/**",
    "migrations/**",
    "auth/**",
    "payment/**",
    "**/.env*",
    "config*.json",
    "cloudbuild.yaml",
    "compose.yaml",
)

# Agent-policy changes are eval-gated medium-risk work, not protected/high-risk paths:
# automation may merge them only with a passing eval (see eval_required below).

DEFAULT_EVAL_PATHS = (
    "AGENTS.md",
    ".agents/**",
    "skills/**",
    "prompts/**",
    "docs/features/**",
    "evals/**",
)


@dataclass(frozen=True)
class RiskDecision:
    tier: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class AutoMergeDecision:
    allowed: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)
    risk: RiskDecision = RiskDecision("high", ("unknown risk",))
    trust: str = "T0"
    auto_merge_enabled: bool = False


def validate_risk_tier(value, *, field_name: str = "risk_tier") -> str:
    text = str(value or "").strip().lower()
    if text not in RISK_TIERS:
        raise ValueError(f"{field_name} must be one of {', '.join(RISK_TIERS)}")
    return text


def validate_trust_level(value, *, field_name: str = "trust_level") -> str:
    text = str(value or "").strip().upper()
    if text not in TRUST_LEVELS:
        raise ValueError(f"{field_name} must be one of {', '.join(TRUST_LEVELS)}")
    return text


def validate_verification_result(value) -> str:
    text = str(value or "").strip().upper()
    if text not in VERIFICATION_RESULTS:
        raise ValueError(f"verification result must be one of {', '.join(VERIFICATION_RESULTS)}")
    return text


def default_risk_tier(config: dict) -> str:
    raw = ((config.get("risk") or {}).get("defaultTier") or "high")
    try:
        return validate_risk_tier(raw)
    except ValueError:
        return "high"


def project_trust_level(config: dict, project: str) -> str:
    trust = config.get("trust") or {}
    projects = trust.get("projects") or {}
    raw = projects.get(project)
    if raw is None:
        lowered = (project or "").lower()
        raw = next((value for key, value in projects.items() if str(key).lower() == lowered), None)
    if raw is None:
        raw = trust.get("default") or "T0"
    try:
        return validate_trust_level(raw)
    except ValueError:
        return "T0"


def promote_project_trust(config_path: str | Path, project: str, level: str, reason: str = "") -> dict:
    """Manual trust promotion: validate, update config atomically, return old/new.

    The caller records the audit row; config is the authority the gate reads.
    """
    path = Path(config_path)
    config = json.loads(path.read_text(encoding="utf-8"))
    trust = config.setdefault("trust", {})
    projects = trust.setdefault("projects", {})
    old = project_trust_level(config, project)
    new = validate_trust_level(level)
    projects[project] = new
    temporary = path.with_name(path.name + ".tmp")
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    temporary.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    os.chmod(temporary, mode)
    os.replace(temporary, path)
    return {"project": project, "old": old, "new": new, "reason": str(reason or "")}


def clamp_trust(level: str, configured: str) -> str:
    """A ticket may lower the project level, never raise it."""
    requested = str(level or configured).strip().upper()
    ceiling = str(configured or "T0").strip().upper()
    if requested not in TRUST_LEVELS:
        requested = ceiling
    if ceiling not in TRUST_LEVELS:
        ceiling = "T0"
    return requested if TRUST_RANK[requested] <= TRUST_RANK[ceiling] else ceiling


def effective_trust(ticket: dict, config: dict) -> str:
    configured = project_trust_level(config, ticket.get("project", ""))
    return clamp_trust(ticket.get("trust_level") or configured, configured)


def _normalise(path: str) -> str:
    value = str(path or "").replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value.lstrip("/")


def path_matches(path: str, pattern: str) -> bool:
    path = _normalise(path)
    pattern = _normalise(str(pattern or ""))
    if not pattern:
        return False
    if fnmatchcase(path, pattern):
        return True
    # A leading **/ means "anywhere in the tree"; fnmatch's * already crosses slashes,
    # so also test the suffix without the marker.
    if pattern.startswith("**/") and fnmatchcase(path, pattern[3:]):
        return True
    if pattern.endswith("/**"):
        prefix = pattern[:-3].rstrip("/")
        return path == prefix or path.startswith(prefix + "/")
    return False


def protected_patterns(config: dict) -> tuple[str, ...]:
    raw = (config.get("risk") or {}).get("protectedPaths")
    if isinstance(raw, list):
        return tuple(str(item) for item in raw if str(item).strip())
    return DEFAULT_PROTECTED_PATHS


def _file_paths(files: list | tuple | None) -> list[str]:
    paths = []
    for item in files or []:
        path = item.get("path") if isinstance(item, dict) else item
        if str(path or "").strip():
            paths.append(str(path).strip())
    return paths


def effective_risk(ticket: dict, files: list | tuple | None, config: dict) -> RiskDecision:
    """A protected path can only raise the ticket tier, never lower it."""
    raw = str(ticket.get("risk_tier") or default_risk_tier(config)).strip().lower()
    tier = raw if raw in RISK_TIERS else "high"
    reasons: list[str] = []
    if tier == "high":
        reasons.append("ticket risk tier is high")
    for path in _file_paths(files):
        for pattern in protected_patterns(config):
            if path_matches(path, pattern):
                tier = "high"
                reasons.append(f"protected path {path} matches {pattern}")
                break
    return RiskDecision(tier, tuple(dict.fromkeys(reasons)))


def eval_required_paths(config: dict) -> tuple[str, ...]:
    raw = (config.get("evals") or {}).get("requiredPaths")
    if isinstance(raw, list):
        return tuple(str(item) for item in raw if str(item).strip())
    return DEFAULT_EVAL_PATHS


def eval_required(files: list | tuple | None, config: dict) -> bool:
    return any(
        path_matches(path, pattern)
        for path in _file_paths(files)
        for pattern in eval_required_paths(config)
    )


def repo_owned_test_command(ticket: dict) -> tuple[bool, str]:
    """Auto-merge proof must be declared by the repo/human, never discovered by the dev agent."""
    command = str(ticket.get("test_cmd") or "").strip()
    if not command:
        return False, "no repo-owned test_cmd"
    try:
        discovery = int(ticket.get("test_discovery") or 0)
    except (TypeError, ValueError):
        discovery = 0
    if discovery == 2:
        return False, "test command was auto-discovered by the agent"
    return True, ""


def _min_trust(risk: str) -> str:
    return "T2" if risk == "low" else "T3"


def _event_kinds(events: list[dict] | None) -> set[str]:
    return {str(event.get("kind") or "") for event in (events or [])}


def auto_merge_decision(ticket: dict, files: list | tuple | None, config: dict,
                        events: list[dict] | None = None) -> AutoMergeDecision:
    """Matrix + evidence gate. Default off; high is never auto-mergeable."""
    release = config.get("release") or {}
    auto_cfg = release.get("autoMerge") or {}
    enabled = bool(auto_cfg.get("enabled", False))
    risk = effective_risk(ticket, files, config)
    trust = effective_trust(ticket, config)
    reasons: list[str] = []
    if not enabled:
        reasons.append("release.autoMerge.enabled is false")
    if not bool((config.get("verification") or {}).get("enabled", True)):
        reasons.append("verification.enabled is false")
    if not bool((release.get("pullRequest") or {}).get("enabled", False)):
        reasons.append("release.pullRequest.enabled is false")
    if risk.tier == "high":
        reasons.append("high risk never auto-merges")
        if risk.reasons:
            reasons.extend(risk.reasons)
    elif TRUST_RANK[trust] < TRUST_RANK[_min_trust(risk.tier)]:
        reasons.append(f"{risk.tier} risk requires {_min_trust(risk.tier)}+ (ticket trust {trust})")
    if ticket.get("requires_approval"):
        reasons.append("ticket requires human approval")
    if "forced" in _event_kinds(events):
        reasons.append("ticket has a forced human move")
    proof = str(ticket.get("proof") or "").strip()
    if not proof.startswith("[PASS]"):
        reasons.append("no [PASS] test proof")
    if not str(ticket.get("commit_sha") or "").strip():
        reasons.append("no recorded release commit")
    if not bool(ticket.get("change_recorded")):
        reasons.append("release change set was not captured")
    owned, owned_reason = repo_owned_test_command(ticket)
    if not owned:
        reasons.append(owned_reason)
    verify_result = str(ticket.get("verify_result") or "").strip().upper()
    if verify_result != "PASS":
        reasons.append(f"verification result is {verify_result or 'missing'}, not PASS")
    else:
        source = str(ticket.get("verify_result_source") or "").strip().lower()
        if source != "host":
            reasons.append(f"verification result source is {source or 'missing'}, not host")
        else:
            result_baseline = str(ticket.get("verify_result_baseline") or "").strip()
            reviewed_baseline = str(ticket.get("verify_baseline") or "").strip()
            if not result_baseline or result_baseline != reviewed_baseline:
                reasons.append("verification result is not anchored to the reviewed tree")
    verdict = str(ticket.get("verify_verdict") or "").strip().upper()
    if verdict != "ACCEPT":
        reasons.append(f"reviewer verdict is {verdict or 'missing'}, not ACCEPT")
    if not str(ticket.get("verify_run_id") or "").strip():
        reasons.append("reviewer verdict is not anchored to a run")
    if not str(ticket.get("verify_baseline") or "").strip():
        reasons.append("reviewer verdict is not anchored to a tree")
    if eval_required(files, config) and str(ticket.get("eval_result") or "").strip().upper() != "PASS":
        reasons.append("skill/rule/feature-map change requires a passing eval")
    return AutoMergeDecision(not reasons, tuple(dict.fromkeys(reasons)), risk, trust, enabled)
