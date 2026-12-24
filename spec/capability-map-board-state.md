# Capability Map: Board state truth + E2E state atlas

Status: proposed (2026-12-24)
Research: `docs/board-state-flow-research.md`
Existing related specs: `spec/SPEC-board-focus.md`, `spec/SPEC-agent-next-step.md`,
`spec/SPEC-verify-gate.md`, `spec/SPEC-risk-trust-v1.md`.

## Why this is two modules

The live Done band mixes five card shapes because card actions and state lines are driven by
nullable `thread_id`, `next_step`, and `next_step_available`, while some reasons are hidden by the
server and docs/screenshots describe earlier states. Fixing the card contract and building an
always-current state/how-to atlas are independently testable capabilities: the UI can ship with a
deterministic card contract before every diagram/screenshot is rebuilt, and stale documentation
can be corrected without changing card actions. Both share the existing ticket API, card DOM and
the seven-status state machine, but neither requires changing that state machine or storing new
ticket state.

| Module id | Responsibility | Depends on |
|---|---|---|
| `card-state-truth` | Make every card/List row show an honest, deterministic state and action surface for all seven statuses and known substates: Done-legacy/no-thread, Done integrated, Done unavailable (every sanitized reason, not only PR/direct-push), Done Next-step available/active/completed follow-up, review accepted/host verification PASS/FAIL/BLOCKED, testing repo-owned vs auto-discovered command, ready waiting/approval pending, blocked causes/provenance, active Next-step dialogs. Reconcile More-menu contents (report/thread/History/Edit/Move/Force move/Delete/Accept) with the documented state machine and security rules; keep hidden/internal fields hidden. | existing board API (`board/server.py`), static board (`board/static/index.html`), ticket payload/tests |
| `state-gallery-e2e` | Publish and enforce one canonical, always-current E2E state/action matrix + how-to for a new user: `board/static/guide.html`, `docs/e2e-flow.md`, `README.md`/`docs/usage.md` references, and real/clearly-labelled diagrams or screenshots covering every status/substate/action, host verification, Next-step side states, approval and failure paths. Add freshness tests that fail on missing states, stale captions/facts or unreferenced media; update `flow-e2e.svg`/`flow-states.svg`/guide ASCII and eliminate stale T-0011/legacy-screenshot claims. | `card-state-truth` for the final action labels/visibility; existing docs, guide and shots tests |

Build order: `card-state-truth` → `state-gallery-e2e`.

## Shared boundaries

- Always: preserve `tickets/store.py` state transitions, watcher/release behavior, token/CSP/security
  headers, hidden fields (`verify_findings`, `verify_baseline`, `verify_run_id`,
  `verify_result_baseline`, `verify_result_output`), hermetic tests and stdlib-only runtime.
- Never: add fake live tickets to product views; use synthetic fixture captures only when clearly
  labelled as fixture/diagram; write live state from tests; add dependencies/build steps; claim
  actions that are unavailable.
- Ask first: changing which force/delete actions are available on `done` cards (the spec must
  explicitly reconcile the documented Force-move/Edit expectations with AGENTS invariant 1), or
  changing the state machine/API security rules.
- Deferred: Backlog/Done sort/filter UI (`ui-queue` in `spec/capability-map-autonomy.md`), durable
  worker, merge polling, deploy/rollback, full write-flow browser CI (`ui-e2e` beyond the state
  gallery/freshness tests), and any new ticket statuses.

## Next gate

Human review of this module split, dependency direction and build order. After approval, write
`spec/SPEC-card-state-truth.md` first, then `spec/SPEC-state-gallery-e2e.md` (or request a single
spec if the owner prefers treating this as one cohesive capability).
