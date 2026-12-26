#!/usr/bin/env python3
"""The GitHub adapter is a seam: gh commands are asserted through a fake runner."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from github import GhAdapter, GitHubError  # noqa: E402


class GhAdapterTests(unittest.TestCase):
    def test_create_pr_uses_supported_gh_flags_and_parses_output_url(self) -> None:
        calls = []
        def runner(command, **kwargs):  # noqa: ARG001
            calls.append(command)
            if "--json" in command:
                return subprocess.CompletedProcess(command, 1, "", "unknown flag: --json")
            return subprocess.CompletedProcess(
                command, 0, "Creating pull request...\nhttps://github.com/owner/repo/pull/4\n", ""
            )
        adapter = GhAdapter(runner=runner)
        result = adapter.create_pull_request("/repo", "ticket/T-1", "main", "T-1 · x", "/tmp/body.md")
        self.assertEqual(result, {"url": "https://github.com/owner/repo/pull/4", "number": 4})
        self.assertEqual(calls[0][:3], ["gh", "pr", "create"])
        self.assertNotIn("--json", calls[0])
        self.assertIn("--body-file", calls[0])
        self.assertIn("/tmp/body.md", calls[0])

    def test_create_pr_requires_a_url_in_gh_output(self) -> None:
        def runner(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 0, "no link here\n", "")
        adapter = GhAdapter(runner=runner)
        with self.assertRaises(GitHubError):
            adapter.create_pull_request("/repo", "ticket/T-1", "main", "T-1 · x", "/tmp/body.md")

    def test_auto_merge_uses_github_auto_merge_not_push(self) -> None:
        calls = []
        def runner(command, **kwargs):  # noqa: ARG001
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "", "")
        GhAdapter(runner=runner).enable_auto_merge("/repo", 4, method="squash")
        self.assertEqual(calls, [["gh", "pr", "merge", "4", "--auto", "--squash"]])
        self.assertNotIn("push", " ".join(calls[0]))

    def test_failure_raises_github_error(self) -> None:
        def runner(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 1, "", "not logged in")
        with self.assertRaises(GitHubError):
            GhAdapter(runner=runner).enable_auto_merge("/repo", 4)

    def test_view_pull_request_uses_gh_pr_view_json_and_normalizes_checks(self) -> None:
        calls = []
        payload = {
            "url": "https://github.com/owner/repo/pull/7", "number": 7,
            "state": "MERGED", "mergedAt": "2026-12-24T06:00:00Z",
            "mergeCommit": {"oid": "a" * 40}, "mergeable": "UNKNOWN",
            "mergeStateStatus": "UNKNOWN", "autoMergeRequest": {"enabledAt": "2026-12-24T05:50:00Z"},
            "headRefName": "ticket/T-1", "baseRefName": "main",
            "statusCheckRollup": [
                {"__typename": "CheckRun", "name": "check", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"__typename": "StatusContext", "context": "legacy", "state": "FAILURE"},
            ],
        }

        def runner(command, **kwargs):  # noqa: ARG001
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")

        result = GhAdapter(runner=runner).view_pull_request("/repo", 7)
        self.assertEqual(calls[0][:4], ["gh", "pr", "view", "7"])
        self.assertIn("--json", calls[0])
        self.assertIn("mergeCommit", calls[0][-1])
        self.assertIn("statusCheckRollup", calls[0][-1])
        self.assertEqual(result["state"], "MERGED")
        self.assertTrue(result["merged"])
        self.assertEqual(result["merged_at"], "2026-12-24T06:00:00Z")
        self.assertEqual(result["merge_commit"], "a" * 40)
        self.assertEqual(result["number"], 7)
        self.assertEqual(result["head_ref"], "ticket/T-1")
        self.assertEqual([c["name"] for c in result["checks"]], ["check", "legacy"])
        self.assertEqual(result["checks"][1]["conclusion"], "FAILURE")

    def test_view_pull_request_rejects_bad_output_and_reports_failures(self) -> None:
        def bad_json(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 0, "not json", "")

        with self.assertRaises(GitHubError):
            GhAdapter(runner=bad_json).view_pull_request("/repo", 7)

        def bad_number(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 0, json.dumps({"number": "seven"}), "")

        with self.assertRaises(GitHubError):
            GhAdapter(runner=bad_number).view_pull_request("/repo", 7)

        def failure(command, **kwargs):  # noqa: ARG001
            return subprocess.CompletedProcess(command, 1, "", "HTTP 502: bad gateway")

        with self.assertRaises(GitHubError):
            GhAdapter(runner=failure).view_pull_request("/repo", 7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
