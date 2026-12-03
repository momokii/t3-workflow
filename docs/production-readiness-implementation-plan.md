# Production-readiness implementation plan

Source research: `docs/production-readiness-research.md`. This plan implements the material
recommendations from that note. It is scoped to a single-user tailnet board; it does not pretend to
turn the board into a multi-tenant hosted service.

> **Status.** Tasks 1–6 have landed on `hardening/production-readiness`; what remains is the
> controller-only release step. "Deferred with rulings" is still the record of what is deliberately not
> being done, and findings this work closed are marked resolved in the source research note. The
> public history rewrite was executed by the owner on 2026-12-03 and is kept there as a record, not as
> pending work; it was never an implementer action. See [public-release.md](public-release.md#execution-record).

## Global constraints

- Python 3.12, standard library only; no new runtime Python dependencies.
- No CDN and no frontend build step. The only browser dependency remains the vendored Cytoscape.js.
- Every response keeps the existing security headers and the nonce CSP contract.
- `~/brain` stays read-only. Never add a board-side Markdown/wikilink parser.
- Board binds the Tailscale interface, never `0.0.0.0`.
- Timestamps written to the database/API stay UTC; timezone remains display-only.
- `make check` must be green before each commit; tests stay hermetic (temp DBs, fake CLIs).
- Documentation is English. Conventional commits, one logical change per commit.
- No destructive git operation (history rewrite/force-push) is performed by an implementer; that is a
  controller-only release step with a backup and explicit owner authorization.
- Conditional/P3 items are recorded as rulings in the SDD ledger, not silently dropped. This plan
  implements the material P0–P2 work; see “Deferred with rulings” below.

## Test seams

- Backup: `tickets.backup.backup_snapshot()` plus the `tickets/cli.py backup` command.
- Board: HTTP endpoints (`/api/watcher/run`, `/metrics`, `/healthz`, page CSP) through `BoardApiTests`.
- Test discovery: watcher functions currently tested in `tests/test_flow.py`; no new workflow state is
  introduced in this plan.
- Documentation: `tests/test_docs.py` for release files and links.

## Task 1: Release metadata and security policy

**Files:** `LICENSE` (new), `SECURITY.md` (new), `README.md`.

- Add the MIT license text, copyright “2026 Kelana Chandra Helyandika” (the repository's git identity).
- Add `SECURITY.md`: supported versions, private reporting through GitHub Security Advisories
  (`https://github.com/momokii/t3-workflow/security/advisories/new`), scope, out-of-scope trust
  assumptions, and a best-effort response note. Do not add a personal email address.
- Add a `## License` section to `README.md` linking `LICENSE`, and link `SECURITY.md` in the docs
  table. Add the research note to the docs table if it is not already there.
- Add `tests/test_docs.py` checks that `LICENSE` contains the MIT permission text, `SECURITY.md`
  contains the private-advisory link, and README links both.
- Run `python3 -m unittest tests.test_docs -v` and `make check`; commit
  `docs: add MIT license and security policy`.

**Acceptance:** a reader can tell the license and how to report a vulnerability without leaving the
repository.

## Task 2: Durable backups (attachments, audit, off-host, restore test)

**Files:** `tickets/backup.py` (new), `tickets/cli.py`, `tests/test_backup.py`,
`docs/operations.md`, `README.md`.

- Add `tickets/backup.py` with one seam:
  `backup_snapshot(store, out_dir, *, reports_dir, attachments_dir, audit_path, keep=7, offsite=None)`.
  It keeps the existing flat snapshot names and adds:
  - `tickets-<stamp>.sqlite` (existing `TicketStore.backup`),
  - `reports-<stamp>/`,
  - `attachments-<stamp>/`,
  - `audit-<stamp>.jsonl`.
- Copy only paths that exist. Prune each family independently to `keep` snapshots, never deleting the
  snapshot just written or unrelated files.
- `--offsite PATH` copies the just-written snapshot files/directories to a second directory. It is a
  copy, not a move; failure is a hard error.
- CLI defaults: reports from `T3_REPORTS_DIR`, attachments from `T3_ATTACHMENTS_DIR`, audit from
  `T3_AUDIT_PATH`, all matching the existing state layout.
- Tests (TDD, seam above):
  - snapshot contains DB + report + attachment + audit, with bytes intact;
  - `--offsite` copy exists and is independent;
  - restore round-trip into a fresh temp state: open the restored DB, read the ticket's attachment
    path, and confirm the restored attachment file exists;
  - retention prunes only old snapshots of the same families.
- Update `docs/operations.md` backup/restore commands and the README data table. The restore procedure
  still stops writers first; document that attachments and audit are now part of the snapshot.
- Run `python3 -m unittest tests.test_backup -v` and `make check`; commit
  `feat(backup): include attachments and audit in snapshots`.

**Acceptance:** a restore from one snapshot brings back the database, reports, attachments and audit
evidence, and an off-host copy can be made without a second tool.

## Task 3: Bound request bodies and serialize watcher runs

**Files:** `board/server.py`, `tests/test_board.py`.

- Add `Handler.timeout = 30` (socket read/write timeout) and `max_json_bytes = 1_000_000`.
- `_payload()` must:
  - reject a missing/negative/non-integer `Content-Length` with `400`,
  - reject a body larger than `max_json_bytes` with `413` without reading it,
  - catch invalid JSON and UTF-8 decoding with `400`,
  - keep the current empty-body behavior (`{}`) for routes that allow it.
- Add `Handler.watcher_lock = threading.Lock()`. In `POST /api/watcher/run`, after auth and rate limit,
  try a non-blocking acquire; return `409` with a clear error if a run is already active. Release in
  `finally` around the subprocess.
- Tests: oversized JSON returns `413`; manual lock acquisition returns `409`; a normal answer route
  still works after the lock is released. Do not run the real watcher.
- Run `python3 -m unittest tests.test_board -v` and `make check`; commit
  `fix(board): bound request bodies and serialize watcher runs`.

**Acceptance:** a single token holder cannot start overlapping watcher processes, and a large JSON
body is rejected before allocation.

## Task 4: Health and metrics

**Files:** `board/server.py`, `tests/test_board.py`, `README.md`, `docs/operations.md`.

- Extend `GET /healthz` JSON with `heartbeat_age_seconds`, `pending_approvals`, and
  `last_backup_age_seconds` (or `null` when no backup exists). Do not expose paths or ticket prose.
- Add `GET /metrics` returning Prometheus text (`text/plain; version=0.0.4`) with:
  - `t3_board_tickets{status="..."} <n>`,
  - `t3_board_heartbeat_age_seconds`,
  - `t3_board_pending_approvals`,
  - `t3_board_last_backup_age_seconds` (omit if no backup),
  - `t3_board_uptime_seconds`.
- The route is a GET and follows the existing tailnet-readable GET policy; it exposes only aggregate
  numbers. Add `Cache-Control: no-store` via `_send`.
- Tests: `/healthz` has the new keys and no paths; `/metrics` parses with simple line assertions;
  stale/missing heartbeat and no-backup cases are covered.
- Update README known limitation #8 and the operations runbook with the endpoint and a sample query.
- Run `python3 -m unittest tests.test_board -v` and `make check`; commit
  `feat(board): expose health ages and Prometheus metrics`.

**Acceptance:** an operator can alert on watcher heartbeat age and backup age without a new service.

## Task 5: CI least privilege and documentation accuracy

**Files:** `.github/workflows/check.yml`, `docs/security.md`,
`docs/verification-assumptions.md`, `docs/api.md`, `docs/public-release.md` (new),
`docs/production-readiness-research.md`, `docs/production-readiness-implementation-plan.md`, `README.md`.

- `check.yml`: add `permissions: contents: read` and `timeout-minutes: 15`. Keep the existing
  `make check`; do not add a Node/Playwright dependency in this task (see deferred ruling).
- Fix `docs/security.md` residual item 7: images use the in-app dialog; PDFs use a tab.
- Fix `docs/verification-assumptions.md` §3.1: replace the “not implemented” paragraph with the
  current enforced behavior (`watcher.py` run-id/run-count checks, `tests/test_verify.py`). Do not
  rewrite the whole research note.
- Fix `docs/api.md` body-handling notes: 1 MB JSON cap/`413`, missing/negative/non-integer
  `Content-Length`/`400`, and the watcher `409` when a run is already active. Task 3 deliberately
  left this to the docs task.
- Add `docs/public-release.md`: a safe, reversible-by-backup runbook for license, history rewrite,
  tags and T3 checkpoint refs. It must say the force-push is destructive and requires explicit owner
  approval; it must not be executed by CI or an implementer.
- Commit `docs/production-readiness-research.md` and `docs/production-readiness-implementation-plan.md`
  (both are currently untracked controller artifacts), add both to the README docs table, and correct
  the research note's §3.1 sentence that says the repository has no license now that Task 1 added MIT.
- Add the new docs to the README table and keep `tests/test_docs.py` link checks green. Add a
  `test_docs.py` assertion that the research/plan files are tracked-able and that the research note
  says the license is now present.
- Run `python3 -m unittest tests.test_docs -v` and `make check`; commit
  `docs: harden CI and record public release procedure`.

**Acceptance:** CI cannot write to the repository by default, the two stale statements match the code,
and the history procedure is documented without being silently executed.

## Task 6: Strict style CSP (remove the style `unsafe-inline` exception)

**Files:** `board/static/index.html`, `board/server.py`, `tests/test_board.py`.

- Move the four inline `style=` attributes to named CSS classes (including the approval-count chip
  generated in JS), preserving the current visual result.
- In `_page`, add the response nonce to the `<style>` tag (and keep it on every `<script>`).
- Change `_security_headers` to `style-src 'self' 'nonce-…'`; remove `'unsafe-inline'` for styles.
- Tests: page CSP has no `unsafe-inline` in either `script-src` or `style-src`; every `<style>` and
  `<script>` carries the nonce; existing page markers remain.
- Run `python3 -m unittest tests.test_board -v`, `make check`, and a manual browser smoke (board,
  report dialog, attachment dialog, 390/1440 widths) before committing.
- Commit `feat(security): remove inline style exception from CSP`.

**Acceptance:** the page renders identically under `style-src 'self' 'nonce-…'`, with no console CSP
errors.

## Deferred with rulings

These are intentional, recorded decisions rather than silent omissions:

- **History rewrite/force-push — executed by the owner (2026-12-03), kept as a record.** The procedure
  is `docs/public-release.md`; the rewrite ran on the owner's explicit authorization, outside the
  implementer loop, so this bullet is history rather than a pending action. `origin` serves `b51c76f`
  for `main` and `hardening/production-readiness`, both tags were rewritten, a fresh public clone
  prints nothing for `git log -- HANDOFF.md REVIEW.md`, and the local T3 checkpoint refs keep the old
  objects by the runbook's preferred option. Evidence and the "what this does not recall" caveat are in
  [public-release.md](public-release.md#execution-record) and the research note §3.2. The repository is
  already public; this was a follow-up operation, never a code change.
- **Browser E2E in CI.** The runtime contract is stdlib-only and the vendored-browser constraint is
  explicit; adding Playwright/npm would be a new test stack. The existing browser smoke is run
  manually after UI changes. If the owner wants CI browser coverage, it is a separate, opt-in test
  job with a pinned Node stack.
- **Automatic test-discovery approval.** A real approval gate needs a new ticket state/UI; a config
  flag alone would be security theater. The current single-user/trusted-repo trust boundary remains
  documented in `docs/security.md`. Do not share the board or run untrusted projects.
- **PDF modal, monolithic-JS split, persistent rate limiter.** P3 polish; no correctness or security
  blocker for this deployment. The PDF tab is a deliberate safe-content choice.

## Final verification

- `make check` from the branch and a fresh clone.
- Focused tests for every task plus the full suite.
- Browser smoke at 390/768/1440 for board, Second Brain, report, attachment preview.
- Verify the CSP header, `/metrics`, `/healthz`, oversized-body `413`, watcher `409`, backup contents,
  restore round-trip, and both `401` routes.
- Review the whole branch, then commit/push only after all checks pass.
