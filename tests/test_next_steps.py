#!/usr/bin/env python3
"""Agent next-step candidate, store, watcher reapply/integrate tests.

Hermetic: temporary git repositories/bare remotes, temporary SQLite/reports/evidence and a
fake T3 runner. No live board, T3, network or production state is touched.
"""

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
import next_step as next_step_lib  # noqa: E402

SPEC = importlib.util.spec_from_file_location("watcher", ROOT / "watcher.py")
watcher = importlib.util.module_from_spec(SPEC)
sys.modules["watcher"] = watcher
SPEC.loader.exec_module(watcher)

CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/deepseek-v4.1-flash"}},
    "defaults": {"profile": "fast"},
    "release": {"enabled": True, "remote": "origin", "mode": "branch", "baseBranch": "main"},
    "verification": {"enabled": True, "maxAttempts": 2, "timeoutMinutes": 20, "maxDiffBytes": 60000},
    "retry": {"maxThreadAttempts": 3, "maxTestAttempts": 2, "maxQuotaAttempts": 3, "quotaBackoffMinutes": 60},
    "nextStep": {"directBasePush": True},
}


def git(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)


def commit(repo: Path, filename: str, content: str, message: str) -> str:
    (repo / filename).write_text(content, encoding="utf-8")
    git("add", filename, cwd=repo)
    git("commit", "-qm", message, cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="next-step-"))
        self.reports = self.tmp / "reports"
        self.evidence = self.tmp / "evidence"
        os.environ["T3_REPORTS_DIR"] = str(self.reports)
        os.environ["T3_EVIDENCE_DIR"] = str(self.evidence)
        self.config_path = self.tmp / "config.json"
        self.config = json.loads(json.dumps(CONFIG))
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        self.store = TicketStore(self.tmp / "t.sqlite", self.config_path)
        self.remote = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        self.repo = self.tmp / "project"
        self.repo.mkdir()
        git("init", "-q", "-b", "main", cwd=self.repo)
        git("config", "user.email", "t@example.com", cwd=self.repo)
        git("config", "user.name", "Test", cwd=self.repo)
        git("remote", "add", "origin", str(self.remote), cwd=self.repo)
        self.base_sha = commit(self.repo, "app.py", "print('one')\n", "base")
        git("push", "-qu", "origin", "main", cwd=self.repo)

    def tearDown(self) -> None:
        self.store.close()

    def make_branch(self, name: str, commits: int = 1, from_ref: str = "main") -> tuple[str, list[str]]:
        git("checkout", "-qb", name, from_ref, cwd=self.repo)
        shas = []
        for index in range(commits):
            shas.append(commit(self.repo, "work.py", f"value = {index}\n", f"work {index}"))
        git("checkout", "-q", "main", cwd=self.repo)
        return shas[-1], shas

    def done_ticket(self, branch: str, sha: str, title: str = "Done ticket") -> dict:
        ticket = self.store.add(title, str(self.repo), body="real ticket body",
                                model_profile="fast", test_cmd="true", status="done")
        self.store.set_branch(ticket["id"], branch)
        self.store.set_release_changes(ticket["id"], sha, [{"status": "M", "path": "work.py"}],
                                       "1 file changed")
        report = self.reports / f"{ticket['id']}.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("# real report\n", encoding="utf-8")
        self.store.set_report_path(ticket["id"], str(report))
        return self.store.get(ticket["id"])


class CandidateTests(Base):
    def test_clean_single_commit_offers_integrate_with_real_shas(self) -> None:
        sha, _ = self.make_branch("ticket/t-0001-clean")
        ticket = self.done_ticket("ticket/t-0001-clean", sha)
        result = next_step_lib.compute_candidates(ticket, self.config, str(self.repo))
        self.assertEqual(len(result["candidates"]), 1)
        candidate = result["candidates"][0]
        self.assertEqual(candidate["kind"], "integrate")
        self.assertEqual(candidate["base_sha"], self.base_sha)
        self.assertEqual(candidate["source_sha"], sha)
        self.assertEqual(candidate["commits_ahead"], 1)
        self.assertTrue(candidate["requires_confirmation"])
        self.assertEqual(candidate["confirmation_phrase"], f"merge {ticket['id']} into main")
        self.assertEqual(candidate["integration_path"], "direct")

    def test_stacked_branch_offers_reapply_with_real_reason(self) -> None:
        sha, shas = self.make_branch("ticket/t-0002-stacked", commits=2)
        ticket = self.done_ticket("ticket/t-0002-stacked", sha)
        result = next_step_lib.compute_candidates(ticket, self.config, str(self.repo))
        self.assertEqual(len(result["candidates"]), 1)
        candidate = result["candidates"][0]
        self.assertEqual(candidate["kind"], "reapply")
        self.assertEqual(candidate["source_sha"], sha)
        self.assertIn("2 commits", candidate["reason"])
        self.assertFalse(candidate["requires_confirmation"])
        self.assertNotIn("integrate", [item["kind"] for item in result["candidates"]])

    def test_integrated_branch_offers_nothing(self) -> None:
        ticket = self.done_ticket("main", self.base_sha)
        result = next_step_lib.compute_candidates(ticket, self.config, str(self.repo))
        self.assertEqual(result["candidates"], [])
        self.assertIn("already integrated", result["reasons"][0])

    def test_dirty_workspace_and_unavailable_path_are_explained(self) -> None:
        sha, _ = self.make_branch("ticket/t-0003-clean")
        ticket = self.done_ticket("ticket/t-0003-clean", sha)
        (self.repo / "dirty.txt").write_text("local work\n", encoding="utf-8")
        result = next_step_lib.compute_candidates(ticket, self.config, str(self.repo))
        self.assertEqual(result["candidates"], [])
        self.assertIn("dirty", " ".join(result["reasons"]).lower())
        (self.repo / "dirty.txt").unlink()
        config = json.loads(json.dumps(self.config))
        config["nextStep"] = {"directBasePush": False}
        original = next_step_lib.gh_available
        try:
            next_step_lib.gh_available = lambda: False
            result = next_step_lib.compute_candidates(ticket, config, str(self.repo))
        finally:
            next_step_lib.gh_available = original
        self.assertEqual(result["candidates"], [])
        self.assertIn("directBasePush", " ".join(result["reasons"]))

    def test_completed_reapply_suppresses_duplicate_candidates_and_explains_followup(self) -> None:
        sha, _ = self.make_branch("ticket/t-0005-stacked", commits=2)
        ticket = self.done_ticket("ticket/t-0005-stacked", sha)
        ns = self.store.create_next_step(
            ticket["id"], "reapply", base_branch="main", base_sha=self.base_sha,
            source_branch="ticket/t-0005-stacked", source_sha=sha,
        )
        watcher.process_next_step(self.store, self.config, "/bin/true")
        latest = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(latest["state"], "done")
        preview = next_step_lib.preview_payload(
            self.store.get(ticket["id"]), self.config, str(self.repo),
            active=None, latest=latest,
        )
        self.assertEqual(preview["candidates"], [])
        self.assertIn(latest["followup_ticket_id"], " ".join(preview["reasons"]))
        self.assertEqual(preview["latest"]["followup_ticket_id"], latest["followup_ticket_id"])

    def test_store_rejects_duplicate_active_and_records_events(self) -> None:
        sha, _ = self.make_branch("ticket/t-0004-stacked", commits=2)
        ticket = self.done_ticket("ticket/t-0004-stacked", sha)
        first = self.store.create_next_step(
            ticket["id"], "reapply", base_branch="main", base_sha=self.base_sha,
            source_branch="ticket/t-0004-stacked", source_sha=sha,
        )
        self.assertEqual(first["state"], "queued")
        with self.assertRaises(TicketError):
            self.store.create_next_step(
                ticket["id"], "reapply", base_branch="main", base_sha=self.base_sha,
                source_branch="ticket/t-0004-stacked", source_sha=sha,
            )
        summary = self.store.next_step_summary(ticket["id"])
        self.assertEqual(summary["next_step_id"], first["next_step_id"])
        self.assertEqual(summary["kind"], "reapply")
        updated = self.store.update_next_step(
            first["next_step_id"], state="blocked", note="manual test", event="next-step-blocked",
        )
        self.assertEqual(updated["state"], "blocked")
        kinds = [event["kind"] for event in self.store.events(ticket["id"])]
        self.assertIn("next-step-queued", kinds)
        self.assertIn("next-step-blocked", kinds)
        self.assertIsNone(self.store.active_next_step(ticket["id"]))


class ReapplyTests(Base):
    def test_reapply_creates_one_ready_followup_through_real_parent_data(self) -> None:
        sha, _ = self.make_branch("ticket/t-0019-stacked", commits=2)
        ticket = self.done_ticket("ticket/t-0019-stacked", sha, title="Reapply me")
        ns = self.store.create_next_step(
            ticket["id"], "reapply", base_branch="main", base_sha=self.base_sha,
            source_branch="ticket/t-0019-stacked", source_sha=sha,
        )
        message = watcher.process_next_step(self.store, self.config, "/bin/true")
        self.assertIn("follow-up", message)
        updated = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(updated["state"], "done")
        child_id = updated["followup_ticket_id"]
        self.assertTrue(child_id)
        self.assertEqual(self.store.get(ticket["id"])["status"], "done")
        child = self.store.get(child_id)
        self.assertEqual(child["status"], "ready")
        self.assertEqual(child["project"], str(self.repo))
        self.assertEqual(child["model_profile"], "fast")
        self.assertEqual(child["test_cmd"], "true")
        self.assertIn(ticket["id"], child["body"])
        self.assertIn("ticket/t-0019-stacked", child["body"])
        self.assertIn(sha, child["body"])
        self.assertIn(self.base_sha, child["body"])
        self.assertIn(str(self.reports / f"{ticket['id']}.md"), child["body"])
        self.assertIn("real ticket body", child["body"])
        self.assertEqual(self.store.next_ready()["id"], child_id)
        self.assertTrue(Path(updated["report_path"]).is_file())
        self.assertTrue(Path(updated["evidence_path"]).is_file())
        manifest = json.loads(Path(updated["evidence_path"]).read_text())
        self.assertEqual(manifest["kind"], "reapply")
        self.assertEqual(manifest["followup_ticket_id"], child_id)
        self.assertEqual(manifest["state"], "done")
        kinds = [event["kind"] for event in self.store.events(ticket["id"])]
        self.assertIn("next-step-created", kinds)
        self.assertIn("next-step-parent", [event["kind"] for event in self.store.events(child_id)])

    def test_reapply_dirty_workspace_blocks_without_child(self) -> None:
        sha, _ = self.make_branch("ticket/t-0020-stacked", commits=2)
        ticket = self.done_ticket("ticket/t-0020-stacked", sha)
        ns = self.store.create_next_step(
            ticket["id"], "reapply", base_branch="main", base_sha=self.base_sha,
            source_branch="ticket/t-0020-stacked", source_sha=sha,
        )
        (self.repo / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
        before = len(self.store.list())
        message = watcher.process_next_step(self.store, self.config, "/bin/true")
        self.assertIn("blocked", message)
        updated = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(updated["state"], "blocked")
        self.assertEqual(updated["followup_ticket_id"], "")
        self.assertIn("dirty", updated["note"].lower())
        self.assertEqual(len(self.store.list()), before)
        self.assertTrue(Path(updated["report_path"]).is_file())


class FakeT3:
    def __init__(self, verdict: str = "VERDICT: ACCEPT", test_rc: int = 0, fail_start: bool = False) -> None:
        self.verdict = verdict
        self.test_rc = test_rc
        self.fail_start = fail_start
        self.calls: list[tuple[object, str | None]] = []
        self.test_calls: list[str] = []

    def __call__(self, command, input=None, **kwargs):  # noqa: ARG002
        self.calls.append((command, input))
        if isinstance(command, str):
            self.test_calls.append(command)
            return subprocess.CompletedProcess(command, self.test_rc, "test output", "")
        if command[1:3] == ["thread", "start"]:
            if self.fail_start:
                return subprocess.CompletedProcess(command, 1, "", "start failed")
            title = command[command.index("--title") + 1] if "--title" in command else ""
            if "review" in title:
                payload = {"threadId": "review-1", "runId": "run-review"}
            else:
                payload = {"threadId": "agent-1", "runId": "run-agent"}
            return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")
        if command[1:3] == ["thread", "show"]:
            thread_id = command[3]
            if thread_id == "agent-1":
                body = {"thread": {"status": "completed", "latestRunId": "run-agent", "runCount": 1}, "messages": []}
            else:
                body = {
                    "thread": {"status": "completed", "latestRunId": "run-review", "runCount": 1},
                    "messages": [
                        {"role": "user", "runId": "run-review", "text": "review"},
                        {"role": "assistant", "runId": "run-review", "text": f"reviewed\n{self.verdict}"},
                    ],
                }
            return subprocess.CompletedProcess(command, 0, json.dumps(body), "")
        if command[1:3] == ["thread", "send"]:
            return subprocess.CompletedProcess(command, 0, '{"ok":true}', "")
        raise AssertionError(f"unexpected command: {command}")


class IntegrateTests(Base):
    def setup_integrate(self, stacked: bool = False) -> tuple[dict, dict, str]:
        sha, _ = self.make_branch("ticket/t-0030-integrate", commits=2 if stacked else 1)
        ticket = self.done_ticket("ticket/t-0030-integrate", sha, title="Integrate me")
        base_branch = self.config["release"]["baseBranch"]
        ns = self.store.create_next_step(
            ticket["id"], "integrate", base_branch=base_branch, base_sha=self.base_sha,
            source_branch="ticket/t-0030-integrate", source_sha=sha,
            confirmation=next_step_lib.confirmation_phrase(ticket["id"], base_branch),
        )
        return ticket, ns, sha

    def merge_in_worktree(self, ns: dict, source_sha: str) -> None:
        worktree = Path(ns["worktree_path"])
        self.assertTrue(worktree.is_dir())
        proc = git("merge", "--ff-only", source_sha, cwd=worktree)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_integrate_success_validates_tests_review_and_pushes_base_with_confirmation(self) -> None:
        ticket, ns, sha = self.setup_integrate()
        fake = FakeT3()
        first = watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        self.assertIn("agent started", first)
        started = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(started["state"], "in-progress")
        self.assertEqual(started["thread_id"], "agent-1")
        self.assertTrue(Path(started["worktree_path"]).is_dir())
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.repo).stdout.strip(), self.base_sha)
        self.merge_in_worktree(started, sha)
        second = watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        self.assertIn("review started", second)
        reviewing = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(reviewing["state"], "review")
        self.assertEqual(reviewing["verify_thread_id"], "review-1")
        self.assertTrue(reviewing["proof"].startswith("[PASS]"))
        third = watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        self.assertIn("integrated", third)
        done = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(done["state"], "done")
        self.assertEqual(done["result_sha"], sha)
        self.assertTrue(done["note"].startswith("integrated"))
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.repo).stdout.strip(), sha)
        remote_head = subprocess.run(
            ["git", "--git-dir", str(self.remote), "rev-parse", "refs/heads/main"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertEqual(remote_head, sha)
        self.assertTrue(Path(done["report_path"]).is_file())
        manifest = json.loads(Path(done["evidence_path"]).read_text())
        self.assertEqual(manifest["state"], "done")
        self.assertEqual(manifest["verify_verdict"], "ACCEPT")
        self.assertEqual(manifest["confirmation"], next_step_lib.confirmation_phrase(ticket["id"], "main"))
        self.assertIn("next-step-done", [event["kind"] for event in self.store.events(ticket["id"])])
        self.assertFalse(Path(done["worktree_path"]).exists())

    def test_integrate_wrong_confirmation_blocks_without_worktree_or_push(self) -> None:
        sha, _ = self.make_branch("ticket/t-0031-integrate")
        ticket = self.done_ticket("ticket/t-0031-integrate", sha)
        ns = self.store.create_next_step(
            ticket["id"], "integrate", base_branch="main", base_sha=self.base_sha,
            source_branch="ticket/t-0031-integrate", source_sha=sha,
            confirmation="not the phrase",
        )
        message = watcher.process_next_step(self.store, self.config, "/bin/true", runner=FakeT3())
        self.assertIn("blocked", message)
        done = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(done["state"], "blocked")
        self.assertIn("confirmation", done["note"])
        self.assertEqual(done["worktree_path"], "")
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.repo).stdout.strip(), self.base_sha)

    def test_integrate_test_failure_blocks_and_keeps_base(self) -> None:
        ticket, ns, sha = self.setup_integrate()
        config = json.loads(json.dumps(self.config))
        config["retry"]["maxTestAttempts"] = 1
        fake = FakeT3(test_rc=1)
        watcher.process_next_step(self.store, config, "/bin/true", runner=fake)
        started = self.store.get_next_step(ns["next_step_id"])
        self.merge_in_worktree(started, sha)
        message = watcher.process_next_step(self.store, config, "/bin/true", runner=fake)
        self.assertIn("test failed", message)
        done = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(done["state"], "blocked")
        self.assertTrue(done["proof"].startswith("[FAIL]"))
        self.assertTrue(Path(done["report_path"]).is_file())
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.repo).stdout.strip(), self.base_sha)
        self.assertTrue(Path(done["worktree_path"]).is_dir())  # preserved on block

    def test_integrate_reject_blocks_and_keeps_base(self) -> None:
        ticket, ns, sha = self.setup_integrate()
        fake = FakeT3(verdict="VERDICT: REJECT")
        watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        started = self.store.get_next_step(ns["next_step_id"])
        self.merge_in_worktree(started, sha)
        watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        message = watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        self.assertIn("blocked", message)
        done = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(done["state"], "blocked")
        self.assertIn("review", done["note"].lower())
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.repo).stdout.strip(), self.base_sha)
        self.assertEqual(git("rev-parse", "refs/remotes/origin/main", cwd=self.repo).stdout.strip(), self.base_sha)

    def test_integrate_base_moved_before_finalization_blocks(self) -> None:
        ticket, ns, sha = self.setup_integrate()
        fake = FakeT3()
        watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        started = self.store.get_next_step(ns["next_step_id"])
        self.merge_in_worktree(started, sha)
        watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        # Simulate another commit landing on the base before finalization.
        git("checkout", "-q", "main", cwd=self.repo)
        competing = commit(self.repo, "other.py", "x = 1\n", "competing")
        message = watcher.process_next_step(self.store, self.config, "/bin/true", runner=fake)
        self.assertIn("moved", message)
        done = self.store.get_next_step(ns["next_step_id"])
        self.assertEqual(done["state"], "blocked")
        self.assertIn("moved", done["note"])
        self.assertEqual(git("rev-parse", "HEAD", cwd=self.repo).stdout.strip(), competing)


if __name__ == "__main__":
    unittest.main()
