# Report-outcome cleanup: research

Question: what is the smallest correct cleanup for the remaining report-outcome findings, and is
there a fourth correctness defect in the same path?

The findings below use the shipped code at `0842577` and the cleanup delta already applied on top.
Primary sources are this repository, the installed `t3` CLI, and T3's read-only SQLite projection.

## 1. Two dev-thread capture paths

`watcher.sync_threads()` used to call `thread_show()` and `outcomes_from_thread()` directly
(`watcher.py:161-170` before the cleanup). Backfill called
`tickets/outcomes.py:capture_thread_outcomes()` (`tickets/cli.py:284-290`). The two paths had
different rules: only the CLI path recorded the 100-message warning, and only the watcher recorded
an empty-read event.

The cleanup keeps one owner: `capture_thread_outcomes()` now reads the thread, raises
`OutcomeCaptureError` for invalid JSON, a non-object, no messages or no assistant outcome, records
the cap warning, and writes the rows (`tickets/outcomes.py:50-87`). `watcher.py:162` calls that
function and maps failure to one idempotent `dev-outcome-error` event (`watcher.py:164-169`).
Backfill already used the same function, so both callers now share the error and recording order.

The cap warning is deduplicated by `TicketStore.record_event_once()` (`tickets/store.py:919-928`),
and the report reader still keeps the explicit omission marker (`tickets/store.py:872-900`).

## 2. Deliverables were projected three times

The HTML section, the Markdown report and the PR body each parsed `branch`, `pr_url`, `commit_sha`,
`changed_files` and `change_recorded` (`tickets/store.py` before the cleanup). The two empty-state
sentences were duplicated with slightly different formatting.

`TicketStore.deliverable_view()` is now the single projection (`tickets/store.py:1038-1062`). It
returns the branch, link, commit, files, stat, the `recorded` flag and one `empty` sentence.
`report_facts()` uses it (`:1078`), the HTML section uses it (`:1159-1160`), Markdown uses it
(`:1213`), and `write_pr_body()` uses it (`:581`). The renderers still format differently — HTML,
Markdown and PR text are different output formats — but they no longer re-parse or re-word the same
facts.

## 3. The T3 100-message limit

`t3 thread show --help` (installed `0.1.9`) documents `--messages` as “How many of the latest
messages to print”; there is no `--all`/`--since` flag. The code fixes the request at
`MAX_MESSAGES = 100` (`tickets/outcomes.py:15,62`). A read of exactly 100 messages records
`dev-outcome-truncated` once (`:79-83`); the tests cover that path
(`tests/test_outcomes.py:80-91`).

T3's projection database does contain older messages:
`orchestration_v2_projection_messages` has `message_id`, `thread_id`, `run_id`, `role`, `created_at`
and `payload_json` (`~/.t3/userdata/statev2.sqlite`, schema queried read-only with
`pragma table_info`). Reading it would solve the cap but would make the report depend on T3's
internal schema, contrary to the spec's assumption that `t3 thread show` remains the source
(`spec/SPEC-report-outcome.md`, Assumptions 2). That is a separate decision; the cleanup keeps the
warning instead of silently claiming completeness.

## 4. Fourth defect: no output still advanced to testing

Before the cleanup, a completed thread whose full read returned no messages recorded
`dev-outcome-error` and then continued to `store.move(..., "testing")` (`watcher.py` before the
change). That contradicts AGENTS.md invariant 5 (“Test stage decides from exit codes… No output, no
advance”) and the report-outcome assumption that a read failure is not an empty outcome.

`capture_thread_outcomes()` now raises for an empty message list and for a message list with no
assistant outcome (`tickets/outcomes.py:76-86`). The watcher records the error and continues the
loop without moving the ticket (`watcher.py:164-169`). Tests:
`tests/test_flow.py:268-280` and `tests/test_outcomes.py:68-78`. The failure is bounded by
`retry.maxThreadAttempts` and ends in `blocked`; a completed thread with a real assistant outcome
still advances (`tests/test_flow.py:286-299`).

## Recommendation

1. Keep `capture_thread_outcomes()` as the only reader used by the watcher and by backfill.
2. Keep `deliverable_view()` as the only parser/wording owner; renderers may format but not re-parse.
3. Keep the 100-message cap explicit in the report; do not read `statev2.sqlite` without a separate
   spec because it is an internal projection.
4. Keep the no-output gate: capture failure means “not testing”, never “empty result”.
5. Gate with `make check`, then backfill T-0001/T-0002 and run the browser smoke at 390/768/1440.

## Residual

The cap remains a source limit, not a hidden fact: the report says how many later runs were omitted
and the event log records a capped read. Removing that limit requires a separate decision to depend
on T3's internal SQLite projection.
