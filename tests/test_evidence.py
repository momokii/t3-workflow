#!/usr/bin/env python3
"""Structured evidence manifest and report separation from agent prose."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

import evidence  # noqa: E402
from store import TicketStore  # noqa: E402

CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/test"}},
    "defaults": {"profile": "fast"},
    "trust": {"default": "T2", "projects": {}},
}


class EvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="evidence-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config_path)
        self.ticket = self.store.add(
            "Evidence test", "t3-workflow", model_profile="fast", test_cmd="make check",
            risk_tier="low",
        )
        self.store.attach_thread(self.ticket["id"], "dev-1")
        self.store.attach_proof(self.ticket["id"], True, "340 tests OK")
        self.store.set_release_changes(
            self.ticket["id"], "abc123", [{"status": "M", "path": "app.py"}], "1 file changed",
        )
        self.store.set_eval_result(self.ticket["id"], "PASS", "eval.json", "dev+holdout")
        self.store.attach_verifier(
            self.ticket["id"], "rev-1", "run-1", "pi", "opencode-go/judge", "tree-1",
        )
        self.store.record_verdict(self.ticket["id"], "ACCEPT", "looks correct")
        self.store.record_host_verification(
            self.ticket["id"], "PASS", detail="host verification passed: exit 0 (12 ms)",
            baseline="tree-1", command="make check", exit_code=0,
            duration_ms=12, output="340 tests OK\n",
        )

    def tearDown(self) -> None:
        self.store.close()

    def test_manifest_is_structured_and_hashes_real_artifacts(self) -> None:
        artifact = self.tmp / "shot.png"
        artifact.write_bytes(b"png-bytes")
        evidence.add_artifact(self.store, self.ticket["id"], "screenshot", str(artifact),
                              produced_by="browser", build_sha="abc123")
        missing = str(self.tmp / "missing.log")
        evidence.add_artifact(self.store, self.ticket["id"], "log", missing, produced_by="host")
        feature_map = self.tmp / "feature.md"
        feature_map.write_text("# flow\n")
        evidence.add_artifact(self.store, self.ticket["id"], "feature-map", str(feature_map))
        ci = self.tmp / "ci.json"
        ci.write_text('{"status":"success"}')
        evidence.add_artifact(self.store, self.ticket["id"], "ci", str(ci))
        path = evidence.write_manifest(self.store, self.ticket["id"], CONFIG)
        manifest = json.loads(Path(path).read_text())
        self.assertEqual(manifest["schema"], 1)
        self.assertEqual(manifest["ticket"]["risk_tier"], "low")
        self.assertEqual(manifest["ticket"]["trust_level"], "T2")
        self.assertEqual(manifest["commit"]["sha"], "abc123")
        self.assertEqual(manifest["test"]["passed"], True)
        self.assertEqual(manifest["verification"]["result"], "PASS")
        self.assertEqual(manifest["verification"]["source"], "host")
        self.assertEqual(manifest["verification"]["command"], "make check")
        self.assertEqual(manifest["verification"]["exit_code"], 0)
        self.assertEqual(manifest["verification"]["duration_ms"], 12)
        self.assertEqual(manifest["verification"]["baseline"], "tree-1")
        self.assertTrue(manifest["verification"]["recorded_at"])
        self.assertIn("340 tests OK", manifest["verification"]["output"])
        self.assertEqual(manifest["verification"]["reviewer_verdict"], "ACCEPT")
        self.assertEqual(manifest["eval"]["result"], "PASS")
        by_kind = {item["kind"]: item for item in manifest["artifacts"]}
        self.assertEqual(len(by_kind["screenshot"]["sha256"]), 64)
        self.assertEqual(by_kind["log"]["sha256"], "")
        self.assertEqual(manifest["verify_command"]["repo_owned"], True)
        self.assertEqual(manifest["feature_map"]["kind"], "feature-map")
        self.assertEqual(manifest["ci"]["kind"], "ci")
        self.assertEqual(len(manifest["feature_map"]["sha256"]), 64)

    def test_report_evidence_is_separate_from_result_and_has_manifest(self) -> None:
        artifact = self.tmp / "trace.zip"
        artifact.write_bytes(b"trace")
        evidence.add_artifact(self.store, self.ticket["id"], "trace", str(artifact))
        path = evidence.write_manifest(self.store, self.ticket["id"], CONFIG)
        self.store.write_report(self.ticket["id"])
        markdown = Path(self.tmp / "reports" / f"{self.ticket['id']}.md").read_text()
        self.assertIn("### Evidence manifest", markdown)
        self.assertIn("trace.zip", markdown)
        self.assertIn("Verification result", markdown)
        self.assertIn("Verification source", markdown)
        self.assertIn("host", markdown)
        self.assertIn("Verification baseline", markdown)
        self.assertIn("340 tests OK", markdown)
        sections = {item["id"]: item for item in self.store.report_sections(self.ticket["id"])}
        self.assertIn("Evidence manifest", sections["evidence"]["html"])
        self.assertIn("trace.zip", sections["evidence"]["html"])
        self.assertIn("Verification source", sections["evidence"]["html"])
        self.assertIn("host", sections["evidence"]["html"])
        self.assertIn("Verification output", sections["evidence"]["html"])
        self.assertIn("340 tests OK", sections["evidence"]["html"])
        self.assertNotIn("Evidence manifest", sections["result"]["html"])
        self.assertTrue(Path(path).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
