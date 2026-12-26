# T-0024 preflight research (2026-12-26)

Question: after preparing T-0024, is moving only that ticket to `ready` sufficient for the real
`t3-workflow` E2E path (host verify -> PR -> required check `check` -> auto-merge -> merge
observation), or is any fix still needed first?

Method: read-only checks of the live ticket database/config, git state, GitHub API, watcher
service environment, plus a pure policy simulation and a temporary checkout test of the exact
deliverable. No live ticket, source, or config was changed by this research. Timestamps are
2026-12-26 ~21:05–21:25 WIB.

## 1. Ticket and live state

- **T-0024** (read-only SQLite `~/.local/state/t3-workflow/tickets.sqlite`):
  `status=backlog`, `project=t3-workflow`, `model_profile=fast`, `test_cmd=make check`,
  `priority=2`, `risk_tier=low`, `trust_level=T2`, `requires_approval=0`, `thread_id=NULL`,
  `verify_result=''`, `merge_state=''`, `deploy_state=''`. Its body targets exactly
  `docs/live-verify-check-20261226.md` and states the owner prerequisites/non-goals; the
  deliverable file does not exist yet (`ls` -> no such file).
- **No active work:** live SQLite has zero tickets outside `done`/`backlog`/`blocked`; the
  watcher log reports `no ticket is ready` on each loop. `t3-board`, `t3-watcher`, `t3-bridge`
  and `t3-backup.timer` are `active`; `/healthz` returned `status=ok`, 19 tickets
  (`backlog=7`, `done=12`).
- **Git is clean and synced:** `git status --short` empty; branch `main`; `HEAD` ==
  `origin/main` == `1963f37` (`Merge pull request #6 ...`). The earlier untracked research note
  is committed and no longer dirties the claim preflight.
- **Trust:** live config has `trust.projects = {"t3-workflow-pilot-20261222": "T3",
  "t3-workflow": "T2"}`; live `trust_audit` has row 2 (`t3-workflow`, `T2`, reason
  `T-0024 required-check auto-merge pilot`). T-0024's snapshot is T2, matching the project
  ceiling. `tickets/policy.py:142-149` (`effective_trust` / clamp) therefore evaluates to T2.
- **Config (safe fields only; `~/.config/t3-workflow/config.json`):** `release.enabled=true`,
  `mode=branch`, `remote=origin`, `pullRequest.enabled=true`, `autoMerge={enabled:true,
  method:squash}`, `mergePoll={enabled:true,maxAttempts:360,timeoutMinutes:720,maxErrors:3}`;
  `deploy={enabled:false, projects={}}`; `verification.enabled=true`; `release.baseBranch` is
  absent, so the code default `main` applies (`watcher.py:581-670` release body).
- **Watcher loaded the current config:** unit `t3-watcher` `ExecMainStartTimestamp` and config
  `mtime` are both `2026-12-26 21:07:16 WIB`; main PID `1748118` is active.

## 2. Real-repo GitHub prerequisites are active

- Repository `momokii/t3-workflow`: `default_branch=main`, `allow_auto_merge=true`,
  `archived=false` (`gh api repos/momokii/t3-workflow --jq ...`).
- Ruleset **`30191795`** (`protect-main-pr-check`) is `enforcement=active` on refs/heads/main:
  deletion + non-fast-forward + `pull_request` (0 approvals, allowed merge methods
  `squash, merge, rebase`) + `required_status_checks` context **`check`** with
  `strict_required_status_checks_policy=true` (`gh api repos/momokii/t3-workflow/rulesets/30191795`).
- Workflow **`check`** (`id=431798851`, path `.github/workflows/check.yml`, state `active`)
  exists and runs `make check` on `push` and `pull_request` (`.github/workflows/check.yml`).
  PR **#6** just ran it on this repo and merged (`state=MERGED`,
  `mergedAt=2026-12-26T14:07:03Z`, merge commit `1963f379a009e4c0f74bd59da72076ccdf5f9bab`),
  so Actions/PAT/merge-by-PR are already proven on the target repo.
- `gh` is authenticated as `momokii` (keyring) with scopes `gist, read:org, repo` (no workflow
  scope needed for this ticket: no workflow file changes).

## 3. Policy and deliverable simulation

- Pure policy simulation using the live T-0024 row, live config and the expected release
  fields (`proof=[PASS]…`, `commit_sha`, `change_recorded=1`, `verify_result=PASS`,
  `verify_result_source=host`, matching `verify_result_baseline == verify_baseline`,
  `verify_verdict=ACCEPT`, `verify_run_id`, events from the row) and changed file
  `docs/live-verify-check-20261226.md`:
  `effective_risk=low` (no reasons), `effective_trust=T2`, `repo_owned_test_command=True`,
  `eval_required=False`, `auto_merge_decision.allowed=True` with no reasons.
  `tickets/store.py` `TRANSITIONS["backlog"]` includes `ready`; no approval is required.
- The exact deliverable was written into a temporary `git archive HEAD` checkout and
  `python3 -m unittest tests.test_docs tests.test_language` ran 28 tests OK (skipped=2). The
  new file is plain English Markdown with no links/headings that violate doc tests; the full
  `make check` already passed on PR #6 (491 tests OK + 27 bridge tests OK) and no code changes
  are pending.
- Runtime seams under the systemd user-manager environment (same context as `t3-watcher`):
  `gh auth status` succeeded via keyring (`gh` + `DBUS_SESSION_BUS_ADDRESS` available),
  `git credential fill` succeeded (password redacted), `git ls-remote origin HEAD` returned
  `1963f37…`, `git push --dry-run` succeeded, and `t3 --version` returned `t3 v0.1.9`.
  Therefore the service can create/push the ticket branch, create the PR, request auto-merge
  and poll the PR without shell-environment fixes.

## 4. Expected result after moving only T-0024 to ready

1. `tickets/cli.py move`/board `backlog → ready` (allowed; no active ticket or dirty tree).
2. Watcher claims with `start_sha=1963f37…`, starts the T3 dev thread with profile `fast`.
3. Dev creates only `docs/live-verify-check-20261226.md`; `make check` proof PASS; independent
   reviewer ACCEPT; host verification records `PASS` source `host` with matching baseline
   (`watcher.py:1195,1315`; `tickets/verify_gate.py:85`).
4. Release pushes `ticket/T-0024-...` and creates a PR (`tickets/github.py:60`); policy allows
   auto-merge and requests `gh pr merge --auto --squash`; GitHub holds it for required `check`.
5. Required `check` runs `make check`; on success GitHub auto-merges. `poll_merges`
   (`watcher.py:748`; `tickets/github_merge.py:83`) records `merge_state=merged`,
   `merge_commit`, `merged_at`; deploy is skipped because `deploy.enabled=false`.

No code/config/ticket edits are required for this happy path. Remaining non-blocking notes:

- The **Owner prerequisites** section in T-0024's body still describes the trust/base steps;
  they are already satisfied now (trust T2, snapshot T2, `main == origin/main`, clean tree).
  It is harmless informational text; no ticket edit is necessary before moving it.
- If GitHub Actions `check` fails (e.g., external runner outage or unexpected CI failure),
  auto-merge will not happen; the ticket will remain `done` with a failed check and feedback
  to the dev thread. That is the designed negative path, not a preflight blocker.
- Out of scope/not proven by T-0024: T-0012 negative/eval matrix (P3/P4/E1), a real deploy
  target and rollback drill, merge/deploy time-series metrics/SLOs, and the minor duplicate
  maintenance-log line in watcher console output. None blocks this ticket's E2E run.

**Conclusion:** yes — after the preparation already completed, moving only T-0024 from
`backlog` to `ready` is sufficient for a real repo E2E run through required check, PR,
auto-merge and merge observation. No further fix is required first.
