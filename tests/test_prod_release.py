#!/usr/bin/env python3
"""Post-merge production deploy gate and bounded execution helpers."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

import prod_release  # noqa: E402


def config(**overrides):
    base = {
        "deploy": {
            "enabled": True,
            "minTrust": "T3",
            "timeoutSeconds": 5,
            "verifyTimeoutSeconds": 5,
            "rollbackTimeoutSeconds": 5,
            "projects": {
                "demo": {
                    "deployCmd": "deploy-production",
                    "verifyCmd": "verify-production",
                    "rollbackCmd": "rollback-production",
                }
            },
        },
        "trust": {"default": "T0", "projects": {"demo": "T3"}},
    }
    base.update(overrides)
    return base


def ticket(**overrides):
    base = {
        "id": "T-0001",
        "project": "demo",
        "status": "done",
        "risk_tier": "low",
        "trust_level": "T3",
        "test_cmd": "make check",
        "test_discovery": 0,
        "proof": "[PASS] 2026-12-24T00:00:00+00:00\nok",
        "merge_state": "merged",
        "merged_at": "2026-12-24T01:00:00+00:00",
        "merge_commit": "a" * 40,
        "verify_result": "PASS",
        "verify_result_source": "host",
        "verify_result_baseline": "tree-1",
        "verify_baseline": "tree-1",
        "verify_verdict": "ACCEPT",
        "verify_run_id": "run-1",
        "requires_approval": 0,
        "eval_result": "",
    }
    base.update(overrides)
    return base


class DeployDecisionTests(unittest.TestCase):
    def test_default_off_and_high_risk_never_deploy(self) -> None:
        off = prod_release.deploy_decision(ticket(), [], {"deploy": {"enabled": False}})
        self.assertFalse(off.allowed)
        self.assertTrue(any("deploy.enabled is false" in r for r in off.reasons))
        cfg = config()
        high = prod_release.deploy_decision(ticket(risk_tier="high"), [], cfg)
        self.assertFalse(high.allowed)
        self.assertTrue(any("high risk never deploys" in r for r in high.reasons))
        protected = prod_release.deploy_decision(ticket(), [{"path": ".github/workflows/check.yml"}], cfg)
        self.assertFalse(protected.allowed)
        self.assertTrue(any("high risk never deploys" in r for r in protected.reasons))

    def test_requires_trust_merge_observation_and_host_verification(self) -> None:
        cfg = config()
        low_trust = prod_release.deploy_decision(ticket(trust_level="T2"), [], cfg)
        self.assertFalse(low_trust.allowed)
        self.assertTrue(any("requires T3" in r for r in low_trust.reasons))
        unmerged = prod_release.deploy_decision(ticket(merge_state="pending"), [], cfg)
        self.assertFalse(unmerged.allowed)
        self.assertTrue(any("merge is not observed" in r for r in unmerged.reasons))
        manual = prod_release.deploy_decision(ticket(verify_result_source="manual"), [], cfg)
        self.assertFalse(manual.allowed)
        self.assertTrue(any("not host" in r for r in manual.reasons))
        mismatched = prod_release.deploy_decision(
            ticket(verify_result_baseline="other-tree"), [], cfg
        )
        self.assertFalse(mismatched.allowed)
        self.assertTrue(any("not anchored to the reviewed tree" in r for r in mismatched.reasons))

    def test_missing_project_commands_and_eval_are_refused(self) -> None:
        cfg = config()
        missing_cmd = config(deploy={"enabled": True, "projects": {"demo": {"deployCmd": "d"}}})
        decision = prod_release.deploy_decision(ticket(), [], missing_cmd)
        self.assertFalse(decision.allowed)
        self.assertTrue(any("verify command is missing" in r for r in decision.reasons))
        missing_project = prod_release.deploy_decision(ticket(project="other"), [], cfg)
        self.assertFalse(missing_project.allowed)
        self.assertTrue(any("no deploy configuration" in r for r in missing_project.reasons))
        skills = [{"path": "skills/verify/SKILL.md"}]
        no_eval = prod_release.deploy_decision(ticket(), skills, cfg)
        self.assertFalse(no_eval.allowed)
        self.assertTrue(any("requires a passing eval" in r for r in no_eval.reasons))
        with_eval = prod_release.deploy_decision(ticket(eval_result="PASS"), skills, cfg)
        self.assertTrue(with_eval.allowed, with_eval.reasons)

    def test_complete_gate_allows_deploy(self) -> None:
        decision = prod_release.deploy_decision(ticket(), [], config())
        self.assertTrue(decision.allowed, decision.reasons)
        self.assertEqual(decision.command, "deploy-production")
        self.assertEqual(decision.verify_command, "verify-production")
        self.assertEqual(decision.rollback_command, "rollback-production")


class DeployExecutionTests(unittest.TestCase):
    @staticmethod
    def decision(**cfg_overrides):
        return prod_release.deploy_decision(ticket(), [], config(**cfg_overrides))

    def test_deploy_then_verify_success(self) -> None:
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, f"{command} ok\n", "")

        result = prod_release.execute_deploy(self.decision(), "/work/repo", runner=runner)
        self.assertEqual(result.state, "deployed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual([c[0] for c in calls], ["deploy-production", "verify-production"])
        self.assertTrue(all(c[1]["shell"] and c[1]["cwd"] == "/work/repo" for c in calls))
        self.assertIn("deploy-production ok", result.output)
        self.assertIn("verify-production ok", result.output)

    def test_deploy_failure_runs_rollback(self) -> None:
        calls = []

        def runner(command, **kwargs):
            calls.append(command)
            code = 4 if command == "deploy-production" else 0
            return subprocess.CompletedProcess(command, code, "", "deploy broke\n")

        result = prod_release.execute_deploy(self.decision(), "/work/repo", runner=runner)
        self.assertEqual(result.state, "rolled_back")
        self.assertEqual(result.exit_code, 4)
        self.assertEqual(calls, ["deploy-production", "rollback-production"])
        self.assertIn("deploy broke", result.output)

    def test_verify_failure_runs_rollback_and_missing_rollback_fails(self) -> None:
        calls = []

        def runner(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 3 if command == "verify-production" else 0, "bad verify\n", "")

        result = prod_release.execute_deploy(self.decision(), "/work/repo", runner=runner)
        self.assertEqual(result.state, "rolled_back")
        self.assertEqual(result.exit_code, 3)
        self.assertEqual(calls, ["deploy-production", "verify-production", "rollback-production"])

        no_rollback = config(deploy={
            "enabled": True,
            "projects": {"demo": {"deployCmd": "deploy-production", "verifyCmd": "verify-production"}},
        })
        calls.clear()
        result = prod_release.execute_deploy(
            prod_release.deploy_decision(ticket(), [], no_rollback), "/work/repo", runner=runner,
        )
        self.assertEqual(result.state, "failed")
        self.assertIn("no rollback command configured", result.detail)
        self.assertNotIn("rollback-production", calls)

    def test_rollback_failure_and_timeout_are_explicit(self) -> None:
        def failing_rollback(command, **kwargs):
            return subprocess.CompletedProcess(command, 9 if command == "rollback-production" else 4, "", "boom\n")

        result = prod_release.execute_deploy(self.decision(), "/work/repo", runner=failing_rollback)
        self.assertEqual(result.state, "failed")
        self.assertIn("rollback failed", result.detail)

        def timeout(command, **kwargs):
            if command == "deploy-production":
                raise subprocess.TimeoutExpired(command, 5, output="slow deploy")
            return subprocess.CompletedProcess(command, 0, "rollback ok\n", "")

        result = prod_release.execute_deploy(self.decision(), "/work/repo", runner=timeout)
        self.assertEqual(result.state, "rolled_back")
        self.assertEqual(result.exit_code, -1)
        self.assertIn("timed out", result.detail)
        self.assertIn("slow deploy", result.output)

        def bytes_timeout(command, **kwargs):  # noqa: ARG001
            if command == "deploy-production":
                raise subprocess.TimeoutExpired(command, 5, output=b"byte timeout\xff")
            return subprocess.CompletedProcess(command, 0, "rollback ok\n", "")

        result = prod_release.execute_deploy(self.decision(), "/work/repo", runner=bytes_timeout)
        self.assertEqual(result.state, "rolled_back")
        self.assertIn("byte timeout", result.output)
        self.assertNotIn("b'", result.output)

    def test_blocked_decision_never_runs(self) -> None:
        def runner(*args, **kwargs):  # noqa: ARG001
            raise AssertionError("blocked deploy must not run")

        decision = prod_release.deploy_decision(ticket(), [], {"deploy": {"enabled": False}})
        result = prod_release.execute_deploy(decision, "/work/repo", runner=runner)
        self.assertEqual(result.state, "blocked")
        self.assertIn("deploy.enabled is false", result.detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
