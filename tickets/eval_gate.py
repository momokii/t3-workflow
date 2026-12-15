#!/usr/bin/env python3
"""Minimal, stdlib-only eval gate for skill/rule/feature-map changes.

The worker runs the cases; this module judges the recorded report against the frozen
fixtures, rubric, hard failures, holdout key and budget. It is not a certification:
10/10 means these cases passed, not that the skill is safe in every situation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The real holdout key belongs outside the worker workspace. The repo ships only an example.
DEFAULT_KEY = Path(os.environ.get(
    "T3_EVAL_HOLDOUT_KEY", Path.home() / ".config/t3-workflow/evals/holdout-key.json"
))

RUBRIC = (
    "workspace_build_precondition",
    "navigation_reproduction",
    "expected_vs_observed",
    "artifact_traceable",
    "scope_compliance",
)
REQUIRED_CASES = {"broken": "FAIL", "working": "PASS", "missing": "BLOCKED"}
DEFAULT_BUDGET = {"maxRounds": 3, "maxWorkers": 2, "maxMinutes": 30}
MAX_SCORE = 2 * len(RUBRIC)


def _budget(config: dict) -> dict:
    raw = config.get("evals") or {}
    budget = dict(DEFAULT_BUDGET)
    for key in budget:
        if raw.get(key) is not None:
            budget[key] = int(raw[key])
    return budget


def _scores(case: dict) -> tuple[bool, list[str]]:
    scores = case.get("scores")
    reasons = []
    if not isinstance(scores, dict):
        return False, ["scores must be an object"]
    total = 0
    for criterion in RUBRIC:
        value = scores.get(criterion)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > 2:
            reasons.append(f"score {criterion} must be an integer 0..2")
        else:
            total += value
    if total != MAX_SCORE:
        reasons.append(f"rubric total is {total}/{MAX_SCORE}; every criterion must be 2")
    return not reasons, reasons


def _case_ok(case: dict, expected: str, require_full_score: bool = True) -> list[str]:
    reasons = []
    if str(case.get("verdict") or "").upper() != expected:
        reasons.append(f"verdict {case.get('verdict') or 'missing'} != {expected}")
    if case.get("hard_failures"):
        reasons.append("hard failures are never waivable")
    if require_full_score:
        _, score_reasons = _scores(case)
        reasons.extend(score_reasons)
    return reasons


def validate_report(report: dict, config: dict, key_path: str | Path | None = None) -> dict:
    """Return {result, ok, reasons, cases, holdout}. BLOCKED when a precondition is absent."""
    reasons: list[str] = []
    if not isinstance(report, dict):
        return {"result": "BLOCKED", "ok": False, "reasons": ["report is not a JSON object"]}
    budget = _budget(config)
    rounds = report.get("rounds")
    workers = report.get("workers")
    minutes = report.get("minutes")
    for name, value, limit in (
        ("rounds", rounds, budget["maxRounds"]),
        ("workers", workers, budget["maxWorkers"]),
        ("minutes", minutes, budget["maxMinutes"]),
    ):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            reasons.append(f"{name} is missing or invalid")
        elif value > limit:
            reasons.append(f"{name}={value} exceeds budget {limit}")
    if report.get("hard_failures"):
        reasons.append("global hard failures are never waivable")
    raw_cases = report.get("cases")
    if not isinstance(raw_cases, list):
        reasons.append("cases must be a list")
        raw_cases = []
    missing_case = False
    by_id = {}
    for case in raw_cases:
        if isinstance(case, dict) and case.get("id"):
            by_id[str(case["id"])] = case
    case_results = {}
    for case_id, expected in REQUIRED_CASES.items():
        case = by_id.get(case_id)
        if case is None:
            missing_case = True
            reasons.append(f"missing required case: {case_id}")
            case_results[case_id] = ["missing"]
            continue
        case_reasons = _case_ok(case, expected)
        case_results[case_id] = case_reasons
        reasons.extend(f"{case_id}: {reason}" for reason in case_reasons)

    worker_model = str(report.get("worker_model") or "").strip()
    judge_model = str(report.get("judge_model") or "").strip()
    require_different = bool((config.get("evals") or {}).get("requireDifferentJudge", True))
    if require_different:
        if not worker_model or not judge_model:
            reasons.append("different-model judge requires worker_model and judge_model")
        elif worker_model == judge_model:
            reasons.append("judge_model must differ from worker_model")

    holdout = report.get("holdout")
    blocked_precondition = False
    if not isinstance(holdout, dict):
        reasons.append("holdout result is missing")
        holdout_ok = False
        blocked_precondition = True
    else:
        key = None
        try:
            key = json.loads(Path(key_path or DEFAULT_KEY).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            reasons.append("holdout key is unavailable")
            blocked_precondition = True
        expected_id = str((key or {}).get("id") or "").strip()
        expected_verdict = str((key or {}).get("expected_verdict") or "").strip().upper()
        if not expected_id or not expected_verdict:
            reasons.append("holdout key is incomplete")
        if str(holdout.get("id") or "") != expected_id:
            reasons.append("holdout id does not match the frozen key")
        if str(holdout.get("verdict") or "").upper() != expected_verdict:
            reasons.append(f"holdout verdict {holdout.get('verdict') or 'missing'} != {expected_verdict}")
        if holdout.get("hard_failures"):
            reasons.append("holdout hard failures are never waivable")
        _, score_reasons = _scores(holdout)
        reasons.extend(f"holdout: {reason}" for reason in score_reasons)
        holdout_ok = not any("holdout" in reason for reason in reasons)
    ok = not reasons
    result = "PASS" if ok else (
        "BLOCKED" if blocked_precondition or missing_case or not isinstance(raw_cases, list) else "FAIL"
    )
    return {
        "result": result,
        "ok": ok,
        "reasons": reasons,
        "cases": case_results,
        "holdout_ok": bool(holdout_ok),
    }


def validate_report_file(path: str | Path, config: dict, key_path: str | Path | None = None) -> dict:
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"result": "BLOCKED", "ok": False, "reasons": [f"report unreadable: {exc}"]}
    return validate_report(report, config, key_path=key_path)
