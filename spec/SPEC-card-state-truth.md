# Spec: Card state truth — V1

Status: implemented (2026-12-24)
Capability map: `spec/capability-map-board-state.md` (module `card-state-truth`)
Research: `docs/board-state-flow-research.md`
Related: `spec/SPEC-board-focus.md`, `spec/SPEC-agent-next-step.md`, `spec/SPEC-verify-gate.md`.

## Objective

Make every ticket card and List row show a deterministic, honest state and action surface for
all seven statuses and known substates. A Done card must never be an unexplained "only ⋯"
card: it states its outcome (review/verification), its thread status, and its Next step state
or every unavailable reason, while its primary action follows one documented rule. Pending
approval, auto-discovered tests, host verification after ACCEPT, blocked causes and active
Next step states must be visible where they affect the user's next decision.

## Current Behavior (measured)

- Live Done cards have five shapes driven by nullable `thread_id`, `next_step`,
  `next_step_available`: legacy/no-thread (T-0015/16/17 → only `⋯`), clean-branch reason,
  completed reapply follow-up, already-integrated, and Next-step-available
  (`docs/board-state-flow-research.md` §1).
- `History` requires `thread_id`; Done cards leak stale `thread completed` stage lines;
  server drops non-PR/direct unavailable reasons (`board/server.py:1092-1094`); ACCEPT and empty
  verification are hidden in More metadata; Done cards omit Edit/Force move despite docs saying
  More holds them; List omits verification/next-step context.
- Review has no card line for "reviewer accepted — host verification pending"; ready's stage
  line is dead; testing does not distinguish repo-owned vs auto-discovered command; pending
  `requires_approval` is invisible before an approval row exists.

## New Behavior

### API projection (read-only)

- `GET /api/tickets` adds `approval_state` per ticket (`none|pending|approved|rejected`).
- For a `done` ticket with no active/candidate next step, `next_step_reason` exposes every
  sanitized unavailable reason from `preview_payload` (not only PR/directBasePush messages),
  including missing branch/commit, missing project/dir, no remote, already integrated, stacked
  history, or excluded `directBasePush`; a completed/done `next_step` keeps its summary and
  suppresses a duplicate unavailable reason. Missing reason falls back to a clear non-empty
  text. Internal fields stay hidden and security headers are unchanged.

### Board card contract

- **Done:** no stage/thread-status line. Always show one outcome row:
  `no thread recorded` when there is no thread id, then `review: <review_label|not reviewed>`
  and `verify: <PASS|FAIL|BLOCKED · source|not recorded>`. Always show one Next-step row:
  - completed/active `next_step` summary (`Next step queued/running/testing/review/done/blocked
    (kind)` with blocked note, follow-up link when present);
  - else `Next step available: <kind>` when a candidate exists;
  - else `Next step unavailable: <reason>` (never absent, never only hidden in More).
  Primary action order: **Next step** (active Next step labels its state, e.g.
  `Next step · queued`) → **History** only when a thread exists → **Report** when no thread
  exists. More always offers **Open final report**, **Force move…** (human override on Done is
  allowed and recorded as `forced`), **Delete ticket** when not working, **Thread details** when
  a thread exists, and **History** when Next step is primary. Edit is not offered on Done
  (Done is final); docs/guide state this.
- **Ready:** quiet stage line `queued for the watcher` (no longer dead code); when
  `requires_approval` is true and no pending request is shown, show its approval state
  (`Approval required before the watcher starts` / `Approval approved — queued for the watcher`
  / `Approval rejected`). Pending approval keeps the existing Approve/Reject box.
- **Testing:** stage line distinguishes `running repo-owned test command` from
  `running auto-discovered test command (not auto-merge proof)`; no command keeps
  `finding a test command in the thread…`.
- **Review:** after ACCEPT the stage line says `reviewer accepted — host verification pending`
  (or host verification PASS/FAIL/BLOCKED with its consequence: `releasing` / `FAIL` /
  `BLOCKED`) instead of stale "reviewer completed"; pending/starting/running/completed-pending
  and reject/failed badges remain.
- **Backlog/Blocked:** keep Move/Retry/exception faces; blocked note remains complete/wrapped
  and FAIL/BLOCKED/review provenance badges remain visible.
- **List:** replace the Review-only column with a `State` column using the same outcome text
  (review + verify) and add a `Next step` column for Done; actions include Next step when
  available, History when a thread exists, and Report for every row; permissions remain
  (no Edit on Done, Delete only when not working, Approve/Reject for pending approvals).
- Cards remain ≤3 focusable controls for a normal/legacy card (title, primary, More; follow-up
  link is a documented exception already present on completed runs), 24px targets, accessible
  names/titles, mobile/keyboard/dark/reduced-motion behavior, and no horizontal overflow.

## Commands

```bash
make check
python3 -m unittest tests.test_board tests.test_docs tests.test_next_steps tests.test_verify_gate -v
T3_BASE_URL=http://100.124.184.116:8787 T3_REPORT_TICKET=T-0019 \
  T3_CHROME=/home/kelanach/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
  NODE_PATH=/home/kelanach/.hermes/hermes-agent/node_modules node tests/browser/smoke.js
```

## Success Criteria

1. A `done` ticket always renders outcome + Next-step rows and a non-empty primary action; no
   Done card is an unexplained `⋯`-only card; legacy no-thread Done shows `no thread recorded`
   and `Report`.
2. Every done unavailable reason is exposed via `/api/tickets` and shown on the card;
   completed next-step follow-ups and integrated branches are explained accurately.
3. Ready/testing/review/approval/blocked substates above are visible in card copy; host
   verification pending/result is not stale; List State/Next step columns match card truth.
4. More menu is deterministic across statuses (Force move on Done works and records `forced`;
   Edit absent on Done; pending/working delete rules unchanged); hidden fields remain hidden.
5. Hermetic API/static tests and optional browser smoke pass; `make check` green.

## Out of Scope (Deferred)

- No state-machine/transition change, no new ticket statuses, no store schema change, no watcher
  behavior change, no auth/CSP change. Backlog sorting/filtering (`ui-queue`) and full write-flow
  browser CI (`ui-e2e`) remain deferred; no fabricated live tickets.

## Open Questions

None blocking; owner approved the capability map on 2026-12-24 with defaults (Report primary for
legacy Done, Force move retained on Done as explicit override, generic live/gallery captions).


## As-built notes (2026-12-24)

- `/api/tickets` adds `approval_state` per ticket and exposes every sanitized `next_step_reason` for Done
  without a candidate; completed next-step summaries suppress a duplicate reason. Hidden verification
  fields stay hidden.
- `board/static/index.html` implements the deterministic Done outcome/Next-step rows, Report fallback,
  active Next-step state labels, Ready approval hints, Testing repo-owned/auto-discovered labels,
  ACCEPT host-verification-pending stage line, List State/Next step columns, Force move on Done, and
  Edit hidden on Done.
- Hermetic API/static tests and extended optional browser smoke verify the contract; the live board
  shape check is part of the smoke.
