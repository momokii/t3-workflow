#!/usr/bin/env python3
"""Merge observation and post-merge deploy persistence, evidence and API boundaries."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from github import FakeGitHub  # noqa: E402
from store import TicketStore  # noqa: E402

SPEC = importlib.util.spec_from_file_location("watcher", ROOT / "watcher.py")
watcher = importlib.util.module_from_spec(SPEC)
sys.modules["watcher"] = watcher
SPEC.loader.exec_module(watcher)


def completed(command, code, stdout="", stderr=""):
    return subprocess.CompletedProcess(command, code, stdout, stderr)


class MergeDeployTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="merge-deploy-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.config = {
            "models": {"fast": {"provider": "pi", "model": "test-model"}},
            "defaults": {"profile": "fast"},
            "projects": {"demo": str(self.tmp / "repo")},
            "trust": {"default": "T3"},
            "release": {
                "enabled": True, "mode": "branch", "baseBranch": "main",
                "mergePoll": {"maxErrors": 2, "maxAttempts": 3, "timeoutMinutes": 60},
            },
            "deploy": {
                "enabled": True,
                "projects": {str(self.tmp / "repo"): {
                    "deployCmd": "deploy-production",
                    "verifyCmd": "verify-production",
                    "rollbackCmd": "rollback-production",
                }},
            },
            "t3": {"cli": "/bin/true"},
        }
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps(self.config))
        self.store = TicketStore(self.tmp / "tickets.sqlite", self.config_path)

    def tearDown(self) -> None:
        self.store.close()

    def done_ticket(self, *, thread_id: str = "") -> dict:
        repo = str(self.tmp / "repo")
        ticket = self.store.add(
            "Merge me", repo, model_profile="fast", test_cmd="true",
            status="review", risk_tier="low", trust_level="T3",
        )
        self.store.attach_proof(ticket["id"], True, "ok")
        if thread_id:
            self.store.attach_thread(ticket["id"], thread_id)
        self.store.attach_verifier(ticket["id"], "review-thread", "run-1", "pi", "test-model", "tree-1")
        self.store.record_verdict(ticket["id"], "ACCEPT", "looks good")
        self.store.record_host_verification(
            ticket["id"], "PASS", baseline="tree-1", command="true",
            exit_code=0, duration_ms=5, output="ok\n",
        )
        self.store.move(ticket["id"], "done", "test setup")
        self.store.set_branch(ticket["id"], "ticket/t-test", "https://example.test/compare")
        self.store.set_pull_request(ticket["id"], "https://github.com/o/r/pull/7", 7)
        return self.store.get(ticket["id"])

    def test_merged_observation_records_commit_evidence_report_and_public_fields(self) -> None:
        ticket = self.done_ticket()
        fake = FakeGitHub(view_result={
            "url": "https://github.com/o/r/pull/7", "number": 7, "state": "MERGED",
            "merged": True, "merged_at": "2026-12-24T06:00:00Z", "merge_commit": "b" * 40,
            "mergeable": "UNKNOWN", "merge_state_status": "UNKNOWN", "checks": [
                {"name": "check", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
        })
        notes = watcher.poll_merges(self.store, self.config, fake)
        self.assertEqual(len(notes), 1)
        self.assertIn("merged", notes[0])
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "done")
        self.assertEqual(stored["merge_state"], "merged")
        self.assertEqual(stored["merge_commit"], "b" * 40)
        self.assertEqual(stored["merged_at"], "2026-12-24T06:00:00Z")
        self.assertEqual(stored["merge_poll_attempts"], 1)
        self.assertIn("check: SUCCESS", stored["merge_checks"])
        self.assertIn("merge-merged", {e["kind"] for e in self.store.events(ticket["id"])})
        report = Path(stored["report_path"]).read_text()
        self.assertIn("**Merge**", report)
        self.assertIn("bbbbbbbbbbbb", report)
        manifest = self.store.get(ticket["id"])
        manifest_data = json.loads(Path(manifest["evidence_path"]).read_text())
        self.assertEqual(manifest_data["merge"]["state"], "merged")
        self.assertEqual(manifest_data["merge"]["commit"], "b" * 40)
        self.assertEqual(manifest_data["merge"]["merged_at"], "2026-12-24T06:00:00Z")
        public = {row["id"]: row for row in self.store.list_public("done")}[ticket["id"]]
        self.assertEqual(public["merge_state"], "merged")
        self.assertEqual(public["merge_commit"], "b" * 40)
        self.assertNotIn("merge_poll_started_at", public)
        self.assertNotIn("merge_poll_errors", public)
        # A second poll never treats a final observation as pending work.
        again = watcher.poll_merges(self.store, self.config, FakeGitHub(view_result={}))
        self.assertEqual(again, [])
        self.assertEqual(fake.views, [{"path": str(self.tmp / "repo"), "reference": 7}])

    def test_pending_attempts_timeout_and_observation_errors_are_bounded(self) -> None:
        ticket = self.done_ticket()
        pending = FakeGitHub(view_result={
            "url": "https://github.com/o/r/pull/7", "number": 7, "state": "OPEN",
            "merged": False, "mergeable": "MERGEABLE", "merge_state_status": "BLOCKED",
            "checks": [{"name": "check", "status": "IN_PROGRESS", "conclusion": ""}],
        })
        watcher.poll_merges(self.store, self.config, pending)
        first = self.store.get(ticket["id"])
        self.assertEqual(first["merge_state"], "pending")
        self.assertEqual(first["merge_poll_attempts"], 1)
        self.assertEqual(first["status"], "done")
        # Three attempts at maxAttempts=3 turns pending into a bounded blocked observation.
        watcher.poll_merges(self.store, self.config, pending)
        watcher.poll_merges(self.store, self.config, pending)
        exhausted = self.store.get(ticket["id"])
        self.assertEqual(exhausted["merge_state"], "blocked")
        self.assertIn("timed out", exhausted["merge_detail"])
        self.assertEqual(exhausted["status"], "done")
        watcher.poll_merges(self.store, self.config, pending)
        self.assertEqual(self.store.get(ticket["id"])["merge_poll_attempts"], 3)

        other = self.done_ticket()
        failing = FakeGitHub(view_error="gh failed: HTTP 502")
        watcher.poll_merges(self.store, self.config, failing)
        self.assertEqual(self.store.get(other["id"])["merge_state"], "pending")
        self.assertEqual(self.store.get(other["id"])["merge_poll_errors"], 1)
        watcher.poll_merges(self.store, self.config, failing)
        blocked = self.store.get(other["id"])
        self.assertEqual(blocked["merge_state"], "blocked")
        self.assertEqual(blocked["merge_poll_errors"], 2)
        self.assertIn("merge observation failed", blocked["merge_detail"])

    def test_checks_failed_sends_feedback_but_never_releases_or_changes_status(self) -> None:
        ticket = self.done_ticket(thread_id="thread-dev-1")
        sent_inputs: list[str] = []

        def runner(command, **kwargs):
            self.assertIsInstance(command, list)
            if command[1:3] == ["thread", "show"]:
                return completed(command, 0, json.dumps({"thread": {"latestRunId": "run-old"}}), "")
            if command[1:3] == ["thread", "send"]:
                sent_inputs.append(kwargs.get("input") or "")
                return completed(command, 0, "{}", "")
            raise AssertionError(f"unexpected command {command}")

        fake = FakeGitHub(view_result={
            "url": "https://github.com/o/r/pull/7", "number": 7, "state": "OPEN",
            "merged": False, "mergeable": "MERGEABLE", "merge_state_status": "BLOCKED",
            "checks": [
                {"name": "check", "status": "COMPLETED", "conclusion": "FAILURE"},
                {"name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
        })
        notes = watcher.poll_merges(self.store, self.config, fake, runner=runner)
        self.assertEqual(len(notes), 1)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "done")
        self.assertEqual(stored["merge_state"], "checks_failed")
        self.assertEqual(len(sent_inputs), 1)
        self.assertIn(ticket["id"], sent_inputs[0])
        self.assertIn("check (FAILURE)", sent_inputs[0])
        self.assertIn("not observed", sent_inputs[0])
        self.assertIn("dev feedback sent", stored["merge_detail"])
        public = {row["id"]: row for row in self.store.list_public("done")}[ticket["id"]]
        self.assertEqual(public["merge_state"], "checks_failed")

    def test_conflict_and_closed_are_terminal_and_distinct(self) -> None:
        conflict_ticket = self.done_ticket()
        conflict = FakeGitHub(view_result={
            "url": "https://github.com/o/r/pull/7", "number": 7, "state": "OPEN",
            "merged": False, "mergeable": "CONFLICTING", "merge_state_status": "DIRTY",
            "checks": [],
        })
        watcher.poll_merges(self.store, self.config, conflict)
        self.assertEqual(self.store.get(conflict_ticket["id"])["merge_state"], "conflict")
        closed_ticket = self.done_ticket()
        closed = FakeGitHub(view_result={
            "url": "https://github.com/o/r/pull/7", "number": 7, "state": "CLOSED",
            "merged": False, "mergeable": "UNKNOWN", "merge_state_status": "UNKNOWN",
            "checks": [],
        })
        watcher.poll_merges(self.store, self.config, closed)
        self.assertEqual(self.store.get(closed_ticket["id"])["merge_state"], "closed")

    def test_merged_ticket_deploys_once_then_verify_and_records_evidence(self) -> None:
        ticket = self.done_ticket()
        self.store.record_merge_observation(
            ticket["id"], state="merged", detail="PR merged", merged_at="2026-12-24T06:00:00Z",
            merge_commit="c" * 40, attempts=1,
        )
        calls: list[str] = []

        def runner(command, **kwargs):
            calls.append(command)
            if command == "deploy-production":
                return completed(command, 0, "deployed\n", "")
            if command == "verify-production":
                return completed(command, 0, "healthy\n", "")
            raise AssertionError(f"unexpected deploy command {command}")

        notes = watcher.process_deployments(self.store, self.config, runner=runner)
        self.assertEqual(len(notes), 1)
        self.assertIn("deployed", notes[0])
        self.assertEqual(calls, ["deploy-production", "verify-production"])
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["deploy_state"], "deployed")
        self.assertEqual(stored["deploy_command"], "deploy-production")
        self.assertEqual(stored["deploy_exit_code"], 0)
        self.assertEqual(stored["deploy_attempts"], 1)
        self.assertEqual(stored["deploy_commit"], "c" * 40)
        self.assertIn("deployed", stored["deploy_output"])
        self.assertIn("healthy", stored["deploy_output"])
        kinds = [e["kind"] for e in self.store.events(ticket["id"])]
        self.assertIn("deploy-running", kinds)
        self.assertIn("deploy-deployed", kinds)
        report = Path(stored["report_path"]).read_text()
        self.assertIn("**Deploy**", report)
        self.assertIn("deploy-production", report)
        manifest_data = json.loads(Path(stored["evidence_path"]).read_text())
        self.assertEqual(manifest_data["deploy"]["state"], "deployed")
        self.assertEqual(manifest_data["deploy"]["exit_code"], 0)
        self.assertEqual(manifest_data["deploy"]["command"], "deploy-production")
        self.assertIn("healthy", manifest_data["deploy"]["output"])
        public = {row["id"]: row for row in self.store.list_public("done")}[ticket["id"]]
        self.assertEqual(public["deploy_state"], "deployed")
        self.assertEqual(public["deploy_exit_code"], 0)
        self.assertNotIn("deploy_command", public)
        self.assertNotIn("deploy_output", public)
        # Already final: another loop never re-runs deploy.
        self.assertEqual(watcher.process_deployments(self.store, self.config, runner=runner), [])
        self.assertEqual(calls, ["deploy-production", "verify-production"])

    def test_deploy_gate_refuses_and_interrupted_run_is_not_retried(self) -> None:
        high = self.store.add(
            "High risk", str(self.tmp / "repo"), model_profile="fast",
            test_cmd="true", status="review", risk_tier="high", trust_level="T3",
        )
        self.store.attach_proof(high["id"], True, "ok")
        self.store.move(high["id"], "done", "setup")
        self.store.set_pull_request(high["id"], "https://github.com/o/r/pull/8", 8)
        self.store.record_merge_observation(
            high["id"], state="merged", merged_at="2026-12-24T06:00:00Z",
            merge_commit="d" * 40, attempts=1,
        )

        def runner(*args, **kwargs):  # noqa: ARG001
            raise AssertionError("a refused deploy must not run a command")

        notes = watcher.process_deployments(self.store, self.config, runner=runner)
        self.assertTrue(any("blocked" in n for n in notes))
        blocked = self.store.get(high["id"])
        self.assertEqual(blocked["deploy_state"], "blocked")
        self.assertIn("high risk never deploys", blocked["deploy_detail"])
        self.assertEqual(blocked["deploy_attempts"], 1)
        self.assertEqual(blocked["deploy_command"], "")
        self.assertNotIn("deploy-running", {e["kind"] for e in self.store.events(high["id"])})

        interrupted = self.done_ticket()
        self.store.record_merge_observation(
            interrupted["id"], state="merged", merged_at="2026-12-24T06:00:00Z",
            merge_commit="e" * 40, attempts=1,
        )
        self.store.record_deploy_state(
            interrupted["id"], state="running", detail="deploy running",
            command="deploy-production", commit="e" * 40, started_at="2026-12-24T06:01:00Z",
            attempts=1,
        )
        notes = watcher.process_deployments(self.store, self.config, runner=runner)
        self.assertTrue(any("interrupted" in n for n in notes))
        interrupted_after = self.store.get(interrupted["id"])
        self.assertEqual(interrupted_after["deploy_state"], "failed")
        self.assertIn("interrupted", interrupted_after["deploy_detail"])
        self.assertEqual(interrupted_after["deploy_attempts"], 1)

    def test_step_polls_with_injected_adapter_and_reports_maintenance(self) -> None:
        ticket = self.done_ticket()
        fake = FakeGitHub(view_result={
            "url": "https://github.com/o/r/pull/7", "number": 7, "state": "MERGED",
            "merged": True, "merged_at": "2026-12-24T06:00:00Z", "merge_commit": "f" * 40,
            "mergeable": "UNKNOWN", "merge_state_status": "UNKNOWN", "checks": [],
        })
        commands: list[str] = []

        def runner(command, **kwargs):
            commands.append(str(command))
            return completed(command, 0, "ok\n", "")

        message = watcher.step(
            self.store, self.config, "/bin/true", dry_run=False,
            runner=runner, github_adapter=fake,
        )
        self.assertIn("merged", message)
        self.assertIn("deploy deployed", message)
        self.assertEqual(self.store.get(ticket["id"])["merge_state"], "merged")
        self.assertEqual(self.store.get(ticket["id"])["deploy_state"], "deployed")
        self.assertEqual(fake.views[0]["reference"], 7)
        self.assertIn("deploy-production", commands)
        self.assertIn("verify-production", commands)


if __name__ == "__main__":
    unittest.main(verbosity=2)
