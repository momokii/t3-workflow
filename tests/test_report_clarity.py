#!/usr/bin/env python3
"""Honest, readable reports: effective risk, blocked evidence, ANSI-free proof."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from store import TicketStore  # noqa: E402

CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/test"}},
    "defaults": {"profile": "fast"},
    "trust": {"default": "T0", "projects": {}},
}


class ReportClarityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="clarity-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config)
        self.ticket = self.store.add("Clarity", "t3-workflow", model_profile="fast",
                                     status="review", test_cmd="make check", risk_tier="medium")
        self.store.set_release_changes(
            self.ticket["id"], "abc123",
            [{"status": "M", "path": ".env.example"}, {"status": "M", "path": "README.md"}],
            "2 files changed",
        )
        self.store.attach_proof(self.ticket["id"], True, "\x1b[31mFAIL? no\x1b[0m\n125 passed")
        self.store.attach_verifier(
            self.ticket["id"], "rev-1", "run-1", "pi", "opencode-go/test", "tree-1",
        )
        self.store.record_verdict(
            self.ticket["id"], "FAILED", "## Findings\n### Detail\nreviewer infra timeout",
        )

    def tearDown(self) -> None:
        self.store.close()

    def test_effective_risk_reason_ansi_and_verification_state_are_honest(self) -> None:
        self.store.move(self.ticket["id"], "blocked", "test blocked")
        stored = self.store.get(self.ticket["id"])
        self.assertTrue(stored["report_path"])
        self.assertTrue(stored["evidence_path"])
        markdown = Path(stored["report_path"]).read_text()
        self.assertIn("Risk tier**: `high`", markdown)
        self.assertIn("Declared risk**: `medium`", markdown)
        self.assertIn("protected path .env.example matches **/.env*", markdown)
        self.assertIn("Verification**: `not recorded`", markdown)
        self.assertNotIn("\x1b", markdown)
        self.assertIn("125 passed", markdown)
        self.assertNotIn("\n## Findings", markdown)
        manifest = json.loads(Path(stored["evidence_path"]).read_text())
        self.assertEqual(manifest["ticket"]["status"], "blocked")
        self.assertEqual(manifest["ticket"]["risk_tier"], "high")
        self.assertEqual(manifest["ticket"]["risk_reasons"], ["protected path .env.example matches **/.env*"])
        self.assertNotIn("\x1b", manifest["test"]["proof"])
        sections = {s["id"]: s for s in self.store.report_sections(self.ticket["id"])}
        self.assertIn("Risk reasons", sections["summary"]["html"])
        self.assertNotIn("\x1b", sections["evidence"]["html"])
        self.assertIn("Reviewer", sections["review"]["html"])

    def test_pr_body_uses_effective_risk_and_clean_proof(self) -> None:
        path = self.store.write_pr_body(self.ticket["id"], "ticket/x", "https://example.test/r")
        body = Path(path).read_text()
        self.assertIn("Risk tier: `high`", body)
        self.assertIn("Risk reasons: protected path .env.example", body)
        self.assertNotIn("\x1b", body)
        self.assertIn("125 passed", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
