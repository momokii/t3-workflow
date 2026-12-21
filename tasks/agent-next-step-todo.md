# Task List: Agent next step for completed tickets (V1)

Spec: `spec/SPEC-agent-next-step.md`
Plan: `tasks/agent-next-step-plan.md`

## Task 1: Real candidate engine + next_steps store methods

**Description:** Add `tickets/next_step.py` to inspect real ticket/report/evidence/git state and
compute `integrate`, `reapply`, or no-candidate reasons, plus additive store support for a
`next_steps` table, linked follow-up tickets, events and a compact ticket summary.

**Acceptance criteria:**
- [x] `next_steps` schema/migration stores id, parent ticket, kind, state, base branch/SHA,
  source branch/commit, follow-up ticket id, thread/verify fields, proof, report/evidence paths,
  note and timestamps; all writes go through `TicketStore`; existing data migrates safely.
- [x] Candidate computation uses real state only: clean single ticket commit ahead of base →
  `integrate`; stacked/multiple commits or moved/unknown base → `reapply` with real source/base
  SHAs and reason; already ancestor → no candidate; dirty/missing/remote-unavailable inputs →
  explicit reason; no invented preview data.
- [x] `GET`-facing summary helpers do not mutate state; linked follow-up creation/copy of real
  parent context and events is possible without violating transitions/trust policy.
- [x] Focused tests use temporary SQLite + temporary git repos only and never touch live state.

**Verification:**
- [x] `python3 -m unittest tests.test_next_steps tests.test_tickets -v`
- [x] `make check`

**Dependencies:** None
**Files likely touched:** `tickets/next_step.py`, `tickets/store.py`, `tests/test_next_steps.py`
**Estimated scope:** Medium (3 files)

## Task 2: Reapply execution through the normal watcher pipeline

**Description:** Process queued `reapply` next steps in `watcher.py` by creating one linked ready
follow-up ticket from the real parent/report/branch context, recording lineage and preserving the
normal dev → test → review → release branch → evidence pipeline.

**Acceptance criteria:**
- [x] A queued `reapply` creates exactly one linked follow-up ticket in `ready` with parent project,
  test_cmd, profile/provider/model, risk/trust snapshot and a generated body referencing real
  source branch/SHA, base SHA, report/evidence paths and the requirement to reproduce only the
  parent's intended changes on the current clean base.
- [x] Parent stays `done`; `next-step-created`/start/outcome events link child id; duplicate
  confirmations cannot create a second active child; dirty/missing project blocks before claim
  and never auto-resets/stashes.
- [x] Child runs through the normal watcher stages with host test, independent review, branch-only
  release and report/evidence; no direct base push; retries stay bounded.
- [x] Tests use temp store/git/bare remote/fake T3 runner and cover happy path, duplicate active,
  dirty workspace and test/review failure block.

**Verification:**
- [x] `python3 -m unittest tests.test_next_steps tests.test_flow tests.test_tickets -v`
- [x] `make check`

**Dependencies:** Task 1
**Files likely touched:** `watcher.py`, `tickets/next_step.py`, `tests/test_next_steps.py`, `tests/test_flow.py`
**Estimated scope:** Medium (4 files)

## Task 3: Integrate execution with temp worktree and safe finalization

**Description:** Process queued `integrate` runs in a clean temporary git worktree from the
recorded base SHA: bounded integration agent thread, host test, independent reviewer, then
finalize only through configured PR/auto-merge or explicitly enabled + typed-confirmed direct
base push with matching base SHA; otherwise block with evidence.

**Acceptance criteria:**
- [x] Watcher processes one active run per ticket/project only when no ticket stage is active;
  rechecks real candidate, base SHA, branch/commit and clean temp worktree under state dir;
  original/user checkout is never mutated/reset/stashed.
- [x] Integration prompt is bounded to the real ticket/report/branch/base/test fields; agent thread
  failure, conflict, test failure, reviewer REJECT/missing verdict, infra retry exhaustion or moved
  base all block with report/evidence and leave base unchanged; temporary worktree cleanup occurs
  only after evidence paths are persisted.
- [x] Success finalizes via configured PR/auto-merge when available; direct base push is refused
  unless `nextStep.directBasePush` is true, typed owner confirmation was recorded, and base SHA
  still matches; no force-push; base old/new SHA, source branch/SHA, test proof, reviewer
  verdict/run/tree and confirmation are recorded in event/report/evidence.
- [x] Duplicate active/invalid kind/unauthorized state is rejected; no existing release
  branch-only behavior or policy matrix is weakened.

**Verification:**
- [x] `python3 -m unittest tests.test_next_steps tests.test_flow tests.test_watch tests.test_tickets -v`
- [x] `make check`

**Dependencies:** Tasks 1–2
**Files likely touched:** `tickets/workspace.py`, `tickets/next_step.py`, `watcher.py`, `tests/test_next_steps.py`, `tests/test_flow.py`
**Estimated scope:** Large (5 files)

## Checkpoint: Core execution

- [x] Candidate + reapply + integrate tests pass with temporary repositories and no live-state mutation.
- [x] Failure paths never modify base; success paths record confirmation/SHAs/test/review/report/evidence.
- [x] Existing release branch-only, policy, evidence and retry behavior still passes.

## Task 4: Token-gated board next-step API and ticket payload summary

**Description:** Add `GET /api/tickets/<id>/next-steps` and `POST /api/tickets/<id>/next-steps`
with token auth, rate limit, live candidate revalidation, confirmation validation, 409 duplicate
guard and enqueue-only semantics; include a compact `next_step` summary in the existing ticket
payload.

**Acceptance criteria:**
- [x] GET is read-only and token-gated, returns real candidates/active/latest summary/reasons/links,
  and never invents data; POST requires token, rate limiting, `confirm: true`, valid kind,
  typed confirmation for direct-base integrate, revalidates candidate and enqueues without
  running T3/git work in the HTTP handler.
- [x] Second active run returns 409; invalid/unauthorized/incorrect confirmation requests leave
  state untouched; existing ticket payload consumers and report/answer/move routes remain intact.
- [x] API tests cover 401/403 behavior, confirmation, duplicate, read-only GET, candidate stale
  revalidation and payload summary; no network/live state mutations.

**Verification:**
- [x] `python3 -m unittest tests.test_board tests.test_next_steps -v`
- [x] `make check`

**Dependencies:** Tasks 1–2 (uses store/candidate engine; can overlap UI once contract fixed)
**Files likely touched:** `board/server.py`, `tests/test_board.py`, `tests/test_next_steps.py`
**Estimated scope:** Medium (3 files)

## Task 5: Done-card Next step UX, progress and accessible browser coverage

**Description:** Update the board so `done` cards with candidates show **Next step** as the
contextual primary action (History in More), add the confirmation dialog with real previews and
typed confirmation where required, show queued/running/testing/review/done/blocked state and
links to follow-up ticket/live/report, and document the flow in the guide.

**Acceptance criteria:**
- [x] Only done cards with candidates get Next step; no-candidate cards keep current History/More;
  normal card remains ≤120px at 1440 with ≤3 focusable stops; active/blocked flows unchanged.
- [x] Dialog lists real labels/reasons/SHAs from API, requires explicit confirmation and typed
  phrase for direct-base integrate, handles loading/error/409, closes with Escape/focus return,
  and exposes progress links; no fake placeholder candidates or progress.
- [x] Mobile/desktop light/dark, keyboard, 24px targets, reduced motion, CSP/security headers and
  existing report/thread/Second Brain behavior remain intact.
- [x] Guide explains Next step, confirmation, reapply follow-up, integrate validation and when
  direct base push is available; browser smoke read-only-checks the dialog on a real done ticket
  (no execution) and runs 390/768/1440 light/dark.

**Verification:**
- [x] `python3 -m unittest tests.test_board tests.test_language -v`
- [x] Browser smoke command from spec at 390/768/1440 light/dark
- [x] Manual keyboard/Escape/mobile/typed-confirmation review

**Dependencies:** Tasks 1, 4 (uses API contract/summary; integrate runner behind it)
**Files likely touched:** `board/static/index.html`, `board/static/guide.html`, `tests/browser/smoke.js`, `tests/test_board.py`
**Estimated scope:** Medium (4 files)

## Checkpoint: Board integration

- [x] API auth/rate/confirmation/409 tests pass; GET never mutates; ticket payload/report/answer/
  move/existing UI flows remain backward compatible.
- [x] Browser smoke passes all widths/themes with no console/CSP/overflow errors; dialog uses
  real candidate data only and does not execute against live tickets.

## Task 6: Documentation, spec status, full verification and final review

**Description:** Update owner docs and task/spec status, run the full hermetic and optional
browser verification, audit every success criterion against real command output, and perform the
required code review/aggregate report.

**Acceptance criteria:**
- [x] `docs/usage.md` and `README.md` describe Next step/reapply/integrate, confirmation,
  direct-base-push default-off behavior, evidence/events and tree/real-data constraints accurately;
  spec/tasks status are current.
- [x] `make check`, focused next-step/board/tickets/watcher/flow tests, optional T3 shape probe if
  run, and browser smoke at 390/768/1440 light/dark all pass; no live mutation/fake product data.
- [x] Each success criterion is checked with evidence; final report lists exact commands/results
  and any deferred item; no unverified completion claims.

**Verification:**
- [x] `make check`
- [x] `python3 -m unittest tests.test_next_steps tests.test_board tests.test_tickets tests.test_flow tests.test_watch -v`
- [x] Browser smoke command from spec
- [x] `git diff --check` and final review record

**Dependencies:** Tasks 1–5
**Files likely touched:** `docs/usage.md`, `README.md`, `spec/SPEC-agent-next-step.md`, `tasks/agent-next-step-plan.md`, `tasks/agent-next-step-todo.md`
**Estimated scope:** Medium (5 files)
