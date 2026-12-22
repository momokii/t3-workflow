#!/usr/bin/env python3
"""GitHub PR/auto-merge adapter seam.

Production calls `gh`; tests inject a fake runner. This module never pushes a branch and
never merges directly: GitHub's ruleset/auto-merge owns the merge decision after required
checks pass. Auto-merge is only requested; it is not a synchronous merge.
"""

from __future__ import annotations

import re
import subprocess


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


class FakeGitHub:
    """Hermetic test adapter; records calls and returns deterministic PR data."""

    def __init__(self, url: str = "https://github.com/owner/repo/pull/7", number: int = 7):
        self.url = url
        self.number = number
        self.created: list[dict] = []
        self.auto_merges: list[dict] = []

    def create_pull_request(self, path: str, branch: str, base: str, title: str,
                            body_file: str) -> dict:
        self.created.append({"path": path, "branch": branch, "base": base,
                             "title": title, "body_file": body_file})
        return {"url": self.url, "number": self.number}

    def enable_auto_merge(self, path: str, reference: str | int, method: str = "squash") -> None:
        self.auto_merges.append({"path": path, "reference": reference, "method": method})
