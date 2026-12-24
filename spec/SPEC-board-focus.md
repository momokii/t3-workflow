# Spec Delta: Board focus and hierarchy — V1

Status: implemented (2026-12-20)
Trigger: `docs/board-ux-research.md` (read-only research, live board measured 20 Dec 2026).
Owner note (2026-12-20): the primary lens is visual neatness and lower cognitive load; when
trade-offs arise, prefer fewer visible controls and a calmer hierarchy over adding features.
Delta update: `spec/SPEC-card-state-truth.md` (implemented 2026-12-24) refines this contract:
Done cards show an outcome row and a Next-step row, use **Next step** / **History** / **Report**
primary in that order, keep Edit hidden on Done, allow recorded Force move on Done, and the List
view shows State and Next step columns. Other card/focus rules below remain in force.

Scope check: one cohesive board-presentation capability. The parts share one surface,
one ticket payload, and one set of filters; no new capability map is required.

## Assumptions to validate before implementation

1. This is a UI-only change in `board/static/index.html` plus its guide, owner docs and
   browser/Python tests. No ticket API, store, state machine, watcher, auth, or security
   header changes.
2. Existing ticket data from `/api/tickets` is sufficient; filtering stays client-side.
   This is a single-owner board, so pagination is not added.
3. Default first load is the **Active** scope even when old state exists. Backlog and Done
   are hidden by default and exposed as counted shelves. Pending approvals, blocked
   tickets and failures always remain visible in Active.
4. Scope and view state lives in query parameters (`show`, `view`) with localStorage
   fallback; `q` and `project` live in query parameters. URL wins over stored fallback.
   Existing `boardView` storage and timezone behavior keep working.
5. The board keeps its native HTML/CSS/JS, system sans stack, existing semantic colour
   roles and no build step. No external fonts, icons, CSS framework or runtime CDN are
   added; the Gate rail is built from DOM and CSS.
6. A normal card's title is visibly clamped to two lines but the full title remains
   available to assistive technology, tooltips and the report. Delete and Force move
   remain available in the overflow menu with their existing permissions and confirmation.
7. The single-owner, tailnet-only, token/CSP boundary is unchanged. WCAG 2.2 AA is the
   baseline for behaviour in this change; this is not a formal accessibility audit.

## Objective

Make the board answer "what needs me now?" before "what exists?". The current board gives
most of the first screen to parked Backlog/Done work, spends 121px of desktop height and
439px at 390px on sticky chrome, and puts a full form of controls and repeat metadata on
every card. The owner wants valid backlog work and completed history kept, but out of the
default view, and wants the active board comfortable to scan and use on desktop and phone.

Success means the active work, exceptions and next action are visible immediately; parked
and archive work are one deliberate action away; all existing ticket operations,
evidence, reporting and safety guarantees still work.

## Current Behavior (measured evidence)

- `ORDER` renders all seven columns including `backlog` and `done`
  (`board/static/index.html:1018,1366-1419`). With 7 Backlog, 6 Done and 1 active ticket,
  the 4-column layout at 1440 puts Done/Blocked below `y=1814`; at 390 the 1,617px Backlog
  column precedes the active lane (`y≥2238`).
- The sticky header (`index.html:64,509-551`) contains 13 focusable controls and measures
  121px at 1440 and 439px (52% of an 844px viewport) at 390.
- Cards are 208px tall (`index.html:1069-1290`) and repeat p3/profile/risk pills,
  report/edit/delete links, a Move select, Force move and stage/approval rows. The
  card itself is a no-action tab stop (`index.html:1075`). Empty columns stretch to the
  tallest column (Backlog = 1,617px) because the grid lacks `align-items: start`.
- Search and project use `sr-only` labels; List ignores `visible()` and reads all
  `state.tickets` (`index.html:1306-1364` vs `1057-1062`). Search/project/scope are not
  in the URL or storage; only `boardView` and timezone persist.
- Empty columns say only "empty"; no-match renders seven empty columns; a failed initial
  load leaves a blank board plus toast. Existing focus-visible and reduced-motion rules
  are a good base, but small text actions and many card stops make keyboard/touch work
  slow.

## New Behavior

### 1. Scopes and shelves

- First load/default scope is **Active**. Active statuses are `ready`, `in-progress`,
  `testing`, `review`, `blocked`, in that stable lane order. All five lanes are present;
  empty lanes stay quiet and short. When Blocked count is greater than zero, a prominent
  "Needs you" alert row above the lanes links to Blocked; lane order does not jump.
- **Backlog** and **Done** are not rendered in the default Active board. They appear as
  one-line shelves with counts (`Backlog 7`, `Done 6`) and disclosure/toggle buttons.
  Toggling one adds that column to the active board (and to List); both toggles can be on.
  Counts and stage counts reflect the current search/project filter.
- URL contract: `?show=backlog,done` is a comma-separated subset of `{backlog,done}`.
  Invalid values are ignored. When `show` is present in the URL it wins, including an
  empty value; when absent, `localStorage.boardShow` is the fallback. Control changes use
  `history.replaceState`, preserve other query parameters and the hash, and do not add
  history entries. `?view=board|list`, `?q=…`, `?project=…` follow the same URL-first
  rule; absent `view` falls back to the existing `boardView` storage.
- Search matches that exist only in hidden Backlog/Done produce a visible hint
  ("N matches in hidden Backlog/Done — show") with a button that enables that shelf.
  Hidden matches are never silently discarded. Active views list no hidden-scope rows.

### 2. Toolbar, Gate rail and layout

- Desktop header is one sticky row, no taller than 64px; primary `+ Ticket`, brand,
  search (with clear button and result count), project filter, scope shelves and
  Board/List are visible. Secondary tools (`Adopt thread`, `Register project`, watcher
  heartbeat, `Check now`, timezone, `?` legend, `Guide`, theme) remain reachable from a
  labelled overflow/menu, with existing IDs and behavior preserved. No duplicate Guide/?
  entries in the primary row. Mobile header is at most 56px: brand, primary action and
  menu; the board begins within 160px of the viewport top.
- The **Gate rail** is the stage navigation/header: a quiet baseline with stage names and
  counts, active/selected emphasis in Dispatch indigo and Blocked in Signal red. On
  desktop it sits above a single flat board plane with hairline dividers, no boxed
  column shells or uniform card shadows. Columns use `align-items: start` so empty lanes
  do not stretch. Reading labels use normal sentence case; no uppercase letterspaced
  eyebrows, decorative monospace micro-labels or middle-dot metadata strings.
- On viewports at or below 660px the board shows one active stage at a time through the
  Gate rail (or the List view), not seven stacked columns. The initial mobile stage is
  the first non-empty active stage, falling back to Ready; choosing a stage is preserved
  for the session. Gate controls are real buttons with accessible names and selected
  state; non-selected stage panels are `hidden` and out of the tab order.
- Palette tokens keep existing semantics and AA contrast: Paper `#F3F5F4`, Ink
  `#141B1D`, Dispatch indigo `#4F46E5`, Gate teal `#0F766E`, Amber `#B45309`, Signal red
  `#B91C1C`; dark mapping `#0F1115`, `#161A21`, `#8B8CF9`, `#34D399`, `#FBBF24`,
  `#F87171`. Colour marks action and exception, not decoration. System sans is
  intentional; no new font asset or build step.

### 3. Card anatomy and actions

- A normal card shows: tabular ticket id, two-line-clamped title (full title in
  `title`/accessible name/report), project as small text, a p1/p2 priority rail only,
  and exception content: blocked reason, pending approval Approve/Reject, FAILED/REJECT
  or missing-project badge, and a quiet stage line only when a stage is running or has
  an actionable state. Normal p3, profile/model, risk and verification move to the
  overflow menu/report rather than repeating on the face.
- The title is a focusable report control. A normal card has at most three focusable
  controls: open report/title, one contextual primary action (`Move` for Backlog/Ready,
  `Retry` for Blocked, `Live` for In Progress/Testing/Review, `History` for Done), and
  a labelled `More actions` overflow menu. Pending approval and other exception controls
  may add their required buttons.
- The visible `Move` select and `Force move…` disclosure leave the face. The primary
  `Move` action opens only state-machine-allowed transitions; `Force move` lives in the
  overflow menu and remains recorded as a forced event. Drag-and-drop remains, and the
  Move control is the keyboard/single-pointer alternative (WCAG 2.2 SC 2.5.7).
  Edit, Thread details, Delete and other existing actions move to overflow with existing
  permissions/labels/confirmation; Delete still keeps the report and snapshot.
- A normal card is no taller than 120px at 1440 for a 120-character title. Long content
  wraps without horizontal overflow. Blocked cards show the complete reason (wrapped,
  not hover-only). `article.card` has no tab index; hidden scopes are not focusable.

### 4. Filtering, List and honest states

- Board and List share one filtered set: search matches id/title/project/model profile,
  project matches exactly, and scope/show rules apply to both. List view applies the
  same filters/scope, shows a result count, and offers the same clear/no-match path.
- States are explicit: initial loading status; load-error banner with `Retry` and no
  misleading empty board; no tickets at all -> "No tickets yet" + `New ticket`; no
  matching visible tickets -> "No matches" + `Clear filters` (plus hidden-match hint if
  applicable); per-lane empty text such as "Nothing in review" rather than a large
  "empty" box. Status changes use `aria-live` without re-announcing polled content.
  Report dialog, live modal, approvals, Second Brain, theme toggle and hash routes
  (`/guide`, `#projects`, `#legend`, `#report-<id>`, `#brain`) continue to work.
- Focus-visible outlines, reduced motion, 24px minimum targets (44px touch goal), visible
  labels or associated `sr-only` labels, no hover-only information, native dialog focus
  and Escape behavior are preserved. Existing content is escaped with DOM/text
  utilities, never interpolated as raw HTML.

## Tech Stack

Python 3.12 standard library; vanilla HTML/CSS/JS in `board/static/index.html`; existing
vendored Cytoscape.js 3.35.0 stays untouched for Second Brain; Chromium/Playwright is
external optional browser tooling for smoke checks. No new Python or JS dependencies.

## Commands

```bash
# Hermetic suite (compile + ticket tests + bridge tests)
make check

# Focused board tests
python3 -m unittest tests.test_board -v

# Documentation language guard
python3 -m unittest tests.test_language -v

# Required manual/browser verification against a running board
T3_BASE_URL=http://100.124.184.116:8787 T3_REPORT_TICKET=T-0001 \
  T3_CHROME=/home/kelanach/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
  NODE_PATH=/home/kelanach/.hermes/hermes-agent/node_modules \
  node tests/browser/smoke.js
```

`make check` never runs Playwright; browser smoke is optional tooling, so run both before
claiming completion.

## Project Structure

- `board/static/index.html` — board state/URL/filter/render, Gate rail, cards, header,
  states and accessible interactions.
- `board/static/guide.html` — update explanation of scopes, shelves, Move/overflow and
  controls where wording changes.
- `tests/browser/smoke.js` — update the old ≥6-column assertion and add the layout/state
  checks from Testing Strategy.
- `tests/test_board.py` — server/markup assertions that touch board HTML and labels.
- `docs/usage.md`, `docs/browser-smoke.md` (if smoke instructions change), `README.md`
  (only if the board description changes) — owner docs for the changed behavior.
- `docs/board-ux-research.md` — research evidence; does not become runtime configuration.
- `spec/SPEC-board-focus.md` — this living spec.

No ticket store, watcher, server endpoint or security-header code is planned.

## Code Style

Keep the existing single-file vanilla JS/CSS style: semantic elements, `textContent`
for data, small pure helpers for URL/scope state, `encodeURIComponent`/`URLSearchParams`
for query handling, no inline event-handler attributes (CSP nonce applies to scripts).
Example shape:

```js
const SHELF_STATUSES = ['backlog', 'done'];

function readShow(search) {
  const raw = new URLSearchParams(search).get('show');
  if (raw === null) return shelfFromStorage();
  return new Set(raw.split(',').filter((value) => SHELF_STATUSES.includes(value)));
}

function writeBoardState(patch) {
  const url = new URL(location.href);
  for (const [key, value] of Object.entries(patch)) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  history.replaceState(null, '', url);
  render();
}
```

Use existing CSS custom properties, sentence-case labels, explicit `:focus-visible`,
`aria-expanded`/`aria-controls` for shelves, accessible names for icon-only buttons, and
`prefers-reduced-motion` guards. Follow the existing escaping helpers; never inject ticket
titles, notes or filter values into `innerHTML`.

## Testing Strategy

- **Python/unit (`make check`)**: update `tests/test_board.py` for changed static markup
  and labels; keep all auth/CSP/security-header, report, Second Brain and bridge tests
  green. Add assertions for preserved element IDs/hooks used by the guide and embedded
  page. No network, T3 or real GitHub calls.
- **Browser smoke (`tests/browser/smoke.js`)**: run at 390, 768 and 1440 in light and dark;
  fail on console/page errors, CSP violations, horizontal overflow, hidden focus or lost
  URL state. From a board fixture or live board, assert:
  1. Default load has Active only, Backlog/Done shelves with counts, and no hidden-scope
     cards in the DOM/tab order; toggle adds a column, URL changes and reload restores it;
     `?show=done` shared URL wins stored state; List obeys the same scope and filters.
  2. Search/project persist in the URL and reload, List reflects them, hidden matches
     show the hint; clear restores; no-match state replaces seven empty columns.
  3. Header height ≤64px desktop / ≤56px mobile; board top ≤160px at 390; the active card
     is in the first viewport at 1440×900; normal card height ≤120px for a 120-character
     title and ≤3 focusable controls; hidden shelves/stages are not focusable.
  4. Move is reachable by keyboard and lists only allowed transitions; Force move, Edit,
     Thread, Delete and approval actions remain reachable via their new controls and keep
     their confirmation behavior; Delete keeps report/snapshot.
  5. Loading, API failure + Retry, empty board, no-match and hidden-match states render
     honestly; report dialog, live modal, guide links and Second Brain still work.
- **Manual matrix**: keyboard-only full board pass, focus visibility against sticky
  chrome, light/dark contrast, reduced motion, long 120-character titles and blocked note
  wrapping, pending approval prominence at 390/768/1440.
- **Completion evidence**: `make check` green including the focused board/language tests,
  browser smoke passing at all three widths, and a concise report with measured header/
  card heights and command outputs. No 10/10 or certification claims.

## Boundaries

- **Always**: preserve AGENTS invariants and the single-user tailnet/token/CSP security
  model; run `make check` plus browser smoke; keep tests hermetic; use semantic controls,
  focus visibility, reduced motion and accessible names; update owner docs with behavior
  changes; keep the spec aligned if a decision changes.
- **Ask first**: adding any font/asset/dependency/build step; changing `/api/*`, store
  schema, state machine, report/evidence or security headers; deleting an existing
  user-facing capability or deep link; changing default trust/auto-merge behavior;
  touching external repositories.
- **Never**: remove Backlog/Done access or ticket operations; hide blocked tickets,
  pending approvals or failures in Active; silently drop search matches; make drag the
  only way to change status; put Delete/Force move back on the card face; introduce raw
  HTML injection; weaken CSP/auth/rate limits; commit secrets; claim verification without
  running the commands.

## Success Criteria

1. On a default load with 7 Backlog, 6 Done and 1 active ticket, the active ticket is
   visible in the first viewport at 1440×900; Backlog and Done are absent from the active
   board and tab order but present as counted shelves. At 390×844 the sticky header is
   ≤56px, the board starts ≤160px from the top, and no page horizontal overflow exists at
   390/768/1440.
2. Opening a shelf adds only that column, updates `?show=…`, persists on reload, and a
   shared `?show=…` URL wins stored state. Search, project, scope and view survive reload;
   List uses the same filtered set; hidden matches show a hint; no-match/empty/loading/
   error states are distinct and actionable.
3. Normal cards show only the essential identity, title, p1/p2/exceptions and one primary
   action plus overflow; no inline Delete, Force move, visible Move select, p3 or
   profile/risk/verify pill repeats on the face; normal cards are ≤120px tall at 1440 on a
   120-character title and ≤3 focusable controls; blocked reason/approvals/failures remain
   readable; the full title remains accessible.
4. The Gate rail and flat layout replace boxed column/shadows, lane counts and mobile
   stage switching are accessible, empty lanes stay quiet, and the existing palette roles,
   dark mode, reduced motion and AA contrast are preserved.
5. The full Move path works by keyboard and single pointer with only allowed transitions;
   Force move/Edit/Thread/Delete/approval/report/live actions remain available, labelled,
   and permissioned; report and snapshot retention are unchanged.
6. `make check` passes, browser smoke passes at 390/768/1440 in light and dark with no
   console/CSP/overflow errors, owner docs/guide are updated, and no backend/API/schema/
   auth/security invariant changed.

## Out of Scope (Deferred)

- Saved views, keyboard shortcuts, touch drag, per-user preferences and server-side
  pagination (single-owner board; defer until measured need).
- Status/priority filters beyond the existing search/project/scope controls, and a full
  dedicated archive workspace (shelves are the V1 archive path).
- New external fonts, icon libraries, CSS frameworks, component build step, or changes
  to the vendored Cytoscape.js/Second Brain graph.
- New ticket states/transitions, API fields, database schema, report/evidence format,
  auto-merge/trust defaults, deploy automation, or external-repo work such as T-0018.
- Formal WCAG certification/audit beyond the stated baseline checks.

## Open Questions

None blocking. The assumptions above are the decisions to confirm at approval; if any is
rejected, update this spec before planning and implementation.
