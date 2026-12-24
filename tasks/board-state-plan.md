# Plan: Board state truth + E2E state atlas

Specs: `spec/SPEC-card-state-truth.md`, `spec/SPEC-state-gallery-e2e.md`
Capability map: `spec/capability-map-board-state.md` (approved 2026-12-24).

## Slices

1. **card-state-truth API** — additive `/api/tickets` `approval_state`; expose every sanitized
   Done `next_step_reason` except completed summaries; keep hidden fields hidden. Tests in
   `tests/test_board.py` (no branch, completed next step, approval decisions, hidden fields).
2. **card-state-truth UI** — Done outcome/Next-step rows + primary cascade (Next step / History /
   Report), no stale Done stage line, active Next-step labels, Ready approval lines/box, Testing
   repo-owned/auto-discovered lines, Review ACCEPT/host verification pending/PASS/FAIL/BLOCKED,
   List State/Next step columns + Next step action, Force move on Done, no Edit on Done, accessible
   aria labels, style tokens. Extend static/API tests and optional browser smoke live assertions.
3. **state-gallery-e2e docs/media** — canonical 31 state ids + action matrix in guide `#states`
   and `docs/e2e-flow.md`; rewrite `state-card-gallery.svg`, `flow-states.svg`, `flow-e2e.svg`
   (host verification + five backup families); recapture live board/dialog shots with generic
   captions via `tests/browser/capture_shots.js`; add `shots/manifest.json`; correct README/usage/
   guide card prose; add docs freshness/coverage/stale-caption tests; document capture script.
4. **Verification** — `make check`, focused tests, optional smoke at five widths/dark, live read-only
   Done-card shape check, spec/task status updates, code review and PR/ruleset push/restart.

## Risks / mitigations

- Live screenshots age: captions are generic and manifest marks them point-in-time; canonical matrix
  and diagrams carry the stable contract; capture script refreshes them.
- Card height/focus budget: Done rows add state context; smoke checks normal-card density separately;
  no extra controls on legacy Done beyond title, primary Report, More.
- No state-machine/security changes: additive payload only; tests verify hidden fields stay hidden.
