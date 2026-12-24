# Tasks: verify-gate V1

- [x] 1. Add `tickets/verify_gate.py` pure helpers and `tests/test_verify_gate.py` tests for PASS/FAIL/BLOCKED, command eligibility, fingerprint changes, timeout/errors, sanitized tail.
  - Acceptance: fake-runner unit tests cover every branch; no network.
  - Verify: `python3 -m unittest tests.test_verify_gate -v`
  - Files: `tickets/verify_gate.py`, `tests/test_verify_gate.py`

- [x] 2. Add store migration, host/manual recording, invalidation, public API hiding, and policy auto-merge anchoring.
  - Acceptance: host PASS needs anchored baseline; manual CLI writes `manual` and is refused by auto-merge; rework clears stale state; old DB migrates.
  - Verify: `python3 -m unittest tests.test_verify_gate tests.test_gate_store tests.test_cli_gate tests.test_policy -v`
  - Files: `tickets/store.py`, `tickets/policy.py`, `tickets/cli.py`, tests.

- [x] 3. Wire host gate into watcher after reviewer `ACCEPT` before release, with bounded FAIL bounce and BLOCKED handling; update dry-run.
  - Acceptance: integration tests show PASS releases, FAIL bounces/blocks, BLOCKED blocks with report/evidence, no gate when verification disabled.
  - Verify: `python3 -m unittest tests.test_verify_gate tests.test_verify tests.test_flow tests.test_release -v`
  - Files: `watcher.py`, tests.

- [x] 4. Update evidence manifest, reports, API projection and board provenance labels.
  - Acceptance: manifest/report/API/board expose host/manual result and fields separately from reviewer; old payloads stay compatible.
  - Verify: `python3 -m unittest tests.test_verify_gate tests.test_evidence tests.test_board -v`
  - Files: `tickets/evidence.py`, `tickets/store.py`, `board/server.py` if needed, `board/static/index.html`, tests.

- [x] 5. Update docs/spec status and run full verification.
  - Acceptance: current docs/tests agree; spec marked implemented; `make check` green.
  - Verify: `make check`, `python3 -m unittest tests.test_docs tests.test_language -v`
  - Files: docs, `spec/SPEC-verify-gate.md`, `tasks/verify-gate-todo.md`.

## Verification evidence

- `python3 -m unittest tests.test_verify_gate -v` → 30 tests OK (pure gate, store, policy/watcher
  wiring, API/report/evidence assertions).
- `python3 -m unittest tests.test_release tests.test_evidence tests.test_policy tests.test_gate_store tests.test_cli_gate tests.test_board -v` → green after updating manual/host fixtures.
- `make check` → 456 tests OK (skipped=2) + 27 bridge tests OK after review fixes.
- Code-review findings fixed: dedicated `verify_gate_attempts` budget survives thread/test resets;
  fingerprint hashes untracked content and returns empty on git/read failure; policy refuses stale
  host PASS when `verification.enabled=false`; `record_host_verification` rejects PASS/FAIL with
  bad exit/duration/command/run/baseline; pre-command fingerprint errors fail closed; real-shell
  PASS/FAIL test added; docs/spec as-built notes updated.
