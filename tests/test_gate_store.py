#!/usr/bin/env python3
"""Store fields for risk/trust, verification/eval results and event metrics."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from store import TicketError, TicketStore  # noqa: E402

CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/test"}},
    "defaults": {"profile": "fast"},
    "trust": {"default": "T0", "projects": {"t3-workflow": "T2"}},
}


class GateStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="gate-store-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config)

    def tearDown(self) -> None:
        self.store.close()

    def test_risk_defaults_high_and_trust_comes_from_project_config(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast")
        self.assertEqual(ticket["risk_tier"], "high")
        self.assertEqual(ticket["trust_level"], "T2")
        other = self.store.add("y", "other", model_profile="fast")
        self.assertEqual(other["trust_level"], "T0")

    def test_ticket_trust_cannot_exceed_project_trust(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast", trust_level="T4")
        self.assertEqual(ticket["trust_level"], "T2")  # project ceiling
        ticket = self.store.update(ticket["id"], trust_level="T4")
        self.assertEqual(ticket["trust_level"], "T2")
        ticket = self.store.update(ticket["id"], trust_level="T1")
        self.assertEqual(ticket["trust_level"], "T1")

    def test_invalid_risk_or_trust_is_rejected_on_add_and_edit(self) -> None:
        with self.assertRaises(TicketError):
            self.store.add("x", "t3-workflow", model_profile="fast", risk_tier="critical")
        with self.assertRaises(TicketError):
            self.store.add("x", "t3-workflow", model_profile="fast", trust_level="T9")
        ticket = self.store.add("x", "t3-workflow", model_profile="fast")
        with self.assertRaises(TicketError):
            self.store.update(ticket["id"], risk_tier="LOWISH")
        updated = self.store.update(ticket["id"], risk_tier="low", trust_level="T1")
        self.assertEqual((updated["risk_tier"], updated["trust_level"]), ("low", "T1"))
        self.assertIn("Risk tier", self.store.report(ticket["id"]))

    def test_verification_and_eval_results_are_validated_and_reported(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast")
        self.store.set_verification_result(ticket["id"], "BLOCKED", "test account missing")
        self.store.set_eval_result(ticket["id"], "PASS", "eval.json", "dev+holdout")
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["verify_result"], "BLOCKED")
        self.assertEqual(stored["eval_result"], "PASS")
        with self.assertRaises(TicketError):
            self.store.set_verification_result(ticket["id"], "ACCEPT")
        with self.assertRaises(TicketError):
            self.store.set_eval_result(ticket["id"], "GOOD")
        kinds = [event["kind"] for event in self.store.events(ticket["id"])]
        self.assertIn("verify-result", kinds)
        self.assertIn("eval", kinds)

    def test_artifacts_are_deduplicated_and_metrics_count_events(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast")
        self.store.add_evidence_artifact(ticket["id"], "log", "/tmp/a.log", "abc", "host")
        self.store.add_evidence_artifact(ticket["id"], "log", "/tmp/a.log", "def", "host")
        self.assertEqual(len(self.store.evidence_artifacts(ticket["id"])), 1)
        self.store.record_false_accept(ticket["id"], "bug escaped after ACCEPT")
        self.store.record_event(ticket["id"], "metrics", "wall_seconds=12 dev_attempts=1 eval=PASS")
        metrics = self.store.metrics_summary()
        self.assertEqual(metrics["false_accept"], 1)
        self.assertEqual(metrics["wall_seconds_total"], 12)
        self.assertEqual(metrics["wall_samples"], 1)
        self.assertGreaterEqual(metrics["events"].get("artifact", 0), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
