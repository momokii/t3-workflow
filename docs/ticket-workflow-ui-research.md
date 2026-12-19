# Ticket workflow UI research — board gaps for V1/E2E

Read-only audit against `docs/ticket-run-audit-research.md`, `docs/next-actions-t0013-t0014-research.md` and T-0015–T-0017 (`tickets.sqlite`, `mode=ro`). No code/config/ticket changes.

## 1. Concrete UX/flow gaps

- **Test command is hidden and contradicted.** It sits behind an unchecked "Use a custom test command" checkbox; its input, source and warning are inside a `hidden` block (`board/static/index.html:695-702`). Unchecking clears `test_cmd` (`:1511-1519`) and submit sends `""` (`:2661`); empty custom is allowed via "Create anyway" (`:2666-2673`). Project defaults apply only when custom is checked (`:1527-1540`), and edit never calls `applyProjectDefaults` (`:2245-2288`), so changing project shows no default/detected command. `POST /api/tickets` does not fill an omitted `test_cmd` from project config/detection (`board/server.py:1262-1271`) although `docs/api.md:379-380` says it does; `docs/api.md:243,260-261` and `board/static/guide.html:158-162,276-278` call automatic discovery the board default.
- **Gate policy is invisible.** Auto-merge/verification requires a repo-owned test command (`tickets/policy.py:269-275`); the auto-discovery default silently makes tickets ineligible, while the form hint only mentions protected paths and trust (`index.html:717-723`). Declared risk is never paired with effective tier/reasons (`tickets/store.py:1294` shows static `risk_tier`; manifest risk is `tickets/evidence.py:89-90`).
- **Verification/evidence are missing from the UI.** Cards/list show reviewer `verify_verdict`/attempt (`index.html:1100-1111,1318-1324,2320-2333`) but never `verify_result`, its detail, evidence path, start/base SHA or ticket diff. Manifest verification appears only in the report when an evidence manifest exists (`tickets/store.py:1577-1593`). No evidence route or link exists in `board/server.py`.
- **Blocked and report states overpromise.** Every card, including blocked, has a report link (`index.html:1141-1147`), yet the dialog says "The final report, written when the ticket reached `done`" (`:862`; same lead at `tickets/store.py:1655`). A blocked ticket's report is generated live from the row (`store.py:1410-1420`) but was not persisted for T-0013. Reviewer infrastructure failure appears only as generic `FAILED`/`failed · attempt 1 of 2` (`store.py:1338-1350`), with no failure class or retry state.
- **Copy/labels/accessibility.** "Use a custom test command" and `TEST COMMAND:` are implementation terms; hints are not tied with `aria-describedby`; source text lives inside the hidden block (`index.html:696-700`); report load errors have no next step (`:1748-1787`). Existing focus-visible, dialogs and reduced-motion handling are good (`:86-87,115,170`).

## 2. Minimal UI/flow changes

Keep current dialogs/styles; no new dependencies.

1. **Always show the test gate** as a labeled choice (automatic discovery vs project/custom command) with visible resolved command, source (`project default` / `detected`) and `needs_setup` warning; prefill the project default when that option is chosen. *Accept:* configured `projects.<title>.test_cmd` appears without toggling; edit re-evaluates on project change and preserves mode; empty custom disables submit with an inline error, not "Create anyway". Bind hints/errors with `aria-describedby`; keep visible focus and 24px+ targets.
2. **Label the gate honestly:** state "Auto-discovery is not repo-owned; auto-merge stays off"; show declared vs effective risk + reasons when available, else "effective risk not computed yet". Do not invent a tier before files exist.
3. **Surface verification/blocked state on cards/list/report:** rows for test mode, `verify_result` (PASS/FAIL/BLOCKED/not recorded), reviewer state (infra error vs REJECT vs ACCEPT), and a blocked reason/next step. Show Retry only where allowed; if T-0015 makes reuse unsafe, explain or hide it. *Accept:* blocked without a persisted report opens "Current report (not final)"; persisted report/evidence paths appear when the backend sets them; absent fields read "not recorded", never PASS.
4. **Keep report/diff data-driven:** show start/base SHA and ticket diff only when T-0015 provides them; otherwise retain "no release change set" (blocked: "no persisted report/evidence yet"). Long risk reasons, paths and tables must wrap/scroll inside dialogs at 390px. Give dark-mode `<select>`/options explicit readable colors (`index.html:191` styles only the closed control).
5. **Copy:** "Test gate" / "How should this ticket be proven?"; switch the report intro by status; error messages include a recovery action.

## 3. Ties to T-0015 / T-0016 / T-0017

- **T-0015** supplies recorded base/start SHA and ticket-owned change set; the UI adds those only after store/API emit them. Do not present `main...HEAD` as the ticket diff meanwhile.
- **T-0016** supplies persisted blocked report/evidence, failure class/detail and retry state; blocked cards, current-vs-final wording and the blocked-report tab depend on it. Until then live reports stay "current".
- **T-0017** supplies effective risk+reasons, ANSI-free/compact proof and separate `verify_result`; card/list summaries and report tabs consume those fields. Frontend ships accessible slots/fallbacks now and lights up with backend fields; no backend change is claimed here.

## 4. Priority and manual browser matrix

**Must-fix now (UI):** visible test gate + project default/edit + block empty custom; honest blocked/current-report wording and error next steps; accessible labels/descriptions, dark select colors, long-content wrapping; show `verify_result`/risk/reason when present with fallbacks; keep `tests/browser/smoke.js` passing (console/CSP/overflow checks only; no writes).

**Deferred (needs backend):** persisted blocked report/evidence viewer, reviewer infra/retry detail, base SHA/per-ticket diff, evidence artifact links.

Manual matrix (widths 390/768/1440, light+dark, keyboard only):

| Case | Pass condition |
|---|---|
| New ticket, project with configured default | Gate visible before toggling; source says project default; choosing it fills command; saved `test_cmd` matches |
| New ticket, auto-discovery selected | Choice and auto-merge-ineligible note visible; saves empty `test_cmd` |
| Custom selected, field empty | Inline `role=alert` error, submit disabled, no "Create anyway" |
| Edit ticket, change project, both modes | Mode preserved; default/detected/source updates; Save reflects mode |
| Blocked ticket: reviewer infra / failed test / no report | Reason, next step and Retry match state; report says current, not final |
| Report dialog: done vs blocked, long reason/table | Tab order/focus return, Escape closes, no horizontal overflow, error has next step |
| Keyboard + theme toggle | Visible focus on every control; select options readable in dark mode; no console/CSP violations |
