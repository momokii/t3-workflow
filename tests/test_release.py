#!/usr/bin/env python3
"""Release stage: branch, commit, push to a local bare remote."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from store import TicketError, TicketStore  # noqa: E402

SPEC = importlib.util.spec_from_file_location("watcher", ROOT / "watcher.py")
watcher = importlib.util.module_from_spec(SPEC)
sys.modules["watcher"] = watcher
SPEC.loader.exec_module(watcher)

CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/deepseek-v4.1-flash"}},
    "defaults": {"profile": "fast"},
    "release": {"enabled": True, "remote": "origin", "mode": "branch"},
    "trust": {"default": "T2", "projects": {}},
}


def git(args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


class ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["T3_REPORTS_DIR"] = str(Path(tempfile.mkdtemp(prefix="rel-reports-")) / "reports")
        self.tmp = Path(tempfile.mkdtemp(prefix="release-"))
        self.config_path = self.tmp / "config.json"
        self.config_path.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config_path)

        # repo kerja + remote bare lokal
        self.remote = self.tmp / "remote.git"
        git(["init", "--bare", str(self.remote)], self.tmp)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git(["init", "-b", "main"], self.repo)
        git(["config", "user.email", "t@example.com"], self.repo)
        git(["config", "user.name", "Test"], self.repo)
        (self.repo / "a.txt").write_text("awal\n")
        git(["add", "-A"], self.repo)
        git(["commit", "-m", "chore: init"], self.repo)
        git(["remote", "add", "origin", str(self.remote)], self.repo)
        git(["push", "-u", "origin", "main"], self.repo)

    def tearDown(self) -> None:
        self.store.close()

    def ticket(self):
        """A ticket whose test passed, ready for the release stage."""
        t = self.store.add("Add feature X", str(self.repo), model_profile="fast",
                           status="review", test_cmd="true")
        self.store.attach_proof(t["id"], True, "12 tests OK")
        return self.store.get(t["id"])

    def test_release_pushes_branch_and_finishes_ticket(self) -> None:
        ticket = self.ticket()
        (self.repo / "b.txt").write_text("perubahan\n")
        message = watcher.release(self.store, ticket, CONFIG)
        self.assertIn(ticket["id"], message)

        branches = subprocess.run(
            ["git", "ls-remote", "--heads", str(self.remote)], capture_output=True, text=True
        ).stdout
        self.assertIn("ticket/", branches)

        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "done")
        self.assertIn("ticket/", stored["branch"])
        self.assertTrue(stored["report_path"])
        self.assertTrue(Path(stored["report_path"]).exists())

    def test_a_retried_clean_release_does_not_erase_recorded_changes(self) -> None:
        ticket = self.ticket()
        self.store.set_release_changes(ticket["id"], "abc", [{"status": "M", "path": "kept.txt"}], "1 file")
        watcher.release(self.store, ticket, CONFIG)
        stored = self.store.get(ticket["id"])
        self.assertEqual(self.store.changed_files(stored), [{"status": "M", "path": "kept.txt"}])
        self.assertEqual(stored["commit_sha"], "abc")
        self.assertEqual(stored["change_recorded"], 1)

    def test_release_without_a_readable_base_does_not_claim_an_empty_change_set(self) -> None:
        ticket = self.ticket()
        (self.repo / "b.txt").write_text("perubahan\n")
        config = json.loads(json.dumps(CONFIG))
        config["release"]["baseBranch"] = "no-such-base"
        watcher.release(self.store, ticket, config)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["change_recorded"], 0)
        self.assertEqual(self.store.changed_files(stored), [])
        report = self.store.report(ticket["id"])
        self.assertIn("No release change set was recorded", report)

    def test_release_records_the_changed_files_and_diffstat(self) -> None:
        ticket = self.ticket()
        (self.repo / "b.txt").write_text("perubahan\n")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "V5.md").write_text("research\n")
        watcher.release(self.store, ticket, CONFIG)
        stored = self.store.get(ticket["id"])
        self.assertTrue(stored["commit_sha"])
        self.assertIn({"status": "A", "path": "b.txt"}, self.store.changed_files(stored))
        self.assertIn({"status": "A", "path": "docs/V5.md"}, self.store.changed_files(stored))
        self.assertIn("2 files changed", stored["change_stat"])
        report = self.store.report(ticket["id"])
        self.assertIn("## Deliverables", report)
        self.assertIn("b.txt", report)
        self.assertIn("docs/V5.md", report)
        self.assertIn(stored["branch"], report)
        body = Path(stored["pr_body_path"]).read_text()
        self.assertIn("### What changed", body)
        self.assertIn("docs/V5.md", body)

    def test_a_clean_release_records_an_explicit_empty_change_set(self) -> None:
        ticket = self.ticket()
        watcher.release(self.store, ticket, CONFIG)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["changed_files"], "[]")
        self.assertEqual(stored["commit_sha"], "")
        report = self.store.report(ticket["id"])
        self.assertIn("No files changed", report)
        body_path = self.store.write_pr_body(
            ticket["id"], stored["branch"] or "ticket/clean", str(self.remote)
        )
        body = Path(body_path).read_text()
        self.assertIn("No files changed", body)

    def _verified_ticket(self, risk="low", trust="T2"):
        ticket = self.ticket()
        self.store.update(ticket["id"], risk_tier=risk, trust_level=trust, force=True)
        self.store.attach_verifier(
            ticket["id"], "rev-1", "run-1", "pi", "opencode-go/model",
            "fingerprint-1",
        )
        self.store.record_verdict(ticket["id"], "ACCEPT", "ok")
        self.store.record_host_verification(
            ticket["id"], "PASS", detail="host verification passed",
            baseline="fingerprint-1", command="make check", exit_code=0,
            duration_ms=1, output="tests ok",
        )
        return self.store.get(ticket["id"])

    def _pr_config(self, auto=False, trust="T2"):
        config = json.loads(json.dumps(CONFIG))
        config["release"]["pullRequest"] = {"enabled": True}
        config["release"]["autoMerge"] = {"enabled": auto}
        config["trust"] = {"default": trust, "projects": {}}
        return config

    def test_pr_is_created_and_auto_merge_defaults_off(self) -> None:
        from github import FakeGitHub
        ticket = self._verified_ticket()
        (self.repo / "b.txt").write_text("perubahan\n")
        fake = FakeGitHub()
        watcher.release(self.store, ticket, self._pr_config(auto=False), adapter=fake)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "done")
        self.assertEqual(stored["pull_request_url"], fake.url)
        self.assertEqual(stored["auto_merge_status"], "")
        self.assertEqual(len(fake.created), 1)
        self.assertEqual(fake.created[0]["branch"], stored["branch"])
        self.assertEqual(fake.created[0]["base"], "main")
        self.assertEqual(fake.auto_merges, [])

    def test_auto_merge_is_requested_only_for_eligible_low_risk(self) -> None:
        from github import FakeGitHub
        ticket = self._verified_ticket(risk="low", trust="T2")
        (self.repo / "b.txt").write_text("perubahan\n")
        fake = FakeGitHub()
        watcher.release(self.store, ticket, self._pr_config(auto=True, trust="T2"), adapter=fake)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["auto_merge_status"], "requested")
        self.assertEqual(len(fake.auto_merges), 1)
        self.assertEqual(fake.auto_merges[0]["reference"], fake.number)
        self.assertTrue(Path(stored["evidence_path"]).exists())

    def test_high_risk_and_medium_t2_never_request_auto_merge(self) -> None:
        from github import FakeGitHub
        for risk, trust, needle in (("high", "T4", "high risk"), ("medium", "T2", "requires T3")):
            ticket = self._verified_ticket(risk=risk, trust=trust)
            (self.repo / "b.txt").write_text("perubahan " + risk + "\n")
            fake = FakeGitHub()
            watcher.release(self.store, ticket, self._pr_config(auto=True, trust=trust), adapter=fake)
            stored = self.store.get(ticket["id"])
            self.assertEqual(stored["auto_merge_status"], "skipped")
            self.assertIn(needle, stored["auto_merge_detail"])
            self.assertEqual(fake.auto_merges, [])
            # reset repo for the second iteration
            (self.repo / "b.txt").unlink()
            (self.repo / "b.txt").write_text("perubahan second\n")

    def test_blocked_verification_refuses_release(self) -> None:
        ticket = self.ticket()
        self.store.set_verification_result(ticket["id"], "BLOCKED", "missing fixture")
        with self.assertRaises(TicketError):
            watcher.release(self.store, ticket, CONFIG)
        self.assertEqual(self.store.get(ticket["id"])["status"], "review")

    def test_skill_change_without_eval_is_refused_and_can_be_repaired(self) -> None:
        ticket = self._verified_ticket(risk="low", trust="T2")
        (self.repo / "AGENTS.md").write_text("# policy\n")
        with self.assertRaises(TicketError):
            watcher.release(self.store, ticket, CONFIG)
        self.assertEqual(self.store.get(ticket["id"])["status"], "review")
        self.store.set_eval_result(ticket["id"], "PASS", "eval.json", "dev+holdout")
        message = watcher.release(self.store, self.store.get(ticket["id"]), CONFIG)
        self.assertIn("pushed branch", message)
        self.assertEqual(self.store.get(ticket["id"])["status"], "done")

    def test_protected_path_never_auto_merges_even_when_ticket_is_low(self) -> None:
        from github import FakeGitHub
        ticket = self._verified_ticket(risk="low", trust="T2")
        workflow = self.repo / ".github" / "workflows"
        workflow.mkdir(parents=True)
        (workflow / "check.yml").write_text("name: check\n")
        fake = FakeGitHub()
        watcher.release(self.store, ticket, self._pr_config(auto=True, trust="T2"), adapter=fake)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["auto_merge_status"], "skipped")
        self.assertIn("high risk", stored["auto_merge_detail"])
        self.assertEqual(fake.auto_merges, [])

    def test_auto_discovery_cannot_be_auto_merge_proof(self) -> None:
        from github import FakeGitHub
        ticket = self._verified_ticket()
        self.store.set_test_discovery(ticket["id"], 2, "make check")
        ticket = self.store.get(ticket["id"])
        (self.repo / "b.txt").write_text("perubahan\n")
        fake = FakeGitHub()
        watcher.release(self.store, ticket, self._pr_config(auto=True, trust="T2"), adapter=fake)
        self.assertEqual(self.store.get(ticket["id"])["auto_merge_status"], "skipped")
        self.assertIn("auto-discovered", self.store.get(ticket["id"])["auto_merge_detail"])
        self.assertEqual(fake.auto_merges, [])

    def test_release_leaves_pr_url_empty_for_non_http_remote(self) -> None:
        """A local-path remote produces no PR link — and that is correct."""
        ticket = self.ticket()
        (self.repo / "b.txt").write_text("perubahan\n")
        watcher.release(self.store, ticket, CONFIG)
        self.assertEqual(self.store.get(ticket["id"])["pr_url"], "")

    def test_compare_url_from_ssh_and_https(self) -> None:
        self.assertEqual(
            watcher.compare_url("git@github.com:o/r.git", "main", "b"),
            "https://github.com/o/r/compare/main...b?expand=1",
        )
        self.assertEqual(
            watcher.compare_url("https://github.com/o/r", "main", "b"),
            "https://github.com/o/r/compare/main...b?expand=1",
        )
        self.assertEqual(watcher.compare_url("/tmp/bare.git", "main", "b"), "")

    def test_release_refuses_without_passing_proof(self) -> None:
        ticket = self.store.add("without evidence", str(self.repo), model_profile="fast", status="review")
        with self.assertRaises(TicketError) as ctx:
            watcher.release(self.store, ticket, CONFIG)
        self.assertIn("test evidence", str(ctx.exception))
        self.assertEqual(self.store.get(ticket["id"])["status"], "review")

    def test_release_refuses_unknown_mode(self) -> None:
        ticket = self.ticket()
        (self.repo / "c.txt").write_text("x\n")
        config = json.loads(json.dumps(CONFIG))
        config["release"]["mode"] = "main"
        with self.assertRaises(TicketError):
            watcher.release(self.store, ticket, config)

    def test_release_writes_pr_body(self) -> None:
        ticket = self.ticket()
        (self.repo / "b.txt").write_text("perubahan\n")
        watcher.release(self.store, ticket, CONFIG)
        stored = self.store.get(ticket["id"])
        self.assertTrue(stored["pr_body_path"])
        body = Path(stored["pr_body_path"]).read_text()
        self.assertIn(ticket["id"], body)
        self.assertIn("Test evidence", body)

    def test_release_refuses_without_remote(self) -> None:
        ticket = self.ticket()
        git(["remote", "remove", "origin"], self.repo)
        with self.assertRaises(TicketError) as ctx:
            watcher.release(self.store, ticket, CONFIG)
        self.assertIn("remote", str(ctx.exception))
        self.assertEqual(self.store.get(ticket["id"])["status"], "review")

    def test_step_blocks_a_release_that_can_never_succeed(self) -> None:
        ticket = self.ticket()
        git(["remote", "remove", "origin"], self.repo)
        config = json.loads(json.dumps(CONFIG))
        config["verification"] = {"enabled": False}   # isolate the release path
        with self.assertRaises(TicketError):
            watcher.step(self.store, config, "/bin/true", dry_run=False)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertIn("release:", stored["note"])
        self.assertIn("remote", stored["note"])

    def test_release_refuses_disabled(self) -> None:
        ticket = self.ticket()
        config = json.loads(json.dumps(CONFIG))
        config["release"]["enabled"] = False
        with self.assertRaises(TicketError):
            watcher.release(self.store, ticket, config)

    def test_release_does_not_touch_clean_tree(self) -> None:
        ticket = self.ticket()
        message = watcher.release(self.store, ticket, CONFIG)
        self.assertIn("no changes", message.lower())
        # still finished, but without a new branch
        self.assertEqual(self.store.get(ticket["id"])["status"], "done")


if __name__ == "__main__":
    unittest.main(verbosity=2)
