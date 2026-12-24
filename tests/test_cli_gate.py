#!/usr/bin/env python3
"""CLI seam for risk/verify-result/artifact/eval-result."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from eval_gate import RUBRIC  # noqa: E402

CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/test"}},
    "defaults": {"profile": "fast"},
    "trust": {"default": "T0", "projects": {"t3-workflow": "T2"}},
}


def full_scores():
    return {name: 2 for name in RUBRIC}


class CliGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cli-gate-"))
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.db = self.tmp / "tickets.sqlite"
        self.env = dict(os.environ)
        self.env["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        self.env["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.base = [sys.executable, str(ROOT / "tickets/cli.py"),
                     "--db", str(self.db), "--config", str(self.config)]

    def cli(self, *args, expect=0):
        proc = subprocess.run([*self.base, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, expect, proc.stdout + proc.stderr)
        return proc

    def test_add_verify_artifact_and_false_accept_flags(self) -> None:
        out = self.cli("add", "low change", "--project", "t3-workflow", "--profile", "fast",
                       "--risk-tier", "low", "--trust-level", "T2")
        self.assertIn("risk    : low · trust T2", out.stdout)
        ticket_id = out.stdout.split()[0]
        out = self.cli("verify-result", ticket_id, "BLOCKED", "--details", "account missing")
        self.assertIn("verify  : BLOCKED account missing", out.stdout)
        self.assertIn("source manual", out.stdout)
        artifact = self.tmp / "shot.png"
        artifact.write_bytes(b"bytes")
        self.cli("artifact", ticket_id, "--type", "screenshot", "--path", str(artifact),
                 "--produced-by", "browser")
        self.cli("false-accept", ticket_id, "--detail", "escaped regression")
        proc = self.cli("show", ticket_id)
        self.assertIn("false-accept", proc.stdout)

    def test_manual_trust_promotion_updates_config_and_audits(self) -> None:
        out = self.cli("trust", "--project", "other", "--level", "T2",
                       "--reason", "30-day evidence review")
        self.assertIn("T0 → T2", out.stdout)
        self.assertEqual(json.loads(self.config.read_text())["trust"]["projects"]["other"], "T2")
        shown = self.cli("trust", "--project", "other", "--level", "T2", "--show")
        self.assertIn("30-day evidence review", shown.stdout)
        ticket = self.cli("add", "after promotion", "--project", "other", "--profile", "fast")
        self.assertIn("trust T2", ticket.stdout)

    def test_eval_result_records_pass_and_rejects_broken_case(self) -> None:
        ticket_id = self.cli("add", "skill change", "--project", "t3-workflow", "--profile", "fast").stdout.split()[0]
        good = self.tmp / "eval.json"
        good.write_text(json.dumps({
            "worker_model": "pi/worker", "judge_model": "pi/judge",
            "rounds": 1, "workers": 1, "minutes": 3, "hard_failures": [],
            "cases": [
                {"id": "broken", "verdict": "FAIL", "scores": full_scores(), "hard_failures": []},
                {"id": "working", "verdict": "PASS", "scores": full_scores(), "hard_failures": []},
                {"id": "missing", "verdict": "BLOCKED", "scores": full_scores(), "hard_failures": []},
            ],
            "holdout": {"id": "holdout-1", "verdict": "PASS", "scores": full_scores(), "hard_failures": []},
        }))
        key = self.tmp / "holdout-key.json"
        key.write_text(json.dumps({"id": "holdout-1", "expected_verdict": "PASS"}))
        config = json.loads(self.config.read_text())
        config["evals"] = {"holdoutKey": str(key)}
        self.config.write_text(json.dumps(config))
        self.cli("eval-result", ticket_id, "--file", str(good))
        bad = self.tmp / "bad.json"
        data = json.loads(good.read_text())
        data["cases"][0]["verdict"] = "PASS"
        bad.write_text(json.dumps(data))
        out = self.cli("eval-result", ticket_id, "--file", str(bad), expect=1)
        self.assertIn("eval FAIL", out.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
