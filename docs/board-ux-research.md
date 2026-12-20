# Board UX research and frontend design plan

Read-only review, 20 Dec 2026, against `main@5ed6613` and the live board
(`http://100.124.184.116:8787`). Sources: `board/static/index.html`,
`board/static/guide.html`, `board/server.py`, `docs/usage.md`,
`docs/architecture.md`, `tests/browser/smoke.js`, and fresh Playwright captures at
1440×1000/1100 and 390×844 with Chromium 1255. Measured live state: 14 tickets —
7 Backlog, 6 Done, 1 active ticket.

## 1. Why the board feels *rusuh*

- **Parked work owns the first screen.** 13 of 14 tickets (93%) are Backlog or
  Done. `ORDER` renders Backlog first and Done last (`index.html:1018,1366-1419`),
  and the responsive grid switches to 4 columns below 1800px
  (`index.html:94-100`). At 1440, Backlog, empty Ready, In Progress and empty
  Testing fill row one; Done and Blocked start at y=1814. At 390, the stacked
  Backlog column alone is 1,617px tall; the active lane begins at y≥2,238.
- **Chrome outweighs content.** The sticky header (`index.html:64,509-551`) holds
  13 focusable controls (nav, theme, counts, ticket actions, watcher, Check now,
  List, ?, Guide, search, project, timezone). Measured height is 121px at 1440 and
  **439px (52% of the 844px viewport) at 390**; it stays sticky, so half a phone
  screen is permanently chrome.
- **Every card is a full form.** A Backlog card is 208px tall at both widths
  (`index.html:1069-1290`). It shows id, priority pill, title, project/risk/profile
  pills, report/edit/delete links, a `Move` select, `Force move…`, stage line and
  approval controls. `p3`, `fast` and `delete` repeat on nearly every ticket;
  Delete is on the face; the card itself adds a no-action tab stop
  (`index.html:1075`). Peer columns also stretch to the tallest column (Backlog =
  1,617px) because the grid has no `align-items: start`.
- **Filters are hidden and inconsistent.** Search and project have `sr-only`
  labels and no clear action; List loops all `state.tickets` instead of applying
  `visible()` (`index.html:1306-1364` vs `1057-1062`). Search/project/scope are
  in neither the URL nor storage; only `boardView` and timezone persist
  (`index.html:1021,2480-2485`).
- **Weak states and focus cost.** Empty columns say only “empty”
  (`index.html:1410-1412`); no-match renders seven empty columns; a failed initial
  load leaves a blank board plus a toast. Focus-visible and reduced-motion rules are
  good foundations, but every card adds several tab stops and 11px links are poor
  touch targets.

## 2. Information hierarchy

- **Default focus:** Blocked first when non-zero, then Ready → In Progress → Testing
  → Review. Hide Backlog and Done as one-line shelves with counts (`Backlog 7 ▸`,
  `Done 6 ▸`) in the toolbar; expose them with toggles. State is
  `?show=backlog,done` (URL wins) plus localStorage. Search matching hidden
  tickets shows “3 matches — show” instead of silently dropping them. Pending
  approvals and blocked tickets always surface in the active view.
- **Card anatomy:** title and id with tabular numerals; one contextual primary
  action (`Move`, `Live`, `Open report`, or `Retry`); overflow menu for Edit, Force
  move, Thread details, Delete. Remove card-level `tabindex`; make the title/open
  control focusable. Show only exceptions: blocked reason, pending approval,
  FAILED/REJECT, missing project; priority p1/p2 as a 3px rail; project as small
  text. Normal priority, profile/model, risk and verification move to
  overflow/report. Keep drag; Move is the keyboard/single-pointer equivalent
  required by **WCAG 2.2 SC 2.5.7** (Dragging Movements,
  https://www.w3.org/TR/WCAG22/#dragging-movements).
- **Toolbar:** one visible-label row: search (with clear and result count), project,
  Active/Backlog/Done toggles, Board/List. Timezone moves to a menu. Keep the
  watcher heartbeat and Check now, but let them be quiet status/tooling rather than
  competing with ticket actions. `?scope=`/`?show=` and `view` should be
  shareable and survive reload; use `history.replaceState` so navigation does not
  pollute history.
- **States:** loading status; load-error banner with Retry; empty “No tickets yet”
  + New ticket; “No matches” + Clear filters; short stage-empty text (“Nothing in
  review” rather than “empty”). First load failure must not look like an empty
  board.
- **Mobile/keyboard:** sticky bar ≤56px (brand, New ticket, menu); a horizontally
  scrollable stage tab strip showing one column at a time (or the List view),
  Backlog/Done inside the menu. Targets ≥44px; no hover-only information; focus
  never hidden behind sticky chrome; native dialog focus/Escape; reduced motion
  respected. Focus visibility follows **WCAG 2.2 SC 2.4.7**
  (https://www.w3.org/TR/WCAG22/#focus-visible) and target size **SC 2.5.8**
  (24×24 minimum, https://www.w3.org/TR/WCAG22/#target-size-minimum) with 44px as
  the touch-size goal.

## 3. Frontend design plan

**Brief:** a single-owner dispatch ledger for autonomous work — gates, proof and
exceptions, not a generic task card wall. The board should answer “what needs me
now?” before “what exists?”.

**Palette (6):** Paper `#F3F5F4`; Ink `#141B1D`; Dispatch indigo `#4F46E5`; Gate
teal `#0F766E`; Amber `#B45309`; Signal red `#B91C1C`. Dark: `#0F1115` / `#161A21`
grounds with `#8B8CF9` / `#34D399` / `#FBBF24` / `#F87171`. Colour marks action
and exception only; keep the existing indigo/teal/amber/red semantics so users do
not relearn pass/wait/fail signals.

**Type:** one system sans stack, used as a ledger: 24px tabular counts, 14px/1.35
semibold titles, 12px meta, 11px ids with tabular numerals. Keeping the system
stack avoids a new runtime asset and build step; identity comes from scale,
spacing and the Gate rail rather than a downloaded face. No uppercase
letterspaced eyebrows, monospace micro-labels or middle-dot meta strings; ticket
IDs use tabular numerals, not decorative monospace.

**Layout:** one flat board plane with hairline stage dividers, not boxed columns
and shadowed cards; left-aligned; `align-items: start` so empty lanes stay quiet.

```text
Desktop
┌ brand  [New ticket]   Search…  All projects      Board/List  ☰ ┐ 56px
├ Gate rail:  Ready 0 ── In progress 1 ── Testing 0 ── Review 0 ─│ Blocked 0 ┤
│ Ready        In progress        Testing        Review                 │
│ (quiet)      T-0019 row         (quiet)        (quiet)                │
├ ▸ Backlog 7    ▸ Done 6                                            │
Mobile
┌ brand                         [＋] [☰] ┐
│ Ready · In progress 1 · Testing · Review · More │
│ T-0019  BoxBox: avoid repeated…           │
└ Move ▾                              ⋯      │
```

**Bold element — the Gate rail:** a 3px ink baseline with notched gates and large
counts, active gate indigo, Blocked a red notch; it doubles as board header and
mobile stage switcher, replacing repeated column chrome. **Principles:** state
before metadata; exceptions over inventory; one primary action; evidence on
demand; quiet surfaces. **Critique:** avoids cream/terracotta, broadsheet rules,
SaaS radius/shadow kit, pill walls and eyebrows. **Remove:** inline delete,
p3/profile/risk pills, visible move selects, Force move, uniform shadows/card
shells, duplicate Guide/? entries, sticky mobile mega-header.

## 4. Priorities and verification

**Must**
1. Default focus + shelves. *AC:* at 1440×900 the active ticket is visible without
   scrolling; Backlog/Done hidden but counted; toggle/reload/shared URL preserve
   state; hidden matches show a hint.
2. Slim cards/header. *AC:* card ≤120px at 1440 on a 120-character title; no
   Delete/p3/profile/Move select on the face; ≤3 tab stops/card; sticky header
   ≤56px at 390; board starts ≤160px; no horizontal overflow at 390/768/1440.
3. Filter/list/URL correctness. *AC:* q/project affect both views and reload; one
   no-match state; no stale hidden tickets.
4. State/keyboard pass. *AC:* loading, empty, error+Retry; visible focus; 44px
   targets; reduced motion; keyboard-only move path.

**Should:** Gate rail, stage tabs, blocked/approval prominence, contextual primary
action, long-content truncation.

**Later:** status/priority filters, saved views, shortcuts, touch drag.

**Not changing:** state machine/transitions/store, API fields, report
generation/evidence, token auth, CSP/security headers, deployment safety. No new
dependencies. `tests/browser/smoke.js:117-125` currently requires ≥6 board
columns; update it to assert scope-specific columns and add the states above.

**Browser matrix:** 390/768/1440 × light/dark × default focus, Backlog/Done open,
filtered/no-match, List, blocked+approval, long title, report dialog, API failure,
keyboard-only; assert no console/CSP errors, horizontal overflow, hidden focus, or
lost URL state.
