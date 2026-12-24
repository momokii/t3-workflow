# Tasks: board state truth + E2E state atlas

- [x] 1. API `approval_state` + all sanitized Done `next_step_reason`; completed summary suppression; tests.
  - Verify: `python3 -m unittest tests.test_board.BoardApiTests.test_done_without_branch_exposes_all_unavailable_reasons tests.test_board.BoardApiTests.test_completed_next_step_has_no_duplicate_unavailable_reason tests.test_board.BoardApiTests.test_tickets_expose_approval_state_for_all_decisions -v`
  - Files: `board/server.py`, `tests/test_board.py`
- [x] 2. Deterministic card/List state and action contract in `board/static/index.html`; static markers + optional smoke assertions.
  - Verify: `python3 -m unittest tests.test_board -v`; smoke at 390/768/1280/1366/1440 (light/dark).
  - Files: `board/static/index.html`, `tests/test_board.py`, `tests/browser/smoke.js`
- [x] 3. Canonical guide/e2e matrix, SVG diagrams, live capture script, manifest, refreshed screenshots, README/usage/guide docs.
  - Verify: `python3 -m unittest tests.test_docs tests.test_language -v`; `node --check tests/browser/capture_shots.js`; smoke.
  - Files: guide, docs/e2e-flow, README, docs/usage, shots/*, `tests/browser/capture_shots.js`, `tests/test_docs.py`
- [x] 4. Full verification, code review and final status.
  - Verify: `make check` (full suite) + optional smoke; review findings addressed.
