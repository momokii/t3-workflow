#!/usr/bin/env python3
"""GitHub PR/auto-merge adapter seam.

Production calls `gh`; tests inject a fake runner. This module never pushes a branch and
never merges directly: GitHub's ruleset/auto-merge owns the merge decision after required
checks pass. Auto-merge is only requested; it is not a synchronous merge.
"""

from __future__ import annotations

import json
import re
import subprocess

from github_merge import normalise_checks


class GitHubError(RuntimeError):
    """The GitHub adapter could not create a PR or request auto-merge."""


class GhAdapter:
    def __init__(self, runner=subprocess.run, cli: str = "gh"):
        self.runner = runner
        self.cli = cli

    def _run(self, args: list[str], cwd: str, timeout: int = 120) -> subprocess.CompletedProcess:
        command = [self.cli, *args]
        try:
            proc = self.runner(command, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitHubError(f"{type(exc).__name__}: {exc}") from exc
        if proc.returncode != 0:
            detail = ((proc.stderr or "") + (proc.stdout or "")).strip()[:300]
            raise GitHubError(f"gh {' '.join(args[:3])} failed (rc={proc.returncode}): {detail}")
        return proc

    def create_pull_request(self, path: str, branch: str, base: str, title: str,
                            body_file: str) -> dict:
        # `gh pr create` has no `--json` flag (measured with gh 2.108.0). It prints
        # the PR URL on stdout; parse the URL and its numeric id from it.
        proc = self._run([
            "pr", "create", "--base", base, "--head", branch, "--title", title,
            "--body-file", body_file,
        ], cwd=path)
        urls = [line.strip() for line in (proc.stdout or "").splitlines()
                if line.strip().startswith(("http://", "https://"))]
        url = urls[-1] if urls else ""
        match = re.search(r"/pull/(\d+)(?:[/?#]|$)", url)
        if not url or not match:
            raise GitHubError("gh pr create returned no pull request URL")
        return {"url": url, "number": int(match.group(1))}

    def enable_auto_merge(self, path: str, reference: str | int, method: str = "squash") -> None:
        method = str(method or "squash").lower()
        if method not in ("squash", "merge", "rebase"):
            raise GitHubError(f"unsupported auto-merge method: {method}")
        self._run(["pr", "merge", str(reference), "--auto", f"--{method}"], cwd=path)

    def view_pull_request(self, path: str, reference: str | int) -> dict:
        """Observe PR state, merge commit, mergeability and check roll-up."""
        proc = self._run([
            "pr", "view", str(reference), "--json",
            "url,number,state,mergedAt,mergeCommit,mergeable,mergeStateStatus,"
            "statusCheckRollup,headRefName,baseRefName,autoMergeRequest",
        ], cwd=path)
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise GitHubError("gh pr view returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise GitHubError("gh pr view returned a non-object")
        state = str(data.get("state") or "").upper()
        merge_commit = data.get("mergeCommit") or {}
        if not isinstance(merge_commit, dict):
            merge_commit = {}
        try:
            number = int(data.get("number") or 0)
        except (TypeError, ValueError) as exc:
            raise GitHubError("gh pr view returned an invalid PR number") from exc
        return {
            "url": str(data.get("url") or ""),
            "number": number,
            "state": state,
            "merged": state == "MERGED" or bool(data.get("mergedAt")),
            "merged_at": str(data.get("mergedAt") or ""),
            "merge_commit": str(merge_commit.get("oid") or ""),
            "mergeable": str(data.get("mergeable") or "").upper(),
            "merge_state_status": str(data.get("mergeStateStatus") or "").upper(),
            "checks": normalise_checks(data.get("statusCheckRollup")),
            "head_ref": str(data.get("headRefName") or ""),
            "base_ref": str(data.get("baseRefName") or ""),
            "auto_merge_request": bool(data.get("autoMergeRequest")),
        }


class FakeGitHub:
    """Hermetic test adapter; records calls and returns deterministic PR data."""

    def __init__(self, url: str = "https://github.com/owner/repo/pull/7", number: int = 7,
                 view_result: dict | None = None, view_error: str | None = None):
        self.url = url
        self.number = number
        self.created: list[dict] = []
        self.auto_merges: list[dict] = []
        self.view_result = view_result
        self.view_error = view_error
        self.views: list[dict] = []

    def create_pull_request(self, path: str, branch: str, base: str, title: str,
                            body_file: str) -> dict:
        self.created.append({"path": path, "branch": branch, "base": base,
                             "title": title, "body_file": body_file})
        return {"url": self.url, "number": self.number}

    def enable_auto_merge(self, path: str, reference: str | int, method: str = "squash") -> None:
        self.auto_merges.append({"path": path, "reference": reference, "method": method})

    def view_pull_request(self, path: str, reference: str | int) -> dict:
        self.views.append({"path": path, "reference": reference})
        if self.view_error:
            raise GitHubError(self.view_error)
        if self.view_result is not None:
            return dict(self.view_result)
        return {
            "url": self.url, "number": self.number, "state": "OPEN", "merged": False,
            "merged_at": "", "merge_commit": "", "mergeable": "MERGEABLE",
            "merge_state_status": "BLOCKED", "checks": [], "head_ref": "ticket/T-1",
            "base_ref": "main", "auto_merge_request": True,
        }
