# Browser smoke test (optional)

`tests/browser/smoke.js` drives a real Chromium through Playwright over a **running** board
and reports what the browser actually did: the board (light and dark), a ticket report and the Second
Brain's note dialog and graph canvas, at three viewport widths. It fails on a console error, a page
error, a Content-Security-Policy violation or horizontal page overflow.

It is optional tooling. `make check` does not run it, the repository vendors nothing for it,
and CI has no Node or Playwright step. Use it when a UI change is finished and you want
evidence beyond the Python API tests.

## Prerequisites

1. **A running board** reachable over HTTP from this machine — loopback, the Tailscale
   interface, or a container from [docs/docker.md](docker.md). The page must carry its board
   token (the board default), because Second Brain routes need `X-Board-Token` and the UI reads
   it from a meta tag in the page; a board that does not inject the token fails the brain
   surface with `invalid token`.
2. **Node.js 18 or newer** (`node --version`). Only the script uses Node; nothing else in this
   repository does.
3. **Playwright and its Chromium build**, installed outside the repository. They are not
   dependencies of this project and are never vendored. A missing Chromium build stops the run
   before the first check and exits `2`, unless `T3_CHROME` names a Chrome/Chromium executable
   this machine already has (see [Using a Chrome you already have](#using-a-chrome-you-already-have)).
4. **A vault for the Second Brain surface** and a CLI that implements the contract in
   [docs/second-brain.md](second-brain.md). A board without one fails that surface by design.
5. **A `done` ticket with a saved report** for the report surface, or set `T3_REPORT_TICKET`
   to the id whose report you want checked. Without either, the report surface prints `SKIP`
   with that reason and the exit status stays `0`.

## Exact command

One-time install, in a scratch prefix outside the repository:

```bash
npm install --prefix "$HOME/.cache/t3-smoke" playwright
"$HOME/.cache/t3-smoke/node_modules/.bin/playwright" install chromium
```

Then, against a board on the default port:

```bash
cd "$HOME/t3-workflow"
T3_BASE_URL=http://127.0.0.1:8787 \
NODE_PATH="$HOME/.cache/t3-smoke/node_modules" \
  node tests/browser/smoke.js
```

A globally installed Playwright works the same way, with `NODE_PATH="$(npm root -g)"`. The
script only needs `require('playwright')` to resolve; it does not look for a `node_modules` in
this repository and creates none.

## Options

| Variable | Default | Meaning |
|---|---|---|
| `T3_BASE_URL` | required | Board base URL, e.g. `http://127.0.0.1:8787`; a trailing slash is ignored |
| `T3_REPORT_TICKET` | auto | Ticket id for the report surface. Unset, the newest `done` ticket whose report page answers `200` is used |
| `T3_SMOKE_WIDTHS` | `390,768,1280,1366,1440` | Comma-separated viewport widths in CSS pixels |
| `T3_SMOKE_TIMEOUT` | `15000` | Per-navigation and per-wait timeout in milliseconds |
| `T3_SMOKE_HEADED` | unset | `1` shows the browser window instead of running headless |
| `T3_CHROME` | unset | Absolute path to a Chrome/Chromium executable to launch instead of the browser build Playwright installed |

## Using a Chrome you already have

Install the browser build Playwright expects with `playwright install chromium` when you can. If
this machine has a system Chrome or Chromium but no Playwright browser download, point
`T3_CHROME` at the executable and the script passes it to `chromium.launch` as
`executablePath`:

```bash
T3_BASE_URL=http://127.0.0.1:8787 \
T3_CHROME=/usr/bin/chromium \
NODE_PATH="$HOME/.cache/t3-smoke/node_modules" \
  node tests/browser/smoke.js
```

Playwright itself must still resolve — `T3_CHROME` replaces the browser, not the library. Give an
absolute path; a path that does not exist or is not executable fails the launch and exits `2`, the
same prerequisite failure as a missing browser build. Unset, the script behaves exactly as before
and uses Playwright's own Chromium. This repository adds no Node dependency for it.

## What each surface asserts

| Surface | URL | Assertions |
|---|---|---|
| `board` | `/` | default Active flow rail excludes Backlog/Done columns but shows counted bands (or the "Nothing in motion" panel when all tickets are parked); shelf bands, bounds (`scrollWidth == clientWidth` including `.board-scroll`), shelf/URL/localStorage/reload, shared `?show=` precedence, List filtering and search persistence, hidden-match hint, no-match/Clear filters, header/mobile stage/board measurements, band widths (≥300px at desktop), card density (≤120px, ≤3 stops, 120-character title), overflow/Move/report actions, Escape focus return, read-only Next step preview on a real candidate and error banner with Retry; when the catalogue has a preset, **New ticket** shows Harness/Model on *manual*, hides them and fills both values on the preset, and shows them again on *manual* |
| `board-dark` | `/` | the same board assertions in a `prefers-color-scheme: dark` context, including the dark palette tokens |
| `report` | `/api/report/<id>?format=html`, then `/#report-<id>` | the saved report page answers `200` with real text and no horizontal overflow; the board's report dialog opens and its body and tabs render |
| `brain` | `/#brain` | the vault loads, a note opens in the note dialog with preview text, the graph pane renders with a canvas and the `Note graph with N notes and M links` label |

Every surface, at every width, also asserts:

- no `console` message of type `error` and no uncaught page error;
- no `securitypolicyviolation` event (the nonce CSP must cover the whole page);
- `document.documentElement.scrollWidth` is not wider than the viewport, and `.board-scroll`
  has no internal horizontal overflow (`scrollWidth <= clientWidth`), so neither the page nor the
  board strip clips at 390, 768, 1280, 1366 or 1440 px.

## Reading the output

```text
board http://127.0.0.1:8787 · widths 390, 768, 1280, 1366, 1440 · surfaces board, board-dark, report, brain
ok    board  @  390px: Active-first board, shelves/URL/List state, bands (366/366px cards), card density (119px, 3 stops), overflow/Move/report, error Retry, dark=false, header=56px, boardTop=118px, columns=1, active-empty panel, next-step preview for T-0022, preset toggle checked
ok    board-dark @ 390px: Active-first board, shelves/URL/List state, bands (366/366px cards), card density (119px, 3 stops), overflow/Move/report, error Retry, dark=true, header=56px, boardTop=118px, columns=1, active-empty panel, next-step preview for T-0022, preset toggle checked
ok    report @  390px: page (11526 characters) and dialog (8 tabs) rendered
ok    brain  @  390px: note dialog rendered, graph canvas drawn (Note graph with 661 notes and 680 links)
ok    board  @ 1366px: Active-first board, shelves/URL/List state, bands (438/438px cards), card density (119px, 3 stops), overflow/Move/report, error Retry, dark=false, header=36px, boardTop=77px, columns=0, active-empty panel, next-step preview for T-0022, preset toggle checked
...
OK: 20 checks passed.
```

Exit codes:

| Code | Meaning |
|---|---|
| `0` | every check passed (a `SKIP` line is not a failure) |
| `1` | at least one surface failed; the offending console/CSP/overflow detail is printed |
| `2` | the prerequisites are missing: no `T3_BASE_URL`, Node older than 18, Playwright not resolvable, or its Chromium build missing or failing to launch |

## Refreshing guide screenshots (optional)

`tests/browser/capture_shots.js` uses the same external Playwright setup to refresh live guide
captures (`board.png`, `board-empty.png` when the live board has no active tickets,
`board-mobile.png`, `next-step.png`, `next-step-followup.png`) and updates those entries' `updated`
dates in `board/static/shots/manifest.json`:

```bash
T3_BASE_URL=http://127.0.0.1:8787 T3_CHROME=/path/to/chrome \
NODE_PATH=/path/to/node_modules node tests/browser/capture_shots.js
```

It is read-only against the board and refuses to fabricate `next-step.png` when no live Done ticket
has an available Next step. Captions are intentionally generic (ticket ids/SHAs are point-in-time);
the canonical state/action matrix in the guide and `docs/e2e-flow.md` is authoritative.

## What it does not cover

- **Writes.** The script never sends a mutating request: no ticket create, move, delete or
  upload. Approval and transition behaviour is covered by the Python suite.
- **Token enforcement.** `401`s for missing or wrong tokens are asserted in `tests/test_board.py`
  and by [deploy/docker/smoke.sh](../deploy/docker/smoke.sh).
- **Visual diffs.** It checks structure and overflow, not pixel output; guide screenshots under
  `board/static/shots/` are documentation images, not visual regression baselines.

## Why it is not in CI

The CI contract in [.github/workflows/check.yml](../.github/workflows/check.yml) is
`make check`: stdlib-only Python, no network, and nothing installed beyond Python 3.12.
Playwright downloads a browser build and needs a board with real data, so wiring it in would
break both promises for a UI check the Python suite already guards structurally. Run it
locally before a release, and record the output in the handoff or the ticket report.
