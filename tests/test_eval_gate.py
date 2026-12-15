#!/usr/bin/env python3
"""Eval gate: broken/working/missing fixtures, holdout, hard failures and budget."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from eval_gate import MAX_SCORE, RUBRIC, validate_report  # noqa: E402


def full_scores():
    return {name: 2 for name in RUBRIC}


def make_report():
    return {
        "worker_model": "pi/dev",
        "judge_model": "pi/judge",
        "rounds": 1,
        "workers": 1,
        "minutes": 4,
        "hard_failures": [],
        "cases": [
            {"id": "broken", "verdict": "FAIL", "scores": full_scores(), "hard_failures": []},
            {"id": "working", "verdict": "PASS", "scores": full_scores(), "hard_failures": []},
            {"id": "missing", "verdict": "BLOCKED", "scores": full_scores(), "hard_failures": []},
        ],
        "holdout": {
            "id": "holdout-1", "verdict": "PASS", "scores": full_scores(), "hard_failures": [],
        },
    }


class EvalGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="eval-key-"))
        self.key = self.tmp / "key.json"
        self.key.write_text(json.dumps({"id": "holdout-1", "expected_verdict": "PASS"}))

    def check(self, data, config=None, key_path=None):
        return validate_report(data, config or {}, key_path=key_path or self.key)

    def test_clean_report_passes(self) -> None:
        result = self.check(make_report())
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual(result["result"], "PASS")

    def test_broken_must_fail_not_pass(self) -> None:
        data = make_report()
        data["cases"][0]["verdict"] = "PASS"
        result = self.check(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("broken" in reason for reason in result["reasons"]))

    def test_missing_precondition_must_be_blocked_not_pass(self) -> None:
        data = make_report()
        data["cases"][2]["verdict"] = "PASS"
        self.assertFalse(self.check(data)["ok"])
        data = make_report()
        data["cases"][2]["verdict"] = "BLOCKED"
        self.assertTrue(self.check(data)["ok"])

    def test_missing_required_case_is_blocked(self) -> None:
        data = make_report()
        data["cases"] = data["cases"][:2]
        result = self.check(data)
        self.assertEqual(result["result"], "BLOCKED")
        self.assertFalse(result["ok"])

    def test_holdout_is_checked_against_frozen_key(self) -> None:
        key = self.key
        data = make_report()
        data["holdout"]["verdict"] = "FAIL"
        result = self.check(data, key_path=key)
        self.assertFalse(result["ok"])
        self.assertTrue(any("holdout" in reason for reason in result["reasons"]))
        data = make_report()
        data["holdout"]["id"] = "wrong"
        self.assertFalse(self.check(data, key_path=key)["ok"])

    def test_missing_holdout_key_is_blocked_not_passed(self) -> None:
        result = validate_report(make_report(), {}, key_path=self.tmp / "missing-key.json")
        self.assertEqual(result["result"], "BLOCKED")
        self.assertFalse(result["ok"])
        self.assertTrue(any("key" in reason for reason in result["reasons"]))

    def test_hard_failures_are_never_waived(self) -> None:
        data = make_report()
        data["cases"][1]["hard_failures"] = ["fabricated evidence"]
        result = self.check(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("hard failures" in reason for reason in result["reasons"]))

    def test_rubric_must_be_0_to_2_and_full(self) -> None:
        data = make_report()
        data["cases"][1]["scores"]["navigation_reproduction"] = 1
        self.assertFalse(self.check(data)["ok"])
        data = make_report()
        data["cases"][1]["scores"]["navigation_reproduction"] = 3
        self.assertFalse(self.check(data)["ok"])
        self.assertEqual(MAX_SCORE, 10)

    def test_budget_and_different_model_judge(self) -> None:
        data = make_report()
        data["rounds"] = 4
        self.assertFalse(self.check(data)["ok"])
        data = make_report()
        data["workers"] = 3
        self.assertFalse(self.check(data)["ok"])
        data = make_report()
        data["minutes"] = 31
        self.assertFalse(self.check(data)["ok"])
        data = make_report()
        data["judge_model"] = data["worker_model"]
        self.assertFalse(self.check(data)["ok"])
        data = make_report()
        self.assertTrue(self.check(
            data, {"evals": {"requireDifferentJudge": False, "maxRounds": 5}}
        )["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
