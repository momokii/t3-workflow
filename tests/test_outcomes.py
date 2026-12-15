#!/usr/bin/env python3
"""Per-run dev outcomes: grouping, ordering and the release change set."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from outcomes import (  # noqa: E402
    OutcomeCaptureError,
    capture_thread_outcomes,
    git_change_set,
    outcomes_from_thread,
    parse_name_status,
)


class OutcomeParserTests(unittest.TestCase):
    def test_last_assistant_message_per_run_in_run_order(self) -> None:
        data = {"messages": [
            {"role": "user", "runId": "run-1", "text": "request"},
            {"role": "assistant", "runId": "run-1", "text": "first finding"},
            {"role": "assistant", "runId": "run-1", "text": "final research conclusion"},
            {"role": "user", "runId": "run-2", "text": "review fix"},
            {"role": "assistant", "runId": "run-2", "text": "later fix"},
            {"role": "assistant", "runId": "run-3", "text": ""},
        ]}
        self.assertEqual(outcomes_from_thread(data), [
            {"run_id": "run-1", "ordinal": 1, "text": "final research conclusion"},
            {"run_id": "run-2", "ordinal": 2, "text": "later fix"},
        ])

    def test_user_and_missing_run_messages_are_ignored(self) -> None:
        data = {"messages": [
            {"role": "user", "text": "not an outcome"},
            {"role": "assistant", "text": "no run id"},
            {"role": "assistant", "runId": "r1", "text": "kept"},
        ]}
        self.assertEqual(outcomes_from_thread(data), [{"run_id": "r1", "ordinal": 1, "text": "kept"}])

    def test_empty_thread_shape(self) -> None:
        self.assertEqual(outcomes_from_thread({}), [])
        self.assertEqual(outcomes_from_thread({"thread": {"status": "completed"}}), [])


class CaptureErrorTests(unittest.TestCase):
    def test_a_failed_thread_read_raises_instead_of_claiming_no_outcome(self) -> None:
        class Store:
            def dev_outcomes(self, ticket_id): return [{"run_id": "old", "text": "kept"}]
            def record_dev_outcomes(self, ticket_id, outcomes): raise AssertionError("must not write")
        def failed(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 1, "", "thread unavailable")
        with self.assertRaises(OutcomeCaptureError):
            capture_thread_outcomes(Store(), {"t3": {"cli": "/bin/true"}}, "T-1", "thread-1", runner=failed)


class CaptureEmptyTests(unittest.TestCase):
    def test_an_empty_thread_raises_instead_of_reusing_stale_rows(self) -> None:
        class Store:
            def dev_outcomes(self, ticket_id): return [{"run_id": "old", "text": "stale"}]
            def record_dev_outcomes(self, ticket_id, outcomes): raise AssertionError("must not write")
        def empty(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 0, json.dumps({"messages": []}), "")
        with self.assertRaises(OutcomeCaptureError):
            capture_thread_outcomes(Store(), {"t3": {"cli": "/bin/true"}}, "T-1", "thread-1", runner=empty)

    def test_a_thread_with_no_assistant_outcome_raises(self) -> None:
        class Store:
            def dev_outcomes(self, ticket_id): return []
            def record_dev_outcomes(self, ticket_id, outcomes): raise AssertionError("must not write")
        def user_only(command, **kwargs):  # noqa: ARG001
            body = {"messages": [{"role": "user", "runId": "r1", "text": "request"}]}
            return subprocess.CompletedProcess(command, 0, json.dumps(body), "")
        with self.assertRaises(OutcomeCaptureError):
            capture_thread_outcomes(Store(), {"t3": {"cli": "/bin/true"}}, "T-1", "thread-1", runner=user_only)


class CaptureWarningTests(unittest.TestCase):
    def test_a_full_read_records_a_cap_warning(self) -> None:
        class Store:
            def __init__(self): self.events = []
            def dev_outcomes(self, ticket_id): return []
            def record_dev_outcomes(self, ticket_id, outcomes): self.outcomes = outcomes
            def record_event_once(self, ticket_id, kind, detail): self.events.append((kind, detail)); return True
        store = Store()
        messages = [{"role": "assistant", "runId": f"r{i}", "text": "outcome"} for i in range(1, 101)]
        def capped(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 0, json.dumps({"messages": messages}), "")
        capture_thread_outcomes(store, {"t3": {"cli": "/bin/true"}}, "T-1", "thread-1", runner=capped)
        self.assertEqual(store.events[0][0], "dev-outcome-truncated")


class RenameTests(unittest.TestCase):
    def test_rename_exposes_old_and_new_paths(self) -> None:
        rows = parse_name_status("R100\tAGENTS.md\tdocs/AGENTS.md\nR090\tDockerfile\tdocker.old\n")
        self.assertEqual([row["path"] for row in rows],
                         ["AGENTS.md", "docs/AGENTS.md", "Dockerfile", "docker.old"])
        self.assertTrue(all(row["status"].startswith("R") for row in rows))

    def test_git_change_set_keeps_both_sides_of_a_rename(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="rename-"))
        subprocess.run(["git", "init", "-b", "main"], cwd=tmp, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp, check=True)
        (tmp / "AGENTS.md").write_text("# policy\n")
        subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp, check=True, capture_output=True)
        subprocess.run(["git", "checkout", "-b", "ticket"], cwd=tmp, check=True, capture_output=True)
        (tmp / "docs").mkdir()
        subprocess.run(["git", "mv", "AGENTS.md", "docs/AGENTS.md"], cwd=tmp, check=True)
        subprocess.run(["git", "commit", "-m", "move policy"], cwd=tmp, check=True, capture_output=True)
        _, files, _ = git_change_set(tmp, "HEAD", "main")
        paths = {item["path"] for item in files}
        self.assertEqual(paths, {"AGENTS.md", "docs/AGENTS.md"})
        self.assertTrue(all(item["status"].startswith("R") for item in files))


class ChangeSetTests(unittest.TestCase):
    def test_name_status_and_diffstat(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="changes-"))
        subprocess.run(["git", "init", "-b", "main"], cwd=tmp, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp, check=True)
        (tmp / "a.txt").write_text("one\n")
        subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp, check=True, capture_output=True)
        subprocess.run(["git", "checkout", "-b", "ticket"], cwd=tmp, check=True, capture_output=True)
        (tmp / "a.txt").write_text("two\n")
        (tmp / "docs").mkdir()
        (tmp / "docs" / "V5.md").write_text("research\n")
        subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
        subprocess.run(["git", "commit", "-m", "research"], cwd=tmp, check=True, capture_output=True)
        sha, files, stat = git_change_set(tmp, "HEAD", "main")
        self.assertTrue(sha)
        self.assertIn({"status": "M", "path": "a.txt"}, files)
        self.assertIn({"status": "A", "path": "docs/V5.md"}, files)
        self.assertIn("2 files changed", stat)

    def test_missing_ref_is_an_empty_change_set(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="changes-missing-"))
        subprocess.run(["git", "init", "-b", "main"], cwd=tmp, check=True, capture_output=True)
        self.assertEqual(git_change_set(tmp, "nope", "main"), ("", [], ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
