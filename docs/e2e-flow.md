# End-to-end flow: ticket → agent → proof → review → release → next step

This is the canonical operator and agent map for `t3-workflow`. It describes what the code
does today, which decisions require a person, and which steps remain deferred. The board
guide (`/guide`) is the web version of the same flow.

![End-to-end ticket flow showing ticket intake, claim, dev, host test, independent review, host verification, release, opt-in PR/auto-merge, merge observation and opt-in deploy](../board/static/shots/flow-e2e.svg)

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
  checks are owned by GitHub. The watcher polls the PR after release (`release.mergePoll`), records
  observed merge/closed/conflict/checks_failed/blocked outcomes and sends failed-check/conflict
  feedback to the dev thread. An auto-merge request is never treated as merged.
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
    [*] --> backlog: create or adopt
    backlog --> ready: owner queues
    ready --> in_progress: atomic claim with clean tree
    in_progress --> testing: thread completed
    in_progress --> blocked: thread failed, budget or quota
    testing --> review: host test exit 0
    testing --> in_progress: test failed, findings to dev
    review --> done: VERDICT ACCEPT + host PASS + release gate
    review --> in_progress: REJECT or host FAIL, findings to dev
    review --> blocked: missing verdict, infra budget, host BLOCKED or approval
    blocked --> ready: retry or owner answer
    blocked --> backlog: park
    done --> done: Next step (side table)
```

`done` means the ticket branch was pushed and the report/evidence written (or PR/auto-merge was
requested). It does **not** mean the branch is merged into the base. Merge observation is recorded
separately on the ticket; an explicit opt-in deploy (`deploy.enabled=false` by default) runs only
after an observed merge and all production gates pass.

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
| PR / auto-merge | release with PR/auto-merge flags + `gh` | optional `gh pr create` and `gh pr merge --auto` only for eligible low/medium risk under trust matrix | PR URL/number, auto-merge status `requested`/`skipped`/detail | GitHub/ruleset checks owned by GitHub; merge outcome is observed by the merge-poll stage |
| Merge poll | done ticket with PR URL, `release.mergePoll.enabled` (default true) | `gh pr view` state/checks/mergeability; bounded attempts/timeout/errors; normalize check roll-up | `pending`/`merged` (+commit/timestamp)/`closed`/`conflict`/`checks_failed`/`blocked` in fields/events/report/evidence | checks_failed/conflict stay `done` and send bounded dev feedback; terminal states stop polling; never infers merge from a request |
| Deploy (opt-in) | merged ticket, `deploy.enabled=true`, all gates pass | run project-owned `deployCmd` then mandatory `verifyCmd`; failure runs optional `rollbackCmd` | `deployed`/`rolled_back`/`failed`/`blocked` + command/exit/bounded output in report/evidence; API hides command/output | high risk/protected paths, trust below minTrust, missing host PASS/review anchor/merge commit/commands, approval/forced, eval required → `blocked` with all reasons; interrupted `running` becomes `failed` not retried; default off |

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
to the verified run/tree; no approval or forced move; eval PASS when paths touch `AGENTS.md`,
`.agents/**`, `skills/**`, `prompts/**`, `docs/features/**` or `evals/**` (or configured
`evals.requiredPaths`); recorded commit/change set. Low risk requires T2+,
medium T3+, high/protected paths never auto-merge (protected paths force effective high).
Trust promotion is manual via `tickets/cli.py trust --project ... --level ... --reason ...`
and is audited in `trust_audit`; tickets cannot raise trust above project policy.

**Merge observation and deploy.** `release.mergePoll` is enabled by default with
`maxAttempts=360`, `timeoutMinutes=720`, `maxErrors=3`. `conflict`/`checks_failed` keep the ticket
`done`; when a dev thread exists one bounded message names the failing checks and the PR URL.
Deploy is off by default (`deploy.enabled=false`, `deploy.minTrust=T3`), project-owned
(`deploy.projects.<project>.deployCmd|verifyCmd|rollbackCmd` with timeouts) and high
risk/protected paths never deploy. It requires an observed merge (timestamp + commit), host PASS
anchored to the reviewed tree, reviewer ACCEPT anchored to run/tree, repo-owned test proof, no
approval/forced move, relevant eval PASS and configured commands. Failures call rollback when
configured, otherwise record `failed`; output is sanitized/bounded and kept in report/evidence.
No built-in cloud target, secret injection, canary or automatic retry of a failed/interrupted
deploy exists; enabling real production commands remains an owner decision.

**Evidence.** `evidence/T-xxxx.json` records commit/files, proof, verification verdict and
detail, reviewer model/thread/run/tree, eval and artifact paths with SHA-256 (missing artifacts
get no hash), plus parent/next-step links where relevant. Reports are generated from state;
never hand-edit reports/evidence. `10/10` eval is evidence for its cases, not certification.

## 4. Next step on completed tickets

![Next step flow showing reapply and integrate paths, validation and guardrails](../board/static/shots/flow-next-step.svg)

`done` cards always show an outcome row (review label + verification result or `verify: not
recorded`, plus `no thread recorded` when applicable) and a Next-step row (active/completed
follow-up, available candidate kind, or every unavailable reason — including legacy no-branch,
integrated branch, clean branch with PR off/`nextStep.directBasePush=false`, stacked history and
missing project/remote). **Next step** is primary only for a real candidate/active run; otherwise
**History** for a thread, or **Report** for legacy Done without a thread.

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

### State and action matrix (canonical how-to)

![Card state and action contract](../board/static/shots/state-card-gallery.svg)

Every status and known substate has a deterministic card face, one primary action and a deterministic
More menu. The HTML guide renders the same ids; tests compare both with this table and the SVG.

| State id | Title | Card face | Primary | More | What happens next |
|---|---|---|---|---|---|
| `backlog` | Backlog | No stage or outcome line; id/title/project and exceptions only. | Move (Ready / Blocked) | Open current report · Thread details (if thread) · Edit · Force move… · Delete | Owner queues it; no watcher action until Ready. |
| `ready` | Ready | Stage line: queued for the watcher. | Move (allowed transitions) | Open current report · Thread details (if thread) · Edit · Force move… · Delete | Watcher claims on a clean tree + free slot; a dirty tree blocks the claim. |
| `ready-approval-required` | Ready · approval required | Stage line + Approval required before the watcher starts. | Move | Open current report · Thread details (if thread) · Edit · Force move… · Delete | requires_approval is visible before the watcher asks. |
| `ready-approval-pending` | Ready · approval pending | Stage line + pending approval box with Approve / Reject. | Move | Open current report · Thread details (if thread) · Edit · Force move… · Delete | First answer wins; approve proceeds, reject blocks. |
| `ready-approval-approved` | Ready · approval approved | Stage line + Approval approved — queued for the watcher. | Move | Open current report · Thread details (if thread) · Edit · Force move… · Delete | Watcher claims when the slot is free. |
| `ready-approval-rejected` | Ready · approval rejected | Stage line + Approval rejected (until the watcher's gate moves the ticket to blocked with the note). | Move | Open current report · Thread details (if thread) · Edit · Force move… · Delete | Fix/retry via Move or Force move; report and event history keep the rejection. |
| `in-progress` | In progress · thread | Stage line: thread status · last step · age. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move…; no Delete while working | Completed thread → testing; failed → blocked/retry; waiting asks for an answer. |
| `in-progress-no-thread` | In progress · no thread | Stage line: claimed — starting the thread… | Move | Open current report · Edit · Move… · Force move…; no Thread details or Delete | Watcher starts the T3 thread; start failures retry bounded, then block. |
| `in-progress-waiting` | In progress · waiting | Stage line: thread waiting · last step · age; Live modal offers an answer box. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move…; no Delete while working | Agent asked a question; answer in Live/T3, otherwise budget can block. |
| `in-progress-capture-pending` | In progress · outcome capture pending | Stage line: thread completed · … while outcome capture has not advanced the ticket. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move…; no Delete while working | Sync captures final dev outcome then → testing; unreadable capture retries bounded then blocks. |
| `testing` | Testing | Stage line: repo-owned vs auto-discovered vs discovery pending. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Exit code decides; failures bounce to dev bounded; missing command discovery then block. |
| `testing-repo-owned` | Testing · repo-owned command | Stage line: running repo-owned test command. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Exit 0 → review; non-zero sends the tail to dev, bounded by retry.maxTestAttempts. |
| `testing-auto-discovered` | Testing · auto-discovered command | Stage line: running auto-discovered test command (not auto-merge proof). | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Exit code still advances, but auto-discovery can never satisfy auto-merge. |
| `testing-discovery` | Testing · discovery pending | Stage line: finding a test command in the thread… | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Dev thread returns one TEST COMMAND line; missing line/timeout blocks. |
| `review` | Review | Stage line: reviewer queued/running/finished; ACCEPT → host verification pending/PASS/FAIL/BLOCKED; reject/infra badges. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | ACCEPT → host verification: PASS releases; FAIL bounces to dev within retry.maxTestAttempts then blocks; BLOCKED blocks with evidence. REJECT returns findings to dev bounded; missing verdict/infra retries bounded then blocks. |
| `review-queued` | Review · queued | Stage line: review queued — starting the reviewer… | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Watcher starts a fresh reviewer thread anchored to run/tree. |
| `review-running` | Review · running | Stage line: reviewer running · step · age or reviewer finished — verdict pending. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Only VERDICT: ACCEPT/REJECT; missing verdict/infra retries are bounded, then block. |
| `review-accepted-host-pending` | Review · accepted, host pending | Stage line: reviewer accepted — host verification pending. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Watcher runs repo-owned test_cmd on the reviewed tree; no release until PASS. |
| `review-host-pass` | Review · host verification PASS | Stage line: reviewer accepted · host verification PASS — releasing. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Host PASS source/baseline recorded; release branch push proceeds. |
| `review-host-fail` | Review · host verification FAIL | Badge verify FAIL · host; stage line host verification FAIL. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Output tail to dev; bounded by verify_gate_attempts/retry.maxTestAttempts, then blocks. |
| `review-host-blocked` | Review · host verification BLOCKED | Badge verify BLOCKED · host; stage line host verification BLOCKED. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Blocks with report/evidence: missing/auto command, missing anchor, changed tree, timeout or error. |
| `review-reject` | Review · rejected | Badge review reject; findings in the report. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Findings to dev within verification.maxAttempts; at max blocks. |
| `review-infra` | Review · infrastructure failure | Badge review failed/timeout; sanitized cause in details. | Live (thread) or Move | Open current report · Thread details · Edit · Move… · Force move… | Bounded by verification.maxInfraAttempts then blocks; never ACCEPT. |
| `done` | Done · general | No stage line; outcome line review: … · verify: …; no thread recorded when no thread; ship line merge/deploy when observed. | Next step / History (thread) / Report (legacy) | Open final report · Thread details · History when Next step primary · Force move… · Archive/Unarchive · Delete; no Edit | Terminal; Next step side runs never move the parent out of Done. |
| `done-legacy` | Done · legacy no thread | no thread recorded · review: not reviewed · verify: not recorded; Next step unavailable reason. | Report | Open final report · Force move… · Delete | Tickets done before thread tracking; read the report or force move to reopen. |
| `done-unavailable` | Done · unavailable | Outcome line + Next step unavailable: … with every computed reason. | History (thread) / Report (no thread) | Open final report · Thread details · Force move… · Delete | Reasons: no branch/commit, no remote/project, clean branch with PR off/direct false, already integrated, stacked history. |
| `done-next-step-available` | Done · Next step available | Outcome line + Next step available: reapply/integrate. | Next step | Open final report · Thread details · History (thread) · Force move… · Delete | Dialog previews real SHAs; confirm queues one side run (integrate requires typed phrase). |
| `done-next-step-active` | Done · Next step active | Outcome line + Next step queued/running/testing/review (kind); follow-up link if any. | Next step · &lt;state&gt; | Open final report · Thread details · History (thread) · Force move… · Delete | Watcher executes the side run; parent stays Done; duplicate active request returns 409. |
| `done-next-step-completed` | Done · Next step completed | Outcome line + Next step done (kind) → follow-up T-xxxx + Open link. | History (thread) / Report | Open final report · Thread details · History when Next step primary · Force move… · Delete | Completed reapply links the follow-up; completed integrate records its result; no duplicate unavailable reason. |
| `done-next-step-blocked` | Done · Next step blocked | Outcome line + Next step blocked (kind) — note. | Next step (if candidate) / History (thread) / Report | Open final report · Thread details · History when Next step primary · Force move… · Delete | Inspect report/evidence/worktree; retry from Next step when a candidate is available. |
| `blocked` | Blocked | Blocked — reason; review/verify provenance badges when present. | Retry (Ready) | Open current report · Thread details (if thread) · Edit · Move… · Force move… · Delete | Owner fixes the cause or parks; causes include approval rejected, dirty tree, thread failed/deleted, test/review/host failure, missing remote/model or quota backoff; report + evidence kept. |

Action rules: Done primary is Next step (active labels its state) → History only when a thread exists →
Report for legacy Done without a thread. Done is final (no Edit); Force move… in More is recorded as a
forced override. Archive/Unarchive is offered for Done/Backlog and never changes status or deletes
evidence; default `GET /api/tickets` omits archived rows (`?archived=1` includes them). Merge/deploy
observations appear in a compact ship line (`merge: state · short commit`, `deploy: state · exit`) with
detail in the tooltip and full values in report/evidence. Hidden verification fields (findings,
baselines, output, run anchors) stay private; `deploy_command`/`deploy_output` are hidden from the
open API as well.

The board opens on **Active** work; the flow rail shows Ready, In progress, Testing, Review,
Blocked counts. Populated active lanes render in the responsive lane grid (empty stages collapse
to the rail; selecting an empty stage opens a short empty lane). **Backlog** is a full-width band
above and **Done** below when toggled, with 3-column card grids at desktop (2 ≤1100px, 1 on
phones), so seven stages never become seven cramped/clipped equal columns. `show=backlog,done`,
search, project and view are URL-first with storage fallback; List shares the same filtered set.

An all-parked Active board with no shelves shown presents **Nothing in motion** with real
Backlog/Done counts and Show Backlog / Show Done / New ticket actions instead of blank lanes.
Cards keep title/report + one contextual primary + More; Done adds outcome/Next-step rows and the
merge/deploy ship line when present; List exposes State (including delivery summary) and Next step
columns. Queue scale: sort (`newest|priority|risk|project`), risk/priority filters, URL-first
(`sort`, `risk`, `priority`, `archived`), Done capped to newest 6 with session-only Show all Done,
archive/unarchive from More/List, and Show archived (`?archived=1`). Blocked/approval/failure
exceptions and mobile/dark/keyboard/reduced-motion behavior follow the board specs.

## 6. Conditionals and live status

Defaults are conservative; enabling a conditional is an explicit owner action. The related parts and
setup links live in [the README](https://github.com/momokii/t3-workflow#how-the-pieces-fit-together)
(local checkout: [../README.md](../README.md#how-the-pieces-fit-together)).

| Setting | Default | What it unlocks | Live status (measured 2026-12-26) |
|---|---|---|---|
| `watcher.enabled` | true | polling loop | enabled; `maxConcurrent=1` |
| `release.enabled` | false | branch push stage | true (branch mode) |
| `release.pullRequest.enabled` | false | `gh pr create` | true; `gh` installed/authenticated (v2.108.0, `momokii`, scopes `gist, read:org, repo`) |
| `release.autoMerge.enabled` | false | `gh pr merge --auto` request | true; policy still requires promoted project trust (low T2+, medium T3+) |
| `release.mergePoll.enabled` | true | poll PR outcome/checks, failed-check/conflict feedback | enabled; `maxAttempts=360`, `timeoutMinutes=720`, `maxErrors=3`; T-0023 merge recorded (`merge_state=merged`) |
| `nextStep.directBasePush` | false | typed-confirmed direct base push fallback for clean integrate | off |
| `verify_result` | empty | auto-merge eligibility gate | watcher host gate after reviewer ACCEPT (`host` source + baseline) or manual CLI (`manual`); T-0023 recorded `PASS` + `host`; legacy done tickets predating the gate remain empty until a new run |
| `risk.defaultTier` / `trust.default` | high / T0 | risk × trust matrix | defaults high/T0; audited promotions exist for the disposable pilot T3 and `t3-workflow` T2 |
| GitHub ruleset / required check | absent/unverified | real merge gating | active `protect-main-pr-check` (PR + required `check`, strict) on `t3-workflow` `main`; `allow_auto_merge=true`; evidence in `docs/t-0009-live-ruleset.md`; T-0024 is the prepared real-repo preflight |
| Prod deploy / rollback | `deploy.enabled=false` | opt-in project-owned deploy + mandatory verify + rollback | implemented (`tickets/prod_release.py`); T-0023 ran a synthetic marker deploy/verify proof, then deploy was returned to `disabled`; real targets/commands/secrets remain owner-owned and off by default |

See `spec/SPEC-agent-next-step.md`, `spec/SPEC-github-merge.md`, `spec/SPEC-prod-release.md`,
`docs/usage.md`, `docs/architecture.md`, `docs/operations.md` and `docs/README.md` for the
implementation details and the full current/historical doc map. Open operational follow-ups include
the negative/eval matrix (`T-0012`) and a controlled real-repo auto-merge run (`T-0024`).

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

Built-in production targets/environments/secrets/canary (the generic opt-in deploy/verify/rollback
stage is implemented but off by default and project-owned), durable multi-worker leases and
per-ticket T3 worktrees (transient integration worktrees are implemented), merge/deploy time-series
metrics and observability SLO/alerts, server-side pagination beyond the Done cap, and full
write-flow browser CI (`ui-e2e`). These are recorded in `spec/capability-map-autonomy.md`;
do not describe them as shipped. Ruleset/required-check provisioning remains a GitHub-side owner
operation.

## 9. Verify locally

```bash
make check
python3 -m unittest tests.test_tickets tests.test_flow tests.test_verify tests.test_board tests.test_next_steps -v
T3_BASE_URL=http://127.0.0.1:8787 T3_REPORT_TICKET=T-0019 \
  T3_CHROME=/path/to/chrome NODE_PATH=/path/to/node_modules node tests/browser/smoke.js
```

The browser smoke is optional external tooling, read-only against a running board; it verifies
layout, accessible controls, real-data Next step preview, Done card state truth and internal overflow.
Live screenshots can be refreshed with `tests/browser/capture_shots.js` (documented in
`docs/browser-smoke.md`); the state matrix above is independent of point-in-time live screenshots. Hermetic tests
own all mutation/failure paths and never touch live state.
