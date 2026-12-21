# Board layout and E2E documentation audit

Read-only note, 2026-12-21, `main` `16407c9` + uncommitted Next step. Measured with Playwright/Chromium on
`http://100.124.184.116:8787` at 1280/1366/1440×900 and 390×844 in fresh contexts, read-only
(`/api/tickets`, `GET .../next-steps`; no POSTs). Live state from
`http://100.124.184.116:8787/api/tickets`: 15 tickets, 6 Backlog, 9 Done, 0 active,
PR/auto-merge flags off, `nextStep.directBasePush` off.

## 1. Aspect-ratio/layout findings

| Scenario at `?show=backlog%2Cdone` | 1280 | 1366 | 1440 |
|---|---|---|---|
| `.board-scroll` client / board scroll width | 1244 / 1400 | 1330 / 1400 | 1404 / 1404 |
| hidden inside scroller | 156px | 70px | 0 |
| 7 column tracks / card width | 200px / 186px | 200px / 186px | 201px / 187px |
| `documentElement.scrollWidth` | 1280 (no page overflow) | 1366 | 1440 |

With `?show=backlog` or `?show=done` (6 columns), all widths fit (at 1366: 222px columns, 208px
cards). At default with no active tickets, the **Nothing in motion** panel renders correctly
(1366: 1330×69.5px; 390: 366×202.5px) with Backlog/Done counts and actions (`board/static/index.html:743-748,2183-2205`).
At 390 with `?show=backlog%2Cdone`, the page is 390px wide but the visible stage is Ready (empty),
not Backlog: `restoreBoardUrl()` does not choose a mobile stage from `show` (`board/static/index.html:1314-1335`),
while the shelf buttons pass `chooseStageOnMobile=true` (`:2222-2235`).

**Root cause is the layout model.** `visibleStatuses()` always includes all five active statuses
plus enabled shelves (`board/static/index.html:1237-1242,1304-1305`); `renderBoard()` emits every
one, and `render()` hides only non-selected stages on mobile (`:2084-2126`). At 1366 with both
shelves shown, five empty active lanes consume 1,000px and the two populated shelves get 400px.
The early wrap rules (`:92-100`) are overridden by the later
`.board { grid-auto-flow: column; grid-auto-columns: minmax(200px, 1fr) }` (`:547-556`); only
`<=660px` becomes one column (`:640-646`). `.board-scroll` has `overflow-x: auto` (`:547`), so
clipping is internal; `tests/browser/smoke.js:427-434` checks only `documentElement.scrollWidth`,
which stays equal to the viewport. That is why smoke can pass while the 7-column board clips
(`docs/browser-smoke.md:124-126`).

**Recommendation: replace the equal-width 7-column strip with lifecycle bands + a flow rail.**

1. Keep one **flow rail** (`Backlog → Ready → In progress → Testing → Review → Done`, `Blocked` as a
   side branch) with counts and stage selection; extend the existing gate rail
   (`board/static/index.html:1997-2028`).
2. Show **Backlog as a band above** active work and **Done below**, preserving lifecycle order
   top-to-bottom. Use a 3-column card grid at ≥1200px (2 columns ≤1100px, 1 ≤660px): at
   1280/1366/1440 cards become ~406/435/460px instead of 186–187px, so 6 Backlog and 9 Done
   tickets stay readable without horizontal scrolling.
3. Render **only populated active stages as lanes** in the same responsive grid, wrapping lanes
   into rows. Collapse empty stages to a compact rail chip; selecting one opens a short empty lane.
   This removes the five empty 200px columns.
4. On mobile, keep one-stage behavior but fix `restoreBoardUrl()` so `?show=backlog` selects Backlog
   rather than defaulting to Ready (`:1314-1335,2222-2235`).
5. Keep 24px+ targets and the current palette (`board/static/index.html:17-50`): sampled live
   theme pairs are 5.46:1–17.44:1; W3C thresholds are 4.5:1 for normal text, 24×24px targets and
   vertical flow over 2D scrolling
   ([contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html),
   [target size](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html),
   [reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html)).

Acceptance: at 1280/1366/1440 with both shelves shown, `.board-scroll` and document
`scrollWidth == clientWidth`, all seven stages are reachable in the rail, Backlog/Done cards are
≥320px wide (or the chosen band minimum), nothing clips horizontally, and 390 retains empty-panel
and single-stage behavior without console/CSP errors.

## 2. Documentation audit

| Document | Current | Stale/missing content |
|---|---|---|
| `README.md` | Active-first, empty panel, Next step contract, `directBasePush=false`, opt-in auto-merge, evidence/backup/limits are present (`:168-184,263-264,303-356`). | Component table still says watcher has “Four stages” and omits the Next step executor (`:46`); board feature summary omits Next step (`:48`). Backup table says reports/attachments/audit but not that evidence manifests are excluded (`:350-355`; `tickets/backup.py:30-38`). |
| `docs/usage.md` | Detailed and mostly current: Active board, shelves, mobile, empty panel (`:271-320`), V1 evidence/auto-merge (`:512-568`), Next step (`:573-597`), retry table (`:133-140`). | Does not document Next step's side-table states, its report/evidence names, or its relationship to `verify_result`; line `:509` still calls PR/auto-merge “separate gaps” although PR/auto-merge are implemented opt-in and only merge polling/rulesets/deploy remain gaps. No unavailable-integrate reason is described. |
| `docs/architecture.md` | Standard dev/test/review/release diagrams and data model are current for the original flow (`:60-105,135-293`). | Completely omits `next_steps` (`tickets/store.py:134-166`), its events (`watcher.py:1242,1321-1326,1421-1424,1448-1451,1524,1571,1618`), `tickets/next_step.py`, temporary worktrees, direct-base-push flow, and the Next step stage in the component table (`:24-33`). |
| `docs/autonomy.md` | Decision 7 mentions Next step and opt-in flags (`:43-49`). | Loop table has no Next step (`:10-18`); says a “browser-driven test for the board remains impossible here” (`:82-83`) while optional Playwright smoke exists (`docs/browser-smoke.md:1-9`); out-of-scope says per-ticket worktrees are deferred without distinguishing the now-implemented temporary integration worktree (`:118-124`). |
| `docs/operations.md` | Backup lists four families and restore steps (`:117-131,158-228`); retry troubleshooting is current (`:284-292`). | No Next step section: no `next-step-worktrees/`, `T-xxxx.next-step-N.md`, `T-xxxx.next-step-N.json`, follow-up/blocked triage (`tickets/next_step.py:378-410,437-459`). Backup section lists no evidence manifest and does not say it is excluded from snapshots (`:125-131`; `T3_EVIDENCE_DIR` only at `:107`). |
| `docs/api.md` | General token/CSP rules and `GET /api/tickets` are described (`:3-52,136-188`). | No `GET/POST /api/tickets/<id>/next-steps` rows or payload/confirm/409/rate-limit docs (implemented at `board/server.py:914-938,1249-1310`); omits `next_step`, `next_step_available`, `next_step_kind` in ticket payload (`board/server.py:1070-1089`). |
| `docs/browser-smoke.md` | Command/options/surfaces and current sample output including Next step preview (`:41-63,87-104`). | Assertion table omits Next step dialog preview; explicitly only checks page-level overflow (`:124-126`), not `.board-scroll`; defaults are 390/768/1440, so 1280/1366 layout is untested. |
| `board/static/guide.html` | Next step card/limits text is present (`:219-229,363-366`), as are Active-first and empty panel (`:204-229`). | “What is not built yet” falsely says PR creation is unbuilt and release stops at a PR body (`:502-508`); no auto-merge trust matrix, evidence manifest, backup paths, or Next step screenshots/diagrams; data table omits evidence/backups (`:435-441`); board screenshot is the old Backlog-only view (`:101-104`). |
| `config.example.json` | Has `nextStep.directBasePush: false` (`:27-28`) and both PR/auto-merge defaults off (`:19-25`), plus limits (`:10-12`). | No `retry` block and omits `verification.timeoutMinutes`, `maxDiffBytes`, `profile` (`:30-33`); docs reference these defaults elsewhere (`docs/usage.md:120-138`). |
| `spec/SPEC-agent-next-step.md` | Has requirements, boundaries and success criteria (`:2-12,30-32,89-97,263-295`). | Status says implemented (`:3`) but “Current Behavior” still says the UI has no Next step action (`:12`); `New Behavior` stays future-tense; does not record the actual behavior that a clean `integrate` with PR off and `directBasePush=false` produces **no button**, only an unavailable reason in the API (`tickets/next_step.py:170-183`; `board/server.py:1070-1089`; live T-0020 at `/?show=done`). |

## 3. E2E documentation plan

**Flow facts to document, one owner each.** Intake/adopt (`docs/usage.md:45-87`); claim/dev with
clean workspace, `start_sha`, profile and concurrency (`docs/architecture.md:135-167`;
`watcher.py:423-520,1688-1747`); test proof and limits (`docs/architecture.md:170-199`); review
anchoring/fingerprint (`docs/architecture.md:212-258`); release gate, opt-in PR/auto-merge, trust
matrix, and the fact `done` means pushed/PR-requested, not merged, with no merge polling or deploy
(`docs/usage.md:512-544`; `tickets/policy.py:232-285`; `README.md:475-481`); Next step
`reapply`/`integrate`, follow-up linkage, confirmation, temp worktree, own test/review, blocked
evidence, `directBasePush=false`, and the no-path UI state (`tickets/next_step.py:123-260,378-459`;
`watcher.py:1281-1642`); evidence/report/backup filenames and the excluded evidence manifests
(`tickets/next_step.py:399-459`; `tickets/backup.py:30-38`); all retry/quota/wall-clock/eval
budgets (`docs/usage.md:133-140,220,498-499,555-567`); non-goals (deploy, lineage/rulesets,
multi-worker leases).

**Diagrams.** Keep Mermaid in Markdown docs (existing convention: `docs/architecture.md:7-16,135-293`);
the standalone guide cannot load Mermaid/CDN (`docs/architecture.md:48-50`), so ship checked-in SVG
or inline SVG there. Add: (a) one ticket state machine with the 7 statuses and next-step side
lifecycle (`queued → in-progress → testing → review → done`, `blocked`; `reapply` queues a linked
ready follow-up) from `tickets/store.py:42-53`; (b) one end-to-end sequence intake→claim→dev→test→
review→release→PR/auto-merge→evidence; (c) one Next step integrate/reapply sequence including
temporary worktree, test, independent review, configured PR/auto-merge or typed-confirmed direct
push; (d) risk × trust matrix (reuse `docs/usage.md:526-532`) and a small evidence/backup coverage
table.

**Screenshots and placement.** Continue storing guide images in `board/static/shots/`, served at
`/static/shots/` and checked by `tests/test_board.py:611-620`; Markdown docs should link the same
files rather than duplicate them. Capture: (1) Active-first empty panel at 1366 and 390 (including
the toolbar/shelf count), (2) the new Backlog+Done layout at 1280/1366/1440, (3) Next step Reapply
dialog with real base/source SHAs, (4) Next step Integrate dialog with typed phrase, (5) inline
next-step running/done/blocked card and follow-up link, (6) report/evidence tab. Every caption must
name viewport, URL state (`?show=backlog,done`), config flags (`directBasePush`/auto-merge), and
fixture or real ticket IDs; do not fabricate branch state or evidence. Replace the old
`board/static/shots/board.png` with the new layout and update its alt/caption (`guide.html:101-104`).

**Keeping web and repo docs current.** Make `docs/usage.md` + `docs/architecture.md` canonical and
the guide an abridged checked copy. Extend `tests/test_docs.py` to require Next step
endpoint/payload terms, the four backup families plus evidence-exclusion, the trust matrix, and
Active/empty-panel/Next step strings in both `docs/usage.md` and `guide.html`; extend
`tests/test_board.py` image checks for every guide figure. Add an optional Playwright capture
script using the external tooling in `docs/browser-smoke.md` (never CI). Behavior changes update
the owning doc, guide and screenshots in the same commit.

## 4. Prioritized implementation list

| Priority | Work | Acceptance criteria | Verification |
|---|---|---|---|
| P0 | Replace the 7-equal-column model with flow rail + Backlog/Done bands + populated active lanes; collapse empty stages; fix mobile `?show=` stage selection. | At 1280/1366/1440, `?show=backlog,done`: `.board-scroll` and document `scrollWidth == clientWidth`, all 7 stages selectable in rail, both shelves show all tickets in readable ≥300px cards, no clipped Done/Blocked; 390 single-stage works and `?show=backlog` shows Backlog. | `T3_BASE_URL=http://100.124.184.116:8787 T3_SMOKE_WIDTHS=390,1280,1366,1440 ... node tests/browser/smoke.js`; `make check` |
| P0 | Sync docs: architecture `next_steps`/events/stage, API routes/payload, operations worktrees/artifacts/evidence-backup caveat, autonomy browser claim, README watcher summary, guide gaps/auto-merge/evidence/backups, spec as-built note. | One canonical owner per behavior; `docs/api.md` matches routes and payload; guide no longer says PR creation is unbuilt; images complete. | `python3 -m unittest tests.test_docs tests.test_board -v`; `make check` |
| P0 | Make unavailable Next step explain itself (live T-0020: clean done branch, PR off, `directBasePush=false` currently shows no action). | Such a card shows a visible reason and the two enabling paths (PR/auto-merge or explicit `directBasePush`) without running anything; GET/preview remains read-only. | `python3 -m unittest tests.test_next_steps tests.test_board -v`; live smoke on `/?show=done` |
| P1 | Add E2E diagrams and the screenshot set above to `docs/architecture.md`/`docs/usage.md` and `board/static/shots/` + guide; update captions. | State machine, E2E sequence, Next step lifecycle, trust matrix, and 6 labeled screenshots exist; all images served and referenced; Mermaid only in Markdown, SVG/static in guide. | `python3 -m unittest tests.test_board tests.test_docs -v`; inspect `/guide` |
| P1 | Extend browser smoke with internal scroller/columns, 1280/1366/1440, `?show=backlog,done`, and mobile URL shelf assertions; update `docs/browser-smoke.md`. | Smoke fails on the current 1366 7-column overflow and passes after the layout fix; default 390/768/1440 behavior unchanged. | optional Playwright command above; `make check` |
| P2 | Close the backup/evidence gap: include `~/.local/state/t3-workflow/evidence/` (including `*.next-step-N.json`) in snapshots/restore or explicitly document exclusion; add retry/verification defaults to `config.example.json`. | Snapshot includes evidence manifests or docs/restore explicitly say they are not captured; config example includes retry/timeouts. | `python3 -m unittest tests.test_backup -v`; `make check` |
