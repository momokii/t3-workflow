# Spec: State gallery and always-current E2E how-to — V1

Status: implemented (2026-12-24)
Capability map: `spec/capability-map-board-state.md` (module `state-gallery-e2e`)
Research: `docs/board-state-flow-research.md`
Depends on: `spec/SPEC-card-state-truth.md` (final card/action labels).

## Objective

Give a new user one canonical, up-to-date map of the workflow and every possible ticket state
and action, in text and pictures. The guide and `docs/e2e-flow.md` must agree with the live card
contract, cover every status/substate (approval, testing discovery, review/host verification,
blocked causes, five Done shapes, Next step side states), and tests must fail when a state or
image is missing, unreferenced or stale.

## Current Gaps (measured)

- `flow-e2e.svg` still claims evidence manifests are not backed up (T-0011 stale).
- Guide ASCII flow omits host verification between ACCEPT and release.
- `flow-states.svg` lacks approval, review/host verification, test discovery, blocked causes
  and Done variants.
- Guide captions for `next-step.png` / `next-step-followup.png` assert old live SHAs/showcases
  that no longer match live tickets; screenshots cover only a few states.
- `docs/e2e-flow.md` has no per-status card face/primary/More matrix; README/usage/guide action
  prose is inconsistent; docs tests only check image existence and selected strings.

## New Behavior

### Canonical state/action matrix

Add one canonical table (machine-readable `data-state` rows) in `board/static/guide.html`
(section `#states`, in TOC) and mirror it in `docs/e2e-flow.md`, covering at minimum:

- `backlog`, `ready` (with `requires_approval` none/pending/approved/rejected), `in-progress`
  (no thread / thread running / waiting / completed/outcome capture pending), `testing`
  (repo-owned command / auto-discovered command / no command discovery), `review` (queued/starting/
  running/completed-verdict-pending, ACCEPT + host verification pending/PASS/FAIL/BLOCKED,
  REJECT, reviewer infra failed/timeout), `done` (legacy no-thread, clean-branch unavailable,
  integrated unavailable, stacked/reapply unavailable, Next-step available, Next-step active
  queued/running/testing/review, Next-step completed done, Next-step blocked), and `blocked`
  (approval rejected, test/thread/review/host verification causes, missing remote/model, quota).
- Each row: face/outcome lines, primary action, More menu contents, who moves/what happens next;
  error/recovery path. Done rows reference the exact outcome/next-step/primary rules in
  `spec/SPEC-card-state-truth.md`.
- README, guide field/card prose and `docs/usage.md` action lists are corrected: Edit only on
  non-done, Force move available on Done as recorded override, Report primary for legacy Done,
  Next step labels active state, List State/Next step columns.

### Images and gallery

- Update `flow-e2e.svg`: host verification between review ACCEPT and release; no T-0011 stale
  text. Update `flow-states.svg` (or add `state-gallery.svg`) to show all statuses + substates
  and Next step/approval/verification branches. Add a deterministic `state-card-gallery.svg`
  illustrating card faces, Done shapes and action hierarchy.
- Replace stale `next-step.png` / `next-step-followup.png` with current live captures (generic
  captions that do not pin mutable ticket SHAs/outcomes; state that the canonical matrix below
  is authoritative). Add an optional Playwright capture script (documented) to refresh live
  captures from a running board; clearly label any non-live diagrams/figures as diagrams.
- Add `board/static/shots/manifest.json` with each image's filename, kind (`diagram`, `live-screenshot`,
  `fixture`), covered state ids/areas and updated date; every file in `shots/` and every guide
  figure is represented and referenced.

### Freshness tests

- Docs tests require every canonical state id in guide rows, docs/e2e-flow matrix and SVG/gallery
  coverage; require `#states` in guide TOC; forbid stale T-0011/old caption claims.
- Image manifest tests: every guide figure exists and is in manifest; every manifest file exists
  and is referenced in guide/e2e; no unreferenced shot file; coverage includes every canonical
  state; capture guide documents refresh command.
- Existing `tests/test_board.py` static/API tests and optional browser smoke assert the observable
  guide/card contract; `make check` stays hermetic/stdlib-only.

## Commands

```bash
make check
python3 -m unittest tests.test_docs tests.test_board -v
# optional live capture refresh (documented, not required by make check)
T3_BASE_URL=http://localhost:8787 T3_CHROME=/path/to/chrome \
  NODE_PATH=/path/to/node_modules node tests/browser/capture_shots.js
```

## Success Criteria

1. Guide and `docs/e2e-flow.md` contain the complete canonical state/action matrix; new user can
   answer "what is this state, what can I do, what happens next?" for every status/substate.
2. All required images exist, are referenced, tracked in manifest, and no stale T-0011/old caption
   facts remain; diagrams cover all substates; live screenshots have generic non-stale captions.
3. README/usage/guide action prose matches actual card/List behavior; tests enforce coverage,
   media freshness and stale-text bans; `make check` green and browser smoke passes.
4. Live read-only `/?show=done` card shapes map to the guide rows (verified after deploy).

## Out of Scope (Deferred)

No new runtime feature, API contract beyond `card-state-truth`, schema/watcher change, browser
CI/write-flow automation, deploy/merge polling, or fabricated live tickets. Optional capture
script is tooling outside `make check`.


## As-built notes (2026-12-24)

- Guide `#states` and `docs/e2e-flow.md` share the 31 canonical state ids (all seven statuses plus
  approval required/pending/approved/rejected, in-progress waiting/capture, testing discovery/ownership,
  review/host-verification, Done/Next-step substates) and action matrix.
- `state-card-gallery.svg` has one mini-card per canonical state; `flow-states.svg` and `flow-e2e.svg`
  now include host verification, substates and the five-family backup wording; `next-step.png`,
  `next-step-followup.png`, `board.png`, `board-mobile.png`, `board-empty.png` were refreshed from
  current live state with generic captions; `capture_shots.js` refreshes them.
- `board/static/shots/manifest.json` tracks every shot, kind, state coverage and updated date; tests
  enforce matrix/SVG/manifest/guide/e2e consistency and ban stale T-0011/old caption facts.
