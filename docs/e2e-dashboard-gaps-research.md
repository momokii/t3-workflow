# E2E dashboard/automation readiness: gaps, UI E2E and Backlog filtering

Read-only research note. Measured 2026-12-20 at `main` `16407c9` from the live board
(`http://100.124.184.116:8787`), `GET /api/tickets`/`/healthz`, live config
`~/.config/t3-workflow/config.json`, `command -v gh`, `git ls-remote`, and read-only GitHub
API. No tokens or secrets are reproduced. Live: 14 tickets (6 Backlog, 8 Done, 0 active, 0
approvals), watcher heartbeat `ok`, backup age ~29,130s. `gh` is absent. `origin` is
`https://github.com/momokii/t3-workflow.git`, `main` at `16407c9`. Unauthenticated
`/repos/momokii/t3-workflow/rulesets` returned `200 []`; branch protection returned `401
Requires authentication`. No live ticket has `pull_request_url`, `auto_merge_status` or
`verify_result`.

## 1. Current flow map: implemented, unproven, human-gated

1. **Intake/adopt:** board/API creates a ticket; an existing T3 thread can be adopted as
   `in-progress` and keeps context. State machine: `backlog→ready→in-progress→testing→review→done`
   (`tickets/store.py:42-51`; `docs/usage.md:65-74`; `README.md:274`). `requires_approval` is
   a deliberate human gate (`docs/usage.md:78-87`).
2. **Claim/dev:** single watcher polls every 120s, selects ready by priority/created, blocks a
   dirty git workspace, records `start_sha`, claims atomically (`watcher.py:422-479`;
   `tickets/store.py:721-735`; `tickets/workspace.py:26-55`). Dev starts a T3 thread or
   continues the adopted/previous thread (`watcher.py:445-520`). Dirty workspaces wait for a
   human; `maxConcurrent=1` serializes work.
3. **Test:** host runs repo-owned `test_cmd` with `shell=True`; exit code becomes
   `[PASS]/[FAIL]`; failures bounce to dev bounded by `maxTestAttempts`; missing command
   triggers one auto-discovery request marked `test_discovery=2`, ineligible for auto-merge
   (`watcher.py:1171-1222`; `tickets/policy.py:218-232`).
4. **Independent review:** a fresh T3 thread in the **same project folder** (no worktree or
   read-only sandbox), same harness/model by default, receives proof plus `git status` and
   `git diff HEAD`; last line must be `VERDICT: ACCEPT|REJECT`; verdict is anchored to
   `verify_run_id` and tree fingerprint; rejections bounce findings bounded by
   `verification.maxAttempts`; reviewer infrastructure failures retry bounded by
   `maxInfraAttempts` (`watcher.py:763-1086`; `docs/usage.md:91-115`; `docs/autonomy.md:22-33`).
5. **Verification/eval/evidence:** `verify_result` (`PASS|FAIL|BLOCKED`) is recorded only by
   CLI `verify-result` (`tickets/cli.py:217,321-322`); the watcher never writes PASS.
   **No ordinary ticket can auto-merge** because policy requires `verify_result == PASS`
   (`tickets/policy.py:273-275`). Live T-0014/T-0018/T-0019 are `done` with reviewer ACCEPT but
   empty `verify_result`. Eval validates a recorded JSON, not execution; required for
   skill/rule/prompt/feature-map/`evals/**` paths (`tickets/eval_gate.py:28,71-159`;
   `tickets/policy.py:36-46,210-216`; `evals/run_eval.py:1-6`). Reports and manifests are
   written on `done` **and** `blocked` (`tickets/store.py:542-543,695-712`;
   `tickets/evidence.py:77-158`).
6. **Release → PR → merge:** release requires `[PASS]`, refuses FAIL/BLOCKED, requires
   `HEAD == start_sha` and a remote; branches from `start_sha`, stages only changed workspace
   paths, commits/pushes `ticket/T-xxxx-…` (never base), records commit delta, writes PR
   body/report/manifest (`watcher.py:577-678`). Optional `gh pr create` / `gh pr merge --auto`
   only when both `pullRequest.enabled` and `autoMerge.enabled` are on and the policy matrix
   passes (`tickets/github.py:35-54`; `tickets/policy.py:240-286`; `watcher.py:679-713`).
   **Ticket moves `done` at push/request** (`watcher.py:713`); there is no merge polling,
   required-check capture, post-merge verification, deploy or rollback
   (`README.md:463-464`; `docs/autonomy.md:43-46`; `spec/SPEC-risk-trust-v1.md:110-112`).

**Live config (safe fields only):** `release={enabled:true, remote:"origin", mode:"branch"}`;
no `pullRequest`/`autoMerge`/`risk`/`trust` blocks, so PR and auto-merge are off, risk defaults
`high`, trust defaults `T0` (`config.example.json:14-43`; `tickets/policy.py:88-104,240-248`).
`retry={maxThreadAttempts:3,maxTestAttempts:3,maxQuotaAttempts:3,quotaBackoffMinutes:60}`;
`verification={enabled:true,profile:"",maxAttempts:2,timeoutMinutes:20,maxDiffBytes:60000}`;
`watcher={intervalSeconds:120,maxConcurrent:1,enabled:true}`; `maxInProgressMinutes=180`.
Project commands: `t3-workflow`→`make check`, `e2e-loop-1795834852`→`python3 -m unittest
discover -s tests -q`.

**Implemented/tested:** this session `make check` passed (400 tests in `tests/`, 2 skipped; 27
bridge tests); browser smoke passed 12/12 surfaces (§3). Hermetic coverage includes the policy
matrix, fake `gh` adapter, bare-remote branch push, refusals, eval gate, isolation and review
anchoring (`tests/test_policy.py`; `tests/test_github.py`; `tests/test_release.py:159-242`;
`tests/test_flow.py`; `tests/test_verify.py`). **Unproven/live-blocked:** live `gh` auth,
real PR creation, ruleset enforcement, automated verification result, actual merge after checks,
post-merge CI, deploy. `T-0008`–`T-0012` remain Backlog; `T-0013` is an unrelated BoxBox ticket.
`T-0012` must be an external disposable-project pilot, not self-repo evidence
(`docs/cross-repo-validation-research.md:8-31,72-80`; `docs/e2e-setup-testing-research.md:31-39`).

## 2. Gap list for autonomous multi-project E2E up to prod

- **Test proof/repo-owned command:** implemented (exit-code gate, policy matrix, auto-discovery
  ineligible). Remaining: no CI/artifact ingestion, shared workspace, single worker, dirty
  workspaces block instead of preserve/clean (`docs/usage.md:526-544`; `docs/autonomy.md:29-37`).
- **Eval/verification:** eval gate is stdlib and covers broken/working/missing, frozen holdout,
  different judge, budgets (`tickets/eval_gate.py:17-31,71-159`). Missing real E1 execution
  (`T-0012`) and an honest automated verification stage that records `verify_result` without
  violating AGENTS invariant 16 (`AGENTS.md:68-69`); no ticket exists. This is the P0 gate for
  auto-merge.
- **GitHub PR/auto-merge/rulesets/required checks:** adapter exists; blocked by absent `gh`,
  live flags off, no confirmed ruleset. GitHub auto-merge waits for required reviews/checks
  ([auto-merge](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/automatically-merging-a-pull-request));
  rulesets require PRs/status checks and block force-push/deletion
  ([about rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets),
  [available rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets),
  [branch protection](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches));
  `gh pr merge --auto` only requests it ([gh manual](https://cli.github.com/manual/gh_pr_merge)).
  Map: `T-0008` (gh + live adapter), `T-0009` (ruleset/required check), `T-0010` (flags/trust),
  `T-0012` (pilot). Missing: **async merge polling/conflict/failed-check handling** — ticket is
  `done` before merge and the state machine has no merged state (`watcher.py:713`;
  `tickets/store.py:42-51`). New ticket needed.
- **Post-merge verification:** none; no `mergedAt`/merge commit/check conclusion/post-merge
  smoke capture (`tickets/evidence.py:146-150`). New ticket; `T-0012` only observes `mergedAt`.
- **Prod/deploy/rollback:** explicitly out of scope, no code (`README.md:464`;
  `spec/SPEC-risk-trust-v1.md:110-112`; `AGENTS.md:59-64`). "Up to prod" needs a separate
  spec/ADR: deploy target per project, environments/protection/secrets
  ([GitHub environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments),
  [Actions secrets](https://docs.github.com/en/actions/concepts/security/secrets)), deploy after
  merge, smoke/health, canary, rollback; never auto-deploy high risk. No ticket.
- **Secrets:** board auth/CSP/tailnet boundary exist (`AGENTS.md:50-58`); ticket bodies are
  stored/echoed so no secrets (`docs/usage.md:505-507`). Missing: target-repo secret
  provisioning/rotation, environment-scoped deploy secrets, secret scanning, keeping secrets
  out of prompts/reports/artifacts. Depends on the deploy contract.
- **Persistent agent/recovery:** watcher is a single polling loop with heartbeat, atomic claim,
  bounded retries, quota backoff (3×60 min then blocked) and 180-min wall-clock block
  (`watcher.py:319-355,1229-1250,1322-1348`). No durable queue/lease, stage crash-recovery tests
  or multi-worker design; `maxConcurrent=1` is global; per-ticket worktrees registered as T3
  projects are deferred (`spec/SPEC-ticket-flow-e2e.md:136-141`; ADR-002). Dirty workspaces
  never auto-clean; Force move (recorded), Retry and approvals are human progress controls
  (`docs/usage.md:65-87`). New ticket for durable worker/crash tests, later worktrees/concurrency.
  T-0015–T-0017 (done) fixed isolation, blocked evidence and report truth.
- **Observability/metrics/SLO:** `/healthz` has counts/heartbeat/backup age; `/metrics` has
  event aggregates, attempts, auto-merge status, verdicts, wall-clock, false-accept
  (`board/server.py:411-540`; `README.md:469`). Missing external history, alert rules, SLOs,
  merge/PR/CI/deploy metrics, queue wait/stage duration, failure classes, retry-exhaustion
  alerts; operations only shows sample heartbeat/backup PromQL (`docs/operations.md:325-389`).
  New ticket; no dormant ticket covers it.
- **Backups/evidence:** backup families are DB, reports, attachments, audit only; manifests are
  not captured (`tickets/backup.py:34-38`; `docs/operations.md:125-131`). `T-0011` is the
  direct ticket; verify restore and bounded retention.
- **Multi-project:** projects resolve through T3 workspace roots, per-project commands/profile
  defaults; risk is global, `trust.projects` empty (all T0), one active ticket globally.
  `T-0010` covers trust promotion; parallel capacity/worktree isolation is deferred.

## 3. UI E2E assessment

**Current smoke.** `tests/browser/smoke.js` is optional Playwright tooling (not a Playwright
test suite), needs a running board URL, Node 18+ and external Playwright/Chromium; defaults
390/768/1440, surfaces `board`, `board-dark`, `report`, `brain`
(`tests/browser/smoke.js:20-29,527-556`; `docs/browser-smoke.md:8-29`). It asserts Active-first
scope/shelves/counts, shelf URL/localStorage/reload and shared `?show=` precedence, List
filter/search persistence, hidden-match and no-match/Clear states, mobile Gate stage, header
and board-top measurements, card ≤120px/≤3 focusable stops, title/overflow/Move/Escape focus,
report page + dialog tabs, Second Brain note dialog/graph canvas, preset field toggling, and
error banner + Retry (`tests/browser/smoke.js:121-470`). Every surface fails on console/page/CSP
errors or horizontal overflow (`tests/browser/smoke.js:480-520`; `docs/browser-smoke.md:59-72`).
Ran live this session: **12 checks passed** (report 11,245 chars/8 tabs; brain 635 notes/658
links; header 56px mobile/36px desktop; card 119px/3 stops).

**Gaps:** no writes (create/edit/move/delete/upload/approval/answer); no browser token
`401`/auth coverage; no axe/WCAG automation or visual-regression baselines; no hermetic
fixture (needs live data/vault; report SKIPs without a done ticket); live modal/reviewer states,
blocked quota/waiting-answer states and write-failure retry are uncovered. CI is only Python
3.12 `make check`; smoke is deliberately outside it (`docs/browser-smoke.md:128-134`;
`.github/workflows/check.yml:1-27`; `README.md:389,400-403`).

**Push plan and constraints.** (1) Build a hermetic fixture harness first: temp SQLite/config/
reports/evidence, fixed tickets/approval/done report, deterministic brain stub, test token,
loopback server. (2) Add write/auth/CSP tests on the fixture (create/validation/move/force/edit/
delete retention/upload/approval/live modal/401) plus keyboard accessibility; use Playwright
accessibility tooling or optional external `@axe-core/playwright` for ARIA/contrast
([Playwright accessibility](https://playwright.dev/docs/accessibility-testing)), outside runtime
deps. (3) Add visual snapshots only after the fixture is stable; baselines are environment
sensitive ([Playwright snapshots](https://playwright.dev/docs/test-snapshots)); keep assets out
of the runtime/no CDN/no vendoring. (4) Add a **separate optional workflow/job** for browser
tests (workflow_dispatch/path-filtered), installing Node/Playwright with browsers cached
([Playwright CI](https://playwright.dev/docs/ci)), pinned actions, `contents: read`. Keep
`make check` stdlib-only/no-network; do not make UI a required check until stable (if it becomes
required, `T-0009`/auto-merge must account for it). Acceptance: `make check` unchanged; fixture
smoke passes 390/768/1440 light/dark with no console/CSP/overflow; writes touch only temp state;
commands documented; no new Python deps/CDN/vendor.

## 4. Backlog filtering UX recommendation

Current UI has `q` (id/title/project/model_profile), exact project filter, Active-first with
counted Backlog/Done shelves, List sharing the filtered set, URL-first `q/project/show/view`,
hidden-match/no-match states (`board/static/index.html:692-705,1202-1207,1316-1340,1659-1722,1890-1980`;
`docs/usage.md:280-310`). List columns are id/title/status/priority/project/review/updated/actions
and keep server order (priority asc, created asc) (`board/static/index.html:1667-1673`;
`tickets/store.py:1172-1183`). Extra status/priority filters, saved views and pagination are
explicitly deferred (`SPEC-board-focus.md:299-305`; `docs/board-ux-research.md:139`).

**Recommendation:** add a minimal **shelf/List-scoped** triage set, not more Active-board
toolbar. Active is meant to stay calm and is small (live 0 active/6 Backlog/8 Done; owner
prefers fewer controls, `SPEC-board-focus.md:4-6,299-305`). V1 when a shelf/List is open: sort
`priority|created|updated|id` (default priority then created) and filter `priority` (p1–p5) and
`risk` (low/medium/high); keep `q`/`project` global. Defer `profile`/`status` filters (status
already expressed by scope/columns), body search, saved views, pagination and touch drag until
measured. **Acceptance:** Active default toolbar/layout/URL unchanged; new controls only in
opened shelf/List or a labelled disclosure; URL-first state survives reload; Board and List
share filtered+sorted set; counts reflect filters; accessible labels/keyboard/24px targets/
dark/reduced-motion; smoke covers sort/filter/URL/clear at 390/768/1440; no backend/schema
change. If zero new UI is preferred, defer until >30 parked tickets.

## 5. Prioritized roadmap, ticket mapping and verification

| Priority | Work / gap | Tickets | Verification |
|---|---|---|---|
| P0 | Live GitHub path: install/auth `gh`; disposable-repo P1–P4/E1; ruleset on `main` requiring PR + `check`, no bypass, pending/failing check blocks; evidence in backup; then enable flags/trust | `T-0008`,`T-0009`,`T-0011`,`T-0012`,`T-0010` | `command -v gh && gh auth status`; `gh api repos/<owner>/<repo>/rulesets`; pilot; `make check`; `python3 -m unittest tests.test_github tests.test_release tests.test_policy tests.test_evidence tests.test_eval_gate -v`; `python3 evals/run_eval.py --report eval.json` |
| P0 | Automate `verify_result` honestly (host verification stage or explicit policy); stop requiring manual CLI per auto-merge | New ticket | Unit tests for PASS/FAIL/BLOCKED and watcher recording; `python3 -m unittest tests.test_gate_store tests.test_cli_gate tests.test_release -v`; `make check` |
| P1 | Merge polling/conflict/failed-check handling and merged state; post-merge verification/CI result | New ticket (observation only in `T-0012`) | Fake `gh` tests for `mergedAt`/conflict/check; pilot observes check+merge; `make check` |
| P1 | Evidence in backup/restore/retention | `T-0011` | `python3 -m unittest tests.test_backup -v`; snapshot contains `evidence/T-*.json`; restore drill |
| P1 | Observability/SLO: merge/check/deploy metrics, stage durations, failure classes, alert rules | New ticket | `/healthz`/`/metrics` assertions; alert test; `python3 -m unittest tests.test_board -v` |
| P1 | Durable worker/lease + crash-recovery tests; later worktree isolation/concurrency | New ticket; T-0015–T-0017 done | Fault-injection restart tests; concurrency test; `make check` |
| P1 | Prod/deploy/rollback + environment secrets contract, or explicit stop-at-merge decision | New spec/ADR ticket | Disposable deploy dry run + rollback drill; no high-risk auto-deploy; `make check` |
| P2 | Hermetic browser fixture + write/auth/CSP/a11y/visual coverage; separate optional CI job | New ticket(s) | `make check` unchanged; fixture smoke 390/768/1440 light/dark; optional workflow run |
| P2 | Shelf/List sort + priority/risk filter | New ticket (deferred) | Smoke assertions + `make check` |

**Verification already run this session:** `make check` → 400 tests (2 skipped) + 27 bridge
tests OK; live smoke command
`T3_BASE_URL=http://100.124.184.116:8787 T3_CHROME=/home/kelanach/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome NODE_PATH=/home/kelanach/.hermes/hermes-agent/node_modules node tests/browser/smoke.js`
→ 12/12. These prove hermetic behavior and the UI smoke only; they are not live merge evidence.

**Called-out unknowns:** (1) Does "up to prod" require actual deploy/rollback or is merge-ready
the boundary? No deploy contract exists (`README.md:464`; ADR-001). (2) Should `verify_result`
be auto-derived or remain a separate verification stage? This touches AGENTS invariant 16
(`AGENTS.md:68-69`) and must not treat reviewer ACCEPT as PASS. (3) Authenticated GitHub state
(ruleset, checks, auto-merge enabled) needs `gh`; public rulesets was `[]`, protection `401`.
(4) Is parallel/worktree concurrency required or is single-project serialization acceptable?
(5) Is optional Playwright CI/network acceptable given the stdlib-only `make check` contract?
(6) Backlog-filter demand is unproven at 6 Backlog/8 Done; defer until measured. (7) `T-0012`
must be externalized to a disposable project for valid evidence
(`docs/cross-repo-validation-research.md:72-80`).
