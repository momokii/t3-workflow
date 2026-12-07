# Spec Delta: Report Outcome Cleanup

Status: implemented (2026-12-07; verified with the suite, backfill and browser smoke)

## Objective

Remove the two remaining structural findings from the shipped report-outcome change without
changing the report's contract:

1. dev-thread capture exists twice — `watcher.py` reads the thread itself, while backfill uses
   `capture_thread_outcomes()`;
2. the Deliverables projection is built three times — the HTML section, the Markdown report and the
   PR body each parse the same ticket fields and own their own empty-state wording.

The thread-message cap stays visible as evidence, not as an unstated truncation.

## Current Behavior

- `watcher.sync_threads()` calls `thread_show(..., messages=MAX_MESSAGES)`, parses with
  `outcomes_from_thread()`, records `dev-outcome-error` for an empty read and records
  `dev-outcome-truncated` at the cap.
- `tickets/cli.py backfill` calls `capture_thread_outcomes()`, which does its own read, cap warning
  and recording; the two paths can diverge.
- `_deliverable_section()` (HTML), `report()` (Markdown) and `write_pr_body()` (PR body) each parse
  `branch`, `pr_url`, `commit_sha`, `changed_files` and `change_recorded`; the two empty-state
  sentences are duplicated.
- T3's `thread show` CLI exposes `--messages`; the report keeps the last 100 messages and records
  `dev-outcome-truncated` when the read hits that cap.

## New Behavior

1. **One capture path.** `watcher.sync_threads()` calls `capture_thread_outcomes()` with the same
   runner. That function owns the read, cap warning, empty-read error and `record_dev_outcomes()`.
   `watcher` maps `OutcomeCaptureError` to one idempotent `dev-outcome-error` event, keeps the
   ticket `in-progress`, and bounds the retry with `retry.maxThreadAttempts` before blocking.
2. **One Deliverables projection.** `TicketStore.deliverable_view(ticket)` returns branch, link,
   commit, files, stat, `change_recorded` and the single empty-state sentence. The HTML section, the
   Markdown report and `write_pr_body()` render that projection; they do not re-parse it.
3. **Cap evidence stays explicit.** The 100-message cap remains documented; a capped read records
   `dev-outcome-truncated` once. Empty reads fail as `OutcomeCaptureError` rather than silently
   returning stale rows.
4. No report section name, URL, schema, API field or dependency changes.

## Commands

```bash
make check
python3 tickets/cli.py backfill T-0001 T-0002
T3_BASE_URL=http://100.124.184.116:8787 T3_REPORT_TICKET=T-0001 \
  NODE_PATH=/home/kelanach/.hermes/hermes-agent/node_modules \
  node tests/browser/smoke.js
```

## Testing Strategy

- Unit tests in `tests/test_outcomes.py` for a successful capture, empty read and cap warning.
- Flow tests in `tests/test_flow.py` proving watcher capture, one error event and one cap event.
- Board/release tests proving the same Deliverables facts and empty states in HTML, Markdown and
  the PR body, including the clean-release “No files changed” sentence.
- `make check` remains the gate; the browser smoke proves the report page at 390/768/1440.

## Boundaries

- Always: run `make check`; keep tests hermetic; preserve report escaping and empty states.
- Ask first: any schema change, new dependency, report-format change or new T3 query path.
- Never: write to T3's database, remove the 100-message warning, or claim older runs were captured
  when the CLI could not return them.

## Out of Scope (Deferred)

- Reading older T3 messages directly from `statev2.sqlite`; it would add an internal-schema dependency
  and needs a separate decision.
- Browser end-to-end tests in CI.
- A general report renderer rewrite.

## Open Questions

- None for this delta. An empty completed thread is treated as a capture error; the report still
  writes its stored facts and the CLI exits 1, matching the existing deleted-thread policy.
