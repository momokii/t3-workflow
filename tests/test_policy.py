#!/usr/bin/env python3
"""Risk tier, trust level, protected paths and the auto-merge matrix."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from policy import (  # noqa: E402
    AutoMergeDecision,
    auto_merge_decision,
    effective_risk,
    effective_trust,
    eval_required,
    path_matches,
    repo_owned_test_command,
    validate_risk_tier,
    validate_trust_level,
    validate_verification_result,
)


def config(**overrides):
    base = {
        "release": {
            "enabled": True,
            "pullRequest": {"enabled": True},
            "autoMerge": {"enabled": True},
        },
        "trust": {"default": "T0", "projects": {"t3-workflow": "T2"}},
    }
    base.update(overrides)
    return base


def ticket(**overrides):
    base = {
        "id": "T-0001",
        "project": "t3-workflow",
        "risk_tier": "low",
        "trust_level": "T2",
        "requires_approval": 0,
        "test_cmd": "make check",
        "test_discovery": 0,
        "proof": "[PASS] 2026-12-07T00:00:00+00:00\nok",
        "commit_sha": "abc123",
        "change_recorded": 1,
        "verify_result": "PASS",
        "verify_result_source": "host",
        "verify_result_baseline": "abc",
        "verify_verdict": "ACCEPT",
        "verify_run_id": "run-1",
        "verify_baseline": "abc",
        "eval_result": "",
    }
    base.update(overrides)
    return base


class ValidationTests(unittest.TestCase):
    def test_risk_and_trust_values_are_closed_sets(self) -> None:
        self.assertEqual(validate_risk_tier("LOW"), "low")
        self.assertEqual(validate_trust_level("t3"), "T3")
        self.assertEqual(validate_verification_result("blocked"), "BLOCKED")
        for value in ("", "critical", "T5", "unknown"):
            with self.assertRaises(ValueError):
                validate_risk_tier(value)
        for value in ("", "T9", "high"):
            with self.assertRaises(ValueError):
                validate_trust_level(value)
        with self.assertRaises(ValueError):
            validate_verification_result("ACCEPT")

    def test_protected_paths_match_defaults_and_custom_patterns(self) -> None:
        self.assertTrue(path_matches(".github/workflows/check.yml", ".github/**"))
        self.assertTrue(path_matches(".env.production", "**/.env*"))
        self.assertTrue(path_matches("deploy/docker/smoke.sh", "deploy/**"))
        self.assertFalse(path_matches("docs/readme.md", "deploy/**"))
        self.assertNotIn("deploy/README.md", (".github/**",))


class RiskTrustTests(unittest.TestCase):
    def test_unknown_risk_is_conservative_high(self) -> None:
        decision = effective_risk({"risk_tier": "nonsense"}, [], config())
        self.assertEqual(decision.tier, "high")

    def test_protected_path_raises_low_to_high_even_with_owner_override(self) -> None:
        decision = effective_risk(
            {"risk_tier": "low"}, [{"status": "M", "path": ".github/workflows/check.yml"}],
            config(),
        )
        renamed = effective_risk(
            {"risk_tier": "low"},
            [{"status": "R100", "path": "Dockerfile"}, {"status": "R100", "path": "docker.old"}],
            config(),
        )
        self.assertEqual(renamed.tier, "high")
        self.assertEqual(decision.tier, "high")
        self.assertTrue(any(".github/workflows/check.yml" in reason for reason in decision.reasons))
        cfg = config(risk={"defaultTier": "low", "protectedPaths": ["custom/**"]})
        self.assertEqual(effective_risk({"risk_tier": "low"}, [{"path": "custom/x"}], cfg).tier, "high")
        self.assertEqual(effective_risk({"risk_tier": "low"}, [{"path": ".github/x"}], cfg).tier, "low")

    def test_trust_can_be_lowered_by_ticket_never_raised(self) -> None:
        cfg = config(trust={"default": "T0", "projects": {"t3-workflow": "T2"}})
        self.assertEqual(effective_trust({"project": "t3-workflow", "trust_level": "T3"}, cfg), "T2")
        self.assertEqual(effective_trust({"project": "t3-workflow", "trust_level": "T1"}, cfg), "T1")
        self.assertEqual(effective_trust({"project": "other", "trust_level": "T4"}, cfg), "T0")

    def test_eval_is_required_only_for_skill_rule_feature_map_paths(self) -> None:
        cfg = config()
        self.assertTrue(eval_required([{"path": "AGENTS.md"}], cfg))
        self.assertTrue(eval_required([{"path": "skills/verify/SKILL.md"}], cfg))
        self.assertTrue(eval_required([{"path": "docs/features/login.md"}], cfg))
        self.assertFalse(eval_required([{"path": "tickets/store.py"}], cfg))

    def test_repo_owned_command_rejects_discovered_and_empty(self) -> None:
        self.assertEqual(repo_owned_test_command({"test_cmd": "make check"}), (True, ""))
        ok, reason = repo_owned_test_command({"test_cmd": "make check", "test_discovery": 2})
        self.assertFalse(ok)
        self.assertIn("auto-discovered", reason)
        self.assertFalse(repo_owned_test_command({"test_cmd": ""})[0])


class MatrixTests(unittest.TestCase):
    def test_auto_merge_is_off_by_default(self) -> None:
        cfg = config(release={"enabled": True, "pullRequest": {"enabled": True}, "autoMerge": {}})
        decision = auto_merge_decision(ticket(), [], cfg)
        self.assertIsInstance(decision, AutoMergeDecision)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("enabled is false" in reason for reason in decision.reasons))

    def test_low_t2_allowed_but_low_t1_and_medium_t2_refused(self) -> None:
        cfg = config()
        self.assertTrue(auto_merge_decision(ticket(), [], cfg).allowed)
        low_t1 = auto_merge_decision(ticket(trust_level="T1"), [], cfg)
        self.assertFalse(low_t1.allowed)
        self.assertTrue(any("requires T2" in reason for reason in low_t1.reasons))
        cfg3 = config(trust={"default": "T0", "projects": {"t3-workflow": "T3"}})
        medium_t3 = auto_merge_decision(ticket(risk_tier="medium", trust_level="T3"), [], cfg3)
        self.assertTrue(medium_t3.allowed)
        cfg2 = config()
        medium_t2 = auto_merge_decision(ticket(risk_tier="medium"), [], cfg2)
        self.assertFalse(medium_t2.allowed)
        self.assertTrue(any("requires T3" in reason for reason in medium_t2.reasons))

    def test_high_risk_never_auto_merges_even_at_t4(self) -> None:
        cfg = config(trust={"default": "T4", "projects": {"t3-workflow": "T4"}})
        decision = auto_merge_decision(ticket(risk_tier="high", trust_level="T4"), [], cfg)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("high risk" in reason for reason in decision.reasons))

    def test_protected_path_blocks_even_low_t2(self) -> None:
        decision = auto_merge_decision(ticket(), [{"path": ".github/workflows/check.yml"}], config())
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.risk.tier, "high")

    def test_each_evidence_gate_can_refuse(self) -> None:
        cfg = config()
        cases = [
            (ticket(requires_approval=1), [], [], "requires human approval"),
            (ticket(), [], [{"kind": "forced"}], "forced human move"),
            (ticket(proof="[FAIL]"), [], [], "no [PASS]"),
            (ticket(commit_sha=""), [], [], "no recorded release commit"),
            (ticket(change_recorded=0), [], [], "change set was not captured"),
            (ticket(test_cmd=""), [], [], "repo-owned"),
            (ticket(test_discovery=2), [], [], "auto-discovered"),
            (ticket(verify_result="BLOCKED"), [], [], "not PASS"),
            (ticket(verify_verdict="REJECT"), [], [], "not ACCEPT"),
            (ticket(verify_run_id=""), [], [], "anchored to a run"),
            (ticket(verify_baseline=""), [], [], "anchored to a tree"),
        ]
        for tkt, files, events, needle in cases:
            decision = auto_merge_decision(tkt, files, cfg, events)
            self.assertFalse(decision.allowed, needle)
            self.assertTrue(any(needle in reason for reason in decision.reasons), (needle, decision.reasons))

    def test_manual_or_unanchored_verification_refuses_auto_merge(self) -> None:
        cfg = config()
        manual = auto_merge_decision(ticket(verify_result_source="manual"), [], cfg)
        self.assertFalse(manual.allowed)
        self.assertTrue(any("not host" in reason for reason in manual.reasons), manual.reasons)
        unanchored = auto_merge_decision(
            ticket(verify_result_baseline="other-tree"), [], cfg
        )
        self.assertFalse(unanchored.allowed)
        self.assertTrue(
            any("not anchored to the reviewed tree" in reason for reason in unanchored.reasons),
            unanchored.reasons,
        )
        self.assertTrue(auto_merge_decision(ticket(), [], cfg).allowed)

    def test_disabled_verification_blocks_auto_merge_even_with_stale_host_pass(self) -> None:
        cfg = config(verification={"enabled": False})
        decision = auto_merge_decision(ticket(), [], cfg)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("verification.enabled is false" in reason for reason in decision.reasons),
                        decision.reasons)
        cfg_on = config(verification={"enabled": True})
        self.assertTrue(auto_merge_decision(ticket(), [], cfg_on).allowed)

    def test_eval_change_requires_passing_eval(self) -> None:
        cfg = config()
        files = [{"path": "skills/verify/SKILL.md"}]
        no_eval = auto_merge_decision(ticket(), files, cfg)
        self.assertFalse(no_eval.allowed)
        self.assertTrue(any("requires a passing eval" in reason for reason in no_eval.reasons))
        with_eval = auto_merge_decision(ticket(eval_result="PASS"), files, cfg)
        self.assertTrue(with_eval.allowed)

    def test_pull_request_disabled_refuses_auto_merge(self) -> None:
        cfg = config(release={"enabled": True, "pullRequest": {"enabled": False}, "autoMerge": {"enabled": True}})
        decision = auto_merge_decision(ticket(), [], cfg)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("pullRequest" in reason for reason in decision.reasons))


if __name__ == "__main__":
    unittest.main(verbosity=2)
