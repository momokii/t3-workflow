# Live readiness pilot research (2026-12-26)

Question: is the implemented `t3-workflow` E2E path ready enough to run a real ticket, and what
does a controlled live pilot prove or leave unproven?

Method: read-only inspection of the implementation, live config/state and GitHub APIs, followed
by one controlled live ticket (`T-0023`) on the registered disposable pilot repo
`t3-workflow-pilot-20261222` (synthetic public repo, not owner production code). No secrets are
reproduced here. Config backup before the pilot:
`~/.local/state/t3-workflow/config.pre-t0023.json`.

## 1. Primary sources checked before the pilot

- **Implementation owners:** `watcher.py:1195` (`verification_step`), `watcher.py:1315`
  (`host_verification_gate`), `tickets/verify_gate.py:50,85` (`classify_host_result`,
  `host_verify`), `tickets/github_merge.py:24,43,83` (`merge_poll_settings`,
  `normalise_checks`, `classify_observation`), `tickets/github.py:60`
  (`GhAdapter.view_pull_request`), `tickets/prod_release.py:82,181`
  (`deploy_decision`, `execute_deploy`), `watcher.py:581,748,845` (`release`,
  `poll_merges`, `process_deployments`), `tickets/store.py:1141,1240,1273`
  (`record_host_verification`, `record_merge_observation`, `record_deploy_state`), and
  `tickets/policy.py:142,187,218,240` (`effective_trust`, `effective_risk`,
  `repo_owned_test_command`, `auto_merge_decision`).
- **Live state before the pilot** (read-only SQLite/config): 17 tickets (6 backlog, 11 done);
  0 done tickets had `verify_result`, 0 `merge_state`, 0 `deploy_state`, 0 `trust_audit` rows.
  Live config had `release={enabled:true, mode:branch}` with no PR/autoMerge/mergePoll/trust/
  deploy keys, so defaults were PR off, auto-merge off, trust T0, risk high, deploy off
  (`config.example.json:14-40`; `tickets/policy.py:88-104`).
- **GitHub `t3-workflow` (read-only):** `.github/workflows/check.yml` defines workflow/job
  `check` running `make check`; `gh api repos/momokii/t3-workflow/actions/workflows` returned
  workflow id `431798851`, state `active`; ruleset `30191795` (`protect-main-pr-check`) is
  active on `refs/heads/main` with deletion/non-fast-forward/pull_request (0 approvals) and
  required status check `check` (strict, no bypass).
- **Pilot repo (read-only):** `~/.local/state/t3-workflow-pilot-20261222` is registered in T3;
  local `main` was clean at `30c1505` matching `origin/main`; `python3 -m unittest discover -s
  tests -q` exited 0 (2 tests). GitHub `allow_auto_merge=true`; ruleset `30191515`
  (`protect-main-pr`) is active with deletion/non-fast-forward/PR rules but **no required status
  check**; PR #1/#3 remain open, #2/#4 merged (`gh api` read-only).
- **`gh`:** authenticated as `momokii`; scopes `gist, read:org, repo` (no `workflow` scope).

## 2. Controlled live ticket and result

Operations performed for the pilot:

1. Promoted only the pilot project trust through the audited CLI:
   `python3 tickets/cli.py trust --project t3-workflow-pilot-20261222 --level T3 --reason "Live E2E pilot: verify-gate -> PR/auto-merge -> merge polling -> opt-in deploy (T-0023)"`.
   Result: `trust_audit` row id 1 (T0 → T3) recorded in live SQLite.
2. Temporarily added live config: `release.pullRequest.enabled=true`,
   `release.autoMerge={enabled:true, method:squash}`, `release.mergePoll={enabled:true,
   maxAttempts:360, timeoutMinutes:720, maxErrors:3}`, and a pilot-only `deploy` entry with
   shell commands writing/checking/removing a marker under
   `~/.local/state/t3-workflow-pilot-deploy/marker`. The deploy commands are a synthetic
   pilot proof, not a production deployment target.
3. Created live ticket **T-0023** (`status=ready`, project `t3-workflow-pilot-20261222`,
   profile `fast`, test `python3 -m unittest discover -s tests -q`, priority 2,
   `risk_tier=low`, `trust_level=T3`). Its body asks for a real `multiply(a,b)` helper and
   unit tests in `calc.py`/`tests/test_calc.py` without touching protected paths.
4. Stopped `t3-watcher` during deterministic driving and ran `python3 watcher.py --once` steps
   (claim → dev thread completion → test → review → host verify → release → merge poll/deploy).

Measured result (live SQLite, `/api/tickets`, report and manifest):

- **Lifecycle:** T-0023 `done`; `start_sha=30c1505a15d7…`; changed files `calc.py` and
  `tests/test_calc.py` (2 files, +14/-1); release commit `8476d162f924…`.
- **Independent review/host gate:** `verify_verdict=ACCEPT`; `verify_result=PASS`;
  `verify_result_source=host`; command `python3 -m unittest discover -s tests -q`,
  exit code 0, duration 52 ms; `verify_result_baseline == verify_baseline` =
  `ebef77115e47…`; events `verify-started`, `verify-accept`, `verify-result` present.
- **PR/auto-merge:** PR #5 `https://github.com/momokii/t3-workflow-pilot-20261222/pull/5`;
  event `auto-merge` detail `requested: GitHub auto-merge requested after required checks`.
  Read-only `gh pr view 5 --json state,mergedAt,mergeCommit,statusCheckRollup` after completion:
  `state=MERGED`, `mergedAt=2026-12-26T09:54:58Z`, `mergeCommit=dc8e6154cb39f50e6d7a699b9bcbbd567bf7ec64`,
  `statusCheckRollup=[]` (pilot has no required check).
- **Merge observation:** `merge_state=merged`, `merge_detail=PR merged as dc8e6154cb39`,
  `merge_commit=dc8e6154cb39…`, `merged_at=2026-12-26T09:54:58Z`,
  `merge_poll_attempts=1`, event `merge-merged`.
- **Deploy:** `deploy_state=deployed`, `deploy_exit_code=0`, `deploy_attempts=1`,
  `deploy_commit=dc8e6154cb39…`, `deploy_detail=deploy passed; verification passed (exit 0 (2 ms))`,
  event `deploy-deployed`; marker exists at `~/.local/state/t3-workflow-pilot-deploy/marker`
  with `deployed 2026-12-26T09:55:19Z`.
- **Evidence/report:** `evidence/T-0023.json` has `ticket.risk_tier=low`,
  `ticket.trust_level=T3`, `verification.source=host`, `merge.state=merged`, `deploy.state=deployed`;
  `reports/T-0023.md` includes `Verification: PASS · host`, `Merge`, `Merge detail`, `Deploy`,
  `Deploy detail`, verification output and deploy output. Live open `/api/tickets` exposes
  merge/deploy state, commit, timestamps, exit code and attempts while hiding
  `deploy_command`/`deploy_output` and internal poll fields.
- Run time: created `09:53:23Z`, claimed `09:53:32Z`, dev outcome `09:54:21Z`, release/PR done
  `09:54:59Z`, merge observed/deployed `09:55:19Z` (~116 s end-to-end for this small ticket).

## 3. What this proves and what it does not

**Proven live on the disposable pilot:** clean-workspace claim with recorded start SHA → real T3
dev thread edit → repo-owned host test proof → independent reviewer ACCEPT → automatic host
verification `PASS` with source `host` and matching baseline → release branch push + PR creation
→ GitHub auto-merge request → merge polling records the real merge commit/timestamp → opt-in
deploy executes deploy + mandatory verify commands with exit 0 → report/evidence/API/UI fields
reflect the same facts. This closes the main live gap that was open after the previous code-only
verification.

**Still not proven / bounded by configuration:**

- The pilot repo has **no required status check workflow**, so the GitHub ruleset blocking path
  with a failing/pending `check` was not exercised by T-0023; `t3-workflow` has ruleset
  `30191795` + workflow `check`, but a new ticket there was not run (and its required-check
  outcome was not part of this pilot). The prior negative probes only prove partially: probe
  PR #1 on `t3-workflow` was blocked while pending/failing (`docs/t-0009-live-ruleset.md`).
- `T-0012` P3 (failing test bounce), P4 (BLOCKED reviewer/missing verdict), E1 eval
  broken/working/missing + negative report remain unrun live; eval gate is still only
  covered by hermetic tests.
- Deploy proof is **synthetic marker commands**, not a real cloud/environment deploy; no
  secrets/canary/production target exists in this repository. `deploy` is restored to
  `enabled=false, projects={}` after the pilot; real commands are owner-supplied.
- Production project trust remains untouched (`trust.projects` only has
  `t3-workflow-pilot-20261222: T3`; `t3-workflow`/others remain default T0, risk default high).
  Live config now keeps `release.pullRequest.enabled=true` and `release.autoMerge.enabled=true`
  (with `mergePoll` explicit), which means future releases can open PRs; auto-merge still
  requires an owner-promoted T2+ (low) or T3+ (medium) project trust and non-high risk.
- No multi-worker durable lease, no external time-series merge/deploy metrics/SLO/alerts, and
  no write-flow browser CI; optional browser smoke remains optional.

## 4. Readiness verdict and next ticket

**Verdict:** the implementation is ready to run the controlled E2E happy path and has fresh live
evidence (`T-0023`, PR #5, host PASS, merged `dc8e6154`, deployed exit 0). It is not yet proven
against a real production ruleset/required check on a new ticket or a real deploy target; those
are operational/owner-gated steps, not missing code paths.

Recommended follow-up (owner can queue when ready): run one low-risk ticket on `t3-workflow`
with project trust promoted T2+ and ruleset `30191795`/check `check` observed through
`verify_result=PASS host` → PR → required check → merge observation, then complete the remaining
T-0012 negative/eval matrix before enabling any real production deploy command.

Sources: live read-only SQLite (`~/.local/state/t3-workflow/tickets.sqlite`), live
`/healthz`/`/api/tickets`, `config.pre-t0023.json`, `evidence/T-0023.json`,
`reports/T-0023.md`, GitHub API `repos/momokii/t3-workflow-pilot-20261222/pulls/5`, ruleset
`30191515`, `t3-workflow` ruleset `30191795`, and the implementation files cited above.
