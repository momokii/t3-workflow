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


if __name__ == "__main__":
    unittest.main(verbosity=2)
