# Task List: Board focus and hierarchy (V1)

Spec: `spec/SPEC-board-focus.md`
Plan: `tasks/board-focus-plan.md`

## Task 1: URL state, default Active scope, Backlog/Done shelves, List parity, hidden-match hint

**Description:** Replace the all-columns default with the Active-first scope and one URL/
storage state model. Add counted Backlog/Done shelves, hidden-match hint, result count,
and make List use the same filtered/scope set as Board. Preserve existing actions and
hash routes.

**Acceptance criteria:**
- [x] Default load shows Active statuses only (`ready`, `in-progress`, `testing`, `review`, `blocked`); Backlog/Done are absent from DOM/tab order and shown as counted shelves.
- [x] Toggling shelves adds/removes their columns, updates `?show=backlog,done` via `replaceState`, persists in `localStorage.boardShow`; shared URL wins stored state; invalid values are ignored.
- [x] `q`, `project` and `view` survive reload/share; List applies the same filters/scope and shows a result count; hidden-scope matches show a working show hint; no hidden matches are silently dropped.
- [x] No-match/empty scope and existing `/guide`, `#projects`, `#legend`, `#report-<id>`, `#brain` routes are not broken.

**Verification:**
- [x] `python3 -m unittest tests.test_board tests.test_language -v`
- [x] Updated browser smoke base run (no console/CSP errors; scope/URL checks)
- [x] Manual check at 1440 and 390 for default/toggle/reload/shared URL/List

**Dependencies:** None
**Files likely touched:** `board/static/index.html`, `tests/browser/smoke.js`, `tests/test_board.py`
**Estimated scope:** Medium (3 files)

## Task 2: One-row header + overflow menu, Gate rail, flat lane layout, mobile stage switching

**Description:** Reduce the sticky chrome to a single compact primary header row with a
labelled overflow menu for secondary tools, add the Gate rail and flat board plane, and
make mobile show one active stage at a time via accessible buttons/tabs. Preserve all
existing controls and IDs where possible.

**Acceptance criteria:**
- [x] Desktop header ≤64px, mobile header ≤56px and board starts ≤160px from top at 390×844; no horizontal overflow at 390/768/1440.
- [x] Primary row shows brand, `+ Ticket`, search/clear/result count, project, shelves, Board/List; secondary tools (Adopt thread, Register project, watcher/Check now, timezone, legend `?`, Guide, theme) remain reachable and labelled with existing behavior/IDs.
- [x] Gate rail shows stage counts and selected state; lanes are flat with `align-items: start` and quiet empty text; mobile shows one lane at a time, initializes to the first non-empty active stage (fallback Ready), and non-selected panels are `hidden`/out of tab order.
- [x] Existing watch/check/guide/theme/project/adopt/register functionality and dialogs still work.

**Verification:**
- [x] Browser smoke updated/run at 390/768/1440
- [x] Manual header/board measurement and light/dark screenshots
- [x] `python3 -m unittest tests.test_board -v`

**Dependencies:** Task 1
**Files likely touched:** `board/static/index.html`, `tests/browser/smoke.js`
**Estimated scope:** Medium (2 files)

## Checkpoint: Quiet shell

- [x] Tasks 1–2 verified; browser smoke base passes with no console/CSP errors or overflow.
- [x] Screenshots at 1440×900 and 390×844 reviewed for visual calm; remove any accessory that does not aid hierarchy.
- [x] Existing ticket actions/route hooks checked before card redesign.

## Task 3: Compact card anatomy, contextual primary action, accessible overflow and Move control

**Description:** Rebuild cards around identity, exceptions and one contextual action.
Move title open/primary/overflow into a compact three-stop structure; replace the visible
Move select/Force disclosure and face Delete/metadata with an accessible Move action and
native overflow disclosure; keep confirmation, permissions, keyboard and drag behavior.

**Acceptance criteria:**
- [x] Normal card ≤120px tall at 1440 for a 120-character title; ≤3 focusable controls; `article.card` has no tab index; full title remains available via accessible name/tooltip/report.
- [x] Face has no inline Delete, Force move, visible Move select, normal p3, profile/model, risk or verification repeats; p1/p2 rail and blocked reason/approval/FAILED/REJECT/missing-project exceptions remain visible.
- [x] Primary contextual action (`Move` for Backlog/Ready, `Retry` for Blocked, `Live` for In Progress/Testing/Review, `History` for Done) works by keyboard/single pointer; Move lists only state-machine-allowed transitions; Force move and Edit/Thread/Delete/report/live remain reachable in overflow with existing permissions/confirmation.
- [x] Drag still works; Delete still keeps report and snapshot; ticket text is never injected as raw HTML.

**Verification:**
- [x] `python3 -m unittest tests.test_board -v`
- [x] Browser smoke card/action/keyboard checks
- [x] Manual keyboard + drag check and overflow focus/Escape check

**Dependencies:** Tasks 1–2
**Files likely touched:** `board/static/index.html`, `tests/browser/smoke.js`, `tests/test_board.py`
**Estimated scope:** Medium (3 files)

## Task 4: Loading/error/empty/no-match states, mobile/accessibility polish, expanded browser smoke

**Description:** Make every board state explicit and actionable, finish mobile/overflow/
focus/target/reduced-motion/contrast polish, and expand browser smoke to cover states,
intercepted API failure, hidden-scope focus and light/dark matrices. Update guide copy
only where behavior changed, or defer docs to Task 5 if no guide edit is needed.

**Acceptance criteria:**
- [x] Loading status, load-error banner with working Retry, no-tickets empty + New ticket, no-match + Clear filters, hidden-match hint and per-lane quiet empty text all render honestly.
- [x] Focus-visible is never hidden by sticky chrome; targets meet 24px minimum (44px touch goal); reduced motion respected; dark/light contrast passes manual check; long 120-character titles and blocked notes wrap without horizontal overflow.
- [x] Report dialog, live modal, approvals, Second Brain, theme toggle, timezone, guide/legend routes still work; no console/page/CSP errors.
- [x] Browser smoke expanded and passing at 390/768/1440 in light and dark, including route-intercepted failure/no-match checks where practical.

**Verification:**
- [x] `make check`
- [x] Expanded browser smoke at 390/768/1440 light/dark
- [x] Manual keyboard-only, focus, contrast and reduced-motion matrix

**Dependencies:** Tasks 1–3
**Files likely touched:** `board/static/index.html`, `tests/browser/smoke.js`, `tests/test_board.py`
**Estimated scope:** Medium (3 files)

## Checkpoint: Complete behavior

- [x] Normal cards meet height/tab-stop limits; all existing ticket actions still reachable and permissioned.
- [x] Browser smoke + states/accessibility checks pass; visual review confirms calmer hierarchy.
- [x] No backend/API/schema/auth/security-header invariant changed; fix any finding before docs sign-off.

## Task 5: Guide/owner docs, spec status, full verification and final spec audit

**Description:** Update user-facing documentation and guide for the new scopes, shelves,
header/menu, cards, Move/overflow and states; set the spec status to implemented; run all
verification commands, record measured results and audit every success criterion.

**Acceptance criteria:**
- [x] `board/static/guide.html`, `docs/usage.md`, `docs/browser-smoke.md` (if instructions changed), and `README.md` (only if board description changed) accurately describe the shipped behavior.
- [x] `spec/SPEC-board-focus.md` status is updated and every success criterion is checked with evidence.
- [x] `make check`, focused board/language tests, and browser smoke at 390/768/1440 light/dark pass; no stale test expectations or console/CSP errors remain.
- [x] Final report lists commands, exact results, measured header/card/board heights and any deferred item; no claim beyond evidence.

**Verification:**
- [x] `make check`
- [x] `python3 -m unittest tests.test_board tests.test_language -v`
- [x] Browser smoke command from spec; manual matrix evidence recorded
- [x] `git diff` review against spec boundaries/invariants

**Dependencies:** Tasks 1–4
**Files likely touched:** `board/static/guide.html`, `docs/usage.md`, `docs/browser-smoke.md`, `README.md`, `spec/SPEC-board-focus.md`
**Estimated scope:** Medium (≤5 files)
