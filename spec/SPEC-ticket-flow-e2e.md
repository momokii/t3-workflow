# Spec Delta: Ticket isolation, blocked-report honesty and board flow — V2

Status: approved for implementation (owner asked to implement T-0015/T-0016/T-0017 and tune the ticket UI/flow)
Trigger: `docs/ticket-run-audit-research.md`, `docs/next-actions-t0013-t0014-research.md`,
`docs/ticket-workflow-ui-research.md`, and the T-0013/T-0014 incident.

## Objective

Make every ticket run attributable to its own base tree and its own change set, make blocked
tickets explainable with a persisted report/evidence bundle, make reports honest about effective
risk and verification state, and make the board's test-command/risk flow usable for the new
E2E workflow without changing the single-user tailnet security model.

## Capability Map

| Module id | Responsibility | Depends on |
|---|---|---|
| `isolation` | clean-tree claim gate, recorded `start_sha`, branch from base, per-ticket change set, explicit staging, dirty workspace refusal | store/watcher |
| `blocked-report` | persist report + evidence on blocked, reviewer infra detail/retry, separate verdict vs infra failure | isolation/store |
| `report-truth` | effective risk + reasons, commit-vs-branch diff attribution, ANSI-free output, explicit verification state, consistent markdown/HTML | store/evidence |
| `board-flow` | visible test gate, project default/detected prefill, honest auto-discovery/auto-merge copy, blocked/current-report wording, accessible controls and dark select colors | report backend |
| `docs` | README, AGENTS, autonomy, usage, report structure, architecture, API, ADR/spec | all |

Build order: `isolation` → `blocked-report` → `report-truth` → `board-flow` → `docs`.

## Current Behavior (failure evidence)

- `watcher.py:581-631`: release stages with `git add -A`, creates a branch from current HEAD,
  and computes `git_change_set(path, "HEAD", base)` with `base...HEAD`. A blocked ticket's dirty
  checkout can be committed by the next ticket; `main...ticket` includes earlier ticket branches.
- `tickets/store.py:528-538`: `move()` writes a report only for `done`; `evidence.write_manifest`
  runs only in release. T-0013 had no report/evidence; reviewer infra timeout detail was discarded.
- `tickets/store.py:1294`: report shows declared `risk_tier` (medium) while the manifest computed
  effective risk high from `.env.example`; reasons are not rendered. Raw ANSI proof bytes reach
  markdown/HTML/PR files.
- `board/static/index.html:695-702,1511-1540`: test command input is hidden behind a checkbox;
  empty custom commands can be confirmed through; project defaults only apply when custom is
  checked and edit never applies them; `POST /api/tickets` does not fill omitted test_cmd despite
  docs claiming it does. Auto-discovery silently makes a ticket ineligible for auto-merge.

## New Behavior

1. **Isolation**: before claiming a ready ticket, git workspaces must be clean; otherwise the
   ticket moves to `blocked` with a clear note and no thread starts. Claim records `start_sha`.
   Release requires HEAD == `start_sha`, creates the ticket branch from that base, stages only
   the current workspace paths explicitly, and records the commit's own change set using
   `start_sha` as base. Legacy tickets without `start_sha` keep the old base fallback.
2. **Blocked explainability**: `blocked` writes the canonical report + evidence manifest.
   Reviewer infrastructure failures preserve sanitized T3 failure detail, distinguish transient
   failures from permanent/code verdicts, and retry within a bounded `verification.maxInfraAttempts`
   budget before blocking. Missing/contradictory verdicts remain non-retryable.
3. **Report truth**: Summary shows declared vs effective risk and protected-path reasons; report
   labels commit change set separately from branch compare; proof/report/PR strip ANSI/control
   bytes; reviewer verdict and verification result have separate explicit states; review findings
   headings are demoted; markdown/HTML remain aligned.
4. **Board flow**: the test gate is always visible with explicit choices for project/custom
   command vs automatic discovery; selecting a project prefills the configured/detected command
   and displays its source; custom empty command blocks submit inline; auto-discovery copy says it
   is not repo-owned and cannot be auto-merge proof; risk tier and honest state copy are visible;
   blocked/current-report wording is accurate; new labels/hints are associated with
   `aria-describedby`; long values wrap; dark-mode selects have readable foreground/background.
5. No new Python dependency, no base-branch push, no deploy, no weakening of the token/CSP/T3
   read-only invariants.

## Commands

```bash
make check
T3_INTEGRATION=1 python3 -m unittest tests.test_integration_t3 -v
T3_BASE_URL=http://100.124.184.116:8787 T3_REPORT_TICKET=T-0001 \
  T3_CHROME=/home/kelanach/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome \
  NODE_PATH=/home/kelanach/.hermes/hermes-agent/node_modules node tests/browser/smoke.js
```

## Project Structure

- `tickets/store.py` — schema/migrations (`start_sha`, infra retry counter), report/evidence,
  risk/diff clarity, ANSI sanitization.
- `watcher.py` — clean claim gate, start SHA, release base/staging/diff, reviewer infra retry.
- `tickets/text.py` — shared ANSI/control sanitizer (stdlib).
- `tickets/evidence.py` — manifest fields for effective risk/start SHA/blocked status.
- `board/static/index.html`, `board/static/guide.html` — test-gate/flow/copy/accessibility.
- `board/server.py` — project defaults/detected command contract and blocked report behavior.
- `tests/` — hermetic regression tests plus browser smoke/manual matrix.
- docs/spec/tasks — update owners as listed above.

## Code Style

Follow existing stdlib Python 3.12 style and board CSS/JS conventions; no frameworks, no external
assets. Browser code keeps semantic controls, `:focus-visible`, `aria-live`/`role=alert`, and
`prefers-reduced-motion`.

## Testing Strategy

- Unit: clean-tree gate (dirty blocks without claim), claim stores `start_sha`, release refuses
  moved HEAD, branch base, explicit stage excludes unrelated paths, change set omits prior branch
  commits, legacy fallback.
- Unit: blocked report/evidence files exist; reviewer infrastructure retry bounded then blocked;
  permanent failure blocks immediately; REJECT remains separate; generic failure detail is
  retained without secrets.
- Unit: effective risk + reasons (declared medium, `.env.example` -> high), ANSI stripped from
  proof/report/PR, verify result explicit, duplicate Findings demoted.
- Board/API: created ticket saves chosen test_cmd; empty custom validation; project defaults and
  detected source; risk fields; blocked report served; all existing token/header/CSP tests.
- Browser: `tests/browser/smoke.js` 9/9 at 390/768/1440; manual matrix in
  `docs/ticket-workflow-ui-research.md` (test gate, edit project, blocked/report, keyboard/dark).
- Full `make check` green. No network/T3/real GitHub in unit tests.

## Boundaries

- Always: preserve AGENTS invariants, run `make check`, keep tests hermetic, use semantic/access
  controls, update owner docs with behavior changes.
- Ask first: new dependency, schema-breaking migration, changing auto-merge/trust defaults,
  deleting existing ticket evidence, touching external repos.
- Never: commit/push base, auto-reset user dirty work, mark blocked as PASS, hide reviewer
  failures, inject raw control bytes into reports, fake a test command, or claim 10/10 as proof.

## Success Criteria

1. A dirty workspace cannot start a new ticket; the ticket blocks with a readable note and no
   new thread is created.
2. Every new git-backed ticket records `start_sha`; release only runs when HEAD still matches it;
   branch starts there; changed files are the ticket commit's own delta; pre-existing paths never
   enter the commit; legacy behavior is tested.
3. Blocked tickets have canonical report + manifest on disk (with failure class/detail) and
   reviewer infra failures retry bounded then block; missing verdict/reject remain non-PASS.
4. Reports show effective risk + reason, ticket-owned change set vs branch compare, no ANSI bytes,
   explicit verification/reviewer state, and no duplicate heading/ownership confusion.
5. Board always exposes the test gate; project default/detected command prefills; custom empty is
   blocked inline; auto-discovery is clearly non-repo-owned; blocked report wording is honest;
   accessible labels/focus/dark select styling pass manual/browser checks.
6. `make check` + T3 integration + browser smoke pass; docs and ADR record the decisions.

## Out of Scope (Deferred)

- Per-ticket git worktrees registered as separate T3 projects (requires T3 project-per-worktree
  lifecycle; clean-tree gate + start SHA is the V2 equivalent).
- Automatic cleaning/stashing of dirty user files (must be human-visible; preserve, never reset).
- GitHub PR/auto-merge setup, rulesets, external pilot, and T-0018 branch quarantine (operational
  backlog; no external repo changes in this spec).
- Auto-deploy, formal verification, and multi-worker concurrent tickets.

## Open Questions

- None blocking. Trust and auto-merge defaults remain unchanged (T0 / off); no production config
  change is made by this delta. Review-failure retry uses a small default budget and can be set
  to 0 to restore immediate block.
