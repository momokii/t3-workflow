# Spec: Host verification gate (verify-gate) — V1

Status: implemented (2026-12-24)
Capability map: `spec/capability-map-autonomy.md` (module `verify-gate`)
Research: `docs/e2e-dashboard-gaps-research.md`, `docs/ticket-run-audit-research.md`,
`docs/e2e-flow.md`, `docs/architecture.md`, `docs/usage.md`
Delta to: `spec/SPEC-risk-trust-v1.md` (verification result contract)

## Assumptions to validate before implementation

1. **The V1 verification command is the ticket's existing repo-owned `test_cmd`.** No separate
   verify-command field exists today and the evidence manifest already records `test_cmd` as
   `verify_command`. Adding a second user-entered command is deferred; if a real repo needs a
   different command, it can be added as a later delta without changing this gate's semantics.
2. **The gate runs after independent review accepts, before release.** Reviewer `ACCEPT` and
   host verification `PASS` stay separate facts; one never manufactures the other. If
   `verification.enabled` is false, the gate does not run and auto-merge remains ineligible
   because reviewer `ACCEPT` is also absent.
3. **A verification `FAIL` uses the existing bounded dev-bounce budget.** A failing host
   verification command sends its tail to the dev thread, clears the stale reviewer/verification
   state, and returns the ticket to `in-progress` within `retry.maxTestAttempts`; when the budget
   is spent the ticket blocks.
4. **`BLOCKED` means the host could not honestly verify** (missing/auto-discovered command,
   missing reviewer anchor, tree changed before/during verification, timeout or launch error).
   It blocks with its detail and never counts as `PASS`.
5. **Auto-merge requires a host-recorded `PASS` anchored to the reviewed tree.** A manual CLI
   `verify-result PASS` remains available for legacy/inspection/release compatibility, but is
   recorded as manual and is never enough for auto-merge.
6. Additive schema fields only; no new Python dependency, no new T3 writes, no base push or
   deploy, and no weakening of existing review, test, isolation or token/CSP invariants.

## Objective

Automate the host verification result (`PASS|FAIL|BLOCKED`) so ordinary tickets can satisfy the
risk × trust auto-merge gate without a human running `tickets/cli.py verify-result`, while
keeping the result honest, separately attributable from the reviewer verdict, and anchored to
the exact tree that was reviewed.

Success looks like: after a normal test pass and independent reviewer `ACCEPT`, the watcher runs
the repo-owned host verification command on the reviewed tree, records `PASS` only when the
command exits 0 and the tree is unchanged, and records `FAIL`/`BLOCKED` otherwise. No failed or
unverifiable ticket reaches release/auto-merge, and every result is visible in the report,
evidence manifest and API with its source and tree anchor.

## Current Behavior

- `run_test()` runs the repo-owned `test_cmd` in the testing stage; exit code becomes `[PASS]`
  or `[FAIL]`, failures bounce to dev up to `retry.maxTestAttempts`, and missing commands request
  one auto-discovery reply (`test_discovery=2`) which policy refuses as auto-merge proof
  (`watcher.py:1171-1222`, `tickets/policy.py:218-232`).
- Independent review starts after test pass, requires a final `VERDICT: ACCEPT|REJECT`, anchors
  the verdict to `verify_run_id` and `verify_baseline`, and rejects back to dev within
  `verification.maxAttempts` (`watcher.py:763-1086`).
- `verify_result` (`PASS|FAIL|BLOCKED`) is written only by the manual CLI `verify-result`
  (`tickets/cli.py:321-322`); the watcher never writes it. All nine live done tickets have an
  empty `verify_result` (`docs/e2e-dashboard-gaps-research.md:34-38`).
- Auto-merge policy requires `verify_result == PASS` (`tickets/policy.py:273-275`), so no
  ordinary ticket can auto-merge today. Release refuses `FAIL`/`BLOCKED` but does not require a
  recorded result (`watcher.py:598-601`).
- The evidence manifest separates `verification.result`/reviewer facts and `verify_command`,
  and reports render both (`tickets/evidence.py:88-120`, `tickets/store.py:1672-1712`).
- A result has no source, timestamp or tree anchor; rework can leave a stale manual result.

## New Behavior

### 1. Host verification gate

When verification is enabled and the reviewer has recorded `ACCEPT` with a `verify_baseline` and
`verify_run_id`, the watcher runs one host verification pass before release. It:

1. Resolves the ticket's `test_cmd` as the verification command. A missing command or
   `test_discovery == 2` is `BLOCKED` (`no repo-owned verification command`), never `PASS`, and
   never triggers agent discovery.
2. Rechecks `project_fingerprint(path)` against `verify_baseline` **before** the command; a
   mismatch or missing baseline is `BLOCKED` (`tree changed since review`).
3. Runs the command through the host shell in the project directory with a bounded timeout,
   capturing exit code, duration and a sanitized tail (same control/ANSI stripping and output
   cap conventions as the test gate).
4. Recomputes the fingerprint **after** the command. A changed tree is `BLOCKED` (`tree changed
   during verification`), even if the command exited 0.
5. Records exactly one of:
   - `PASS` — command exited 0, repo-owned command, fingerprints match before/after;
   - `FAIL` — command exited non-zero;
   - `BLOCKED` — prerequisite missing, ambiguous command, tree mismatch, timeout or launch
     error.
   The result records source `host`, timestamp, command, exit code/duration (where available),
   and the reviewed-tree baseline.

A `FAIL` follows the bounded dev-bounce loop described in assumption 3; a `BLOCKED` moves the
ticket to `blocked` with report and evidence. Neither proceeds to release. On `PASS`, the
existing release path may run; auto-merge eligibility then depends on the host-anchored result.

### 2. Invalidation and anchoring

- A new reviewer start, a reviewer rejection, a verification failure returning to dev, or a move
  back to `in-progress`/`testing` clears the current verification result and reviewer verdict so
  a stale `PASS`/`ACCEPT` cannot be paired with a different tree. Prior facts remain in the
  event history and reports.
- `verify_result`, `verify_result_detail`, and new additive fields (source, baseline, recorded
  timestamp) are stored with the ticket. The canonical store method validates values and emits
  `verify-result` events with the source.
- The manual `tickets/cli.py verify-result` path remains supported and records source `manual`.
  It cannot claim source `host`; host source is written only by the watcher gate.

### 3. Policy, evidence and board contract

- `auto_merge_decision()` requires `verify_result == PASS`, `verify_result_source == host`, and
  `verify_result_baseline == verify_baseline` in addition to the existing gates. A manual PASS
  or a PASS anchored to another tree is refused with a readable reason.
- Evidence manifests add source, command, exit code, duration, baseline and timestamp under
  `verification`, and reports show the host verification result separately from reviewer
  verdict/source. Missing fields stay empty, never fabricated.
- `GET /api/tickets` exposes the result and source (and any non-secret detail already shown in
  reports) with backward-compatible fields; the board renders host/manual provenance and
  `BLOCKED`/`FAIL` honestly, with no change to existing read-only/token/CSP rules.
- Docs/architecture/descriptions describe the automated gate, its command source, bounds,
  failure modes and auto-merge prerequisite.

### 4. Compatibility and safety

- `make check` remains hermetic: `runner` injection and temp git repos/fake commands, no
  network, no real T3 or GitHub calls.
- Existing ticket state machine and transitions remain unchanged; `verify_result` rows from
  older tickets stay readable as manual/legacy and do not auto-merge.
- No auto-deploy, no base-branch push, no auto-discovery PASS, no silent command invention, no
  bypass of reviewer, eval, risk/trust, isolation or forced-move policies.

## Commands

```bash
make check
python3 -m unittest tests.test_verify_gate tests.test_gate_store tests.test_cli_gate \
  tests.test_policy tests.test_release tests.test_evidence tests.test_docs -v
python3 tickets/cli.py verify-result T-0001 BLOCKED --details "missing fixture"
```

## Project Structure

- `tickets/verify_gate.py` (new stdlib module) — pure command eligibility/result classification
  and host verification execution helpers.
- `watcher.py` — invoke the gate after reviewer `ACCEPT` before `release()`, bounded retry and
  block behavior, invalidation hooks.
- `tickets/store.py` — additive columns/migrations, canonical recording with source/baseline/
  timestamp, report projection and invalidation on rework.
- `tickets/policy.py` — auto-merge gate requires host-anchored PASS with explicit reasons.
- `tickets/evidence.py` — structured verification fields in the manifest.
- `tickets/cli.py` — keep manual `verify-result`; record manual source and validate input.
- `board/server.py`, `board/static/index.html` — expose/render verification source/result
  honestly without changing auth/CSP.
- `tests/` — new gate unit/integration tests plus policy, store, evidence and documentation updates.
- `docs/usage.md`, `docs/architecture.md`, `docs/api.md`, `docs/operations.md`,
  `docs/e2e-flow.md`, `README.md`, `AGENTS.md` — document the gate and update the live
  status/gaps wording where it says verification is manual.

## Code Style

Use typed stdlib helpers with narrow seams and explicit outcomes; never let prose decide a PASS:

```python
def classify_host_result(returncode: int, before: str, after: str, baseline: str) -> str:
    if not baseline or before != baseline or after != baseline:
        return "BLOCKED"
    return "PASS" if returncode == 0 else "FAIL"
```

Keep existing `dataclass`/plain-function style, no third-party imports, and sanitize output
through the shared text utilities before writing events/reports.

## Testing Strategy

- Pure unit tests for PASS (exit 0, matching before/after fingerprints), FAIL (non-zero), and
  every BLOCKED case (empty command, `test_discovery=2`, missing baseline, mismatch before,
  changed after, timeout, launch error), including sanitized/capped output and exact result
  metadata.
- Watcher integration with fake T3/reviewer and real temp repo commands: ACCEPT → host PASS →
  release; FAIL → dev-bounce with findings until budget exhausted → blocked; BLOCKED → blocked
  with report/evidence and no release; no review means no gate PASS.
- Invalidation tests: rework or new reviewer start clears stale host result; stale manual PASS
  or mismatched baseline makes auto-merge ineligible with the exact reason.
- Store/CLI/evidence/report/API tests: additive fields, migration of an old DB, manual source vs
  host source, manifest/report separation, `GET /api/tickets` backward compatibility, security
  headers/token rules untouched.
- Update existing policy/release expectations; run full `make check`; docs tests and optional
  browser smoke remain green.

## Boundaries

- **Always:** keep the reviewer verdict and host verification result separate; record host
  provenance and tree baseline; strip control/ANSI and cap logs; run hermetic tests; keep
  `make check` green; document behavior and limits in the same change.
- **Ask first:** adding a new config key or ticket field beyond the additive result metadata;
  changing existing release eligibility for non-auto-merge tickets; changing auto-merge policy
  to accept manual results; touching board UI beyond provenance/status rendering.
- **Never:** let the watcher or CLI fabricate `PASS`; treat `BLOCKED`/`FAIL` as pass; run an
  agent-discovered command as verification proof; release on FAIL/BLOCKED; auto-merge high risk
  or protected paths; push base; deploy; write T3's database; add a dependency; weaken existing
  security/approval/eval/isolation gates.

## Success Criteria

1. With verification enabled, an ACCEPTed ticket runs one host verification pass on the exact
   reviewed tree before release; PASS is recorded only for repo-owned command exit 0 with
   matching before/after fingerprints.
2. Non-zero exit records `FAIL`; missing/auto-discovered command, missing baseline, tree
   change, timeout or launch error records `BLOCKED`; neither `FAIL` nor `BLOCKED` reaches
   release/auto-merge or is ever converted to `PASS`.
3. FAIL bounces to dev with findings within `retry.maxTestAttempts` then blocks; BLOCKED blocks
   with report/evidence; a PASS is anchored to baseline/source/timestamp and invalidated by
   rework.
4. Auto-merge demands host-source PASS anchored to the reviewer baseline; a manual CLI PASS is
   refused with a readable reason; existing risk/trust/eval/isolation/reviewer gates remain
   enforced.
5. Evidence manifest, report, API and docs show host verification provenance and honest
   `PASS|FAIL|BLOCKED` state separately from reviewer `ACCEPT`; old tickets remain readable.
6. `make check` (including new tests and docs tests) is green; manual CLI, existing state
   machine, token/CSP rules and browser smoke behavior are preserved.

## Out of Scope (Deferred)

- Separate per-project/ticket `verify_cmd` configuration or multiple verification suites; V1
  reuses repo-owned `test_cmd` (assumption 1) and records this as a future delta if needed.
- Running eval fixtures automatically as part of the verification gate; eval execution remains
  its own T-0012/eval workstream.
- GitHub merge polling/post-merge CI, deployment/rollback, durable worker concurrency, metrics/
  SLO/alerts, Backlog filtering and full UI E2E (`github-merge`, `prod-release`, `durable-worker`,
  `evidence-observability`, `ui-queue`, `ui-e2e` modules).
- Removing the manual CLI or auto-rewriting legacy tickets; they remain explicit manual/legacy
  reads until refreshed by a real run.

## Open Questions

1. **Verification command source:** Is reusing repo-owned `test_cmd` acceptable for V1 (assumed),
   or must V1 introduce a distinct `verify_cmd` config/field before implementation?
2. **Auto-merge and manual results:** Should a manual CLI `PASS` remain permanently ineligible
   for auto-merge (assumed), or may the owner explicitly override it with an audit event?
3. **FAIL bounce:** Should verification `FAIL` reuse `retry.maxTestAttempts` and return to dev
   (assumed), or block immediately for every failure?
4. **Board visibility:** Is exposing source/provenance in reports/API enough for V1, or should the
   card also show a dedicated host-verification badge in this change?

Approve this spec or answer the open questions above; planning and implementation start only
after approval.


## As-built notes (2026-12-24)

- `tickets/verify_gate.py` runs the repo-owned `test_cmd` after reviewer `ACCEPT` and before
  release, checks the tree fingerprint before/after (including `git diff --binary HEAD` so content
  edits to dirty files move it), and returns PASS/FAIL/BLOCKED with sanitized, bounded output.
- Additive ticket columns record result detail/source/baseline/at/command/exit/duration/output,
  plus `verify_gate_attempts` for the dedicated host-FAIL budget (`retry.maxTestAttempts`). The
  counter survives test/thread resets and resets on host PASS or return to backlog/ready.
  `TicketStore.record_host_verification()` is host-only and validates an accepted reviewer, run
  anchor, matching baseline, repo-owned non-empty command, actual exit/duration and PASS/FAIL exit
  semantics; `set_verification_result()` remains manual. New reviewer starts, `clear_verifier`,
  claims and moves back to backlog/ready/in-progress/testing clear stale state.
- `project_fingerprint()` hashes HEAD, status, tracked diff and untracked file content; any git or
  read failure returns empty and fails closed. `verification.enabled=false` refuses auto-merge even
  with a stale host PASS.
- `watcher.host_verification_gate()` records the outcome; PASS releases, FAIL bounces findings
  within `retry.maxTestAttempts` then blocks, BLOCKED blocks with report/evidence. An already
  recorded host PASS is reused only while the tree still matches; manual CLI PASS never satisfies
  auto-merge.
- `auto_merge_decision()` requires source `host` and result baseline equal to reviewer baseline;
  evidence manifest/report/API/board expose provenance separately from reviewer verdict while
  keeping internal baseline/output fields out of the list API.
- Assumptions were approved in full (reuse `test_cmd`, host-only auto-merge PASS, FAIL bounce,
  API/report/board visibility); no new config keys or dependencies were added.
