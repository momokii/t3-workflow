# Code-review remediation plan

Source reviews: Standards axis and Spec axis over `df9d92a..035fb59`. This plan closes the actionable
findings and records rulings for historical/process/conditional findings that cannot be fixed without
a destructive history rewrite or a new product state.

Base: `035fb59` on `hardening/production-readiness`. Worktree:
`/home/kelanach/Public/main-linux-kelanach/code-berkah-titipan-tuhan/code/personal_prjct/t3-workflow-hardening`.

## Global constraints

- Python 3.12 standard library only; no new runtime dependencies; no frontend build step.
- Preserve the board's existing security headers, nonce CSP, Tailscale binding and token rules.
- Tests hermetic; no live state writes; `make check` green before every commit.
- Documentation English; conventional commits; one logical change per commit.
- Do not rewrite history, force-push, merge to `main`, or publish.
- Every review finding is either fixed here or explicitly ruled in the ledger. No silent drops.
- Run focused tests during work and the full suite before commit.

## Rulings carried into this plan

- **Historical commit atomicity/docs-in-same-commit findings are accepted, not rewritten.** The branch
  was already pushed; fixing commit boundaries would need a destructive rewrite. The owner authorized
  one public history rewrite on 2026-12-03, but it removed `HANDOFF.md`/`REVIEW.md` only — it did not
  re-split commit boundaries — so that reconstruction is still out of scope. Current `docs/api.md` is
  complete; the historical fact stays in the ledger.
- **Missing `Content-Length` remains a `400`; `Content-Length: 0` remains `{}`.** The plan contained
  both “reject a missing Content-Length” and “keep empty-body behaviour”; the security rule wins, no
  in-repo client depends on the missing header, and the docs state it. Cost if wrong: a hypothetical
  client that sends no length must add one.
- **Offsite snapshots are intentionally pruned to the same retention.** The offsite directory is a
  backup destination, not an unmanaged archive; the current snapshot is protected and unrelated files
  are untouched. Document and test it. Cost if wrong: an operator who wants an eternal archive must use
  a separate archive path.
- **CSP hash, report nonce, explicit blank-path rejection, unified health payload, and the stricter
  restore are accepted as necessary security/correctness work even though the task text did not name
  them.** Each has a test and an owning doc.
- **Conditional/P3 deferrals remain as previously ruled:** browser E2E in CI, automatic discovery
  approval, PDF modal, JS split, persistent rate limiter. The history force-push is no longer deferred:
  the owner executed it on 2026-12-03 (`docs/public-release.md#execution-record`, research §3.2) and it
  is recorded, not pending.

## Task 1: Close API/documentation contract gaps

**Files:** `docs/api.md`, `docs/verification-assumptions.md`, `tests/test_docs.py`,
`docs/code-review-remediation-plan.md`.

- `docs/api.md`:
  - document `POST /healthz` as the tokenless legacy alias that returns the same payload as GET;
  - document `/metrics` content type exactly as `text/plain; version=0.0.4; charset=utf-8`;
  - ensure the body cap (`1 000 000` bytes / `413`), `Content-Length: 0 → {}`, missing/negative/
    non-integer `Content-Length → 400`, and watcher `409` remain accurate.
- `docs/verification-assumptions.md` §3.1/row 8: remove the remaining “reads none / real gap” prose
  that contradicts the implemented run-id comparison; keep the measurement history and point to the
  implemented check.
- `tests/test_docs.py`: assert `POST /healthz`, the metrics charset, and the resolved run-id wording
  are present; keep the docs link check.
- Commit this plan file with the docs change.
- Tests: `python3 -m unittest tests.test_docs -v`, `make check`.
- Commit: `docs: close code-review API contract gaps`.

## Task 2: Make backup families data-driven and errors clean

**Files:** `tickets/backup.py`, `tickets/cli.py`, `tests/test_backup.py`, `docs/operations.md`.

- Refactor `tickets/backup.py` to one `(key, glob, is_directory)` table; derive the source keys and
  protect sets from it, so adding a family is one row. Preserve names, retention and all current tests.
- Wrap the CLI `backup` command so `OSError`/`ValueError`/unexpected backup errors print a concise
  `backup failed: …` line and exit non-zero; no traceback for expected failures.
- Make offsite retention explicit: test that an old offsite family is pruned while the just-written
  snapshot, unrelated files and the primary snapshot are protected; document that `--offsite` shares
  the retention policy.
- Remove the test assertion that expects a raw `Traceback`; assert the clean error instead.
- Tests: focused backup tests, then `make check`.
- Commit: `refactor(backup): make snapshot families data-driven and errors clean`.

## Task 3: Test hygiene and a real browser-smoke artifact

**Files:** `tests/test_board.py`, `tests/test_docs.py`,
`tests/browser/smoke.js` (new), `docs/browser-smoke.md` (new), `README.md`.

- `tests/test_board.py`: restore `T3_BACKUPS_DIR` in `setUp`/cleanup so it cannot leak into later
  tests. Replace the brittle “exact count of class strings” assertion with behavior/source assertions
  that do not change on an unrelated CSS edit.
- `tests/test_docs.py`: assert the research/plan files are tracked with
  `git ls-files --error-unmatch` (skip with a clear reason only when git is unavailable), not just
  `is_file()`.
- Add a committed optional browser smoke artifact (`tests/browser/smoke.js`) that accepts a base URL
  from an environment variable, exercises board, report, Second Brain graph/note and 390/768/1440
  widths, and fails on CSP/console errors. Add `docs/browser-smoke.md` with the exact command and
  prerequisites; do not add it to CI or to runtime dependencies.
- Tests: focused `tests.test_board`, `tests.test_docs`, `make check`; do not require Node for the Python
  suite.
- Commit: `test: make board tests hermetic and add browser smoke artifact`.

## Task 4: Pin CI actions and add bounded audit rotation

**Files:** `.github/workflows/check.yml`, `scripts/rotate_audit.py` (new),
`tests/test_rotate_audit.py` (new), `docs/operations.md`, `docs/security.md`.

- Pin `actions/checkout` and `actions/setup-python` to exact commit SHAs, with the version in a
  comment. Keep `permissions: contents: read`, `timeout-minutes: 15`, and `make check`.
- Add `scripts/rotate_audit.py`: stdlib-only, rotate
  `~/.local/state/t3-bridge/audit.jsonl` when it exceeds a byte threshold (default 10 MiB), keep a
  default 7 rotated files, support `--path`, `--max-bytes`, `--keep`, `--dry-run`; atomic rename;
  never delete unrotated data; exit non-zero on errors. Add a hermetic test with temp files.
- Document the rotation command and the fact that the bridge keeps appending; do not wire a timer.
- Document the host-wide impact of `test_cmd` and the optional `systemd-run --scope` resource limits
  (`MemoryMax`, `CPUQuota`) in `docs/security.md`; no code change.
- Tests: rotation tests, `tests.test_docs`, `make check`.
- Commit: `chore(ci): pin actions and add bounded audit rotation`.

## Task 5: De-duplicate health/metrics and clarify the nonce helper

**Files:** `board/server.py`, `tests/test_board.py`.

- Extract one aggregate snapshot helper (`status`, `tickets`, `summary`, heartbeat age, pending
  approvals, backup age) used by both `health_payload` and `metrics_text`, so the endpoint pair cannot
  drift. Keep the exact JSON/Prometheus shapes and privacy properties.
- Rename/refactor `_with_nonce` into explicit nonce creation + HTML tagging so the mutation of
  `self._csp_nonce` is intentional and documented; avoid double-tagging a tag that already has a
  nonce. Keep the current page/guide/report behavior.
- Tests: health/metrics parity, nonce tags, existing full suite; `make check`.
- Commit: `refactor(board): share health aggregates and clarify HTML nonce tagging`.

## Verification

- `make check` on the branch and from a fresh clone.
- Focused tests per task, plus `tests/test_docs`, `tests/test_backup`, `tests/test_board`.
- Browser smoke artifact at 390/768/1440 against a temp board; no CSP/console errors.
- Confirm clean tree, no live-state writes, and all review findings either fixed or ledger-ruled.

## Verification evidence and rulings

Measured on this worktree (`9d5d11c` plus this commit) at the end of the batch:

| Check | Command | Output |
|---|---|---|
| Focused | `python3 -m unittest tests.test_docs` | `Ran 20 tests … OK` |
| Focused | `python3 -m unittest tests.test_board` | `Ran 109 tests in … OK` |
| Full suite | `make check` | `Ran 313 tests in … OK (skipped=2)`; bridge `Ran 27 tests in … OK` |
| Fresh clone | `git clone` of `9d5d11c`, `git apply` this commit's diff, `make check` in the clone | `Ran 313 tests … OK (skipped=2)`; bridge `Ran 27 tests … OK` |
| Browser smoke | `T3_BASE_URL=http://127.0.0.1:8799 T3_CHROME=/home/kelanach/.cache/puppeteer/chrome/linux-157.0.8103.78/chrome-linux64/chrome NODE_PATH=… node tests/browser/smoke.js`, board started from this worktree on a temporary state, report and vault | `OK: 9 checks passed.` at 390, 768 and 1440 px; `board` 7 columns / 2 cards, `report` 959 characters and 5 dialog tabs, `brain` note dialog and graph |

The suite numbered 311 tests at `9d5d11c`; the two guards this commit adds (nonce reset, duplicate
section heading) bring it to 313. The smoke run is against a board this worktree serves, so the CSP
nonce reset is exercised by a real browser: no console error, page error or `securitypolicyviolation`
was reported at any of the three widths.

Rulings that stay accepted rather than fixed:

- **Stamp knowledge stays as it is.** `tickets/backup.py` reads a snapshot stamp from the filename in
  three short read-only expressions; a stamp type would add an abstraction with one consumer. It is
  covered by `tests/test_backup.py` and documented in `docs/operations.md`.
- **Historical commits are not re-split.** `docs/api.md` was completed in a later commit than the code it
  describes, and the branch is already pushed; correcting commit boundaries would need a destructive
  rewrite. The owner did authorize the public history rewrite on 2026-12-03, but it removed the two
  private files and left the commit boundaries as they were, so this ruling stands.
  `docs/public-release.md` records that run and keeps the procedure owner-gated, and the current
  documentation is complete and guarded by `tests/test_docs.py`.
- **Conditional/P3 items remain deferred.** Browser E2E in CI, automatic-discovery approval, the PDF
  modal, the JS split and a persistent rate limiter each need new product state, a dependency or a wider
  deployment change; they are listed under *Deferred, unchanged* below and none is required for the
  findings closed here.

## Deferred, unchanged

**Executed, kept here as a record:** the history rewrite/force-push (owner-authorized, 2026-12-03; see
`docs/public-release.md#execution-record`). **Deferred, unchanged:** browser CI execution, automatic
discovery approval, PDF modal, JS split, persistent rate limiter — each is P3 or needs new product
state/dependencies.
