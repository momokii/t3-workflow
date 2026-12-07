# Spec Delta: Ticket report outcome and deliverables — V1

Status: implemented (2026-12-06). This is a delta spec against `docs/report-structure.md`; it does not replace the
existing report contract. No code is changed until this spec is approved.

## Objective

A completed ticket must answer three questions in its report, not only prove that tests passed:

1. **What did the agent conclude or deliver?** The final answer from the ticket's own T3 thread,
   including recommendations for research tickets, verbatim and labelled as agent prose.
2. **Where is the work?** The ticket branch, a working compare/PR link, and the files changed by the
   release commit (including research documents).
3. **What is the independent evidence?** The existing host test proof and independent-review verdict,
   kept separate from the agent's claims.

This addresses the measured T-0001/T-0002 gap: both branches contain substantive research and fixes,
both database rows have `branch` and `pr_url`, and both T3 threads have final assistant messages with
recommendations, but their reports show only ticket facts, a release note, and test output.

Post-implementation cleanup: `spec/SPEC-report-outcome-cleanup.md` (single capture path,
shared Deliverables projection, no-output gate).

## Assumptions

1. A dev thread can have several runs. The report must preserve the **final assistant message of
   each dev run**, not only the last run: T-0001's research conclusion is in run 1 while run 6 contains
   review fixes. Reviewer and user messages are excluded.
2. The T3 CLI `thread show --json --messages …` remains the source; no new T3 API or dependency.
3. Changed files are derived from git at release time (`git diff --stat` and
   `git diff --name-status` against the release base), not guessed from prose.
4. The existing `branch` and `pr_url` columns are the canonical links; no new URL builder is needed
   for reports.
5. Historical done tickets can be regenerated from their still-existing T3 thread; if the thread is
   gone, the result section says so rather than inventing content.
6. Each run outcome is bounded (for example 16 KiB per run and 64 KiB total); the full thread remains
   in T3.

## Current Behavior (measured)

- `tickets/store.py` `report_facts()` includes status, project, model profile, priority, timestamps,
  thread and attachments; it does **not** include `branch` or `pr_url` (`tickets/store.py:819-836`).
- `report_sections()` has Summary, Test command, What was asked, Evidence, Independent review and
  History; there is no result/deliverables section (`tickets/store.py:930-995`).
- `watcher.sync_threads()` asks T3 for one message only to read the thread status
  (`watcher.py:147-166`); it never stores the final assistant text.
- `release()` commits and pushes, computes `pr_url`, and calls `write_pr_body()`
  (`watcher.py:541-555`), but the ticket report does not render the branch, PR URL or changed files.
- `write_pr_body()` includes the ticket body, branch, thread and test evidence; it does not include a
  compare URL or a changed-file list (`tickets/store.py:489-515`).
- T-0001 (`[v5] Features Research`, project `cve-injector`) and T-0002 (`boxbox-replay`) are `done`,
  have branches/PR URLs, and their branches contain `docs/research/V5_SCOPE.md` and
  `docs/V5_RESEARCH.md`/`V5_PLAN.md`/`V5_SECURITY_AUDIT.md` respectively. Their reports contain none
  of those paths.
- Both threads' final assistant messages contain the missing explanation/recommendations; the report
  shows only the reviewer's findings (a different artifact).

Root cause: the report models **host evidence**, not the agent's outcome. The final text and release
artifacts exist, but no stage stores them, and no section renders them.

## New Behavior

### Summary facts

Add, when present:

- **Branch** (monospace) and a clickable **Compare / PR** link from `pr_url`;
- **Changed files** count (for example `16 files, +792/−56`) with the complete list in Deliverables.

No dead link: if `pr_url` is empty, show the branch only and say no compare URL was recorded.

### Result section

Place after **What was asked** and before **Evidence**:

- Heading: **Result**.
- Lead: "The final answers from the ticket's dev thread, in run order. These are agent prose, not host
  proof."
- Body: every dev run's final assistant message, keyed and labelled by `runId` (or ordinal when the
  display needs it), escaped and rendered through the existing Markdown renderer. Preserve run order:
  the initial research conclusion first, the later review/fix turns after it. A reader must never lose
  run 1 because run 6 exists.
- Each run is truncated independently with a clear notice; the full text remains in the T3 thread.
- An explicit empty state when no dev outcome is available: "No dev-run outcome was captured for this
  ticket; open the thread or regenerate the report." Never fall back to reviewer findings or a
  different ticket.
- For research tickets, the original recommendation and later fixes both remain visible; the report
  does not parse or invent a separate recommendation list.

### Deliverables section

Place after **Result**, before **Evidence**:

- Branch name and compare/PR link (same values as Summary).
- Changed files from the release commit: status (`A/M/D/R`) and path, plus diffstat totals.
- Research/document paths are ordinary changed files; no special-casing.
- If the ticket released with no changes, state "No files changed; this ticket produced no release
  commit" rather than omitting the section.
- Never embed an unbounded full diff; the branch/compare link is the way to inspect it.

### Existing sections

Test command, What was asked, Evidence, Independent review and History keep their current content and
order semantics. The Independent review remains a separate section; it never substitutes for Result.

## Tech Stack

Python 3.12 standard library only; existing SQLite store and T3 CLI; no new Python or Node runtime
dependency. Board/HTML report uses the existing nonce CSP and Markdown renderer.

## Commands

```bash
make check
python3 -m unittest tests.test_flow tests.test_board tests.test_tickets -v
python3 tickets/cli.py report T-0001
node --check tests/browser/smoke.js
```

Browser E2E against a temp board: open T-0001/T-0002 reports, assert Result/Deliverables tabs and
that branch/compare links and research paths are present.

## Project Structure

```text
tickets/store.py          schema, report facts/sections, result and deliverables rendering
watcher.py                capture final run/message and release file list
board/static/index.html   report tabs (new Result/Deliverables order)
tests/                    store/report/watcher tests, browser smoke
docs/report-structure.md  owning contract updated after implementation
docs/report-outcome-research.md  source-backed diagnosis (this finding)
spec/SPEC-report-outcome.md      this delta spec
```

## Code Style

Render through the existing section builder; escape first; no raw HTML from agent prose. Example:

```python
sections.append(self._report_part(
    "result", "Result",
    "The final answer from the dev thread; agent prose, not host proof.",
    [f'<div class="findings">{markdown_to_html(ticket["result_text"])}</div>'],
))
```

## Testing Strategy

- Store unit tests with fixture threads: each run's final assistant message is captured, run order is
  preserved, an earlier research run is never overwritten; user/reviewer messages are ignored; a
  missing run is explicit.
- Release tests: changed-file list/diffstat captured; no-change release is explicit.
- Report tests: Summary branch/PR; Result and Deliverables order; escaped Markdown; research paths
  visible; T-0001/T-0002-shaped fixtures.
- Browser smoke: tabs render, compare link is clickable, no CSP violation.
- Live verification after implementation: regenerate T-0001/T-0002 reports from their threads and
  confirm the research document paths and recommendations appear.

## Boundaries

- **Always:** keep T3 read-only; preserve proof/review/history evidence; escape agent prose; keep
  reports regenerable from the store; cap result size and say when truncated.
- **Ask first:** add/migrate SQLite columns; backfill historical done tickets; change Telegram report
  delivery; change retry or release semantics.
- **Never:** write to T3; hand-edit `~/.local/state/t3-workflow/reports/`; use reviewer findings as the
  agent result; put a full unbounded diff in the report; hide unavailable data behind an empty section.

## Success Criteria

- T-0001's report shows the run-1 research conclusion and v5 recommendation **and** the later review
  fixes; T-0002's report shows its research conclusion; both show branch/compare link and real
  research document paths.
- A multi-run ticket never hides an earlier run behind the latest one.
- A code ticket with changes shows the changed-file list and total; a research ticket with docs does
  too; a no-change ticket says so explicitly.
- The Result section never uses a user message or the reviewer's findings; every rendered dev outcome
  is the final assistant message of a captured run.
- Test proof and Independent review are unchanged and visually separate.
- Empty/missing result and missing PR URL have explicit text, not a dead link or blank panel.
- Existing report consumers (Markdown, HTML page, JSON sections, Telegram document) render the same
  sections; no new dependency; `make check` and browser smoke pass.

## Out of Scope (Deferred)

- A full inline diff viewer in the report.
- Automatic PR creation or GitHub API calls.
- LLM extraction of a separate recommendations list; each run's final message is shown verbatim.
- Hosting changed files inside t3-workflow; the branch is the source.
- Backfilling all historical tickets without owner approval.

## Open Questions

1. Capture per-run messages during sync/testing or only at release? (Recommendation: capture at the
   completed-thread sync, grouped by `runId`, so the report does not depend on a later T3 read and does
   not lose the initial research run.)
2. Store a bounded outcome per run in a child table or on the ticket? (Recommendation: a child
   `dev_outcomes` table keyed by `(ticket_id, run_id)`, bounded per run and total; link the thread for
   full text.)
3. Should T-0001/T-0002 be regenerated automatically as a migration, or via an explicit
   `tickets/cli.py report` backfill command? (Recommendation: explicit command, then verify both.)
4. Resolved: use `git diff <base>...HEAD` (merge-base), so every commit on the ticket branch since it
   diverged from the release base is part of that ticket's change set. This matches what the release
   stage pushes (the ticket branch, never the base branch).
