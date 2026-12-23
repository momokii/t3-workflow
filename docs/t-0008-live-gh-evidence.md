# T-0008 live GitHub proof (disposable pilot)

Measured 2026-12-22 against the public synthetic repository
[`momokii/t3-workflow-pilot-20261222`](https://github.com/momokii/t3-workflow-pilot-20261222),
using isolated state under `~/.local/state/t3-workflow-pilot-t0008/` and a copied config; the
production config, ticket database, and services were not changed. The pilot workspace is
`/home/kelanach/Public/main-linux-kelanach/code-berkah-titipan-tuhan/code/personal_prjct/t3-workflow-pilot-20261222`
and is registered in T3 as `t3-workflow-pilot-20261222`.

## Host and repository setup

- `gh` 2.108.0 is installed at `~/.local/bin/gh`, logged in as `momokii` with `repo` scope.
- The disposable repo was seeded on `main` at `c0ccee3` with `calc.py`, `tests/test_calc.py`, and
  no secrets. `allow_auto_merge=true` (live API PATCH).
- Ruleset `protect-main-pr` (ID `30191515`) is active on `refs/heads/main`: `deletion`,
  `non_fast_forward`, and `pull_request` (0 required approvals, merge/squash/rebase allowed), no
  bypass actors. The repository does not have a checked-in workflow because the host's classic
  PAT lacks the `workflow` scope; the live required-status-check proof for `check` is tracked by
  T-0009 on `t3-workflow`, whose workflow already exists.

## Adapter bug found by the live run

The first attempt was refused by `gh pr create --json` on gh 2.108.0 (`unknown flag: --json`).
Commit `e12a8d8` fixes `tickets/github.py` to parse the URL printed by the supported `gh pr create`
flags and adds a hermetic regression test; `python3 -m unittest tests.test_github -v` passes.

## Happy path: low risk, T2, live auto-merge

- Isolated ticket `T-0002` in `~/.local/state/t3-workflow-pilot-t0008/tickets.sqlite`: title
  `T-0008 live probe 2: subtract helper with repo-owned test`, risk `low`, trust `T2`, repo-owned
  test command `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`, host exit 0
  (proof recorded in the ticket), recorded verification `PASS`.
- Independent review ran in a real T3 thread with `pi/opencode-go/deepseek-v4.1-flash`, returned
  `VERDICT: ACCEPT`, anchored run
  `run:thread:mcp%3Aa152cab6-4f2b-4c95-8d91-d3033ddc1a45:ordinal:1` and tree baseline
  `237fff7d579f20734a3f3506c27537044498864a5c91a1f9516f47fc819bc4b9`.
- Release commit `8bfd6996af4b96f18ab71677718488d36ddef7ea` on
  `ticket/t-0002-t-0008-live-probe-2-subtract-helper-with` created
  <https://github.com/momokii/t3-workflow-pilot-20261222/pull/2> through `GhAdapter`.
  Stored `auto_merge_status=requested`; `gh pr view 2` observed `state=MERGED` at
  `2026-12-22T05:40:03Z` with merge commit `30c1505a15d7b1ef91e5b5ffeb6c84dfe80c2af5` and remote
  `refs/heads/main` at that commit.
- Report and manifest are copied into [`docs/evidence/t-0008/T-0002.md`](evidence/t-0008/T-0002.md)
  and [`docs/evidence/t-0008/T-0002.json`](evidence/t-0008/T-0002.json); the live `gh pr view 2`
  output is in [`docs/evidence/t-0008/pr-2-merged-view.json`](evidence/t-0008/pr-2-merged-view.json).
  `autoMergeRequest` is `null` after the immediate merge; the separate pending probe below shows
  the request object before merge.

## Refusal path: protected path forces high risk

- Isolated ticket `T-0003` was labelled `risk_tier=low` and `trust_level=T2`, but its only change
  was `.github/pilot-note.txt` (`A`). The effective-risk check matched `.github/**`.
- Release commit `c7c93306c9292fc629508cb4c65b49809d9996c2` created
  <https://github.com/momokii/t3-workflow-pilot-20261222/pull/3>; stored
  `auto_merge_status=skipped`, detail
  `high risk never auto-merges; protected path .github/pilot-note.txt matches .github/**`.
  `gh pr view 3` shows `state=OPEN`, `autoMergeRequest=null`, `mergedAt=null`; no auto-merge was
  requested.
- Report and manifest are copied into [`docs/evidence/t-0008/T-0003.md`](evidence/t-0008/T-0003.md)
  and [`docs/evidence/t-0008/T-0003.json`](evidence/t-0008/T-0003.json); the live `gh pr view 3`
  output is in [`docs/evidence/t-0008/pr-3-skipped-view.json`](evidence/t-0008/pr-3-skipped-view.json).

An earlier isolated ticket `T-0001` used an absolute-path project key without a matching
`trust.projects` entry, so it was clamped to `T0`; its PR
<https://github.com/momokii/t3-workflow-pilot-20261222/pull/1> correctly skipped auto-merge with
`low risk requires T2+ (ticket trust T0)`. That first attempt remains open as an audit record and
is not counted as the T2 happy path.

## Pending request observation (before merge)

Because PR #2 had no required checks it merged immediately, leaving `autoMergeRequest` null
afterward. A fourth isolated low-risk/T2 ticket (`T-0004`) ran the same reviewer/release path while
a temporary ruleset required the never-reported status check `check-pending-probe`. Release stored
`auto_merge_status=requested`; `gh pr view 4` then returned a live non-null `autoMergeRequest`
(`mergeMethod: SQUASH`, `enabledAt: 2026-12-22T05:50:33Z`, `enabledBy: momokii`),
`state=OPEN`, `mergedAt=null` and `mergeStateStatus=BLOCKED`. After capturing the pending view,
the temporary ruleset (`30192226`) was deleted; the pending auto-merge then completed and
`gh pr view 4` shows `state=MERGED` at `2026-12-22T05:50:56Z` with merge commit
`cf6acec0dd3a59f0c5357fca07618fbb37ad96bf` (`autoMergeRequest` becomes null after merge). A
simultaneous close/delete-branch command did not prevent the merge; the final state is `MERGED`,
not closed-unmerged. Evidence:
[`docs/evidence/t-0008/pr-4-pending-auto-merge-view.json`](evidence/t-0008/pr-4-pending-auto-merge-view.json)
and [`docs/evidence/t-0008/pr-4-final-view.json`](evidence/t-0008/pr-4-final-view.json).
Its report/manifest are [`docs/evidence/t-0008/T-0004.md`](evidence/t-0008/T-0004.md) and
[`docs/evidence/t-0008/T-0004.json`](evidence/t-0008/T-0004.json).

## Not proven yet

This is control-plane/live adapter evidence for T-0008, not the complete T-0012 external pilot:
full dev → test → review → release tickets, a repository-owned `check` workflow and ruleset
required status check, P3/P4 refusals, E1 eval with a frozen holdout and negative report, and the
T-0010 production enablement remains open (T-0009 ruleset is active on `t3-workflow`). Do not treat this note, the `requested` status
alone, or unit tests as proof of those items.
