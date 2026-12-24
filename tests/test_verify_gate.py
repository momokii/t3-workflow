#!/usr/bin/env python3
"""Host verification gate: PASS/FAIL/BLOCKED from a repo-owned command and reviewed tree."""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

import store as store_module  # noqa: E402
import verify_gate  # noqa: E402
from store import TicketError, TicketStore  # noqa: E402

SPEC = importlib.util.spec_from_file_location("watcher", ROOT / "watcher.py")
watcher = importlib.util.module_from_spec(SPEC)
sys.modules["watcher"] = watcher
SPEC.loader.exec_module(watcher)


def ticket(**overrides):
    base = {
        "id": "T-0001",
        "test_cmd": "make check",
        "test_discovery": 0,
        "verify_baseline": "base-fingerprint",
    }
    base.update(overrides)
    return base


def completed(command, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(command, returncode, stdout, stderr)


class FakeRunner:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        return self.handler(command, kwargs)


class ClassifyTests(unittest.TestCase):
    def test_pass_requires_matching_baseline_and_zero_exit(self) -> None:
        self.assertEqual(
            verify_gate.classify_host_result(0, "base", "base", "base"), "PASS"
        )

    def test_nonzero_exit_is_fail_only_on_an_unchanged_reviewed_tree(self) -> None:
        self.assertEqual(
            verify_gate.classify_host_result(7, "base", "base", "base"), "FAIL"
        )

    def test_missing_or_moved_tree_is_blocked_never_pass(self) -> None:
        for args in (
            (0, "base", "base", ""),
            (0, "other", "base", "base"),
            (0, "base", "other", "base"),
            (None, "base", "base", "base"),
        ):
            with self.subTest(args=args):
                self.assertEqual(verify_gate.classify_host_result(*args), "BLOCKED")


class HostVerifyTests(unittest.TestCase):
    def test_repo_owned_command_passes_on_unchanged_reviewed_tree(self) -> None:
        runner = FakeRunner(lambda command, kwargs: completed(command, 0, "2 tests OK\n", ""))
        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", lambda path: "base-fingerprint",
            runner=runner, timeout=12,
        )
        self.assertEqual(outcome.result, "PASS")
        self.assertEqual(outcome.command, "make check")
        self.assertEqual(outcome.exit_code, 0)
        self.assertGreaterEqual(outcome.duration_ms, 0)
        self.assertEqual(outcome.baseline, "base-fingerprint")
        self.assertIn("2 tests OK", outcome.output)
        self.assertIn("exit 0", outcome.detail)
        command, kwargs = runner.calls[0]
        self.assertEqual(command, "make check")
        self.assertTrue(kwargs["shell"])
        self.assertEqual(kwargs["cwd"], "/work/repo")
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["timeout"], 12)

    def test_nonzero_exit_records_fail_with_sanitized_output(self) -> None:
        runner = FakeRunner(
            lambda command, kwargs: completed(
                command, 7, "start\n\x1b[31mboom\x1b[0m\x00\n", "stderr line\x07\n"
            )
        )
        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", lambda path: "base-fingerprint", runner=runner
        )
        self.assertEqual(outcome.result, "FAIL")
        self.assertEqual(outcome.exit_code, 7)
        self.assertIn("exit 7", outcome.detail)
        self.assertIn("boom", outcome.output)
        self.assertIn("stderr line", outcome.output)
        self.assertNotIn("\x1b", outcome.output)
        self.assertNotIn("\x00", outcome.output)
        self.assertNotIn("\x07", outcome.output)

    def test_empty_or_auto_discovered_command_is_blocked_without_running(self) -> None:
        for t in (
            ticket(test_cmd=""),
            ticket(test_cmd="   "),
            ticket(test_discovery=2),
        ):
            with self.subTest(ticket=t):
                runner = FakeRunner(lambda command, kwargs: completed(command))
                outcome = verify_gate.host_verify(
                    t, "/work/repo", lambda path: "base-fingerprint", runner=runner
                )
                self.assertEqual(outcome.result, "BLOCKED")
                self.assertIn("no repo-owned verification command", outcome.detail)
                self.assertEqual(runner.calls, [])
                self.assertEqual(outcome.exit_code, -1)

    def test_missing_baseline_is_blocked_without_running(self) -> None:
        runner = FakeRunner(lambda command, kwargs: completed(command))
        outcome = verify_gate.host_verify(
            ticket(verify_baseline=""), "/work/repo", lambda path: "", runner=runner
        )
        self.assertEqual(outcome.result, "BLOCKED")
        self.assertIn("baseline", outcome.detail)
        self.assertEqual(runner.calls, [])

    def test_fingerprint_error_before_command_is_blocked_without_running(self) -> None:
        def broken_fingerprint(path):
            raise OSError("repository unreadable")

        runner = FakeRunner(lambda command, kwargs: completed(command))
        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", broken_fingerprint, runner=runner
        )
        self.assertEqual(outcome.result, "BLOCKED")
        self.assertIn("could not be inspected", outcome.detail)
        self.assertEqual(runner.calls, [])

    def test_tree_changed_before_command_is_blocked_without_running(self) -> None:
        runner = FakeRunner(lambda command, kwargs: completed(command))
        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", lambda path: "different-tree", runner=runner
        )
        self.assertEqual(outcome.result, "BLOCKED")
        self.assertIn("tree changed since review", outcome.detail)
        self.assertEqual(runner.calls, [])

    def test_tree_changed_during_command_is_blocked_even_on_zero_exit(self) -> None:
        seen = iter(["base-fingerprint", "changed-tree"])
        runner = FakeRunner(lambda command, kwargs: completed(command, 0, "ok\n", ""))
        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", lambda path: next(seen), runner=runner
        )
        self.assertEqual(outcome.result, "BLOCKED")
        self.assertIn("tree changed during verification", outcome.detail)
        self.assertEqual(len(runner.calls), 1)

    def test_timeout_is_blocked_with_duration_and_clean_tail(self) -> None:
        def timeout(command, kwargs):
            raise subprocess.TimeoutExpired(
                command, kwargs["timeout"], output="\x1b[31mslow test\x1b[0m\n"
            )

        runner = FakeRunner(timeout)
        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", lambda path: "base-fingerprint", runner=runner, timeout=2
        )
        self.assertEqual(outcome.result, "BLOCKED")
        self.assertIn("timed out", outcome.detail)
        self.assertEqual(outcome.exit_code, -1)
        self.assertGreaterEqual(outcome.duration_ms, 0)
        self.assertIn("slow test", outcome.output)
        self.assertNotIn("\x1b", outcome.output)

    def test_launch_error_is_blocked_never_fail_or_pass(self) -> None:
        def oserror(command, kwargs):
            raise OSError("permission denied")

        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", lambda path: "base-fingerprint", runner=FakeRunner(oserror)
        )
        self.assertEqual(outcome.result, "BLOCKED")
        self.assertIn("could not start", outcome.detail)
        self.assertIn("permission denied", outcome.detail)
        self.assertEqual(outcome.exit_code, -1)

    def test_real_shell_command_passes_and_fails_on_a_hermetic_workspace(self) -> None:
        workspace = tempfile.mkdtemp(prefix="verify-shell-")
        self.addCleanup(shutil.rmtree, workspace, ignore_errors=True)
        good = ticket(test_cmd=f"{shlex.quote(sys.executable)} -c \"print('real ok')\"")
        passed = verify_gate.host_verify(
            good, workspace, lambda path: "base-fingerprint", runner=subprocess.run, timeout=30,
        )
        self.assertEqual(passed.result, "PASS")
        self.assertEqual(passed.exit_code, 0)
        self.assertIn("real ok", passed.output)
        bad = ticket(
            test_cmd=f"{shlex.quote(sys.executable)} -c \"import sys; print('real bad'); sys.exit(3)\""
        )
        failed = verify_gate.host_verify(
            bad, workspace, lambda path: "base-fingerprint", runner=subprocess.run, timeout=30,
        )
        self.assertEqual(failed.result, "FAIL")
        self.assertEqual(failed.exit_code, 3)
        self.assertIn("real bad", failed.output)

    def test_output_is_sanitized_and_bounded(self) -> None:
        lines = [f"line-{i}" for i in range(1, 120)]
        runner = FakeRunner(
            lambda command, kwargs: completed(command, 0, "\n".join(lines) + "\n", "")
        )
        outcome = verify_gate.host_verify(
            ticket(), "/work/repo", lambda path: "base-fingerprint", runner=runner
        )
        self.assertLessEqual(len(outcome.output), 4000)
        self.assertIn("line-119", outcome.output)
        self.assertNotIn("line-1\n", outcome.output)


STORE_CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/test"}},
    "defaults": {"profile": "fast"},
    "verification": {"enabled": True, "maxAttempts": 2, "timeoutMinutes": 20},
    "release": {"enabled": False},
}


class StoreVerificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="verify-gate-store-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.previous_env = {
            name: os.environ.get(name)
            for name in ("T3_REPORTS_DIR", "T3_EVIDENCE_DIR")
        }
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.addCleanup(self._restore_env)
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps(STORE_CONFIG), encoding="utf-8")
        self.store = TicketStore(self.tmp / "tickets.sqlite", self.config_path)
        self.addCleanup(self.store.close)
        self.ticket = self.store.add(
            "Host verification", "t3-workflow", model_profile="fast",
            test_cmd="make check", status="review",
        )

    def _restore_env(self) -> None:
        for name, value in self.previous_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _reviewed(self, baseline: str = "tree-1", run_id: str = "run-1") -> dict:
        tid = self.ticket["id"]
        self.store.attach_verifier(
            tid, "rev-1", run_id, "pi", "opencode-go/test", baseline,
        )
        self.store.record_verdict(tid, "ACCEPT", "looks good")
        return self.store.get(tid)

    def test_host_verification_records_anchored_metadata_and_event(self) -> None:
        ticket = self._reviewed()
        stored = self.store.record_host_verification(
            ticket["id"], "PASS",
            detail="host verification passed: exit 0 (42 ms)",
            baseline="tree-1", command="make check", exit_code=0,
            duration_ms=42, output="ok\x1b[31m\n",
        )
        self.assertEqual(stored["verify_result"], "PASS")
        self.assertEqual(stored["verify_result_source"], "host")
        self.assertEqual(stored["verify_result_baseline"], "tree-1")
        self.assertEqual(stored["verify_result_command"], "make check")
        self.assertEqual(stored["verify_result_exit_code"], 0)
        self.assertEqual(stored["verify_result_duration_ms"], 42)
        self.assertEqual(stored["verify_result_output"], "ok")
        self.assertTrue(stored["verify_result_at"])
        events = self.store.events(ticket["id"])
        result_events = [event for event in events if event["kind"] == "verify-result"]
        self.assertEqual(len(result_events), 1)
        self.assertIn("host", result_events[0]["detail"])

    def test_manual_verification_records_manual_source_without_anchor(self) -> None:
        tid = self.ticket["id"]
        stored = self.store.set_verification_result(tid, "BLOCKED", "fixture missing")
        self.assertEqual(stored["verify_result"], "BLOCKED")
        self.assertEqual(stored["verify_result_source"], "manual")
        self.assertEqual(stored["verify_result_baseline"], "")
        self.assertEqual(stored["verify_result_command"], "")
        self.assertEqual(stored["verify_result_exit_code"], -1)
        self.assertEqual(stored["verify_result_duration_ms"], -1)
        self.assertEqual(stored["verify_result_output"], "")
        self.assertTrue(stored["verify_result_at"])
        event = [e for e in self.store.events(tid) if e["kind"] == "verify-result"][-1]
        self.assertIn("manual", event["detail"])
        with self.assertRaises(TicketError):
            self.store.set_verification_result(tid, "ACCEPT")

    def test_host_result_requires_review_accept_and_matching_baseline(self) -> None:
        tid = self.ticket["id"]
        with self.assertRaises(TicketError):
            self.store.record_host_verification(
                tid, "PASS", detail="ok", baseline="tree-1", command="make check",
                exit_code=0, duration_ms=1, output="",
            )
        self._reviewed()
        with self.assertRaises(TicketError):
            self.store.record_host_verification(
                tid, "PASS", detail="ok", baseline="other-tree", command="make check",
                exit_code=0, duration_ms=1, output="",
            )
        with self.assertRaises(TicketError):
            self.store.record_host_verification(
                tid, "PASS", detail="ok", baseline="", command="make check",
                exit_code=0, duration_ms=1, output="",
            )
        with self.assertRaises(TicketError):
            self.store.record_host_verification(
                tid, "NOPE", detail="ok", baseline="tree-1", command="make check",
                exit_code=0, duration_ms=1, output="",
            )
        # PASS/FAIL need a repo-owned non-empty command, actual exit code, duration and run anchor.
        self.store.record_verdict(tid, "ACCEPT", "ok again")
        for kwargs in (
            {"exit_code": 1, "duration_ms": 1, "command": "make check"},
            {"exit_code": 0, "duration_ms": 1, "command": ""},
            {"exit_code": 0, "duration_ms": -1, "command": "make check"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(TicketError):
                self.store.record_host_verification(
                    tid, "PASS", detail="bad", baseline="tree-1", output="", **kwargs,
                )
        with self.assertRaises(TicketError):
            self.store.record_host_verification(
                tid, "FAIL", detail="bad", baseline="tree-1", command="make check",
                exit_code=0, duration_ms=1, output="",
            )
        with self.assertRaises(TicketError):
            self.store.record_host_verification(
                tid, "FAIL", detail="bad", baseline="tree-1", command="",
                exit_code=1, duration_ms=1, output="",
            )
        self.store.con.execute("update tickets set verify_run_id='' where id=?", (tid,))
        self.store.con.commit()
        with self.assertRaises(TicketError):
            self.store.record_host_verification(
                tid, "PASS", detail="bad", baseline="tree-1", command="make check",
                exit_code=0, duration_ms=1, output="",
            )
        blocked = self.store.record_host_verification(
            tid, "BLOCKED", detail="no repo-owned verification command",
            baseline="tree-1", command="", exit_code=-1, duration_ms=-1, output="",
        )
        self.assertEqual(blocked["verify_result"], "BLOCKED")
        self.assertEqual(blocked["verify_result_source"], "host")

        # A host PASS resets the dedicated host-gate retry counter.
        self.store.set_attempts(tid, verify_gate=2)
        self.store.attach_verifier(tid, "rev-3", "run-3", "pi", "opencode-go/test", "tree-1")
        self.store.record_verdict(tid, "ACCEPT", "ok again")
        passed = self.store.record_host_verification(
            tid, "PASS", detail="ok", baseline="tree-1", command="make check",
            exit_code=0, duration_ms=1, output="",
        )
        self.assertEqual(passed["verify_gate_attempts"], 0)

    def test_new_reviewer_start_and_clear_verifier_invalidate_results(self) -> None:
        ticket = self._reviewed()
        self.store.record_host_verification(
            ticket["id"], "PASS", detail="passed", baseline="tree-1",
            command="make check", exit_code=0, duration_ms=1, output="ok",
        )
        self.assertEqual(self.store.get(ticket["id"])["verify_result"], "PASS")
        restarted = self.store.attach_verifier(
            ticket["id"], "rev-2", "run-2", "pi", "opencode-go/test", "tree-2",
        )
        for field in (
            "verify_result", "verify_result_source", "verify_result_baseline",
            "verify_result_at", "verify_result_command", "verify_result_output",
            "verify_verdict",
        ):
            self.assertEqual(restarted[field], "", field)
        self.assertEqual(restarted["verify_result_exit_code"], -1)
        self.assertEqual(restarted["verify_result_duration_ms"], -1)
        self.assertEqual(restarted["verify_baseline"], "tree-2")
        self.assertTrue(any(e["kind"] == "verify-result" for e in self.store.events(ticket["id"])))

        self.store.record_verdict(ticket["id"], "ACCEPT", "ok")
        self.store.record_host_verification(
            ticket["id"], "PASS", detail="passed", baseline="tree-2",
            command="make check", exit_code=0, duration_ms=1, output="",
        )
        cleared = self.store.clear_verifier(ticket["id"])
        self.assertEqual(cleared["verify_result"], "")
        self.assertEqual(cleared["verify_result_source"], "")
        self.assertEqual(cleared["verify_verdict"], "")
        self.assertEqual(cleared["verify_result_baseline"], "")

    def test_rework_moves_and_claim_clear_stale_verification_and_verdict(self) -> None:
        ticket = self._reviewed()
        self.store.record_host_verification(
            ticket["id"], "PASS", detail="passed", baseline="tree-1",
            command="make check", exit_code=0, duration_ms=1, output="",
        )
        moved = self.store.move(ticket["id"], "in-progress", "rework")
        for field in (
            "verify_result", "verify_result_source", "verify_result_baseline",
            "verify_result_at", "verify_result_command", "verify_result_output",
            "verify_verdict", "verify_baseline",
        ):
            self.assertEqual(moved[field], "", field)
        self.assertTrue(any(e["kind"] == "verify-result" for e in self.store.events(ticket["id"])))

        blocked = self.store.move(ticket["id"], "blocked", "stop")
        self.store.set_verification_result(ticket["id"], "PASS", "manual legacy")
        self.store.record_verdict(ticket["id"], "ACCEPT", "old")
        reopened = self.store.move(ticket["id"], "ready", "retry")
        self.assertEqual(reopened["verify_result"], "")
        self.assertEqual(reopened["verify_result_source"], "")
        self.assertEqual(reopened["verify_verdict"], "")

        self.store.set_verification_result(ticket["id"], "PASS", "manual before claim")
        self.store.record_verdict(ticket["id"], "ACCEPT", "old before claim")
        claimed = self.store.claim(ticket["id"], "worker", start_sha="base")
        self.assertEqual(claimed["verify_result"], "")
        self.assertEqual(claimed["verify_result_source"], "")
        self.assertEqual(claimed["verify_verdict"], "")

    def test_old_database_migrates_additive_verification_columns(self) -> None:
        db = self.tmp / "legacy.sqlite"
        con = sqlite3.connect(db)
        try:
            con.executescript(store_module.SCHEMA)
            con.execute(
                "insert into tickets (id,title,status,project,created_at,updated_at)"
                " values ('T-0001','legacy','backlog','t3-workflow','t','t')"
            )
            con.commit()
        finally:
            con.close()
        store = TicketStore(db, self.config_path)
        try:
            row = store.get("T-0001")
            self.assertEqual(row["verify_result"], "")
            self.assertEqual(row["verify_result_source"], "")
            self.assertEqual(row["verify_result_baseline"], "")
            self.assertEqual(row["verify_result_at"], "")
            self.assertEqual(row["verify_result_command"], "")
            self.assertEqual(row["verify_result_exit_code"], -1)
            self.assertEqual(row["verify_result_duration_ms"], -1)
            self.assertEqual(row["verify_result_output"], "")
            self.assertEqual(row["verify_gate_attempts"], 0)
        finally:
            store.close()

    def test_public_list_exposes_source_and_hides_internal_results_fields(self) -> None:
        ticket = self._reviewed()
        self.store.record_host_verification(
            ticket["id"], "PASS", detail="passed", baseline="tree-1",
            command="make check", exit_code=0, duration_ms=9, output="secret tail",
        )
        row = self.store.list_public()[0]
        self.assertEqual(row["verify_result"], "PASS")
        self.assertEqual(row["verify_result_source"], "host")
        self.assertEqual(row["verify_result_command"], "make check")
        self.assertEqual(row["verify_result_exit_code"], 0)
        self.assertEqual(row["verify_result_duration_ms"], 9)
        self.assertEqual(row["verify_result_detail"], "passed")
        self.assertTrue(row["verify_result_at"])
        self.assertNotIn("verify_result_baseline", row)
        self.assertNotIn("verify_result_output", row)


class WatcherGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="verify-gate-watcher-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.previous_env = {
            name: os.environ.get(name)
            for name in ("T3_REPORTS_DIR", "T3_EVIDENCE_DIR")
        }
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.addCleanup(self._restore_env)
        self.config_path = self.tmp / "config.json"
        self.config = {
            "models": {"fast": {"provider": "pi", "model": "opencode-go/test"}},
            "defaults": {"profile": "fast"},
            "verification": {"enabled": True, "maxAttempts": 2, "timeoutMinutes": 20},
            "retry": {"maxTestAttempts": 2},
            "release": {"enabled": False},
        }
        self._write_config(self.config)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.repo, check=True)
        (self.repo / "app.py").write_text("answer = 1\n")
        subprocess.run(["git", "add", "app.py"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.repo, check=True)
        (self.repo / "app.py").write_text("answer = 2\n")
        self.store = TicketStore(self.tmp / "tickets.sqlite", self.config_path)
        self.addCleanup(self.store.close)

    def _restore_env(self) -> None:
        for name, value in self.previous_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _write_config(self, config: dict) -> None:
        self.config = config
        self.config_path.write_text(json.dumps(config), encoding="utf-8")

    def _reviewed(self, *, test_cmd: str = "true", verdict: str = "ACCEPT",
                  baseline: str | None = None, attach_dev: bool = False) -> dict:
        ticket = self.store.add(
            "Host gate probe", str(self.repo), model_profile="fast",
            test_cmd=test_cmd, status="review",
        )
        self.store.attach_proof(ticket["id"], True, "host test passed")
        if attach_dev:
            self.store.attach_thread(ticket["id"], "dev-1")
        self.store.attach_verifier(
            ticket["id"], "rev-1", "run-1", "pi", "opencode-go/test",
            baseline if baseline is not None else watcher.project_fingerprint(str(self.repo)),
        )
        if verdict:
            self.store.record_verdict(ticket["id"], verdict, "review findings")
        return self.store.get(ticket["id"])

    @staticmethod
    def _host_runner(rc: int = 0, stdout: str = "tests ok\n", stderr: str = "",
                     send_rc: int = 0, calls: list | None = None):
        calls = calls if calls is not None else []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            if isinstance(command, list):
                if command[1:3] == ["thread", "show"]:
                    return subprocess.CompletedProcess(
                        command, 0, json.dumps({"thread": {"latestRunId": "run-old"}}), "")
                if command[1:3] == ["thread", "send"]:
                    return subprocess.CompletedProcess(command, send_rc, "{}", "")
                raise AssertionError(f"unexpected T3 command: {command}")
            return subprocess.CompletedProcess(command, rc, stdout, stderr)

        return runner, calls

    def test_host_gate_pass_records_anchored_result_and_returns_none(self) -> None:
        ticket = self._reviewed()
        runner, calls = self._host_runner(rc=0, stdout="2 tests ok\n")
        handled = watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        )
        self.assertIsNone(handled)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "review")
        self.assertEqual(stored["verify_result"], "PASS")
        self.assertEqual(stored["verify_result_source"], "host")
        self.assertEqual(stored["verify_result_baseline"], stored["verify_baseline"])
        self.assertEqual(stored["verify_result_command"], "true")
        self.assertEqual(stored["verify_result_exit_code"], 0)
        self.assertGreaterEqual(stored["verify_result_duration_ms"], 0)
        self.assertIn("2 tests ok", stored["verify_result_output"])
        self.assertEqual(len(calls), 1)

    def test_host_gate_blocks_missing_or_auto_discovered_command_without_running(self) -> None:
        for test_cmd, discovery in (("", 0), ("pytest -q", 2)):
            with self.subTest(test_cmd=test_cmd, discovery=discovery):
                ticket = self._reviewed(test_cmd=test_cmd)
                if discovery:
                    self.store.set_test_discovery(ticket["id"], discovery, "pytest -q")
                    ticket = self.store.get(ticket["id"])
                runner, calls = self._host_runner()
                message = watcher.host_verification_gate(
                    self.store, ticket, self.config, runner=runner,
                )
                self.assertIn("blocked", message)
                stored = self.store.get(ticket["id"])
                self.assertEqual(stored["status"], "blocked")
                self.assertEqual(stored["verify_result"], "BLOCKED")
                self.assertEqual(stored["verify_result_source"], "host")
                self.assertIn("no repo-owned verification command", stored["verify_result_detail"])
                self.assertEqual(calls, [])
                self.assertTrue(Path(stored["report_path"]).is_file())
                self.assertTrue(Path(stored["evidence_path"]).is_file())

    def test_host_gate_requires_review_accept_run_and_anchor(self) -> None:
        no_accept = self._reviewed(verdict="")
        runner, calls = self._host_runner()
        message = watcher.host_verification_gate(
            self.store, no_accept, self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        stored = self.store.get(no_accept["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_result"], "BLOCKED")
        self.assertEqual(calls, [])

        no_run = self._reviewed()
        self.store.con.execute(
            "update tickets set verify_run_id='' where id=?", (no_run["id"],)
        )
        self.store.con.commit()
        no_run = self.store.get(no_run["id"])
        runner, calls = self._host_runner()
        message = watcher.host_verification_gate(
            self.store, no_run, self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        self.assertEqual(self.store.get(no_run["id"])["verify_result"], "BLOCKED")
        self.assertEqual(calls, [])

    def test_host_gate_blocks_when_tree_changed_after_review(self) -> None:
        ticket = self._reviewed()
        (self.repo / "app.py").write_text("answer = 3\n")
        runner, calls = self._host_runner()
        message = watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_result"], "BLOCKED")
        self.assertIn("tree changed since review", stored["verify_result_detail"])
        self.assertEqual(calls, [])

    def test_host_gate_fail_bounces_to_dev_then_blocks_after_budget(self) -> None:
        ticket = self._reviewed(attach_dev=True)
        runner, calls = self._host_runner(rc=1, stdout="", stderr="boom\nAssertionError: nope\n")
        message = watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        )
        self.assertIn("in-progress", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "in-progress")
        self.assertEqual(stored["verify_gate_attempts"], 1)
        self.assertEqual(stored["test_attempts"], 0)
        self.assertEqual(stored["verify_result"], "")
        self.assertEqual(stored["verify_result_source"], "")
        self.assertEqual(stored["verify_verdict"], "")
        sends = [c for c in calls if isinstance(c[0], list) and c[0][1:3] == ["thread", "send"]]
        self.assertEqual(len(sends), 1)
        self.assertIn("host verification failed", sends[0][1]["input"])
        self.assertIn("AssertionError: nope", sends[0][1]["input"])
        events = self.store.events(ticket["id"])
        self.assertTrue(any(e["kind"] == "verify-result" and "FAIL" in e["detail"]
                            for e in events))

        # Simulate the real dev -> test pass -> review cycle: reset_attempts() and a clean
        # test must not erase the host gate budget; the second host FAIL blocks at 2/2.
        self.store.reset_attempts(ticket["id"])
        self.store.move(ticket["id"], "testing", "dev fixed")
        self.store.move(ticket["id"], "review", "test passed")
        self.store.attach_verifier(
            ticket["id"], "rev-2", "run-2", "pi", "opencode-go/test",
            watcher.project_fingerprint(str(self.repo)),
        )
        self.store.record_verdict(ticket["id"], "ACCEPT", "second accept")
        second = self.store.get(ticket["id"])
        runner, calls = self._host_runner(rc=1, stdout="", stderr="still failing\n")
        message = watcher.host_verification_gate(
            self.store, second, self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_gate_attempts"], 2)
        self.assertEqual(stored["verify_result"], "FAIL")
        self.assertEqual(stored["verify_result_source"], "host")
        self.assertIn("2/2", stored["note"])
        self.assertTrue(Path(stored["report_path"]).is_file())
        self.assertTrue(Path(stored["evidence_path"]).is_file())

    def test_host_gate_fail_blocks_when_findings_cannot_reach_dev(self) -> None:
        ticket = self._reviewed(attach_dev=True)
        runner, calls = self._host_runner(rc=1, stderr="boom\n", send_rc=1)
        message = watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_result"], "FAIL")
        self.assertEqual(stored["verify_result_source"], "host")
        self.assertTrue(Path(stored["report_path"]).is_file())

    def test_host_gate_blocked_on_launch_error_blocks_with_report_evidence(self) -> None:
        ticket = self._reviewed()

        def runner(command, **kwargs):
            raise OSError("cannot execute shell")

        message = watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_result"], "BLOCKED")
        self.assertIn("could not start", stored["verify_result_detail"])
        self.assertTrue(Path(stored["report_path"]).is_file())
        self.assertTrue(Path(stored["evidence_path"]).is_file())
        manifest = json.loads(Path(stored["evidence_path"]).read_text())
        self.assertEqual(manifest["verification"]["result"], "BLOCKED")
        self.assertEqual(manifest["verification"]["source"], "host")
        report = self.store.report(ticket["id"])
        self.assertIn("BLOCKED", report)
        self.assertIn("host", report)

    def test_fingerprint_hashes_untracked_content_and_fails_closed_without_git(self) -> None:
        untracked = self.repo / "untracked-note.txt"
        untracked.write_text("first\n")
        before = watcher.project_fingerprint(str(self.repo))
        self.assertTrue(before)
        untracked.write_text("second\n")
        after = watcher.project_fingerprint(str(self.repo))
        self.assertNotEqual(before, after)
        self.assertEqual(watcher.project_fingerprint(str(self.tmp)), "")

    def test_host_gate_blocks_when_untracked_content_changes_after_review(self) -> None:
        untracked = self.repo / "untracked-note.txt"
        untracked.write_text("reviewed content\n")
        ticket = self._reviewed()
        untracked.write_text("changed after review\n")
        runner, calls = self._host_runner()
        message = watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_result"], "BLOCKED")
        self.assertIn("tree changed since review", stored["verify_result_detail"])
        self.assertEqual(calls, [])

    def test_host_gate_budget_survives_sync_test_and_review_cycle(self) -> None:
        ticket = self._reviewed(test_cmd="true", attach_dev=True)
        runner, calls = self._host_runner(rc=1, stderr="first host failure\n")
        first = watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        )
        self.assertIn("in-progress", first)
        self.assertEqual(self.store.get(ticket["id"])["verify_gate_attempts"], 1)

        def sync_runner(command, **kwargs):  # noqa: ARG001
            if isinstance(command, list) and command[1:3] == ["thread", "show"]:
                if command[-1] == "100":
                    body = {
                        "thread": {"status": "completed", "latestRunId": "run-2"},
                        "messages": [{"role": "assistant", "runId": "run-2", "text": "fixed"}],
                    }
                else:
                    body = {"thread": {"status": "completed", "latestRunId": "run-2"}}
                return subprocess.CompletedProcess(command, 0, json.dumps(body), "")
            raise AssertionError(command)

        watcher.sync_threads(self.store, self.config, runner=sync_runner)
        self.assertEqual(self.store.get(ticket["id"])["status"], "testing")
        self.assertEqual(self.store.get(ticket["id"])["verify_gate_attempts"], 1)
        test_runner = lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "tests pass\n", "")  # noqa: E731
        watcher.run_test(self.store, self.store.get(ticket["id"]), self.config, runner=test_runner)
        self.assertEqual(self.store.get(ticket["id"])["status"], "review")
        self.assertEqual(self.store.get(ticket["id"])["test_attempts"], 0)
        self.assertEqual(self.store.get(ticket["id"])["verify_gate_attempts"], 1)

        # A real reviewer accept through verification_step; the baseline is recomputed fresh.
        accept_runner = self._review_runner()
        watcher.verification_step(
            self.store, self.store.get(ticket["id"]), self.config, "/bin/true", runner=accept_runner,
        )
        handled = watcher.verification_step(
            self.store, self.store.get(ticket["id"]), self.config, "/bin/true", runner=accept_runner,
        )
        self.assertIsNone(handled)
        self.assertEqual(self.store.get(ticket["id"])["verify_verdict"], "ACCEPT")
        runner, calls = self._host_runner(rc=1, stderr="second host failure\n")
        second = watcher.host_verification_gate(
            self.store, self.store.get(ticket["id"]), self.config, runner=runner,
        )
        self.assertIn("blocked", second)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_gate_attempts"], 2)
        self.assertEqual(stored["verify_result"], "FAIL")
        self.assertIn("2/2", stored["note"])

    @staticmethod
    def _review_runner():
        def runner(command, **kwargs):  # noqa: ARG001
            if isinstance(command, list) and command[1:3] == ["thread", "start"]:
                return subprocess.CompletedProcess(
                    command, 0, json.dumps({"threadId": "rev-2", "runId": "run-2"}), "")
            if isinstance(command, list) and command[1:3] == ["thread", "show"]:
                body = {
                    "thread": {"status": "completed", "latestRunId": "run-2", "runCount": 1},
                    "messages": [
                        {"role": "assistant", "runId": "run-2", "text": "VERDICT: ACCEPT"},
                    ],
                }
                return subprocess.CompletedProcess(command, 0, json.dumps(body), "")
            raise AssertionError(command)

        return runner

    def test_host_gate_disabled_does_nothing(self) -> None:
        ticket = self._reviewed()
        config = json.loads(json.dumps(self.config))
        config["verification"]["enabled"] = False
        runner, calls = self._host_runner()
        handled = watcher.host_verification_gate(
            self.store, ticket, config, runner=runner,
        )
        self.assertIsNone(handled)
        self.assertEqual(self.store.get(ticket["id"])["verify_result"], "")
        self.assertEqual(calls, [])

    def test_existing_host_pass_is_reused_only_while_the_tree_matches(self) -> None:
        ticket = self._reviewed()
        runner, calls = self._host_runner()
        watcher.host_verification_gate(self.store, ticket, self.config, runner=runner)
        self.assertEqual(len(calls), 1)
        ticket = self.store.get(ticket["id"])
        runner, calls = self._host_runner()
        self.assertIsNone(watcher.host_verification_gate(
            self.store, ticket, self.config, runner=runner,
        ))
        self.assertEqual(calls, [])
        (self.repo / "app.py").write_text("answer = 4\n")
        runner, calls = self._host_runner()
        message = watcher.host_verification_gate(
            self.store, self.store.get(ticket["id"]), self.config, runner=runner,
        )
        self.assertIn("blocked", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertEqual(stored["verify_result"], "BLOCKED")
        self.assertIn("tree changed since review", stored["verify_result_detail"])
        self.assertEqual(calls, [])

    def test_step_runs_host_gate_after_review_accept_and_before_release(self) -> None:
        # A small git remote lets the real release path finish after the host PASS.
        remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=self.repo, check=True)
        subprocess.run(["git", "push", "-q", "-u", "origin", "main"], cwd=self.repo, check=True)
        config = json.loads(json.dumps(self.config))
        config["release"] = {"enabled": True, "remote": "origin", "mode": "branch",
                             "baseBranch": "main"}
        self._write_config(config)
        ticket = self.store.add(
            "Host gate release", str(self.repo), model_profile="fast",
            test_cmd="true", status="review",
        )
        self.store.attach_proof(ticket["id"], True, "host test passed")
        host_calls = []

        def runner(command, input=None, **kwargs):  # noqa: ARG001
            if isinstance(command, list):
                if command[1:3] == ["thread", "start"]:
                    return subprocess.CompletedProcess(
                        command, 0, json.dumps({"threadId": "rev-1", "runId": "run-1"}), "")
                if command[1:3] == ["thread", "show"]:
                    body = {
                        "thread": {"status": "completed", "latestRunId": "run-1", "runCount": 1},
                        "messages": [
                            {"role": "assistant", "runId": "run-1", "text": "VERDICT: ACCEPT"},
                        ],
                    }
                    return subprocess.CompletedProcess(command, 0, json.dumps(body), "")
                raise AssertionError(command)
            host_calls.append(command)
            return subprocess.CompletedProcess(command, 0, "tests ok\n", "")

        first = watcher.step(self.store, config, "/bin/true", dry_run=False, runner=runner)
        self.assertIn("review started", first)
        self.assertEqual(host_calls, [])
        second = watcher.step(
            self.store, config, "/bin/true", dry_run=False, runner=runner,
        )
        self.assertIn("pushed branch", second)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "done")
        self.assertEqual(stored["verify_result"], "PASS")
        self.assertEqual(stored["verify_result_source"], "host")
        self.assertEqual(stored["verify_result_baseline"], stored["verify_baseline"])
        self.assertEqual(host_calls, ["true"])
        self.assertTrue(stored["branch"].startswith("ticket/"))

    def test_step_dry_run_reports_pending_host_verification(self) -> None:
        ticket = self._reviewed()
        message = watcher.step(
            self.store, self.config, "/bin/true", dry_run=True,
        )
        self.assertIn("host verification", message)
        self.assertEqual(self.store.get(ticket["id"])["verify_result"], "")
        runner, calls = self._host_runner()
        watcher.host_verification_gate(self.store, ticket, self.config, runner=runner)
        message = watcher.step(
            self.store, self.config, "/bin/true", dry_run=True,
        )
        self.assertIn("release", message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
