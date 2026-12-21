# Implementation Plan: Agent next step for completed tickets (V1)

Source spec: `spec/SPEC-agent-next-step.md` (approved 2026-12-20)
Capability map: `spec/capability-map-autonomy.md` (module `agent-next-step`)
Research: `docs/e2e-dashboard-gaps-research.md`
Task list: `tasks/agent-next-step-todo.md` (feature-scoped files follow the existing repo
convention; existing `tasks/plan.md` and earlier plans are untouched).

## Overview

Add an owner-triggered **Next step** action to completed tickets that computes real follow-up
candidates from the ticket, report, evidence and git state, confirms the concrete outcome, and
runs it through the existing watcher/agent process. `reapply` creates a linked follow-up ticket
on the current clean base and uses the full dev → host test → independent review → release →
evidence pipeline; `integrate` runs in a clean temporary worktree, validates with test + review,
and finalizes only through the configured PR/auto-merge path or an explicitly enabled and confirmed
direct-base fallback. The parent ticket's done record is preserved, all state is auditable, and
the default release branch-only/security/quality behavior is not weakened. No fake product data is
used; hermetic tests use temporary copies/git repos as required by AGENTS.

## Architecture Decisions

1. **One real candidate engine.** `tickets/next_step.py` inspects the ticket row, report/evidence
   paths and the project's git repository read-only to produce `integrate`, `reapply`, or no
   candidate with a real reason. The board never synthesizes previews; the POST revalidates the
   candidate immediately before enqueueing.
2. **Watcher remains the only executor.** The HTTP handler only validates/enqueues; the existing
   watcher lock/loop processes a queued next step when no active ticket stage is using the project
   workspace. This preserves single-writer safety, restart behavior, retry bounds and concurrency
   limits.
3. **Reuse the normal pipeline for code changes.** `reapply` creates one linked follow-up ticket
   in `ready` with real parent context, copied project/test/profile/risk/trust fields, and no
   fake body data; the normal watcher handles claim, test, review, release branch and evidence.
4. **Integration is isolated before it is trusted.** `integrate` requires a clean worktree from the
   recorded base SHA; an agent thread attempts only the scoped merge; host test and independent
   review must pass before finalization. Failure, conflict, missing verdict or moved base leaves
   the base untouched. Direct base push is never automatic, defaults off, and requires the
   explicit flag plus typed confirmation; PR/auto-merge is preferred.
5. **Minimal UI surface, same accessibility floor.** Only `done` cards with candidates get a
   **Next step** primary action (History moves to More); the confirmation dialog and status/links
   follow existing keyboard/focus/Escape/mobile/dark/CSP contracts and preserve the normal card's
   three-focus-stop layout.
6. **Auditable storage and API.** A small `next_steps` table stores run state, base/source SHAs,
   linked follow-up/thread ids, proof, verification, report/evidence paths and timestamps; ticket
   events capture every transition. GET/POST routes are token-gated and rate-limited.

## Task List

### Phase 1: Data, candidates and execution
- [x] Task 1: `next_steps` store/payload methods + real git/ticket candidate engine.
- [x] Task 2: Watcher `reapply` handoff: linked ready follow-up ticket through the normal pipeline.
- [x] Task 3: Watcher `integrate` pipeline: temp worktree, agent, test, independent review, safe finalization.

### Checkpoint: Core execution
- [x] Focused next-step/store/watcher/flow tests pass under temporary git/SQLite/T3 fakes.
- [x] Failure paths (dirty tree, test fail, reject, base moved, duplicate active) never mutate base; evidence/report persisted.
- [x] Successful integrate updates base only via configured path with recorded confirmation/source/base SHAs; reapply creates a normal ready child ticket and no base push.

### Phase 2: Board surface and UX
- [x] Task 4: Token-gated GET/POST next-step routes, rate limit, ticket payload summary and confirmation validation.
- [x] Task 5: Done-card Next step action/dialog/progress/links, guide copy, accessible smoke coverage.

### Checkpoint: Board integration
- [x] API auth/rate/409 tests pass; GET is read-only; no synchronous long work in handlers.
- [x] Browser smoke at 390/768/1440 light/dark passes with keyboard/Escape/mobile/no console/CSP/overflow; existing card density and report/thread flows unchanged.

### Phase 3: Documentation and final verification
- [x] Task 6: Owner docs/spec/tasks updates, full `make check`, focused tests, browser smoke, final review/evidence.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Direct base push weakens the branch-only invariant | High | Default `false`; explicit typed confirmation; temp clean worktree; test + independent review; base SHA must match start; no force; PR/auto-merge preferred and recorded as separate owner action |
| Temp worktree or agent failure leaves base/user checkout modified | High | Run only in clean temp worktree under state dir; preflight original workspace; never reset/stash; cleanup only after evidence paths persisted; block with evidence on any failure |
| Stacked/contaminated branches misdetected as clean | High | Compare real branch commits against base/start SHA and recorded ticket commit; require single ticket commit; offer reapply with real reason; tests cover T-0019-style stacked history |
| Duplicate/concurrent next steps collide with ticket or worker | Medium | One active run per ticket/project; watcher lock; only process when no active ticket stage; POST 409; restart-safe queued state |
| UI breaks card focus-stop/accessibility or leaks private data | Medium | Next step only replaces contextual primary; History in More; token-gated endpoints; dialog semantics/focus/Escape/24px/dark; smoke checks |
| "No fake data" conflicts with hermetic tests | Medium | Product derives only from real store/report/git; tests use temporary copies/git/T3 doubles per AGENTS; no invented product candidates |
| Evidence/report compatibility or old ticket payload consumers break | Medium | Additive schema/fields; keep existing events/tickets intact; payload summary compact; regression tests for existing board/report/API |

## Open Questions

None blocking. Owner approved the proposed decisions on 2026-12-20: `directBasePush` default
false; `reapply` child starts `ready`; V1 is done-only; hermetic temp state tests allowed while
product uses real data; integrate uses its own test/review evidence (not a prior manual
`verify_result`), with `verify-gate` remaining separate.
