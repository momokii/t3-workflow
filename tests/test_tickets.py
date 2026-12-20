#!/usr/bin/env python3
"""Tests for the ticket store and the dry-run watcher."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from store import TicketError, TicketStore, resolve_profile  # noqa: E402

SPEC = importlib.util.spec_from_file_location("watcher", ROOT / "watcher.py")
watcher = importlib.util.module_from_spec(SPEC)
sys.modules["watcher"] = watcher
SPEC.loader.exec_module(watcher)

CONFIG = {
    "models": {
        "fast": {"provider": "pi", "model": "opencode-go/deepseek-v4.1-flash"},
        "deep": {"provider": "pi", "model": "opencode-go/qwen3.8-max"},
    },
    "defaults": {"profile": "fast"},
    "projects": {"t3-workflow": {"test_cmd": "make check", "profile": "deep"}},
    "t3": {"cli": "/bin/true"},
}


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["T3_REPORTS_DIR"] = str(Path(tempfile.mkdtemp(prefix="reports-")) / "reports")
        self.tmp = Path(tempfile.mkdtemp(prefix="tickets-"))
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config)

    def tearDown(self) -> None:
        self.store.close()

    def test_add_assigns_sequential_ids(self) -> None:
        first = self.store.add("one", "t3-workflow", model_profile="fast")
        second = self.store.add("two", "t3-workflow", model_profile="deep")
        self.assertEqual(first["id"], "T-0001")
        self.assertEqual(second["id"], "T-0002")

    def test_add_rejects_unknown_profile(self) -> None:
        with self.assertRaises(TicketError) as ctx:
            self.store.add("x", "t3-workflow", model_profile="no-such-profile")
        self.assertIn("is not in config", str(ctx.exception))

    def test_transitions_allowed_and_rejected(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast", status="backlog")
        ticket = self.store.move(ticket["id"], "ready")
        self.assertEqual(ticket["status"], "ready")
        with self.assertRaises(TicketError):
            self.store.move(ticket["id"], "done")  # ready → done is not allowed

    def test_claim_is_atomic(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast", status="ready")
        self.store.claim(ticket["id"], "watcher-a")
        with self.assertRaises(TicketError):
            self.store.claim(ticket["id"], "watcher-b")
        self.assertEqual(self.store.get(ticket["id"])["claimed_by"], "watcher-a")

    def test_claim_requires_ready(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast", status="backlog")
        with self.assertRaises(TicketError):
            self.store.claim(ticket["id"], "watcher")

    def test_next_ready_orders_by_priority_then_age(self) -> None:
        low = self.store.add("low", "t3-workflow", model_profile="fast", status="ready", priority=4)
        high = self.store.add("high", "t3-workflow", model_profile="fast", status="ready", priority=1)
        self.assertEqual(self.store.next_ready()["id"], high["id"])
        self.store.claim(high["id"], "w")
        self.assertEqual(self.store.next_ready()["id"], low["id"])

    def test_events_recorded(self) -> None:
        ticket = self.store.add("x", "t3-workflow", model_profile="fast", status="ready")
        self.store.claim(ticket["id"], "w")
        kinds = [event["kind"] for event in self.store.events(ticket["id"])]
        self.assertEqual(kinds, ["created", "claimed"])

    def test_resolve_profile_defaults(self) -> None:
        profile = resolve_profile(CONFIG, "")
        self.assertEqual(profile["name"], "fast")
        self.assertEqual(profile["provider"], "pi")


class EditDeleteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="edit-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config)
        self.ticket = self.store.add("before", "/tmp/p", model_profile="fast", status="backlog")

    def tearDown(self) -> None:
        self.store.close()

    def test_update_changes_fields_and_records_history(self) -> None:
        updated = self.store.update(
            self.ticket["id"], title="after", test_cmd="make check", priority=1
        )
        self.assertEqual(updated["title"], "after")
        self.assertEqual(updated["test_cmd"], "make check")
        self.assertEqual(updated["priority"], 1)
        kinds = [event["kind"] for event in self.store.events(self.ticket["id"])]
        self.assertIn("edited", kinds)

    def test_a_finished_ticket_is_final(self) -> None:
        self.store.move(self.ticket["id"], "ready")
        self.store.claim(self.ticket["id"], "w")
        self.store.move(self.ticket["id"], "testing")
        self.store.move(self.ticket["id"], "review")
        self.store.move(self.ticket["id"], "done")
        with self.assertRaises(TicketError):
            self.store.update(self.ticket["id"], title="late")

    def test_a_ticket_in_flight_needs_force(self) -> None:
        self.store.move(self.ticket["id"], "ready")
        self.store.claim(self.ticket["id"], "w")
        with self.assertRaises(TicketError) as ctx:
            self.store.update(self.ticket["id"], title="mid")
        self.assertIn("force", str(ctx.exception))
        self.assertEqual(self.store.update(self.ticket["id"], force=True, title="mid")["title"], "mid")

    def test_delete_keeps_the_report_and_the_snapshot(self) -> None:
        self.store.attach_proof(self.ticket["id"], True, "ok")
        removed = self.store.delete(self.ticket["id"])
        self.assertEqual(removed["id"], self.ticket["id"])
        with self.assertRaises(TicketError):
            self.store.get(self.ticket["id"])
        report = Path(os.environ["T3_REPORTS_DIR"]) / f"{self.ticket['id']}.md"
        self.assertTrue(report.is_file())
        events = [e for e in self.store.con.execute(
            "select kind, detail from events where ticket_id=?", (self.ticket["id"],)
        )]
        kinds = [event[0] for event in events]
        self.assertIn("deleted", kinds)
        snapshot = next(event[1] for event in events if event[0] == "deleted")
        self.assertIn('"title"', snapshot)


class CliAddTests(unittest.TestCase):
    def test_add_without_test_or_profile_uses_the_project_defaults(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="cli-add-"))
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(tmp / "t.sqlite"),
             "--config", str(config), "add", "one line", "--project", "t3-workflow"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("make check", proc.stdout)
        self.assertIn("deep", proc.stdout)


class CliDetectionTests(unittest.TestCase):
    def test_add_reads_the_projects_declared_test_command(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="cli-detect-"))
        project = tmp / "project"
        project.mkdir()
        (project / "Makefile").write_text("check:\n\ttrue\n")
        t3db = tmp / "t3.sqlite"
        con = sqlite3.connect(t3db)
        con.execute("create table projection_projects"
                    " (project_id text, title text, workspace_root text, deleted_at text)")
        con.execute("insert into projection_projects values ('p1','demo',?,null)", (str(project),))
        con.commit(); con.close()
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        env = dict(os.environ, T3_DB_PATH=str(t3db))
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(tmp / "t.sqlite"),
             "--config", str(config), "add", "one line", "--project", "demo"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("make check", proc.stdout)


class CliShowTests(unittest.TestCase):
    def test_show_prints_the_review_outcome(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="cli-"))
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        store = TicketStore(tmp / "t.sqlite", config)
        ticket = store.add("reviewed", "/tmp/p", model_profile="fast", status="review")
        store.attach_verifier(ticket["id"], "rev-1", "run-1", "pi", "m", "baseline")
        store.record_verdict(ticket["id"], "REJECT", "app.py:1 is wrong")
        store.close()
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(tmp / "t.sqlite"),
             "--config", str(config), "show", ticket["id"]],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("REJECT", proc.stdout)
        self.assertIn("app.py:1 is wrong", proc.stdout)
        self.assertIn("pi / m", proc.stdout)


class WatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="watcher-"))
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config_path)

    def tearDown(self) -> None:
        self.store.close()

    def test_dry_run_changes_nothing(self) -> None:
        ticket = self.store.add("uji", "/tmp/project", model_profile="deep", status="ready")
        message = watcher.run_once(self.store, CONFIG, "/bin/true", dry_run=True)
        self.assertIn("[dry-run]", message)
        self.assertIn("deep", message)
        self.assertEqual(self.store.get(ticket["id"])["status"], "ready")

    def test_run_starts_thread_and_records_it(self) -> None:
        ticket = self.store.add("uji", "/tmp/project", model_profile="fast", status="ready")
        calls: list[list[str]] = []

        def fake_runner(command, input=None, capture_output=True, text=True, timeout=None):  # noqa: ARG001
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, '{"threadId":"abc-123"}', "")

        message = watcher.run_once(self.store, CONFIG, "/bin/true", dry_run=False, runner=fake_runner)
        self.assertIn("abc-123", message)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "in-progress")
        self.assertEqual(stored["thread_id"], "abc-123")
        self.assertIn("--provider", calls[0])
        self.assertIn("pi", calls[0])
        self.assertIn("opencode-go/deepseek-v4.1-flash", calls[0])

    def test_a_failed_start_is_retried_until_the_budget_is_spent(self) -> None:
        ticket = self.store.add("uji", "/tmp/project", model_profile="fast", status="ready")

        def failing_runner(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 3, "", "boom")

        config = json.loads(json.dumps(CONFIG))
        config["retry"] = {"maxThreadAttempts": 2}
        for attempt in (1, 2):
            with self.assertRaises(TicketError):
                watcher.run_once(self.store, config, "/bin/true", dry_run=False, runner=failing_runner)
            stored = self.store.get(ticket["id"])
            expected = "ready" if attempt == 1 else "blocked"
            self.assertEqual(stored["status"], expected, stored["note"])
            self.assertEqual(stored["dev_attempts"], attempt)

    def test_unknown_profile_blocks_the_ticket_instead_of_the_queue(self) -> None:
        ticket = self.store.add("probe", "/tmp/project", status="ready")  # no profile, a default exists
        config = json.loads(json.dumps(CONFIG))
        config["defaults"] = {}
        with self.assertRaises(TicketError):
            watcher.run_once(self.store, config, "/bin/true", dry_run=False)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertIn("model selection", stored["note"])



class AttachmentTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["T3_REPORTS_DIR"] = str(Path(tempfile.mkdtemp(prefix="reports-")) / "reports")
        self.tmp = Path(tempfile.mkdtemp(prefix="attachments-"))
        config = self.tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", config)

    def tearDown(self) -> None:
        self.store.close()

    def test_multiple_attachments_are_normalised_and_cleared(self) -> None:
        ticket = self.store.add("x", "/tmp/p", attachments=["/tmp/a.pdf", "/tmp/a.pdf", "/tmp/b.md"])
        self.assertEqual(ticket["attachments"], ["/tmp/a.pdf", "/tmp/b.md"])
        self.assertEqual(ticket["attachment_path"], "/tmp/a.pdf")
        cleared = self.store.update(ticket["id"], attachments=[])
        self.assertEqual(cleared["attachments"], [])
        self.assertEqual(cleared["attachment_path"], "")

    def test_legacy_single_path_still_loads(self) -> None:
        ticket = self.store.add("x", "/tmp/p", attachment_path="/tmp/legacy.pdf")
        self.assertEqual(ticket["attachments"], ["/tmp/legacy.pdf"])

class ProjectPathTests(unittest.TestCase):
    def test_project_path_none_falls_back_to_default_t3_db(self) -> None:
        # A config without t3.dbPath must not turn the default into a None path.
        from watcher import project_path
        from store import TicketError
        with self.assertRaises(TicketError):
            project_path("some-title", None)


class TicketIdTests(unittest.TestCase):
    def test_a_deleted_id_is_not_reused(self) -> None:
        import json
        import os
        import tempfile
        from pathlib import Path
        from store import TicketStore
        tmp = Path(tempfile.mkdtemp(prefix="ticket-ids-"))
        previous = os.environ.get("T3_REPORTS_DIR")
        os.environ["T3_REPORTS_DIR"] = str(tmp / "reports")
        self.addCleanup(lambda: os.environ.__setitem__("T3_REPORTS_DIR", previous)
                        if previous is not None else os.environ.pop("T3_REPORTS_DIR", None))
        config = tmp / "config.json"
        config.write_text(json.dumps({"models": {"fast": {"provider": "p", "model": "m"}}}))
        store = TicketStore(tmp / "tickets.sqlite", config)
        first = store.add("one", "proj", model_profile="fast")
        second = store.add("two", "proj", model_profile="fast")
        store.delete(second["id"])
        third = store.add("three", "proj", model_profile="fast")
        store.close()
        self.assertEqual(first["id"], "T-0001")
        self.assertEqual(third["id"], "T-0003")


if __name__ == "__main__":
    unittest.main(verbosity=2)
