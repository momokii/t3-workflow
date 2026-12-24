# T-0009 live ruleset and required-check proof

Measured 2026-12-22 on [`momokii/t3-workflow`](https://github.com/momokii/t3-workflow) `main`.

## Active configuration

- Repository setting `allow_auto_merge=true` (live API PATCH; flags remain off in the service config).
- Ruleset `protect-main-pr-check`, ID `30191795`,
  <https://github.com/momokii/t3-workflow/rules/30191795>:
  - target `branch`, condition `refs/heads/main`, enforcement `active`;
  - `deletion` blocked;
  - `non_fast_forward` blocked (force-push);
  - `pull_request` required with 0 required approvals and editable merge methods;
  - `required_status_checks`: context `check`, strict up-to-date branch policy;
  - `bypass_actors: []` (no agent/actor bypass).
- The check context is the existing workflow job `check` in
  `.github/workflows/check.yml` (`make check`, successful on the prior `main` `f14f4ef` run
  `50840292425`).

## Probe evidence

A temporary worktree branch `probe/t-0009-required-check` from `origin/main` `f14f4ef` added an
intentionally failing `unittest` (`tests/test_probe_required_check.py`, commit `a9cbc35`) and opened
<https://github.com/momokii/t3-workflow/pull/1> without merging it.

- While the required check was pending, `gh pr view 1 --json mergeStateStatus` returned
  `BLOCKED`; `gh pr merge 1 --merge` exited 1 with
  `base branch policy prohibits the merge` and the PR stayed `OPEN`.
- After the check completed with conclusion `FAILURE` (runs `50983960806` / `50983969425`, both
  `check` jobs failed), `mergeStateStatus` stayed `BLOCKED`; `gh pr merge 1 --merge` again exited 1
  and `mergedAt` stayed null.
- The probe PR was then closed without merging (`state=CLOSED`), its branch deleted, and the
  temporary worktree removed.

## Scope and remaining gates

This proves protection on `t3-workflow`'s own `main` and the check-enforcement path. It does not
enable or validate production PR/auto-merge ticket release: `release.pullRequest.enabled` and
`release.autoMerge.enabled` are still off, trust remains default `T0`, `verify_result` remains
manual, and T-0012/E1 external pilot evidence is still required before T-0010. The disposable
repository's own protected-path skip and happy-path merge are recorded in
[docs/t-0008-live-gh-evidence.md](t-0008-live-gh-evidence.md).
