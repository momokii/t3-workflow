# SPEC — GitHub merge observation (github-merge)

Status: implemented
Module: `github-merge` (capability map `spec/capability-map-autonomy.md`)

## Problem

`release.autoMerge` only requested GitHub auto-merge. The watcher never observed
whether the PR actually merged, was closed, conflicted, or failed required checks, so a
ticket stayed `done` with `auto_merge_status=requested` forever and failures were silent.

## Required behavior

1. **Poll only observable PRs.** For `done` tickets that have a `pull_request_url` and
   whose `merge_state` is empty or `pending`, call the configured GitHub adapter's
   `view_pull_request(project_dir, pull_request_number or url)`.
2. **Normalize checks.** Convert both GitHub check-run entries and status-context entries
   into `{name, status, conclusion}`; `StatusContext` states map to COMPLETED + success/
   failure/pending conclusions.
3. **Classify without guessing.**
   - `merged` only when `state == MERGED`/`merged_at` is present; record `merge_commit`
     (oid) and `merged_at`.
   - `closed` when the PR is CLOSED without merge.
   - `checks_failed` when any check conclusion is in `FAILURE`, `ERROR`, `TIMED_OUT`,
     `CANCELLED`, `ACTION_REQUIRED`, `STARTUP_FAILURE`, `STALE` (or status failure/error).
   - `conflict` when `mergeable == CONFLICTING` or `mergeStateStatus == DIRTY`.
   - Otherwise `pending` with the merge-state detail; never derive a merge from
     `autoMergeRequest`.
4. **Bounded polling.** `release.mergePoll` settings: `enabled` (default true),
   `maxAttempts` (360), `timeoutMinutes` (720), `maxErrors` (3). Each poll increments the
   ticket attempt counter. Reaching maxAttempts/timeout records `blocked` with an explicit
   detail. GitHub observation failures count as consecutive `merge_poll_errors`; pending
   observations reset errors; reaching `maxErrors` (or attempts/timeout) records `blocked`.
   Terminal states are never polled again.
5. **Feedback, no status move.** `checks_failed` and `conflict` remain `done`; when the
   ticket has a dev thread, send one bounded feedback message naming the PR URL, state,
   failing checks/conflict detail, stating the merge was not observed, and pointing to
   Next step/reapply or a fresh follow-up ticket. `closed` is recorded without dev
   feedback. Failed feedback is recorded in the detail; it is not hidden.
6. **Persistence and evidence.** Store `merge_state`, `merge_detail`, `merge_checks`,
   `merged_at`, `merge_commit`, `merge_checked_at`, `merge_poll_started_at`,
   `merge_poll_attempts`, `merge_poll_errors`; emit `merge-<state>` events; regenerate
   report and evidence manifest; include merge block in the manifest and the report.
7. **Public API boundary.** Open `GET /api/tickets` exposes merge state/detail/checks,
   timestamps/commit/attempts; hides `merge_poll_started_at` and `merge_poll_errors`.
8. **Watcher ordering.** Maintenance runs at the start of a real step (before active
   ticket stages); `step()` accepts an optional injected GitHub adapter for tests; deploy
   processing runs right after polling in the same step.

## Non-goals

- No auto-merge request (existing `release.autoMerge` handles it), no direct base push,
  no automatic status transition to a new ticket, no ruleset provisioning, and no
  external deployment.
