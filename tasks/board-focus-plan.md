# Implementation Plan: Board focus and hierarchy (V1)

Source spec: `spec/SPEC-board-focus.md`
Research: `docs/board-ux-research.md`
Task list: `tasks/board-focus-todo.md` (feature-scoped files match the existing
`tasks/*-plan.md` / `tasks/*-todo.md` convention; existing `tasks/plan.md` is untouched).

## Overview

Reduce the board's visual and cognitive load without removing any ticket operation:
default to a quiet Active pipeline, hide Backlog/Done behind counted shelves, replace
stacked controls with a one-row header and flat Gate rail, and reduce cards to identity,
exceptions and one primary action plus an accessible overflow. URL state, List parity,
honest loading/error/empty/no-match states and keyboard/mobile behavior are part of the
same slice. The primary success lens is visual neatness and lower cognitive load; when
there is a trade-off, fewer visible controls and calmer hierarchy win over extra features.

## Architecture Decisions

1. **One state source, URL-first.** Keep one client-side state object for tickets,
   filters and scope. `show`, `view`, `q`, and `project` are query parameters updated
   with `history.replaceState` (preserving hash and unrelated parameters); stored
   `boardShow`/`boardView` are fallbacks only. This makes reload/shared URLs honest and
   avoids history noise.
2. **Scope is a filter, not removal.** Backlog/Done remain real columns when toggled.
   Counts and the hidden-match hint are computed from the same filtered ticket set used
   by both Board and List, so no ticket disappears silently.
3. **Quiet shell, one bold element.** Header becomes one compact primary row plus a
   labelled overflow/menu for secondary tools; Gate rail (stage baseline + counts)
   carries stage navigation and mobile stage switching. Lanes are a flat plane with
   hairline dividers and `align-items: start`, not boxed shadow cards. Keep existing
   semantic colour roles and the system sans stack; no external fonts/assets.
4. **Progressive disclosure on cards.** Normal cards show only id, clamped title,
   project text and p1/p2/exception content; title opens the report, one contextual
   primary action and one labelled overflow (`<details>` native disclosure is preferred
   for zero-dependency focus/Escape behavior) cover the rest. Move remains a real
   keyboard/single-pointer control; drag remains optional. Keep existing element IDs
   used by docs/tests where possible, and preserve delete/force/edit/thread/approval
   confirmation and error semantics.
5. **UI-only and token-safe.** No backend/API/schema/auth/header changes. Use
   `textContent` and existing escaping helpers for ticket data; keep CSP nonce
   constraints, focus visibility, reduced motion, AA colour roles and Second Brain
   behavior intact. Tests update expectations, never weaken security assertions.
6. **Measure the calm.** Besides behavior tests, record header/card/board-start heights
   and inspect screenshots at 390/768/1440 light/dark before calling the result done.
   Remove an accessory rather than adding another visual element when density conflicts.

## Task List

### Phase 1: Active focus and state
- [x] Task 1: URL state, default Active scope, Backlog/Done shelves, List parity, hidden-match hint.
- [x] Task 2: One-row header + overflow menu, Gate rail, flat lane layout, mobile stage switching.

### Checkpoint: Quiet shell
- [x] Default load shows active work only with counted shelves; URL/reload/shared state works; List shares filters.
- [x] Header/card measurements and screenshots at 1440×900 and 390×844 confirm calmer hierarchy.
- [x] Focused tests + updated smoke base assertions pass; no console/CSP errors.

### Phase 2: Card density and honest states
- [x] Task 3: Compact card anatomy, contextual primary action, accessible overflow and Move control.
- [x] Task 4: Loading/error/empty/no-match states, mobile/accessibility polish, expanded browser smoke.

### Checkpoint: Complete behavior
- [x] Normal cards meet height and tab-stop limits; all ticket actions remain reachable and permissioned.
- [x] Browser smoke passes at 390/768/1440 in light and dark with state/overflow/keyboard checks.
- [x] Manual visual review confirms less clutter; fix findings before docs sign-off.

### Phase 3: Documentation and final verification
- [x] Task 5: Guide/owner docs, spec status, full `make check`, browser smoke and final spec audit.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Single 2,914-line `index.html` regresses existing ticket actions while restructuring | High | Preserve IDs/behavior, implement in Tasks 1–4 sequentially, keep browser smoke green, review every removed/relocated control against current action list |
| Visual change still feels cluttered despite passing measurements | High | Measure header/card/tab stops, capture before/after screenshots, apply "remove one accessory" review, prioritize owner's neatness lens |
| Overflow/mobile tab/menu accessibility issues | Medium | Prefer native `<details>`/buttons, visible labels or accessible names, hidden panels out of tab order, keyboard/Escape/focus checks in smoke + manual matrix |
| URL/hash conflict with report, guide, Second Brain routes | Medium | Use `URLSearchParams`, preserve hash/other params, verify `#report-<id>`, `#brain`, `/guide`, `#projects`, `#legend` |
| Hidden Backlog/Done hides matching work | Medium | Counted shelves, filtered counts, hidden-match hint with show action, empty-state CTA to Backlog |
| Existing test expectations/guide drift | Medium | Update tests/guide in the same task as behavior; keep token/CSP/security tests untouched; Task 5 audits docs against spec |
| Scope creep from extra visual features | Medium | Defer saved views, shortcuts, touch drag, extra filters/fonts; implement only approved spec |

## Open Questions

None blocking. Implementation detail: use native `<details>` for the card overflow and
secondary toolbar menu unless browser testing shows a focus problem; the choice stays
within the spec and will be recorded in the Task 3/4 verification notes.
