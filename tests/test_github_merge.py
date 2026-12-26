#!/usr/bin/env python3
"""Merge polling helpers: check roll-up normalization and PR state classification."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

import github_merge  # noqa: E402


class MergePollSettingsTests(unittest.TestCase):
    def test_defaults_and_overrides(self) -> None:
        self.assertEqual(github_merge.merge_poll_settings({}), {
            "enabled": True, "maxAttempts": 360, "timeoutMinutes": 720, "maxErrors": 3,
        })
        settings = github_merge.merge_poll_settings({
            "release": {"mergePoll": {"enabled": False, "maxAttempts": 5, "timeoutMinutes": 0, "maxErrors": 2}},
        })
        self.assertFalse(settings["enabled"])
        self.assertEqual(settings["maxAttempts"], 5)
        self.assertEqual(settings["timeoutMinutes"], 720)
        self.assertEqual(settings["maxErrors"], 2)


class CheckNormalizationTests(unittest.TestCase):
    def test_normalizes_check_run_and_status_context(self) -> None:
        checks = github_merge.normalise_checks([
            {"__typename": "CheckRun", "name": "check", "status": "COMPLETED",
             "conclusion": "SUCCESS", "workflowName": "check"},
            {"__typename": "StatusContext", "context": "ci/verify", "state": "FAILURE"},
            {"__typename": "StatusContext", "context": "deploy/preview", "state": "PENDING"},
            {"name": "lint", "status": "IN_PROGRESS", "conclusion": ""},
        ])
        self.assertEqual([c["name"] for c in checks], ["check", "ci/verify", "deploy/preview", "lint"])
        self.assertEqual(checks[1]["conclusion"], "FAILURE")
        self.assertEqual(checks[1]["status"], "COMPLETED")
        self.assertEqual(checks[2]["status"], "PENDING")
        self.assertEqual(checks[3]["status"], "IN_PROGRESS")
        self.assertEqual(checks[0]["workflow"], "check")

    def test_summary_and_failed_checks(self) -> None:
        checks = github_merge.normalise_checks([
            {"name": "check", "status": "COMPLETED", "conclusion": "SUCCESS"},
            {"name": "tests", "status": "COMPLETED", "conclusion": "TIMED_OUT"},
            {"name": "lint", "status": "IN_PROGRESS", "conclusion": ""},
        ])
        self.assertEqual(github_merge.checks_summary(checks), "check: SUCCESS; tests: TIMED_OUT; lint: IN_PROGRESS")
        self.assertEqual([c["name"] for c in github_merge.failed_checks(checks)], ["tests"])


class ClassificationTests(unittest.TestCase):
    def test_merged_and_closed_are_final(self) -> None:
        checks = []
        state, detail, _ = github_merge.classify_observation({
            "state": "MERGED", "merged": True, "merge_commit": "a" * 40, "checks": checks,
        })
        self.assertEqual(state, "merged")
        self.assertIn("aaaaaaaaaaaa", detail)
        closed, detail, _ = github_merge.classify_observation({
            "state": "CLOSED", "merged": False, "checks": checks,
        })
        self.assertEqual(closed, "closed")
        self.assertIn("closed without merge", detail)

    def test_failed_checks_conflict_and_pending(self) -> None:
        failed_checks = github_merge.normalise_checks([
            {"name": "check", "status": "COMPLETED", "conclusion": "FAILURE"},
            {"name": "other", "status": "COMPLETED", "conclusion": "SUCCESS"},
        ])
        state, detail, checks = github_merge.classify_observation({
            "state": "OPEN", "merged": False, "checks": failed_checks,
            "mergeable": "MERGEABLE", "merge_state_status": "BLOCKED",
        })
        self.assertEqual(state, "checks_failed")
        self.assertIn("check", detail)
        self.assertEqual(len(checks), 2)
        conflict, detail, _ = github_merge.classify_observation({
            "state": "OPEN", "merged": False, "checks": [],
            "mergeable": "CONFLICTING", "merge_state_status": "DIRTY",
        })
        self.assertEqual(conflict, "conflict")
        self.assertIn("conflict", detail.lower())
        pending, detail, _ = github_merge.classify_observation({
            "state": "OPEN", "merged": False, "checks": [],
            "mergeable": "MERGEABLE", "merge_state_status": "BLOCKED",
        })
        self.assertEqual(pending, "pending")
        self.assertIn("BLOCKED", detail)

    def test_feedback_names_failures_and_never_claims_merge(self) -> None:
        checks = github_merge.normalise_checks([
            {"name": "check", "status": "COMPLETED", "conclusion": "FAILURE"},
        ])
        message = github_merge.feedback_message(
            {"id": "T-0007", "pull_request_url": "https://github.com/o/r/pull/7"},
            {"url": "https://github.com/o/r/pull/7"}, "checks_failed",
            "required checks failed: check (FAILURE)", checks,
        )
        self.assertIn("T-0007", message)
        self.assertIn("check (FAILURE)", message)
        self.assertIn("https://github.com/o/r/pull/7", message)
        self.assertIn("not observed", message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
