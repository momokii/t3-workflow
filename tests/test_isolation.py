#!/usr/bin/env python3
"""Ticket workspace isolation and ticket-owned release attribution."""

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
    "models": {"fast": {"provider": "pi", "model": "opencode-go/test"}},
    "defaults": {"profile": "fast"},
    "release": {"enabled": True, "remote": "origin", "mode": "branch", "baseBranch": "main"},
    "trust": {"default": "T2", "projects": {}},
}


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def make_repo(base: Path, *, branch_prior: bool = False) -> Path:
    repo = base / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "Test")
    (repo / "app.txt").write_text("base\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "init")
    if branch_prior:
        git(repo, "checkout", "-b", "ticket/prior")
        (repo / "prior.txt").write_text("prior ticket work\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "prior ticket")
    return repo


class IsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="isolation-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config)

    def tearDown(self) -> None:
        self.store.close()

    def test_dirty_workspace_blocks_before_claim_and_starts_no_thread(self) -> None:
        repo = make_repo(self.tmp)
        (repo / "dirty.txt").write_text("someone else's work\n")
        ticket = self.store.add("dirty", str(repo), model_profile="fast", status="ready", test_cmd="true")
        called = []

        def runner(*args, **kwargs):  # noqa: ARG001
            called.append(args)
            return subprocess.CompletedProcess([], 0, '{"threadId":"t-1"}', "")

        note = watcher.run_once(self.store, CONFIG, "/bin/true", dry_run=False, runner=runner)
        self.assertIn("dirty", note)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "blocked")
        self.assertTrue(stored["note"].startswith("workspace dirty"))
        self.assertEqual(called, [])
        self.assertEqual(stored["start_sha"], "")

    def test_clean_git_claim_records_start_sha(self) -> None:
        repo = make_repo(self.tmp)
        ticket = self.store.add("clean", str(repo), model_profile="fast", status="ready", test_cmd="true")
        head = git(repo, "rev-parse", "HEAD")

        def runner(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 0, '{"threadId":"t-1"}', "")

        watcher.run_once(self.store, CONFIG, "/bin/true", dry_run=False, runner=runner)
        stored = self.store.get(ticket["id"])
        self.assertEqual(stored["status"], "in-progress")
        self.assertEqual(stored["start_sha"], head)

    def test_release_refuses_a_workspace_whose_head_moved(self) -> None:
        repo = make_repo(self.tmp)
        ticket = self.store.add("moved", str(repo), model_profile="fast", status="review",
                                test_cmd="true")
        self.store.attach_proof(ticket["id"], True, "ok")
        head = git(repo, "rev-parse", "HEAD")
        self.store.move(ticket["id"], "in-progress") if False else None
        # simulate a claim at an older HEAD, then another commit before release
        self.store.con.execute("update tickets set start_sha=? where id=?", (head, ticket["id"]))
        self.store.con.commit()
        (repo / "other.txt").write_text("moved head\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "unowned")
        with self.assertRaises(TicketError) as ctx:
            watcher.release(self.store, self.store.get(ticket["id"]), CONFIG)
        self.assertIn("HEAD moved", str(ctx.exception))
        self.assertEqual(self.store.get(ticket["id"])["status"], "review")


class TicketOwnedDiffTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="owned-diff-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_EVIDENCE_DIR"] = str(self.tmp / "evidence")
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config)

    def tearDown(self) -> None:
        self.store.close()

    def test_release_uses_start_sha_and_records_only_ticket_changes(self) -> None:
        repo = make_repo(self.tmp, branch_prior=True)
        remote = self.tmp / "remote.git"
        git(self.tmp, "init", "--bare", str(remote))
        git(repo, "remote", "add", "origin", str(remote))
        git(repo, "push", "-u", "origin", "main")
        git(repo, "push", "-u", "origin", "ticket/prior")
        head = git(repo, "rev-parse", "HEAD")
        ticket = self.store.add("owned", str(repo), model_profile="fast", status="review",
                                test_cmd="true")
        self.store.attach_proof(ticket["id"], True, "ok")
        self.store.con.execute("update tickets set start_sha=? where id=?", (head, ticket["id"]))
        self.store.con.commit()
        (repo / "ticket.txt").write_text("ticket work\n")
        watcher.release(self.store, self.store.get(ticket["id"]), CONFIG)
        stored = self.store.get(ticket["id"])
        files = self.store.changed_files(stored)
        self.assertEqual([item["path"] for item in files], ["ticket.txt"])
        self.assertEqual(stored["status"], "done")
        # The branch parent is the prior ticket base, not main.
        parent = git(repo, "rev-parse", "HEAD^")
        self.assertEqual(parent, head)


if __name__ == "__main__":
    unittest.main(verbosity=2)
