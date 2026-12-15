#!/usr/bin/env python3
"""The evals/run_eval.py entry point validates reports with exit codes 0/1/2."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))
from eval_gate import RUBRIC  # noqa: E402


def report(case_verdict="FAIL"):
    scores = {name: 2 for name in RUBRIC}
    return {
        "worker_model": "pi/worker", "judge_model": "pi/judge",
        "rounds": 1, "workers": 1, "minutes": 3, "hard_failures": [],
        "cases": [
            {"id": "broken", "verdict": case_verdict, "scores": scores, "hard_failures": []},
            {"id": "working", "verdict": "PASS", "scores": scores, "hard_failures": []},
            {"id": "missing", "verdict": "BLOCKED", "scores": scores, "hard_failures": []},
        ],
        "holdout": {"id": "holdout-1", "verdict": "PASS", "scores": scores, "hard_failures": []},
    }


class EvalRunnerTests(unittest.TestCase):
    def run_eval(self, data, key=True):
        tmp = Path(tempfile.mkdtemp(prefix="eval-run-"))
        report_path = tmp / "report.json"
        report_path.write_text(json.dumps(data))
        command = [sys.executable, str(ROOT / "evals/run_eval.py"), "--report", str(report_path)]
        if key:
            key_path = tmp / "key.json"
            key_path.write_text(json.dumps({"id": "holdout-1", "expected_verdict": "PASS"}))
            command += ["--key", str(key_path)]
        return subprocess.run(command, capture_output=True, text=True)

    def test_pass_fail_and_missing_key_exit_codes(self) -> None:
        self.assertEqual(self.run_eval(report()).returncode, 0)
        self.assertEqual(self.run_eval(report(case_verdict="PASS")).returncode, 1)
        result = self.run_eval(report(), key=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("BLOCKED", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
