# Plan: Host verification gate (verify-gate) — V1

Spec: `spec/SPEC-verify-gate.md` (approved assumptions: reuse repo-owned `test_cmd`, host gate
after reviewer `ACCEPT` and before release, FAIL bounces within `retry.maxTestAttempts`, BLOCKED
blocks, auto-merge requires host PASS anchored to the reviewed tree; manual CLI stays manual).

## Slices

1. **Pure gate module** (`tickets/verify_gate.py`, `tests/test_verify_gate.py`)
   - command eligibility from repo-owned `test_cmd`; `classify_host_result`;
     `host_verify` runs one bounded shell command with sanitized/capped output and
     before/after fingerprint enforcement; returns PASS/FAIL/BLOCKED plus metadata.
2. **Store and policy**
   - additive `verify_result_source|baseline|at|command|exit_code|duration_ms|output`
     columns/migrations; `record_host_verification()` (host-only anchored write) and manual
     `set_verification_result()` stay separate; invalidation on new reviewer start, rejection,
     clear, and moves back to rework states; public list hides internal baseline/output.
   - `auto_merge_decision` requires host source and baseline equal to reviewer baseline with
     explicit reasons; update policy/store/CLI tests.
3. **Watcher gate**
   - after `verification_step` returns None for an enabled review, run the host gate before
     `release`; skip only an already-valid host PASS anchored to the same tree; PASS records
     and releases; FAIL records, bounces findings to dev bounded by `maxTestAttempts`, then
     blocks; BLOCKED records and blocks; dry-run explains the pending host check.
4. **Evidence, report, API, board**
   - manifest fields source/command/exit/duration/baseline/recorded_at/output; report header and
     Evidence section show host/manual provenance and result details separately from reviewer;
     API keeps backward-compatible fields while hiding internal baseline/output; board badges and
     action details include `verify <result> · <source>` honestly.
5. **Docs and tasks**
   - update `README.md`, `AGENTS.md`, `docs/usage.md`, `docs/architecture.md`, `docs/api.md`,
     `docs/e2e-flow.md`, `docs/operations.md`, `docs/autonomy.md`, `docs/report-structure.md`,
     `board/static/guide.html` and current-status wording; mark spec implemented and tasks done.

## Risks / mitigations

- A host command can modify the workspace: fingerprint before and after; any change is BLOCKED.
- A stale PASS must never survive rework: store clears verification/reviewer state on new
  reviewer start, clear_verifier, claims, and moves to backlog/ready/in-progress/testing; policy
  also compares result baseline with reviewer baseline.
- Manual results must remain compatible but fail closed for auto-merge: CLI writes `manual`,
  watcher writes `host`, policy refuses any non-host source with a readable reason.
- Keep tests hermetic: fake runners, temp git repos, temp DB/reports/evidence, no network/T3.

## Verification checkpoints

- `python3 -m unittest tests.test_verify_gate -v` (pure + store/policy/watcher/API/UI checks)
- `python3 -m unittest tests.test_gate_store tests.test_cli_gate tests.test_policy tests.test_release tests.test_verify tests.test_evidence tests.test_board tests.test_docs -v`
- `make check` (all 418+ tests and 27 bridge tests)
- optional browser smoke unaffected; inspect live board API payload only read-only if needed.
