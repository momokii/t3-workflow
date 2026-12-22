# Spec: Agent next step for completed tickets — V1

Status: implemented (2026-12-20)
Capability map: `spec/capability-map-autonomy.md` (module `agent-next-step`)
Research: `docs/e2e-dashboard-gaps-research.md`
Trigger: owner wants auto-merge when eligible, and when it is not available/ineligible an easy
ticket/status button that runs the next process via an agent, without weakening validation.
Measured baseline (2026-12-20, `main` `16407c9`): 14 live tickets (6 Backlog, 8 Done, 0 active), no
live `verify_result`, `gh` absent, PR/auto-merge off, risk default `high`, trust `T0`. Real examples:
T-0018's clean branch was pushed and then manually merged into `boxbox-replay` `main` at `a421c3f`;
T-0019's old branch still contains extra contaminated parents (`ba9c656`, `be3314e`) and needs a
clean-base reapply. Before this change the UI had no Next step action on a `done` ticket.

## Assumptions to validate before implementation

1. "Use existing data, no fake data" means product candidates, previews and success evidence are
   computed from the real ticket store, reports, evidence, branches and git state. Existing repo
   rules require hermetic tests with temporary SQLite/git/T3 stubs; tests will use temporary copies
   and never mutate live state. No invented demo tickets appear in product output.
2. V1 targets `done` tickets. `blocked` already has Retry/Answer, active statuses are driven by the
   watcher, and Backlog/Ready already have Move/Retry. A later version can add other statuses.
3. Two computed actions cover the real cases:
   - `integrate`: a clean completed branch that has not landed on the target base.
   - `reapply`: a completed branch whose history is stacked/contaminated or whose base moved, so it
     must be re-run as a scoped follow-up task on the current clean base.
4. The target base is `release.baseBranch` if configured, otherwise `main`.
5. Next steps run through the existing single watcher/worker and SQLite state, with token-guarded
   board APIs, existing CSP/security headers and no new Python dependency.
6. A direct base push is an explicit owner override, never automatic and never a release-stage
   action. It requires the confirmation dialog plus typed confirmation, runs only from a validated
   temporary worktree, and is only offered when `nextStep.directBasePush` is true. The default is
   `false`; when false, `integrate` is offered only through a configured PR/merge path (and is
   otherwise explained as unavailable).
7. Transient git worktrees created for integration under the state directory are allowed for this
   explicit action; registering per-ticket worktrees as T3 projects remains deferred.

## Objective

Make the natural next action after a ticket finishes one click away without losing the evidence
chain or safety model. When auto-merge is eligible and configured, the existing background path
handles it. When auto-merge is off, ineligible (for example high risk) or skipped, the owner opens
the ticket on the board, sees a **Next step** action computed from that ticket's real branch/report
state, confirms the concrete outcome, and the ticket runs the next process via an agent with the
same clean-workspace, test-proof, independent-review, evidence and report standards.

The user should not need to type git commands or manually translate a finished ticket into a
follow-up ticket. The system should make the handoff obvious, bounded and auditable.

## Baseline before this change (historical, measured 2026-12-20)

- `done` cards showed the title (report), `History`, and `More actions` (report, thread details,
  delete); there was no next-step control (`board/static/index.html` card builder; `docs/usage.md`).
- Release pushes only `ticket/T-xxxx-…`, records branch/commit/files and writes a report/evidence
  manifest; with PR/auto-merge enabled it can create a PR and request `gh pr merge --auto`
  (`watcher.py:577-713`, `tickets/github.py:35-54`). The release stage never pushes base.
- The board has authenticated POST routes with per-client rate limits, e.g. `/answer` and
  `/move`; all mutating routes require `X-Board-Token` (`board/server.py`).
- Workspace safety (`tickets/workspace.py`) checks clean trees and `start_sha`; the watcher claims
  ready tickets atomically and runs dev → test → review → release in a single loop.
- Baseline live proof: T-0018 was done and clean but required a manual merge to land; T-0019
  remained a stacked branch needing reapply. Auto-merge could not handle either (`gh` absent; high
  risk/T0 never auto-merged; `verify_result` was manual).

## New Behavior

### 1. Candidate computation from real state

`tickets/next_step.py` (new stdlib module) computes candidates from the ticket row, its report and
evidence paths, configured project path, and read-only git inspection. No candidate is stored or
invented until the owner confirms it.

- `integrate` is offered when the ticket is `done`, has a `branch` and `commit_sha`, the project is
  a git repository with a configured/reachable remote, the target base exists, the workspace is
  clean, the branch is ahead of the base, and the branch's unique commit matches the ticket's
  recorded `commit_sha` on top of the current base (no unrelated stacked commits). Preview shows
  base name/SHA, branch/SHA, commit count, changed-file count, and the exact confirmation phrase.
- `reapply` is offered when the ticket is `done` with a branch/report but `integrate` is not safe or
  available: branch has extra/stacked commits, base is not an ancestor, `start_sha`/commit cannot
  be verified, or the branch already contains work that must be replayed on a clean base. Preview
  shows source branch/SHA, current base SHA, why integration is not offered, and that a linked
  follow-up ticket will be created from the original ticket's real body/report/evidence.
- No candidate is returned when the branch is already an ancestor of the base, when required real
  inputs are missing, or when a next step is already active for this ticket. The response includes
  a human-readable reason, never fabricated success data.
- Candidate previews are read-only and token-gated (`GET /api/tickets/<id>/next-steps`); the board
  never computes fake placeholders or invents branch state.

### 2. Board control and confirmation dialog

- A `done` card with at least one candidate makes **Next step** its contextual primary action
  (History remains in More actions); with no candidate it keeps the current History/More layout.
  A card with an active/completed next step shows its state inline (`Next step queued`,
  `running`, `testing`, `review`, `done`, `blocked`) plus a link to the linked follow-up ticket or
  live report.
- Clicking opens a dialog with the candidates, their real previews and reasons, and a **Run next
  step** button. High-impact integration requires a typed confirmation phrase shown in the preview;
  no action runs merely by opening the dialog. Keyboard focus, Escape, 24px targets, dark mode and
  reduced motion follow the existing board contract.
- Execution is asynchronous and visible: the POST enqueues work and returns immediately (no browser
  request waits for T3/git); the card updates from the ticket payload/polling like today's status
  line. Failures show the blocked reason and a Retry/report path; no fake progress states.

### 3. Reapply execution through the existing pipeline

Confirming `reapply` creates a linked follow-up ticket in the same project and records a
`next-step-created` event on the parent. The follow-up ticket:

- has a generated title/body referencing the real parent id, source branch/commit, report/evidence
  path and clean base SHA, and instructs the agent to reproduce only the parent's intended changes
  on the current clean base (no silent bundling of unrelated commits);
- carries the parent's project, test command, profile/provider/model and risk/trust snapshot
  (respecting policy, never raising trust); it enters `ready` after the owner's confirmation so the
  watcher claims it normally, and is marked `requires_approval` only when policy/parent requires it;
- runs through the complete existing dev → host test → independent review → release branch →
  evidence/report pipeline; the parent stays `done` and links to the child in its events/summary.
- If the project workspace is dirty, the follow-up blocks before any claim; no auto-reset/stash.

### 4. Integrate execution with validation and safe finalization

Confirming `integrate` queues a next-step run processed by the watcher only when no ticket stage is
active in that project and one run per ticket/project is active. The run:

1. Rechecks required real preconditions, records the expected base SHA and branch/SHA, and creates a
   clean temporary git worktree from the target base under the state directory (never mutating the
   user's dirty checkout; no destructive reset/stash).
2. Starts a fresh T3 agent thread with the parent ticket's resolved model/harness and a bounded
   integration prompt containing the real ticket title/body, report/evidence paths, branch/SHA,
   base SHA, test command and constraints: merge the branch without force, resolve only merge
   fallout, leave the user's working tree untouched, and report the resulting commit.
3. Runs the repo-owned `test_cmd` in the temporary worktree. A non-zero exit sends findings back to
   the integration thread within the bounded `retry.maxTestAttempts` style budget, then blocks; no
   base update occurs.
4. Runs an independent reviewer thread anchored to the resulting tree/diff, with the existing
   `VERDICT: ACCEPT/REJECT` contract and infrastructure retry rules. Missing/REJECT/BLOCKED never
   finalizes the integration.
5. On success, finalizes through the configured path:
   - If PR/auto-merge settings are configured and `gh` is available, use the GitHub PR/merge path
     (the `github-merge` module) and record URL/check/merge evidence.
   - Otherwise, when `nextStep.directBasePush` is true and the owner's typed confirmation was
     captured, fast-forward/push the target base from the validated worktree without force, only
     if the base SHA is still the recorded expected SHA; record a `next-step-integrated` event with
     base old/new SHA, source branch/SHA and owner confirmation.
   - If the path is unavailable or the base moved, block with a clear reason and preserve the
     temporary worktree/report path; never force-push, never silently push base.
6. Writes a next-step report/evidence record (base/branch/commit, test proof, reviewer verdict/run/
   tree, artifacts, failures, decision, timestamps) and removes clean temporary worktrees only
   after evidence paths are safely persisted.

Integrate never bypasses risk/trust, eval, approval or the existing release branch-only rule; it is
an explicit owner action recorded separately from the automatic release stage.

### 5. Persistence, API and invariants

- The store gains a small `next_steps` table (or equivalent migration) linked to `tickets`/follow-up
  tickets with at least: id, parent ticket id, kind, state, base branch/SHA, source branch/commit,
  follow-up ticket id, thread id, verify thread/run/verdict, proof, report/evidence paths, note and
  timestamps. All state changes go through `TicketStore` methods; events are written for create,
  start, test, review, done, blocked and integrated outcomes.
- Endpoints:
  - `GET /api/tickets/<id>/next-steps` (token-guarded) returns real candidates, active/latest run
    summary, available paths/reasons and links.
  - `POST /api/tickets/<id>/next-steps` (token-guarded, rate-limited, `confirm: true` plus
    `kind` and typed confirmation where applicable) validates the live candidate again, rejects a
    second active run with 409, enqueues work and returns the updated ticket/run summary.
  - The existing `GET /api/tickets` payload carries a compact `next_step` summary for card display.
- No daemon thread or synchronous subprocess starts inside the HTTP handler; the watcher lock and
  loop remain the single executor, so restart/recovery and concurrency limits stay consistent.
- Existing ticket state machine, release branch-only behavior, evidence schema compatibility,
  token/CSP/security headers and all current endpoints remain unchanged.

## Tech Stack

Python 3.12 standard library only; SQLite; existing vanilla HTML/CSS/JS board (no build step); T3
CLI through the existing runner/abstraction; git subprocesses with no shell; optional `gh` only via
the existing GitHub adapter. No new Python/JS dependencies, no CDN, no fabricated product data.

## Commands

```bash
# Full hermetic suite
make check

# Focused next-step + board + watcher + store tests
python3 -m unittest tests.test_next_steps tests.test_board tests.test_tickets tests.test_watch -v

# Existing optional T3 shape probe
T3_INTEGRATION=1 python3 -m unittest tests.test_integration_t3 -v

# Existing optional browser smoke against a running board
T3_BASE_URL=http://100.124.184.116:8787 T3_REPORT_TICKET=T-0019 \
  T3_CHROME=/home/kelanach/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
  NODE_PATH=/home/kelanach/.hermes/hermes-agent/node_modules \
  node tests/browser/smoke.js
```

## Project Structure

- `tickets/next_step.py` — compute real candidates/previews, chronological validation helpers,
  integration prompt builder, report/evidence assembly; no HTTP or UI code.
- `tickets/store.py` — `next_steps` schema/migration, create/list/get/update methods, link
  follow-up tickets, events and compact ticket payload summary.
- `watcher.py` — dequeue/run one next step under the existing lock; execute reapply handoff and
  integrate temp-worktree pipeline; reuse test/review helpers and retry settings.
- `tickets/workspace.py` — helper for clean temporary worktree creation/removal and base SHA
  validation; no destructive reset/stash.
- `board/server.py` — token-guarded GET/POST next-step routes, rate limit, input validation and
  ticket payload summary; no long-running work in handlers.
- `board/static/index.html`, `board/static/guide.html` — `Next step` card action/dialog/progress/
  history rendering, accessible/keyboard/mobile/dark behavior; keep card focus-stop limits.
- `tests/test_next_steps.py`, `tests/test_board.py`, `tests/test_tickets.py`, `tests/test_flow.py`,
  `tests/browser/smoke.js` — hermetic unit/API/UI checks and optional live preview check.
- `docs/usage.md`, `README.md`, `spec/capability-map-autonomy.md`, `spec/SPEC-agent-next-step.md`
  — owner documentation and living spec.

## Code Style

Follow the repo's stdlib style: pure helper functions with explicit return values, no shell string
interpolation, no network/T3 calls in unit tests, and data-only JSON payloads. Example candidate
shape (values below are illustrative field names; runtime values must come from real state):

```python
candidate = {
    "kind": "reapply",
    "label": "Reapply on clean base",
    "reason": "branch contains 3 commits not on main; integration is not a single clean commit",
    "source_branch": ticket["branch"],
    "source_sha": ticket["commit_sha"],
    "base_branch": base_branch,
    "base_sha": base_sha,
    "followup": None,
}
```

Keep user-facing copy plain and action-specific (`Run next step`, `Merge into main`, `Reapply on
clean base`); preserve existing CSP nonce/semantics and use `textContent` for ticket/report data.

## Testing Strategy

- **Candidate tests (hermetic temp git repos + temp SQLite/report/evidence):**
  clean single-commit branch ahead of base -> `integrate`; stacked/multiple commits -> `reapply`;
  branch already ancestor -> no candidate; base moved/missing `start_sha`/missing report or remote
  -> correct no/alternative candidate with real reason; dirty workspace -> refusal; token-gated
  GET never mutates; invalid/incomplete ticket never returns invented data.
- **Execution tests (temp bare remote + temp worktree + fake T3 runner):**
  `reapply` creates a linked ready follow-up with copied project/test/profile/risk/trust and real
  parent context; parent stays `done`; normal watcher pipeline runs; no base push.
  `integrate` failure paths (test fail, reviewer REJECT, missing verdict, timeout/infra retry, dirty
  workspace, base moved at finalization) block/never mutate/push base; success fast-forwards base
  only after confirmation and matching base SHA; force/POST token/rate-limit/duplicate-active checks;
  temporary worktree cleanup preserves evidence; no destructive git commands.
- **Board/API tests:** GET/POST auth 401, confirm requirement, 409 second active, payload summary,
  event/report links; no state change on GET; no live data mutation.
- **Browser smoke:** optional live read-only check of the Next step dialog candidate preview on a
  real accounting ticket (no execute), plus keyboard/Escape/mobile/dark/no-console/CSP assertions;
  write-flow execution uses hermetic test state, not live mutations, matching repo rules.
- **Full completion evidence:** `make check` green (no new deps, tests hermetic), optional T3 shape
  probe if run, browser smoke at 390/768/1440 light/dark, and exact outputs recorded; no claim
  without command output.

## Boundaries

- **Always:** token-gate and rate-limit next-step routes; confirm and revalidate real candidates
  immediately before execution; keep parent/child links, events, reports and evidence; use clean
  worktree/preflight + base SHA guard; run repo-owned tests and independent review before
  integration finalization; use existing retry bounds; preserve CSP/security headers and existing
  release branch-only behavior; update owner docs/spec with behavior changes.
- **Ask first:** schema migration for `next_steps`; enabling `nextStep.directBasePush` on any
  project (explicit base-push exception); enabling `gh`/PR/auto-merge flags or trust promotion;
  adding any dependency or changing CI workflow; touching external repos or production config.
- **Never:** run a next step automatically on ticket creation/done without owner confirmation; push
  a base branch without explicit confirmed direct-base push path and matching base SHA; force-push;
  reset/stash user dirty work; bypass risk/trust/eval/approval/reviewer gates; invent fake
  branches, commits, candidates, test results or previews; mutate live tickets in tests; delete
  audit branches/reports/evidence.

## Success Criteria

1. On a real `done` ticket with a clean unmerged single-commit branch, the board computes and shows
   an `integrate` candidate from actual git/ticket data; on the current T-0019-style stacked branch
   it offers `reapply` with the real reason and source/base SHAs; an already-integrated branch (for
   example T-0018 after its manual merge) shows no false next action.
2. A `done` card with candidates exposes **Next step** as its contextual primary action; the
   dialog previews real values, requires confirmation (typed where integration is requested), and
   is keyboard/mobile/dark accessible without breaking the existing 3-stop normal card contract.
3. Confirming `reapply` creates one linked follow-up ticket on a clean base with real parent
   context and copied policy fields; it enters the normal watcher pipeline and records lineage,
   test proof, independent review, branch/release, report and evidence; no direct base push.
4. Confirming `integrate` runs through a clean temporary worktree, host test gate and independent
   review; any failure/conflict/base move blocks with evidence and leaves the base unchanged; only
   successful validation with the configured path (PR/auto-merge or explicitly enabled/confirmed
   direct base push with matching base SHA) updates base, never force.
5. Repeated click/concurrent API calls cannot create two active next steps for a ticket; GET is
   read-only and never invents candidates; `GET /api/tickets` keeps existing consumers working.
6. Existing ticket state machine, release branch-only invariant, security headers, token/rate
   limits, hermetic `make check`, and browser smoke remain green; docs/spec/guide updated and no
   fake product data is used.

## Out of Scope (Deferred)

- Auto-deploy, production promotion, canary/rollback, environment secrets (`prod-release` module).
- Automating `verify_result=PASS` for the auto-merge policy (`verify-gate` module).
- Live GitHub PR/ruleset/merge polling/conflict feedback (`github-merge` module; integrate may call
  the existing/configured path but this spec does not implement its missing live operations).
- Backlog/Done filtering/sorting (`ui-queue`), durable multi-worker leases/worktrees-per-ticket
  (`durable-worker`), metrics/SLOs (`evidence-observability`).
- Free-form arbitrary prompts or bulk next steps; applying Next step to non-`done` statuses
  (blocked already has Retry/Answer in V1); automatic trust promotion; fake demo data.

## Open Questions

None blocking. Owner approved the recommendations on 2026-12-20:

1. `nextStep.directBasePush` defaults to `false`; direct base push is an explicit owner-confirmed
   fallback only when enabled. PR/auto-merge remains the preferred integration path.
2. `reapply` creates the linked follow-up ticket in `ready` after confirmation so the watcher
   picks it up through the normal pipeline.
3. V1 is `done`-only; other statuses keep their existing controls.
4. Hermetic temp repos/fixtures remain allowed as required by AGENTS; product candidates,
   previews and evidence use only real ticket/report/git data.
5. `integrate` uses its own host test and independent review evidence; a prior manual
   `verify_result=PASS` is not required. `verify-gate` remains a separate module for auto-merge
   eligibility.

## As-built notes (2026-12-21)

- `next_steps` side table and `tickets/next_step.py` implement real candidate computation,
  `reapply` linked-follow-up creation, and `integrate` temporary-worktree/test/review/finalization
  with report/evidence paths `T-xxxx.next-step-N.md` and `T-xxxx.next-step-N.json`.
- Board `done` cards show Next step as primary only for a live candidate/active run; when a clean
  branch cannot integrate because PR/auto-merge is off and `directBasePush=false`, the card shows
  `Next step unavailable: …` (served from `/api/tickets` as `next_step_reason`) instead of a dead
  button. Active dialogs hide Run and explain the background watcher; completed reapply links the
  follow-up ticket inline.
- `gh` was installed/authenticated on the host after this implementation and added to the service
  `PATH`; PR/auto-merge flags remain off pending the operational backlog. The board layout was
  revised after the ratio research (`docs/ui-ratio-e2e-docs-research.md`):
  active flow rail + populated lanes, Backlog/Done full-width bands with 3/2/1-column card grids,
  and no horizontal shelf clipping. See `docs/e2e-flow.md` for the complete diagrammed flow.
