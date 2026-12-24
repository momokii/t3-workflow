# End-to-end flow: ticket → agent → proof → review → release → next step

This is the canonical operator and agent map for `t3-workflow`. It describes what the code
does today, which decisions require a person, and which steps remain deferred. The board
guide (`/guide`) is the web version of the same flow.

![End-to-end ticket flow showing ticket intake, claim, dev, host test, independent review, release, opt-in PR/auto-merge and the deferred production boundary](../board/static/shots/flow-e2e.svg)

![Ticket and next-step state model](../board/static/shots/flow-states.svg)

## 1. Roles and source of truth

- **T3 Code** owns projects, threads, runs and messages. The board reads `statev2.sqlite`
  read-only (project list, recent threads, live steps) and starts/continues threads through the
  T3 CLI (`t3 thread start|send`). The board never writes T3's database.
- **`tickets.sqlite`** owns the queue: ticket rows, transitions, events, approvals, trust audit,
  next-step runs and evidence artifact references. The state machine is enforced in
  `tickets/store.py`; `force=True` is the only override and is recorded as a `forced` event.
- **The watcher** is the single writer for ticket stages: claim → dev → host test → review →
  release, plus queued Next step runs. It polls on `watcher.intervalSeconds` (default 120 s),
  uses one lock, and keeps bounded retry/backoff counters.
- **Git** owns the actual work and release branch. A ticket is claimed only in a clean
  workspace and records `start_sha`; release refuses if HEAD moved, creates the ticket branch
  from that base, stages only changed workspace paths, commits and pushes only that branch.
- **GitHub** is optional and opt-in: `gh` creates a PR and requests auto-merge; rulesets/required
  checks are owned by GitHub. The host records requests; merge state is not polled yet.
- **Evidence/reports** live beside state:
  - `~/.local/state/t3-workflow/reports/T-xxxx.md` and `.pr.md` — canonical report and PR body;
  - `~/.local/state/t3-workflow/evidence/T-xxxx.json` — structured manifest (overridable with
    `T3_EVIDENCE_DIR`);
  - `T-xxxx.next-step-N.md` / `T-xxxx.next-step-N.json` — Next step run report/evidence;
  - backups snapshot DB, reports, attachments, evidence manifests and audit JSONL as five
    stamp-matched families.

## 2. Lifecycle at a glance

![Auto-merge risk by trust matrix](../board/static/shots/flow-trust.svg)

```mermaid
stateDiagram-v2
    [*] --> backlog: create / adopt
    backlog --> ready: owner queues
    ready --> in-progress: atomic claim + clean tree
    in-progress --> testing: thread completed
    in-progress --> blocked: thread failed / budget / quota
    testing --> review: host test exit 0
    testing --> in-progress: test failed, findings to dev
    review --> done: VERDICT: ACCEPT + host PASS + release gate
    review --> in-progress: REJECT or host FAIL, findings to dev
    review --> blocked: missing verdict / infra budget / host BLOCKED / approval
    blocked --> ready: retry or owner answer
    blocked --> backlog: park
    done --> done: Next step (side table)
```

`done` means the ticket branch was pushed and the report/evidence written (or PR/auto-merge was
requested). It does **not** mean the branch is merged into the base; production deploy does not
exist.

### Stage contract

| Stage | Entry | What happens | Exit / evidence | Failure path |
|---|---|---|---|---|
| Intake | board / CLI / Telegram / adopt | ticket row, project, profile, test command, priority, risk, trust, optional approval/attachments | `created` event; backlog or ready | invalid profile/model/project rejected |
| Ready | owner moves backlog→ready or adopt | queued; approval gate if required | watched by claim | approval rejected → blocked |
| Claim / dev | ready + slot free | clean-tree preflight → atomic claim with `start_sha` → `t3 thread start`/`send` | `claimed`, `thread` events; in-progress | dirty tree/selection/thread failure → blocked or bounded retry |
| Sync | thread reports completed/idle | capture dev outcome; move to testing | `dev-outcome`, `testing` event | failed/cancelled/quota → blocked/backoff; retries bounded by `maxThreadAttempts` |
| Host test | testing ticket | run repo-owned `test_cmd` with shell, timeout 1800 s, exit code is proof | `proof` `[PASS]` or `[FAIL]`, review/done or findings back to dev | fail sends output to dev; bounded by `maxTestAttempts`; missing command → explicit discovery fallback (not auto-merge proof) |
| Independent review | review ticket, proof PASS | fresh T3 thread in project folder, same harness/model by default; diff/status/proof passed; verdict anchored to run/tree | `VERDICT: ACCEPT` or `REJECT` stored; infra retry bounded by `maxInfraAttempts` | reject sends findings back to dev (bounded `maxAttempts`); missing/contradictory verdict blocks; tree changed blocks |
| Host verification | accepted review, verification enabled | run repo-owned `test_cmd` once on the same tree; compare fingerprint before/after with `verify_baseline`; record source `host`, command, exit code, duration, baseline, timestamp and sanitized tail | `PASS` → release; `FAIL` → findings to dev bounded by `maxTestAttempts`, then blocked; `BLOCKED` → blocked | missing/auto-discovered command, missing anchor, changed tree, timeout or launch error never becomes PASS |
| Release | review accepted; release enabled | require `[PASS]`, refuse FAIL/BLOCKED, require `HEAD == start_sha` and remote; branch from start, stage own paths, commit, push ticket branch | commit/files/stat, branch/compare, PR body, report + evidence, `done` | missing remote, moved HEAD, eval-required paths without PASS, policy refusal → blocked/refused; base never pushed |
| PR / auto-merge | release with PR/auto-merge flags + `gh` | optional `gh pr create` and `gh pr merge --auto` only for eligible low/medium risk under trust matrix | PR URL/number, auto-merge status `requested`/`skipped`/detail | GitHub/ruleset checks owned by GitHub; async merge not polled yet |
| Merge / prod | outside current automation | owner/ruleset merges PR or handled separately; no merge polling, post-merge check or deploy | not recorded by current workflow | deferred |

## 3. Gates and policy

**Test command.** Prefer a repo-owned command (project config or a checked-in safe command
detected from `Makefile`, `go.mod`, `package.json`, `Cargo.toml`, pytest layout). Automatic
discovery (`TEST COMMAND:` from the dev thread) is an explicit fallback, recorded as
`test_discovery=2`, and cannot satisfy auto-merge proof. An empty custom command is rejected in
the UI; a missing command blocks rather than guessing.

**Review verdict versus verification result.** Reviewer `ACCEPT|REJECT` is distinct from the
host verification result `PASS|FAIL|BLOCKED`. `BLOCKED` is never PASS. After reviewer `ACCEPT`
the watcher runs the repo-owned `test_cmd` once on the reviewed tree (fingerprint checked before
and after) and records `verify_result` with source `host`, command/exit/duration/baseline/time and
the sanitized tail: exit 0 with an unchanged tree is `PASS`; non-zero exit is `FAIL` (bounced to
dev within `retry.maxTestAttempts`); missing/auto-discovered command, missing reviewer anchor,
changed tree, timeout or launch error is `BLOCKED` and blocks with report/evidence. Manual
`tickets/cli.py verify-result` remains available but records source `manual` and is never enough
for auto-merge. Release refuses `FAIL`/`BLOCKED`; rejection/missing verdict never advances.

**Auto-merge matrix.** Default off (`release.pullRequest.enabled=false`,
`release.autoMerge.enabled=false`). Required gates: configured PR + authenticated `gh`;
repo-owned test command; `[PASS]` proof; host-sourced verification PASS anchored to the reviewed
tree; reviewer ACCEPT anchored
to the verified run/tree; no approval or forced move; eval PASS when paths touch
skills/rules/prompts/feature-map/`evals/**`; recorded commit/change set. Low risk requires T2+,
medium T3+, high/protected paths never auto-merge (protected paths force effective high).
Trust promotion is manual via `tickets/cli.py trust --project ... --level ... --reason ...`
and is audited in `trust_audit`; tickets cannot raise trust above project policy.

**Evidence.** `evidence/T-xxxx.json` records commit/files, proof, verification verdict and
detail, reviewer model/thread/run/tree, eval and artifact paths with SHA-256 (missing artifacts
get no hash), plus parent/next-step links where relevant. Reports are generated from state;
never hand-edit reports/evidence. `10/10` eval is evidence for its cases, not certification.

## 4. Next step on completed tickets

![Next step flow showing reapply and integrate paths, validation and guardrails](../board/static/shots/flow-next-step.svg)

`done` cards show **Next step** as the primary action only when the backend computes a real
candidate from the ticket row, report/evidence paths and the project's git state. Otherwise the
card keeps History and reports why no action is offered (for example, a clean branch when PR is
off and `nextStep.directBasePush` is false).

- **Reapply on clean base** (`kind=reapply`): offered when the recorded branch is stacked,
  based on older history, or otherwise unsafe to integrate. Owner confirmation creates one
  linked follow-up ticket in `ready` using the parent description, report/evidence paths, source
  branch/SHA and clean base SHA. The follow-up copies project, test command, profile, risk and
  trust snapshot and then runs the normal development → test → independent review → release
  branch → evidence pipeline. Parent stays `done` and links the child.
- **Integrate branch** (`kind=integrate`): offered for a clean branch whose single ticket commit
  is ahead of the current base and whose commit matches the recorded `commit_sha`. Requires
  typed confirmation. Integration runs only when the watcher is idle for the project, creates a
  clean temporary worktree under state, starts an integration agent, runs the repo-owned host
  test and an independent reviewer anchored to the worktree diff. Any failure, conflict, missing
  verdict or moved base blocks with report/evidence and leaves the base untouched. Success lands
  through configured PR/auto-merge when available; otherwise direct base push is allowed only
  when `nextStep.directBasePush=true` and the owner typed the exact confirmation phrase; no
  force-push is used. After success the temporary worktree is removed; failures preserve it.

**Next-step side table.** `next_steps` stores `next_step_id`, ticket, kind, state
(`queued|in-progress|testing|review|done|blocked`), base/source branches and SHAs, follow-up
ticket id, thread/verifier ids, verdict, proof, report/evidence paths, worktree path, result
SHA, PR URL, confirmation, note and timestamps. Events on the parent record lifecycle
(`next-step-queued`, `next-step-created`, `next-step-done`, `next-step-blocked`, etc.). GET/POST
`/api/tickets/<id>/next-steps` are token-gated; POST is rate-limited (20/min per client),
requires `confirm: true`, revalidates the candidate, and returns 409 for duplicate active runs.
No long work runs inside the HTTP handler.

## 5. Board and UI mapping

The board opens on **Active** work; the flow rail shows Ready, In progress, Testing, Review,
Blocked counts. Populated active lanes render in the responsive lane grid (empty stages collapse
to the rail; selecting an empty stage opens a short empty lane). **Backlog** is a full-width band
above and **Done** below when toggled, with 3-column card grids at desktop (2 ≤1100px, 1 on
phones), so seven stages never become seven cramped/clipped equal columns. `show=backlog,done`,
search, project and view are URL-first with storage fallback; List shares the same filtered set.

An all-parked Active board with no shelves shown presents **Nothing in motion** with real
Backlog/Done counts and Show Backlog / Show Done / New ticket actions instead of blank lanes.
Cards keep title/report + one contextual action + More; blocked/approval/failure exceptions and
mobile/dark/keyboard/reduced-motion behavior follow the board specs.

## 6. Conditionals and live status

Defaults are conservative; enabling a conditional is an explicit owner action.

| Setting | Default | What it unlocks | Live status |
|---|---|---|---|
| `watcher.enabled` | true | polling loop | enabled |
| `watcher.maxConcurrent` | 1 | active ticket slots (global) | 1 |
| `release.enabled` | false | branch push stage | true (branch mode) |
| `release.pullRequest.enabled` | false | `gh pr create` | off; `gh` installed/authenticated (v2.108.0, `momokii`) |
| `release.autoMerge.enabled` | false | `gh pr merge --auto` request | off |
| `nextStep.directBasePush` | false | typed-confirmed direct base push fallback for clean integrate | off |
| `verify_result` | empty | auto-merge eligibility gate | watcher host gate after reviewer ACCEPT (`host` source + baseline) or manual CLI (`manual`); existing live done tickets remain legacy empty until a new run |
| `risk.defaultTier` / `trust.default` | high / T0 | risk × trust matrix | defaults; no trust promotions |
| GitHub ruleset / required check | absent/unverified | real merge gating | active `protect-main-pr-check` (PR + required `check`) on `t3-workflow` `main`; `allow_auto_merge=true`; evidence in `docs/t-0009-live-ruleset.md` |
| Prod deploy / rollback | not built | production release | deferred; separate ADR/spec required |

See `spec/SPEC-agent-next-step.md`, `docs/usage.md`, `docs/architecture.md`, `docs/operations.md`
for the implementation details and the operational backlog (`T-0008`–`T-0012`).

## 7. Limits, failures and recovery

- `limits.maxInProgressMinutes` (180) blocks an overrun active ticket.
- Retry caps: `retry.maxThreadAttempts`, `maxTestAttempts`, `maxQuotaAttempts` (3);
  quota backoff `quotaBackoffMinutes` (60) schedules `ready`; reviewer transport retries bounded
  by `verification.maxInfraAttempts` (2), then block with sanitized T3 failure detail.
- `watcher.maxConcurrent=1` serializes work; Next steps run only when no ticket stage is active;
  duplicate active next step/run is refused.
- Dirty workspaces block rather than resetting/stashing user work. No force-push; release and
  integrate verify base/start SHAs.
- Remove a blocked ticket only through recorded Retry/Force move or repair; reports and
  evidence are preserved on blocked/delete.

## 8. Explicitly deferred

Auto-deploy, production environments/secrets/rollback, merge polling/conflict/failed-check
feedback and post-merge CI capture, durable multi-worker leases and
per-ticket T3 worktrees (transient integration worktrees are implemented), observability
SLO/alerts, Backlog filtering/sorting (`ui-queue`) and
full write-flow browser CI (`ui-e2e`). These are recorded in `spec/capability-map-autonomy.md`;
do not describe them as shipped.

## 9. Verify locally

```bash
make check
python3 -m unittest tests.test_tickets tests.test_flow tests.test_verify tests.test_board tests.test_next_steps -v
T3_BASE_URL=http://127.0.0.1:8787 T3_REPORT_TICKET=T-0019 \
  T3_CHROME=/path/to/chrome NODE_PATH=/path/to/node_modules node tests/browser/smoke.js
```

The browser smoke is optional external tooling, read-only against a running board; it verifies
layout, accessible controls, real-data Next step preview and internal overflow. Hermetic tests
own all mutation/failure paths and never touch live state.
